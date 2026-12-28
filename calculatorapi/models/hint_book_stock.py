"""
The hint books no event on the site pays: what the monthly shops sell, what a
Training Pass and the weekly transfers give, and a few one-offs
(notes/hint-books-plan.md, PR 2 and "The missing sources").

WHY A TABLE AND NOT CONSTANTS
-----------------------------
`CalculationConstants` holds one number per thing. These amounts change on a
date: a shop's twice, each half of the pass's once or twice, on days Global
hasn't announced. So there is one row per STEP: what a source gives from its
date until the same source's next one.

A ONE-OFF (`ONE_OFF_SOURCES`) is given once, on its date, and carries the
game's own id (`game_id`, 0 on a step), because two of them can pay the same
four amounts: every Uma Outing does.

GAME DATA, ONE WAY IN
---------------------
Filled by `import_game_data` on every deploy from both clients'
hint_book_stock.json (calculatorapi/hint_book_import.py), which owns every
column and also removes a step neither file has any more. The admin page is
read-only for that reason: an edit would last until the next deploy.

A row is told apart by its source, its game id and its amounts, which is also
how Global's finds JP's: a shop row's ids differ, the amounts don't. `jp_start_at` is when JP got it,
`global_start_at` when Global did, blank until Global's own files say. The
date the planner uses is worked out from the two (`stock_payload`,
calculatorapi/hint_book_stock.py).
"""

from django.db import models

from .story_event import HINT_BOOK_FIELDS


class HintBookSource(models.TextChoices):
    SHOP = "shop", "Friend Point shop, a month"
    PASS_FREE = "pass_free", "Training Pass, free part"
    PASS_PAID = "pass_paid", "Training Pass, added by buying it"
    # The other shops cost something a player may want for other things, so
    # each counts only for who says they clear it (GameStats' four switches).
    SHOP_RAINBOW = "shop_rainbow", "Rainbow Cleat Exchange, a month"
    SHOP_GOLD = "shop_gold", "Gold Cleat Exchange, a month"
    SHOP_SILVER = "shop_silver", "Silver Cleat Exchange, a month"
    SHOP_CLUB = "shop_club", "Club Point Exchange, a month"
    TRANSFERS = "transfers", "Transfer requests, a week"
    SHOP_CLUB_ONCE = "shop_club_once", "Club Point Exchange, its first lot"
    TRANSFER_EVENT = "transfer_event", "Limited transfer event"
    MONIES_SHOP = "monies_shop", "Limited Monies shop"
    OUTING = "outing", "Uma Outing"
    DAILY_RACE = "daily_race", "Daily Races, first clears"


# Given once, at the row's date. `game_id` is the shop's, the transfer event's,
# the campaign's or the race group's.
ONE_OFF_SOURCES = frozenset({
    HintBookSource.SHOP_CLUB_ONCE, HintBookSource.TRANSFER_EVENT, HintBookSource.MONIES_SHOP,
    HintBookSource.OUTING, HintBookSource.DAILY_RACE,
})


class HintBookStock(models.Model):
    source = models.CharField(max_length=16, choices=HintBookSource.choices)
    game_id = models.PositiveIntegerField("Game ID", default=0, db_default=0, help_text="0 unless it is given once.")
    hint_book_amount = models.PositiveIntegerField("Books of Hints")
    hint_textbook_amount = models.PositiveIntegerField("Textbooks of Hints")
    rare_hint_book_amount = models.PositiveIntegerField("Rare Books of Hints")
    rare_hint_textbook_amount = models.PositiveIntegerField("Rare Textbooks of Hints")
    jp_start_at = models.DateTimeField("JP start", null=True, blank=True)
    global_start_at = models.DateTimeField("Global start", null=True, blank=True)

    class Meta:
        ordering = ["source", "jp_start_at", "global_start_at"]
        verbose_name = "hint books outside events"
        verbose_name_plural = "hint books outside events"
        constraints = [
            models.UniqueConstraint(fields=["source", "game_id", *HINT_BOOK_FIELDS],
                                    name="hint_book_stock_unique_step"),
        ]

    @property
    def amounts(self):
        """The four amounts, in the order every list of them uses."""
        return [getattr(self, field) for field in HINT_BOOK_FIELDS]

    def __str__(self):
        return f"{self.get_source_display()}: {' / '.join(map(str, self.amounts))}"
