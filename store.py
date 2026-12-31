"""SQLite review records. Every mutation and its event share one transaction."""
import base64
import collections
import contextlib
from contextvars import ContextVar
import portfolio
import datetime as dt
import functools
import hashlib
import json
import math
import os
from pathlib import Path
import re
import sqlite3
import sys
import tempfile
import threading
import time
import uuid

HOME = Path(__file__).resolve().parent
SETTINGS_FILE = HOME / "instance.json"
SETTINGS = json.loads(SETTINGS_FILE.read_text(encoding="utf-8-sig")) if SETTINGS_FILE.is_file() else {}
PORT = int(os.environ.get("MARKZERO_PORT", SETTINGS.get("port",8743)))
if not 0<PORT<65536:
    raise ValueError("MarkZeroPDF port must be between 1 and 65535")
def packaged():
    """Whether this copy is the Windows app: the program in a folder beside "runtime", the copy of Python that runs it.

    Whoever uses such a copy has no Python command and no pip, and its program folder is no place for records."""
    runtime = Path(sys.executable).resolve().parent
    return runtime.name.lower() == "runtime" and runtime.parent == HOME.parent

PLATFORM_ENV = "MARKZERO_PLATFORM"
def android():
    """Whether the Android app runs this copy. The app says so itself, with MARKZERO_PLATFORM=android; nothing is guessed."""
    return os.environ.get(PLATFORM_ENV, "").strip().lower() == "android"

def records_folder():
    """Where the review records are kept when MARKZERO_DATA does not name the place.

    A source folder keeps them inside itself. The Windows app uses what its launcher uses, so that a command run with
    the app's own Python reads the records the app shows: a "data" folder beside MarkZeroPDF.exe if there is one (a
    portable copy that carries its records along), else this person's own folder."""
    if not packaged(): return HOME / SETTINGS.get("data_directory","data")
    portable = HOME.parent / "data"
    if portable.is_dir(): return portable
    return Path(os.environ.get("LOCALAPPDATA") or Path.home() / ".local" / "share") / "MarkZeroPDF" / "workspace"

DATA = Path(os.environ.get("MARKZERO_DATA", records_folder())).resolve()
ASSETS = (HOME / SETTINGS.get("web_directory","web")).resolve()
STATES = {"unaddressed":"Not addressed","pending":"Pending review","handoff":"Hand-Off","needs_input":"Human input needed","disagreed":"Disagreed","closed":"Addressed & closed"}
CLAIM_SECONDS = 120
SCOPES = ["Current City review", "Internal recommendation", "Historical reference", "Project review"]
# The PDF engine is not safe to call from two threads at once. Every use of it in this service takes this lock.
PDF_LOCK = threading.RLock()
class Problem(Exception):
    def __init__(self, message, status=400):
        super().__init__(message)
        self.status=status

class DispositionRequired(Problem):
    """The record needs a reviewer decision before an official response can be saved."""

def now():
    return dt.datetime.now(dt.timezone.utc).isoformat(timespec="milliseconds")

def pack(v):
    return json.dumps(v, ensure_ascii=False, separators=(",",":"), allow_nan=False)

def obj(v):
    if not isinstance(v,dict): raise Problem("Expected a JSON object")
    return v

def string(value, name, required=False, limit=100000):
    if not isinstance(value,str) or len(value)>limit or (required and not value.strip()):
        raise Problem(f"Invalid {name}")
    return value.strip()

def key(value):
    if not isinstance(value,str) or not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9_.-]{0,99}",value):
        raise Problem("IDs require 1–100 letters, numbers, dots, dashes or underscores")
    return value

def pin_references(ids):
    """Short, unambiguous reference codes for a single review snapshot.

    Never use a display code to address data. Preserve familiar suffixes
    when unique and keep full, permanent IDs in the register and metadata.
    """
    from collections import Counter
    suffix = {k:k.rsplit("-",1)[-1] or k for k in ids}
    counts = Counter(s.casefold() for s in suffix.values())
    out = {}
    taken = set()
    for ident in sorted(suffix):
        code = suffix[ident]
        if counts[code.casefold()] > 1:
            code = ident
        if len(code) > 8:
            code = code[:3]+"."+code[-3:]
        if code.casefold() in taken:
            # A reserved character outside the ID alphabet avoids collisions
            # with user-entered references, even if two suffixes are alike.
            code = "#"+str(len(out)+1)
        out[ident] = code
        taken.add(code.casefold())
    return out

def review_pin_references(db,review):
    return pin_references(r[0] for r in db.execute("SELECT id FROM comments WHERE review=?",(review,)))

def newkey():
    return uuid.uuid4().hex[:16]

DATA_VERSION=6      # raised whenever stored records change shape. An older workspace is brought forward when it is opened.

