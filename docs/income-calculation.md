# Income Calculation Reference

> **Where these numbers live now.** Every flat rate and schedule on this page is
> a field on the `CalculationConstants` singleton, editable in Django admin under
> **Configuration → Calculation constants** and served to the frontend on every
> `/calculator-data` request, so changing one needs no deploy. The constants in
> `frontend/src/constants/gameConstants.ts` are only the fallback for when the API
> doesn't send them (`DEFAULT_CONSTANTS`). The model's field defaults are the
> current calibration, except `misc_earnings_monthly`: it defaults to 1,800 and is
> set to 2,400 in the admin. The per-rank and per-event amounts (rank
> tables, event rewards, campaign products) remain ordinary rows as
> described below.

This document records the game mechanics behind every carat and ticket income source the frontend projection engine counts. Update this file whenever real game values change.

**"Today" on this page** is the day the calculator is opened, unless the player set "Balances as
of": then every schedule below counts from that date instead (`balances_at`,
`frontend/docs/resource-projection-logic.md`, "The date the balances are from").

---

## Daily Base Income

Every day grants **75 carats**.

On top of that comes the weekly login bonus, **150 carats a week** (`weekly_bonus_carats`). The
projection spreads it evenly rather than paying it on particular days, so every day is worth
75 + 150/7, about 96.4 carats, and no estimate depends on which weekday the calculator is
opened. The whole sum from today to a banner's end is rounded up to the next 10, once
(`cumulativeDailyCarats` in `frontend/src/utils/cumulativeIncome.ts`):

| Days to the banner's end | Carats |
|---|---|
| 1 | 100 |
| 7 | 680 |
| 30 | 2,900 |

---

## Daily Carat Pack (opt-in)

If the user enables the **Daily Carat** toggle, the pack contributes income of two different
kinds:

| Part | Amount | Schedule | Balance credited |
|---|---|---|---|
| Daily drip | **50 carats/day** | every day in the projection window | **free** carats |
| Purchase bonus | **500 carats** | every 30 days, first payout 30 days out | **paid** carats |

The daily 50 is a separate daily login reward distinct from the base 75, and behaves like
every other income source — it lands in the free/earned balance.

The **500-carat purchase bonus** is the money part of the pack, so it lands in the **paid**
balance (`current_paid_carat`) — one of only three things in the projection that credit
paid carats, and therefore a main way discounted paid pulls stay funded over a long
horizon. (The others are the paid Training Pass's 350/month, below, and campaign
purchases from the Selectors page — see "Campaign purchases" at the end of this
document.)

Its schedule is a rolling 30-day cycle **anchored to the day the user opens the calculator**,
like the 50-Day Login Bonus below (`dailyCaratPackCounts`). The first
payout lands on day 30, then day 60, day 90, and so on — never on day 0, since the pack the
user holds *today* is assumed to be already reflected in the paid-carat balance they entered.
A banner ending sooner than 30 days out therefore sees no purchase bonus at all. Anchoring to
today rather than to each banner's window keeps the payout instants absolute, so adding or
removing banners never changes the total. Constants: `daily_carat_pack_per_day`,
`daily_carat_pack_paid_carats` and `daily_carat_pack_cycle_days`.

---

## Misc Earnings Approximation (daily drip after a 30-day ramp-in, toggle — on by default)

A flat **`misc_earnings_monthly / 30` carats per day, rounded down** (80 with the live value of 2,400),
approximating miscellaneous earnings the projection doesn't
model individually: gifts and Team Trials extras. None of it is careers, which have their own setting
below (the team, 2026-12-27). It began as the source sheet's "Misc Earnings" figure.

Gated behind the user's `misc_earnings` boolean (on `GameStats`,
`default=True`). A player who earns more or less than the estimate can type their own
monthly figure, `custom_misc_earnings_monthly` (on `GameStats`, NULL = the constant); it
replaces `misc_earnings_monthly` in the same `/ 30` formula and waits out the same ramp-in. Unlike the other flat incomes here, it is **not** credited on
1st-of-month boundaries, and unlike the rolling-cycle incomes it doesn't arrive in lumps:
after a **30-day ramp-in anchored to the day the user opens the calculator**, every single
day earns that amount. Days 1–30 earn nothing (so a banner ending inside the ramp-in gets none of
it) and the drip starts on day 31. Anchoring to today rather than to each banner's window
keeps the drip's start instant absolute, so adding or removing banners never changes the
total — see `miscEarningsDays` in `frontend/src/utils/cumulativeIncome.ts`, which counts days
from that instant. Constants: `misc_earnings_monthly` and `misc_earnings_delay_days`.

> **Why a drip, not a lump.** This previously paid **1,800 every 30 days**. Same long-run
> rate (60 × 30 = 1,800), but the lump produced a 0–1,800 sawtooth against the sheet: a
> banner's estimate jumped by 1,800 the moment its end date crossed a cycle boundary, so
> two plans a day apart could read very differently for no real reason.

