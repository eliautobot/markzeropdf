"""Guarded compensation for one applied agent transaction.

The receipt points into the existing workspace activity journal. It never
archives an extra copy of private content. A later write, signoff, deleted
review, missing journal entry or active handoff invalidates the entire undo.
"""
import json

import markups
import review_workflows
import store
from store import Problem

SUPPORTED = {"markup.create", "markup.update", "markup.delete",
             "comment.create", "comment.import", "comment.update"}
CONFLICT = "This review changed since those edits. Nothing was undone. Review the current version first."


def _allowed(db, rows):
    if not rows or len(rows) > 1000:
        return False
    review = rows[0]["review"]
    for row in rows:
        if row["action"] not in SUPPORTED or row["review"] != review:
            return False
        if row["action"].startswith("comment."):
            # Approval, disposition, renumbering and queue/claim changes
            # have independent semantics. Never undo part of a workflow.
            c = store.fetch(db, review, row["entity"])
            if c["status"] in ("handoff", "needs_input", "closed", "disagreed"):
                return False
            if store.claim_row(db, review, row["entity"]):
                return False
            if row["action"] == "comment.update":
                if {"status", "response", "ai", "linked"}.intersection(json.loads(row["changes"])):
                    return False
    return True


def checkpoint(db, after):
    rows = db.execute("SELECT seq,review,entity,action,changes FROM events WHERE seq>? ORDER BY seq", (after,)).fetchall()
    if not rows or not all(row["action"] in SUPPORTED for row in rows) or not _allowed(db, rows):
        return None
    review = rows[0]["review"]
    return dict(review=review, first=rows[0]["seq"], last=rows[-1]["seq"], count=len(rows),
                token=review_workflows.status(db, review, 1)["token"])


def _drawing(db, row, event, actor, client):
    review, mid = row["review"], row["entity"]
    if row["action"] == "markup.create":
        _, version = markups._load(db, review, mid)
        markups._delete(db, review, mid, version, actor, client)
    elif row["action"] == "markup.delete":
        # Restore the original record and author, not a copy owned by the
        # undoing user. The old ID also restores any real PDF binding.
        body = event["before"]
        markups.shapes(db, review, body, {})
        db.execute("INSERT INTO markups VALUES(?,?,?,?,?,?)",
                   (review, mid, int(event["version"]) + 1, body["doc"], body["page"], store.pack(body)))
        store.event(db, actor, client, review, mid, "markup.create", dict(markups._summary(body), after=body))
    else:
        body, version = markups._load(db, review, mid)
        for field, value in event["after"].items():
            if body.get(field) != value:
                raise Problem(CONFLICT, 409)
        for k, value in event["before"].items():
            if value is None:
                body.pop(k, None)
            else:
                body[k] = value
        markups.shapes(db, review, body, {})
        db.execute("UPDATE markups SET body=?,version=? WHERE review=? AND id=?",
                   (store.pack(body), version + 1, review, mid))
        store.event(db, actor, client, review, mid, "markup.update",
                    dict(markups._summary(body), before=event["after"], after=event["before"]))


def _comment(db, row, event, actor, client):
    review, cid = row["review"], row["entity"]
    comment = store.fetch(db, review, cid)
    version = comment.pop("version")
    if store.comment_id(db, review, cid) != cid:
        raise Problem(CONFLICT, 409)
    if row["action"] in ("comment.create", "comment.import"):
        store.delete_comment(db, review, dict(id=cid, version=version), actor, client)
    else:
        if any(comment.get(k) != field["after"] for k, field in event.items()):
            raise Problem(CONFLICT, 409)
        changes = {k: field["before"] for k, field in event.items()}
        store.update_record(db, review, cid, comment, version, changes, actor, client)


def undo(db, marker, actor, client):
    if not marker:
        raise Problem("This operation cannot be undone as one edit.", 409)
    review = marker["review"]
    store.require_review(db, review)
    rows = db.execute("SELECT seq,review,entity,action,changes FROM events "
                      "WHERE review=? AND seq BETWEEN ? AND ? ORDER BY seq DESC",
                      (review, marker["first"], marker["last"])).fetchall()
    later = db.execute("SELECT 1 FROM events WHERE review=? AND seq>? "
                       "AND action NOT IN ('pdf.open','pdf.save','review.access') LIMIT 1",
                       (review, marker["last"])).fetchone()
    if (later or len(rows) != marker["count"] or
            marker["token"] != review_workflows.status(db, review, 1)["token"] or not _allowed(db, rows)):
        raise Problem(CONFLICT, 409)
    actor = store.string(actor, "actor", True, 200)
    # Enclosed in the caller's write transaction, including its receipt.
    for row in rows:
        inverse = _drawing if row["action"].startswith("markup.") else _comment
        inverse(db, row, json.loads(row["changes"]), actor, client)
    return store.now()
