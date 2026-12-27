"""The operations on a player's pull history. Every /pull-records view goes
through these. What a record is: models/pull_record.py. The wire shape and
the caps: views/pull_record.py. Reading a file's draws: pull_draws.py.
"""

from django.db import transaction
from django.db.models import Q
from django.utils import timezone

from calculatorapi import pull_draws
from calculatorapi.models import (
    PULL_COUNT_MAX,
    PULL_RECORD_CARDS_MAX,
    PULL_RECORD_DRAWS_MAX,
    AnniversaryEventProduct,
    CustomUser,
    GachaCardType,
    GachaKind,
    GameGacha,
    PullRecord,
    PullRecordSource,
    SupportCard,
    Uma,
)

COUNTS = pull_draws.COUNTS
_SELECTORS = {"uma_selector": GachaCardType.UMA, "support_selector": GachaCardType.SUPPORT}
_TOP_RARITY = 3
# The guaranteed ticket scouts give ★2 umas and SR cards too, so those are worth keeping there.
_TICKET_RARITY = 2


class PullRecordRefused(Exception):
    """A write the rules refuse. The message is shown to the player as is."""


def records(user):
    return PullRecord.objects.filter(user=user).order_by("id")


def _has_started():
    return Q(starts_at__isnull=True) | Q(starts_at__lte=timezone.now())


def find_target(user, kind, target_id):
    """The {gacha} or {product} a record hangs off, or None. One the player
    already has a record on is always found, whatever an editor changed since."""
    if kind == "gacha":
        gacha = GameGacha.objects.filter(_has_started() | Q(pull_records__user=user), pk=target_id).first()
        return gacha and {"gacha": gacha}
    product = AnniversaryEventProduct.objects.filter(
        Q(product_type__in=_SELECTORS) | Q(pull_records__user=user), pk=target_id,
    ).first()
    return product and {"product": product}


def source_of(record):
    """Whether a record is the file's or typed. One that says "file" and no
    longer holds what its draws come to was typed over by a server that didn't
    know the column (a deploy, a rollback): it is the player's own by now."""
    if record.source != PullRecordSource.FILE:
        return PullRecordSource.HAND
    same = _is_tally(record.draws, {name: getattr(record, name) for name in COUNTS}, record.cards)
    return PullRecordSource.FILE if same else PullRecordSource.HAND


def _is_tally(draws, counts, cards):
    return pull_draws.tally(draws) == (counts, {card["card"]: card["pulled"] for card in cards if card["pulled"]})


def _card_rule(target):
    """(the card model, the lowest rarity kept) for what a target gives."""
    gacha = target.get("gacha")
    if gacha is not None:
        rarity = _TICKET_RARITY if gacha.kind == GachaKind.TICKET else _TOP_RARITY
        return (Uma if gacha.card_type == GachaCardType.UMA else SupportCard), rarity
    kind = _SELECTORS.get(target["product"].product_type)
    return (SupportCard if kind == GachaCardType.SUPPORT else Uma), _TOP_RARITY


def _rarities(ids):
    """{model: {game id: rarity}} for these cards: one question for any number of banners."""
    return {model: dict(model.objects.filter(game_id__in=ids).values_list("game_id", "rarity"))
            for model in (Uma, SupportCard)}


def _check_cards(target, ids, held, rarities):
    """Refuse a card the target couldn't have given. One already `held` in the
    record is kept whatever an editor has done to it since, so an old record always saves."""
    model, lowest = _card_rule(target)
    known = rarities[model]
    for card in set(ids) - set(held):
        # A row with no rarity yet (an editor's new card) is taken at its word.
        if card not in known or (known[card] or _TOP_RARITY) < lowest:
            raise PullRecordRefused("One of those cards isn't on that banner.")


