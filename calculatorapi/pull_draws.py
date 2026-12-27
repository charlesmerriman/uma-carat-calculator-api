"""Draws from umadump's gacha history, as a pull record keeps them: pure
functions, no database (notes/pull-history-plan.md, "Typed and from a file
never add up"). The rules on a record are pull_records.py's.

A DRAW is one press of the game's button, kept as a short list because an
account collects thousands:

    [time, count, kind, carats, [cards]]

`time` is a UTC second (epoch), `count` how many cards came out, `kind` an index
into COUNTS, `carats` what it cost (0 for a free one or a ticket) and `cards`
the game ids worth keeping, one entry per copy.

THE SAME DRAW TWICE. On one banner, two draws are the same one when the second
and the number of cards agree. The game's own id for a draw can't say: umadump
writes 0 until the player has opened the Gacha History window, and the real id
in later files. Should one file hold two draws that agree (nothing known does),
both count, and a second import of it still adds neither again.
"""

from collections import Counter, defaultdict

# What a draw's `kind` counts toward, by index. The order is stored: only ever add to the end.
COUNTS = ("full_price_pulls", "daily_pulls", "free_pulls", "ticket_pulls")
TIME, COUNT, KIND, CARATS, CARDS = range(5)


def merge(held, incoming):
    """`held` with what `incoming` adds, oldest first, and how many draws were
    new. Nothing held is ever dropped, so an older or smaller file changes
    nothing. A draw held already takes the file's cards only when those are all
    of its own and more: one the site didn't have yet at the last import."""
    by_moment = defaultdict(list)
    for draw in held:
        by_moment[draw[TIME], draw[COUNT]].append(draw)
    seen = Counter()
    added = 0
    for draw in incoming:
        moment = (draw[TIME], draw[COUNT])
        same, nth = by_moment[moment], seen[moment]
        seen[moment] += 1
        if nth == len(same):
            same.append(draw)
            added += 1
        elif Counter(draw[CARDS]) > Counter(same[nth][CARDS]):
            same[nth] = draw
    return [draw for moment in sorted(by_moment) for draw in by_moment[moment]], added


def tally(draws):
    """What the draws add up to: the four counts by name, and copies by card."""
    counts = dict.fromkeys(COUNTS, 0)
    pulled = Counter()
    for draw in draws:
        counts[COUNTS[draw[KIND]]] += draw[COUNT]
        pulled.update(draw[CARDS])
    return counts, dict(pulled)


def carats(draws):
    """What they cost, as the game charged it: right for a pull at a price of its own too."""
    return sum(draw[CARATS] for draw in draws)
