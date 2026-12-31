"""Least-privilege connections to this local app, not an operating system sandbox.

Existing desktop installations keep their loopback-only access model until
their owner enables protected access. Enabling it is persistent and explicit:
missing, invalid and revoked keys cannot fall back to trusted loopback access.
Account material is outside reviews.sqlite3 and its portable backups. Clients
running as the OS user with file access are still trusted by that OS user.
"""
from contextlib import contextmanager
import hashlib
import hmac
import os
import re
import secrets
import sqlite3
import threading
import time

import store
from store import Problem

INBOX={"connections_inbox","connections_inspect","connections_preview","connections_decide","connections_undo"}
PRIVATE=INBOX|{"connections_status","connections_protect","connections_unlock","connections_lock","connections_issue","connections_revoke","connections_password"}
def matches_review(db,review,generation):
    # The first access event is erased with the review. Its immutable random
    # entity binds a grant to one lifetime, even when an ID is later reused.
    return db.execute("SELECT 1 FROM events WHERE review=? AND entity=? AND action='review.access'",(review,generation)).fetchone() is not None

DB="""
CREATE TABLE IF NOT EXISTS lock_settings(id INTEGER PRIMARY KEY CHECK(id=1), salt BLOB NOT NULL, verifier BLOB NOT NULL);
CREATE TABLE IF NOT EXISTS browsers(digest TEXT PRIMARY KEY,expires INTEGER NOT NULL);
CREATE TABLE IF NOT EXISTS connections(
 id TEXT PRIMARY KEY,digest TEXT NOT NULL UNIQUE,name TEXT NOT NULL,role TEXT NOT NULL,
 review TEXT NOT NULL,generation TEXT NOT NULL,created INTEGER NOT NULL,expires INTEGER NOT NULL,
 revoked INTEGER,last_used INTEGER,downloads INTEGER NOT NULL DEFAULT 0
);
CREATE TABLE IF NOT EXISTS open_requests(digest TEXT PRIMARY KEY, expires INTEGER NOT NULL, content TEXT NOT NULL);
"""
KEY_PREFIX="mza_"
# Positive capability lists. New service operations require an explicit review.
READ=frozenset("catalog sources_list source_get source_read source_find comments_list comment_get markups_list markup_get scale_get measurements_list pdf_thumbnail document_state pdf_annotations pages_list pdf_bookmarks review_items pdf_form_fields revision_match revision_compare review_status takeoff_summary delivery_manifest agent_focus".split())
ANNOTATE=READ|frozenset("agent_preview agent_apply agent_receipt comment_create comment_update comments_import markup_create markup_update markup_order markup_delete markup_batch scale_set work_list work_claim work_heartbeat work_release work_ask handoff_context chat_list chat_wait chat_post review_assign".split())
OPERATE=ANNOTATE|frozenset("agent_undo source_add pdf_import comment_renumber comment_delete pages_order pages_delete pages_insert pages_undo pages_redo pdf_bookmark pdf_rotate pdf_form_fill pdf_ocr pdf_compress redaction_preview review_submit".split())
# A separate, broad workspace grant includes the library and cross-review operations.
# OS file paths, printers, credentials, owner decisions and account settings remain private.
WORKSPACE=OPERATE|frozenset("project_create review_create pdf_open workspace_overview project_update review_update carry_forward pdf_redact toolset_list toolset_prepare toolset_apply toolset_save toolset_remove stamp_add stamps_list image_add".split())
ROLES=dict(read=READ,suggest=READ|frozenset({"agent_preview","agent_propose","agent_receipt"}),annotate=ANNOTATE,operate=OPERATE,workspace=WORKSPACE)
DURATIONS=(1,8,24,168,720)
def digest(value):return hashlib.sha256(value.encode()).hexdigest()
def check_pass(value):
    if not isinstance(value,str) or not 12<=len(value)<=512 or not value.strip():
        raise Problem("Choose a passphrase of 12–512 characters.")
    return value