def initialize():
    import markups,layout,pages
    (DATA/"files").mkdir(parents=True,exist_ok=True)
    with contextlib.closing(sqlite3.connect(DATA/"reviews.sqlite3")) as db:
        if db.execute("PRAGMA user_version").fetchone()[0]>DATA_VERSION:
            raise Problem("This workspace was last opened by a newer version of MarkZeroPDF. Start that version, so nothing it saved is lost.")
        version=db.execute("PRAGMA user_version").fetchone()[0]
        if version < DATA_VERSION and db.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='reviews'").fetchone():
            import recovery
            recovery.before_upgrade(version)
        db.executescript("""
        PRAGMA journal_mode=WAL;
        CREATE TABLE IF NOT EXISTS projects(id TEXT PRIMARY KEY,name TEXT NOT NULL);
        CREATE TABLE IF NOT EXISTS reviews(id TEXT PRIMARY KEY,project TEXT REFERENCES projects(id),name TEXT NOT NULL);
        CREATE TABLE IF NOT EXISTS sources(review TEXT NOT NULL REFERENCES reviews(id),id TEXT NOT NULL,body TEXT NOT NULL,PRIMARY KEY(review,id));
        CREATE TABLE IF NOT EXISTS comments(review TEXT NOT NULL REFERENCES reviews(id),id TEXT NOT NULL,version INTEGER NOT NULL,body TEXT NOT NULL,PRIMARY KEY(review,id));
        CREATE TABLE IF NOT EXISTS comment_aliases(review TEXT NOT NULL,alias TEXT NOT NULL,current_id TEXT NOT NULL,
            PRIMARY KEY(review,alias),FOREIGN KEY(review,current_id) REFERENCES comments(review,id) ON UPDATE CASCADE);
        CREATE INDEX IF NOT EXISTS comment_alias_target ON comment_aliases(review,current_id);
        CREATE TABLE IF NOT EXISTS deleted_comment_ids(review TEXT NOT NULL REFERENCES reviews(id),number TEXT NOT NULL,final_id TEXT NOT NULL,
            PRIMARY KEY(review,number));
        CREATE INDEX IF NOT EXISTS deleted_comment_target ON deleted_comment_ids(review,final_id);
        CREATE VIEW IF NOT EXISTS comment_numbers(review,number,current_id,deleted) AS
            SELECT review,id,id,0 FROM comments UNION ALL
            SELECT review,alias,current_id,0 FROM comment_aliases UNION ALL
            SELECT review,number,final_id,1 FROM deleted_comment_ids;
        CREATE TABLE IF NOT EXISTS events(seq INTEGER PRIMARY KEY AUTOINCREMENT,at TEXT NOT NULL,actor TEXT NOT NULL,client TEXT NOT NULL,review TEXT NOT NULL,entity TEXT NOT NULL,action TEXT NOT NULL,changes TEXT NOT NULL);
        CREATE INDEX IF NOT EXISTS event_review ON events(review,seq);
        CREATE TABLE IF NOT EXISTS work_claims(review TEXT NOT NULL, id TEXT NOT NULL, actor TEXT NOT NULL,
            worker TEXT NOT NULL, token TEXT NOT NULL, expires REAL NOT NULL, PRIMARY KEY(review,id),
            FOREIGN KEY(review,id) REFERENCES comments(review,id));
        CREATE INDEX IF NOT EXISTS chat_events ON events(review,entity,action,seq);
        CREATE TABLE IF NOT EXISTS chat_delivery(
            seq INTEGER PRIMARY KEY REFERENCES events(seq),
            state TEXT NOT NULL CHECK (state IN ('received','deleted','prior_work')));
        CREATE TABLE IF NOT EXISTS removed_files(digest TEXT PRIMARY KEY);
        """ + portfolio.SCHEMA + markups.SCHEMA + layout.SCHEMA + pages.SCHEMA + document_ops.SCHEMA)
        if db.execute("PRAGMA user_version").fetchone()[0]<1:
            # Before explicit receipts, a subsequent worker answer is evidence of delivery.
            # A dashboard view or a claim alone does not establish that the agent read a message.
            with db:
                db.execute("BEGIN IMMEDIATE")
                db.execute("""WITH messages AS (
                    SELECT e.seq,e.review,COALESCE(n.current_id,e.entity) id,json_extract(e.changes,'$.role') role
                    FROM events e LEFT JOIN comment_numbers n ON n.review=e.review AND n.number=e.entity
                    WHERE e.action='chat.message'),
                    answers AS (SELECT review,id,MAX(seq) seq FROM messages WHERE role='agent' GROUP BY review,id)
                    INSERT OR IGNORE INTO chat_delivery SELECT m.seq,'received' FROM messages m JOIN answers a
                    ON m.review=a.review AND m.id=a.id AND m.seq<a.seq WHERE m.role='human'""")
                # Old clients did not log reads. If work occurred later, or an agent is still
                # working during upgrade, retain the instruction without inventing a receipt.
                db.execute("""WITH history AS (
                    SELECT e.*,COALESCE(n.current_id,e.entity) id FROM events e
                    LEFT JOIN comment_numbers n ON n.review=e.review AND n.number=e.entity
                    WHERE e.action IN ('chat.message','work.claim','work.release','comment.update','comment.renumber')),
                    epochs AS (SELECT h.*,MAX(CASE WHEN h.action IN ('work.claim','work.release') THEN h.seq END)
                         OVER (PARTITION BY h.review,h.id ORDER BY h.seq ROWS BETWEEN UNBOUNDED PRECEDING AND 1 PRECEDING) previous
                         FROM history h),
                    work AS (SELECT a.review,a.id,MAX(a.seq) seq FROM epochs a LEFT JOIN events prev ON prev.seq=a.previous
                         WHERE (a.action='work.claim' AND json_extract(a.changes,'$.kind')='agent')
                            OR (prev.action='work.claim' AND json_extract(prev.changes,'$.kind')='agent' AND prev.actor=a.actor
                              AND (a.action='work.release' OR a.action IN ('comment.update','comment.renumber')
                                 AND a.client=prev.client AND a.client IN ('mcp','embedded')))
                         GROUP BY a.review,a.id)
                    INSERT OR IGNORE INTO chat_delivery SELECT h.seq,'prior_work' FROM history h
                    LEFT JOIN work ON work.review=h.review AND work.id=h.id
                    LEFT JOIN work_claims w ON w.review=h.review AND w.id=h.id
                    WHERE h.action='chat.message' AND json_extract(h.changes,'$.role')='human'
                    AND (h.seq<work.seq OR (w.worker='agent' AND w.expires>?))""",(time.time(),))
                db.execute("PRAGMA user_version=1")
        if db.execute("SELECT \"notnull\" FROM pragma_table_info('reviews') WHERE name='project'").fetchone()[0]:
            # A PDF can be opened on its own, as a review that belongs to no project. Workspaces made before that
            # required a project for every review. SQLite cannot lift such a rule from a table, so the table is
            # made again without it. The tables that name a review keep naming it while it is replaced.
            db.execute("PRAGMA foreign_keys=OFF")
            with db:
                db.execute("BEGIN IMMEDIATE")
                db.execute("CREATE TABLE reviews_without_rule(id TEXT PRIMARY KEY,project TEXT REFERENCES projects(id),name TEXT NOT NULL)")
                db.execute("INSERT INTO reviews_without_rule(rowid,id,project,name) SELECT rowid,id,project,name FROM reviews")
                db.execute("DROP TABLE reviews")
                db.execute("ALTER TABLE reviews_without_rule RENAME TO reviews")
                if db.execute("PRAGMA foreign_key_check").fetchone():
                    raise Problem("This workspace could not be brought up to date, because some of its records do not fit together. Nothing was changed.")
        with db:
            if "readonly" not in db.execute("SELECT sql FROM sqlite_master WHERE name='assistant_approval'").fetchone()[0]:
                db.execute("BEGIN IMMEDIATE")
                db.execute("ALTER TABLE assistant_approval RENAME TO previous_approval")
                db.execute("CREATE TABLE assistant_approval(session TEXT PRIMARY KEY REFERENCES assistant_sessions(id),mode TEXT NOT NULL CHECK(mode IN ('manual','auto','readonly')),revision INTEGER NOT NULL)")
                db.execute("INSERT INTO assistant_approval SELECT * FROM previous_approval")
                db.execute("DROP TABLE previous_approval")
        markups.upgrade(db)
    forget_unused_files()
_transaction=ContextVar("review_transaction",default=None)
_preview_dir=ContextVar("review_preview_files",default=None)

def blob_path(digest):
    path=DATA/"files"/digest
    temp=_preview_dir.get()
    return path if not temp or path.exists() else Path(temp)/digest

@contextlib.contextmanager
def preview_files():
    with tempfile.TemporaryDirectory() as temp:
        marker=_preview_dir.set(temp)
        try:yield
        finally:_preview_dir.reset(marker)

@contextlib.contextmanager
def share_transaction(db):
    marker=_transaction.set(db)
    try:yield
    finally:_transaction.reset(marker)

class Turns:
    """Lets one change at a time reach the database, first come, first served.

    The database's own waiting retries at intervals, so under load a change could be passed over again and again
    until it gave up. Here every change waits behind the ones that asked before it, however busy the service is.
    """
    def __init__(self):
        self.guard=threading.Lock();self.line=collections.deque();self.taken=False
    def take(self,patience):
        """Wait for a turn. False means the wait ran out and no turn is held."""
        with self.guard:
            if not self.taken:
                self.taken=True
                return True
            mine=threading.Event();self.line.append(mine)
        try:
            if mine.wait(patience):return True
        except BaseException:
            self.leave(mine,keep=False)
            raise
        return self.leave(mine,keep=True)
    def leave(self,mine,keep):
        """Step out of the line. The turn may arrive at that very moment: then it is kept, or passed straight on."""
        with self.guard:
            if mine in self.line:
                self.line.remove(mine)
                return False
        if not keep:self.give()
        return True
    def give(self):
        with self.guard:
            if self.line:self.line.popleft().set()      # the next in line holds the turn from this moment
            else:self.taken=False

WRITE_TURNS=Turns()
WRITE_PATIENCE=30                       # seconds a change waits for the ones ahead of it before it is turned away

def busy():
    # The change was not saved and is safe to send again.
    return Problem("The workspace is busy saving another change. Try again in a moment.",503)

_review_guard=ContextVar("review_guard",default=None)

def connection_grant():
    """Grant in effect for this request, also inside shared transactions."""
    return _review_guard.get()

@contextlib.contextmanager
def guard_review(grant):
    marker=_review_guard.set(grant)
    try:yield
    finally:_review_guard.reset(marker)

@contextlib.contextmanager
def connection(write=False):
    shared=_transaction.get()
    if shared is not None:
        yield shared
        return
    if write and not WRITE_TURNS.take(WRITE_PATIENCE):raise busy()
    try:
        db=sqlite3.connect(DATA/"reviews.sqlite3",timeout=15,isolation_level=None)
        db.row_factory=sqlite3.Row
        try:
            db.execute("PRAGMA foreign_keys=ON")
            db.execute("BEGIN IMMEDIATE" if write else "BEGIN")
            grant=_review_guard.get()
            if grant and grant["review"]:
                import agent_access
                if not agent_access.matches_review(db,grant["review"],grant["generation"]):
                    raise Problem("This review is no longer shared.",403)
            yield db
            db.commit()
        except BaseException:
            db.rollback()
            raise
        finally:
            db.close()
    finally:
        if write:WRITE_TURNS.give()

def event(db,actor,client,review,entity,action,changes):
    return db.execute("INSERT INTO events(at,actor,client,review,entity,action,changes) VALUES (?,?,?,?,?,?,?)",
               (now(),actor,client,review,entity,action,pack(changes))).lastrowid

def require_review(db,review):
    if not db.execute("SELECT 1 FROM reviews WHERE id=?",(key(review),)).fetchone(): raise Problem("Review not found",404)

def number_info(db,review,id):
    return db.execute("SELECT current_id,deleted FROM comment_numbers WHERE review=? AND number=?",(review,key(id))).fetchone()

def comment_id(db,review,id):
    """Resolve a saved link or prior comment number to its current public number."""
    row=number_info(db,review,id)
    return row["current_id"] if row else id

def fetch(db,review,id):
    number=number_info(db,review,id)
    if number:
        id=number["current_id"]
        if number["deleted"]:raise Problem("Comment "+id+" was deleted.",404)
    row=db.execute("SELECT body,version FROM comments WHERE review=? AND id=?",(review,key(id))).fetchone()
    if row is None: raise Problem("Comment not found",404)
    return dict(json.loads(row["body"]),version=row["version"])

def listed(body):
    """A source as lists show it. The files it was saved as are left to source_get: the list can be long."""
    s=json.loads(body);s.pop("known",None)
    return s

def source(db,review,id):
    row=db.execute("SELECT body FROM sources WHERE review=? AND id=?",(review,key(id))).fetchone()
    if not row: raise Problem("Source not found in this review",404)
    return json.loads(row[0])

