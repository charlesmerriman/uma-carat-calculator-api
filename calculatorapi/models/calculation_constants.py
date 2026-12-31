"""
Every tunable number the carat projection uses, in one editable row.

WHY A MODEL AND NOT A CONSTANTS FILE
------------------------------------
These values are calibrated against a live source spreadsheet that changes
without notice. Holding them in code means a re-fit is a deploy; holding them in
one admin page means it is data entry. It also ends a specific hazard: the game
event buffer used to be written twice — once in `predictions.py` and once in the
frontend's `gameConstants.ts`, in two separate repositories, with a comment on
each warning that they must be kept in sync by hand.

WHY TYPED FIELDS AND NOT A KEY/VALUE TABLE
------------------------------------------
One column per constant buys admin validation, grouped fieldsets, a serializer
that documents the contract, and no stringly-typed lookups on the client. The
cost is a migration whenever a constant is added — which is irrelevant, because
a new constant needs frontend code to consume it anyway.

SINGLETON
---------
Exactly one row, always pk=1. `save()` pins the pk so a second row cannot be
created even through the shell, and deletion is refused. Read it with `load()`.

NOT CACHED, DELIBERATELY
------------------------
`load()` runs one primary-key lookup per request, which is noise next to the
queries `/calculator-data` already makes. A cache would save nothing worth having
and add one more thing to invalidate. Production runs one process today
(gunicorn.conf.py); with a second, a local cache would also go stale in one of
them, and the site would serve two sets of constants.
"""

from functools import partial

from django.core.exceptions import ValidationError
from django.core.validators import MinValueValidator, MaxValueValidator
from django.db import models
from django.utils.deconstruct import deconstructible


@deconstructible
class WholeNumbers:
    """A JSON list of exactly `count` whole numbers, 0 or more, adding up to
    `total` when there is one. A class and not
    a function because the count is part of the rule, and a migration has to be
    able to write it down (`deconstructible`, which also wants `__eq__`)."""

    def __init__(self, count, total=None):
        self.count = count
        self.total = total

    def __call__(self, value):
        if (
            not isinstance(value, list)
            or len(value) != self.count
            # A bool is an int in Python, so `true` has to be refused by name.
            or not all(isinstance(each, int) and not isinstance(each, bool) and each >= 0 for each in value)
        ):
            raise ValidationError(f"Enter a list of {self.count} whole numbers, 0 or more.")
        if self.total is not None and sum(value) != self.total:
            raise ValidationError(f"The {self.count} numbers have to add up to {self.total}.")

    def __eq__(self, other):
        return isinstance(other, WholeNumbers) and (self.count, self.total) == (other.count, other.total)

    def __hash__(self):
        return hash((WholeNumbers, self.count, self.total))


# How often one roll gives 1, 2, 3, 4 and 5 stamps, in percent: 1.82 on average.
STAMP_ODDS = [45, 35, 15, 3, 2]


def _number_list(*numbers, help_text):
    """A short fixed table as one column, typed on the admin page as
    [10, 15, 20, 30, 40, 50]. The default is a `partial`, so every row gets a
    list of its own and the migration can spell it out."""
    return models.JSONField(
        default=partial(list, numbers),
        validators=[WholeNumbers(len(numbers))],
        help_text=help_text,
    )


