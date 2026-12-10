"""Persist result handoffs between operators, with source and notice gates."""
from ..codec import decode, encode
from ..errors import ServiceError
from . import advisories, releases, segments


def configure(db):
    db.execute("""
        CREATE TABLE IF NOT EXISTS handoff (
            ticket TEXT PRIMARY KEY,
            collection TEXT NOT NULL,
            step INTEGER NOT NULL,
            created INTEGER NOT NULL,
            digest TEXT NOT NULL,
            query TEXT NOT NULL,
            candidate TEXT,
            snapshot TEXT NOT NULL,
            result TEXT NOT NULL,
            FOREIGN KEY(collection,step) REFERENCES activation(key,step)
        )
    """)
    db.execute("""
        CREATE TABLE IF NOT EXISTS resolution (
            ticket TEXT PRIMARY KEY REFERENCES handoff(ticket),
            resolved INTEGER NOT NULL,
            decision TEXT NOT NULL,
            note TEXT NOT NULL
        )
    """)
    db.execute("CREATE INDEX IF NOT EXISTS handoff_queue ON handoff(collection,created,ticket)")


def read(db, ticket):
    key = releases.identifier(ticket)
    row = db.execute(
        """SELECT h.*,r.resolved,r.decision,r.note FROM handoff h
           LEFT JOIN resolution r ON r.ticket=h.ticket WHERE h.ticket=?""", (key,),
    ).fetchone()
    if row is None:
        raise ServiceError(404, "ticket_unknown", "No such handoff")
    return {"ticket": key, "key": row["collection"], "step": row["step"], "created": row["created"],
            "digest": row["digest"], "query": decode(row["query"].encode()), "candidate": row["candidate"],
            "notice": decode(row["snapshot"].encode()), "result": decode(row["result"].encode()),
            "resolution": None if row["resolved"] is None else {
                "decision": row["decision"], "resolved": row["resolved"], "note": row["note"]}}


def preview(db, data, rank):
    release = releases.get(db, data["key"])
    instant = releases.integer(data["time"])
    notes = advisories.current(db, release.key, instant)
    response = rank(release.view, data["query"], notes)
    return response | {"step": release.step, "revision": release.revision, "checksum": release.checksum}


def issue(db, data, rank):
    ticket = releases.identifier(data["ticket"])
    digest = releases.signature(data)
    if db.execute("SELECT 1 FROM handoff WHERE ticket=?", (ticket,)).fetchone():
        previous = read(db, ticket)
        if digest != previous["digest"]:
            raise ServiceError(409, "ticket_reused", "Ticket already binds a different input")
        return {"ticket": ticket, "candidate": previous["candidate"], "created": False,
                "step": previous["step"], "result": previous["result"]}
    report = preview(db, data, rank)
    step = report["step"]
    if releases.integer(data["step"], 1) != step:
        raise ServiceError(409, "query_version_moved", "Repeat the query before issuing a handoff")
    if report["status"] != "accepted":
        raise ServiceError(409, "not_decidable", "An ambiguous or empty result cannot be handed off")
    top = report["results"][0]["id"]
    if data["candidate"] != top:
        raise ServiceError(409, "recommendation_moved", "Selected candidate differs from current first match")
    keys = [row["id"] for row in report["results"]]
    current = advisories.snapshot(db, data["key"], data["time"], keys)
    db.execute("INSERT INTO handoff VALUES (?,?,?,?,?,?,?,?,?)",
               (ticket, data["key"], step, data["time"], digest, encode(data["query"]), top,
                encode(current), encode(report)))
    return {"ticket": ticket, "candidate": top, "created": True, "step": step, "result": report}


def freshness(db, saved, when, rank):
    if releases.head(db, saved["key"]) != saved["step"]:
        return "segment_changed"
    query = {"key": saved["key"], "time": when, "query": saved["query"]}
    result = preview(db, query, rank)
    if result["status"] != "accepted" or result["results"][0]["id"] != saved["candidate"]:
        return "decision_changed"
    if result["results"] != saved["result"]["results"]:
        return "evidence_changed"
    if advisories.snapshot(db, saved["key"], when, saved["notice"]) != saved["notice"]:
        return "notice_changed"
    return "current"


def inspect(db, data, rank):
    row = read(db, data["ticket"])
    when = releases.integer(data["time"], row["created"])
    return row | {"freshness": freshness(db, row, when, rank)}


def resolve(db, data, rank, final):
    saved = read(db, data["ticket"])
    decision = data["decision"]
    when = releases.integer(data["time"], saved["created"])
    note = segments.text(data["note"], 140)
    if decision not in {final, "dismissed"}:
        raise ValueError("Unknown resolution")
    expected = {"decision": decision, "resolved": when, "note": note}
    if saved["resolution"] is not None:
        if saved["resolution"] != expected:
            raise ServiceError(409, "already_resolved", "A ticket can only be resolved once")
        return {"ticket": saved["ticket"], "resolution": expected, "changed": False}
    if decision == final:
        recent = freshness(db, saved, when, rank)
        if recent != "current":
            raise ServiceError(409, recent, "Query and issue a replacement handoff")
    db.execute("INSERT INTO resolution VALUES (?,?,?,?)", (saved["ticket"], when, decision, note))
    return {"ticket": saved["ticket"], "resolution": expected, "changed": True}


def work_queue(db, data):
    rows = db.execute(
        """SELECT h.ticket,h.created,h.step,h.candidate,r.decision FROM handoff h
           LEFT JOIN resolution r ON h.ticket=r.ticket WHERE h.collection=? AND h.created>=?
           ORDER BY h.created DESC,h.ticket DESC LIMIT ?""",
        (releases.identifier(data["key"]), releases.integer(data.get("since", 0)),
         releases.integer(data.get("limit", 30), 1, 100)),
    )
    return {"queue": [dict(row) for row in rows]}


def pending_totals(db, data):
    key = releases.identifier(data["key"])
    when = releases.integer(data["time"])
    rows = db.execute(
        """SELECT h.step,count(*) AS total,sum(CASE WHEN r.ticket IS NULL THEN 1 ELSE 0 END) AS pending
           FROM handoff h LEFT JOIN resolution r ON h.ticket=r.ticket
           WHERE h.collection=? AND h.created<=? GROUP BY h.step ORDER BY h.step DESC LIMIT 100""",
        (key, when),
    ).fetchall()
    current = releases.head(db, key)
    return {"current_step": current, "stages": [dict(row) | {"stale": row["step"] != current} for row in rows]}