def set_source(db,review,sid,name,label,raw,pages,actor,client):
    key(sid)
    digest=hashlib.sha256(raw).hexdigest()
    body=dict(id=sid,name=Path(name).name,label=label,sha256=digest,pages=pages,size=len(raw))
    old=db.execute("SELECT body FROM sources WHERE review=? AND id=?",(review,sid)).fetchone()
    if old:
        old=json.loads(old[0])
        if old["sha256"]!=digest: raise Problem("Source ID already identifies another revision. Use a new source ID.",409)
        return old
    dest=blob_path(digest)
    if not dest.exists():
        with tempfile.NamedTemporaryFile(dir=dest.parent,delete=False) as f:
            f.write(raw); tmp=f.name
        os.replace(tmp,dest)
    db.execute("INSERT INTO sources VALUES(?,?,?)",(review,sid,pack(body)))
    event(db,actor,client,review,sid,"source.add",body)
    if pages:
        import native_pdf
        native_pdf.intake(db,review,body,actor,client)
    return body

def document_revision(db,review,doc):
    """Fingerprint the exact drawing used for evidence, including linked text.
    No timestamps or generated PDF IDs: replaying an unchanged plan must match."""
    src=source(db,review,doc)
    h=hashlib.sha256(src["sha256"].encode())
    for table,sql in [
        ("markups","SELECT id,version,body FROM markups WHERE review=? AND doc=? ORDER BY id"),
        ("scales","SELECT page,body FROM scales WHERE review=? AND doc=? ORDER BY page"),
        ("links","SELECT id,version,body FROM comments WHERE review=?1 AND id IN (SELECT json_extract(body,'$.comment') FROM markups WHERE doc=?2 AND review=?1) ORDER BY id")
    ]:
        h.update(table.encode())
        for row in db.execute(sql,(review,doc)):h.update(pack(tuple(row)).encode())
    return h.hexdigest()


def check_revision(db,review,doc,expected):
    if not expected or expected!=document_revision(db,review,doc):
        raise Problem("This drawing changed since the preview. Review the latest page and prepare a new proposal.",409)


def pdf_info(raw,with_comments=False):
    try: import pymupdf as fitz
    except ImportError: raise Problem("PDF intake requires PyMuPDF. Run python -m pip install -r requirements.txt",422)
    try:
        with PDF_LOCK,fitz.open(stream=raw,filetype="pdf") as pdf:
            if pdf.needs_pass: raise Problem("This PDF is protected with a password. Remove the password, then try again.")
            pages=[]; marks=[]
            for num,p in enumerate(pdf,1):
                w,h=p.rect.width,p.rect.height
                pages.append({"w":w,"h":h,"rotation":p.rotation})
                if not with_comments: continue
                if num == 1:
                    from native_reader import AnnotationPolicy
                    policy=AnnotationPolicy(p.parent)
                for a in p.annots() or []:
                    if not policy.state(a.xref)[2]:continue
                    info=a.info; text=(info.get("content") or "").strip()
                    point=a.rect.tl+(a.rect.br-a.rect.tl)*0.5
                    try:
                        vs=a.vertices
                        if info.get("subject","").lower()=="callout" and vs: point=fitz.Point(vs[0])
                    except (ValueError,TypeError): pass
                    pt=point*p.rotation_matrix
                    marks.append(dict(xref=a.xref,page=num,x=max(0,min(1,pt.x/w)),y=max(0,min(1,pt.y/h)),
                                      text=text or f"Review {a.type[1]} markup on page {num}",reviewer=info.get("title",""),
                                      meta=dict(native_id=info.get("id",""),type=a.type[1],rect=list(a.rect),requires_visual_review=not bool(text))))
            return pages,marks
    except Problem: raise
    except Exception as exc: raise Problem("PDF could not be read: "+str(exc))

DEFAULT=dict(title="",text="",due="",owner="",ai=False,status="unaddressed",notes="",response="",scope="Project review",
             doc="",page=None,x=None,y=None,reviewer="",location="",linked=[],meta={})
EDITABLE={"title","text","due","owner","ai","status","notes","response","doc","page","x","y","linked","location","reviewer","scope"}
def validate(db,review,changes,initial=False,*,previous=None):
    prior=DEFAULT if previous is None else {**DEFAULT,**previous}
    v={**prior,**changes}
    for k in ("text","title","owner","status","notes","response","scope","doc","reviewer","location"):
        v[k]=string(v[k],k,k in ("text","status","scope"),250 if k in ("owner","title","scope","reviewer") else 100000)
    due=string(v.get("due",""),"due",False,10)
    if due:
        import datetime
        try:
            if datetime.date.fromisoformat(due).isoformat()!=due:raise ValueError()
        except ValueError:raise Problem("Use a calendar date in YYYY-MM-DD format for the due date.") from None
    v["due"]=due
    if v["status"] not in STATES: raise Problem("Unknown review status")
    if type(v["ai"]) is not bool: raise Problem("ai must be true or false")
    if not isinstance(v["linked"],list) or any(not isinstance(n,str) for n in v["linked"]): raise Problem("linked must be an array of comment IDs")
    if "linked" in changes:
        links=[]
        for linked in v["linked"]:
            number=number_info(db,review,linked)
            if number and number["deleted"]:raise Problem("Linked comment "+linked+" was deleted.",409)
            links.append(number["current_id"] if number else linked)
        v["linked"]=links
    obj(v["meta"])
    if v["status"]=="pending" and not v["notes"]: raise Problem("Add a note describing the pending review or information")
    legacy=initial and v["meta"].get("source_review_status")=="Resolved checked" and v["scope"]=="Historical reference"
    if v["status"] in ("closed","disagreed") and not (v["response"] or legacy): raise Problem("Enter a response before closing or disagreeing")
    # An existing response remains part of the record when a reviewer reopens a comment.
    if v["status"]=="unaddressed" and v["response"] and not prior["response"] and "status" not in changes:
        raise DispositionRequired("Choose the disposition to use with this new response, or save the wording in Notes")
    if v["doc"]:
        s=source(db,review,v["doc"])
        if v["page"] is not None and (type(v["page"]) is not int or not 1<=v["page"]<=len(s["pages"])): raise Problem("Page outside this source")
    elif v["page"] is not None: raise Problem("A page needs a PDF source")
    if (v["x"] is None)!=(v["y"] is None): raise Problem("Supply both x and y")
    if v["x"] is not None and (not v["page"] or any(type(n) not in (int,float) or not math.isfinite(n) or not 0<=n<=1 for n in (v["x"],v["y"]))):
        raise Problem("A pin needs a page and normalized coordinates from 0 to 1")
    return v

def insert(db,review,raw,actor,client,action="comment.create"):
    raw=dict(obj(raw)); requested=raw.pop("id",None)
    if requested:
        id=key(requested)
        if number_info(db,review,id):raise Problem("This comment number is already in use or reserved in this review.",409)
    else:
        while True:
            id="QC-"+newkey()[:8].upper()
            if not number_info(db,review,id):break
    if set(raw)-set(DEFAULT): raise Problem("Unknown comment fields: "+", ".join(set(raw)-set(DEFAULT)))
    v=validate(db,review,raw,initial=action=="comment.import")
    db.execute("INSERT INTO comments VALUES(?,?,?,?)",(review,id,1,pack(v)))
    from live_activity import capture_import
    capture_import(review,id,v)
    event(db,actor,client,review,id,action,{"after":v})
    return dict(v,id=id,version=1)

def update_record(db,review,id,old,version,changes,actor,client):
    old={**DEFAULT,**old}
    if set(changes)-EDITABLE: raise Problem("Unknown or read-only changes")
    v=validate(db,review,changes,previous=old,initial=old["status"]=="closed" and not old["response"] and old["status"]==changes.get("status",old["status"]))
    diff={k:{"before":old[k],"after":v[k]} for k in changes if old[k]!=v[k]}
    if diff:
        version+=1
        db.execute("UPDATE comments SET body=?,version=? WHERE review=? AND id=?",(pack(v),version,review,id))
        event(db,actor,client,review,id,"comment.update",diff)
        if v["status"]!="handoff" or old["ai"]!=v["ai"] or old["owner"]!=v["owner"]:
            db.execute("DELETE FROM work_claims WHERE review=? AND id=?",(review,id))
    return dict(v,id=id,version=version)

def claim_row(db,review,id):
    return db.execute("SELECT * FROM work_claims WHERE review=? AND id=?",(review,comment_id(db,review,id))).fetchone()

def require_claim(claim,token,actor):
    if not claim or not token or claim["token"]!=token or claim["actor"]!=actor or claim["expires"]<=time.time():
        raise Problem("Claim expired, released, or owned by another worker. Read the inbox and claim again.",409)