class CalculationConstants(models.Model):
    # ── Daily income ─────────────────────────────────────────────────────────
    daily_base_carats = models.IntegerField(
        default=75,
        validators=[MinValueValidator(0)],
        help_text="Carats from daily quests, every day. Sheet: the 75 in AN42.",
    )
    weekly_bonus_carats = models.IntegerField(
        default=150,
        validators=[MinValueValidator(0)],
        help_text=(
            "TOTAL login bonus carats per week, spread evenly across the seven "
            "days rather than paid on specific ones. Sheet: the 150 in AN42's "
            "75 + 150/7."
        ),
    )

    # ── Packs & passes ───────────────────────────────────────────────────────
    daily_carat_pack_per_day = models.IntegerField(
        default=50,
        validators=[MinValueValidator(0)],
        help_text="Daily Carat Pack drip, credited as FREE carats. Sheet: AR42.",
    )
    daily_carat_pack_paid_carats = models.IntegerField(
        default=500,
        validators=[MinValueValidator(0)],
        help_text=(
            "Daily Carat Pack repurchase bonus, credited as PAID carats — the "
            "balance that funds discounted pulls. Sheet: AZ42."
        ),
    )
    daily_carat_pack_cycle_days = models.IntegerField(
        default=30,
        validators=[MinValueValidator(1)],
        help_text="Days between Daily Carat Pack repurchases.",
    )
    training_pass_start_date = models.DateField(
        default="2027-08-15",
        help_text=(
            "The date the Training Pass feature launches on Global. Nothing is "
            "earned from it before this."
        ),
    )
    training_pass_monthly_free_carats = models.IntegerField(
        default=1850,
        validators=[MinValueValidator(0)],
        help_text=(
            "FREE half of the paid Training Pass's monthly carats. With the paid "
            "half below this totals the pass's headline figure. Sheet: AQ42."
        ),
    )
    training_pass_monthly_paid_carats = models.IntegerField(
        default=350,
        validators=[MinValueValidator(0)],
        help_text="PAID half of the paid Training Pass's monthly carats. Sheet: BA42.",
    )
    monthly_base_reward = models.IntegerField(
        default=500,
        validators=[MinValueValidator(0)],
        help_text=(
            "Monthly carats for an account WITHOUT the paid Training Pass. "
            "Replaced by the paid figures above, never added to them."
        ),
    )
    training_pass_free_uma_tickets = models.IntegerField(
        default=2, validators=[MinValueValidator(0)],
        help_text="Monthly uma tickets every account gets once the pass launches.",
    )
    training_pass_free_support_tickets = models.IntegerField(
        default=2, validators=[MinValueValidator(0)],
        help_text="Monthly support tickets every account gets once the pass launches.",
    )
    training_pass_paid_bonus_uma_tickets = models.IntegerField(
        default=2, validators=[MinValueValidator(0)],
        help_text="EXTRA monthly uma tickets from the paid pass, added to the free tier's.",
    )
    training_pass_paid_bonus_support_tickets = models.IntegerField(
        default=2, validators=[MinValueValidator(0)],
        help_text="EXTRA monthly support tickets from the paid pass, added to the free tier's.",
    )
    training_pass_paid_ssr_shards = models.IntegerField(
        default=1, validators=[MinValueValidator(0)],
        help_text=(
            "Monthly SSR uncap shards from an ACTIVE paid Training Pass. The "
            "free tier earns none, so unlike the tickets above there is no free "
            "counterpart to add this to. Delivered on the same monthly clock as "
            "the pass's carats and tickets."
        ),
    )

    # ── Careers ──────────────────────────────────────────────────────────────
    # What the Careers setting works a player's day out from. The days a career
    # costs half the TP, or its races pay more, are not here: they come from
    # the game's own files (career_periods.py).
    career_tp = models.PositiveIntegerField(
        default=30,
        help_text="TP to start a career on an ordinary day.",
    )
    reroll_tp = models.PositiveIntegerField(
        default=30,
        help_text="TP one spark reroll costs. A half-TP period never changes it.",
    )
    tp_per_refill = models.PositiveIntegerField(
        default=30, validators=[MinValueValidator(1)],
        help_text="TP one refill gives.",
    )
    refill_carats = models.PositiveIntegerField(
        default=10,
        help_text="Carats one TP refill costs.",
    )
    career_free_tp_per_day = models.PositiveIntegerField(
        default=144,
        help_text=(
            "TP a player gets back by itself each day (1 every 10 minutes), used up before any "
            "refill is counted. 0 counts every career as paid for with carats."
        ),
    )
    race_carats = models.PositiveIntegerField(
        default=5,
        help_text="Carats a race pays when it pays.",
    )
    race_carats_percent = models.PositiveIntegerField(
        default=5, validators=[MaxValueValidator(100)],
        help_text="How often a race pays, in percent. A career's first race never does.",
    )
    race_carats_daily_max = models.PositiveIntegerField(
        default=20,
        help_text="The most races that can pay in one day.",
    )

    # ── Login campaigns & annual gifts ───────────────────────────────────────
    misc_earnings_monthly = models.IntegerField(
        default=1800,
        validators=[MinValueValidator(0)],
        help_text=(
            "Monthly approximation of gifts and Team Trials extras (no careers), "
            "dripped daily as monthly/30. Toggled per user. "
            "The live value is the one set here in the admin; the field "
            "default is only what a fresh database starts from. For "
            "reference the source sheet's own figure (Timeline!AW1) is 3000."
        ),
    )
    misc_earnings_delay_days = models.IntegerField(
        default=30,
        validators=[MinValueValidator(0)],
        help_text="Ramp-in before misc earnings start, counted from today. Sheet: AV42.",
    )
    fifty_day_login_carats = models.IntegerField(
        default=150, validators=[MinValueValidator(0)],
        help_text="Carats per completed login-campaign cycle. Sheet: AU42.",
    )
    fifty_day_login_cycle_days = models.IntegerField(
        default=50, validators=[MinValueValidator(1)],
        help_text="Length of that login campaign cycle, in days.",
    )
    valentines_carats = models.IntegerField(
        default=500, validators=[MinValueValidator(0)],
        help_text="Valentine's Day gift. Universal — no toggle.",
    )
    valentines_month = models.IntegerField(
        default=2, validators=[MinValueValidator(1), MaxValueValidator(12)],
        help_text="Month of the Valentine's gift, 1-12.",
    )
    valentines_day = models.IntegerField(
        default=14, validators=[MinValueValidator(1), MaxValueValidator(31)],
        help_text="Day of month of the Valentine's gift.",
    )
    white_day_carats = models.IntegerField(
        default=500, validators=[MinValueValidator(0)],
        help_text="White Day gift. Universal — no toggle.",
    )
    white_day_month = models.IntegerField(
        default=3, validators=[MinValueValidator(1), MaxValueValidator(12)],
        help_text="Month of the White Day gift, 1-12.",
    )
    white_day_day = models.IntegerField(
        default=14, validators=[MinValueValidator(1), MaxValueValidator(31)],
        help_text="Day of month of the White Day gift.",
    )
    monthly_shop_uma_tickets = models.IntegerField(
        default=4, validators=[MinValueValidator(0)],
        help_text=(
            "Uma tickets a player is ASSUMED to buy from the shop each month, "
            "until they set their own count. Matches the source sheet."
        ),
    )
    monthly_shop_support_tickets = models.IntegerField(
        default=4, validators=[MinValueValidator(0)],
        help_text=(
            "Support tickets a player is assumed to buy from the shop each "
            "month, until they set their own count."
        ),
    )
    # The two above are the DEFAULT purchase; these are the most the shop
    # sells. Separate numbers on purpose: raising the cap lets a player who
    # buys more say so without moving the projection of everyone who never
    # touched the setting.
    monthly_shop_uma_tickets_max = models.IntegerField(
        default=9, validators=[MinValueValidator(0)],
        help_text="Most uma tickets the shop sells in a month. Caps a player's own count.",
    )
    monthly_shop_support_tickets_max = models.IntegerField(
        default=9, validators=[MinValueValidator(0)],
        help_text="Most support tickets the shop sells in a month. Caps a player's own count.",
    )
    monthly_shop_restock_day = models.IntegerField(
        default=2, validators=[MinValueValidator(1), MaxValueValidator(28)],
        help_text=(
            "Day of month the shop restocks. Counting from here rather than the "
            "1st stops a banner ending on the 1st being credited a bundle the "
            "player cannot buy yet. Sheet: BG42."
        ),
    )

    # ── Pull costs & uncap ───────────────────────────────────────────────────
    pull_cost_carats = models.IntegerField(
        default=150, validators=[MinValueValidator(1)],
        help_text="Carats per full-price pull.",
    )
    discounted_pull_cost_carats = models.IntegerField(
        default=50, validators=[MinValueValidator(1)],
        help_text=(
            "Carats per discounted pull. PAID carats only, and capped at one per "
            "day of a banner's run."
        ),
    )
    shards_per_crystal = models.IntegerField(
        default=20, validators=[MinValueValidator(1)],
        help_text="Shards that combine into one uncap crystal.",
    )

    # ── Hint books ───────────────────────────────────────────────────────────
    # The game's own totals for one uma: her awakening skills and her unique's
    # inheritance, each to hint level 5 (notes/hint-books-plan.md, "Four kinds
    # of book"). db_default: the old code creates this row too, during a deploy.
    hint_books_per_uma = models.IntegerField(
        default=60, db_default=60, validators=[MinValueValidator(0)],
        help_text="Books of Hints to max one uma's skills.",
    )
    hint_textbooks_per_uma = models.IntegerField(
        default=30, db_default=30, validators=[MinValueValidator(0)],
        help_text="Textbooks of Hints to max one uma's skills.",
    )
    rare_hint_books_per_uma = models.IntegerField(
        default=48, db_default=48, validators=[MinValueValidator(0)],
        help_text="Rare Books of Hints to max one uma's skills.",
    )
    rare_hint_textbooks_per_uma = models.IntegerField(
        default=24, db_default=24, validators=[MinValueValidator(0)],
        help_text="Rare Textbooks of Hints to max one uma's skills.",
    )

    # ── Step-up banners ──────────────────────────────────────────────────────
    # Five scalars cover the WHOLE ladder because the cycle repeats every five
    # steps: cost(n) = floor(n/5) * 5000 + the partial sum of the first n%5.
    # A list column or a second model would only be re-encoding that repetition.
    step_up_cost_step_1 = models.IntegerField(
        default=500, validators=[MinValueValidator(0)],
        help_text="Paid carats for step 1 of a Select Step-Up ladder. Sheet: AL360.",
    )
    step_up_cost_step_2 = models.IntegerField(
        default=700, validators=[MinValueValidator(0)],
        help_text="Paid carats for step 2.",
    )
    step_up_cost_step_3 = models.IntegerField(
        default=1000, validators=[MinValueValidator(0)],
        help_text="Paid carats for step 3 (first guaranteed card).",
    )
    step_up_cost_step_4 = models.IntegerField(
        default=1300, validators=[MinValueValidator(0)],
        help_text="Paid carats for step 4 (second guaranteed card).",
    )
    step_up_cost_step_5 = models.IntegerField(
        default=1500, validators=[MinValueValidator(0)],
        help_text=(
            "Paid carats for step 5, where the player CHOOSES the guaranteed "
            "card. The five together total 5,000 for one completed banner."
        ),
    )
    step_up_pulls_per_step = models.IntegerField(
        default=10, validators=[MinValueValidator(1)],
        help_text="Pulls per step. Each step is a 10-pull.",
    )
    step_up_target_rate = models.DecimalField(
        max_digits=6, decimal_places=4, default="0.0030",
        validators=[MinValueValidator(0), MaxValueValidator(1)],
        help_text=(
            "Per-pull chance of the ONE card the player is chasing. Derived: the "
            "game's ~3% total ★3/SSR rate spread across the 10 cards they "
            "selected. Change it only if the pool size or the headline rate "
            "changes — it is not an independent dial."
        ),
    )
    step_up_max_rounds = models.IntegerField(
        default=7, validators=[MinValueValidator(1)],
        help_text=(
            "Safety bound on completed ladders, NOT the live constraint. Real "
            "cost and odds clamp at a banner's own banner_count x 5, which is "
            "always lower. The source sheet's 35-step cap is an artifact of its "
            "lookup table's extent rather than a game rule."
        ),
    )
    # Database default: the version still running during the deploy, or after a
    # rollback, never names this column.
    paid_scout_cost = models.IntegerField(
        default=1500, db_default=1500, validators=[MinValueValidator(0)],
        help_text="Paid carats for one guaranteed scout (a 10-pull with a guaranteed ★3 or SSR).",
    )
    stamp_pull_cost = models.IntegerField(
        default=150, db_default=150, validators=[MinValueValidator(0)],
        help_text=(
            "Paid carats for one pull on a Stamp Banner. The same on a 5-pull (750) and on "
            "the 10-pull a full sheet unlocks (1,500)."
        ),
    )
    # Database default like the prices above; JSONField wants its SQL value spelled out.
    stamp_odds = models.JSONField(
        default=partial(list, STAMP_ODDS), db_default=models.Value(STAMP_ODDS, models.JSONField()),
        validators=[WholeNumbers(5, total=100)],
        help_text=(
            "The chance of 1, 2, 3, 4 and 5 stamps from one 5-pull or guaranteed 10-pull on a "
            "Stamp Banner, in percent. They add up to 100."
        ),
    )

    # ── Rate-up rates ────────────────────────────────────────────────────────
    # One rate-up card's per-pull chance on an ordinary uma or support banner.
    # The game's rule, read off the global client's own gacha table: each card
    # gets its rarity's usual rate-up chance, unless so many cards share the
    # rate-up that the rarity's pool runs out, then the pool is split evenly:
    #
    #     rate = min(rate_up_rate_N, rate_up_pool_N / rate-up cards of that rarity)
    #
    # So 1 or 2 SSRs are 0.75% each, but the 20-card launch banner is 0.15%.
    # The client applies the rule (the backend carries no odds math); a single
    # card that breaks it is overridden on its banner, not here.
    rate_up_rate_3 = models.DecimalField(
        max_digits=7, decimal_places=6, default="0.007500",
        validators=[MinValueValidator(0), MaxValueValidator(1)],
        help_text="Per-pull chance of one ★3 / SSR rate-up card, as a decimal (0.0075 = 0.75%).",
    )
    rate_up_pool_3 = models.DecimalField(
        max_digits=7, decimal_places=6, default="0.030000",
        validators=[MinValueValidator(0), MaxValueValidator(1)],
        help_text=(
            "The most the ★3 / SSR rate-ups can share between them (0.03 = 3%). "
            "Only matters when there are more than four of them."
        ),
    )
    rate_up_rate_2 = models.DecimalField(
        max_digits=7, decimal_places=6, default="0.022500",
        validators=[MinValueValidator(0), MaxValueValidator(1)],
        help_text="Per-pull chance of one ★2 / SR rate-up card (0.0225 = 2.25%).",
    )
    rate_up_pool_2 = models.DecimalField(
        max_digits=7, decimal_places=6, default="0.030000",
        validators=[MinValueValidator(0), MaxValueValidator(1)],
        help_text="The most the ★2 / SR rate-ups can share between them (0.03 = 3%).",
    )
    rate_up_rate_1 = models.DecimalField(
        max_digits=7, decimal_places=6, default="0.037500",
        validators=[MinValueValidator(0), MaxValueValidator(1)],
        help_text="Per-pull chance of one ★1 / R rate-up card (0.0375 = 3.75%).",
    )
    rate_up_pool_1 = models.DecimalField(
        max_digits=7, decimal_places=6, default="0.050000",
        validators=[MinValueValidator(0), MaxValueValidator(1)],
        help_text="The most the ★1 / R rate-ups can share between them (0.05 = 5%).",
    )
    # The same rule for SR and R SUPPORT cards, which the game rates
    # differently from ★2 and ★1 umas (a ★1 uma rate-up is 10%, an R card
    # 3.75%), so one set of numbers can't serve both. The six above keep
    # serving umas, and SSRs of both kinds. The game's tables, both clients:
    # 1 SR 2.25%, 2 SRs 1.5% each, 4 SRs 0.75%; 1 R 3.75%, 2 Rs 2.5%, 3 Rs 1.667%.
    # notes/banner-sr-r-plan.md.
    support_rate_up_rate_2 = models.DecimalField(
        max_digits=7, decimal_places=6, default="0.022500",
        validators=[MinValueValidator(0), MaxValueValidator(1)],
        help_text="Per-pull chance of one SR support card rate-up (0.0225 = 2.25%).",
    )
    support_rate_up_pool_2 = models.DecimalField(
        max_digits=7, decimal_places=6, default="0.030000",
        validators=[MinValueValidator(0), MaxValueValidator(1)],
        help_text="The most the SR support card rate-ups can share between them (0.03 = 3%: two SRs are 1.5% each).",
    )
    support_rate_up_rate_1 = models.DecimalField(
        max_digits=7, decimal_places=6, default="0.037500",
        validators=[MinValueValidator(0), MaxValueValidator(1)],
        help_text="Per-pull chance of one R support card rate-up (0.0375 = 3.75%).",
    )
    support_rate_up_pool_1 = models.DecimalField(
        max_digits=7, decimal_places=6, default="0.050000",
        validators=[MinValueValidator(0), MaxValueValidator(1)],
        help_text="The most the R support card rate-ups can share between them (0.05 = 5%: two Rs are 2.5% each).",
    )
    # Every ★2 / SR on a banner together, featured or not: what a ten-pull's
    # last pull shares out. That pull is ★2 / SR or better, so ★3 / SSR keeps its
    # 3% and the other 97% goes to this 18% in the usual proportions:
    # one 2.25% SR is 2.25 / 18 of it, 12.125%. Not the pools above, which cap the
    # rate-ups only. db_default because the version still running while this
    # deploys doesn't know the column.
    total_rate_2 = models.DecimalField(
        max_digits=7, decimal_places=6, default="0.180000", db_default="0.180000",
        validators=[MinValueValidator(0), MaxValueValidator(1)],
        help_text=(
            "Per-pull chance of any ★2 uma or SR support card, on the rate-up or not (0.18 = 18%). "
            "Only used for a ten-pull's last pull, which is ★2 / SR or better."
        ),
    )

    # ── Global date prediction ───────────────────────────────────────────────
    prediction_factor = models.DecimalField(
        max_digits=5, decimal_places=3, default="0.664",
        validators=[MinValueValidator(0), MaxValueValidator(2)],
        help_text=(
            "Global covers JP's back catalogue faster than real time; each day of "
            "JP gap maps to this many days of Global gap. Raising it pushes every "
            "unconfirmed banner LATER. Retune if the observed cadence shifts."
        ),
    )

    # ── PvP milestones ───────────────────────────────────────────────────────
    # The key moments of a Champions Meeting / League of Heroes event, as hours
    # after the event's start date (negative = before it). Per event TYPE, not
    # per event: every CM runs the same schedule, so four numbers set once
    # beat four date fields per row. Hours because there is no decimal day
    # field and finals registration closes 4.5 days in (108 hours). Round 1
    # starts at the event's start date, so it needs no field.
    #
    # The League of Heroes four are nullable: its schedule has not been
    # gathered yet, and the PvP page shows only the milestones that are set.
    cm_registration_opens_hours = models.IntegerField(
        default=-72,
        help_text="Hours from a Champions Meeting's start to registration opening. Negative = before the start.",
    )
    cm_round_two_hours = models.IntegerField(
        default=48,
        help_text="Hours from a Champions Meeting's start to round 2.",
    )
    cm_finals_registration_closes_hours = models.IntegerField(
        default=108,
        help_text="Hours from a Champions Meeting's start to finals registration closing.",
    )
    cm_finals_hours = models.IntegerField(
        default=120,
        help_text="Hours from a Champions Meeting's start to the finals.",
    )
    loh_registration_opens_hours = models.IntegerField(
        null=True, blank=True,
        help_text="As for Champions Meetings. Leave blank until known; the site hides blank ones.",
    )
    loh_round_two_hours = models.IntegerField(
        null=True, blank=True,
        help_text="As for Champions Meetings. Leave blank until known.",
    )
    loh_finals_registration_closes_hours = models.IntegerField(
        null=True, blank=True,
        help_text="As for Champions Meetings. Leave blank until known.",
    )
    loh_finals_hours = models.IntegerField(
        null=True, blank=True,
        help_text="As for Champions Meetings. Leave blank until known.",
    )

    # ── Champions Meeting ticket carats ──────────────────────────────────────
    # What one ticket pays, by the league it was run in, the round (and in
    # Round 2 the group) and how many of its five races were won. A ticket
    # stopped early pays for the wins it has. Read by the client to say what a
    # logged day earned, which its projection then counts in place of the rank
    # rows' `day_amounts`, a typical day.
    #
    # A list per row of the table, not 36 columns: 36 would bury this page. Not
    # a table of rows either, since a migration may not create content in
    # production, and a default arrives by itself.
    cm_carats_graded_round1 = _number_list(
        10, 15, 20, 30, 40, 50,
        help_text="Graded League, Round 1: carats for a ticket with 0, 1, 2, 3, 4 and 5 wins.",
    )
    cm_carats_graded_round2_a = _number_list(
        20, 30, 40, 50, 75, 150,
        help_text="Graded League, Round 2, Group A: carats for 0 to 5 wins.",
    )
    cm_carats_graded_round2_b = _number_list(
        15, 20, 30, 40, 50, 100,
        help_text="Graded League, Round 2, Group B: carats for 0 to 5 wins.",
    )
    cm_carats_open_round1 = _number_list(
        5, 10, 15, 20, 25, 30,
        help_text="Open League, Round 1: carats for 0 to 5 wins.",
    )
    cm_carats_open_round2_a = _number_list(
        15, 20, 30, 40, 50, 100,
        help_text="Open League, Round 2, Group A: carats for 0 to 5 wins.",
    )
    cm_carats_open_round2_b = _number_list(
        10, 15, 20, 30, 40, 50,
        help_text="Open League, Round 2, Group B: carats for 0 to 5 wins.",
    )
    cm_free_tickets_a_day = models.PositiveSmallIntegerField(
        default=3,
        help_text="Champions Meeting tickets a day that cost nothing to use.",
    )
    cm_extra_ticket_carats = models.PositiveIntegerField(
        default=30,
        help_text="Carats each ticket used past the free ones costs.",
    )

    # The Finals of the Open League's Group B. Every other finish is a Champions
    # Meeting rank row, with its Finals carats as the last of `day_amounts`.
    # These three are here instead because a rank row is also a choice in the
    # planner's finish picker, needs a typical day for Rounds 1 and 2 that
    # nobody has given for them, and would have to be created in production.
    cm_finals_open_b_carats = _number_list(
        700, 600, 500,
        help_text="Open League, Group B Finals: carats for 1st, 2nd and 3rd.",
    )
    cm_finals_open_b_later_carats = _number_list(
        1200, 1050, 900,
        help_text="The same three from the later Champions Meeting on (the number below).",
    )
    cm_finals_open_b_later_from = models.PositiveIntegerField(
        default=30,
        help_text="The first Champions Meeting that pays the later amounts.",
    )
    cm_finals_open_b_uma_tickets = _number_list(
        2, 2, 1,
        help_text="Open League, Group B Finals: uma tickets for 1st, 2nd and 3rd.",
    )
    cm_finals_open_b_support_tickets = _number_list(
        1, 0, 0,
        help_text="Open League, Group B Finals: support tickets for 1st, 2nd and 3rd.",
    )

    # ── Star Pieces ──────────────────────────────────────────────────────────
    # What ONE step costs, since the pieces are spent on the way: a player at 4
    # stars has to hold the second number, not the two added up. Blank hides
    # that star from the goals on the Legend Races page. What the first steps
    # cost isn't confirmed, so they have no column.
    star_pieces_to_star_4 = models.PositiveIntegerField(
        default=200, null=True, blank=True,
        help_text="Star Pieces it takes to raise an uma from 3 to 4 stars. Leave blank to not offer that goal.",
    )
    star_pieces_to_star_5 = models.PositiveIntegerField(
        default=300, null=True, blank=True,
        help_text="Star Pieces it takes to raise an uma from 4 to 5 stars. Leave blank to not offer that goal.",
    )

    class Meta:
        verbose_name = "calculation constants"
        verbose_name_plural = "calculation constants"

    def __str__(self):
        return "Calculation constants"

    def save(self, *args, **kwargs):
        # Pin the pk so a second row can never exist, even from the shell.
        self.pk = 1
        super().save(*args, **kwargs)

    def delete(self, *args, **kwargs):
        """Refused. The projection reads this row on every request; deleting it
        would have `load()` silently recreate it with defaults, quietly throwing
        away a calibration."""

    @classmethod
    def load(cls):
        """The one row, created with defaults on first access.

        Defaults are the current calibration, so a fresh database — a new
        deployment, or a developer's local SQLite — starts correct rather than
        zeroed.
        """
        instance, _ = cls.objects.get_or_create(pk=1)
        return instance
