"""
A PvP guide's changelog (models/pvp_guide_changelog.py): which entry a save
belongs to, and what a reader is sent. What changed and how it reads is
pvp_guide_changes.py.

ONE SITTING, ONE ENTRY. An entry compares the guide as it was BEFORE the
sitting with the guide now, and every save works the whole entry out again. So
twenty autosaves are one entry, and something changed and changed back leaves
no line. A sitting goes on while saves are less than SITTING_GAP apart, whoever
makes them, for SITTING_LIMIT at most. (Nothing to do with the revisions'
ten-minute folding of one author's saves.) No timer: the next save finds the
sitting over, closes its entry and starts another.

THREE AUDIENCES. Readers get entries that compare one FINISHED guide (not
Private, not under construction) with another. note() asks that of the document
before the save and of the one after:

  before      after       readers                          editors only
  finished    finished    the open entry is worked out     -
  finished    unfinished  the open entry is HELD, or a     -
                          new one with this "before"
  unfinished  unfinished  -                                the open entry is worked out
  unfinished  finished    the held entry is worked out     worked out with this save's
                          and let go; with none held,      changes, then closed
                          nothing: the first version

An internal entry never becomes public. A held one keeps its "before" however
many internal sittings pass, so a rebuild reads as one entry.

OPEN MEANS THE BASELINE IS SET. Closing empties it (or deletes the entry, when
its changes cancelled out), so a guide stores two baselines at most: one held,
and one open.
"""

import logging
from datetime import timedelta

from rest_framework import serializers

from .models import PvpGuideChangelogAudience, PvpGuideChangelogEntry, PvpGuideVisibility
from .pvp_guide_changes import Names, compared, diff, known, lines, with_names

logger = logging.getLogger(__name__)

SITTING_GAP = timedelta(hours=1)
SITTING_LIMIT = timedelta(hours=24)

# How many entries go out with the guide.
SHOWN = 40

PUBLIC = PvpGuideChangelogAudience.PUBLIC
HELD = PvpGuideChangelogAudience.HELD
INTERNAL = PvpGuideChangelogAudience.INTERNAL


# ── A save ───────────────────────────────────────────────────────────────────

def note(guide, before, after, now):
    """One save of a guide: `before` and `after` are its whole documents
    (pvp_guide_document.serialize), `before` None for a guide's first.

    Called by pvp_guide_revisions.record alone, which holds the guide row's
    lock: two saves of one guide come through here one after the other.
    """
    if before is None:
        return
    was, is_now = _is_finished(before), _is_finished(after)
    if not was:
        _work_out(guide, INTERNAL, before, after, now)
    if was and is_now:
        _work_out(guide, PUBLIC, before, after, now)
    elif was:
        _hold(guide, before, now)
    elif is_now:
        internal = _open(guide, INTERNAL)
        if internal is not None:
            _close(internal)
        _release(guide, after, now)


def _is_finished(document):
    """Could a reader read this version as a finished guide? A document saved
    before the three visibilities (2026-11-02) says `is_published`; the guides
    published then became Supporters ones."""
    visibility = document.get("visibility")
    if visibility is None:
        published = bool(document.get("is_published"))
    else:
        published = visibility != PvpGuideVisibility.PRIVATE
    return published and not document.get("under_construction")


def _open(guide, audience):
    return PvpGuideChangelogEntry.objects.filter(
        guide=guide, audience=audience, baseline__isnull=False,
    ).first()


def _is_over(entry, now):
    return now - entry.changed_at >= SITTING_GAP or now - entry.opened_at >= SITTING_LIMIT


def _close(entry):
    """Nothing will be compared with its "before" again."""
    if not entry.changes:
        entry.delete()
        return
    entry.baseline = None
    entry.save(update_fields=["baseline"])


def _still_open(guide, audience, now):
    """The open entry of a sitting that is still going on, or None. One whose
    sitting is over is closed on the way."""
    entry = _open(guide, audience)
    if entry is not None and _is_over(entry, now):
        _close(entry)
        return None
    return entry