def checked_identity_edit(db,review,p,actor,client):
    id=comment_id(db,review,p.get("id"))
    comment=fetch(db,review,id)
    version=comment.pop("version")
    if type(p.get("version")) is not int or p["version"]!=version:
        raise Problem("Another edit changed this comment. Refresh it and reapply the requested change.",409)
    claim=claim_row(db,review,id)
    if p.get("token") or (claim and claim["expires"]>time.time()) or (client=="mcp" and comment["status"] in ("handoff","needs_input")):
        require_claim(claim,p.get("token"),actor)
    return id,comment,version,claim

def repair_links(db,review,numbers,new_id,actor,client):
    rows=db.execute("""SELECT id,body FROM comments WHERE review=? AND EXISTS
                    (SELECT 1 FROM json_each(comments.body,'$.linked') WHERE value IN (SELECT value FROM json_each(?)))""",
                    (review,pack(sorted(numbers)))).fetchall()
    for row in rows:
        body=json.loads(row["body"])
        previous=body["linked"]
        if new_id is None:links=[target for target in previous if target not in numbers]
        else:links=[new_id if target in numbers else target for target in previous]
        body["linked"]=links
        db.execute("UPDATE comments SET version=version+1,body=? WHERE review=? AND id=?",(pack(body),review,row["id"]))
        event(db,actor,client,review,row["id"],"comment.update",{"linked":{"before":previous,"after":links}})

def delete_comment(db,review,p,actor,client):
    id,comment,version,_=checked_identity_edit(db,review,p,actor,client)
    numbers={row[0] for row in db.execute("SELECT number FROM comment_numbers WHERE review=? AND current_id=?",(review,id))}
    db.execute("DELETE FROM work_claims WHERE review=? AND id=?",(review,id))
    db.execute("DELETE FROM comment_aliases WHERE review=? AND current_id=?",(review,id))
    db.execute("DELETE FROM comments WHERE review=? AND id=?",(review,id))
    db.executemany("INSERT INTO deleted_comment_ids(review,number,final_id) VALUES(?,?,?)",((review,n,id) for n in sorted(numbers)))
    repair_links(db,review,numbers,None,actor,client)
    location={k:comment[k] for k in ("doc","page","x","y")}
    event(db,actor,client,review,id,"comment.delete",dict(before=dict(comment,id=id,version=version),**location))
    return dict(id=id,deleted=True,version=version,**location)

def retired_source_comments(db,review,doc):
    rows=db.execute("""SELECT json_extract(changes,'$.before') FROM events WHERE review=? AND action='comment.delete'
                       AND json_extract(changes,'$.doc')=? ORDER BY seq""",(review,doc))
    return [json.loads(row[0]) for row in rows]

def renumber(db,review,p,actor,client):
    id,comment,version,claim=checked_identity_edit(db,review,p,actor,client)
    if ("new_id" in p)==("series" in p):
        raise Problem("Supply either the exact new_id or a series prefix.")
    if "series" in p:
        prefix=key(p["series"])
        numbers=db.execute("SELECT number FROM comment_numbers WHERE review=? AND number GLOB ?",(review,prefix+"*"))
        suffixes=[r[0][len(prefix):] for r in numbers if re.fullmatch("[0-9]+",r[0][len(prefix):])]
        number=max((int(n) for n in suffixes),default=0)+1
        new_id=key(prefix+str(number).zfill(max(map(len,suffixes),default=1)))
    else:
        new_id=key(p["new_id"])
    if new_id==id:return dict(comment,id=id,version=version)
    owner=number_info(db,review,new_id)
    if owner and (owner["deleted"] or owner["current_id"]!=id):
        raise Problem("Comment number "+new_id+" is already in use or reserved in this review.",409)

    # The legacy claim FK has no update cascade. Remove and restore the exact lease in this transaction.
    if claim:db.execute("DELETE FROM work_claims WHERE review=? AND id=?",(review,id))
    if owner:db.execute("DELETE FROM comment_aliases WHERE review=? AND alias=?",(review,new_id))
    comment["linked"]=[new_id if target==id else target for target in comment["linked"]]
    db.execute("UPDATE comments SET id=?,version=?,body=? WHERE review=? AND id=?",(new_id,version+1,pack(comment),review,id))
    db.execute("INSERT INTO comment_aliases VALUES(?,?,?)",(review,id,new_id))
    if claim:
        db.execute("INSERT INTO work_claims VALUES(?,?,?,?,?,?)",(review,new_id,claim["actor"],claim["worker"],claim["token"],claim["expires"]))
    # Update only structured references. Historical events, citations and reviewer prose keep their original wording.
    repair_links(db,review,{id},new_id,actor,client)
    event(db,actor,client,review,new_id,"comment.renumber",dict(old_id=id,new_id=new_id,**{k:comment[k] for k in ("doc","page","x","y")}))
    return dict(comment,id=new_id,version=version+1)

# Search current and retired numbers without rewriting past event attribution.
EVENT_IDS="(SELECT ? UNION SELECT number FROM comment_numbers WHERE review=? AND current_id=?)"

def work_snapshot(db,review,id=None):
    sql="""SELECT c.id,c.version,json_extract(c.body,'$.status') status,json_extract(c.body,'$.ai') ai,
         w.actor,w.worker,w.expires,
         COALESCE((SELECT MAX(e.seq) FROM events e WHERE e.review=c.review AND e.action='chat.message'
                   AND e.entity IN (SELECT c.id UNION ALL SELECT alias FROM comment_aliases WHERE review=c.review AND current_id=c.id)
                   AND NOT EXISTS(SELECT 1 FROM chat_delivery d WHERE d.seq=e.seq AND d.state='deleted')),0) last_message,
         COALESCE((SELECT MAX(e.seq) FROM events e WHERE e.review=c.review AND e.action IN ('chat.message','chat.received','chat.delete')
                   AND e.entity IN (SELECT c.id UNION ALL SELECT alias FROM comment_aliases WHERE review=c.review AND current_id=c.id)),0) chat_revision
         FROM comments c LEFT JOIN work_claims w ON w.review=c.review AND w.id=c.id WHERE c.review=?"""
    if id is not None:
        id=comment_id(db,review,id)
        sql+=" AND c.id=?"
    result=[]
    for row in db.execute(sql,(review,id) if id is not None else (review,)):
        status=row["status"];expiry=row["expires"] or 0
        phase="idle"
        if status=="needs_input": phase="needs_input"
        if status=="handoff": phase="working" if expiry>time.time() else "queued"
        if phase!="idle" or row["chat_revision"] or id is not None:
            result.append(dict(id=row["id"],version=row["version"],phase=phase,ai=bool(row["ai"]),worker=row["actor"] or "",
                               kind=row["worker"] or "",expires=expiry,last_message=row["last_message"],chat_revision=row["chat_revision"]))
    return result

def receipt_possible(actor,client,token):
    return bool(token or (actor and client not in {"dashboard","workspace-assistant","embedded"}))

def worker_reader(db,review,id,actor,client,token="",waiting_after=None):
    if not receipt_possible(actor,client,token):return False
    claim=claim_row(db,review,id)
    if token:
        require_claim(claim,token,actor)
        if claim["worker"]!="agent":raise Problem("Use the assigned agent's claim to receive messages.",409)
        return True
    # Older external clients read without passing a token. Match both parts of the existing
    # local worker identity. A display name alone must never turn a dashboard view into a receipt.
    active=claim is not None and claim["expires"]>time.time()
    if active:
        if claim["actor"]!=actor or claim["worker"]!="agent":return False
    elif waiting_after is not None:
        # work_ask releases the lease. Its worker can still receive an answer via chat_wait
        # after its own question until a different worker claims the hand-off.
        question=db.execute(f"""SELECT 1 FROM events WHERE review=? AND entity IN {EVENT_IDS}
            AND seq=? AND action='chat.message' AND actor=? AND client=?
            AND json_extract(changes,'$.kind')='question'""",(review,id,review,id,waiting_after,actor,client)).fetchone()
        if not question or not fetch(db,review,id)["ai"]:return False
    else:return False
    last=db.execute(f"""SELECT actor,client,seq,changes FROM events WHERE review=? AND entity IN {EVENT_IDS}
        AND action='work.claim' ORDER BY seq DESC LIMIT 1""",(review,id,review,id)).fetchone()
    return bool(last and last["actor"]==actor and last["client"]==client and json.loads(last["changes"]).get("kind")=="agent"
                and (active or last["seq"]<waiting_after))

def receive_messages(db,review,id,sequences,actor,client):
    if not sequences:return
    db.executemany("""INSERT INTO chat_delivery VALUES(?,'received')
                   ON CONFLICT(seq) DO UPDATE SET state='received' WHERE state='prior_work'""",((s,) for s in sequences))
    event(db,actor,client,review,id,"chat.received",{"sequences":sequences})

