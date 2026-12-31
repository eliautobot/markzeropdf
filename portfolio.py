"""Project and submittal metadata; the original catalog tables stay backwards compatible."""
import datetime
import json

SCHEMA = """
CREATE TABLE IF NOT EXISTS project_details(kind TEXT NOT NULL,id TEXT NOT NULL,version INTEGER NOT NULL,body TEXT NOT NULL,PRIMARY KEY(kind,id));
CREATE TABLE IF NOT EXISTS assistant_sessions(id TEXT PRIMARY KEY,owner TEXT NOT NULL,title TEXT NOT NULL,created TEXT NOT NULL,updated TEXT NOT NULL);
CREATE INDEX IF NOT EXISTS assistant_owner ON assistant_sessions(owner,updated);
CREATE TABLE IF NOT EXISTS assistant_approval(session TEXT PRIMARY KEY REFERENCES assistant_sessions(id),mode TEXT NOT NULL CHECK(mode IN ('manual','auto','readonly')),revision INTEGER NOT NULL);
CREATE TABLE IF NOT EXISTS assistant_turns(id TEXT PRIMARY KEY,session TEXT NOT NULL REFERENCES assistant_sessions(id),created TEXT NOT NULL,touched REAL NOT NULL,status TEXT NOT NULL,body TEXT NOT NULL);
CREATE INDEX IF NOT EXISTS assistant_thread ON assistant_turns(session,created);
CREATE TABLE IF NOT EXISTS assistant_files(id TEXT PRIMARY KEY,session TEXT NOT NULL REFERENCES assistant_sessions(id),name TEXT NOT NULL,bytes BLOB NOT NULL);
"""
FIELDS={"project":("number","client","lead","description","instructions"),"review":("stage","due","lead","description","instructions")}
OPS={
 "workspace_overview":("List projects, their review details and comment progress, with each review's count of documents and markups. A review whose project is null is a PDF that was opened on its own: it also has its number of pages and when it was last opened.",[],[]),
 "carry_forward":("Preview or carry unresolved comments from an earlier review of the same project. Preserve locations only on identical source revisions. Supply a preview stamp as expected when committing.",["review","from_review"],["ids","dry_run","expected"]),
 "project_update":("Rename a project or edit project information and instructions using its current version.",["id","version","details"],["name"]),
 "review_update":("Rename a submittal or edit stage, due date, lead and review instructions using its current version.",["review","version","details"],["name"])
}

def details(db,kind,id):
    row=db.execute("SELECT version,body FROM project_details WHERE kind=? AND id=?",(kind,id)).fetchone()
    return {"version":row[0] if row else 1,"details":json.loads(row[1]) if row else {}}

def update(db,kind,p,actor,client):
    import store
    id=store.key(p["id" if kind=="project" else "review"])
    table={"project":"projects","review":"reviews"}[kind]
    row=db.execute("SELECT name FROM "+table+" WHERE id=?",(id,)).fetchone()
    if not row:raise store.Problem("Unknown "+kind,404)
    old=details(db,kind,id)
    if type(p["version"]) is not int or p["version"]!=old["version"]:raise store.Problem("The details changed. Refresh and retry.",409)
    changed=store.obj(p["details"])
    if changed.keys()-set(FIELDS[kind]):raise store.Problem("Unknown project or review detail")
    new=old["details"]|{k:store.string(v,k,limit=12000 if k in ("description","instructions") else 250) for k,v in changed.items()}
    if new.get("due"):datetime.date.fromisoformat(new["due"])
    name=store.string(p.get("name",row[0]),"name",True,220)
    version=old["version"]+1
    db.execute("UPDATE "+table+" SET name=? WHERE id=?",(name,id))
    db.execute("INSERT OR REPLACE INTO project_details VALUES(?,?,?,?)",(kind,id,version,store.pack(new)))
    store.event(db,actor,client,id if kind=="review" else "",id,kind+".update",{"before":dict(old,name=row[0]),"after":{"name":name,"details":new,"version":version}})
    return dict(id=id,name=name,details=new,version=version)

def overview(db):
    projects=[dict(r) | details(db,"project",r["id"]) for r in db.execute("SELECT * FROM projects ORDER BY rowid")]
    reviews=[]
    counts={}
    for rev,status,n in db.execute("SELECT review,json_extract(body,'$.status'),COUNT(*) FROM comments GROUP BY review,2"):
        counts.setdefault(rev,{})[status]=n
    docs=dict(db.execute("SELECT review,COUNT(*) FROM sources GROUP BY review"))
    drawn=dict(db.execute("SELECT review,COUNT(*) FROM markups GROUP BY review"))
    times=dict(db.execute("SELECT review,MAX(at) FROM events GROUP BY review"))
    for r in db.execute("SELECT * FROM reviews ORDER BY rowid"):
        id=r["id"]
        reviews.append(dict(r) | details(db,"review",id) | {"states":counts.get(id,{}),"documents":docs.get(id,0),"markups":drawn.get(id,0),"updated":times.get(id,"")})
        if r["project"] is None:
            # A PDF opened on its own: the start screen lists these with the one opened last at the top.
            reviews[-1]["opened"]=db.execute("SELECT MAX(at) FROM events WHERE review=? AND entity=? AND action='pdf.open'",(id,id)).fetchone()[0] or ""
            reviews[-1]["pages"]=db.execute("SELECT COALESCE(SUM(json_array_length(body,'$.pages')),0) FROM sources WHERE review=?",(id,)).fetchone()[0]
    return {"projects":projects,"reviews":reviews}

