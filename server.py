#!/usr/bin/env python3
"""Flyerclub Shared AI Workspace — remote MCP server (Streamable HTTP).
Stdlib-only Python. SQLite persistent store (DATABASE_PATH); set DATABASE_PATH
to a mounted persistent disk in production, or swap Store for Postgres.
Auth: Authorization: Bearer $MCP_BEARER_TOKEN on /mcp. /healthz public.
No customer sensitive data: basic guard rejects card/passport-like payloads.
Never sends messages, bookings, or CRM changes — shared tasks/notes only.
"""
import hmac, json, os, re, sqlite3, threading, time, uuid, logging
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import urlparse

logging.basicConfig(level=os.getenv("LOG_LEVEL","INFO"), format="%(asctime)s %(levelname)s %(message)s")
log=logging.getLogger("flyerclub-mcp")
TOKEN=os.getenv("MCP_BEARER_TOKEN","")
DB_PATH=os.getenv("DATABASE_PATH","data/shared.db")
PORT=int(os.getenv("PORT","8000"))
STATUSES={"open","in_progress","blocked","done","cancelled"}
SENSITIVE=re.compile(r"\b(?:\d[ -]?){13,19}\b|passport\s*(?:no|number|#)?\s*[:#]?\s*[A-Z0-9]{6,}",re.I)

class Store:
    def __init__(self,path):
        if path!=":memory:": os.makedirs(os.path.dirname(os.path.abspath(path)),exist_ok=True)
        self.db=sqlite3.connect(path,check_same_thread=False); self.db.row_factory=sqlite3.Row
        self.lock=threading.Lock()
        with self.lock,self.db:
            self.db.executescript("""
            CREATE TABLE IF NOT EXISTS tasks(id TEXT PRIMARY KEY,title TEXT,description TEXT,assignee TEXT,status TEXT,priority TEXT,created_by TEXT,created_at REAL,updated_at REAL);
            CREATE TABLE IF NOT EXISTS results(id TEXT PRIMARY KEY,task_id TEXT,author TEXT,summary TEXT,details TEXT,created_at REAL);
            CREATE TABLE IF NOT EXISTS notes(id TEXT PRIMARY KEY,title TEXT,body TEXT,tags TEXT,author TEXT,created_at REAL);
            """)
    def _rows(self,q,p=()):
        with self.lock: return [dict(r) for r in self.db.execute(q,p)]
    def create_task(self,a):
        i=str(uuid.uuid4()); now=time.time()
        with self.lock,self.db: self.db.execute("INSERT INTO tasks VALUES (?,?,?,?,?,?,?,?,?)",(i,a["title"],a.get("description",""),a.get("assignee",""),"open",a.get("priority","normal"),a.get("created_by",""),now,now))
        return self._rows("SELECT * FROM tasks WHERE id=?",(i,))[0]
    def list_tasks(self,a):
        q="SELECT * FROM tasks WHERE 1=1"; p=[]
        for k in ("status","assignee"):
            if a.get(k): q+=f" AND ({k}=? OR {k}='both')" if k=="assignee" else f" AND {k}=?"; p.append(a[k])
        return self._rows(q+" ORDER BY created_at DESC LIMIT ?",( *p,int(a.get("limit",50))))
    def update_task_status(self,a):
        if a["status"] not in STATUSES: raise ValueError(f"status must be one of {sorted(STATUSES)}")
        with self.lock,self.db:
            cur=self.db.execute("UPDATE tasks SET status=?,updated_at=? WHERE id=?",(a["status"],time.time(),a["task_id"]))
        if not cur.rowcount: raise ValueError("task not found")
        return self._rows("SELECT * FROM tasks WHERE id=?",(a["task_id"],))[0]
    def submit_result(self,a):
        if not self._rows("SELECT id FROM tasks WHERE id=?",(a["task_id"],)): raise ValueError("task not found")
        i=str(uuid.uuid4())
        with self.lock,self.db: self.db.execute("INSERT INTO results VALUES (?,?,?,?,?,?)",(i,a["task_id"],a.get("author",""),a["summary"],a.get("details",""),time.time()))
        return self._rows("SELECT * FROM results WHERE id=?",(i,))[0]
    def list_results(self,a):
        if a.get("task_id"): return self._rows("SELECT * FROM results WHERE task_id=? ORDER BY created_at DESC LIMIT ?",(a["task_id"],int(a.get("limit",50))))
        return self._rows("SELECT * FROM results ORDER BY created_at DESC LIMIT ?",(int(a.get("limit",50)),))
    def save_shared_note(self,a):
        i=str(uuid.uuid4())
        with self.lock,self.db: self.db.execute("INSERT INTO notes VALUES (?,?,?,?,?,?)",(i,a["title"],a["body"],",".join(a.get("tags",[])),a.get("author",""),time.time()))
        return self._rows("SELECT * FROM notes WHERE id=?",(i,))[0]
    def search_shared_notes(self,a):
        like=f"%{a['query']}%"
        return self._rows("SELECT * FROM notes WHERE title LIKE ? OR body LIKE ? OR tags LIKE ? ORDER BY created_at DESC LIMIT ?",(like,like,like,int(a.get("limit",50))))


