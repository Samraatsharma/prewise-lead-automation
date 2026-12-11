from __future__ import annotations
import hashlib, json, os, re, sqlite3, time, urllib.request
from dataclasses import dataclass, asdict
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

MODEL_VERSION = "rules-extractor/1.0"
PROMPT_VERSION = "qualify-v1.1"
SCORER_VERSION = "policy-a-v1.1"
STATUSES = {"New", "Qualifying", "Scored", "Follow-up Sent", "Handed Over", "Parked", "Opted-out"}
TRANSITIONS = {"New": {"Qualifying", "Handed Over"}, "Qualifying": {"Scored", "Handed Over"}, "Scored": {"Follow-up Sent", "Handed Over", "Parked", "Opted-out"}, "Follow-up Sent": {"Qualifying", "Handed Over", "Parked", "Opted-out"}, "Handed Over": {"Qualifying", "Scored", "Parked", "Opted-out"}, "Parked": {"Qualifying", "Scored", "Opted-out"}, "Opted-out": set()}

def now() -> str: return datetime.now(timezone.utc).isoformat()
def digest(s: str) -> str: return hashlib.sha256(s.encode()).hexdigest()
def mask(s: str | None) -> str | None:
    if not s: return s
    if "@" in s:
        a,b=s.split("@",1); return (a[:1]+"***@"+b) if a else "***@"+b
    return "***"+s[-3:]

@dataclass
class Lead:
    source: str; event_id: str; name: str|None; email: str|None; phone: str|None; handle: str|None; message: str; received_at: str

@dataclass
class Qualification:
    need: str|None=None; budget: str|None=None; timeline: str|None=None; decision_maker: bool|None=None
    company: str|None=None; location: str|None=None; contact_preference: str|None=None
    missing_critical: list[str]|None=None; sensitive: bool=False; opted_out: bool=False

def normalize(payload: dict[str,Any], source: str) -> Lead:
    if source == "instagram":
        p={"event_id": payload.get("event_id") or payload.get("message_id"), "name":payload.get("username"), "email":payload.get("email"), "phone":payload.get("phone"), "handle":payload.get("username"), "message":payload.get("text") or payload.get("message")}
    elif source == "website":
        p={"event_id":payload.get("submission_id") or payload.get("event_id"),"name":payload.get("full_name") or payload.get("name"),"email":payload.get("email"),"phone":payload.get("phone"),"handle":None,"message":payload.get("message") or payload.get("project_description")}
    else: raise ValueError("Unsupported source")
    if not p["event_id"] or not p["message"]: raise ValueError("event id and message are required")
    email=(p["email"] or "").strip().lower() or None
    return Lead(source,str(p["event_id"]),p["name"],email,re.sub(r"\D", "",p["phone"] or "") or None,p["handle"],str(p["message"]).strip(),now())

class RuleExtractor:
    """Offline extractor adapter; a production LLM adapter must return this schema."""
    def extract(self, lead: Lead) -> Qualification:
        t=lead.message.lower().replace("websiet","website").replace("budjet","budget").replace("urjent","urgent")
        sensitive=any(x in t for x in ["complaint", "lawyer", "legal", "sue", "abusive", "human please", "speak to a person"])
        opted=any(x in t for x in ["unsubscribe", "opt out", "stop messaging", "do not contact"])
        need=None
        if any(x in t for x in ["website", "web app", "website", "site"]): need="website / web development"
        elif any(x in t for x in ["automation", "automate", "workflow", "ai"]): need="automation / AI workflow"
        elif any(x in t for x in ["marketing", "seo", "campaign"]): need="marketing services"
        elif any(x in t for x in ["student", "assignment", "homework"]): need="student / educational request"
        budget= "stated" if re.search(r"(?:\$|₹|inr|usd|budget|lakh|lac|k\b)\s*\d|\d+\s*(?:k\b|lakh|lac|inr|usd)", t) else None
        timeline= "urgent" if any(x in t for x in ["urgent", "asap", "this week", "immediately", "within 2 weeks"]) else ("defined" if any(x in t for x in ["next month", "within 3 months", "by june", "by july", "by august", "by september", "by october", "by november", "by december"]) else None)
        dm=True if any(x in t for x in ["i am the founder", "i'm the founder", "i am ceo", "i own", "i own it", "i am the owner", "decision maker"]) else None
        compm=re.search(r"(?:at|from) ([A-Z][\w&.-]+(?: [A-Z][\w&.-]+)?)",lead.message)
        missing=[]
        if not need: missing.append("need")
        if not budget: missing.append("budget")
        if not timeline: missing.append("timeline")
        if not (lead.email or lead.phone): missing.append("contact")
        return Qualification(need,budget,timeline,dm,compm.group(1) if compm else None,None,"email" if lead.email else ("phone" if lead.phone else None),missing,sensitive,opted)

