"""Review-bound connected suggestions. Only the dashboard may decide.

Pending plans live under their existing exactly-once receipt. Decisions
discard the plan. Rebuild previews with the same named, time-limited grant;
never execute an agent request with the dashboard's broader permissions.
"""
import json
import time

import agent_access
import agent_actions
import agent_proposals
import review_workflows
import store
from store import Problem


def canonical(plan):
    """One event per selectable item. Avoid partial multi-action inference."""
    out = []
    for step in plan:
        op, args = step["op"], step["args"]
        if op == "markup_batch":
            for change in args["actions"]:
                verb, fields = next(iter(change.items()))
                data = {"markup": fields} if verb == "create" else fields
                out.append(dict(op="markup_" + verb, args=dict(data, review=args["review"])))
        else:
            out.append(step)
    return out


def current(db, receipt):
    pending = receipt["_pending"]
    if int(time.time()) >= receipt["expires"]:
        return dict(receipt, state="expired")
    if review_workflows.status(db, receipt["review"], 1)["token"] != pending["token"]:
        return dict(receipt, state="stale")
    return receipt


def _save(db, key, receipt):
    db.execute("UPDATE operation_receipts SET receipt=? WHERE review=? AND principal=? AND request_id=?",
               (store.pack(receipt), *key))


def _finish(db, key, receipt, state):
    receipt.pop("_pending", None)
    receipt.update(state=state, decided=store.now())
    _save(db, key, receipt)
    return {"id": receipt["id"], "state": state}


def _purge(db, revoked=None):
    for row in db.execute("""SELECT review, principal, request_id, receipt FROM operation_receipts
            WHERE json_extract(receipt,'$.state')='pending'
            AND (json_extract(receipt,'$.expires')<=? OR json_extract(receipt,'$._pending.connection')=?)""",
            (int(time.time()), revoked)).fetchall():
        value = json.loads(row["receipt"])
        reason = "revoked" if revoked and value["_pending"]["connection"] == revoked else "expired"
        _finish(db, tuple(row)[:3], value, reason)


def retire(connection):
    with store.connection(True) as db:
        _purge(db, connection)


def submit(db, key, grant, fingerprint, steps, token, effects):
    review, principal, request = key
    if not effects or not grant["review"] or grant["review"] != review:
        raise Problem("An approval request needs a review and at least one change.")
    _purge(db)
    count = db.execute("""SELECT count(*) FROM operation_receipts
            WHERE principal=? AND json_extract(receipt,'$.state')='pending'""", (principal,)).fetchone()[0]
    if count >= 16:
        raise Problem("This connection has 16 open requests. Wait for a decision before sending another.", 409)
    now = int(time.time())
    # A key may have been revoked between HTTP authorization and this write.
    with agent_access.connection() as access:
        active = access.execute("SELECT id FROM connections WHERE id=? AND revoked IS NULL AND expires>?",
                                (grant["id"], now)).fetchone()
    if not active:
        raise Problem("This connection is no longer available.", 403)
    receipt = dict(state="pending", review=review, request_id=request, id=store.newkey(),
                   created=store.now(), agent=grant["name"], changes=len(effects),
                   expires=min(grant["expires"], now + 86400),
                   _pending=dict(connection=grant["id"], token=token, steps=steps,
                                 effects=agent_actions.digest(effects)))
    db.execute("INSERT INTO operation_receipts VALUES(?,?,?,?,?)", (*key, fingerprint, store.pack(receipt)))
    return receipt


def _connection(value):
    with agent_access.connection() as access:
        row = access.execute("""SELECT id,generation,role,review,name,downloads FROM connections
                WHERE id=? AND role='suggest' AND review=? AND revoked IS NULL AND expires>?""",
                (value["_pending"]["connection"], value["review"], int(time.time()))).fetchone()
    if not row:
        raise Problem("This connection has expired or was revoked. Dismiss the request.", 409)
    return dict(row)


def _describe(value, name):
    return dict(id=value["id"], review=value["review"], name=name, agent=value["agent"],
                created=value["created"], expires=value["expires"], state=value["state"],
                changes=value["changes"], request_id=value["request_id"],
                can_undo=value.get("can_undo", False), applied=value.get("applied"))


