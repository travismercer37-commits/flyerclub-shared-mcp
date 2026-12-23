import asyncio, hmac, json, os, re, time, uuid, logging
from http.server import BaseHTTPRequestHandler
from urllib.parse import urlparse
logging.basicConfig(level="INFO"); log=logging.getLogger("flyerclub-mcp")
TOKEN=os.getenv("MCP_BEARER_TOKEN","")
PATHNAME=os.getenv("BLOB_PATHNAME","flyerclub/shared.json")
STATUSES={"open","in_progress","blocked","done","cancelled"}
SENSITIVE=re.compile(r"\b(?:\d[ -]?){13,19}\b|passport\s*(?:no|number|#)?\s*[:#]?\s*[A-Z0-9]{6,}",re.I)
def _put(path,obj):
    from vercel import blob
    asyncio.run(blob.put_blob(path,json.dumps(obj).encode(),access="private",allow_overwrite=True,content_type="application/json",cache_control_max_age=0))
def _all(prefix):
    from vercel import blob  # raise if unavailable: never fake empty data
    async def go():
        out=[]
        async for item in blob.query_blobs(prefix=prefix):
            try:
                r=await blob.get_blob(item.pathname,access="private")
                out.append(json.loads(r.body.decode()))
            except Exception as e: log.info("skip %s %s",item.pathname,type(e).__name__)
        return out
    return asyncio.run(go())
def _tasks():
    latest={}
    for t in _all("flyerclub/tasks/"):
        if t["id"] not in latest or t["updated_at"]>latest[t["id"]]["updated_at"]: latest[t["id"]]=t
    return sorted(latest.values(),key=lambda x:-x["created_at"])
class Store:
    def create_task(self,a):
        now=time.time(); t={"id":str(uuid.uuid4()),"title":a["title"],"description":a.get("description",""),"assignee":a.get("assignee",""),"status":"open","priority":a.get("priority","normal"),"created_by":a.get("created_by",""),"created_at":now,"updated_at":now}
        _put(f"flyerclub/tasks/{t['id']}-{now}.json",t); return t
    def list_tasks(self,a):
        return [t for t in _tasks() if (not a.get("status") or t["status"]==a["status"]) and (not a.get("assignee") or t["assignee"] in (a["assignee"],"both"))][:int(a.get("limit",50))]
    def update_task_status(self,a):
        if a["status"] not in STATUSES: raise ValueError("bad status")
        for t in _tasks():
            if t["id"]==a["task_id"]:
                t=dict(t); t["status"]=a["status"]; t["updated_at"]=time.time()
                _put(f"flyerclub/tasks/{t['id']}-{t['updated_at']}.json",t); return t
        raise ValueError("task not found")
    def submit_result(self,a):
        if not any(t["id"]==a["task_id"] for t in _tasks()): raise ValueError("task not found")
        r={"id":str(uuid.uuid4()),"task_id":a["task_id"],"author":a.get("author",""),"summary":a["summary"],"details":a.get("details",""),"created_at":time.time()}
        _put(f"flyerclub/results/{r['id']}.json",r); return r
    def list_results(self,a):
        rs=sorted(_all("flyerclub/results/"),key=lambda x:-x["created_at"])
        return [r for r in rs if not a.get("task_id") or r["task_id"]==a["task_id"]][:int(a.get("limit",50))]
    def save_shared_note(self,a):
        n={"id":str(uuid.uuid4()),"title":a["title"],"body":a["body"],"tags":",".join(a.get("tags",[])),"author":a.get("author",""),"created_at":time.time()}
        _put(f"flyerclub/notes/{n['id']}.json",n); return n
    def search_shared_notes(self,a):
        q=a["query"].lower(); ns=sorted(_all("flyerclub/notes/"),key=lambda x:-x["created_at"])
        return [n for n in ns if q in (n["title"]+" "+n["body"]+" "+n["tags"]).lower()][:int(a.get("limit",50))]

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
    req={"create_task":["title"],"update_task_status":["task_id","status"],"submit_result":["task_id","summary"],"save_shared_note":["title","body"],"search_shared_notes":["query"]}.get(name,[])
    for k in req:
        if not isinstance(a.get(k),str) or not a[k].strip(): raise ValueError(f"{k} is required")
    if "tags" in a and (not isinstance(a["tags"],list) or not all(isinstance(x,str) for x in a["tags"])): raise ValueError("tags must be a list of strings")
    return a