class OpenAIResponsesExtractor:
    """Optional schema-constrained OpenAI Responses API adapter; key is read from env."""
    def __init__(self):
        self.api_key=os.environ["OPENAI_API_KEY"]
        self.model=os.getenv("OPENAI_MODEL","gpt-6.2-sol")
        self.timeout=float(os.getenv("LEADFLOW_LLM_TIMEOUT","15"))
        self.schema=json.loads((Path(__file__).parent.parent/"prompts"/"qualification.schema.json").read_text())
        self.schema.pop("$schema",None); self.schema.pop("title",None)
        self.instructions=(Path(__file__).parent.parent/"prompts"/"qualify-v1.1.txt").read_text()
    def extract(self,lead:Lead)->Qualification:
        payload={"source":lead.source,"name":lead.name,"email":lead.email,"phone":lead.phone,"handle":lead.handle,"message":lead.message}
        body={"model":self.model,"instructions":self.instructions,"input":json.dumps(payload,ensure_ascii=False),"text":{"format":{"type":"json_schema","name":"qualification","strict":True,"schema":self.schema}}}
        req=urllib.request.Request(os.getenv("OPENAI_BASE_URL","https://api.openai.com/v1/responses"),data=json.dumps(body).encode(),headers={"Authorization":"Bearer "+self.api_key,"Content-Type":"application/json"},method="POST")
        with urllib.request.urlopen(req,timeout=self.timeout) as res: response=json.loads(res.read())
        content=response.get("output_text")
        if not content:
            content=next((part.get("text") for item in response.get("output",[]) for part in item.get("content",[]) if part.get("type")=="output_text"),None)
        if not content: raise ValueError("model response contained no structured output")
        data=json.loads(content)
        return Qualification(**data)

def validate_qualification(q: Qualification) -> Qualification:
    if not isinstance(q,Qualification) or not isinstance(q.missing_critical,list): raise ValueError("qualification schema invalid")
    for k in ("need","budget","timeline","company","location","contact_preference"):
        if getattr(q,k) is not None and not isinstance(getattr(q,k),str): raise ValueError(f"{k} must be string or null")
    if q.decision_maker not in (True,False,None) or not isinstance(q.sensitive,bool) or not isinstance(q.opted_out,bool): raise ValueError("qualification types invalid")
    allowed={"need","budget","timeline","contact"}
    if not set(q.missing_critical)<=allowed: raise ValueError("unknown missing field")
    return q

def score(lead: Lead,q: Qualification, variant="A") -> tuple[str,float,str,list[str]]:
    t=lead.message.lower(); signals=[]; points=0
    if q.need and "student" not in q.need: points+=2; signals.append("in-scope need")
    if q.budget: points+=2; signals.append("budget signal")
    if q.timeline: points+=2; signals.append("defined timeline")
    if q.decision_maker: points+=2; signals.append("decision-maker signal")
    genuine=any(x in t for x in ["looking for", "need a", "need help", "we need", "interested", "want to build", "want an", "please contact", "can you help", "chahiye"])
    if genuine: points+=1; signals.append("genuine purchase intent")
    cold=not q.need or "student" in (q.need or "") or any(x in t for x in ["just browsing", "spam", "free money", "crypto giveaway", "homework", "job application"])
    if variant=="B":
        # Conservative comparison variant: business need and purchase intent required for Hot.
        hot=points>=9 and genuine and q.need and "student" not in q.need
    else: hot=points>=7 and q.need and "student" not in q.need
    if q.sensitive or q.opted_out: label="Cold"; confidence=.99; signals.append("safety override")
    elif cold: label="Cold"; confidence=.91; signals.append("out-of-scope / low intent")
    elif hot: label="Hot"; confidence=.88 if len(q.missing_critical or [])==0 else .72; signals.append("high-fit, high-intent threshold met")
    elif genuine or points>=2: label="Warm"; confidence=.76 if q.need else .55; signals.append("some fit or intent; qualify further")
    else: label="Cold"; confidence=.68; signals.append("insufficient fit or intent")
    reason=f"{label}: {', '.join(signals[:3])}."
    return label,confidence,reason,signals