def verifier(value,salt):
    return hashlib.pbkdf2_hmac("sha256",value.encode("utf-8"),salt,600000)

def storage():
    return store.DATA/"local-access.sqlite3"

@contextmanager
def connection(write=False):
    path=storage()
    if not path.exists():
        try:os.close(os.open(path,os.O_CREAT|os.O_EXCL|os.O_WRONLY,0o600))
        except FileExistsError:pass
    db=sqlite3.connect(path,timeout=10,isolation_level=None)
    db.row_factory=sqlite3.Row
    try:
        db.execute("BEGIN IMMEDIATE" if write else "BEGIN")
        yield db
        db.commit()
    except BaseException:
        db.rollback()
        raise
    finally:db.close()

def initialize():
    with connection() as db:db.executescript(DB)

def needs_owner(db):
    return db.execute("SELECT 1 FROM lock_settings").fetchone() is not None

def authorize_review(review,generation):
    if not review:return
    with store.connection() as db:
        if not matches_review(db,review,generation):
            raise Problem("This review is no longer shared.",403)

def tools(grant):
    out=ROLES[grant["role"]]
    if grant["downloads"]:out=out|{"pages_extract"}
    return out

def authorize(grant,op,p,*,proposal=False):
    if proposal:
        from agent_actions import SUGGEST
        if grant["role"]!="suggest" or op not in SUGGEST:
            raise Problem("This connection cannot propose that operation.",403)
    elif op not in tools(grant):
        raise Problem("This connection does not have permission for that operation.",403)
    review=grant["review"]
    if review and op!="catalog":
        if p.get("review")!=review or p.get("from_review",review)!=review:
            raise Problem("This connection can only work in its assigned review.",403)
    if proposal and op in ("comment_create","comment_update"):
        # Suggestion review is for the visible comment and its anchor. It is
        # not delegation, assignment, a workflow transition or an import.
        creating = op == "comment_create"
        fields = p.get("comment" if creating else "changes")
        allowed = {"text","title","location","doc","page","x","y"}
        if creating:
            allowed.add("id")
        if not isinstance(fields,dict) or set(fields)-allowed or p.get("token"):
            raise Problem("Suggest only comment text, title, location or pin changes. Assignments, notes, links and workflow actions remain with the reviewer.",403)
    if op=="pdf_open" and ("path" in p or "resume" in p):raise Problem("Open a new copy without a local path.",403)
    if op=="comment_create":comments=[p.get("comment",{})]
    elif op=="comments_import":comments=p.get("comments") or []
    else:comments=[]
    for c in comments:
        if isinstance(c,dict) and (c.get("response") or c.get("status") in ("closed","disagreed")):
            raise Problem("The reviewer records final dispositions.",403)
    if op=="chat_post" and p.get("role")=="human":raise Problem("Agents cannot speak as a human.",403)
    if review:
        if op in ("markup_create","markup_update"):details=[p]
        elif op=="markup_batch":details=p.get("actions",[])
        else:details=[]
        def uses_library(obj):
            if not isinstance(obj,dict):return False
            return any(k in ("image","stamp") and bool(v) or uses_library(v) for k,v in obj.items())
        if any(uses_library(a) for a in details):raise Problem("Workspace library access was not shared.",403)
    if op=="agent_focus" and p.get("action")=="draft" and grant["role"] in ("read","suggest"):
        raise Problem("Read-only connections can navigate but cannot prepare edits.",403)

def allow_download(grant,parts):
    if not grant["downloads"]:raise Problem("File downloads were not granted.",403)
    if not ((len(parts)==3 and parts[0] in ("file","markup-pdf","pages-pdf","takeoff")) or
            (len(parts)==2 and parts[0] in ("delivery","takeoff"))):
        raise Problem("This file is not shared with agents.",403)
    if grant["review"] and parts[1]!=grant["review"]:raise Problem("This review is not shared.",403)

