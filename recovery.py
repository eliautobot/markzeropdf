"""Consistent review backups with verified restore into a new directory."""
from contextlib import closing
import hashlib
import os
from pathlib import Path
import re
import shutil
import sqlite3
import tempfile
import zipfile

import store
from store import Problem


def inventory(database):
    with closing(sqlite3.connect(database.as_uri()+"?mode=ro",uri=True)) as db:
        if db.execute("PRAGMA integrity_check").fetchone()[0] != "ok" or db.execute("PRAGMA foreign_key_check").fetchone():
            raise Problem("The review database failed its integrity check.")
        for table in ("projects","reviews","sources","comments","events","work_claims"):
            db.execute("SELECT 1 FROM "+table+" LIMIT 1")
        refs = dict(db.execute("SELECT json_extract(body,'$.sha256'),json_extract(body,'$.size') FROM sources"))
        # Stamp images sit in the same file store. A backup made before stamps existed has no such table.
        if db.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='stamps'").fetchone():
            refs.update(db.execute("SELECT json_extract(body,'$.sha256'),json_extract(body,'$.size') FROM stamps"))
        if any(not re.fullmatch(r"[a-f0-9]{64}", h) or type(size) is not int or size < 0 for h,size in refs.items()):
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
    dest=Path(destination).resolve()
    if dest.exists():
        raise Problem("Choose a new backup filename.")
    with tempfile.TemporaryDirectory(dir=dest.parent) as temp:
        root=Path(temp)
        database=root/"reviews.sqlite3"
        with closing(sqlite3.connect((store.DATA/"reviews.sqlite3").as_uri()+"?mode=ro",uri=True)) as live, closing(sqlite3.connect(database)) as copy:
            live.backup(copy)
        refs=inventory(database)
        archive=root/"review.zip"
        with zipfile.ZipFile(archive,"x",compression=zipfile.ZIP_DEFLATED,compresslevel=1) as z:
            z.write(database,"reviews.sqlite3")
            for digest,size in refs.items():
                with (store.DATA/"files"/digest).open("rb") as src, z.open("files/"+digest,"w") as output:
                    transfer(src,output,size,digest)
        # Same-volume hard link publishes the complete archive without replacing an existing backup.
        os.link(archive,dest)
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
        for digest,size in refs.items():
            with z.open("files/"+digest) as src, (files/digest).open("xb") as out:
                transfer(src,out,size,digest)
        restored.rename(dest)
    return {"restored":str(dest),"sources":len(refs)}

