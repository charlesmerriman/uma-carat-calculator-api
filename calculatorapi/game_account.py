"""Whose files an import carries, so two game accounts are never mixed in one
Collection (notes/umadump-watch-plan.md, "A second game account").

A veteran's number (`trained_chara_id`) is unique only inside one game account,
so a second account's file reads like an update of the first one's veterans.
What tells them apart is the player's own account id, which the game writes on
every row of the veteran file and the support card file (`viewer_id`), and
which an import keeps in `game_data`. The uma file has none.

THE ID IS ONLY EVER COMPARED here. No refusal and no log line may carry one, which
is why the exceptions below hold a fixed sentence and nothing else.
"""

from rest_framework import status

from calculatorapi.models import OwnedSupportCard, TrainedUma, TrainedUmaSource


class AccountRefused(Exception):
    """An import that is not from the one account it should be from. The message
    is shown to the player as is (.claude/rules/copy.md); `code` tells the page
    which refusal this is."""

    message = ""
    code = ""
    status = status.HTTP_400_BAD_REQUEST

    def __init__(self):
        super().__init__(self.message)


class DifferentAccount(AccountRefused):
    """The import is another account's. The page may ask the player, then send
    it again with `replace_account: true`."""

    message = "This import is from a different game account than your Collection, so it wasn't saved."
    code = "different_account"
    status = status.HTTP_409_CONFLICT


class MixedAccounts(AccountRefused):
    """The import's own items carry two ids. No real export does (every row is
    the player's own, a borrowed veteran's too), and saving it would be the very
    mix this module prevents, so `replace_account` does not let it through."""

    message = "This import mixes two game accounts, so it wasn't saved."
    code = "mixed_accounts"


def _whole_id(value):
    """`value` if it can be an account id, else None. The file is the player's,
    so anything may be there; the game writes 0 for "nobody". bool is an int in
    Python, so True would pass a bare isinstance."""
    return value if isinstance(value, int) and not isinstance(value, bool) and value > 0 else None


def _import_id(items):
    """The account id the import's items carry, or None when none does."""
    ids = {
        _whole_id(item["game_data"].get("viewer_id"))
        for item in items if isinstance(item.get("game_data"), dict)
    } - {None}
    if len(ids) > 1:
        raise MixedAccounts
    return next(iter(ids), None)


def _id_in(rows):
    """The account id in one of these rows' `game_data`, or None. One query.

    The database picks the key out, so the 7 KB objects stay where they are, and
    with no ORDER BY it stops at the first row that has one. Any row will do:
    each import replaces the last, so the rows it left all carry one id.
    """
    found = (
        rows.order_by().filter(game_data__viewer_id__gt=0).values_list("game_data__viewer_id", flat=True)[:1]
    )
    return _whole_id(next(iter(found), None))


def _veterans_id(user):
    """THE ACCOUNT THE SITE KNOWS: the id on an imported veteran. Not one flagged
    `missing_from_import`: she may be left from the account before this one."""
    return _id_in(TrainedUma.objects.filter(
        user=user, source=TrainedUmaSource.IMPORT, missing_from_import=False,
    ))


def _roster_id(user):
    """The known account, or for a Collection with no imported veterans the id on
    an owned support card. Never the umas: their file carries no id. A card edited
    by hand still counts, since the edit keeps its `game_data`."""
    return _veterans_id(user) or _id_in(OwnedSupportCard.objects.filter(user=user))


def _check(import_id, known_id, user, replace_account):
    if import_id is None or replace_account:
        return
    known = known_id(user)
    if known is not None and known != import_id:
        raise DifferentAccount


def check_veterans(user, items, replace_account=False):
    """AccountRefused when this veteran import may not be written. Call it with
    the account row locked, so two imports at once can't both pass. One query at most.

    An account with no imported veterans takes any file: there is none to protect."""
    _check(_import_id(items), _veterans_id, user, replace_account)


def check_roster(user, items, replace_account=False):
    """The same for umas and support cards (`items`: every row the request sends,
    both lists together). Two queries at most."""
    _check(_import_id(items), _roster_id, user, replace_account)
