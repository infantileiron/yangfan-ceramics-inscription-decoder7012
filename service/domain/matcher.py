"""Weighted finite OCR lattice matching for ceramic workshop maker marks."""
from heapq import nsmallest
import unicodedata

from . import advisories, releases, segments

ACTION = "decode-makers-mark"
ISSUE = "issue-accession-attribution"
FINAL = "entered"
MODES = {"contested", "training-only"}


def mark(value):
    cleaned = segments.text(value, 24).upper()
    output = "".join(symbol for symbol in cleaned if not symbol.isspace() and symbol != "·")
    if not output or len(output) > 16 or not all(unicodedata.category(c).startswith(("L", "N")) for c in output):
        raise ValueError("Use a letter or number inscription of up to 16 symbols")
    return output


def parse_record(raw):
    return segments.feature_map(raw, {
        "mark": mark, "workshop": releases.identifier,
        "from_year": lambda v: releases.integer(v, 1, 9999),
        "to_year": lambda v: releases.integer(v, 1, 9999),
        "glaze": releases.identifier,
    })


def parse_rules(raw):
    def pairs(data):
        if not isinstance(data, dict) or len(data) > 40:
            raise ValueError("Provide at most 40 glyph confusions")
        values = {}
        for left, right in data.items():
            source, _, target = left.partition("/")
            source = mark(source)
            target = mark(target)
            if len(source) != 1 or len(target) != 1 or source == target:
                raise ValueError("Confusions need two distinct single glyphs")
            key = f"{source}/{target}"
            if key in values:
                raise ValueError("Duplicate normalized confusion")
            values[key] = releases.integer(right, 1, 12)
        return values
    return segments.feature_map(raw, {
        "confusions": pairs,
        "mismatch": lambda v: releases.integer(v, 1, 50),
        "margin": lambda v: releases.integer(v, 1, 80),
        "threshold": lambda v: releases.integer(v, 0, 200),
    })


def check_segment(records, rules):
    for row in records.values():
        facts = row["facts"]
        if facts["to_year"] < facts["from_year"]:
            raise ValueError("Maker active dates are reversed")
    if any(value > rules["mismatch"] for value in rules["confusions"].values()):
        raise ValueError("A known confusion must not cost more than an unexplained substitution")


def index_terms(row):
    facts = row["facts"]
    return [f"size:{len(facts['mark'])}", f"glaze:{facts['glaze']}"]


def cells(value):
    if not isinstance(value, list) or not 1 <= len(value) <= 16:
        raise ValueError("Provide 1 to 16 OCR cells")
    parsed = []
    for cell in value:
        if not isinstance(cell, dict) or not 1 <= len(cell) <= 8:
            raise ValueError("A cell has one to eight scored alternatives")
        options = {}
        for raw, score in cell.items():
            symbol = mark(raw)
            if len(symbol) != 1 or symbol in options:
                raise ValueError("Each alternative is a distinct single glyph")
            options[symbol] = releases.integer(score, 0, 99)
        if min(options.values()):
            raise ValueError("Each cell needs a best reading at cost zero")
        parsed.append(options)
    return parsed


def weighted_path(symbols, options, rules):
    emitted, cost = [], 0
    for char, cell in zip(symbols, options, strict=True):
        score, observed = min((price + (0 if seen == char else rules["confusions"].get(
            f"{seen}/{char}", rules["mismatch"])), seen) for seen, price in cell.items())
        cost += score
        emitted.append(observed)
    return cost, "".join(emitted)


def rank(view, query, notes):
    readings = cells(query["cells"])
    year = releases.integer(query["year"], 1, 9999)
    glaze = releases.identifier(query["glaze"])
    eligible = segments.indexed(view, [f"size:{len(readings)}", f"glaze:{glaze}"], 2)
    rules = view["rules"]
    matched = []
    for key in eligible:
        facts = view["records"][key]["facts"]
        if key in notes or not facts["from_year"] <= year <= facts["to_year"]:
            continue
        score, path = weighted_path(facts["mark"], readings, rules)
        if score <= rules["threshold"]:
            matched.append({"id": key, "cost": score, "mark": facts["mark"], "observed": path,
                            "workshop": facts["workshop"]})
    output = nsmallest(8, matched, key=lambda row: (row["cost"], row["id"]))
    status = "empty" if not output else "accepted"
    if len(output) >= 2 and output[1]["cost"] - output[0]["cost"] < rules["margin"]:
        status = "review"
    return {"status": status, "results": output, "glyphs": len(readings)}


def confusion_table(db, data):
    active = releases.get(db, data["key"], data.get("step"))
    symbol = mark(data["glyph"])
    if len(symbol) != 1:
        raise ValueError("Inspect just one glyph")
    edges = sorted((edge.split("/")[1], price) for edge, price in active.view["rules"]["confusions"].items()
                   if edge.startswith(symbol+"/"))
    return {"step": active.step, "glyph": symbol, "alternatives": [
        {"symbol": glyph, "cost": cost} for glyph, cost in edges]}


EXTRA_ACTIONS = {"inspect-glyph-confusions": confusion_table}


def trace_mark_cost(db, data):
    active = releases.get(db, data["key"])
    item = active.view["records"].get(releases.identifier(data["sample"]))
    if item is None:
        raise ValueError("Sample is absent from the active maker registry")
    expected = item["facts"]["mark"]
    readings = cells(data["cells"])
    if len(readings) != len(expected):
        return {"step": active.step, "compatible": False, "costs": []}
    rules = active.view["rules"]
    costs = []
    for index, (symbol, cell) in enumerate(zip(expected, readings, strict=True)):
        score, chosen = weighted_path(symbol, [cell], rules)
        costs.append({"position": index+1, "mark": symbol, "read": chosen, "cost": score})
    return {"step": active.step, "compatible": True, "costs": costs,
            "total": sum(row["cost"] for row in costs)}


EXTRA_ACTIONS["trace-maker-mark-cost"] = trace_mark_cost