store=Store()
def S(p,r): return {"type":"object","properties":p,"required":r}
STR={"type":"string"}
TOOLS=[
 {"name":"create_task","description":"Create shared task. No sensitive customer data.","inputSchema":S({"title":STR,"description":STR,"assignee":STR,"priority":STR,"created_by":STR},["title"])},
 {"name":"list_tasks","description":"List shared tasks.","inputSchema":S({"status":STR,"assignee":STR,"limit":{"type":"integer"}},[])},
 {"name":"update_task_status","description":"Update task status.","inputSchema":S({"task_id":STR,"status":STR},["task_id","status"])},
 {"name":"submit_result","description":"Submit result for a task.","inputSchema":S({"task_id":STR,"summary":STR,"details":STR,"author":STR},["task_id","summary"])},
 {"name":"list_results","description":"List results.","inputSchema":S({"task_id":STR,"limit":{"type":"integer"}},[])},
 {"name":"save_shared_note","description":"Save shared note. No sensitive data.","inputSchema":S({"title":STR,"body":STR,"tags":{"type":"array","items":STR},"author":STR},["title","body"])},
 {"name":"search_shared_notes","description":"Search shared notes.","inputSchema":S({"query":STR,"limit":{"type":"integer"}},["query"])},
]
def rpc(req):
    mid=req.get("id"); m=req.get("method",""); p=req.get("params") or {}
    ok=lambda r:{"jsonrpc":"2.0","id":mid,"result":r}
    try:
        if m=="initialize": return ok({"protocolVersion":p.get("protocolVersion","2025-03-26"),"capabilities":{"tools":{}},"serverInfo":{"name":"flyerclub-shared-mcp","version":"1.0.0"}})
        if m=="ping": return ok({})
        if m.startswith("notifications/"): return None
        if m=="tools/list": return ok({"tools":TOOLS})
        if m=="tools/call":
            name=p.get("name"); args=p.get("arguments") or {}
            if name not in [t["name"] for t in TOOLS]: raise ValueError("unknown tool")
            if SENSITIVE.search(json.dumps(args)): raise ValueError("rejected: possible sensitive data")
            out=getattr(store,name)(_validate(name,args))
            return ok({"content":[{"type":"text","text":json.dumps(out,indent=2)}],"structuredContent":{"result":out},"isError":False})
        return {"jsonrpc":"2.0","id":mid,"error":{"code":-32601,"message":"method not found"}}
    except Exception as e:
        log.exception("rpc")
        if m=="tools/call": return ok({"content":[{"type":"text","text":str(e)}],"isError":True})
        return {"jsonrpc":"2.0","id":mid,"error":{"code":-32602,"message":str(e)}}
class handler(BaseHTTPRequestHandler):
    def log_message(self,*a): log.info("%s %s",self.command,self.path)
    def send_json(self,c,o):
        b=json.dumps(o).encode(); self.send_response(c); self.send_header("Content-Type","application/json"); self.send_header("Content-Length",str(len(b))); self.end_headers(); self.wfile.write(b)
    def do_GET(self):
        p=urlparse(self.path).path
        if p=="/mcp": return self.send_json(405,{"error":"POST JSON-RPC to /mcp (Streamable HTTP, stateless)"})
        if p in ("/healthz","/health","/","/api","/api/index"): return self.send_json(200,{"status":"ok","service":"flyerclub-shared-mcp","tools":[t["name"] for t in TOOLS],"persistence":"vercel-blob-private","auth_configured":len(TOKEN)>=32,"blob_configured":bool(os.getenv("BLOB_READ_WRITE_TOKEN"))})
        return self.send_json(404,{"error":"not found"})
    def do_POST(self):
        if urlparse(self.path).path not in ("/mcp","/api/index"): return self.send_json(404,{"error":"not found"})
        if len(TOKEN)<32 or not hmac.compare_digest(self.headers.get("Authorization",""),f"Bearer {TOKEN}"): return self.send_json(401,{"error":"unauthorized"})
        try:
            n=int(self.headers.get("Content-Length",0))
            if n>1_000_000: return self.send_json(413,{"error":"body too large"})
            req=json.loads(self.rfile.read(n) or b"{}")
        except Exception: return self.send_json(400,{"error":"parse error"})
        out=rpc(req)
        if out is None: self.send_response(202); self.end_headers(); return
        return self.send_json(200,out)
