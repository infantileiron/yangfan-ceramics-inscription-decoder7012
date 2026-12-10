"""Temporary operational notices override retrieval without rebuilding postings."""
from dataclasses import dataclass

from ..errors import ServiceError
from . import releases, segments


@dataclass(frozen=True)
class Notice:
    target: str
    sequence: int
    begin: int
    until: int
    mode: str
    reason: str


def configure(db):
    db.execute("""
        CREATE TABLE IF NOT EXISTS service_notice (
            collection TEXT NOT NULL,
            target TEXT NOT NULL,
            seq INTEGER NOT NULL,
            begin INTEGER NOT NULL,
            until INTEGER NOT NULL,
            mode TEXT NOT NULL,
            reason TEXT NOT NULL,
            PRIMARY KEY(collection,target,seq)
        )
    """)
    db.execute("""CREATE INDEX IF NOT EXISTS notices_by_time
                   ON service_notice(collection,begin,target,seq)""")


def parse(data, modes):
    key = releases.identifier(data["target"])
    sequence = releases.integer(data["sequence"], 1)
    begin = releases.integer(data["begin"])
    until = releases.integer(data["until"], begin+1)
    mode = data["mode"]
    if mode not in {*modes, "clear"}:
        raise ValueError("Notice mode cannot apply to this collection")
    return Notice(key, sequence, begin, until, mode, segments.text(data["reason"], 120))


def payload(row):
    return Notice(row["target"], row["seq"], row["begin"], row["until"], row["mode"], row["reason"])


def post(db, data, modes):
    key = releases.identifier(data["key"])
    notice = parse(data, modes)
    active = releases.get(db, key)
    if notice.target not in active.view["records"]:
        raise ServiceError(404, "target_unknown", "Notice refers to an unlisted record")
    if releases.integer(data["step"], 1) != active.step:
        raise ServiceError(409, "notice_context_moved", "Reload the current record before posting")
    previous = db.execute(
        "SELECT * FROM service_notice WHERE collection=? AND target=? ORDER BY seq DESC LIMIT 1",
        (key, notice.target),
    ).fetchone()
    if previous:
        prior = payload(previous)
        if prior == notice:
            return {"sequence": prior.sequence, "created": False}
        if notice.sequence != prior.sequence+1 or notice.begin < prior.begin:
            raise ServiceError(409, "notice_order", "Sequence must increase by one and event time cannot move back")
    elif notice.sequence != 1:
        raise ServiceError(409, "notice_order", "Start a notice history at sequence one")
    db.execute(
        "INSERT INTO service_notice VALUES (?,?,?,?,?,?,?)",
        (key, notice.target, notice.sequence, notice.begin, notice.until, notice.mode, notice.reason),
    )
    return {"sequence": notice.sequence, "created": True}


def current(db, key, when):
    key = releases.identifier(key)
    instant = releases.integer(when)
    rows = db.execute(
        """SELECT s.* FROM service_notice s JOIN
           (SELECT target,max(seq) AS latest FROM service_notice
            WHERE collection=? AND begin<=? GROUP BY target) selected
           ON s.target=selected.target AND s.seq=selected.latest
           WHERE s.collection=? AND s.until>? AND s.mode<>'clear' ORDER BY s.target""",
        (key, instant, key, instant),
    )
    return {row["target"]: payload(row) for row in rows}


def overview(db, data):
    active = releases.get(db, data["key"])
    notices = current(db, active.key, data["time"])
    return {"step": active.step, "notices": [
        body(notice) | {"in_release": key in active.view["records"]}
        for key, notice in notices.items()
    ]}


def body(notice):
    return {"id": notice.target, "sequence": notice.sequence, "mode": notice.mode,
            "begin": notice.begin, "until": notice.until, "reason": notice.reason}


def timeline(db, data):
    rows = db.execute(
        """SELECT * FROM service_notice WHERE collection=? AND target=? AND seq<?
           ORDER BY seq DESC LIMIT ?""",
        (releases.identifier(data["key"]), releases.identifier(data["target"]),
         releases.integer(data.get("before", 2**53-1), 1), releases.integer(data.get("limit", 20), 1, 100)),
    )
    return {"history": [body(payload(row)) for row in rows]}


def reason(notices, key):
    notice = notices.get(key)
    return None if notice is None else {"mode": notice.mode, "sequence": notice.sequence}


def snapshot(db, key, when, keys):
    notices = current(db, key, when)
    return {target: reason(notices, target) for target in sorted(set(keys))}


def transitions(db, data):
    key = releases.identifier(data["key"])
    start = releases.integer(data["start"])
    end = releases.integer(data["end"], start+1)
    wanted = segments.id_list(data.get("targets", []))
    # Endpoints from superseded rows can be candidates but never generate false transitions.
    endpoints = db.execute(
        """SELECT begin AS at FROM service_notice WHERE collection=? AND begin>=? AND begin<?
           UNION SELECT until AS at FROM service_notice WHERE collection=? AND until>=? AND until<?
           ORDER BY at LIMIT 501""", (key, start, end, key, start, end),
    ).fetchall()
    if len(endpoints) > 500:
        raise ValueError("Narrow the notice transition window")
    events = []
    for row in endpoints:
        at = row["at"]
        old = current(db, key, at-1) if at else {}
        new = current(db, key, at)
        targets = set(wanted) if wanted else old.keys() | new.keys()
        for target in sorted(targets):
            before, now = reason(old, target), reason(new, target)
            if before != now:
                events.append({"time": at, "id": target, "before": before, "after": now})
    return {"changes": events}