def _work_out(guide, audience, before, after, now):
    """This save's sitting, compared from its start. A save that changes
    nothing a line is about starts no entry, but keeps an open one open."""
    entry = _still_open(guide, audience, now)
    if entry is not None:
        _compare(entry, after)
        entry.changed_at = now
        # Not the baseline: it stands still, and it is the big column.
        entry.save(update_fields=["changes", "edits", "changed_at"])
        return
    baseline = compared(before)
    changes = _changes(baseline, after)
    if changes:
        PvpGuideChangelogEntry.objects.create(
            guide=guide, audience=audience, baseline=baseline, changes=changes, opened_at=now, changed_at=now,
        )


def _hold(guide, before, now):
    """The guide stops being finished: keep it as readers last saw it finished."""
    entry = _still_open(guide, PUBLIC, now)
    held = _open(guide, HELD)
    if held is not None:
        # Only after a release that failed. Its "before" is the older one, and
        # readers were never told what came after it.
        if entry is not None:
            _close(entry)
    elif entry is not None:
        entry.audience = HELD
        entry.save(update_fields=["audience"])
    else:
        PvpGuideChangelogEntry.objects.create(
            guide=guide, audience=HELD, baseline=compared(before), opened_at=now, changed_at=now,
        )


def _release(guide, after, now):
    """The guide is finished again: everything since the held "before" is one
    public entry, dated now, and its sitting is over."""
    entry = _open(guide, HELD)
    if entry is None:
        return
    _compare(entry, after)
    if not entry.changes:
        entry.delete()
        return
    entry.audience, entry.changed_at, entry.baseline = PUBLIC, now, None
    entry.save(update_fields=["audience", "changed_at", "baseline", "changes", "edits"])


def _changes(baseline, after):
    return with_names(diff(*known(baseline, after)))


def _compare(entry, after):
    """Work an entry out again, and carry over what editors did to its lines."""
    changes = _changes(entry.baseline, after)
    entry.edits = _kept_edits(entry.edits, entry.changes, changes)
    entry.changes = changes


def _kept_edits(edits, old, new):
    """The edits that still stand. A deleted line stays deleted while it is
    there at all; a reworded one goes back to the automatic wording when its
    facts changed, because the old words may no longer be true."""
    if not edits:
        return edits
    old, new = _facts(old), _facts(new)
    kept = {}
    for key, edit in edits.items():
        if key not in new:
            continue
        if old.get(key) != new[key]:
            edit = {field: value for field, value in edit.items() if field != "text"}
        if edit.get("text") or edit.get("hidden"):
            kept[key] = edit
    return kept


def _facts(changes):
    """{line's key: what it says}. Facts, not sentences: a sentence differs by
    reader. Without the saved names, which change when the catalogue renames
    something and not when the guide does. A rolled-up line ("many:skill:front")
    says what all the lines under it say, in whatever order."""
    facts = {}
    for change in changes:
        said = {field: value for field, value in change.items() if field != "names"}
        facts[change["key"]] = said
        group = f"many:{change['kind']}:{change['style'] or 'guide'}"
        facts.setdefault(group, {})[change["key"]] = said
    return facts


# ── A read ───────────────────────────────────────────────────────────────────

def public_entries(guide):
    """The entries that go out with a guide, newest first. The only way in for
    a guide's body: held, internal and deleted entries are not among them, for
    an editor either, because that body is cached and shared."""
    return (
        PvpGuideChangelogEntry.objects.filter(guide=guide, audience=PUBLIC, is_hidden=False)
        .exclude(changes=[])
        .only("changed_at", "changes", "edits")
        .order_by("-changed_at", "-id")[:SHOWN]
    )


def for_reader(entries, *, preview):
    """[{"changed_at", "lines"}] as this reader sees them. An entry with no line
    left (each deleted, or about a skill they can't see) is left out. A fixed
    number of queries however many entries: one Names serves them all.

    A failure here is logged and reads as no changelog: neither the guide nor
    the answer to an editor's save may be lost over it."""
    try:
        entries = list(entries)
        names = Names([change for entry in entries for change in entry.changes])
        told = []
        for entry in entries:
            said = lines(entry.changes, entry.edits, preview=preview, names=names)
            if said:
                told.append({
                    "changed_at": serializers.DateTimeField().to_representation(entry.changed_at),
                    "lines": said,
                })
        return told
    except Exception:  # pylint: disable=broad-exception-caught
        logger.exception("A PvP guide's changelog could not be read")
        return []


__all__ = ["SITTING_GAP", "SITTING_LIMIT", "SHOWN", "note", "public_entries", "for_reader"]