def thread(db,review,id,after,*,receive=False,actor="",client=""):
    id=comment_id(db,review,id)
    sql=f"""SELECT e.seq,e.at,e.actor,e.client,e.changes,d.state FROM events e LEFT JOIN chat_delivery d ON d.seq=e.seq
        WHERE e.review=? AND e.entity IN {EVENT_IDS} AND e.seq>? AND e.action='chat.message'
        AND (d.state IS NULL OR d.state<>'deleted') ORDER BY e.seq LIMIT 250"""
    messages=[]
    pending=[]
    for r in db.execute(sql,(review,id,review,id,after)):
        body=json.loads(r["changes"])
        delivery="agent" if body["role"]=="agent" else r["state"] or "pending"
        if receive and delivery in ("pending","prior_work"):
            pending.append(r["seq"]);delivery="received"
        body.pop("requeued",None)
        messages.append(dict(body,seq=r["seq"],at=r["at"],actor=r["actor"],client=r["client"],
                             delivery=delivery,deletable=delivery=="pending"))
    receive_messages(db,review,id,pending,actor,client)
    return messages

def wait_chat(p,actor="",client="api"):
    timeout=p.get("timeout",20);after=p.get("after",0)
    if type(timeout) is not int or not 0<=timeout<=30 or type(after) is not int or after<0: raise Problem("Use timeout 0–30 seconds and a nonnegative event cursor")
    end=time.monotonic()+timeout
    while True:
        token=p.get("token","")
        with connection(receipt_possible(actor,client,token)) as db:
            require_review(db,p["review"]);fetch(db,p["review"],p["id"])
            id=comment_id(db,p["review"],p["id"])
            receive=worker_reader(db,p["review"],id,actor,client,token,waiting_after=after)
            rows=thread(db,p["review"],id,after,receive=receive,actor=actor,client=client)
        remaining=end-time.monotonic()
        if rows or remaining<=0:return {"messages":rows,"after":rows[-1]["seq"] if rows else after}
        time.sleep(min(.4,remaining))

def delete_chat_message(db,review,id,seq,old,version,claim,actor,client):
    if type(seq) is not int or seq<=0 or seq>2**63-1:raise Problem("Supply a positive chat message sequence.")
    row=db.execute(f"""SELECT e.changes,d.state FROM events e LEFT JOIN chat_delivery d ON d.seq=e.seq
        WHERE e.seq=? AND e.review=? AND e.entity IN {EVENT_IDS} AND action='chat.message'""",(seq,review,id,review,id)).fetchone()
    if not row:raise Problem("Message not found in this comment's AI Agent Chat.",404)
    if row["state"]=="prior_work":
        raise Problem("The hand-off agent worked on this thread before delivery receipts were available. Keep this message in its history.",409)
    if json.loads(row["changes"])["role"]=="agent" or row["state"]=="received":
        raise Problem("The assigned hand-off agent has already received or posted this message.",409)
    if row["state"]!="deleted":
        db.execute("INSERT INTO chat_delivery VALUES(?,'deleted')",(seq,))
        event(db,actor,client,review,id,"chat.delete",{"seq":seq})
        if old["status"]=="handoff" and not (claim and claim["expires"]>time.time()):
            # Withdraw the automatic requeue only if its triggering reply and every subsequent
            # reply were withdrawn. A separate disposition edit, delivery, or active lease wins.
            transition=db.execute(f"""SELECT seq,actor,client,changes FROM events WHERE review=? AND entity IN {EVENT_IDS}
                AND action='comment.update' AND json_extract(changes,'$.status') IS NOT NULL ORDER BY seq DESC LIMIT 1""",
                (review,id,review,id)).fetchone()
            if transition and json.loads(transition["changes"])["status"]=={"before":"needs_input","after":"handoff"}:
                origin=db.execute(f"""SELECT seq,changes FROM events WHERE seq=? AND review=? AND entity IN {EVENT_IDS}
                    AND actor=? AND client=? AND action='chat.message'""",
                    (transition["seq"]+1,review,id,review,id,transition["actor"],transition["client"])).fetchone()
                if origin and origin["seq"]<=seq:
                    body=json.loads(origin["changes"])
                    if body.get("requeued") and not thread(db,review,id,transition["seq"]):
                        update_record(db,review,id,old,version,{"status":"needs_input"},actor,client)
    return {"id":id,"seq":seq,"deleted":True,"work":work_snapshot(db,review,id)[0]}

def work_operation(db,op,p,actor,client,*,acknowledge_reply=True):
    review=p["review"]
    if op=="work_list":
        result=work_snapshot(db,review)
        if "phase" in p:result=[r for r in result if r["phase"]==p["phase"]]
        if "ai" in p:result=[r for r in result if r["ai"]==p["ai"]]
        return result
    id=comment_id(db,review,p["id"]);old=fetch(db,review,id);version=old.pop("version")
    claim=claim_row(db,review,id);token=p.get("token","")
    if op=="chat_list":
        receive=worker_reader(db,review,id,actor,client,token)
        return thread(db,review,id,int(p.get("after",0)),receive=receive,actor=actor,client=client)
    if op=="chat_delete":return delete_chat_message(db,review,id,p.get("seq"),old,version,claim,actor,client)
    if op=="work_claim":
        worker=p.get("kind","agent")
        if worker not in ("agent","human"):raise Problem("Choose agent or human")
        if old["status"]!="handoff" or (worker=="agent" and not old["ai"]):raise Problem("Select Hand-Off and the appropriate assignment first",409)
        if claim and claim["expires"]>time.time():raise Problem("This hand-off is already claimed by "+claim["actor"],409)
        token=uuid.uuid4().hex
        db.execute("INSERT OR REPLACE INTO work_claims VALUES(?,?,?,?,?,?)",(review,id,actor,worker,token,time.time()+CLAIM_SECONDS))
        event(db,actor,client,review,id,"work.claim",{"kind":worker,"lease_seconds":CLAIM_SECONDS})
        return dict(work_snapshot(db,review,id)[0],token=token)
    if op in ("work_heartbeat","work_release"):
        require_claim(claim,token,actor)
        if op=="work_release":
            db.execute("DELETE FROM work_claims WHERE review=? AND id=?",(review,id))
            event(db,actor,client,review,id,"work.release",{})
        else:db.execute("UPDATE work_claims SET expires=? WHERE review=? AND id=?",(time.time()+CLAIM_SECONDS,review,id))
        return work_snapshot(db,review,id)[0]
    text=string(p.get("message"),"message",True,12000)
    if client=="mcp" and op=="chat_post" and not token:
        raise Problem("AI messages require your active work token. Read chat_list or wait for the human reply.",409)
    request_id=key(p.get("request_id") or newkey())
    prior=db.execute(f"""SELECT e.seq,e.changes,e.actor,d.state FROM events e LEFT JOIN chat_delivery d ON d.seq=e.seq
                    WHERE review=? AND entity IN {EVENT_IDS} AND action='chat.message'
                    AND json_extract(changes,'$.request_id')=?""",(review,id,review,id,request_id)).fetchone()
    expected_role="agent" if op=="work_ask" or token else "human"
    if prior:
        if prior["state"]=="deleted":raise Problem("This message was already deleted. Use a new request ID to post a new message.",409)
        prior_body=json.loads(prior["changes"])
        if prior["actor"]!=actor or prior_body["text"]!=text or prior_body["role"]!=expected_role or prior_body["kind"]!=("question" if op=="work_ask" else "message"):
            raise Problem("Request ID is already used for a different message",409)
        return {"seq":prior["seq"],"work":work_snapshot(db,review,id)[0]}
    if op=="work_ask" or token:
        require_claim(claim,token,actor)
        if claim["worker"]!="agent":raise Problem("Use an agent claim for an agent message")
        if acknowledge_reply:
            pending=db.execute(f"""SELECT e.seq FROM events e LEFT JOIN chat_delivery d ON d.seq=e.seq
                WHERE e.review=? AND e.entity IN {EVENT_IDS} AND e.action='chat.message' AND (d.seq IS NULL OR d.state='prior_work')
                AND json_extract(e.changes,'$.role')='human' ORDER BY e.seq""",(review,id,review,id))
            receive_messages(db,review,id,[r["seq"] for r in pending],actor,client)
    if op=="work_ask":
        update_record(db,review,id,old,version,{"status":"needs_input"},actor,client)
    elif old["status"]=="needs_input" and expected_role=="human":
        update_record(db,review,id,old,version,{"status":"handoff"},actor,client)
    seq=event(db,actor,client,review,id,"chat.message",dict(text=text,role=expected_role,kind="question" if op=="work_ask" else "message",
              request_id=request_id,requeued=old["status"]=="needs_input" and expected_role=="human"))
    return {"seq":seq,"work":work_snapshot(db,review,id)[0]}