---

## Hint books (their own panel, never income)

The four hint books are counted only by the planner's Hint Books panel and the forecast's Hint Books
view: the events' (`hint_books` on an income ledger row, paid whole at the event's start) and everything in `HintBookStock`.

| Source | When it pays | Counted for |
|---|---|---|
| Friend Point Exchange | the shop's monthly reset (`shopMonths`, the tickets' clock) | `monthly_shop_books`, on by default |
| Rainbow, Gold and Silver Cleat Exchange, Club Point Exchange | the same reset | one switch each, off by default: their currency buys other things |
| Training Pass | when a pass ends (`trainingPassMonths`) | everyone, the bought part with `training_pass` |
| Transfer requests | the day they arrive, then every Monday | everyone |
| One-offs (limited transfers, the Monies shop, Uma Outings, Daily Races' first clears) | once, on their day | everyone; the Club Point shop's first lot with its switch |

Each payout pays the step in force that day. A week's transfer requests give 2 / 2 / 1 / 1:
`hint_book_import.TRANSFER_TIMES` holds how often each can be filled.
They never enter the tiles, the forecast or a banner row. → `data-model.md` ("`HintBookStock`")

---

## Careers (daily, toggle, off by default)

What a player's daily training careers spend on TP refills and win in race carats. The one source
that can **lower** a projection. Gated behind `careers_enabled` (on `GameStats`, `default=False`), on
the player's own `careers_per_day`, `races_per_career` and `rerolls_per_day` (all 0 at first), and
the `reroll_pack` switch.

Open to everyone, guests included (early access from 2026-12-27 to the release after v3.2).

One day, with the default constants:

| Step | 8 careers, 12 races each, 8 rerolls |
|---|---|
| TP for careers (`career_tp`, or the period's value) | 8 x 30 = 240 |
| TP for rerolls (`reroll_tp`, never halved) | 8 x 30 = 240 |
| Less the free TP (`career_free_tp_per_day`) | 480 - 144 = 336 |
| Carats spent (`refill_carats` per `tp_per_refill` TP) | 336 / 30 x 10 = 112 |
| Races that can pay: one fewer than run in each career | 8 x 11 = 88 |
| Races that pay on average (`race_carats_percent`, never more than `race_carats_daily_max` in a day) | 4.4 |
| Carats won (`race_carats`, times the period's percentage) | 4.4 x 5 = 22 |
| **The day** | **-90** |

A day is a daily reset, 15:00 UTC, and the first one counted is the first after the balances are
from. Which kind of day each reset is comes from `career_periods`
([data-model.md](data-model.md), "Career periods"): half TP, doubled or tripled rewards, both, or
neither. Two overlapping periods of one kind count once, and the higher reward wins.

**The carats are not counted twice.** None of the misc earnings estimate above is careers, so the two
are added as they are.

`career_free_tp_per_day` is the TP that comes back by itself: 1 every 10 minutes, 144 a day, used up
before any carat is spent. So 3 careers a day with 1 reroll each need 180 TP and buy 36 of it, 12
carats; without the rerolls they cost nothing.

**Rerolls are counted by the day**, 30 TP each. 12 careers on an ordinary day:

| Rerolls a day | TP needed | Less the free 144 | Carats spent |
|---|---|---|---|
| 0 | 360 | 216 | 72 |
| 5 | 510 | 366 | 122 |
| 12 | 720 | 576 | 192 |

At most one per career counts: the game allows more later, but only the Reroll Pack makes them worth
having, and then they are free. The cap is applied where the number is read, not where it is saved,
like the shop ticket caps below, so 12 careers lowered to 3 and raised again still has its 5 rerolls.

**Two things change on a day of their own** (`career_periods`, entries with no end;
[data-model.md](data-model.md), "Career periods"), for the same 8 careers of 12 races on an ordinary
day:

| From | What changes | Spent | Won | The day |
|---|---|---|---|---|
| today, 8 rerolls | | 112 | 22 | -90 |
| the 3.5th Anniversary's part 2, with the Reroll Pack | no reroll costs anything: 240 - 144 = 96 TP to buy | 32 | 22 | -10 |
| JP 2024-12-19's day, with the Daily Carat Pack too | races pay a step more | 32 | 44 | +12 |

---

## Monthly Shop Tickets (monthly, toggleable — on by default)

Each month the in-game shop lets you buy **4 uma tickets** and **4 support tickets** with a
currency the calculator doesn't track, so when enabled these are credited as pure ticket
income at **no carat cost**. Gated behind `monthly_shop_tickets` (on `GameStats`, `default=True`).
Credited on the **2nd of each month** (`monthly_shop_restock_day`), *not* on the month boundary
Club Rank uses, starting with next month's: this month's restock is never counted
(`shopMonths` in `frontend/src/utils/cumulativeIncome.ts`). Constants:
`monthly_shop_uma_tickets` and `monthly_shop_support_tickets`.

**Setting your own count.** The 4 + 4 above is the DEFAULT purchase
(`CalculationConstants.monthly_shop_uma_tickets` / `_support_tickets`, the sheet's figure). The
shop sells up to **9 of each** (`monthly_shop_uma_tickets_max` / `_support_tickets_max`), and
`shop_uma_tickets_bought` / `shop_support_tickets_bought` (on `GameStats`, so both the account
and an `IncomeProfile` carry them) hold a player's own monthly count, from 0 to that cap.
`NULL` means the default, and the Settings menu stores a count equal to the default as `NULL`
so it keeps following the default if an editor changes it. The server checks only that the
count is not negative; the cap is applied where the count is read, by `shopTicketsPerMonth`
in `frontend/src/utils/cumulativeIncome.ts`, so a count saved before the cap was lowered never
rejects a save. Both are ignored while the toggle is off.

---

## 50-Day Login Bonus (rolling 50-day cycle, always on)

**150 carats** each time the game's recurring 50-day login campaign completes. This is
universal income (like the base daily carats), so there is **no toggle** — it always
applies.

Its schedule is a rolling 50-day cycle **anchored to the day the user opens the
calculator**, counted the same way as the Daily Carat Pack purchase bonus
(`loginAndGiftCounts`; Misc Earnings drips daily instead). The first payout
lands on day 50, then day 100, day 150,
and so on — never on day 0, since the campaign the user is partway through right now is
assumed already reflected in the balance they entered. A banner ending sooner than 50 days
out therefore earns none of it. Anchoring to today rather than to each banner's window
keeps the payout instants absolute, so adding or removing banners never changes the total.

Constants: `fifty_day_login_carats` and `fifty_day_login_cycle_days`.

---

## Annual Gifts — Valentine's Day and White Day (annual, always on)

**500 carats** on **February 14** (Valentine's) and **500 carats** on **March 14** (White
Day, the reciprocal gift a month later). Both are universal income with **no toggle**,
credited in full on the day itself.

Unlike the rolling-cycle incomes above, these are fixed calendar dates: a banner counts the next
one on or after today, plus one more for each full year after it (`loginAndGiftCounts` in
`frontend/src/utils/cumulativeIncome.ts`). Constants: `valentines_carats`, `valentines_month`
(1-indexed, so `2` = February), `valentines_day` and `white_day_carats`, `white_day_month`
(`3` = March), `white_day_day`.

> **Where White Day's 500 comes from.** The source sheet doesn't expose it as a settings
> cell — it buckets both gifts into its "50 Day Login Bonus" column. That column reads 150
> over a 62-day window (one 50-day payout, neither gift date in range) and 2,050 over a
> 366-day window (seven 50-day payouts = 1,050, plus 500 + 500). The sheet's changelog entry
> 4.44 confirms the two gifts are modelled as a pair. Worth re-checking against a primary
> source if the figure is ever disputed.

> Note: the Income tab's *average monthly* figure (`useAverageMonthlyIncome`) averages a
> fixed 5-month forward window, so these only show up there when that window happens to span
> February 14 / March 14. Because the dates are a month apart, a 5-month window usually picks
> up both or neither. The per-banner projection is unaffected and always counts them
> correctly.

---

## Training Pass (monthly)

> **Available from `training_pass_start_date`** (August 15, 2027 by default; the admin holds the live date). No training pass income is projected for any period before this date — neither the paid reward nor the free tier.

Carats and tickets behave differently: the paid carat reward **replaces** the free tier's, while the tickets **stack** on top of it. The SSR shard is a third case again — paid tier only, with no free-tier amount to stack on.

| State | Carats | Uma tickets | Support tickets | SSR shards |
|---|---|---|---|---|
| Training pass active | **+2,200** a month (**1,850 free + 350 paid**) | **4/month** (2 free + 2 paid bonus) | **4/month** (2 free + 2 paid bonus) | **1/month** |
| No training pass | **+500** a month (free tier, all free carats) | **2/month** | **2/month** | none |

The 500-carat figure is the free tier of the Training Pass — it applies to all accounts once the feature launches, regardless of whether the paid pass is active. The same is true of the 2 free-tier tickets of each type. The shard is not: it is a paid-pass perk, so a free-tier account earns none.

**The SSR shard is the only uncap income that is not dated.** Every other shard in the projection comes from an event's reward amounts or a Champions Meeting / League of Heroes payout, all of which land on a specific instant. The pass's shard is monthly, on the same clock as its carats and tickets, so it does not go through the event/race accrual at all — it is added by `cumulativeTrainingPassIncome` and reaches all three places that report shards (the banner rows, the "Income & Resources" tiles, and the Uncap Crystals panel) from that one helper. Constant: `training_pass_paid_ssr_shards`, mirrored by `TRAINING_PASS_PAID_SSR_SHARDS` in `frontend/src/constants/gameConstants.ts`.

**Free/paid carat split.** Like the Daily Carat Pack, part of the paid pass's reward is purchased currency: 350 of the 2,200 land in the **paid** balance (the only one that can buy discounted pulls), the other 1,850 in the free balance. The free tier's 500 is entirely free carats. The split matters wherever only paid carats can pay: discounted pulls and step-ups. Constants: `training_pass_monthly_free_carats` and `training_pass_monthly_paid_carats`; the free tier's 500 is `monthly_base_reward`.

**Payout day.** Carats, tickets and the shard share one count: complete months from today or from the launch, whichever is later (`trainingPassMonths` in `frontend/src/utils/cumulativeIncome.ts`). With an August 15 launch, a banner ending September 14, 2027 has earned nothing from the pass and one ending September 15 has earned one month. Constants: `training_pass_free_uma_tickets`, `training_pass_free_support_tickets`, `training_pass_paid_bonus_uma_tickets`, `training_pass_paid_bonus_support_tickets`.

---

## Club Rank (monthly, 1st of each month)

Paid once per calendar month on the 1st. The projection counts the 1sts after today, up to the banner's end.

| Rank | Monthly income (carats) |
|---|---|
| D+ | 225 |
| C | 450 |
| C+ | 900 |
| B | 1,350 |
| B+ | 1,800 |
| A | 2,250 |
| A+ | 2,700 |
| S | 3,150 |
| S+ | 3,600 |
| SS | 4,500 |

---

## Team Trials Rank (weekly, every Monday)

Paid once per week on Monday. The projection counts the Mondays after this week's, up to the banner's end.

| Rank | Weekly income (carats) |
|---|---|
| Class 1 | 0 |
| Class 2 | 35 |
| Class 3 | 75 |
| Class 4 | 150 |
| Class 5 | 225 |
| Class 5.5 | 262 |
| Class 6 | 375 |

---

## Champions Meeting Rank (per event)

Paid once per Champions Meeting event. The projection adds the part of it paid by the banner's end ("Rewards paid day by day" below). Placements grant both carats and pull tickets; the in-game pull-ticket reward is split evenly between uma and support tickets.

| Placement | Carats | Uma tickets | Support tickets |
|---|---|---|---|
| Champion | 3,300 | 5 | 5 |
| Second | 2,400 | 4 | 4 |
| Group B 1st | 1,800 | 3 | 3 |
| Third | 1,600 | 3 | 3 |
| Open League 1st | 1,500 | 3 | 3 |
| Group B 2nd | 1,250 | 2 | 2 |
| Open League 2nd | 1,250 | 2 | 2 |
| Group B 3rd | 1,000 | 1 | 1 |
| Open League 3rd | 1,000 | 1 | 1 |

These are each rank's OWN amounts (prod, 2026-10-21). From CM 30 on they rise: see "Rewards
that change with the event number" below.

---

## League of Heroes Rank (per event)

Paid once per League of Heroes event. The projection adds the part of it paid by the banner's end ("Rewards paid day by day" below). Ranks grant carats, pull tickets and, on the higher ranks, SR and SSR shards (`sr_shard_amount` / `ssr_shard_amount`, not in the table); the in-game pull-ticket reward is split between uma and support tickets, an odd one going to support.

| Rank | Carats | Uma tickets | Support tickets |
|---|---|---|---|
| Silver 4 | 550 | 0 | 0 |
| Gold 1 | 700 | 0 | 1 |
| Gold 2 | 850 | 1 | 1 |
| Gold 3 | 1,150 | 1 | 2 |
| Gold 4 | 1,450 | 2 | 2 |
| Platinum 1 | 1,950 | 2 | 2 |
| Platinum 2 | 2,450 | 2 | 2 |
| Platinum 3 | 2,950 | 2 | 2 |
| Platinum 4 | 3,450 | 2 | 2 |

These are each rank's OWN amounts (prod, 2026-10-21), which LoH 2-5 pay. LoH 1 paid
Platinum 2-4 less, and LoH 6 on pays more: see the next section.

---

## Rewards that change with the event number

The game has raised CM and LoH payouts twice, keyed to the event's number. A rank's
`rewards` (`ChampionsMeetingRankReward` / `LeagueOfHeroesRankReward`, edited inline on the
rank's admin page) say "from event #N on, this rank pays X carats". An event pays the row
with the largest `from_event_number` at or below its own number, and the rank's own
`income_amount` when no row reaches that low. Carats only: tickets and shards stay per rank,
as in the sheet. The client does the lookup (`raceRewardAmount` in
`frontend/src/utils/incomeLedger.ts`); the server only stores and serves the rows.

A teammate's tables (JP history; the source sheet's ranges agree), entered in the admin after
the release that added the tables:

| LoH | #1 | #2-5 (own) | #6+ |
|---|---|---|---|
| Platinum 4 | 2,450 | 3,450 | 3,900 |
| Platinum 3 | 2,250 | 2,950 | 3,400 |
| Platinum 2 | 2,050 | 2,450 | 2,900 |
| Platinum 1 | 1,950 | 1,950 | 2,400 |
| Gold 4 | 1,450 | 1,450 | 1,900 |
| Gold 3 | 1,150 | 1,150 | 1,600 |
| Gold 2 | 850 | 850 | 1,300 |
| Gold 1 | 700 | 700 | 1,000 |
| Silver 4 | 550 | 550 | 700 |

| CM | #5-29 (own) | #30+ |
|---|---|---|
| Champion | 3,300 | 3,800 |
| Second | 2,400 | 3,000 |
| Third | 1,600 | 2,200 |
| Group B 1st / 2nd / 3rd | 1,800 / 1,250 / 1,000 | 2,400 / 1,850 / 1,500 |
| Open League 1st / 2nd / 3rd | 1,500 / 1,250 / 1,000 | 2,000 / 1,750 / 1,500 |

So the rows to enter are `from 30` for every CM placement, `from 6` for every LoH rank, and
for Platinum 2-4 also `from 1` (the lower LoH 1 amount) and `from 2` (their own amount
again). CM 1-4 paid less too, but they are in the past on global and need no rows. This
replaced `RACE_RANK_CAPS`, the client's old "LoH 1 only ran to Platinum 1" cap: the sheet
itself later raised LoH 1 for ranks above Platinum 1.

---

## Rewards paid day by day

A CM or LoH does not pay its placement reward in one go: an LoH has paid most of it by day 4
of 9, a CM about 20% before its finals (a teammate, 2026-10-05; plan
`race-rewards-daily-plan.md` in the notes repo). So each race ledger row carries `payouts`,
the instants its days pay (`calculatorapi/race_payouts.py`, the one place that knows them):

| Kind | Payouts | When |
|---|---|---|
| CM | 5 | days 1 to 4 at the start of each day (start + N - 1 days, so day 1 pays when the event opens), the finals at the row's `date` |
| LoH | 8 | main-stage days 1 to 6 at the start of each day, second stage 1 at start + 7 days, second stage 2 at the row's `date` |

Every day pays at the reset that OPENS it (a teammate, 2026-10-29), so the last payout, the
row's `date`, is 23:59:59 before the listed end for both kinds (`RACE_REWARD_LEAD_TIME` in
`calculatorapi/ledger.py`; a full 24 hours would date it one second before the reset that pays
it, a banner's closing second, and credit it to a banner that closes before it is paid).
Worked example, CM 22 (11/21 22:00 UTC to 11/27 21:59:59): rounds on 11/21, 11/22, 11/23 and 11/24, nothing on
the gap day, the finals with the tickets and shards on 11/26. Until 2026-10-29 the early
days paid at the END of their day, one day late, and an LoH's last day at its listed end.
An event with no start date pays everything at `date`.

How much each day pays is data: `day_amounts`, a list with one amount per payout, on a rank
(its own amount) and on each "from event #N" row. The admin refuses a list of the wrong
length or one that does not add up to that row's carats. Blank on a rank means everything on
the last day (the behaviour before this existed); blank on a row means the rank's own split,
scaled to the row's total by the client.

A rank's tickets and shards each come on one day (a teammate, 2026-10-22 and 2026-10-29): a
CM's with the finals, an LoH's shards on day 3 and its tickets on day 4. Each race row
carries them as `tickets_at` / `shards_at` (`race_payouts.ITEM_PAYOUT_DAYS`), dated like a
carat day, so each is one of `payouts`. With no start date they fall at `date`.

The client (`raceDayAmounts` / `cumulativeRaceRewards` in `frontend/src/utils/incomeLedger.ts`)
sums the days whose instant falls inside a banner's window, so a banner ending mid-LoH
counts the days already paid. Worked example, LoH #2-5 at Platinum 4 (390, 300, 600, 1000,
500, 500, 100, 60): a banner ending after day 4 gets 390 + 300 + 600 + 1000 = 2,290 of the
3,450, and the other 1,160 go to the next banner.

---

## What a logged Champions Meeting ticket paid

The rank rows above are a TYPICAL day per finish. A player who logs their tickets in CM Runs is
shown what they really earned, from the constants (`models/calculation_constants.py`, "Champions
Meeting ticket carats"), and the client's projection counts it in place of the typical day (the web
repo's `docs/resource-projection-logic.md`, "Logged Champions Meeting results"). **The served ledger
knows none of this.** A teammate's table, carats per ticket by races won:

| League, round | 0 | 1 | 2 | 3 | 4 | 5 | Constant |
|---|---|---|---|---|---|---|---|
| Graded, Round 1 | 10 | 15 | 20 | 30 | 40 | 50 | `cm_carats_graded_round1` |
| Graded, Round 2 Group A | 20 | 30 | 40 | 50 | 75 | 150 | `cm_carats_graded_round2_a` |
| Graded, Round 2 Group B | 15 | 20 | 30 | 40 | 50 | 100 | `cm_carats_graded_round2_b` |
| Open, Round 1 | 5 | 10 | 15 | 20 | 25 | 30 | `cm_carats_open_round1` |
| Open, Round 2 Group A | 15 | 20 | 30 | 40 | 50 | 100 | `cm_carats_open_round2_a` |
| Open, Round 2 Group B | 10 | 15 | 20 | 30 | 40 | 50 | `cm_carats_open_round2_b` |

- A ticket stopped early pays for the wins it has. A skipped ticket pays nothing and costs nothing.
- Three tickets a day are free to use (`cm_free_tickets_a_day`); the fourth one USED costs 30
  carats (`cm_extra_ticket_carats`), whichever number it has.
- A Finals result pays its rank row's last `day_amounts` (at the row's "from #30" amounts from CM
  30 on) and its tickets. The row is found by `finals_league` / `finals_group` / `finals_place`,
  never by its name; the site's Open League rows are Group A.
- **The Open League's Group B Finals have no rank row**, because a row is also a choice in the
  planner's finish picker and needs a typical day nobody has given. They are constants:

| Finish | CM 5-29 | CM 30 on | Uma tickets | Support tickets |
|---|---|---|---|---|
| 1st | 700 | 1,200 | 2 | 1 |
| 2nd | 600 | 1,050 | 2 | 0 |
| 3rd | 500 | 900 | 1 | 0 |

  (`cm_finals_open_b_carats`, `cm_finals_open_b_later_carats`, `cm_finals_open_b_later_from`,
  `cm_finals_open_b_uma_tickets`, `cm_finals_open_b_support_tickets`.)
- CM 1 to 4 paid less. The site has no amounts for them, so it shows none.

## Event Rewards

Event income comes from the event rows (`StoryEvent`, every kind), each paid on the days the
game pays it. The full rule, with its worked table, is in `notes/carat-data-sheet-plan.md`
("The income rule"); the code is `calculatorapi/reward_schedule.py` and `ledger._event_rows`.

An event counts when its `in_income` tick is on and it has a resolved start
(`predictions.resolve_event_dates`, the same dates the Timeline shows). It then pays:

- **Day 1, at the event's start:** `first_day_carats` plus the first share of the rest
  (`carat_amount - first_day_carats`), and every ticket and shard
  (`uma_ticket_amount`, `support_ticket_amount`, `ssr_shard_amount`, `sr_shard_amount`). So does
  every hint book (`hint_book_amount` and its three siblings), which only the planner's Hint Books
  panel and the forecast's Hint Books view read.
- **Days 2 to `payout_days`:** one share each, at the start's time of day on each following
  day (`later_days_at = start_time`), or at each 15:00 UTC daily reset after the start
  (`reset`, the way login gifts pay).
- **Shares are whole numbers that add up exactly:** day k pays
  `round(rest x k / days) - round(rest x (k - 1) / days)`, halves rounded up. 2,160 carats
  over 4 days is 540 a day; 1,000 over 3 is 333, 334, 333. A login gift of 3,300 carats then
  300 a day for nine more days is `carat_amount` 6,000, `first_day_carats` 3,000,
  `payout_days` 10.
- **A Legend Race event pays each race on its own:** that race's carats and shards at that
  race's start (`predictions.legend_race_dates`: race 1 with the event, each later one three
  days on).

The ledger carries one row per event (one per race on a Legend Race event); a multi-day row
lists its instants in `payouts` and the carats of each in `day_carats`. The client
(`eventCaratsInWindow` in `frontend/src/utils/incomeLedger.ts`) counts a payout when
`now <= instant <= the banner's end`, so a banner that ends two days into a four-day story
event is credited the two days already paid, and income stays a function of the banner's
end date alone. Tickets and shards count when the event's start is inside that window.

Until 2026-12-02 event income came from `GameEvent`, one reward bucket per banner window with
a "throughout" carat pool spread by a decay curve. Release 2 of the Carat Data Sheet rework
dropped the model, the curve and its constants (migration `0163_drop_game_events`).

---

## Pull Costs

After recording the forecast for a banner, the projection deducts the pull cost. Carats are
tracked as two separate balances: **free carats** (`current_carat`, which receive nearly all
income) and **paid carats** (`current_paid_carat`, purchased with money — they grow only from
the Daily Carat Pack's 500-carat purchase bonus every 30 days, the paid Training Pass's 350
carats a month and, when they are included in the projection, campaign purchases).
The spend order for a banner's `number_of_pulls`, after subtracting the banner's `free_pulls`,
is:

1. **Matching tickets** *(if `spend_tickets_on_banners` on, default)* — uma tickets for an
   uma banner, support tickets for a support banner. With the toggle off the step is skipped:
   tickets pay for nothing, carry forward untouched as a reserve, and are left out of
   "Max Pulls" and its breakdown.
2. **Discounted paid pulls** *(if `discounted_paid_pulls` on)* — a once-per-day option to
   spend **50 paid carats** instead of 150 for a single pull. Capped at one pull per day of
   the banner's window and by the paid-carat balance (paid-carats only; the discount stops
   the moment they run out). The day cap is the window's **full length**, counted from the
   banner's start date regardless of how many of its days have already elapsed — so the
   allowance doesn't shrink under a user while the banner is live.
3. **Free carats** — 150 per pull.
4. **Full-price paid carats** *(if `full_price_paid_pulls` on, default)* — 150 per pull. When
   this toggle is off, paid carats are held in reserve and never spent at full price.

Free carats are spent before full-price paid carats so more daily discounts stay available
for later banners. Full-price pulls treat free + (enabled) paid carats as one fungible
150-carat pool. Any pulls that still can't be paid for become a negative free-carat balance,
signalling an unaffordable plan (which cascades to later banners). See
`applyPullStrategy` in `frontend/src/utils/bannerHelpers.ts`, which also computes the
banner's "Max Pulls" figure from the same strategy.

Constants: `PULL_COST_CARATS` (150) and `DISCOUNTED_PULL_COST_CARATS` (50) in
`frontend/src/constants/gameConstants.ts`. The three toggles live on `GameStats`, all
`default=True`. A planned row can override them for itself with `tickets_to_use` and
`paid_carat_use` (`rowSpendSettings` in `frontend/src/utils/rowOptions.ts`), limit its daily
paid pulls with `daily_pulls_to_use`, say how many free pulls remain with `free_pulls_left`, and
be estimated for the banner's start or the end of its free pulls instead of its end with `count_to`.

**Daily pulls on banners outside the plan** (`daily_pulls_other_uma_banners`,
`daily_pulls_other_support_banners`, both `default=False`) spend 50 paid carats a day on
every banner of that kind the plan has no counted row on, from today to the plan's
farthest banner, while paid carats last. They never touch a planned row's own pulls. The
rules and a worked example: `frontend/docs/resource-projection-logic.md` ("Daily pulls on
banners outside the plan").

---

## Step-Up Ladder Costs

A **Select Step-Up** row does not spend through the strategy above at all. It buys steps on
a five-step ladder, with **paid carats only** — no tickets, no free pulls, no free carats,
no daily discount:

| Step in round | 1 | 2 | 3 | 4 | 5 | Round |
|---|---|---|---|---|---|---|
| Cost | 500 | 700 | 1,000 | 1,300 | 1,500 | **5,000** |
| Cumulative | 500 | 1,200 | 2,200 | 3,500 | 5,000 | |

Each step is a 10-pull, so a full round is 50 pulls for 5,000 paid carats against 7,500 at
the standard 150-per-pull rate.

The five costs **repeat**, which is why they are five constants rather than a table:

```
cost(n) = floor(n / 5) * 5000 + cumulative[n % 5]
```

Constants live on `CalculationConstants` (editable in admin, served on every request):

| Constant | Default | Meaning |
|---|---|---|
| `step_up_cost_step_1` … `_5` | 500 / 700 / 1000 / 1300 / 1500 | One round of the ladder |
| `step_up_pulls_per_step` | 10 | Each step is a 10-pull |
| `step_up_target_rate` | 0.003 | The ~3% pool rate split across the player's 10 picks |
| `step_up_max_rounds` | 7 | Not read by the engine today |
| `paid_scout_cost` | 1500 | One guaranteed scout, the same price every time |
| `stamp_pull_cost` | 150 | One pull on a Stamp Banner, on a 5-pull and a guaranteed 10-pull alike |
| `stamp_odds` | [45, 35, 15, 3, 2] | The chance of 1 to 5 stamps from one of those, in percent; they add up to 100 |

The ceiling is a step-up's own `banner_count * 5`.

A **guaranteed scout** (`BannerStepUp.kind = scout`) is bought the same way, from paid carats
only, with no ladder: `cost(n) = n * paid_scout_cost`, and the ceiling is `banner_count`.

A **Stamp Banner** (`kind = stamp`) sells pulls: a 5-pull is 750 paid carats and rolls 1 to 5
stamps, every ten stamps unlock a 1,500 carat 10-pull with a guaranteed SSR that rolls stamps
too, and the third of those closes the banner. So 130 pulls are 19,500 carats whichever way they
fall, and the plan is charged all of them, though a banner finished early stops costing. The
ceiling is 170 pulls, 30 rolls of one stamp each. The sheets pay no carats. The odds are the web
app's: `frontend/docs/resource-projection-logic.md` ("Stamp Banners").

### Rate-up rates (odds only, no carats)

An ordinary banner's odds read the rate-up rule's ten constants and `total_rate_2`, also on
`CalculationConstants`. They move no carat total, only the copy-count strip:

| Constant | Default | Meaning |
|---|---|---|
| `rate_up_rate_3` / `rate_up_pool_3` | 0.0075 / 0.03 | ★3 / SSR: each card's rate, and the most they share |
| `rate_up_rate_2` / `rate_up_pool_2` | 0.0225 / 0.03 | ★2 umas |
| `rate_up_rate_1` / `rate_up_pool_1` | 0.0375 / 0.05 | ★1 umas |
| `support_rate_up_rate_2` / `support_rate_up_pool_2` | 0.0225 / 0.03 | SR support cards |
| `support_rate_up_rate_1` / `support_rate_up_pool_1` | 0.0375 / 0.05 | R support cards |
| `total_rate_2` | 0.18 | any ★2 uma or SR card, featured or not: what a ten-pull's last pull shares out |

The rule, its exceptions and where the numbers came from: `data-model.md`, "Rate-up rates".

**Contention worth knowing:** step-ups and discounted pulls draw from the same paid-carat
pool, and walk order (banner start date) decides which drains it first. A step-up planned
earlier in the timeline can leave a later banner unable to fund its discounted pulls.

See `frontend/src/utils/stepUpLadder.ts` and `applyStepUpStrategy` in
`frontend/src/utils/bannerHelpers.ts`.

---

## Campaign purchases (Selectors page)

The third and only non-recurring source of paid carats. A user plans, per anniversary or
other paid campaign, how many discounted carat packs to buy and which selector tickets to
claim; each planned line credits **paid carats** — plus **free** carats when the webstore
bonus applies, see below — and accumulates a USD total.

**Off by default.** Nothing reaches the projection until `include_purchases_in_projection`
is switched on. Until then the Selectors page is pure budgeting and every banner estimate
is byte-identical to what it was before the feature existed.

**Amounts** come from the database, not from constants — see
`AnniversaryEventProduct` in `backend/docs/data-model.md`. Transcribed from the sheet:

| Pack | USD | Carats | Webstore multiplier |
|---|---|---|---|
| 11000 Carat Pack | $140 | 11,000 | 1.2x |
| 7500 Carat Pack | $70 | 7,500 | 1.1x |
| 1500 Carat Pack | $14 | 1,500 | 1.1x |
| Spark Enhancement | $21 | 1,500 | 1.1x |

Each selector product grants one selector ticket. The product rows hold these tiers today:
Free ($0, 0 carats), $10 (700 paid carats, uma only), $21 (1,500) and $70 (5,000, less than
the 7,500 of the $70 carat pack).

**Webstore bonus.** When `webstore_bonus` is on, each pack's carats are multiplied by its
own rate — and the two halves are **different currencies**. The pack's own carats stay
**paid**; the extra the webstore adds on top is granted as **free** carats. So a $140 pack
bought through the webstore adds 11,000 paid and 2,200 free, not 13,200 paid.

That distinction is load-bearing rather than cosmetic: only paid carats fund discounted
pulls and step-ups, so folding the bonus into the paid figure would quietly enlarge the
budget a step-up is allowed to spend. `purchaseCarats()`
(`frontend/src/utils/campaignPurchases.ts`) is the single place the split is computed, read
by both the Selectors page totals and the per-banner projection. It derives the bonus as
`total - paid` so the halves always re-sum to the same rounded total.

**When it lands.** At the product's `opens_at`: the start of the part it goes on sale
with. That is the campaign's main part (`main_start_date`: Part 2 of an anniversary, since
Part 1 is a run-up that sells nothing) unless the product names a later one
(`opens_with_part`; an anniversary's 1500 Carat Pack opens with Part 3, a teammate,
2026-11-12, set by migration `0138`; the 2.5th Anniversary's is the exception). The API resolves the date, falling back to the main
part when the named part isn't linked. That instant is absolute, which is what keeps the banner windows tiling;
counting purchases per-window instead would inflate totals as soon as a user split their
plan across more banners. A campaign with no resolved date (no linked banner parts) is
skipped rather than credited at a made-up fallback.

**Selector tickets are not gacha tickets** and never enter `applyPullStrategy`. They are
tracked as a *bucketed* pool keyed by JP cutoff, because two tickets with different
cutoffs are different resources — see
`frontend/docs/resource-projection-logic.md` and `frontend/src/utils/selectorTickets.ts`.

**Deliberately excluded from `useAverageMonthlyIncome`.** Purchases are one-off events,
not recurring income; averaging them would corrupt the monthly strip. Every other income source
is in both the rows and the strip.
