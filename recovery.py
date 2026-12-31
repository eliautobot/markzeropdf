"""Consistent review backups with verified restore into a new directory."""
from contextlib import closing
import hashlib
import os
from pathlib import Path
import re
import shutil
import sqlite3
import tempfile
import uuid
import zipfile

import store
from store import Problem


def before_upgrade(version):
    """No writes to an old database until all reachable files are safely archived."""
    from datetime import datetime, timezone
    folder=store.DATA / "snapshots"
    stamp=datetime.now(timezone.utc).strftime("%Y%m%d-%H%M%S-%fZ")
    try:
        folder.mkdir(exist_ok=True)
        # Private, single-use name: concurrent openers must never share a
        # destination, even if the platform clock only has second resolution.
        name = f"before-v{version}-to-v{store.DATA_VERSION}-{stamp}-{uuid.uuid4().hex}.zip"
        _archive(folder / name, migrating=True)
    except (Problem, OSError, sqlite3.Error) as exc:
        raise Problem("Upgrade paused before changing the workspace. Check disk space and restore any missing source or page history files. "+str(exc),409) from exc


def inventory(database, *, migrating=False):
    with closing(sqlite3.connect(database.as_uri()+"?mode=ro",uri=True)) as db:
        if db.execute("PRAGMA integrity_check").fetchone()[0] != "ok" or db.execute("PRAGMA foreign_key_check").fetchone():
            raise Problem("The review database failed its integrity check.")
        tables={row[0] for row in db.execute("SELECT name FROM sqlite_master WHERE type='table'")}
        for table in ("projects","reviews","sources","comments","events"):
            db.execute("SELECT 1 FROM "+table+" LIMIT 1")
        if "work_claims" not in tables and not migrating and db.execute("PRAGMA user_version").fetchone()[0]:
            raise Problem("The review database has no work claims table.")
        refs = dict(db.execute("SELECT json_extract(body,'$.sha256'),json_extract(body,'$.size') FROM sources"))
        refs.update(db.execute("SELECT json_extract(body,'$.original.sha256'),json_extract(body,'$.original.size') FROM sources WHERE json_type(body,'$.original')='object'"))
        # Stamp images sit in the same file store. A backup made before stamps existed has no such table.
        if db.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='stamps'").fetchone():
            refs.update(db.execute("SELECT json_extract(body,'$.sha256'),json_extract(body,'$.size') FROM stamps"))
        if "page_edits" in tables:
            for side in ("before", "after"):
                for digest, size in db.execute(f"SELECT json_extract(body,'$.{side}.sha256'),json_extract(body,'$.{side}.size') FROM page_edits"):
                    if digest in refs and refs[digest] != size:
                        raise Problem("Conflicting page history file sizes. Check the original workspace.")
                    refs[digest]=size
        if any(not isinstance(h,str) or not re.fullmatch(r"[a-f0-9]{64}", h) or type(size) is not int or size < 0 for h,size in refs.items()):
            raise Problem("Invalid source manifest.")
        return refs


def transfer(src, dest, expected_size, digest):
    h=hashlib.sha256()
    count=0
    while chunk:=src.read(1024*1024):
        count+=len(chunk)
        if count>expected_size:
            raise Problem("Source exceeds its registered length.")
        h.update(chunk)
        dest.write(chunk)
    if count!=expected_size or h.hexdigest()!=digest:
        raise Problem("A registered source failed its checksum.")


def backup(destination):
    """Write to a user-selected name, never replacing an earlier backup."""
    return _archive(Path(destination).absolute(), migrating=False)


def _archive(dest, *, migrating):
    if os.path.lexists(dest):
        raise Problem("Choose a new backup filename.")
    with tempfile.TemporaryDirectory(dir=dest.parent) as temp:
        root=Path(temp)
        database=root/"reviews.sqlite3"
        with closing(sqlite3.connect((store.DATA/"reviews.sqlite3").as_uri()+"?mode=ro",uri=True)) as live, closing(sqlite3.connect(database)) as copy:
            live.backup(copy)
        refs=inventory(database, migrating=migrating)
        missing=[h for h in refs if not (store.DATA/"files"/h).is_file()]
        if missing:
            raise Problem(f"Cannot back up: {len(missing)} referenced source or page history files missing, starting with {missing[0][:12]}.",409)
        archive=root/"review.zip"
        with zipfile.ZipFile(archive,"x",compression=zipfile.ZIP_DEFLATED,compresslevel=1) as z:
            z.write(database,"reviews.sqlite3")
            for digest,size in refs.items():
                with (store.DATA/"files"/digest).open("rb") as src, z.open("files/"+digest,"w") as output:
                    transfer(src,output,size,digest)
        # Close the ZIP (including its central directory) and persist its
        # contents before publishing. A failure must leave the old schema in
        # place, not a partial backup presented as a successful migration.
        with archive.open("r+b") as handle:
            os.fsync(handle.fileno())
        if migrating:
            # Generated names are private to this snapshot. Same-volume
            # rename is atomic even on app storage which disallows hard links.
            os.rename(archive, dest)
            if hasattr(os, "O_DIRECTORY"):
                fd = os.open(dest.parent, os.O_RDONLY | os.O_DIRECTORY)
                try:
                    os.fsync(fd)
                finally:
                    os.close(fd)
        elif os.name == "nt":
            # On Windows rename is a no-replace operation (also on exFAT).
            os.rename(archive, dest)
        else:
            # For caller-chosen POSIX names a rename could overwrite a file
            # created during the backup. Publication must be exclusive.
            os.link(archive, dest)
    return {"backup":str(dest),"sources":len(refs)}


def restore(archive,destination):
    dest=Path(destination).resolve()
    if dest.exists():
        raise Problem("Restore into a new directory.")
    with tempfile.TemporaryDirectory(dir=dest.parent) as temp, zipfile.ZipFile(archive) as z:
        restored=Path(temp)/"restored"
        files=restored/"files"
        files.mkdir(parents=True)
        database=restored/"reviews.sqlite3"
        with z.open("reviews.sqlite3") as src, database.open("xb") as out:
            shutil.copyfileobj(src,out)
        refs=inventory(database)
        names=set(z.namelist())
        missing=[h for h in refs if "files/"+h not in names]
        if missing:
            raise Problem(f"Incomplete archive: {len(missing)} source or page history files missing. Older backups may omit Undo/Redo. Make a fresh backup from the original workspace.",409)
        for digest,size in refs.items():
            with z.open("files/"+digest) as src, (files/digest).open("xb") as out:
                transfer(src,out,size,digest)
        restored.rename(dest)
    return {"restored":str(dest),"sources":len(refs)}

