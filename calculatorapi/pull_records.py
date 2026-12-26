"""The operations on a player's pull history. Every /pull-records view goes
through these. What a record is: models/pull_record.py. The wire shape and
the caps: views/pull_record.py.
"""

from django.db import transaction
from django.db.models import Q
from django.utils import timezone

from calculatorapi.models import (
    AnniversaryEventProduct,
    GachaCardType,
    GachaKind,
    GameGacha,
    PullRecord,
    SupportCard,
    Uma,
)

COUNTS = ("full_price_pulls", "daily_pulls", "free_pulls", "ticket_pulls")
_SELECTORS = {"uma_selector": GachaCardType.UMA, "support_selector": GachaCardType.SUPPORT}
_TOP_RARITY = 3
# The guaranteed ticket scouts give ★2 umas and SR cards too, so those are worth keeping there.
_TICKET_RARITY = 2


class PullRecordRefused(Exception):
    """A write the rules refuse. The message is shown to the player as is."""


def records(user):
    return PullRecord.objects.filter(user=user).order_by("id")


def find_target(user, kind, target_id):
    """The {gacha} or {product} a record hangs off, or None. One the player
    already has a record on is always found, whatever an editor changed since."""
    if kind == "gacha":
        gacha = GameGacha.objects.filter(
            Q(starts_at__isnull=True) | Q(starts_at__lte=timezone.now()) | Q(pull_records__user=user),
            pk=target_id,
        ).first()
        return gacha and {"gacha": gacha}
    product = AnniversaryEventProduct.objects.filter(
        Q(product_type__in=_SELECTORS) | Q(pull_records__user=user), pk=target_id,
    ).first()
    return product and {"product": product}


def _card_rule(target):
    """(the card model, the lowest rarity kept) for what a target gives."""
    gacha = target.get("gacha")
    if gacha is not None:
        rarity = _TICKET_RARITY if gacha.kind == GachaKind.TICKET else _TOP_RARITY
        return (Uma if gacha.card_type == GachaCardType.UMA else SupportCard), rarity
    kind = _SELECTORS.get(target["product"].product_type)
    return (SupportCard if kind == GachaCardType.SUPPORT else Uma), _TOP_RARITY


def _check_cards(target, cards, held):
    """Refuse a card the target couldn't have given. One already in the record
    is kept whatever an editor has done to it since, so an old record always saves."""
    ids = [card["card"] for card in cards]
    if len(set(ids)) != len(ids):
        raise PullRecordRefused("The same card is in there twice.")
    new = set(ids) - {card["card"] for card in held}
    if not new:
        return
    model, rarity = _card_rule(target)
    # A row with no rarity yet (an editor's new card) is taken at its word.
    known = model.objects.filter(Q(rarity__gte=rarity) | Q(rarity__isnull=True), game_id__in=new).count()
    if known != len(new):
        raise PullRecordRefused("One of those cards isn't on that banner.")


def save(user, target, *, cards, **counts):
    """Write one record whole. Twice is one row: the database's own constraint,
    which update_or_create falls back on when two devices save at once."""
    if "product" in target and any(counts.values()):
        raise PullRecordRefused("A selector has no pulls.")
    # A card with neither count is one the player took back out.
    cards = [card for card in cards if card["pulled"] or card["exchanged"]]
    with transaction.atomic():
        held = PullRecord.objects.select_for_update().filter(user=user, **target).first()
        _check_cards(target, cards, held.cards if held else [])
        record, _ = PullRecord.objects.update_or_create(user=user, **target, defaults={**counts, "cards": cards})
    return record


def remove(user, target):
    PullRecord.objects.filter(user=user, **target).delete()


def clear(user):
    PullRecord.objects.filter(user=user).delete()