WORK_WRITES={"work_claim","work_release","work_heartbeat","work_ask","chat_post","chat_delete"}
# Markup, measurement, scale and picture operations live in markups.py. Their names are listed here so every caller shares one set of writes.
MARKUP_READS={"markups_list","markup_get","stamps_list","scale_get","measurements_list"}
MARKUP_WRITES={"markup_create","markup_update","markup_delete","markup_batch","markup_order","stamp_add","stamp_delete","image_add","scale_set"}
PICTURE_OPS={"stamps_list","stamp_add","stamp_delete","image_add"}      # pictures belong to the workspace, not to one review
LAYOUT_OPS={"layout_get","layout_set","layout_reset"}                  # so does the arrangement of the screen
# What these take away includes stored files. Their bytes are only named for deletion with the change: see forget_unused_files().
PAGE_EDITS={"pages_order","pages_delete","pages_insert","pages_undo","pages_redo"}     # see pages.py
PAGE_READS={"pages_list","pages_extract"}
PAGE_WRITES=PAGE_EDITS|{"pdf_save","pdf_saved"}
PRINT_READS={"printers_list","print_preview","print_status"}       # see printing.py
PRINT_WRITES={"print_start","print_cancel"}
FILE_REMOVALS={"source_remove","project_delete","review_delete"}|PAGE_EDITS
import document_ops
WRITES=document_ops.WRITES|{"project_create","review_create","pdf_open","project_update","review_update","project_delete","review_delete","carry_forward","comment_create","comment_update","comment_renumber","comment_delete","comments_import","source_add","source_remove","pdf_import","layout_set","layout_reset"}|WORK_WRITES|MARKUP_WRITES|PAGE_WRITES|PRINT_WRITES
def numbers_fit(run):
    """The database holds whole numbers up to 64 bits. A larger one in a request is a mistake to report, not a fault here."""
    @functools.wraps(run)
    def checked(*args,**kwargs):
        try:return run(*args,**kwargs)
        except OverflowError:raise Problem("A number in this request is too large.") from None
    return checked

def remove_source(db,review,p,actor,client):
    """Take a source out of a review. Comments are review records, so one that still has any stays; its drawings go with it when the caller says so."""
    s=source(db,review,p.get("id"));sid=s["id"]
    if standalone(db,review):raise Problem("This PDF was opened on its own, so it is all there is here. To take it out of MarkZeroPDF, delete it with review_delete.",409)
    count=lambda n,one,many:f"{n} {one if n==1 else many}"
    pinned=db.execute("SELECT COUNT(*) FROM comments WHERE review=? AND json_extract(body,'$.doc')=?",(review,sid)).fetchone()[0]
    if pinned:raise Problem(count(pinned,"comment is","comments are")+" on this source. Move or delete "+("it" if pinned==1 else "them")+" first.",409)
    drawn=db.execute("SELECT COUNT(*) FROM markups WHERE review=? AND doc=?",(review,sid)).fetchone()[0]
    if drawn and p.get("markups") is not True:
        raise Problem(count(drawn,"markup is","markups are")+" drawn on this source. Pass markups=true to delete "+("it" if drawn==1 else "them")+" with the source.",409)
    db.execute("DELETE FROM markups WHERE review=? AND doc=?",(review,sid))
    db.execute("DELETE FROM scales WHERE review=? AND doc=?",(review,sid))
    import pages
    pages.forget(db,review,sid)
    db.execute("DELETE FROM sources WHERE review=? AND id=?",(review,sid))
    db.execute("INSERT OR IGNORE INTO removed_files VALUES(?)",(s["sha256"],))
    if s.get("original"):db.execute("INSERT OR IGNORE INTO removed_files VALUES(?)",(s["original"]["sha256"],))
    event(db,actor,client,review,sid,"source.remove",dict(name=s["name"],label=s["label"],sha256=s["sha256"],pages=len(s["pages"]),markups=drawn))
    return dict(id=sid,name=s["name"],label=s["label"],removed=True,markups=drawn)

def said(p,name):
    """A yes that has to be given in so many words: true, false or left out. Anything else is a mistake to report."""
    if type(p.get(name,False)) is not bool:raise Problem(name+" must be true or false.")
    return p.get(name,False)

def holdings(db,review):
    """Count what a review holds: what a deletion takes away, and so what it reports and asks about."""
    count=lambda table:db.execute("SELECT COUNT(*) FROM "+table+" WHERE review=?",(review,)).fetchone()[0]
    return dict(sources=count("sources"),comments=count("comments"),markups=count("markups"))

def in_words(held):
    """Name what is held, leaving out what there is none of: "2 reviews, 3 sources and 14 comments"."""
    words=dict(reviews=("review","reviews"),sources=("source","sources"),comments=("comment","comments"),markups=("markup","markups"))
    parts=[f"{n} {words[k][n!=1]}" for k,n in held.items() if n]
    return ", ".join(parts[:-1])+(" and " if len(parts)>1 else "")+parts[-1] if parts else "nothing"

def keep_unless_said(db,p,what,held,claims,value):
    """Refuse a deletion that would take records along unless the caller said so, and one that would pull a hand-off from under its worker."""
    if any(held.values()) and not said(p,"contents"):
        one=sum(held.values())==1
        raise Problem(f"This {what} holds {in_words(held)}. Pass contents=true to delete {'it' if one else 'them'} with the {what}. This cannot be undone.",409)
    said(p,"contents")
    busy=db.execute("SELECT w.id,w.actor,r.name FROM work_claims w JOIN reviews r ON r.id=w.review WHERE "+claims+" AND w.expires>? ORDER BY r.rowid,w.id LIMIT 1",
                    (value,time.time())).fetchone()
    if busy:
        raise Problem(f"{busy['actor']} is working on the hand-off for comment {busy['id']} in {busy['name']} right now. Delete the {what} when that work has finished or been released.",409)

def erase_review(db,review):
    """Delete a review with everything recorded under it. Its files are named for deletion; their bytes go once nothing uses them."""
    # Explicitly erase pending agent work too; the foreign key also
    # covers a deletion by an independent maintenance or restore client.
    db.execute("DELETE FROM operation_receipts WHERE review=?",(review,))
    db.execute("DELETE FROM work_claims WHERE review=?",(review,))
    db.execute("DELETE FROM comment_aliases WHERE review=?",(review,))
    # The history goes too. Left behind, it would be read as the history of a later review that was given the same ID.
    db.execute("DELETE FROM chat_delivery WHERE seq IN (SELECT seq FROM events WHERE review=?)",(review,))
    db.execute("DELETE FROM events WHERE review=?",(review,))
    for table in ("markups","scales","comments","deleted_comment_ids"):db.execute("DELETE FROM "+table+" WHERE review=?",(review,))
    import pages
    pages.forget(db,review)
    db.execute("INSERT OR IGNORE INTO removed_files SELECT DISTINCT json_extract(body,'$.sha256') FROM sources WHERE review=?",(review,))
    db.execute("INSERT OR IGNORE INTO removed_files SELECT json_extract(body,'$.original.sha256') FROM sources WHERE review=? AND json_type(body,'$.original.sha256')='text'",(review,))
    db.execute("DELETE FROM sources WHERE review=?",(review,))
    db.execute("DELETE FROM project_details WHERE kind='review' AND id=?",(review,))
    db.execute("DELETE FROM reviews WHERE id=?",(review,))

def standalone(db,review):
    """Whether a review is a PDF that was opened on its own. It belongs to no project and holds that one PDF."""
    row=db.execute("SELECT project FROM reviews WHERE id=?",(review,)).fetchone()
    return row is not None and row["project"] is None

def pdf_candidates(db,digest):
    """A matching digest is only a hint, never a file identity."""
    return db.execute("""SELECT r.id,r.name,s.id source,s.body FROM reviews r JOIN sources s ON s.review=r.id
                        WHERE r.project IS NULL AND (json_extract(s.body,'$.sha256')=?
                              OR EXISTS(SELECT 1 FROM json_each(s.body,'$.known') k WHERE k.value=?))
                        ORDER BY r.rowid DESC""",(digest,digest)).fetchall()


def pdf_matches(db,p):
    digest=string(p["sha256"],"sha256",True,64)
    if not re.fullmatch("[0-9a-f]{64}",digest):raise Problem("Use the SHA-256 of the file.")
    return [dict(review=r["id"],source=r["source"],name=r["name"],pages=len(json.loads(r["body"])["pages"]),
                 **holdings(db,r["id"]),updated=db.execute("SELECT MAX(at) FROM events WHERE review=?",(r["id"],)).fetchone()[0])
            for r in pdf_candidates(db,digest)]


