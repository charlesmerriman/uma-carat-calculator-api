"""
How long a planner note may be for the person saving it: a planned banner's
(UserPlannedBanner.note) and a campaign's (UserCampaignNote.note). The lengths
are benefits.LIMITS' NOTE_LENGTH, 2,000 characters with a pledge and 1,000
without.

A NOTE THAT EXISTS IS NEVER CUT, HIDDEN OR REFUSED
--------------------------------------------------
A pledge ends, and its long notes stay. A save resends every row, so what
decides is not "is this note over the limit" but "is it over the limit AND
longer than what is stored in its place":

    stored | sent  | without a pledge
    -------|-------|-----------------------------------
    1,600  | 1,600 | kept (an untouched note, any other edit)
    1,600  | 1,500 | kept (shortened)
    1,600  | 1,700 | refused, the stored 1,600 stay
      900  | 1,100 | refused, the stored 900 stay
     none  | 1,100 | refused, the row is saved with no note

ONLY THE NOTE IS REFUSED, NEVER THE SAVE
----------------------------------------
Everything else in the body is written and the answer says how many notes were
left out (NoteCheck.answer). A 400 would hold back the whole plan, on every
auto-save until the text was found and cut. The site's own box stops at the
limit, so this is reached by a tab that is out of date: the pledge ended while
it was open, or another tab shortened the note.

WHICH STORED NOTE A ROW IS COMPARED WITH
----------------------------------------
A row with an id: its own. A row WITHOUT one is not always new: a save answers
with no ids, so a banner added since the page loaded is deleted and created
again by every save (views/user_rows.py). Such a row is compared with the
stored rows this save is about to delete: first one holding the very same text,
then the one on the same banner, then any other (its banner was changed). Each
stored note vouches for one row.

A GUEST'S DEVICE
----------------
A guest who copies somebody's plan holds its notes on the device alone, so when
they sign in the server has nothing to compare with. The copy therefore hands
out a signed list of the long notes' lengths (pass_for), the device keeps it
beside the plan, and the sign-in import sends it back as `note_pass`. Those
lengths vouch for rows the way stored notes do. Signed, so a browser can't
write itself one, and read only into a plan with no rows yet, as the import's is.

A PvP TEAM'S NOTES
------------------
The same rule for the notes on a team (PVP_NOTE_LENGTH), further down. They are
a list with no ids, saved whole, so the new long ones are lined up with the
stored long ones, longest first, and each must be no longer than its partner:

    stored         | sent           | without a pledge
    ---------------|----------------|------------------------------
    1,600          | 1,600          | kept
    1,600 and 1,200| 1,500 and 1,200| kept
    1,600 and 1,200| 1,600 and 1,300| refused
    1,200          | 1,200 and 1,100| refused (one too many)

Refused, the save is a 400 like any other broken rule of a team
(pvp_teams.TeamRefused): it holds one team and nothing else.

TWO THINGS MOVE A NOTE THAT THE TEAM NO LONGER HOLDS: Undo, after the erased
note has already been saved away, and "Duplicate", onto a team that is new. So a
team that holds long notes is sent with a `note_pass` (team_pass), signed for its
owner, that says how long they were. The page sends its latest one with every
save, and each answer's pass remembers what the one before it did.
A veteran's note is one text on one row, so it needs none of this: trained_umas
asks benefits.too_long.
"""

from itertools import zip_longest

from django.core import signing

from calculatorapi import benefits
from calculatorapi.models import UserCampaignNote, UserPlannedBanner

_PASS_SALT = "calculatorapi.copied-notes"
_TEAM_PASS_SALT = "calculatorapi.team-notes"
_TARGETS = ("banner_uma", "banner_support", "banner_step_up")


def _length(row):
    """The note's length as the serializer would store it (trimmed)."""
    note = row.get("note") if isinstance(row, dict) else None
    return 0 if note is None else len(str(note).strip())


def _is_long(row):
    """Over the free limit: the only notes any of this is about."""
    return _length(row) > benefits.free_limit(benefits.NOTE_LENGTH)


def _target(row):
    """Which banner a row is on. As text, since a body could send "12"."""
    return tuple(str(row.get(field)) for field in _TARGETS)


def pass_for(rows):
    """{"note_pass": ...} for a guest's copy that holds long notes, else {}."""
    lengths = [_length(row) for row in rows if _is_long(row)]
    return {"note_pass": signing.dumps(lengths, salt=_PASS_SALT)} if lengths else {}


def _pass_lengths(note_pass, salt=_PASS_SALT):
    if not isinstance(note_pass, str):
        return []
    try:
        return signing.loads(note_pass, salt=salt)
    except signing.BadSignature:
        return []


