"""Compile incremental search segments and expose their posting distributions."""
from collections import Counter, defaultdict
import re
import unicodedata

from . import releases

MAX_EDIT = 100
MAX_VIEW = 250


def text(raw, maximum=180):
    if not isinstance(raw, str) or len(raw) > maximum:
        raise ValueError(f"Expected text of at most {maximum} characters")
    cleaned = " ".join(unicodedata.normalize("NFKC", raw).split())
    if not cleaned:
        raise ValueError("Text cannot be empty")
    return cleaned


def words(value):
    return re.findall(r"[^\W_]+", text(value).casefold())


def id_list(values, limit=32):
    if not isinstance(values, list) or len(values) > limit:
        raise ValueError("Too many identifiers")
    names = [releases.identifier(key) for key in values]
    if len(set(names)) != len(names):
        raise ValueError("Duplicate identifier")
    return names


def clean_records(raw, validate):
    if not isinstance(raw, list) or len(raw) > MAX_EDIT:
        raise ValueError("Invalid or oversized record patch")
    seen = {}
    for row in raw:
        key = releases.identifier(row["id"])
        if key in seen:
            raise ValueError(f"Duplicate patch for {key}")
        caption = text(row["label"])
        facts = validate(row["facts"])
        seen[key] = {"id": key, "label": caption, "facts": facts}
    return seen


def posting_index(records, terms):
    postings = defaultdict(list)
    for key, row in sorted(records.items()):
        emitted = set(terms(row))
        if len(emitted) > 80:
            raise ValueError("Row generates too many index entries")
        for term in sorted(emitted):
            if not isinstance(term, str) or not term or len(term) > 160:
                raise ValueError("Invalid index key")
            postings[term].append(key)
    return dict(postings)


def compile_view(parent, data, domain):
    previous = parent.get("records", {})
    records = dict(previous)
    edits = clean_records(data.get("upserts", []), domain.parse_record)
    removed = id_list(data.get("delete", []))
    if set(edits) & set(removed):
        raise ValueError("The same identifier is present in both edit sets")
    if set(removed) - records.keys():
        raise ValueError("Cannot delete a missing identifier")
    for key in removed:
        records.pop(key)
    records.update(edits)
    if not 1 <= len(records) <= MAX_VIEW:
        raise ValueError("Keep one to 250 records in the active segment")
    if "rules" in data:
        rules = domain.parse_rules(data["rules"])
    elif parent:
        rules = parent["rules"]
    else:
        raise ValueError("Initial segment needs search rules")
    domain.check_segment(records, rules)
    postings = posting_index(records, domain.index_terms)
    return {"records": records, "rules": rules, "postings": postings}


def indexed(view, terms, minimum=1):
    hits = Counter()
    for term in set(terms):
        hits.update(view["postings"].get(term, []))
    return {key: count for key, count in sorted(hits.items()) if count >= minimum}


def stage(db, data, domain):
    return releases.stage(
        db,
        data["key"],
        data["base_step"],
        lambda parent: compile_view(parent, data, domain),
    )


def inspect(db, data):
    release = releases.get(db, data["key"], data.get("step"))
    term = text(data.get("term", "*"))
    limit = releases.integer(data.get("limit", 20), 1, 100)
    index = release.view["postings"]
    if term != "*":
        matching = index.get(term, [])
        return {"step": release.step, "term": term, "records": matching[:limit], "count": len(matching)}
    densest = sorted(((len(posting), key) for key, posting in index.items()),
                     key=lambda item: (-item[0], item[1]))[:limit]
    return {"step": release.step, "checksum": release.checksum, "records": len(release.view["records"]),
            "term_count": len(index), "largest": [{"key": key, "count": count} for count, key in densest]}


def listing(db, data):
    release = releases.get(db, data["key"], data.get("step"))
    after = data.get("after", "")
    if after:
        releases.identifier(after)
    cap = releases.integer(data.get("limit", 20), 1, 100)
    matching = [row for key, row in sorted(release.view["records"].items()) if key > after]
    page = matching[:cap]
    return {"step": release.step, "records": page,
            "next_after": page[-1]["id"] if len(matching) > cap else None}


def feature_map(raw, expected):
    if not isinstance(raw, dict) or set(raw) != set(expected):
        raise ValueError("Input fields must match the collection schema")
    return {key: callback(raw[key]) for key, callback in expected.items()}


def affected(db, data):
    release = releases.get(db, data["key"], data.get("step"))
    targets = id_list(data["records"])
    if set(targets) - release.view["records"].keys():
        raise ValueError("Unknown record in posting inspection")
    records = set(targets)
    matched = [(key, values) for key, values in release.view["postings"].items()
               if records.intersection(values)]
    coverage = {key: sum(key in values for _, values in matched) for key in targets}
    return {"step": release.step, "records": coverage, "shared_terms": [
        key for key, values in sorted(matched) if len(records.intersection(values)) > 1
    ]}


def shadow(db, data):
    results = inspect(db, data)
    previous = releases.get(db, data["key"], data["previous"])
    active = releases.get(db, data["key"], data.get("step"))
    before = previous.view["postings"]
    after = active.view["postings"]
    return results | {"new_terms": sorted(after.keys()-before.keys()),
                      "removed_terms": sorted(before.keys()-after.keys())}