def open_pdf(db,p,actor,client):
    """Resume only a recognized path or a review the caller explicitly selects."""
    try: raw=base64.b64decode(p["content"],validate=True)
    except (ValueError,TypeError): raise Problem("Invalid base64 file content")
    name=Path(string(p["name"],"name",True,250)).name
    if not name:raise Problem("Invalid name")
    wanted=key(p["id"]) if p.get("id") is not None else None
    place=None
    if p.get("path") is not None:
        # Where the file is on this computer, so that Save can write the PDF back to it.
        place=Path(string(p["path"],"path",True,1000))
        if not place.is_absolute() or place.name!=name:raise Problem("path must be the full path of the file, ending in its name.")
    if b"%PDF-" not in raw[:1024]:raise Problem(name+" is not a PDF.")
    pages=pdf_info(raw)[0]
    if not pages:raise Problem(name+" has no pages.")
    digest=hashlib.sha256(raw).hexdigest()
    resume=key(p["resume"]) if p.get("resume") is not None else None
    if resume and wanted:raise Problem("Choose a new id or resume an existing review, not both.")
    found=None
    if resume or (place and not wanted):
        for candidate in pdf_candidates(db,digest):
            old=json.loads(candidate["body"]).get("path")
            same=place and old and place.resolve()==Path(old).resolve()
            if resume:
                if candidate["id"]!=resume:continue
                if place and not same:raise Problem("Resuming a review cannot change its save destination. Use Save as instead.",409)
            elif not same:continue
            found=candidate
            break
        if resume and not found:raise Problem("This file no longer matches the selected review. Open it as a separate copy.",409)
    change=dict(name=name,pages=len(pages),new=not found)
    shown=name
    if found:
        review,sid,shown=found["id"],found["source"],found["name"]
        pages=json.loads(found["body"])["pages"]
    else:
        review=wanted or newkey()
        if db.execute("SELECT 1 FROM reviews WHERE id=?",(review,)).fetchone():raise Problem("The ID "+review+" already belongs to another review. Leave id out to have one made.",409)
        db.execute("INSERT INTO reviews(id,project,name) VALUES(?,NULL,?)",(review,name))
        sid=set_source(db,review,digest[:16],name,name,raw,pages,actor,client)["id"]
    if place:
        held=json.loads(db.execute("SELECT body FROM sources WHERE review=? AND id=?",(review,sid)).fetchone()[0])
        if held.get("path")!=str(place):db.execute("UPDATE sources SET body=? WHERE review=? AND id=?",(pack(dict(held,path=str(place))),review,sid))
    # Written each time, so that the PDFs can be listed with the one opened last at the top.
    event(db,actor,client,review,review,"pdf.open",dict(change,source=sid))
    return dict(review=review,source=sid,name=shown,pages=len(pages),new=not found)

def delete_review(db,review,p,actor,client):
    """Delete one review. What it held is counted in the workspace's own log, which is all that stays of it."""
    row=db.execute("SELECT project,name FROM reviews WHERE id=?",(review,)).fetchone()
    held=holdings(db,review)
    alone=row["project"] is None
    # A PDF opened on its own is its one source. What the person loses with it is what was written and drawn on it.
    keep_unless_said(db,p,"PDF" if alone else "review",{k:n for k,n in held.items() if not (alone and k=="sources")},"w.review=?",review)
    erase_review(db,review)
    event(db,actor,client,"",review,"review.delete",dict(name=row["name"],project=row["project"],**held))
    return dict(id=review,name=row["name"],project=row["project"],deleted=True,**held)

def delete_project(db,p,actor,client):
    """Delete a project and every review in it, all together or not at all."""
    id=key(p.get("id"))
    row=db.execute("SELECT name FROM projects WHERE id=?",(id,)).fetchone()
    if not row:raise Problem("Project not found",404)
    reviews=[dict(r) for r in db.execute("SELECT id,name FROM reviews WHERE project=? ORDER BY rowid",(id,))]
    held=dict(reviews=len(reviews),sources=0,comments=0,markups=0)
    for r in reviews:
        for k,n in holdings(db,r["id"]).items():held[k]+=n
    keep_unless_said(db,p,"project",held,"r.project=?",id)
    for r in reviews:erase_review(db,r["id"])
    db.execute("DELETE FROM project_details WHERE kind='project' AND id=?",(id,))
    db.execute("DELETE FROM events WHERE review='' AND entity=? AND action IN ('project.create','project.update')",(id,))
    db.execute("DELETE FROM projects WHERE id=?",(id,))
    event(db,actor,client,"",id,"project.delete",dict(name=row["name"],**held,deleted_reviews=reviews))
    return dict(id=id,name=row["name"],deleted=True,**held)

def forget_unused_files():
    """Delete the stored bytes of removed sources that nothing refers to any more.

    A removal can be part of a change that is still waiting for approval, so the bytes are only named for deletion in the
    database, with the change itself. They go here, once the change is saved for good.
    """
    with connection(True) as db:
        for (digest,) in db.execute("SELECT digest FROM removed_files").fetchall():
            # An earlier version of a PDF stays while a page change can still be undone or made again with it.
            used=db.execute("""SELECT EXISTS(SELECT 1 FROM sources WHERE json_extract(body,'$.sha256')=? OR json_extract(body,'$.original.sha256')=?)
                              OR EXISTS(SELECT 1 FROM stamps WHERE json_extract(body,'$.sha256')=?)
                              OR EXISTS(SELECT 1 FROM page_edits WHERE json_extract(body,'$.before.sha256')=? OR json_extract(body,'$.after.sha256')=?)""",
                            (digest,digest,digest,digest,digest)).fetchone()[0]
            if not used:
                try:(DATA/"files"/digest).unlink(missing_ok=True)
                except OSError:continue          # still open in a viewer. It is tried again the next time.
            db.execute("DELETE FROM removed_files WHERE digest=?",(digest,))

def execute(op,p,client="api",actor=""):
    if op in ("pages_extract","pdf_save"):
        # Long file work: the PDF is written outside the write transaction, and only what was saved is recorded in it.
        import pages
        obj(p)
        if op=="pages_extract":return pages.extract(p)
        return pages.save(p,string(actor,"actor",True,200),client)
    if op in PRINT_READS|PRINT_WRITES:
        # The printers of this computer: a print job runs on its own thread, and only that it began is recorded.
        import printing
        return printing.operation(op,p,actor,client)
    result=_execute(op,p,client,actor)
    if op in FILE_REMOVALS and _transaction.get() is None:forget_unused_files()
    return result

