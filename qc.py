"""MarkZeroPDF launcher, HTTP API, command line, and stdio MCP adapter."""
import argparse
import base64
import csv
import getpass
import html
import hashlib
import secrets
import socket
from http.cookies import SimpleCookie
import io
import json
import mimetypes
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import os
import re
from pathlib import Path
import sqlite3
import subprocess
import sys
import threading
import urllib.error
import urllib.parse
import urllib.request
import webbrowser

import store
import document_ops
import agent_access as access
import agent_images
import review_agent
import review_evidence
import recovery
import portfolio
import live_activity as live
import workspace_agent
import dictation
import install_speech
import openai_voice
import inference
import claude_models
import decisions
import markups
import layout
import pages
import printing
import distribution
import workspace_lock
import updates
from chatgpt_account import Account
from store import Problem, HOME, STATES, pack

VERSION="0.1.0"
# An optional secret that every request must carry (header, Bearer or cookie). Off unless the person or the app that
# starts the service sets it: the Android app does, because any app on a phone can reach 127.0.0.1.
ACCESS_TOKEN_ENV="MARKZERO_ACCESS_TOKEN"
TOKEN_HEADER="X-MarkZero-Token"
TOKEN_COOKIE="markzeropdf_token"
# Where an outside browser that finished a ChatGPT sign-in sends the person back to (the Android app's own link).
SIGNIN_RETURN_ENV="MARKZERO_SIGNIN_RETURN"
UPLOAD_LIMIT=160*1024*1024                  # the largest request that carries a file. The file travels as base64 inside it,
FILE_LIMIT=(UPLOAD_LIMIT-8192)*3//4
OPENED_BY_HAND="open"   # how the open command names itself to the service, and how the log names it         # four characters for every three bytes, which leaves this much for the file itself.

FIELDS={"review":"string","id":"string","project":"string","name":"string","label":"string","content":"string",
        "comment":"object","changes":"object","version":"integer","comments":"array","dry_run":"boolean","after":"integer",
        "limit":"integer","latest":"boolean","status":"string","scope":"string","owner":"string","ai":"boolean","doc":"string","page":"integer"}
FIELDS.update(token="string",kind="string",message="string",request_id="string",phase="string",timeout="integer",seq="integer")
FIELDS.update(new_id="string",series="string",contents="boolean")
OPS={
 "catalog":("List projects and review IDs. A review whose project is null is a PDF that was opened on its own, without a project.",[],[]),
 "project_create":("Create a project with optional information and instructions.",["name"],["id","details"]),
 "review_create":("Create a named submittal review within a project.",["project","name"],["id","details"]),
 "project_delete":("Delete a project for good, for example one created by mistake or a finished job that is no longer wanted. An empty project is deleted directly. One that has reviews is refused with a count of what it holds: pass contents=true to delete every review in it with their sources, comments, markups, measurements, hand-off chats and history. Refused while a hand-off in it is being worked on. This cannot be undone; only a line in the workspace log, with the names and counts, stays.",["id"],["contents"]),
 "review_delete":("Delete one review for good and leave its project in place. An empty review is deleted directly. One that holds sources, comments or markups is refused with their counts: pass contents=true to delete them, the hand-off chats and the history with it. Refused while a hand-off in it is being worked on. This cannot be undone.",["review"],["contents"]),
 "sources_list":("List source files, page geometry and revision hashes.",["review"],[]),
 "source_get":("Read one source record. Download its bytes at GET /file/{review}/{id}.",["review","id"],[]),
 "pdf_open":("Open a PDF on its own, without a project. Every new upload or distinct path gets a separate review. The same PDF opened again via its original absolute path resumes that review. Use pdf_matches then pass resume with an explicitly chosen review ID to reopen a saved copy. This never changes its destination. id creates a new review. Use review_delete to remove it.",["name","content"],["id","path","resume"]),
 "pdf_matches":("Find independent reviews matching uploaded bytes. A match is not proof of identity. Never resume without user intent or verified file identity.",["sha256"],[]),
 "source_add":("Upload an immutable source revision as base64. Supply PDF, image, email, workbook or note.",["review","name","content"],["id","label"]),
 "source_remove":("Remove a source from a review, for example a PDF added by mistake. Refused while comments are pinned on it: move or delete them first. Pass markups=true to delete the markups, measurements and sheet scales drawn on it along with it; without that a source that has markups is refused. The removal is logged, and the file's stored bytes are deleted once nothing else uses them.",["review","id"],["markups"]),
 "pdf_import":("Import native PDF markups, including graphics-only items for visual review. Defaults to dry run.",["review","id"],["dry_run"]),
 "comments_list":("Find comments in a review. query searches the same text as the register, including ID, title and notes. Combine with exact filters; use page=null for off-sheet comments. Offset and limit apply after filtering.",["review"],["query","status","owner","ai","scope","doc","page","offset","limit"]),
 "comment_get":("Read one comment and its current version.",["review","id"],[]),
 "comment_create":("Create a sheet pin or a miscellaneous comment. Set comment.text. Optional doc/page and normalized x/y.",["review","comment"],[]),
 "comment_update":("Edit with the current version. Claimed agent edits require a token. Return proposals using work_ask for a reviewer's final response and disposition.",["review","id","version","changes"],["token"]),
 "comment_renumber":("Change the actual comment ID and displayed pin number, including a manually placed pin. Supply its current version and exactly one of new_id (the requested number) or series (allocate the next number in that review's sequence). Returns the updated comment. Supply your claim token on an active hand-off.",["review","id","version"],["new_id","series","token"]),
 "comment_delete":("Delete a review comment and its pin using its current saved version. Accepts pinned and off-sheet comments. Supply your claim token for an active hand-off. To remove only the marker and keep the comment, use comment_update with x and y set to null.",["review","id","version"],["token"]),
 "work_list":("Find hand-offs. Poll phase=queued, ai=true for new work and late replies. Also returns working, needs_input, and idle chats if unfiltered.",["review"],["phase","ai"]),
 "work_claim":("Atomically claim a queued hand-off. Keep the returned token and pass it to chat_list or handoff_context to receive instructions. Heartbeat every 40 seconds while actually working.",["review","id"],["kind"]),
 "work_heartbeat":("Renew your two-minute work lease with the same actor and token. Stop after a question or when work stops.",["review","id","token"],[]),
 "work_release":("Stop working and return this hand-off to the ready queue.",["review","id","token"],[]),
 "work_ask":("Post a blocking question or decision request in AI Agent Chat and release the claim. Wait using chat_wait after the returned seq.",["review","id","token","message"],["request_id"]),
 "chat_list":("Read up to 250 messages in this comment's hand-off chat, oldest first. Continue after the last seq. The assigned agent should pass its active claim token to receive the messages. Each row includes its deletion eligibility.",["review","id"],["after","token"]),
 "chat_delete":("Delete one pending instruction from a comment's AI Agent Chat using its original message seq from chat_list. Received instructions and worker replies are protected. Only the named message is removed.",["review","id","seq"],[]),
 "chat_post":("Post a human reply, or an agent update using its claim token. A human answer to a pending question requeues the hand-off. Supply request_id to retry safely.",["review","id","message"],["token","request_id"]),
 "chat_wait":("Wait up to 30 seconds for chat messages newer than after. Pass an active agent claim token, or wait under the same external identity after your own work_ask question, to receive messages. Re-claim after a released question before working.",["review","id","after"],["timeout","token"]),
 "comments_import":("Preview or atomically import comments with stable IDs. Existing IDs are never overwritten.",["review","comments"],["dry_run"]),
 "events_list":("Read human and agent history. Page forward with after=last seq. latest=true returns newest first.",["review"],["id","after","limit","latest"])}