def save(user, target, *, cards, **counts):
    """Write one record whole, as the player typed it. Twice is one row.

    A record from a file stays the file's while only its exchanges change: they
    are nothing a file could say. Anything else typed over it makes it theirs."""
    if "product" in target and any(counts.values()):
        raise PullRecordRefused("A selector has no pulls.")
    # A card with neither count is one the player took back out.
    cards = [card for card in cards if card["pulled"] or card["exchanged"]]
    ids = [card["card"] for card in cards]
    if len(set(ids)) != len(ids):
        raise PullRecordRefused("The same card is in there twice.")
    with transaction.atomic():
        # Not the record alone: a first save has none to lock, and an import may be adding it.
        CustomUser.objects.select_for_update().get(pk=user.pk)
        held = PullRecord.objects.select_for_update().filter(user=user, **target).first()
        _check_cards(target, ids, [card["card"] for card in held.cards] if held else [], _rarities(ids))
        from_file = held and source_of(held) == PullRecordSource.FILE and _is_tally(held.draws, counts, cards)
        source = PullRecordSource.FILE if from_file else PullRecordSource.HAND
        record, _ = PullRecord.objects.update_or_create(
            user=user, **target, defaults={**counts, "cards": cards, "source": source},
        )
    return record


def import_draws(user, banners):
    """Add a gacha history's draws to the player's records:
    [{gacha, use_file, draws}], each banner once (views/pull_record.py).

    It only ever adds. A typed record is left as it is unless `use_file` says
    the player chose the file's; its exchanges stay even then. All of it or
    none: the first refusal undoes the rest.

    Returns ([{gacha, new, typed}], the banner ids the site doesn't have)."""
    ids = [banner["gacha"] for banner in banners]
    outcome = []
    with transaction.atomic():
        # Two devices at once: the second waits here, then reads what the first
        # wrote. The rows can't do it: a first import has none to lock.
        CustomUser.objects.select_for_update().get(pk=user.pk)
        held = {record.gacha_id: record
                for record in PullRecord.objects.select_for_update().filter(user=user, gacha_id__in=ids)}
        gachas = GameGacha.objects.filter(_has_started() | Q(pk__in=list(held))).in_bulk(ids)
        rarities = _rarities(
            {card for banner in banners for draw in banner["draws"] for card in draw[pull_draws.CARDS]}
        )
        for banner in banners:
            gacha = gachas.get(banner["gacha"])
            if gacha is None:
                continue
            record = held.get(gacha.pk)
            typed = record is not None and source_of(record) == PullRecordSource.HAND and not banner["use_file"]
            new = 0 if typed else _add_draws(user, gacha, record, banner["draws"], rarities)
            outcome.append({"gacha": gacha.pk, "new": new, "typed": typed})
    return outcome, [each for each in ids if each not in gachas]


def _add_draws(user, gacha, record, incoming, rarities):
    """One banner's: merge, and write the record when that changed it. Returns how many draws were new."""
    before = record.draws if record else []
    draws, new = pull_draws.merge(before, incoming)
    if len(draws) > PULL_RECORD_DRAWS_MAX:
        raise PullRecordRefused(f"One banner holds up to {PULL_RECORD_DRAWS_MAX:,} draws.")
    counts, pulled = pull_draws.tally(draws)
    if max(counts.values()) > PULL_COUNT_MAX:
        raise PullRecordRefused(f"One banner holds up to {PULL_COUNT_MAX:,} pulls.")
    exchanged = {card["card"]: card["exchanged"] for card in record.cards} if record else {}
    # What its draws held before counts as in the record, typed over or not.
    _check_cards({"gacha": gacha}, pulled, [*exchanged, *pull_draws.tally(before)[1]], rarities)
    cards = [
        {"card": card, "pulled": pulled.get(card, 0), "exchanged": exchanged.get(card, 0)}
        # In the order they are in already, then as they came.
        for card in dict.fromkeys([*exchanged, *pulled])
        if pulled.get(card) or exchanged.get(card)
    ]
    if len(cards) > PULL_RECORD_CARDS_MAX:
        raise PullRecordRefused(f"One banner holds up to {PULL_RECORD_CARDS_MAX} different cards.")
    changes = {**counts, "cards": cards, "draws": draws, "source": PullRecordSource.FILE}
    if record is None:
        PullRecord.objects.create(user=user, gacha=gacha, **changes)
    elif any(getattr(record, name) != value for name, value in changes.items()):
        for name, value in changes.items():
            setattr(record, name, value)
        record.save()
    return new


def remove(user, target):
    PullRecord.objects.filter(user=user, **target).delete()


def clear(user):
    PullRecord.objects.filter(user=user).delete()
