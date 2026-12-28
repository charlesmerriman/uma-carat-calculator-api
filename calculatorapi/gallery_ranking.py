"""
How a gallery is ordered: Hot, Top and New.

POINTS
------
    points = up votes - down votes, from voters who are not blocked

Every vote counts the same (the owner, 2026-10-30). Until then a supporter's
upvote counted 2 to 4 and a post started on its author's weight; both went
with downvotes. A post with no votes is on 0.

Points can be negative. The page never SHOWS less than 0 (the team, 2026-10-26:
views/gallery.py floors the number), but the ranking uses the real points, so
a downvoted post sinks below every post on 0. Nothing is hidden for its score.

EXTRA VOTES FOR A LONG WRITE-UP (notes/long-posts-boost-plan.md)
----------------------------------------------------------------
A post whose author wrote a lot sorts as if it had up to 3 more upvotes
(EXTRA_VOTE_STEPS, the owner's cap, 2026-12-26). They come from the text and
never from who wrote it: `written_words` counts different words, with filler
and copied notes left out (post_text.py). They behave like votes cast the
moment the post went up, so Hot halves them every 3 days like any other. On
the page nothing changes: the count beside the arrows is the real votes.

Each downvote takes away one extra vote as well as its own point, so two
readers are enough to put a wall of filler under every post on 0:

    3 extra, no upvotes    downs      0    1    2    3    4
                           sorted as  3    1    -1   -3   -4

Four real votes beat any amount of text. A guide has no word count, so no
extra votes: nearly every one would earn them all.

HOT
---
    hot = (points + extra votes left) x 0.5 ^ (age in days / HOT_HALF_LIFE_DAYS)

A post's points halve every 3 days. Reddit's hot ranking has the same shape
with a half-life of about 3 hours 45 minutes, which suits thousands of posts an
hour; a CM gallery gets a few a day over a two-to-three-week window, so 3 days
keeps a good post near the top for about a week. A negative post's hot score
is negative too and shrinks toward 0 with age, so an old pile-on slowly fades.

Worked example, day 7 of an event (the ranking test uses these numbers):

    post  posted   ups  downs  points  x age   hot
    A     day 1    12   0      12      0.25    3.00
    B     day 5    4    0      4       0.63    2.52
    C     day 6.5  4    1      3       0.89    2.67
    D     day 7    0    0      0       1.00    0.00
    E     day 2    6    9      -3      0.31    -0.94

    Hot: A C B D E    Top: A B C D E    New: D C B E A

The same day with words written, and a new post G:

    post  posted   ups  downs  words  extra left  hot
    A     day 1    12   0      0      0           3.00
    B     day 5    4    0      0      0           2.52
    C     day 6.5  4    1      120    0 (of 1)    2.67
    D     day 7    0    0      180    2           2.00
    E     day 2    6    9      190    0 (of 2)    -0.94
    G     day 3    2    0      180    2           1.59

    Hot: A C B D G E, where without the words it is A C B G D E. A new team with
    a full write-up is seen on its first day and still doesn't pass real votes.

Age runs from `published_at`, when the post FIRST went up, and New orders by
it too. A re-post keeps its votes (the team, 2026-10-26), so aging it from the
re-post would hand a well-voted post a fresh start every time its team
changed.

Views and comments are not ranked on. Views mostly measure where a post
already sits (everyone sees the top of Hot), so ranking on them is a feedback
loop, and they are the easiest number to inflate. A comment can be criticism.
A vote is the one signal that means "this is good" (or isn't).

SCALE
-----
Points come from ONE query per page of a gallery (with_points), and Hot is
computed in Python: one event's gallery is tens to a few hundred posts. If a
gallery ever holds thousands, note that ordering by points x 0.5^(age/h) is the
same order as sign(points) x (log2|points| + days_since_epoch / h) for
nonzero points, which does not depend on "now" and so could be stored and
indexed.
"""

from django.db.models import Count, Q
from django.utils import timezone

from calculatorapi.models import VoteValue
from calculatorapi.post_text import LONG_POST_WORDS

# (different words written, extra votes). Read when a gallery is sorted, so
# changing a step needs no recount. A team's text box holds about 200.
EXTRA_VOTE_STEPS = ((LONG_POST_WORDS, 1), (175, 2), (400, 3))

HOT_HALF_LIFE_DAYS = 3

SORT_HOT = "hot"
SORT_TOP = "top"
SORT_NEW = "new"
SORTS = (SORT_HOT, SORT_TOP, SORT_NEW)

# Votes that count: from an account that is not blocked. The isnull clause
# matters as much: a post with no votes still joins one all-NULL row, and
# without it that row would be counted.
_COUNTED_VOTE = Q(votes__isnull=False, votes__user__publishing_blocked=False)


def with_points(posts, since=None):
    """Annotate a GalleryPost queryset with `ups` and `downs`, the counted
    votes each way. `points` is their difference, read through points().

    `since` counts only votes cast from then on: Community plans' Top for
    Today, This week and This month (plan_gallery.py). A vote switched later
    keeps the time it was first cast, as its row does."""
    counted = _COUNTED_VOTE & Q(votes__created_at__gte=since) if since is not None else _COUNTED_VOTE
    return posts.annotate(
        ups=Count("votes", filter=counted & Q(votes__value=VoteValue.UP)),
        downs=Count("votes", filter=counted & Q(votes__value=VoteValue.DOWN)),
    )


def points(post):
    """The post's points, which may be negative. Needs a post from with_points()."""
    return post.ups - post.downs


def extra_votes(words):
    """0 to 3 for a post with this many written words. None (not counted) is 0."""
    return max((votes for least, votes in EXTRA_VOTE_STEPS if (words or 0) >= least), default=0)


def rank_points(ups, downs, words):
    """What a post sorts by: its points, plus the extra votes its downvotes
    haven't used up."""
    return ups - downs + max(extra_votes(words) - downs, 0)


def hot_score(post_points, published_at, now):
    """points x 0.5 ^ (age in days / half-life). A post dated in the future
    (clock skew, or demo data) counts as brand new rather than gaining."""
    age_days = max((now - published_at).total_seconds(), 0) / 86400
    return post_points * 0.5 ** (age_days / HOT_HALF_LIFE_DAYS)


def ranked(posts, sort, now=None):
    """The posts of an annotated queryset as a list, in `sort` order.

    Each post gets `points` (the real votes), `rank_points` (what it sorts by) and
    `hot` attributes. Ties go to the newer post,
    then the higher id, so the order is total and a page boundary never
    shuffles between two requests.
    """
    now = now or timezone.now()
    rows = list(with_points(posts))
    for post in rows:
        post.points = points(post)
        post.rank_points = rank_points(post.ups, post.downs, post.written_words)
        post.hot = hot_score(post.rank_points, post.published_at, now)

    def newer(post):
        return (post.published_at, post.id)

    if sort == SORT_NEW:
        return sorted(rows, key=newer, reverse=True)
    if sort == SORT_TOP:
        return sorted(rows, key=lambda post: (post.rank_points, *newer(post)), reverse=True)
    return sorted(rows, key=lambda post: (post.hot, *newer(post)), reverse=True)