OPS.update(
 handoff_context=("Read a comment, complete hand-off chat, linked comments, project and source inventory together. The assigned agent should pass its active claim token to receive the messages.",["review","id"],["token"]),
 source_read=("Inspect a marked page or supporting file. A PDF page image shows the original annotations and the team's markups drawn in MarkZeroPDF, and the result lists those markups with their IDs. Set markups to false to see the sheet as uploaded. Continue long text or worksheet rows with offset.",["review","id"],["page","offset","sheet","crop","markups"]),
 source_find=("Find words printed on a PDF source and return where they are. Each match has its page, a box [left,top,right,bottom] and corner quad as page fractions, ready to use for a pin or markup. Omit page to search every sheet. Lettering plotted as linework has no selectable text and returns no matches.",["review","id","query"],["page"]),
 review_sync=("Read a consistent review snapshot. With a current event cursor, return active leases only.",["review"],["after"]))
FIELDS.update(offset="integer",sheet="string",crop="array",query="string",markups="boolean",markup="object",render="boolean")
FIELDS.update(actions="array",scale="object",pages="array",all_pages="boolean",to="string")
OPS.update(markups.OPS)
OPS["pdf_thumbnail"]=("Return a 384-pixel preview of the current PDF page with all saved markup appearances.",["review","id","page"],[])
OPS["document_state"]=("Read the content revision for an editable drawing. Pass it as expected on guarded operations.",["review","id"],[])
OPS["pdf_annotations"]=("Inspect editable and locked annotations on the current PDF with stable drawing references and a content revision. Only choose mode=source to explicitly inspect the original embedded annotations, including items later deleted.",["review","id"],["mode"])
OPS["pdf_import"][2].extend(["expected","mode"])
OPS["comments_import"][2].extend(["id","expected"])
FIELDS["details"]="object"
FIELDS.update(from_review="string",ids="array",expected="string")
OPS.update(portfolio.OPS)
OPS.update(layout.OPS)
FIELDS.update(module="string",row="integer",position="integer",areas="object",floating="object",hidden="array",collapsed="array",locked="array",sizes="object")
OPS[live.FOCUS]=live.SPEC
FIELDS.update(mode="string",action="string",field="string",text="string",x="number",y="number")
FIELDS.update({k:v["type"] for k,v in live.VIEW_PROPERTIES.items()})
OPS.update(pages.OPS)
OPS["pdf_saved"][2].append("expected")
OPS["pages_extract"]=("Extract selected pages as base64 PDF. mode=current keeps edits; clean removes review annotations (not redaction); source explicitly includes original annotations on these pages including deleted items. pins includes comment pins in current mode only.",["review","id","pages"],["markups","mode","pins"])
FIELDS["pins"]="boolean"
FIELDS.update(resume="string",order="array",at="integer",from_id="string",unpin="boolean",edit="integer",path="string",replace="boolean",sha256="string",save_as="boolean")
OPS.update(document_ops.OPS)
FIELDS.update(document_ops.FIELDS)
OPS.update(printing.OPS)
FIELDS.update(printer="string",settings="object",job="string")

def fields_schema(edit=False):
    props={k:{"type":"string"} for k in ("title","text","owner","due","notes","response","scope","doc","reviewer","location")}
    props.update(ai={"type":"boolean"},status={"type":"string","enum":list(STATES)},linked={"type":"array","items":{"type":"string"}},
                 page={"type":["integer","null"]},x={"type":["number","null"],"minimum":0,"maximum":1},y={"type":["number","null"],"minimum":0,"maximum":1})
    if not edit: props.update(id={"type":"string"},meta={"type":"object"})
    return {"type":"object","properties":props,"required":[] if edit else ["text"],"additionalProperties":False}
def schema(name):
    _,req,opt=OPS[name]; props={k:{"type":FIELDS[k]} for k in req+opt}
    if name=="pages_extract":props["mode"]["enum"]=["current","clean","source"]
    if name==live.FOCUS:props.update(live.VIEW_PROPERTIES);props["action"]["enum"]=["view","draft","finish","cancel"];props["field"]["enum"]=sorted(live.FIELDS)
    if "changes" in props: props["changes"]=fields_schema(True)
    if "ids" in props:props["ids"]["items"]={"type":"string"}
    if "details" in props:
        props["details"]={"type":"object","additionalProperties":False,"properties":{k:{"type":"string"} for k in portfolio.FIELDS[name.split("_")[0]]}}
    if "crop" in props: props["crop"].update(items={"type":"number","minimum":0,"maximum":1},minItems=4,maxItems=4)
    if "comment" in props: props["comment"]=fields_schema()
    if "comments" in props: props["comments"]["items"]=fields_schema()
    if "status" in props: props["status"]["enum"]=list(STATES)
    if name=="comments_list":props["page"]["type"]=["integer","null"]
    if "phase" in props: props["phase"]["enum"]=["queued","working","needs_input","idle"]
    if "kind" in props: props["kind"]["enum"]=["agent","human"]
    if "timeout" in props:props["timeout"].update(minimum=0,maximum=30)
    if name=="chat_delete":props["seq"].update(minimum=1,description="The original message sequence returned by chat_list.")
    if name=="source_find":props["page"]["minimum"]=1
    if name in document_ops.OPS:document_ops.schema(name,props)
    if name in markups.OPS:markups.adjust_schema(name,props)
    if name in layout.OPS:layout.adjust_schema(name,props)
    if name in pages.OPS:pages.adjust_schema(name,props)
    if name in printing.OPS:printing.adjust_schema(name,props)
    if name=="pdf_open":props["path"]["description"]="Full path of the file on this computer, so that pdf_save can save the PDF back to it."
    if name=="source_remove":props["markups"]["description"]="true to delete the markups, measurements and sheet scales on the source with it."
    if name=="project_delete":props["contents"]["description"]="true to delete the reviews in the project and everything recorded in them. Only after the user has agreed to lose them."
    if name=="review_delete":props["contents"]["description"]="true to delete the sources, comments and markups in the review with it. Only after the user has agreed to lose them."
    result={"type":"object","properties":props,"required":req,"additionalProperties":False}
    if name=="comment_renumber":
        props["id"]["description"]="The existing comment or pin number."
        props["new_id"]["description"]="Exact replacement number requested by the user."
        props["series"]["description"]="Numbering prefix, including its separator, such as PL-. Allocates the next number from that review."
        result["oneOf"]=[{"required":["new_id"]},{"required":["series"]}]
    return result