def filtered(grant,op,result):
    """Hide operating system paths, save history, and unrelated catalog entries."""
    if op=="catalog" and grant["review"]:
        reviews=[r for r in result["reviews"] if r["id"]==grant["review"]]
        return dict(reviews=reviews,projects=[p for p in result["projects"] if any(r.get("project")==p["id"] for r in reviews)])
    def scrub(v):
        if isinstance(v,dict):
            return {k:scrub(item) for k,item in v.items() if k not in ("path","known","saved","original","save_receipt","last_save","saved_revision") and (grant["downloads"] or k!="download")}
        if isinstance(v,list):return [scrub(x) for x in v]
        return v
    return scrub(result)

class Access:
    """All endpoints use this same decision including the CLI and MCP bridge."""
    def __init__(self,service_token=None):
        self.token=service_token
        self.guard=threading.RLock()
        self.failures=0
        self.next_attempt=0
        self.initialized=False
    def ensure(self):
        if not self.initialized:
            initialize()
            self.initialized=True
    def protected(self):
        if self.token:return True
        if not storage().exists():return False
        with self.guard:
            self.ensure()
            with connection() as db:return needs_owner(db)
    def resolve(self,given,cookie,owner):
        """Explicit headers take precedence over cookies. Authenticated agent
        grants are never elevated by an ambient dashboard cookie."""
        value=given or cookie
        if self.token and value and hmac.compare_digest(value.encode("utf8","replace"),self.token.encode()):
            return "owner",None
        if given and given.startswith(KEY_PREFIX):
            if len(given)>120 or not storage().exists() or not self.protected():return None,None
            now=int(time.time())
            with self.guard:
                self.ensure()
                with connection() as db:
                    row=db.execute("SELECT * FROM connections WHERE digest=? AND revoked IS NULL AND expires>?",(digest(given),now)).fetchone()
                if not row:return None,None
                if row["last_used"] is None or now-row["last_used"]>=60:
                    with connection(True) as db:db.execute("UPDATE connections SET last_used=? WHERE id=?",(now,row["id"]))
            grant=dict(row)
            authorize_review(grant["review"],grant["generation"])
            return "agent",grant
        if self.token:return None,None
        if not self.protected():return "local",None
        if given or not owner:return None,None
        with connection() as db:
            row=db.execute("SELECT 1 FROM browsers WHERE digest=? AND expires>?",(digest(owner),int(time.time()))).fetchone()
        return ("owner",None) if row else (None,None)
    def unlock(self,password):
        if self.token:raise Problem("This app uses its launcher’s access token.",403)
        with self.guard:
            self.ensure()
            if self.next_attempt>time.monotonic():raise Problem("Please wait a moment before trying again.",429)
            with connection() as db:row=db.execute("SELECT * FROM lock_settings").fetchone()
            if not row:raise Problem("The workspace is not protected.",409)
            valid=isinstance(password,str) and len(password)<=512
            if not valid or not hmac.compare_digest(row["verifier"],verifier(password,row["salt"])):
                self.failures+=1;self.next_attempt=time.monotonic()+min(60,.5*(2**min(8,self.failures)))
                raise Problem("That passphrase did not match.",403)
            self.next_attempt=self.failures=0
            with connection(True) as db:return self.browser(db)
    def browser(self,db):
        key=secrets.token_urlsafe(32);now=int(time.time())
        db.execute("DELETE FROM browsers WHERE expires<=?",(now,))
        db.execute("INSERT INTO browsers VALUES(?,?)",(digest(key),now+30*86400))
        return key
    def control(self,op,p,owner):
        now=int(time.time())
        if op=="connections_unlock":return dict(unlocked=True),self.unlock(p.get("password"))
        with self.guard:
            self.ensure()
            if op=="connections_status":
                with connection() as db:
                    items=[dict(r) for r in db.execute("SELECT id,name,role,review,created,expires,last_used,downloads,revoked FROM connections ORDER BY created DESC LIMIT 250")]
                    return dict(protected=bool(self.token or needs_owner(db)),managed=bool(self.token),items=items,
                                durations=DURATIONS,roles={k:sorted(v) for k,v in ROLES.items()}),None
            if op in ("connections_protect","connections_password"):
                if self.token:raise Problem("This app uses its launcher’s access token.",403)
                new=check_pass(p.get("password"))
                with connection(True) as db:
                    row=db.execute("SELECT * FROM lock_settings").fetchone()
                    if op=="connections_protect" and row:raise Problem("Access protection is already enabled.",409)
                    if op=="connections_password":
                        old=check_pass(p.get("previous"))
                        if not row or not hmac.compare_digest(row["verifier"],verifier(old,row["salt"])):raise Problem("The current passphrase did not match.",403)
                    salt=secrets.token_bytes(16)
                    db.execute("INSERT OR REPLACE INTO lock_settings VALUES(1,?,?)",(salt,verifier(new,salt)))
                    db.execute("DELETE FROM browsers")
                    return dict(protected=True),self.browser(db)
            if op=="connections_lock":
                with connection(True) as db:db.execute("DELETE FROM browsers WHERE digest=?",(digest(owner),))
                return dict(locked=True),""
            if not self.protected():raise Problem("Enable protected access before issuing keys.",409)
            if op in INBOX:
                import agent_inbox
                return agent_inbox.owner(op,p),None
            if op=="connections_revoke":
                with connection(True) as db:
                    cur=db.execute("UPDATE connections SET revoked=? WHERE id=? AND revoked IS NULL",(now,store.key(p.get("id"))))
                    if cur.rowcount!=1:raise Problem("This connection is no longer active.",404)
                import agent_inbox
                agent_inbox.retire(p["id"])
                return {"revoked":True},None
            if op!="connections_issue":raise Problem("Unknown connection action.",404)
            name=store.string(p.get("name"),"connection name",True,80)
            role=store.string(p.get("role"),"role",True,16)
            if role not in ROLES:raise Problem("Choose a valid role.")
            duration=p.get("hours")
            if type(duration)!=int or duration not in DURATIONS:raise Problem("Choose a valid key lifetime.")
            downloads=p.get("downloads",False)
            if type(downloads)!=bool:raise Problem("Downloads must be enabled explicitly.")
            if role=="workspace":
                if p.get("all_reviews") is not True:raise Problem("Explicitly confirm access to all reviews.",403)
                review=generation=""
            else:
                review=store.key(p.get("review"))
                with store.connection(True) as main:
                    store.require_review(main,review)
                    event=main.execute("SELECT entity FROM events WHERE review=? AND action='review.access' ORDER BY seq LIMIT 1",(review,)).fetchone()
                    generation=event[0] if event else store.newkey()
                    if not event:store.event(main,"Workspace","dashboard",review,generation,"review.access",dict(action="Protected connections enabled"))
            key=KEY_PREFIX+secrets.token_urlsafe(32)
            id=store.newkey()
            with connection(True) as db:
                db.execute("INSERT INTO connections(id,digest,name,role,review,generation,created,expires,downloads) VALUES(?,?,?,?,?,?,?,?,?)",
                           (id,digest(key),name,role,review,generation,now,now+duration*3600,int(downloads)))
            return dict(id=id,name=name,role=role,review=review,key=key,expires=now+duration*3600),None

# Only the local file opener (trusted OS user with workspace file access)
# can request a single-use, content-bound ticket for double-clicking a PDF.
# This grants no read access and never unlocks the dashboard.
def file_ticket(payload):
    now=int(time.time());value="mzo_"+secrets.token_urlsafe(32)
    with connection(True) as db:
        db.execute("DELETE FROM open_requests WHERE expires<=?",(now,))
        db.execute("INSERT INTO open_requests VALUES(?,?,?)",(digest(value),now+120,digest(store.pack(payload))))
    return value
def consume_ticket(value,payload):
    with connection(True) as db:
        return db.execute("DELETE FROM open_requests WHERE digest=? AND expires>? AND content=?",
                          (digest(value),int(time.time()),digest(store.pack(payload)))).rowcount==1