@numbers_fit
def _execute(op,p,client="api",actor=""):
    obj(p)
    if op=="chat_wait":return wait_chat(p,actor,client)
    write=op in WRITES
    if write: actor=string(actor,"actor",True,200)
    with connection(write or op=="chat_list" and receipt_possible(actor,client,p.get("token",""))) as db:
        review=p.get("review","")
        if op=="pdf_matches":return pdf_matches(db,p)
        if op not in {"catalog","workspace_overview","project_create","review_create","pdf_open","project_update","project_delete"}|PICTURE_OPS|LAYOUT_OPS: require_review(db,review)
        if op in document_ops.OPS:return document_ops.operation(db,op,p,actor,client)
        if op in LAYOUT_OPS:
            import layout
            return layout.operation(db,op,p)
        if op=="source_remove":return remove_source(db,review,p,actor,client)
        if op=="project_delete":return delete_project(db,p,actor,client)
        if op=="pdf_open":return open_pdf(db,p,actor,client)
        if op=="review_delete":return delete_review(db,review,p,actor,client)
        if op in MARKUP_READS|MARKUP_WRITES:
            import markups
            return markups.operation(db,op,p,actor,client)
        if op in PAGE_READS|PAGE_WRITES:
            import pages
            if op=="pdf_saved":return pages.saved(db,p,actor,client)
            return pages.change(db,op,p,actor,client)
        if op=="workspace_overview":return portfolio.overview(db)
        if op=="carry_forward":
            from continuity import carry
            return carry(db,p,actor,client)
        if op in {"project_update","review_update"}:return portfolio.update(db,op.split("_")[0],p,actor,client)
        if op in WORK_WRITES|{"work_list","chat_list"}:return work_operation(db,op,p,actor,client)
        if op=="review_sync":
            inbox={}
            if client=="dashboard" and not connection_grant():
                pending=db.execute("""SELECT count(*) FROM operation_receipts WHERE review=?
                        AND json_extract(receipt,'$.state')='pending'
                        AND json_extract(receipt,'$.expires')>?""",(review,int(time.time()))).fetchone()[0]
                if pending:inbox["requests"]=pending
            seq=db.execute("SELECT COALESCE(MAX(seq),0) FROM events WHERE review=?",(review,)).fetchone()[0]
            if p.get("after")==seq:
                active=db.execute("SELECT id,expires FROM work_claims WHERE review=? AND expires>?",(review,time.time()))
                import layout
                return dict(seq=seq,leases={r["id"]:r["expires"] for r in active},layout=layout.revision(db),**inbox)
            docs=[listed(r[0]) for r in db.execute("SELECT body FROM sources WHERE review=? ORDER BY rowid",(review,))]
            rows=[dict(json.loads(r["body"]),id=r["id"],version=r["version"]) for r in db.execute(
                "SELECT body,id,version FROM comments WHERE review=? ORDER BY rowid",(review,))]
            aliases=dict(db.execute("SELECT alias,current_id FROM comment_aliases WHERE review=?",(review,)))
            import markups,layout
            # The sheet view reloads its page of markups when this number moves, instead of receiving every drawing here.
            if client=="dashboard":inbox["pin_refs"]=pin_references(r["id"] for r in rows)
            return dict(seq=seq,docs=docs,rows=rows,work=work_snapshot(db,review),aliases=aliases,markups=markups.revision(db,review),layout=layout.revision(db),**inbox)
        if op=="catalog":
            return {t:[dict(r) for r in db.execute("SELECT * FROM "+t+" ORDER BY rowid")] for t in ("projects","reviews")}
        if op in {"project_create","review_create"}:
            id=key(p.get("id") or newkey()); name=string(p.get("name"),"name",True,220)
            if op=="project_create": db.execute("INSERT INTO projects VALUES(?,?)",(id,name))
            else: db.execute("INSERT INTO reviews VALUES(?,?,?)",(id,key(p.get("project")),name))
            event(db,actor,client,id if op=="review_create" else "",id,op.replace("_","."),p)
            if p.get("details"):
                kind=op.split("_")[0]
                return portfolio.update(db,kind,{"review":id,"id":id,"version":1,"details":p["details"]},actor,client)
            return dict(id=id,name=name)
        if op=="sources_list":
            return [listed(r[0]) for r in db.execute("SELECT body FROM sources WHERE review=? ORDER BY rowid",(review,))]
        if op=="source_get": return source(db,review,p.get("id"))
        if op=="comments_list":
            rows=[dict(json.loads(r["body"]),id=r["id"],version=r["version"]) for r in db.execute("SELECT * FROM comments WHERE review=? ORDER BY rowid",(review,))]
            for k in ("status","owner","ai","scope","doc","page"):
                if k in p: rows=[r for r in rows if r[k]==p[k]]
            query=p.get("query","")
            if not isinstance(query,str):raise Problem("Enter text for the comment search")
            if query:
                query=query.lower()
                former={current for alias,current in db.execute("SELECT alias,current_id FROM comment_aliases WHERE review=?",(review,)) if query in alias.lower()}
                fields=("id","text","title","owner","notes","response","location","reviewer","due")
                rows=[r for r in rows if r["id"] in former or query in " ".join([r.get(k,"") for k in fields]+[str(r.get("meta",{}).get("category") or "")]).lower()]
            offset=p.get("offset",0);limit=p.get("limit",len(rows))
            if type(offset)!=int or type(limit)!=int or min(offset,limit)<0:raise Problem("Use a nonnegative offset and limit")
            return rows[offset:offset+limit]
        if op=="comment_get": return dict(fetch(db,review,p.get("id")),id=comment_id(db,review,p["id"]))
        if op=="comment_create": return insert(db,review,p["comment"],actor,client)
        if op=="comment_delete":return delete_comment(db,review,p,actor,client)
        if op=="comment_renumber":return renumber(db,review,p,actor,client)
        if op=="comment_update":
            id=comment_id(db,review,p.get("id")); old=fetch(db,review,id); version=old.pop("version")
            if type(p.get("version")) is not int or p["version"]!=version: raise Problem("Another edit changed this comment. Refresh it and reapply your changes.",409)
            changes=obj(p["changes"])
            if (p.get("token") or client in {"mcp","embedded"}) and (
                    "response" in changes or changes.get("status") in {"closed","disagreed"}):
                raise Problem("Post the proposed reviewer response with work_ask. The reviewer records the final disposition.",403)
            if p.get("token") or (client=="mcp" and old["status"] in ("handoff","needs_input")):
                require_claim(claim_row(db,review,id),p.get("token"),actor)
            if changes.get("status")=="needs_input" and old["status"]!="needs_input":
                raise Problem("Use work_ask with a question in AI Agent Chat")
            return update_record(db,review,id,old,version,changes,actor,client)
        if op=="events_list":
            seq=int(p.get("after",0)); limit=max(1,min(1000,int(p.get("limit",250))))
            sql="SELECT * FROM events WHERE review=? AND seq>?"; params=[review,seq]
            if p.get("id"):
                id=comment_id(db,review,p["id"])
                sql+=f" AND entity IN {EVENT_IDS}";params.extend((id,review,id))
            sql+=" ORDER BY seq "+("DESC" if p.get("latest") else "ASC")+" LIMIT ?";params.append(limit)
            return [dict(dict(r),changes=json.loads(r["changes"])) for r in db.execute(sql,params)]
        if op=="pdf_annotations":
            import review_evidence
            return review_evidence.annotations(db,review,p["id"],p.get("mode","current"))
        if op=="pdf_thumbnail":
            import review_evidence
            s=source(db,review,p["id"])
            if not s["pages"]:raise Problem("Choose a PDF.")
            with share_transaction(db):
                image=review_evidence._read(review,p["id"],p["page"],0,"",None,True,384)["image"]
            return dict(image=image,page=p["page"],name=s["name"],source=p["id"],revision=document_revision(db,review,p["id"]))
        if op=="document_state":
            revision=document_revision(db,review,p["id"])
            pdf=source(db,review,p["id"])
            info=dict(revision=revision,saved=pdf.get("saved_revision")==revision)
            if client=="dashboard" and not connection_grant():
                info["last_save"]=pdf.get("save_receipt")
            return info
        if op in {"source_add","pdf_import"}:
            if op=="source_add":
                if standalone(db,review):raise Problem("This PDF was opened on its own, so nothing else can be added beside it. Open the other file on its own with pdf_open, or add it to a review in a project.",409)
                try: raw=base64.b64decode(p["content"],validate=True)
                except (ValueError,TypeError): raise Problem("Invalid base64 file content")
                name=string(p["name"],"name",True,250); sid=key(p.get("id") or hashlib.sha256(raw).hexdigest()[:16])
                pages=pdf_info(raw)[0] if name.lower().endswith(".pdf") else []
                return set_source(db,review,sid,name,string(p.get("label",name),"label",True,250),raw,pages,actor,client)
            s=source(db,review,p["id"])
            if not s["pages"]: raise Problem("Select a PDF source")
            import review_evidence
            snapshot=review_evidence.annotations(db,review,s["id"],p.get("mode","current"))
            marks=snapshot["annotations"]
            if "expected" in p:check_revision(db,review,s["id"],p["expected"])
            existing={row[0] for row in db.execute("""SELECT x.value FROM comments c,json_each(c.body,'$.meta.xrefs') x
                          WHERE c.review=? AND json_extract(c.body,'$.doc')=?""",(review,s["id"]))}
            for old in retired_source_comments(db,review,s["id"]):existing.update(old["meta"].get("xrefs",[]))
            items=[]
            for m in marks:
                ref=m.pop("xref")
                if ref in existing: continue
                m["meta"]["xrefs"]=[ref]
                items.append(dict(m,id="A-"+hashlib.sha256((s["id"]+":"+str(ref)).encode()).hexdigest()[:13],doc=s["id"]))
        elif op=="comments_import":
            items=p["comments"]
            if "expected" in p:check_revision(db,review,p.get("id"),p["expected"])
        else: raise Problem("Unknown operation",404)
        if not isinstance(items,list): raise Problem("Expected comments array")
        dry=p.get("dry_run",True)
        if type(dry) is not bool: raise Problem("dry_run must be boolean")
        added=[]; skipped=[]; seen=set(); collisions=[]
        db.execute("SAVEPOINT review_import")
        for raw in items:
            id=key(obj(raw).get("id"));number=number_info(db,review,id);current=number["current_id"] if number else id
            if current in seen: raise Problem("Duplicate input ID "+id)
            seen.add(current)
            if number and number["deleted"]:
                skipped.append(id)
                continue
            found=db.execute("SELECT body FROM comments WHERE review=? AND id=?",(review,current)).fetchone()
            if found:
                old=json.loads(found[0])
                def differs(k):
                    if k not in raw:return False
                    if k in ("x","y") and isinstance(raw[k],(float,int)) and isinstance(old[k],(float,int)):
                        return not math.isclose(raw[k],old[k],rel_tol=0,abs_tol=1e-12)
                    return raw[k]!=old[k]
                if any(differs(k) for k in ("text","doc","page","x","y")): collisions.append(id)
                else: skipped.append(id)
                continue
            # A dry run exercises the identical validation and then rolls back.
            insert(db,review,raw,actor,client,"comment.import");added.append(id)
        if dry or collisions:db.execute("ROLLBACK TO review_import")
        db.execute("RELEASE review_import")
        if collisions and not dry: raise Problem("Import ID conflicts: "+", ".join(collisions),409)
        return dict(dry_run=dry,added=added,skipped=skipped,conflicts=collisions)