def openapi():
    return {"openapi":"3.1.0","info":{"title":"MarkZeroPDF","version":VERSION},"paths":{
        "/api/"+n:{"post":{"operationId":n,"summary":d[0],"parameters":[{"in":"header","name":"X-Actor","required":n in store.WRITES,"schema":{"type":"string"}},{"in":"header","name":"X-Agent-Session","description":"Stable identifier for this external agent run.","schema":{"type":"string"}},{"in":"header","name":"X-Client","description":"Client or integration name.","schema":{"type":"string"}}],
            "requestBody":{"required":True,"content":{"application/json":{"schema":schema(n)}}},
            "responses":{"200":{"description":"JSON result"},"400":{"description":"Invalid input"},"409":{"description":"Version or identifier conflict"}}}} for n,d in OPS.items()}}
def output(rows,fmt):
    if fmt=="json":return pack(rows).encode()
    if fmt=="jsonl":return "".join(pack(r)+"\n" for r in rows).encode()
    keys=["id","title","text","status","response","notes","owner","ai","scope","doc","page","x","y","location","reviewer","version","linked","meta","due"]
    def values(row):
        return [pack(row[k]) if isinstance(row.get(k),(list,dict)) else row.get(k,"") for k in keys]
    if fmt=="xlsx":
        try: import openpyxl
        except ImportError: raise Problem("Install openpyxl to export Excel",422)
        wb=openpyxl.Workbook(); ws=wb.active;ws.title="Review comments";ws.append(keys)
        for row in rows:
            ws.append(values(row))
            for cell in ws[ws.max_row]:
                if cell.data_type=="f": cell.data_type="s"
        ws.freeze_panes="D2";ws.auto_filter.ref=ws.dimensions
        for col,width in {"A":16,"B":32,"C":75,"D":18,"E":55,"F":48,"G":24,"H":10,"I":25,"J":18}.items():ws.column_dimensions[col].width=width
        buf=io.BytesIO();wb.save(buf);return buf.getvalue()
    raise Problem("Unknown export format")

def valid_token(token):
    """An access token is 16 to 512 characters that travel unchanged in a header and a cookie."""
    if not isinstance(token,str) or not re.fullmatch(r"[A-Za-z0-9._~-]{16,512}",token):
        raise ValueError("The access token must be 16 to 512 letters, digits, dots, dashes, underscores or tildes.")
    return token

def access_token(file=None):
    """The access token the service is to require: from the file named, else from MARKZERO_ACCESS_TOKEN, else none."""
    if file:
        return valid_token(Path(file).read_text(encoding="utf-8").strip())
    value=os.environ.get(ACCESS_TOKEN_ENV,"").strip()
    return valid_token(value) if value else None

class LocalServer(ThreadingHTTPServer):
    request_queue_size=64
    allow_reuse_address=os.name!="nt"
    access_token=None        # when set, every request must carry it; see Handler.token_ok

    def server_bind(self):
        if os.name=="nt":
            self.socket.setsockopt(socket.SOL_SOCKET,socket.SO_EXCLUSIVEADDRUSE,1)
        super().server_bind()

    def __init__(self,*args,access_token=None):
        self.slots=threading.BoundedSemaphore(48)
        if access_token is not None:self.access_token=valid_token(access_token)
        self.access=access.Access(self.access_token)
        super().__init__(*args)

    def process_request(self,request,address):
        if self.slots.acquire(blocking=False):
            try:return super().process_request(request,address)
            except BaseException:
                self.slots.release()
                raise
        try:request.sendall(b"HTTP/1.0 503 Service Unavailable\r\nRetry-After: 2\r\nContent-Length: 0\r\n\r\n")
        finally:self.shutdown_request(request)

    def process_request_thread(self,request,address):
        try:super().process_request_thread(request,address)
        finally:self.slots.release()

class BrowserAccounts:
    def __init__(self):
        self.lock=threading.Lock()
        self.accounts={}
        self.install=Account()

    def get(self,session):
        with self.lock:
            digest=hashlib.sha256(session.encode()).hexdigest()
            if digest not in self.accounts:
                state=self.install.read()
                if not self.install.path.exists():self.install.save(state)
                self.accounts[digest]=Account(self.install.path.parent/"browsers"/(digest+".bin"),state["host"])
            return self.accounts[digest]

    def awaiting(self,state):
        """The account of this service that started the sign-in with this state, or None."""
        with self.lock:accounts=list(self.accounts.values())
        return next((a for a in accounts if a.awaits(state)),None)

BROWSER_ACCOUNTS=BrowserAccounts()
WORKSPACE_ASSISTANT=workspace_agent.WorkspaceAssistant(OPS,schema)

