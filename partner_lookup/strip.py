"""
Takes everything about her OWNER off a looked-up veteran, before the answer is
kept anywhere.

`calculatorapi.trained_umas.strip_other_players` does a similar job for a
player's own file, but it treats the `viewer_id` on the veteran as the player's
own and keeps it. On a looked-up veteran that id belongs to whoever trained
her, so nothing here counts as "own": every account id goes.
"""

# Her owner's name and ids. It arrives beside the veteran, not inside her.
OWNER_BLOCK = "practice_partner_owner_info"
# Names of people. `owner_name` is where the game puts the trainer's name, in
# the block above; both are dropped wherever they turn up, so a game update
# that moves them can't leak one.
_NAME_KEYS = ("trainer_name", "owner_name")


def _is_personal(key):
    # The game may use numbers as keys, which can't name a person.
    return isinstance(key, str) and (
        key == OWNER_BLOCK or key.endswith("viewer_id") or any(name in key for name in _NAME_KEYS)
    )


def without_people(value):
    """A copy of `value` with the owner's block, every account id and every
    trainer name removed, at any depth."""
    if isinstance(value, dict):
        return {key: without_people(item) for key, item in value.items() if not _is_personal(key)}
    if isinstance(value, (list, tuple)):
        return [without_people(item) for item in value]
    return value


def veteran_from(data):
    """The veteran in a lookup's `data`, or None when there isn't one.

    Only `practice_partner_info` is read, so the owner's block beside it never
    gets this far. Fields about HER that a player can set (`memo`, `is_locked`,
    `icon_type`) are left alone: trained_umas decides what a save keeps.
    """
    veteran = data.get("practice_partner_info") if isinstance(data, dict) else None
    if not isinstance(veteran, dict) or not veteran:
        return None
    return without_people(veteran)