class NoteCheck:
    """One save's notes against one person's limit.

    Costs nothing on a body with no long note: the entitlement and the stored
    notes are only read once there is one, and for somebody without a pledge.
    """

    def __init__(self, user, note_pass=None):
        self._user = user
        self._note_pass = note_pass
        self._limit = None
        self._refused = 0

    def _applies_to(self, rows):
        """Whether `rows` hold a note this person could not write today."""
        if not isinstance(rows, list) or not any(_is_long(row) for row in rows):
            return False
        if self._limit is None:
            self._limit = benefits.limit(self._user, benefits.NOTE_LENGTH)
        return any(_length(row) > self._limit for row in rows)

    def check_rows(self, rows, plan):
        """The body's planned banners, each note this person may not save put
        back to what is stored. Call it before the rows are written: a save
        deletes the ones it is about to create again."""
        if not self._applies_to(rows):
            return rows
        stored = {
            str(row["id"]): row
            for row in UserPlannedBanner.objects.filter(plan=plan).values("id", "note", *_TARGETS)
        }
        # What the save deletes: every stored row the body doesn't name.
        named = {str(row["id"]) for row in rows if row.get("id")}
        leaving = [row for row_id, row in stored.items() if row_id not in named]

        checked, created, unmatched = list(rows), [], []
        for index, row in enumerate(rows):
            if _length(row) <= self._limit:
                continue
            if row.get("id"):
                own = stored.get(str(row["id"]))
                if own is None or _length(row) > _length(own):
                    # Left out of the body, the stored note stays (the update is
                    # partial). An id that isn't this plan's is a 404 later.
                    checked[index] = {key: value for key, value in row.items() if key != "note"}
                    self._refused += 1
                continue
            untouched = next((other for other in leaving if other["note"] == str(row["note"]).strip()), None)
            if untouched is None:
                created.append(index)
            else:
                leaving.remove(untouched)
        for index in created:
            same = [other for other in leaving if _target(other) == _target(rows[index])]
            own = max(same, key=_length, default=None)
            if own is not None:
                leaving.remove(own)
            if own is None or _length(rows[index]) > _length(own):
                unmatched.append((index, own))

        # The rest, longest first, against whatever long notes are left over.
        spare = [_length(row) for row in leaving] if stored else _pass_lengths(self._note_pass)
        spare.sort(reverse=True)
        for index, own in sorted(unmatched, key=lambda entry: -_length(rows[entry[0]])):
            if spare and _length(rows[index]) <= spare[0]:
                spare.pop(0)
                continue
            checked[index] = {**rows[index], "note": own["note"] if own else ""}
            self._refused += 1
        return checked

    def check_campaign_notes(self, rows, scope):
        """The same for the body's campaign notes, which are matched by campaign.
        `scope` is plans.purchase_scope(plan). A refused note with nothing
        stored goes out blank, which that save reads as no note."""
        if not self._applies_to(rows):
            return rows
        stored = {
            str(event_id): note
            for event_id, note in UserCampaignNote.objects.filter(**scope).values_list(
                "anniversary_event_id", "note"
            )
        }
        checked = []
        for row in rows:
            own = stored.get(str(row.get("anniversary_event")), "") if isinstance(row, dict) else ""
            if _length(row) > max(self._limit, len(own)):
                row = {**row, "note": own}
                self._refused += 1
            checked.append(row)
        return checked

    def answer(self):
        """What the save's answer adds when a note was refused: how many, and
        the limit they were over."""
        if not self._refused:
            return {}
        return {"refused_notes": {"count": self._refused, "limit": self._limit}}


# ── A PvP team's notes ───────────────────────────────────────────────────────


def _long_lengths(notes):
    """How long each note over the free limit is, longest first."""
    free = benefits.free_limit(benefits.PVP_NOTE_LENGTH)
    return sorted((len(note["text"]) for note in notes if len(note["text"]) > free), reverse=True)


def _team_pass_lengths(user_id, note_pass):
    """The lengths in a team's pass, or none: only its own owner's counts."""
    owner, *lengths = _pass_lengths(note_pass, _TEAM_PASS_SALT) or [None]
    return lengths if owner == user_id else []


def held_lengths(user_id, notes, note_pass=None):
    """What a save to a team may be compared with: its long notes, and the ones
    its owner's pass remembers. Lined up and the longer of each pair taken, so a
    note that is in both counts once."""
    pairs = zip_longest(_long_lengths(notes), _team_pass_lengths(user_id, note_pass), fillvalue=0)
    return [max(pair) for pair in pairs]


def team_notes_over(user, notes, held):
    """The limit `user`'s team notes are over, or None. `held` is held_lengths'
    answer from before the save. The pledge is looked up only when there is a
    long note that `held` doesn't cover."""
    lengths = _long_lengths(notes)
    if all(length <= kept for length, kept in zip_longest(lengths, held, fillvalue=0)):
        return None
    limit = benefits.limit(user, benefits.PVP_NOTE_LENGTH)
    over = [length for length in lengths if length > limit]
    fits = all(length <= kept for length, kept in zip_longest(over, held, fillvalue=0))
    return None if fits else limit


def team_pass(user_id, notes, held=()):
    """{"note_pass": ...} for a team that holds long notes, or held them when
    this page last heard, else {}."""
    lengths = [max(pair) for pair in zip_longest(_long_lengths(notes), held, fillvalue=0)]
    return {"note_pass": signing.dumps([user_id, *lengths], salt=_TEAM_PASS_SALT)} if lengths else {}