class Handler(BaseHTTPRequestHandler):
    timeout=120
    def log_message(self,*args): pass
    def reply(self,body,ctype="application/json; charset=utf-8",status=200,attachment=None,cache=None,revision=None):
        if not isinstance(body,bytes):body=pack(body).encode()
        self.send_response(status);self.send_header("Content-Type",ctype);self.send_header("Content-Length",str(len(body)))
        self.send_header("X-Content-Type-Options","nosniff");self.send_header("Cache-Control",cache or ("no-store" if "vendor/" not in self.path else "private,max-age=3600"))
        self.send_header("Referrer-Policy","no-referrer")
        if getattr(self,"new_session",None):
            self.send_header("Set-Cookie",self.session_cookie()+"="+self.new_session+"; Path=/; HttpOnly; SameSite=Lax; Max-Age=2592000")
        if hasattr(self,"owner_cookie"):
            age=2592000 if self.owner_cookie else 0
            self.send_header("Set-Cookie",self.owner_name()+"="+self.owner_cookie+"; Path=/; HttpOnly; SameSite=Strict; Max-Age="+str(age))
        if revision:self.send_header("X-MarkZero-Revision",revision)
        if attachment:self.send_header("Content-Disposition","attachment; filename*=UTF-8''"+urllib.parse.quote(attachment))
        self.end_headers();self.wfile.write(body)
    def handle_error(self,e):
        if isinstance(e,(ConnectionResetError,ConnectionAbortedError,BrokenPipeError)):return
        if isinstance(e,sqlite3.IntegrityError):e=Problem("Duplicate ID or missing parent project/review",409)
        if isinstance(e,sqlite3.OperationalError) and any(word in str(e).lower() for word in ("locked","busy")):
            # Another program held the database past the wait limit.
            e=store.busy()
        if isinstance(e,(KeyError,ValueError,TypeError)):e=Problem(str(e))
        if not isinstance(e,Problem):
            print(repr(e),file=sys.stderr);e=Problem("Internal service error",500)
        self.reply({"error":str(e)},status=e.status)
    def owner_name(self):
        return "mz_owner_"+instance_id()
    def token_ok(self):
        given=self.headers.get(TOKEN_HEADER) or ""
        auth=self.headers.get("Authorization") or ""
        if not given and auth[:7].lower()=="bearer ":given=auth[7:].strip()
        try:cookies=SimpleCookie(self.headers.get("Cookie",""))
        except Exception:cookies={}
        def read(name):return cookies[name].value if name in cookies else ""
        self.given=given
        self.owner=read(self.owner_name())
        self.trust,self.grant=self.server.access.resolve(given,read(TOKEN_COOKIE),self.owner)
        return bool(self.trust)
    def require_token(self):
        if not self.token_ok():raise Problem("Unlock MarkZeroPDF or connect with a valid access key.",401)
    def outside_sign_in(self,url):
        """A ChatGPT sign-in that ends in a browser outside the app, which has no access token: the Android app opens
        OpenAI's page in the phone's browser. Only the answer to a sign-in this service started, named by its one-time
        state, is taken; anything else is refused like any request without the token."""
        query=dict(urllib.parse.parse_qsl(url.query))
        account=BROWSER_ACCOUNTS.awaiting(query.get("state",""))
        if account is None:raise Problem("This MarkZeroPDF service needs its access token.",401)
        try:
            account.finish(query)
            message="Your ChatGPT account is connected. Go back to MarkZeroPDF to use it."
        except Problem as e:message=str(e)
        back=os.environ.get(SIGNIN_RETURN_ENV,"").strip()
        link='<p><a class="back" href="'+html.escape(back)+'">Return to MarkZeroPDF</a></p>' if back else "<p>You can close this page.</p>"
        body=('<!doctype html><meta charset="utf-8"><meta name="viewport" content="width=device-width, initial-scale=1"><title>MarkZeroPDF</title>'
              '<style>body{font:16px system-ui,sans-serif;margin:0;display:grid;place-items:center;min-height:100vh;background:#f4f4f2;color:#111}'
              'main{max-width:28rem;padding:2rem;text-align:center}.back{display:inline-block;padding:.8rem 1.4rem;border-radius:8px;background:#111;color:#fff;text-decoration:none}</style>'
              '<main><h1>MarkZeroPDF</h1><p>'+html.escape(message)+'</p>'+link+'</main>')
        return self.reply(body.encode(),"text/html; charset=utf-8")
    def local(self):
        allowed={f"127.0.0.1:{self.server.server_port}",f"localhost:{self.server.server_port}"}
        forwarded=os.environ.get("MARKZERO_FORWARD_PORT","")
        if forwarded.isdigit() and 0<int(forwarded)<65536:
            allowed.update({f"127.0.0.1:{forwarded}",f"localhost:{forwarded}"})
        if self.headers.get("Host") not in allowed: raise Problem("Use the local service address",403)
        origin=self.headers.get("Origin")
        if origin and origin not in {"http://"+x for x in allowed}: raise Problem("Invalid browser origin",403)
    def do_POST(self):
        try:
            self.local();op=self.path.removeprefix("/api/")
            ok=self.token_ok()
            opening=op=="pdf_open" and not self.server.access_token and not ok and self.given.startswith("mzo_") and access.storage().exists()
            if not ok and not opening and not (op=="connections_unlock" and not self.given and not self.server.access_token):
                raise Problem("Unlock MarkZeroPDF or connect with a valid access key.",401)
            internal=access.PRIVATE|{"chatgpt_status","chatgpt_login","chatgpt_logout","chatgpt_models","chatgpt_run","chatgpt_test","export_view","agent_access"}|install_speech.PRIVATE|openai_voice.PRIVATE|workspace_agent.PRIVATE|inference.PRIVATE|claude_models.PRIVATE|decisions.PRIVATE|updates.PRIVATE
            if self.grant and op not in access.tools(self.grant):raise Problem("That operation is outside this connection’s permissions.",403)
            if not self.path.startswith("/api/") or op not in OPS.keys()|internal:raise Problem("Unknown operation",404)
            if self.headers.get_content_type()!="application/json":raise Problem("Send application/json",415)
            count=int(self.headers.get("Content-Length","0"))
            limit=4*1024*1024
            if op in {"source_add","pdf_open","comments_import","pages_insert"}:limit=UPLOAD_LIMIT
            elif op=="assistant_attach":limit=46*1024*1024
            elif op in {"stamp_add","image_add"}:limit=4*((markups.MAX_STAMP_BYTES+2)//3)+8192
            elif op in {"markup_create","markup_update"}:limit=8*1024*1024
            elif op=="markup_batch":limit=32*1024*1024
            elif op=="voice_transcribe":
                # Base64 uses four characters per three input bytes. Allow room for the JSON envelope.
                limit=4*((dictation.MAX_AUDIO_BYTES+2)//3)+8192
            if not 0<count<=limit:raise Problem("Request body is empty or exceeds the operation size limit",413)
            p=store.obj(json.loads(self.rfile.read(count)))
            if opening and not access.consume_ticket(self.given,p):raise Problem("The local file request expired.",401)
            if op in internal:
                if self.headers.get("Origin")!="http://"+self.headers.get("Host",""):
                    raise Problem("Open this control in the local MarkZeroPDF dashboard.",403)
                return self.dashboard(op,p)
            _,req,opt=OPS[op]
            if set(p)-set(req+opt) or set(req)-set(p):raise Problem("Invalid parameters. See /openapi.json")
            client=self.headers.get("X-Client","api")[:50];actor=urllib.parse.unquote(self.headers.get("X-Actor",""))
            if self.grant:
                access.authorize(self.grant,op,p)
                client="mcp"
                actor=self.grant["name"]+" · "+self.grant["id"][:6]
            def perform():
                if op=="source_read":return review_evidence.page_read(**p)
                if op=="source_find":return review_evidence.find_text(**p)
                if op=="handoff_context":return review_evidence.context(**p,actor=actor,client=client)
                return store.execute(op,p,client,actor)
            def execute():
                with store.guard_review(self.grant):
                    result=perform()
                    return access.filtered(self.grant,op,result) if self.grant else result
            same_origin=self.headers.get("Origin")=="http://"+self.headers.get("Host","")
            dashboard=client=="dashboard" and same_origin
            if not same_origin and client=="dashboard":client="api"
            if op=="review_decide" and not dashboard:raise Problem("Record decisions in the local review panel.",403)
            if dashboard and op!=live.FOCUS:return self.reply(execute())
            # A file the person opens from Windows is their own doing, like a click on the screen. It is not
            # announced as an agent's step, so the windows that are open stay on what they show.
            if client==OPENED_BY_HAND and op=="pdf_open":return self.reply(execute())
            if same_origin and client=="Browser agent" and op=="chat_list" and self.headers.get("X-Chat-View")=="sync":
                # This tab follows the comment already on screen. Deliver its thread without
                # broadcasting the automatic refresh as a new navigation by the operator.
                return self.reply(execute())
            who=live.identity(client,actor or client,self.headers.get("X-Agent-Session"))
            with store.guard_review(self.grant):self.reply(live.observe(who,op,p,execute))
        except Exception as e:self.handle_error(e)
    def session_cookie(self):
        return f"markzeropdf_session_{self.server.server_port}"

    def account(self,create=False):
        if self.headers.get("Host")!=f"127.0.0.1:{self.server.server_port}":
            raise Problem("Use the local 127.0.0.1 address for assistant settings.",403)
        cookies=SimpleCookie(self.headers.get("Cookie",""))
        session=cookies.get(self.session_cookie())
        if session and re.fullmatch(r"[A-Za-z0-9_-]{43}",session.value):return BROWSER_ACCOUNTS.get(session.value)
        if not create:raise Problem("Open assistant connections in this browser first.",403)
        self.new_session=secrets.token_urlsafe(32)
        return BROWSER_ACCOUNTS.get(self.new_session)

    def dashboard(self,op,p):
        if op in access.PRIVATE:
            if store.android() and (not self.server.access_token or self.trust!="owner" or
                                    op not in access.INBOX|{"connections_status","connections_issue","connections_revoke"}):
                raise Problem("Manage connections only from the authenticated MarkZeroPDF app.",403)
            if op=="connections_protect" and not self.trust:raise Problem("Unlock the workspace first.",403)
            value,cookie=self.server.access.control(op,p,self.owner)
            if cookie is not None:self.owner_cookie=cookie
            return self.reply(value)
        if op=="agent_access":return self.reply(agent_access(self.server.server_port, managed=bool(self.server.access_token and self.trust=="owner")))
        if op in updates.PRIVATE:return self.reply(updates.operation(op,p))
        if op in install_speech.PRIVATE:
            self.account()    # only a browser that has opened the connections on this computer starts a download
            return self.reply(install_speech.operation(op))
        if op in openai_voice.PRIVATE:return self.reply(openai_voice.audio_operation(self.account(),op,p))
        if op in claude_models.PRIVATE:return self.reply(claude_models.operation(self.account(),op,p))
        if op in decisions.PRIVATE:return self.reply(decisions.settings(self.account(),op,p))
        if op in inference.PRIVATE:
            acc=self.account(create=op=="inference_status")
            if op in {"inference_status","inference_save","inference_select","inference_remove"}:
                return self.reply(inference.settings(acc,op,p))
            session=inference.resolve(acc,p.get("provider"))
            if op=="inference_models":return self.reply(session.models())
            if op=="inference_test":
                result=session.test(store.string(p.get("model"),"model",True,200)) if isinstance(session,inference.Connection) else review_agent.verify_connection(session)
                return self.reply(result)
            return self.reply(review_agent.start(p["review"],p["id"],p["model"],session,p.get("effort","default")),status=202)
        if op in workspace_agent.PRIVATE:
            acc=self.account(create=op in ("assistant_list","assistant_new"))
            actor=urllib.parse.unquote(self.headers.get("X-Actor","")) or getpass.getuser()
            if op=="assistant_send":acc=inference.resolve(acc,p.get("provider"))
            return self.reply(WORKSPACE_ASSISTANT.endpoint(op,p,acc,actor))
        acc=self.account(create=op=="chatgpt_status") if op.startswith("chatgpt_") else None
        if op=="chatgpt_status":return self.reply(acc.status())
        if op=="chatgpt_login":
            callback=f"http://127.0.0.1:{self.server.server_port}/auth/callback"
            return self.reply(acc.start(callback,p.get("profile","")))
        if op=="chatgpt_logout":return self.reply(acc.logout())
        if op=="chatgpt_models":return self.reply(acc.models())
        if op=="chatgpt_test":return self.reply(review_agent.verify_connection(acc))
        if op=="chatgpt_run":return self.reply(review_agent.start(p["review"],p["id"],p["model"],acc,p.get("effort","default")),status=202)
        ids=p.get("ids")
        if not isinstance(ids,list) or any(not isinstance(id,str) for id in ids):raise Problem("Choose comment IDs to export.")
        rows={r["id"]:r for r in store.execute("comments_list",{"review":p["review"]})}
        if set(ids)-rows.keys():raise Problem("The register changed. Refresh before exporting.",409)
        return self.reply(output([rows[k] for k in dict.fromkeys(ids)],"xlsx"),
                          "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",attachment=p["review"]+"-view.xlsx")
    def external_reader(self):
        return live.identity(self.headers.get("X-Client","api"),urllib.parse.unquote(self.headers.get("X-Actor","")) or "API",self.headers.get("X-Agent-Session"))

    def do_GET(self):
        try:
            self.local();url=urllib.parse.urlsplit(self.path);parts=urllib.parse.unquote(url.path).strip("/").split("/")
            if not self.token_ok():
                if parts==["auth","callback"]:return self.outside_sign_in(url)
                if not self.server.access_token and not self.given:
                    if parts==[""]:return self.reply((store.ASSETS/"locked.html").read_bytes(),"text/html; charset=utf-8")
                    if parts==["unlock.js"]:return self.reply((store.ASSETS/"unlock.js").read_bytes(),"text/javascript")
                    if parts==["health"]:return self.reply({"service":"markzeropdf","version":VERSION,"instance":instance_id(),"locked":True})
                    if parts==["ready"]:return self.reply({"ready":True,"locked":True})
                raise Problem("This MarkZeroPDF service needs its access token.",401)
            if parts==["capabilities"]:
                names=sorted(access.tools(self.grant) if self.grant else OPS.keys()-{"review_decide"})
                return self.reply(dict(operations=names,review=self.grant["review"] if self.grant else None,role=self.grant["role"] if self.grant else "owner"))
            if self.grant:
                if parts==["openapi.json"]:
                    spec=openapi()
                    spec["paths"]={k:v for k,v in spec["paths"].items() if k.split("/")[-1] in access.tools(self.grant)}
                    return self.reply(spec)
                access.allow_download(self.grant,parts)
            with store.guard_review(self.grant):return self.download_or_asset(parts,url)
        except Exception as e:self.handle_error(e)
    def download_or_asset(self,parts,url):
        try:
            if parts==["live-activity"]:
                q=urllib.parse.parse_qs(url.query);after=max(0,int(q.get("after",["0"])[0]))
                return self.reply(live.feed.page(after,q.get("instance",[""])[0]))
            if parts==["health"]:return self.reply({"service":"markzeropdf","version":VERSION,"instance":instance_id()})
            if parts==["ready"]:
                with store.connection() as db:
                    for table in ("projects","reviews","comments","events","work_claims"):
                        db.execute("SELECT 1 FROM "+table+" LIMIT 1")
                    for row in db.execute("SELECT body FROM sources UNION ALL SELECT body FROM stamps"):
                        s=json.loads(row[0]);path=store.DATA/"files"/s["sha256"]
                        if not path.is_file() or path.stat().st_size!=s["size"]:raise Problem("Source storage is incomplete",503)
                return self.reply({"ready":True})
            if parts==["auth","callback"]:
                try:
                    self.account().finish(dict(urllib.parse.parse_qsl(url.query)))
                    message="Your ChatGPT account is connected."
                except Problem as e:message=str(e)
                body='<meta charset="utf-8"><meta name="viewport" content="width=device-width, initial-scale=1"><link rel="stylesheet" href="/style.css"><main class="auth-result"><h1>MarkZeroPDF</h1><p>'+html.escape(message)+'</p><a href="/">Return to MarkZeroPDF</a></main>'
                return self.reply(body.encode(),"text/html; charset=utf-8")
            if parts==["openapi.json"]:return self.reply(openapi())
            if parts==["guide"]:return self.reply((HOME/("GUIDE.md" if (HOME/"GUIDE.md").is_file() else "README.md")).read_bytes(),"text/plain; charset=utf-8")
            if parts==["identity"]:return self.reply({"name":getpass.getuser(),"file_limit":FILE_LIMIT})
            if len(parts)==3 and parts[0]=="file":
                s=store.execute("source_get",dict(review=parts[1],id=parts[2]))
                ext=Path(s["name"]).suffix.lower()
                typ={".pdf":"application/pdf",".png":"image/png",".jpg":"image/jpeg",".jpeg":"image/jpeg",".md":"text/plain; charset=utf-8"}.get(ext,"application/octet-stream")
                reviewer_browser=self.headers.get("Sec-Fetch-Mode") and not self.headers.get("X-Agent-Session") and not self.headers.get("X-Actor")
                read=lambda:(store.DATA/"files"/s["sha256"]).read_bytes()
                raw=read() if reviewer_browser else live.observe(self.external_reader(),"file_open",dict(review=parts[1],id=parts[2]),read)
                if ext==".pdf" and url.query=="background":
                    import native_pdf
                    raw=native_pdf.background(s,raw)
                return self.reply(raw,typ,attachment=s["name"] if typ=="application/octet-stream" or url.query=="download" else None)
            if len(parts)==3 and parts[0]=="export":
                rev,fmt=parts[1:];store.key(rev)
                if fmt=="jsonl":
                    rows=[];after=0
                    while True:
                        lot=store.execute("events_list",dict(review=rev,after=after,limit=1000))
                        if not lot:break
                        rows.extend(lot);after=lot[-1]["seq"]
                else:rows=store.execute("comments_list",dict(review=rev))
                payload=output(rows,fmt)
                if not self.headers.get("Sec-Fetch-Mode") or self.headers.get("X-Actor"):
                    live.feed.publish(self.external_reader(),"export_review","viewed",{"review":rev,"mode":"register"})
                return self.reply(payload,{"xlsx":"application/vnd.openxmlformats-officedocument.spreadsheetml.sheet","json":"application/json","jsonl":"application/x-ndjson"}.get(fmt,"application/octet-stream"),attachment=rev+"."+fmt)
            if len(parts)==2 and parts[0]=="stamp":
                # A stamp ID is derived from the image bytes, so the picture behind a URL never changes.
                raw,typ=markups.stamp_file(parts[1])
                return self.reply(raw,typ,cache="private,max-age=31536000,immutable")
            if (len(parts) in (2,3) and parts[0]=="takeoff") or (len(parts)==2 and parts[0]=="delivery"):
                import delivery
                with store.connection() as db,store.share_transaction(db):
                    name,raw,kind=delivery.download(db,parts,urllib.parse.parse_qs(url.query))
                return self.reply(raw,kind,attachment=name)
            if len(parts)==3 and parts[0]=="markup-pdf":
                q=urllib.parse.parse_qs(url.query)
                chosen=lambda k:q.get(k,["0"])[0] in ("1","true")
                with store.connection() as db,store.share_transaction(db):
                    revision=store.document_revision(db,parts[1],parts[2])
                    name,raw,_=markups.export_pdf(store.key(parts[1]),store.key(parts[2]),flatten=chosen("flatten"),pins=chosen("pins"),mode=q.get("mode",["current"])[0])
                if not self.headers.get("Sec-Fetch-Mode") or self.headers.get("X-Actor"):
                    live.feed.publish(self.external_reader(),"markup_export","viewed",{"review":parts[1],"doc":parts[2]})
                return self.reply(raw,"application/pdf",attachment=name,revision=revision)
            if len(parts)==3 and parts[0]=="pages-pdf":
                # Some pages of a PDF as a new file, the way Extract Pages makes one.
                q=urllib.parse.parse_qs(url.query);rev,doc=store.key(parts[1]),store.key(parts[2])
                count=len(store.execute("source_get",dict(review=rev,id=doc))["pages"])
                made=store.execute("pages_extract",dict(review=rev,id=doc,pages=pages.parse_pages(q.get("pages",[""])[0],count),mode=q.get("mode",["clean" if q.get("markups",["1"])[0] in ("0","false") else "current"])[0],pins=q.get("pins",["0"])[0] in ("1","true")))
                if not self.headers.get("Sec-Fetch-Mode") or self.headers.get("X-Actor"):
                    live.feed.publish(self.external_reader(),"pages_extract","viewed",{"review":rev,"doc":doc})
                return self.reply(base64.b64decode(made["content"]),"application/pdf",attachment=made["name"])
            if parts==["program-copy"]:
                # The program alone, for a teammate: no projects, documents, chats or saved connections.
                name,raw=distribution.shareable(VERSION)
                return self.reply(raw,"application/zip",attachment=name)
            root=store.ASSETS
            if parts==[""] and self.headers.get("Host")==f"localhost:{self.server.server_port}":
                self.send_response(302);self.send_header("Location",f"http://127.0.0.1:{self.server.server_port}/")
                self.end_headers();return
            file=(root/("/".join(parts) if parts!=[""] else "index.html")).resolve()
            if not file.is_relative_to(root) or not file.is_file():raise Problem("File not found",404)
            self.reply(file.read_bytes(),{".mjs":"text/javascript",".js":"text/javascript",".css":"text/css",".html":"text/html; charset=utf-8",".wasm":"application/wasm",".ico":"image/x-icon",".png":"image/png",".svg":"image/svg+xml"}.get(file.suffix,mimetypes.guess_type(str(file))[0] or "application/octet-stream"))
        except Exception as e:self.handle_error(e)

def agent_access(port, *, managed=False):
    """How an agent on this computer reaches this running copy: its address, and commands that name this copy's own files.

    The paths differ between a source folder and the installed Windows app, so the program states them itself."""
    url=f"http://127.0.0.1:{port}"
    if store.android():
        # Same-device clients can use a separate, scoped REST grant. The
        # WebView owner credential and desktop commands must never be shared.
        if not managed:
            return {"url":url,"operations":len(OPS),"available":False,
                    "note":"Use the authenticated Android app or connect on a computer."}
        return {"url":url,"operations":len(OPS),"available":True,"platform":"android",
                "rest":f"POST {url}/api/<operation> with a JSON body, Content-Type: application/json and Authorization: Bearer <agent key>. Read allowed operations at GET {url}/openapi.json with the same key."}
    python=Path(sys.executable)
    # The windowed interpreter has no input or output streams, and an MCP client talks over exactly those.
    if python.name.lower()=="pythonw.exe" and python.with_name("python.exe").is_file():python=python.with_name("python.exe")
    program=[str(python),"-B",str(Path(__file__).resolve())]
    connect=["--url",url]
    return {"url":url,"operations":len(OPS),
            "mcp":{"mcpServers":{"markzeropdf":{"command":program[0],"args":program[1:]+["mcp","--actor","AI Agent"]+connect}}},
            "cli":subprocess.list2cmdline(program+["call","catalog"]+connect),
            "tools":subprocess.list2cmdline(program+["tools"]+connect),
            "rest":f"POST {url}/api/<operation>  with a JSON body, Content-Type: application/json and an X-Actor header naming the agent"}

def instance_id():
    """Identifies this folder and its data, so a launcher can tell its own running service from another copy."""
    return hashlib.sha256((str(HOME)+"|"+str(store.DATA)).encode()).hexdigest()[:16]

DEFAULT_URL=os.environ.get("MARKZERO_URL",f"http://127.0.0.1:{store.PORT}")
MCP_SESSION=secrets.token_hex(12)
def token_headers():
    """The access token for a service started with one (MARKZERO_ACCESS_TOKEN), as a request header."""
    token=os.environ.get(ACCESS_TOKEN_ENV,"").strip()
    return {TOKEN_HEADER:token} if token else {}
def available_tools(url):
    token=os.environ.get(ACCESS_TOKEN_ENV,"").strip()
    if not token.startswith(access.KEY_PREFIX):return [k for k in OPS if k!="review_decide"]
    req=urllib.request.Request(url.rstrip("/")+"/capabilities",headers=token_headers())
    try:
        with inference.opener(req.full_url).open(req,timeout=10) as reply:
            names=set(json.load(reply)["operations"])
            return [op for op in OPS if op in names]
    except (ValueError,KeyError,urllib.error.URLError):raise Problem("Check your agent key and that MarkZeroPDF is running.",403) from None

def call(url,op,args,actor,client,*,ticket=None):
    req=urllib.request.Request(url.rstrip("/")+"/api/"+op,data=pack(args).encode(),
        headers={"Content-Type":"application/json","X-Actor":urllib.parse.quote(actor,safe=""),"X-Client":client,**({"X-Agent-Session":MCP_SESSION} if client=="mcp" else {}),**({TOKEN_HEADER:ticket} if ticket else token_headers())})
    try:
        with inference.opener(req.full_url).open(req,timeout=180) as r:return json.load(r)
    except urllib.error.HTTPError as e:
        with e:
            try:message=json.load(e).get("error",str(e))
            except ValueError:message=str(e)
        raise Problem(message,e.code) from None
    except urllib.error.URLError as e:raise Problem("Start MarkZeroPDF first, or set MARKZERO_URL. "+str(e.reason))

def read_register(path,sources):
    """Read the exported JSON/Excel layout, CSV, or a matching ERC Comments worksheet."""
    if path.suffix.lower()==".json":
        rows=json.loads(path.read_text(encoding="utf-8-sig"))
        if not isinstance(rows,list):raise Problem("Expected an array of comments")
        for r in rows:store.obj(r).pop("version",None)
        return rows
    if path.suffix.lower()==".csv":
        with path.open(encoding="utf-8-sig",newline="") as f:records=list(csv.DictReader(f))
    elif path.suffix.lower()==".xlsx":
        try:import openpyxl
        except ImportError:raise Problem("Install openpyxl to import Excel")
        book=openpyxl.load_workbook(path,read_only=True,data_only=False)
        try:
            ws=next((book[n] for n in ("ERC Comments","Review comments") if n in book.sheetnames),book.active)
            values=iter(ws.values);header=next(values,());records=[dict(zip(header,row)) for row in values if any(x is not None for x in row)]
        finally:book.close()
    else:raise Problem("Choose JSON, CSV or XLSX")
    aliases={"Comment Number":"id","Comment":"text","Assigned To":"owner","Due Date":"due","Response Status":"status","Response":"response","Notes":"notes","Reviewer":"reviewer","Scope":"scope","Source PDF Page":"page","Source Location":"location"}
    known={s["name"].casefold():s["id"] for s in sources};rows=[]
    for index,record in enumerate(records,2):
        raw={aliases.get(k,k):v for k,v in record.items() if aliases.get(k,k) in {*store.DEFAULT,"id"} and v not in (None,"")}
        if not raw.get("id") or not raw.get("text"):raise Problem(f"Row {index} requires id/text or Comment Number/Comment")
        for k in ("linked","meta"):
            if k in raw and isinstance(raw[k],str):raw[k]=json.loads(raw[k])
        for k in ("x","y"):
            if k in raw:raw[k]=float(raw[k])
        if "page" in raw:raw["page"]=int(raw["page"])
        if "ai" in raw and isinstance(raw["ai"],str):
            if raw["ai"].lower() not in ("true","false","1","0"):raise Problem(f"Invalid AI flag in row {index}")
            raw["ai"]=raw["ai"].lower() in ("true","1")
        original=record.get("Source File")
        if original and not raw.get("doc"):
            match=re.match(r'=HYPERLINK\("([^"]+)"',str(original),re.I)
            name=urllib.parse.unquote(match[1] if match else str(original)).split("#")[0].replace("\\","/").split("/")[-1]
            if name.casefold() not in known:raise Problem(f"Row {index}: upload source {name!r} first")
            raw["doc"]=known[name.casefold()]
        labels={v:k for k,v in STATES.items()}
        labels.update({"Not Started":"unaddressed","Closed":"closed"})
        raw["status"]=labels.get(raw.get("status"),raw.get("status","unaddressed"))
        if "Comment Number" in record:
            meta=raw.setdefault("meta",{})
            for col,k in (("Source Comment ID","source_id"),("Source Review Status","source_review_status"),("Source Date","source_date"),("Sheet / Page","sheet_page"),("Markup Context / Interpretation","context"),("Category","category")):
                if record.get(col) is not None:meta[k]=str(record[col])
            if record.get("Related Comments"):raw["linked"]=re.findall(r"[A-Za-z]+-\d+",str(record["Related Comments"]))
        rows.append(raw)
    return rows
def mcp(url,actor):
    for line in sys.stdin:
        req={};result=None;err=None
        try:
            req=json.loads(line);method=req["method"];params=req.get("params",{})
            if "id" not in req:continue
            if method=="initialize":
                ver=params.get("protocolVersion")
                result={"protocolVersion":ver if ver in {"2025-11-25","2025-06-18","2025-03-26","2024-11-05"} else "2025-11-25",
                        "capabilities":{"tools":{}},"serverInfo":{"name":"markzeropdf","version":VERSION}}
            elif method=="ping":result={}
            elif method=="tools/list":result={"tools":[{"name":n,"description":OPS[n][0],"inputSchema":schema(n)} for n in available_tools(url)]}
            elif method=="tools/call":
                name=params["name"]
                if name not in OPS:raise Problem("Unknown tool")
                try:
                    val=call(url,name,params.get("arguments",{}),actor,"mcp")
                    pictures=agent_images.extract(name,val)
                    result={"content":[{"type":"text","text":pack(val)}]}
                    for _,uri in pictures:
                        mime,data=uri.split(",",1)
                        result["content"].append({"type":"image","mimeType":mime.split(";")[0][5:],"data":data})
                except Problem as e:result={"isError":True,"content":[{"type":"text","text":str(e)}]}
            else: err={"code":-32601,"message":"Unknown method"}
        except Exception as e:err={"code":-32602,"message":str(e)}
        print(pack({"jsonrpc":"2.0","id":req.get("id"),**({"error":err} if err else {"result":result})}),flush=True)

def open_file(url,path,actor):
    """Hand a PDF on this computer to the running service, to be shown on its own. Adds the address that shows it."""
    if not path.is_file():raise Problem(f"{path} was not found.")
    size=path.stat().st_size
    if size>FILE_LIMIT:
        raise Problem(f"{path.name} is {size/1048576:.0f} MB. MarkZeroPDF opens PDFs of up to {FILE_LIMIT//1048576} MB.")
    # The service is told where the file is, so that Save can write the PDF back to it.
    payload=dict(name=path.name,content=base64.b64encode(path.read_bytes()).decode(),path=str(path.resolve()))
    ticket=None
    if not token_headers() and re.fullmatch(r"http://127\.0\.0\.1:\d{1,5}/?",url) and access.storage().exists() and access.Access().protected():
        ticket=access.file_ticket(payload)
    result=call(url,"pdf_open",payload,actor,OPENED_BY_HAND,ticket=ticket)
    return dict(result,address=url.rstrip("/")+"/?pdf="+urllib.parse.quote(result["review"],safe=""))

def serve(port,open_browser=False,token=None,ready=None):
    """Run the service on 127.0.0.1 until it is stopped. Port 0 takes a free one. With token, every request must carry it.

    ready(server), when given, is called once the service listens: an app that runs the service in its own process
    (the Android app) learns the port from it and stops the service with server.shutdown()."""
    store.initialize()
    try:server=LocalServer(("127.0.0.1",port),Handler,access_token=token)
    except OSError:
        # The port is taken. Find out by whom, so the reviewer is told what to do instead of seeing a socket error.
        url=f"http://127.0.0.1:{port}"
        try:
            probe=urllib.request.Request(url+"/health",headers=token_headers() if not token else {TOKEN_HEADER:token})
            with inference.opener(url).open(probe,timeout=3) as reply:running=json.load(reply)
        except Exception:running=None
        if isinstance(running,dict) and running.get("service")=="markzeropdf":
            if running.get("instance")==instance_id():
                print("MarkZeroPDF is already running at "+url,flush=True)
                if open_browser:webbrowser.open(url)
                return
            raise Problem(f"Another copy of MarkZeroPDF (version {running.get('version','unknown')}) is already using port {port}. "
                          f"Close that copy's window first, or give this copy its own port: set \"port\" in instance.json to a free number such as {port+1}.") from None
        raise Problem(f"Port {port} is being used by another program. "
                      f"Set \"port\" in instance.json to a free number such as {port+1}, then start MarkZeroPDF again.") from None
    try:release=workspace_lock.claim(store.DATA)
    except Problem:
        server.server_close()
        raise
    try:updates.tidy()
    except OSError:pass
    url=f"http://127.0.0.1:{server.server_port}";print(url,flush=True)
    if open_browser:threading.Timer(.4,webbrowser.open,args=[url]).start()
    restarting=[]
    def restart_soon():
        # An update replaced the program: stop once the reply that says so has gone out, then start the new version.
        restarting.append(True);threading.Timer(.8,server.shutdown).start()
    updates.restart=restart_soon
    if ready:ready(server)
    try:server.serve_forever()
    except KeyboardInterrupt:pass
    finally:
        release();server.server_close()
    if restarting:updates.relaunch(server.server_port)

def main():
    a=argparse.ArgumentParser(description=__doc__);s=a.add_subparsers(dest="cmd",required=True)
    serve_cmd=s.add_parser("serve");serve_cmd.add_argument("--port",type=int,default=store.PORT);serve_cmd.add_argument("--open",action="store_true")
    serve_cmd.add_argument("--access-token-file",type=Path,help="Require the secret in this file on every request (also MARKZERO_ACCESS_TOKEN).")
    s.add_parser("check",help="Report anything that would stop MarkZeroPDF on this computer.")
    share=s.add_parser("package",help="Write a zip of the program without any review data, to share with a teammate.")
    share.add_argument("archive",type=Path,nargs="?")
    backup=s.add_parser("backup");backup.add_argument("archive",type=Path)
    restore=s.add_parser("restore");restore.add_argument("archive",type=Path);restore.add_argument("destination",type=Path)
    for name in ("call","mcp","upload","import","tools","open"):
        cmd=s.add_parser(name,help="Open a PDF on its own, without a project, in the running MarkZeroPDF." if name=="open" else None);cmd.add_argument("--url",default=DEFAULT_URL);cmd.add_argument("--actor",default=os.environ.get("MARKZERO_ACTOR","AI Agent" if name=="mcp" else getpass.getuser()))
        if name=="call":cmd.add_argument("operation",choices=OPS);cmd.add_argument("--json",default="{}");cmd.add_argument("--file",type=Path)
        if name in ("upload","import"):cmd.add_argument("review");cmd.add_argument("file",type=Path)
        if name=="upload":cmd.add_argument("--id");cmd.add_argument("--label")
        if name=="open":
            cmd.add_argument("file",type=Path)
            cmd.add_argument("--address",action="store_true",help="Print only the address that shows the PDF.")
            cmd.add_argument("--show",action="store_true",help="Also show it in the default browser.")
        if name=="import":cmd.add_argument("--commit",action="store_true")
    args=a.parse_args()
    if args.cmd=="check":sys.exit(distribution.check())
    if args.cmd=="package":
        made=distribution.package(VERSION,args.archive)
        print(f"Created {made['package']}  ({made['megabytes']} MB, {made['files']} files)")
        print("It holds the program only: no projects, documents, chats or saved connections.")
        print('A teammate extracts it and double-clicks "Start MarkZeroPDF".')
        return
    if args.cmd=="backup":print(pack(recovery.backup(args.archive)));return
    if args.cmd=="restore":print(pack(recovery.restore(args.archive,args.destination)));return
    if args.cmd=="serve":
        return serve(args.port,args.open,access_token(args.access_token_file))
    if args.cmd=="mcp":return mcp(args.url,args.actor)
    if args.cmd=="tools":result={n:{"description":OPS[n][0],"schema":schema(n)} for n in available_tools(args.url)}
    elif args.cmd=="call":
        p=json.loads(args.file.read_text(encoding="utf-8-sig") if args.file else args.json)
        result=call(args.url,args.operation,p,args.actor,"cli")
    elif args.cmd=="open":
        result=open_file(args.url,args.file,args.actor)
        if args.show:webbrowser.open(result["address"])
        if args.address:print(result["address"]);return
    elif args.cmd=="upload":
        p=dict(review=args.review,name=args.file.name,content=base64.b64encode(args.file.read_bytes()).decode())
        if args.id:p["id"]=args.id
        if args.label:p["label"]=args.label
        result=call(args.url,"source_add",p,args.actor,"cli")
    else:
        sources=call(args.url,"sources_list",{"review":args.review},args.actor,"cli")
        rows=read_register(args.file,sources)
        result=call(args.url,"comments_import",dict(review=args.review,comments=rows,dry_run=not args.commit),args.actor,"cli")
    print(json.dumps(result,ensure_ascii=False,indent=2))
if __name__=="__main__":
    for stream in (sys.stdin,sys.stdout,sys.stderr):
        if hasattr(stream,"reconfigure"):stream.reconfigure(encoding="utf-8")
    try:main()
    except (Problem,OSError,ValueError) as e:print(str(e),file=sys.stderr);sys.exit(1)

