"""
The hint book half of import_game_data: both clients' hint_book_stock.json
into HintBookStock (notes/hint-books-plan.md, PR 2).

The game owns every column, so the table MIRRORS the files: a step is created,
its two dates follow the files, and a step neither file has any more is
removed (the game changed the amounts it had announced). A step is its source,
its game id (0 unless it is given once) and its four amounts; Global's entry sets `global_start_at`, JP's `jp_start_at`.

Two things it never does:
  - Read a missing file as "no steps". Without JP's (`--global-only`, or a
    snapshot from before 2026-12-27) the JP dates stay and nothing is removed;
    the same without Global's.
  - Store a repeat. If a source ever went back to amounts it had before, the
    table couldn't hold both, so the first is kept and the report says so.
"""

import datetime

from calculatorapi.models import HintBookSource, HintBookStock
from calculatorapi.models.story_event import HINT_BOOK_FIELDS

# How many times a week a transfer request can be filled, by the game's
# `limited_type`. UNCONFIRMED: the files never say what the type means. 2 may
# well mean twice, which would make a week 2 / 2 / 1 / 1 instead of 1 / 1 / 1 / 1
# (notes/hint-books-plan.md, "How often a transfer request can be filled").
# Changing the number here is all it takes: the next deploy's import rewrites
# the row, with no new game files and no migration.
TRANSFER_TIMES = {1: 1, 2: 1}


def _amounts(entry):
    """What one entry gives: the file's amounts, except that a transfer
    request's are for filling it once, and it counts TRANSFER_TIMES of them."""
    types = entry.get("limited_types")
    if types is None:
        return entry["amounts"]
    return [amount * TRANSFER_TIMES.get(kind, 1) for amount, kind in zip(entry["amounts"], types)]


def _by_step(entries, region, notes):
    """{(source, game id, amounts): start} of one file's entries."""
    steps = {}
    for entry in entries:
        key = (entry["source"], entry.get("id", 0), *_amounts(entry))
        if entry["source"] not in HintBookSource.values or len(entry["amounts"]) != len(HINT_BOOK_FIELDS):
            notes.append(f"{region}: not a step this code knows: {entry}")
        elif key in steps:
            notes.append(f"{region}: {entry['source']} is back to {_amounts(entry)} from {entry['start'][:10]}, "
                         "which the table can't hold; its first date is kept")
        else:
            steps[key] = datetime.datetime.fromisoformat(entry["start"])
    return steps


def plan_hint_books(global_entries, jp_entries):
    """What a run would write, without writing anything."""
    notes = []
    files = {
        "global_start_at": (global_entries, _by_step(global_entries, "Global", notes)),
        "jp_start_at": (jp_entries, _by_step(jp_entries, "JP", notes)),
    }
    plan = {"label": "hint books", "hint_books": True, "changed": [], "created": [], "removed": [],
            "unchanged": 0, "notes": notes}
    # A file that isn't there says nothing about its column.
    read = {column: steps for column, (entries, steps) in files.items() if entries}
    rows = {(row.source, row.game_id, *row.amounts): row for row in HintBookStock.objects.all()}
    wanted = set().union(*read.values()) if read else set()
    for key, row in rows.items():
        if key not in wanted:
            if len(read) == len(files):
                plan["removed"].append(row)
            else:
                plan["unchanged"] += 1
            continue
        diff = {column: steps.get(key) for column, steps in read.items() if getattr(row, column) != steps.get(key)}
        if diff:
            plan["changed"].append((row, diff))
        else:
            plan["unchanged"] += 1
    for key in sorted(wanted - rows.keys()):
        source, game_id, *amounts = key
        plan["created"].append(HintBookStock(
            source=source, game_id=game_id, **dict(zip(HINT_BOOK_FIELDS, amounts)),
            **{column: steps.get(key) for column, steps in read.items()},
        ))
    return plan


def report_lines(plan, dry_run):
    """The import's report for this plan, as (text, is_warning) pairs."""
    lines = [(
        f"\nhint books outside events: {'would update' if dry_run else 'updating'} {len(plan['changed'])}, "
        f"{'would create' if dry_run else 'creating'} {len(plan['created'])}, "
        f"{'would remove' if dry_run else 'removing'} {len(plan['removed'])}, "
        f"already current {plan['unchanged']}", False,
    )]
    lines += [(f"    no longer in the game's files: {row}", True) for row in plan["removed"]]
    lines += [(f"    {note}", True) for note in plan["notes"]]
    return lines


def write_hint_books(plan):
    """Apply a plan from plan_hint_books. Runs inside the import's transaction."""
    HintBookStock.objects.filter(pk__in=[row.pk for row in plan["removed"]]).delete()
    for row, diff in plan["changed"]:
        for column, value in diff.items():
            setattr(row, column, value)
        row.save(update_fields=list(diff))
    for row in plan["created"]:
        # One by one, not bulk_create: a save is what drops the payload cache.
        row.save()
    return len(plan["changed"]) + len(plan["created"]) + len(plan["removed"])