class Store:
    def __init__(self,path: str):
        Path(path).parent.mkdir(parents=True,exist_ok=True); self.db=sqlite3.connect(path); self.db.row_factory=sqlite3.Row
        self.db.executescript('''CREATE TABLE IF NOT EXISTS leads(id TEXT PRIMARY KEY, identity TEXT UNIQUE, source TEXT, name TEXT, email TEXT, phone TEXT, handle TEXT, message TEXT, qualification TEXT, score TEXT, reason TEXT, confidence REAL, status TEXT, owner TEXT, created_at TEXT, updated_at TEXT, message_count INTEGER DEFAULT 0);
        CREATE TABLE IF NOT EXISTS events(id INTEGER PRIMARY KEY, lead_id TEXT, kind TEXT, detail TEXT, model_version TEXT, prompt_version TEXT, created_at TEXT);
        CREATE TABLE IF NOT EXISTS outbox(idempotency_key TEXT PRIMARY KEY, lead_id TEXT, body TEXT, state TEXT, created_at TEXT);
        CREATE TABLE IF NOT EXISTS error_queue(id INTEGER PRIMARY KEY, lead_id TEXT, stage TEXT, error TEXT, attempts INTEGER, created_at TEXT);'''); self.db.commit()
    def find_identity(self,l): return "email:"+l.email if l.email else ("phone:"+l.phone if l.phone else "handle:"+(l.handle or l.event_id).lower())
    def event(self,lid,kind,detail,model=MODEL_VERSION,prompt=PROMPT_VERSION): self.db.execute("INSERT INTO events(lead_id,kind,detail,model_version,prompt_version,created_at) VALUES(?,?,?,?,?,?)",(lid,kind,detail,model,prompt,now())); self.db.commit()
    def process(self,l:Lead,q:Qualification,scorer="A", extraction_error: str|None=None, model_version=MODEL_VERSION) -> tuple[str,bool]:
        key=l.source+":"+l.event_id
        existing=self.db.execute("SELECT id FROM events WHERE kind='capture' AND detail LIKE ?",('%"event_key":"'+key+'"%',)).fetchone()
        if existing: return existing["id"],True
        ident=self.find_identity(l); row=self.db.execute("SELECT * FROM leads WHERE identity=?",(ident,)).fetchone()
        if row: lid=row["id"]
        else:
            lid=digest(ident)[:16]; self.db.execute("INSERT INTO leads(id,identity,source,name,email,phone,handle,message,status,owner,created_at,updated_at) VALUES(?,?,?,?,?,?,?,?,?,?,?,?)",(lid,ident,l.source,l.name,l.email,l.phone,l.handle,l.message,"New","sales-queue",now(),now())); self.db.commit()
        self.event(lid,"capture",json.dumps({"event_key":key,"source":l.source,"email":mask(l.email),"phone":mask(l.phone)},separators=(",",":")))
        self.db.execute("UPDATE leads SET message=?,source=?,updated_at=? WHERE id=?",(l.message,l.source,now(),lid)); self.db.commit()
        self.transition(lid,"Qualifying")
        if extraction_error:
            self.db.execute("INSERT INTO error_queue(lead_id,stage,error,attempts,created_at) VALUES(?,?,?,?,?)",(lid,"qualification",extraction_error,3,now())); self.db.commit()
            self.transition(lid,"Handed Over"); self.event(lid,"handover",json.dumps({"reason":"qualification failed after retries","owner":"sales-queue"})); return lid,False
        try: validate_qualification(q)
        except Exception as e:
            self.db.execute("INSERT INTO error_queue(lead_id,stage,error,attempts,created_at) VALUES(?,?,?,?,?)",(lid,"qualification",str(e),2,now())); self.db.commit(); self.transition(lid,"Handed Over"); return lid,False
        self.event(lid,"qualification",json.dumps(asdict(q)),model=model_version,prompt=PROMPT_VERSION)
        label,conf,reason,signals=score(l,q,scorer)
        self.transition(lid,"Scored")
        status="Scored"; action=""
        if q.opted_out: status="Opted-out"; action="suppressed: opted out"
        elif q.sensitive or conf<.65: status="Handed Over"; action="human handover"
        elif label=="Hot": action="consultation invitation"
        elif label=="Warm": action="personalized follow-up"
        else: status="Parked"; action="low-touch nurture"
        self.db.execute("UPDATE leads SET qualification=?,score=?,reason=?,confidence=?,updated_at=? WHERE id=?",(json.dumps(asdict(q)),label,reason,conf,now(),lid)); self.db.commit()
        self.event(lid,"decision",json.dumps({"score":label,"confidence":conf,"reason":reason,"signals":signals,"action":action}),model="rules-scorer/1.0",prompt=f"score-policy-{scorer.lower()}-v1.0")
        self.transition(lid,status)
        if status not in ("Handed Over","Opted-out","Parked"):
            n=self.db.execute("SELECT message_count FROM leads WHERE id=?",(lid,)).fetchone()[0]
            if n<2:
                body={"Hot":"Would you like to book a consultation? Reply with a time that suits you, and our team will coordinate the meeting.","Warm":"Thanks for reaching out. Could you share your target timeline and approximate budget so our team can guide you?"}[label]
                outkey=digest(lid+":"+label+":v1")
                cur=self.db.execute("INSERT OR IGNORE INTO outbox VALUES(?,?,?,'queued',?)",(outkey,lid,body,now())); self.db.commit()
                if cur.rowcount:
                    self.db.execute("UPDATE leads SET message_count=message_count+1 WHERE id=?",(lid,)); self.db.commit()
                    self.transition(lid,"Follow-up Sent"); self.event(lid,"action",json.dumps({"action":action,"outbox_key":outkey,"body":body}))
        elif status=="Handed Over": self.event(lid,"handover",json.dumps({"reason":"sensitive or low confidence","owner":"sales-queue"}))
        return lid,False
    def transition(self,lid,new):
        row=self.db.execute("SELECT status FROM leads WHERE id=?",(lid,)).fetchone()
        if not row: raise KeyError(lid)
        old=row[0]
        if new==old: return
        if new not in TRANSITIONS.get(old,set()): raise ValueError(f"invalid status transition {old} -> {new}")
        self.db.execute("UPDATE leads SET status=?,updated_at=? WHERE id=?",(new,now(),lid)); self.db.commit(); self.event(lid,"status",json.dumps({"from":old,"to":new}))
    def close(self): self.db.close()

