"""Expose publishing, live search and the result handoff over API or CLI."""
from . import advisories, matcher, receipts, releases, segments


def configure(db):
    releases.configure(db)
    advisories.configure(db)
    receipts.configure(db)


ACTIONS = {
    "prepare-segment": lambda db, d: segments.stage(db, d, matcher),
    "activate-segment": releases.activate,
    "restore-segment": lambda db, d: releases.activate(db, d, allow_rollback=True),
    "segment-history": releases.history,
    "prepared-segments": releases.prepared,
    "segment-diff": releases.replay_view,
    "posting-report": segments.inspect,
    "posting-coverage": segments.affected,
    "posting-changes": segments.shadow,
    "list-segment-records": segments.listing,
    "apply-notice": lambda db, d: advisories.post(db, d, matcher.MODES),
    "notice-overview": advisories.overview,
    "notice-transitions": advisories.transitions,
    "notice-history": advisories.timeline,
    matcher.ACTION: lambda db, d: receipts.preview(db, d, matcher.rank),
    matcher.ISSUE: lambda db, d: receipts.issue(db, d, matcher.rank),
    "inspect-handoff": lambda db, d: receipts.inspect(db, d, matcher.rank),
    "resolve-handoff": lambda db, d: receipts.resolve(db, d, matcher.rank, matcher.FINAL),
    "handoff-queue": receipts.work_queue,
    "handoff-totals": receipts.pending_totals,
}

ACTIONS.update(matcher.EXTRA_ACTIONS)
REPLAY_ACTIONS = set()
