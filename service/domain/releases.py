"""Immutable prepared revisions, release compare-and-swap and deliberate rollback."""
from collections.abc import Callable
from dataclasses import dataclass
import hashlib
import re

from ..codec import decode, encode
from ..errors import ServiceError


@dataclass(frozen=True)
class Release:
    key: str
    step: int
    revision: int
    checksum: str
    view: dict


def identifier(value):
    if not isinstance(value, str) or not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9_.-]{0,59}", value):
        raise ValueError("Use a nonempty identifier of at most 60 characters")
    return value


def integer(value, lower=0, upper=2**53-1):
    if type(value) is not int or not lower <= value <= upper:
        raise ValueError(f"Expected integer in {lower}..{upper}")
    return value


def signature(value):
    return hashlib.sha256(encode(value).encode()).hexdigest()


def configure(db):
    db.execute("""
        CREATE TABLE IF NOT EXISTS prepared_release (
            key TEXT NOT NULL,
            revision INTEGER NOT NULL,
            base_step INTEGER NOT NULL,
            checksum TEXT NOT NULL,
            view TEXT NOT NULL,
            PRIMARY KEY(key, revision)
        )
    """)
    db.execute("""
        CREATE TABLE IF NOT EXISTS activation (
            key TEXT NOT NULL,
            step INTEGER NOT NULL,
            revision INTEGER NOT NULL,
            cause TEXT NOT NULL,
            PRIMARY KEY(key, step),
            FOREIGN KEY(key, revision) REFERENCES prepared_release(key, revision)
        )
    """)


def head(db, key):
    identifier(key)
    return db.execute("SELECT max(step) FROM activation WHERE key=?", (key,)).fetchone()[0] or 0


def get(db, key, step=None):
    key = identifier(key)
    if step is None:
        step = head(db, key)
    row = db.execute(
        """SELECT a.key,a.step,p.revision,p.checksum,p.view FROM activation a
           JOIN prepared_release p ON p.key=a.key AND p.revision=a.revision
           WHERE a.key=? AND a.step=?""",
        (key, integer(step)),
    ).fetchone()
    if row is None:
        raise ServiceError(404, "unpublished", "No matching activated revision")
    return Release(row["key"], row["step"], row["revision"], row["checksum"], decode(row["view"].encode()))


def stage(db, key, expected, build: Callable):
    key = identifier(key)
    expected = integer(expected)
    current = head(db, key)
    if expected != current:
        raise ServiceError(409, "release_moved", "Provide the active release step")
    parent = get(db, key).view if current else {}
    compiled = build(parent)
    digest = signature(compiled)
    existing = db.execute(
        "SELECT revision FROM prepared_release WHERE key=? AND base_step=? AND checksum=? ORDER BY revision LIMIT 1",
        (key, expected, digest),
    ).fetchone()
    if existing:
        return {"revision": existing["revision"], "checksum": digest, "created": False}
    latest = db.execute("SELECT max(revision) FROM prepared_release WHERE key=?", (key,)).fetchone()[0] or 0
    db.execute("INSERT INTO prepared_release VALUES (?,?,?,?,?)", (key, latest+1, expected, digest, encode(compiled)))
    return {"revision": latest+1, "checksum": digest, "created": True}


def activate(db, data, allow_rollback=False):
    key = identifier(data["key"])
    revision = integer(data["revision"], 1)
    current = integer(data["base_step"])
    cause = data["cause"]
    if not isinstance(cause, str) or not cause.strip() or len(cause) > 160:
        raise ValueError("Give a reason of at most 160 characters")
    if current != head(db, key):
        raise ServiceError(409, "release_moved", "Activation was prepared against a different step")
    row = db.execute("SELECT * FROM prepared_release WHERE key=? AND revision=?", (key, revision)).fetchone()
    if row is None:
        raise ServiceError(404, "revision_missing", "No such prepared revision")
    if current and get(db, key).revision == revision:
        return {"step": current, "revision": revision, "changed": False}
    used = db.execute("SELECT 1 FROM activation WHERE key=? AND revision=?", (key, revision)).fetchone()
    if allow_rollback and used is None:
        raise ServiceError(409, "not_historical", "Rollback needs a previously active revision")
    if not allow_rollback and row["base_step"] != current:
        raise ServiceError(409, "stale_preparation", "Prepare edited input again on top of the active step")
    db.execute("INSERT INTO activation VALUES (?,?,?,?)", (key, current+1, revision, cause.strip()))
    return {"step": current+1, "revision": revision, "changed": True}


def history(db, data):
    rows = db.execute(
        """SELECT a.step,a.revision,a.cause,p.checksum FROM activation a JOIN prepared_release p
           ON p.key=a.key AND p.revision=a.revision WHERE a.key=? AND a.step<?
           ORDER BY a.step DESC LIMIT ?""",
        (identifier(data["key"]), integer(data.get("before", 2**53-1), 1), integer(data.get("limit", 20), 1, 100)),
    ).fetchall()
    return {"history": [dict(row) for row in rows]}


def replay_view(db, data):
    left = get(db, data["key"], data["old"])
    right = get(db, data["key"], data["new"])
    records = left.view["records"], right.view["records"]
    old, new = records
    return {"old": left.step, "new": right.step, "created": sorted(new.keys()-old.keys()),
            "removed": sorted(old.keys()-new.keys()),
            "updated": sorted(key for key in old.keys() & new.keys() if old[key] != new[key]),
            "rules_changed": left.view["rules"] != right.view["rules"],
            "same_checksum": left.checksum == right.checksum}


def prepared(db, data):
    key = identifier(data["key"])
    limit = integer(data.get("limit", 20), 1, 100)
    rows = db.execute(
        """SELECT p.revision,p.base_step,p.checksum,count(a.step) AS activations
           FROM prepared_release p LEFT JOIN activation a ON p.key=a.key AND p.revision=a.revision
           WHERE p.key=? GROUP BY p.revision ORDER BY p.revision DESC LIMIT ?""", (key, limit),
    )
    return {"step": head(db, key), "preparations": [dict(row) for row in rows]}