def process_payload(store:Store,source:str,payload:dict,scorer="A"):
    l=normalize(payload,source)
    error=None
    try: extractor=OpenAIResponsesExtractor() if os.getenv("LEADFLOW_EXTRACTOR","rules").lower()=="openai" else RuleExtractor()
    except Exception as exc: extractor=None; error=f"{type(exc).__name__}: {exc}"
    if extractor is not None:
        for attempt in range(3):
            try:
                q=validate_qualification(extractor.extract(l)); error=None; break
            except Exception as exc:
                error=f"{type(exc).__name__}: {exc}"
                if attempt<2 and isinstance(extractor,OpenAIResponsesExtractor): time.sleep(.2*(2**attempt))
        else: q=None
    else: q=None
    if q is None:
        # The record is still captured; no action is sent when extraction fails.
        q=Qualification(missing_critical=["need","budget","timeline","contact"])
        version=("openai:"+os.getenv("OPENAI_MODEL","unknown")) if os.getenv("LEADFLOW_EXTRACTOR","rules").lower()=="openai" else MODEL_VERSION
        return store.process(l,q,scorer,extraction_error=error or "extraction failed",model_version=version)
    version=("openai:"+extractor.model) if isinstance(extractor,OpenAIResponsesExtractor) else MODEL_VERSION
    return store.process(l,q,scorer,model_version=version)