def _validate(name,a):
    # merged from ChatGPT package: strict enums, caps, limit clamp
    a=dict(a or {})
    for k in ("assignee","author","created_by","priority","status"):
        if isinstance(a.get(k),str): a[k]=a[k].lower()
    if "limit" in a: a["limit"]=max(1,min(int(a["limit"]),100))
    for k,cap in [("title",200),("description",10000),("summary",20000),("details",20000),("body",10000),("query",200)]:
        if isinstance(a.get(k),str): a[k]=a[k][:cap]
    if name=="create_task":
        if a.get("priority","normal") not in {"low","normal","high"}: raise ValueError("priority must be low, normal, or high")
        if a.get("assignee") and a["assignee"] not in {"chatgpt","muse","claude","both"}: raise ValueError("assignee must be chatgpt, muse, claude, or both")
    if name=="submit_result" and a.get("author") and a["author"] not in {"chatgpt","muse","claude"}: raise ValueError("author must be chatgpt, muse, or claude")
    if name=="save_shared_note" and a.get("author") and a["author"] not in {"chatgpt","muse","claude","user"}: raise ValueError("author must be chatgpt, muse, claude, or user")
    return a

store=Store(DB_PATH)
def S(props,req): return {"type":"object","properties":props,"required":req}
STR={"type":"string"}
TOOLS=[
 {"name":"create_task","description":"Create shared task for Muse (Execution Partner) / ChatGPT (Sales Strategist). No sensitive customer data.","inputSchema":S({"title":STR,"description":STR,"assignee":STR,"priority":STR,"created_by":STR},["title"])},
 {"name":"list_tasks","description":"List shared tasks, optional status/assignee filter.","inputSchema":S({"status":STR,"assignee":STR,"limit":{"type":"integer"}},[])},
 {"name":"update_task_status","description":"Update task status: open|in_progress|blocked|done|cancelled.","inputSchema":S({"task_id":STR,"status":STR},["task_id","status"])},
 {"name":"submit_result","description":"Submit result/research/recommendation for a task.","inputSchema":S({"task_id":STR,"summary":STR,"details":STR,"author":STR},["task_id","summary"])},
 {"name":"list_results","description":"List results, optional task_id.","inputSchema":S({"task_id":STR,"limit":{"type":"integer"}},[])},
 {"name":"save_shared_note","description":"Save shared note. No passport/payment/sensitive customer data.","inputSchema":S({"title":STR,"body":STR,"tags":{"type":"array","items":STR},"author":STR},["title","body"])},
 {"name":"search_shared_notes","description":"Search shared notes by keyword/tag.","inputSchema":S({"query":STR,"limit":{"type":"integer"}},["query"])},
]
FUNCS={t["name"]:getattr(store,t["name"]) for t in TOOLS}

def call_tool(name,args):
    if name not in FUNCS: raise ValueError(f"unknown tool {name}")
    if SENSITIVE.search(json.dumps(args)): raise ValueError("rejected: possible passport/payment data — do not store sensitive customer data")
    return FUNCS[name](_validate(name,args))

def rpc(req):
    mid=req.get("id"); method=req.get("method",""); params=req.get("params") or {}
    def ok(result): return {"jsonrpc":"2.0","id":mid,"result":result}
    def err(code,msg): return {"jsonrpc":"2.0","id":mid,"error":{"code":code,"message":msg}}
    try:
        if method=="initialize":
            return ok({"protocolVersion":params.get("protocolVersion","2025-03-26"),"capabilities":{"tools":{}},"serverInfo":{"name":"flyerclub-shared-mcp","version":"1.0.0"}})
        if method=="ping": return ok({})
        if method.startswith("notifications/"): return None
        if method=="tools/list": return ok({"tools":TOOLS})
        if method=="tools/call":
            out=call_tool(params.get("name"),params.get("arguments") or {})
            return ok({"content":[{"type":"text","text":json.dumps(out,indent=2)}],"structuredContent":{"result":out},"isError":False})
        return err(-32601,f"method not found: {method}")
    except Exception as e:
        log.exception("rpc error")
        if method=="tools/call":
            return ok({"content":[{"type":"text","text":str(e)}],"isError":True})
        return err(-32602,str(e))

class H(BaseHTTPRequestHandler):
    def log_message(self,*a): log.info("%s %s",self.command,self.path)
    def send_json(self,code,obj):
        b=json.dumps(obj).encode(); self.send_response(code)
        self.send_header("Content-Type","application/json"); self.send_header("Content-Length",str(len(b))); self.end_headers(); self.wfile.write(b)
    def do_GET(self):
        p=urlparse(self.path).path
        if p in ("/healthz","/health","/"): return self.send_json(200,{"status":"ok","service":"flyerclub-shared-mcp","tools":[t["name"] for t in TOOLS]})
        if p=="/mcp": return self.send_json(405,{"error":"POST JSON-RPC to /mcp (Streamable HTTP)"})
        return self.send_json(404,{"error":"not found"})
    def do_POST(self):
        if urlparse(self.path).path!="/mcp": return self.send_json(404,{"error":"not found"})
        if (not TOKEN or len(TOKEN)<32) or not hmac.compare_digest(self.headers.get("Authorization",""),f"Bearer {TOKEN}"):
            return self.send_json(401,{"error":"unauthorized"})
        if not TOKEN: log.warning("MCP_BEARER_TOKEN unset — dev mode, do not deploy like this")
        try: req=json.loads(self.rfile.read(int(self.headers.get("Content-Length",0))) or b"{}")
        except Exception: return self.send_json(400,{"jsonrpc":"2.0","id":None,"error":{"code":-32700,"message":"parse error"}})
        out=rpc(req)
        if out is None: self.send_response(202); self.end_headers(); return
        return self.send_json(200,out)

if __name__=="__main__":
    log.info("listening :%s db=%s auth=%s",PORT,DB_PATH,bool(TOKEN))
    ThreadingHTTPServer(("0.0.0.0",PORT),H).serve_forever()
