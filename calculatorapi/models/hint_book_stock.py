"""
The hint books that come every month, whatever runs: the Friend Point shop's
stock and a Training Pass's rewards (notes/hint-books-plan.md, PR 2).

WHY A TABLE AND NOT CONSTANTS
-----------------------------
`CalculationConstants` holds one number per thing. These amounts change on a
date: the shop's twice, each half of the pass's once or twice, on days Global
hasn't announced. So there is one row per STEP: what a source gives from its
date until the same source's next one.

GAME DATA, ONE WAY IN
---------------------
Filled by `import_game_data` on every deploy from both clients'
hint_book_stock.json (calculatorapi/hint_book_import.py), which owns every
column and also removes a step neither file has any more. The admin page is
read-only for that reason: an edit would last until the next deploy.

A step is told apart by its source and its amounts, which is also how Global's
finds JP's: the ids differ, the amounts don't. `jp_start_at` is when JP got it,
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


class HintBookStock(models.Model):
    source = models.CharField(max_length=16, choices=HintBookSource.choices)
    hint_book_amount = models.PositiveIntegerField("Books of Hints")
    hint_textbook_amount = models.PositiveIntegerField("Textbooks of Hints")
    rare_hint_book_amount = models.PositiveIntegerField("Rare Books of Hints")
    rare_hint_textbook_amount = models.PositiveIntegerField("Rare Textbooks of Hints")
    jp_start_at = models.DateTimeField("JP start", null=True, blank=True)
    global_start_at = models.DateTimeField("Global start", null=True, blank=True)

    class Meta:
        ordering = ["source", "jp_start_at", "global_start_at"]
        verbose_name = "monthly hint books"
        verbose_name_plural = "monthly hint books"
        constraints = [
            models.UniqueConstraint(fields=["source", *HINT_BOOK_FIELDS], name="hint_book_stock_unique_step"),
        ]

    @property
    def amounts(self):
        """The four amounts, in the order every list of them uses."""
        return [getattr(self, field) for field in HINT_BOOK_FIELDS]

    def __str__(self):
        return f"{self.get_source_display()}: {' / '.join(map(str, self.amounts))}"