def owner(op, p):
    import agent_history
    import review_evidence
    import workspace_agent
    # Access.control serializes this against grant changes. The write lock
    # also covers preview replay, revision checks, application and receipt.
    with store.connection(True) as db:
        _purge(db)
        if op == "connections_inbox":
            params = []
            scope = ""
            if p.get("review"):
                scope = "AND r.review=?"
                params.append(store.key(p["review"]))
            rows = db.execute("""SELECT r.receipt, v.name FROM operation_receipts r JOIN reviews v ON v.id=r.review
                   WHERE json_type(r.receipt,'$.id')='text' """ + scope +
                   """ ORDER BY (json_extract(r.receipt,'$.state')='pending') DESC, r.rowid DESC LIMIT 100""", params)
            return {"items": [_describe(json.loads(x["receipt"]), x["name"]) for x in rows]}

        ident = store.key(p.get("id"))
        row = db.execute("""SELECT r.*,v.name FROM operation_receipts r JOIN reviews v ON v.id=r.review
                            WHERE json_extract(r.receipt,'$.id')=?""", (ident,)).fetchone()
        if not row:
            raise Problem("This request is no longer available.", 404)
        key = (row["review"], row["principal"], row["request_id"])
        value = json.loads(row["receipt"])
        decision = p.get("decision")
        if op == "connections_undo":
            if value["state"] == "undone":
                return _describe(value, row["name"])
            if value["state"] != "applied" or not value.get("can_undo"):
                raise Problem("This request cannot be undone.", 409)
            value["undone_at"] = agent_history.undo(db, value.pop("_undo"), "Reviewer", "dashboard")
            value["can_undo"] = False
            _finish(db, key, value, "undone")
            return _describe(value, row["name"])
        if value["state"] != "pending":
            if op == "connections_decide":
                return _describe(value, row["name"])
            raise Problem("This request is no longer pending. Refresh the inbox.", 409)
        if op == "connections_decide" and decision == "reject":
            return _finish(db, key, value, "rejected")
        if current(db, value)["state"] != "pending":
            raise Problem("The review changed or this request expired. Dismiss it and request a new preview.", 409)
        grant = _connection(value)
        review = value["review"]
        if (not agent_access.matches_review(db, review, grant["generation"]) or
                agent_actions.digest(("grant", grant["id"])) != key[1]):
            raise Problem("The shared review changed. Dismiss this request.", 409)
        pending = value["_pending"]
        if agent_actions.digest(pending["steps"]) != row["request_hash"]:
            raise Problem("The original request could not be verified.", 409)
        actor = grant["name"] + " · " + grant["id"][:6]
        plan = canonical(agent_actions.prepare(review, pending["steps"], grant, key))

        def invoke(name, args):
            if name == "source_read":
                return review_evidence.page_read(**args)
            return store.execute(name, args, "mcp", actor)

        def transact(*args, **kwargs):
            return workspace_agent.transact(*args, **kwargs, runner=invoke)

        with store.guard_review(grant):
            diffs = []
            _, effects = transact(plan, actor, None, db=db, comparisons=diffs)
            if len(plan) != len(effects) or pending["effects"] != agent_actions.digest(effects):
                raise Problem("These edits no longer match the suggestion. Request a fresh preview.", 409)
            for i, item in enumerate(plan):
                item["parts"] = [dict(indexes=[i])]
            data = dict(actor=actor, plan=plan, summary=effects, comparisons=agent_proposals.snapshots(db, effects, diffs))
            if op == "connections_inspect":
                return dict(_describe(value, row["name"]), expected=pending["effects"],
                            items=[dict(op=step["op"], args=step["args"], event=effect, comparison=compare)
                                   for step, effect, compare in zip(plan, effects, data["comparisons"])])
            selected = p.get("selected")
            if not isinstance(selected, list) or not selected:
                raise Problem("Choose at least one change first.")
            if p.get("expected") != pending["effects"]:
                raise Problem("Reopen the request and inspect the proposed edits first.", 409)
            if op == "connections_preview":
                index = p.get("index")
                if type(index) is not int or not 0 <= index < len(effects):
                    raise Problem("Choose a valid edit.")
                return agent_proposals.preview(db, data, index, None, True, transact, selected)
            if op != "connections_decide" or decision != "approve":
                raise Problem("Choose approve or reject.")
            chosen, summary = agent_proposals.selection(data, selected)
            try:
                transact(chosen, actor, None, db=db, expected=summary)
                transact(chosen, actor, None, db=db, expected=summary, commit=True, receipt=value)
            except (Problem, KeyError):
                raise Problem("The selection has dependencies. Include its related edits or ask for a new request. Nothing changed.", 409) from None
            if int(time.time()) >= value["expires"]:
                raise Problem("This request expired during approval. No changes saved.", 409)
            value.update(applied=len(summary), skipped=len(effects)-len(summary), selected=sorted(selected),
                         events=[dict(id=e["id"], action=e["action"]) for e in summary])
            _finish(db, key, value, "applied")
            return _describe(value, row["name"])
