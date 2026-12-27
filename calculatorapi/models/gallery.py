"""
The gallery: posts other players can see, upvote, comment on, copy and report.

THREE KINDS of post share it: a PvP team (the PvP page's Gallery view), a pull
plan (Community plans, notes/pull-plan-database-plan.md) and a player's own PvP
guide (community guides, notes/community-guides-plan.md). Everything that is
not about the content itself is generic: votes, comments, reports, views and
copies all hang off GalleryPost by a real foreign key, so each kind reuses
them instead of copying them.

Code that draws or reads a post's CONTENT asks its kind first, by name
(`post.is_team`, `post.is_plan`, `post.is_guide`), never by "not a plan": a
plan post has no event, a guide post has an event but no team, and only a
team post has a `team_snapshot`. Code that works on any post (votes,
comments, reports, moderation, erasing an account) never needs to.

WHY ONE GENERIC PARENT
----------------------
The alternatives were a GenericForeignKey per child table, which gives up FK
integrity and cascades (a vote could point at a post that no longer exists),
or a second copy of the vote, comment and report tables per gallery. One
parent with a `kind` keeps every cascade and constraint in the database. The
columns only one kind uses are nullable and tied to that kind by a check
constraint, the same XOR idiom PvpTeam and PvpGuide use for their event.

A POST IS A FROZEN COPY
-----------------------
`team_snapshot` is copied from the player's team when they post, and editing
the team afterwards never changes it. Posting again for the same event
replaces the copy and KEEPS the votes (Henry, 2026-10-26; until then a team
change cleared them, so votes collected on one team couldn't vouch for
another). What stops that being gamed now: the post says "Edited" whenever
`content_updated_at` is later than `published_at`, its comments read "On an
earlier version", and the ranking ages a post from `published_at`, so a
re-post is never a bump (gallery_ranking.py).

A FINALS WIN, IF ITS PLAYER SHOWS IT
------------------------------------
`winning_uma` and `winning_group` are the post's own copy of a Champions
Meeting Finals win, taken from the player's private CM Runs when they ask for
it. Columns beside the snapshot, never a key inside it, so the frozen team
stays equal to itself and nothing that copies or counts teams meets a win.
`run_record` is the same kind of copy for a second choice, the umas' win rates.
gallery_wins.py is the only writer of all three.

THREE LEVELS, FOR A PLAN (notes/pull-plan-database-plan-3.md)
-------------------------------------------------------------
`visibility` says who may read a post: `public` (listed in its gallery, the
default and the only level a team or guide post has), `link` (anyone holding
its address, listed nowhere) or `private` (its author alone: a draft). Since
2026-12-01 a plan's "Share" and "Post" are one action, and the level is the
difference between them (a teammate's design, the owner's answers). Two gates
decide it, in gallery.py: visible_posts() is what a LIST may show (public
only), get_post() is what one ADDRESS may show (private to its author only,
answered like an id that doesn't exist). The old share links on Plan
(`is_shared`) still work and are a separate, frozen path: views/plan_public.py.

PRIVATE, AND OFF THE CACHED ROUTE
---------------------------------
Every model here is user data (content_snapshot.PRIVATE_MODELS) and is listed
in public_payload_cache._IRRELEVANT_MODELS, so a vote or a comment never
rebuilds /calculator-data. What a post shows about its author goes through
public_identity.poster_block and nothing else.
"""

from django.db import models
from django.db.models import Q
from django.utils import timezone

from calculatorapi.public_ids import PUBLIC_ID_LENGTH, generate_public_id
# The same folding the matcher applies, so a stored term and the text it
# is checked against are normalised identically. -> text_folding.py
from calculatorapi.text_folding import normalise

from .champions_meeting import ChampionsMeeting
from .custom_user import CustomUser
from .league_of_heroes import LeagueOfHeroes
from .plan import Plan
from .pvp_community_guide import PvpCommunityGuide
from .pvp_guide import PvpStyle
from .pvp_run import PvpFinalsGroup
from .pvp_team import PvpTeam
from .scenario import Scenario
from .uma import Uma

# The one line of public text a post carries. The team's own name stays
# private: a post never shows it.
GALLERY_CAPTION_MAX_LENGTH = 140
# The longer text only the open post shows: why the
# team is built the way it is, or whatever its author wants to say. Never in
# the feed's rows. About 350 words.
GALLERY_STRATEGY_MAX_LENGTH = 2000
# Feedback on a team, not an essay. Also the most a spammer gets per comment.
GALLERY_COMMENT_MAX_LENGTH = 500
GALLERY_REPORT_NOTE_MAX_LENGTH = 200


class GalleryPostKind(models.TextChoices):
    PVP_TEAM = "pvp_team", "PvP team"
    PLAN = "plan", "Pull plan"
    PVP_GUIDE = "pvp_guide", "PvP guide"


# The kinds that belong to one CM or LoH event.
EVENT_KINDS = (GalleryPostKind.PVP_TEAM, GalleryPostKind.PVP_GUIDE)


class PlanSpending(models.TextChoices):
    """How much a plan's author spends, as they describe it (Henry's list,
    2026-11-20). A label the author picks when posting, never read from their
    purchases: a post never shows what an account holds or buys."""

    F2P = "f2p", "F2P"
    MINNOW = "minnow", "Minnow"
    DOLPHIN = "dolphin", "Dolphin"
    ORCA = "orca", "Orca"
    WHALE = "whale", "Whale"


class PlanSweat(models.TextChoices):
    """How hard the author plays, as they describe it (Henry's list)."""

    CASUAL = "casual", "Casual"
    SEMI_COMP = "semi_comp", "Semi-Comp"
    COMP = "comp", "Comp"
    NO_LIFE = "no_life", "No-Life"


class PlanSticker(models.TextChoices):
    """What a plan post is FOR, as its author says (Henry's three, 2026-12-02;
    notes/plan-post-stickers-plan.md). One at most, and changeable on the post
    without re-posting, because "Advice Wanted" stops being true once the
    advice arrives (plan_gallery.set_sticker).

    "Oshi Player" is a pick, never worked out from the author's favorites: a
    post's labels are what its author says, never read from the account.
    Nothing here is named `guide`, because `post.is_guide` already means a
    community PvP guide post."""

    ADVICE = "advice", "Advice Wanted"
    PLAN_GUIDE = "plan_guide", "Guide"
    OSHI = "oshi", "Oshi Player"


# The running styles a plan can be tagged with, in the order they are stored
# and shown: the guide's own style keys, without runaway and everyone (Henry's
# list), so "front" means the same on a plan as in a guide.
PLAN_STRATEGIES = (PvpStyle.FRONT.value, PvpStyle.PACE.value, PvpStyle.LATE.value, PvpStyle.END.value)


class GalleryPostVisibility(models.TextChoices):
    """Who may read a post (the docstring's "THREE LEVELS"). The labels are
    what the author picks between."""

    PRIVATE = "private", "Only me"
    LINK = "link", "Anyone with the link"
    PUBLIC = "public", "In the Library"


class GalleryHiddenReason(models.TextChoices):
    """Why a post or comment is hidden. Blank while it is visible."""

    # Enough people reported it (gallery_moderation.AUTO_HIDE_REPORTS) and it
    # waits for a moderator. Reversible: "Keep" in the admin restores it.
    REPORTS = "reports", "Hidden by reports, waiting for review"
    # A moderator removed it.
    MODERATOR = "moderator", "Removed by a moderator"


class VoteValue(models.IntegerChoices):
    """A vote on a post or a comment (Henry, 2026-10-26). An integer so a
    score is a Sum; one row per person, so switching is an update."""

    UP = 1, "Up"
    DOWN = -1, "Down"


class GalleryReportReason(models.TextChoices):
    SPAM = "spam", "Spam or advertising"
    HARASSMENT = "harassment", "Harassment or hate"
    SEXUAL_OR_VIOLENT = "sexual_or_violent", "Sexual or violent content"
    PERSONAL_INFO = "personal_info", "Someone's personal information"
    OTHER = "other", "Something else"


class GalleryReportResolution(models.TextChoices):
    KEPT = "kept", "Kept"
    REMOVED = "removed", "Removed"
    # Removed AND its author blocked. Its own value (since 2026-10-21) so an
    # undo knows to lift the block too; older blocks are recorded as REMOVED.
    BLOCKED = "blocked", "Removed, author blocked"


class BlockedTermMatch(models.TextChoices):
    # Whole words only, so a short term does not catch longer innocent words.
    WORD = "word", "Whole word"
    ANYWHERE = "anywhere", "Anywhere, even inside a word"


def _hidden_is_explained():
    """A hidden row says why; a visible one carries no reason."""
    return Q(is_hidden=False, hidden_reason="") | (Q(is_hidden=True) & ~Q(hidden_reason=""))


class GalleryPost(models.Model):
    """One post in a gallery. For a PvP team, a frozen copy of the team."""

    # The post's permanent link: /post/<public_id>. Kept through re-posts, so
    # a link pasted in Discord keeps working when its author updates the team.
    # gallery.generate_unique_post_id() passes one explicitly; the default is
    # the backstop, as on Plan.public_id.
    public_id = models.CharField(
        max_length=PUBLIC_ID_LENGTH,
        default=generate_public_id,
        unique=True,
        editable=False,
    )
    author = models.ForeignKey(
        CustomUser, on_delete=models.CASCADE, related_name="gallery_posts"
    )
    kind = models.CharField(max_length=20, choices=GalleryPostKind.choices)
    caption = models.CharField(
        max_length=GALLERY_CAPTION_MAX_LENGTH, blank=True, default=""
    )
    # Plain text, line breaks kept, never turned into links (the filters
    # refuse links anyway). Only in the full post payload (serialize_posts).
    # Not "notes": that is a PvpTeam's PRIVATE sticky notes, which the API
    # tests forbid anywhere in a gallery payload.
    strategy = models.CharField(
        max_length=GALLERY_STRATEGY_MAX_LENGTH, blank=True, default=""
    )
    # Defaults rather than auto_now_add so the demo data (seed_gallery_demo)
    # can spread posts over past days; every real write sets them explicitly.
    published_at = models.DateTimeField(default=timezone.now)
    # Moves on every re-post. A comment older than this was written about an
    # earlier version of the team.
    content_updated_at = models.DateTimeField(default=timezone.now)

    # Who may read it. `public` for every team and guide post; a plan's author
    # picks (plan_gallery.publish_plan, set_visibility). Default public so the
    # posts from before the levels, and an older client that sends none, stay
    # exactly as they were.
    visibility = models.CharField(
        max_length=10,
        choices=GalleryPostVisibility.choices,
        default=GalleryPostVisibility.PUBLIC,
    )
    # When a PLAN post first joined the Library; null while it has only been a
    # draft or a link. Joining the Library restarts `published_at` only while
    # this is null (plan_gallery._level_fields), so taking a plan off the
    # Library and listing it again is never a bump to the top of New, the same
    # promise a re-post keeps. Team and guide posts never change level and
    # don't read it.
    listed_at = models.DateTimeField(null=True, blank=True)

    is_hidden = models.BooleanField(default=False)
    hidden_reason = models.CharField(
        max_length=20, choices=GalleryHiddenReason.choices, blank=True, default=""
    )
    hidden_at = models.DateTimeField(null=True, blank=True)

    # Engagement counters, bumped with F() + 1 so two requests cannot lose one
    # another's increment. Views are deduplicated in the cache, never by a
    # table of who viewed what (gallery.record_view).
    view_count = models.PositiveIntegerField(default=0)
    copy_count = models.PositiveIntegerField(default=0)

    # How many different words its author wrote, notes copied from an older post
    # left out (post_text.py, gallery.count_written_words). Counted when the post
    # is saved and turned into extra votes when a gallery is sorted, so the steps
    # can change without a recount. Never sent by the API. Null is "not counted":
    # every guide post, and a post from the version before this column.
    written_words = models.PositiveIntegerField(null=True, blank=True)

    # ── PvP team posts ──────────────────────────────────────────────────
    champions_meeting = models.ForeignKey(
        ChampionsMeeting,
        on_delete=models.CASCADE,
        null=True,
        blank=True,
        related_name="gallery_posts",
    )
    league_of_heroes = models.ForeignKey(
        LeagueOfHeroes,
        on_delete=models.CASCADE,
        null=True,
        blank=True,
        related_name="gallery_posts",
    )
    # [{"position", "uma", "style", "cards": [{"slot", "support_card"}]}],
    # positions 0..2. JSON rather than child rows for the PvpTeam.notes
    # reason: always read and written whole, never queried by column. Checked
    # on write by gallery.py (three umas, eighteen cards, no repeated
    # character); an id that later leaves the catalogue is dropped on read.
    # A member also has "is_debuffer": true for a debuffer, and "parents" when
    # the player shows them (gallery_parents.py says exactly what they hold).
    team_snapshot = models.JSONField(default=list, blank=True)
    # A short hash of the three umas and their styles. Part of the preview
    # image's URL, so a re-post that changes an uma gets a new URL and Discord
    # and X fetch the new picture; a re-post that only changes cards keeps it.
    preview_version = models.CharField(max_length=12, blank=True, default="")
    # The team it was copied from, so My team can say which team is posted.
    # Never serialized. SET_NULL: deleting the team leaves the post up.
    source_team = models.ForeignKey(
        PvpTeam,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="gallery_posts",
    )

    # The uma who won the player's Finals, when they chose to show it
    # (gallery_wins.py); empty means no win is shown. The uma and never her
    # spot in the snapshot: an uma who leaves the catalogue is dropped from the
    # row, and a spot could then point at the wrong one. SET_NULL for the same
    # reason: the post stays up, with no win on it.
    winning_uma = models.ForeignKey(
        Uma,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="+",
    )
    # Which Finals she won, blank when the player didn't say. Means nothing
    # while winning_uma is empty. `db_default` for inserts from the app still
    # running during `migrate`.
    winning_group = models.CharField(
        max_length=1, choices=PvpFinalsGroup.choices, blank=True, default="", db_default=""
    )
    # The team's win rates at this event, when they chose to show them:
    # {"races": 20, "umas": [{"uma", "wins"}]} (gallery_wins.run_record), None
    # when they show none. JSON for team_snapshot's reason: always read and
    # written whole. That only a Champions Meeting team has one is the
    # service's job and a test's, since JSON stays out of the constraints below.
    run_record = models.JSONField(null=True, blank=True)

    # ── Pull plan posts ─────────────────────────────────────────────────
    # The plan as it was posted: {"rows": [...]} plus "income", "resources",
    # "purchases" and the rest the author chose to show (plan_gallery.py's
    # docstring). A copy on the post rather than a hidden Plan row, so nothing
    # that lists a person's plans has to learn to skip it. Empty on a team post.
    plan_snapshot = models.JSONField(default=dict, blank=True)
    # What the Pull Plan Library's sidebar filters on. The author's own picks,
    # all optional; blank means "not said", and such a post shows only under
    # "Any" for that filter.
    # `plan_spending` is no longer drawn: a yearly amount replaced it
    # (notes/yearly-spend-plan.md). Kept for tabs from before the change, and so
    # the change can be undone; dropped over the next two releases.
    plan_spending = models.CharField(
        max_length=12, choices=PlanSpending.choices, blank=True, default=""
    )
    plan_sweat = models.CharField(
        max_length=12, choices=PlanSweat.choices, blank=True, default=""
    )
    # What the author says they spend on the game in a year, in whole US dollars:
    # the number they typed, never worked out from their account or purchases.
    # Null is "didn't say"; 0 is a real answer. The top limit is the service's
    # (plan_gallery.SPEND_MAX).
    plan_yearly_spend = models.PositiveIntegerField(null=True, blank=True)
    # PLAN_STRATEGIES keys in their fixed order, joined by commas ("front,end").
    # A plain string rather than JSON or a child table: it is filtered in
    # memory from the remembered feed, never in SQL, and a scalar column can
    # sit in a check constraint the same way on SQLite and PostgreSQL.
    plan_strategies = models.CharField(max_length=24, blank=True, default="")
    # What the post is for (PlanSticker), blank for none. The author may change
    # this and the yearly amount on the post itself, unlike the labels above;
    # neither moves a date, since readers still see the same plan.
    plan_sticker = models.CharField(
        max_length=16, choices=PlanSticker.choices, blank=True, default=""
    )
    # The scenario the plan runs up to, worked out from its last banner when
    # it is posted, never typed. SET_NULL: a scenario taken out of the
    # catalogue leaves the post, with no range.
    plan_range = models.ForeignKey(
        Scenario,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="+",
    )
    # The plan it was posted from, so posting the same plan again updates its
    # post. Never serialized, like source_team: it is the author's own plan.
    # SET_NULL: deleting the plan leaves the post up.
    source_plan = models.ForeignKey(
        Plan,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="gallery_posts",
    )

    # ── PvP guide posts ─────────────────────────────────────────────────
    # The guide as it was posted: the working copy's document, frozen, minus
    # anything private (guide_gallery.snapshot_of). Readers see this, never
    # the working copy. Empty on the other kinds.
    guide_snapshot = models.JSONField(default=dict, blank=True)
    # The working copy it was posted from: posting it again updates this
    # post. Never serialized. SET_NULL for safety only: deleting a working
    # copy is refused while its post is up (guide_gallery.delete_guide).
    source_guide = models.ForeignKey(
        PvpCommunityGuide,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="gallery_posts",
    )

    class Meta:
        ordering = ("-published_at", "-id")
        constraints = [
            # A team or guide post has exactly one event; a plan has none.
            models.CheckConstraint(
                condition=(
                    Q(kind__in=EVENT_KINDS)
                    & (
                        Q(champions_meeting__isnull=False, league_of_heroes__isnull=True)
                        | Q(champions_meeting__isnull=True, league_of_heroes__isnull=False)
                    )
                )
                | (
                    ~Q(kind__in=EVENT_KINDS)
                    & Q(champions_meeting__isnull=True, league_of_heroes__isnull=True)
                ),
                name="gallery_post_event_matches_kind",
            ),
            # One TEAM post per person per event, enforced here and not only
            # in the view, so two quick clicks cannot make two. Guides are
            # not limited this way: a person may post several for one event
            # (the owner, 2026-11-27), capped by guide_gallery.
            models.UniqueConstraint(
                fields=["author", "champions_meeting"],
                condition=Q(champions_meeting__isnull=False, kind=GalleryPostKind.PVP_TEAM),
                name="one_gallery_post_per_author_cm",
            ),
            models.UniqueConstraint(
                fields=["author", "league_of_heroes"],
                condition=Q(league_of_heroes__isnull=False, kind=GalleryPostKind.PVP_TEAM),
                name="one_gallery_post_per_author_loh",
            ),
            # A working copy has at most one post: posting again updates it.
            models.UniqueConstraint(
                fields=["source_guide"],
                condition=Q(source_guide__isnull=False),
                name="one_gallery_post_per_source_guide",
            ),
            # The guide columns belong to guide posts (scalar columns only,
            # for the reason given on the plan constraint below).
            models.CheckConstraint(
                condition=Q(kind=GalleryPostKind.PVP_GUIDE) | Q(source_guide__isnull=True),
                name="gallery_post_guide_matches_kind",
            ),
            # Only a Champions Meeting team shows a win: a League of Heroes
            # final has no race to win. The group is NOT tied to the uma:
            # deleting her from the catalogue empties winning_uma by itself,
            # and a rule about the group left behind would refuse the delete.
            models.CheckConstraint(
                condition=Q(kind=GalleryPostKind.PVP_TEAM, champions_meeting__isnull=False)
                | Q(winning_uma__isnull=True, winning_group=""),
                name="gallery_post_win_matches_kind",
            ),
            models.CheckConstraint(
                condition=_hidden_is_explained(),
                name="gallery_post_hidden_has_reason",
            ),
            # Only a plan has the other two levels. A team or guide post that
            # were "link" would vanish from its event's lists with nothing on
            # the site that could ever list it again.
            models.CheckConstraint(
                condition=Q(kind=GalleryPostKind.PLAN) | Q(visibility=GalleryPostVisibility.PUBLIC),
                name="gallery_post_levels_are_plans",
            ),
            # The plan columns belong to plan posts. Scalar columns only: a
            # JSON comparison inside a constraint behaves differently on
            # SQLite (every test) and PostgreSQL (prod), and a difference like
            # that only shows on deploy (backend-models.md). That a team
            # post's plan_snapshot stays empty is the service's job and a
            # test's.
            models.CheckConstraint(
                condition=Q(kind=GalleryPostKind.PLAN)
                | Q(
                    plan_spending="",
                    plan_sweat="",
                    plan_strategies="",
                    plan_sticker="",
                    plan_yearly_spend__isnull=True,
                    plan_range__isnull=True,
                    source_plan__isnull=True,
                ),
                name="gallery_post_plan_matches_kind",
            ),
            # No one-post-per-plan rule since 2026-11-24 (the owner: "users
            # will now be able to post more than one pull plan", after Henry
            # hit it with a single plan). A plan may have several posts, each
            # a snapshot from when it was posted; PLAN_POST_CAP still limits
            # the person (plan_gallery.publish_plan). Migration 0145 dropped
            # the old `one_gallery_post_per_source_plan` constraint.
        ]

    def __str__(self):
        return f"{self.public_id} by {self.author.username}"

    @property
    def is_team(self):
        """A PvP team post (the PvP page's Gallery)."""
        return self.kind == GalleryPostKind.PVP_TEAM

    @property
    def is_plan(self):
        """A pull plan post (the Pull Plan Library)."""
        return self.kind == GalleryPostKind.PLAN

    @property
    def is_guide(self):
        """A player's own PvP guide (community guides)."""
        return self.kind == GalleryPostKind.PVP_GUIDE

    @property
    def event(self):
        return self.champions_meeting or self.league_of_heroes

    @property
    def event_kind(self):
        """"cm" or "loh", the tag the PvP URLs use. None for other kinds."""
        if self.champions_meeting_id:
            return "cm"
        if self.league_of_heroes_id:
            return "loh"
        return None


class GalleryVote(models.Model):
    """One account's vote on one post, up or down.

    Every vote counts the same (the owner, 2026-10-30: supporters' votes no
    longer count extra). Rows from before downvotes existed are all UP.
    """

    post = models.ForeignKey(GalleryPost, on_delete=models.CASCADE, related_name="votes")
    user = models.ForeignKey(
        CustomUser, on_delete=models.CASCADE, related_name="gallery_votes"
    )
    value = models.SmallIntegerField(choices=VoteValue.choices, default=VoteValue.UP)
    created_at = models.DateTimeField(default=timezone.now)

    class Meta:
        constraints = [
            models.UniqueConstraint(fields=["post", "user"], name="one_gallery_vote_per_user"),
            models.CheckConstraint(condition=Q(value__in=VoteValue.values), name="gallery_vote_up_or_down"),
        ]

    def __str__(self):
        return f"{self.user.username} on {self.post.public_id}"


class GallerySave(models.Model):
    """One account keeping one post to find again (a tester's ask,
    notes/saved-posts-plan.md): any kind, a link-only plan included.

    PRIVATE TO THE SAVER, harder than a vote. Nobody else ever learns of a
    save, the post's author included: no count on the post, nothing on a
    profile card, a moderation card or Rankings, and no page in the Django
    admin (staff have no use for it, where a vote's inline spots a pile-on).

    The saver's list reads gallery.readable_posts(), so a post that turned
    private, was hidden or whose author was blocked drops out of it without a
    word, and its row stays: the post comes back by itself if it is restored.
    CASCADE both ways: a post taken down takes its saves, and so does a
    deleted account (gallery.erase_users deletes them too, because the purge
    keeps the account row).
    """

    post = models.ForeignKey(GalleryPost, on_delete=models.CASCADE, related_name="saves")
    user = models.ForeignKey(CustomUser, on_delete=models.CASCADE, related_name="gallery_saves")
    created_at = models.DateTimeField(default=timezone.now)

    class Meta:
        constraints = [
            models.UniqueConstraint(fields=["post", "user"], name="one_gallery_save_per_user"),
        ]
        # The saver's list reads newest first.
        indexes = [models.Index(fields=["user", "-created_at"], name="gallery_save_user_newest")]

    def __str__(self):
        return f"{self.user.username} saved {self.post.public_id}"


class GalleryComment(models.Model):
    """A comment on a post, or a reply to one. One level of replies: a reply
    to a reply is attached to its top comment by gallery.add_comment, so
    `parent.parent` is always None.

    TWO KINDS OF PARENT (owner, 2026-10-22: guide-comments-plan.md, option A).
    A comment hangs off a gallery post OR off a PvP guide, never both (a check
    constraint), and a guide comment names the guide's SECTION it was left in:
    blank for the whole guide (the side column), else a running style. The
    official guide is not a player's post, so it gets no host post of its own;
    instead every path that reads a comment's parent asks the comment
    (`link_path`, `where`), and reports, moderation cards, blocked terms,
    throttles and erase_users work unchanged.
    """

    post = models.ForeignKey(
        GalleryPost, on_delete=models.CASCADE, related_name="comments", null=True, blank=True
    )
    guide = models.ForeignKey(
        "calculatorapi.PvpGuide", on_delete=models.CASCADE, related_name="comments", null=True, blank=True
    )
    # A guide comment's section: "" for the whole guide, else a running style
    # ("front", "pace"...). Always "" on a post's comment.
    section = models.CharField(max_length=20, blank=True, default="")
    # SET_NULL, not CASCADE: when an account goes, a comment others replied
    # to stays as "[deleted]" so the thread keeps its shape (gallery.erase_user).
    author = models.ForeignKey(
        CustomUser,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="gallery_comments",
    )
    parent = models.ForeignKey(
        "self",
        on_delete=models.CASCADE,
        null=True,
        blank=True,
        related_name="replies",
    )
    # Blank only once deleted. A CharField rather than a TextField so the
    # length limit is a real column limit on PostgreSQL too.
    body = models.CharField(max_length=GALLERY_COMMENT_MAX_LENGTH, blank=True)
    created_at = models.DateTimeField(default=timezone.now)
    edited_at = models.DateTimeField(null=True, blank=True)

    is_hidden = models.BooleanField(default=False)
    hidden_reason = models.CharField(
        max_length=20, choices=GalleryHiddenReason.choices, blank=True, default=""
    )
    hidden_at = models.DateTimeField(null=True, blank=True)
    # Deleted by its author, or its author's account was deleted, while it has
    # replies: the body is blanked and it shows "[deleted]". A comment with no
    # replies is removed outright instead.
    is_deleted = models.BooleanField(default=False)

    class Meta:
        ordering = ("created_at", "id")
        constraints = [
            models.CheckConstraint(
                condition=_hidden_is_explained(),
                name="gallery_comment_hidden_has_reason",
            ),
            models.CheckConstraint(
                condition=(
                    Q(post__isnull=False, guide__isnull=True, section="")
                    | Q(post__isnull=True, guide__isnull=False)
                ),
                name="gallery_comment_one_parent",
            ),
        ]
        indexes = [models.Index(fields=["guide", "section", "created_at"], name="guide_comment_thread")]

    def __str__(self):
        who = self.author.username if self.author else "[deleted]"
        return f"{who} on {self.where()}"

    def where(self):
        """What the comment is on, for staff: "post abc123" or "the CM 21
        guide, Front"."""
        if self.post_id:
            return f"post {self.post.public_id}"
        guide = self.guide
        event = guide.champions_meeting or guide.league_of_heroes
        section = self.section.capitalize() if self.section else "Overview"
        return f"the {event} guide, {section}"

    def link_path(self):
        """The site path that shows the comment's thread: a post's share link,
        or the guide's page at its section."""
        if self.post_id:
            return f"/post/{self.post.public_id}"
        guide = self.guide
        kind = "cm" if guide.champions_meeting_id else "loh"
        event_id = guide.champions_meeting_id or guide.league_of_heroes_id
        style = f"&style={self.section}" if self.section else ""
        return f"/app/pvp?event={kind}-{event_id}{style}"


class GalleryCommentVote(models.Model):
    """One account's thumbs-up or thumbs-down on one comment (Henry, board
    2026-10-20 for the thumbs-up, 2026-10-26 for the thumbs-down).

    Never on your own comment (gallery.vote_comment). The score is public;
    who voted is never sent anywhere, not even to the comment's author.
    """

    comment = models.ForeignKey(GalleryComment, on_delete=models.CASCADE, related_name="votes")
    user = models.ForeignKey(CustomUser, on_delete=models.CASCADE, related_name="gallery_comment_votes")
    value = models.SmallIntegerField(choices=VoteValue.choices, default=VoteValue.UP)
    created_at = models.DateTimeField(default=timezone.now)

    class Meta:
        constraints = [
            models.UniqueConstraint(fields=["comment", "user"], name="one_comment_vote_per_user"),
            models.CheckConstraint(condition=Q(value__in=VoteValue.values), name="comment_vote_up_or_down"),
        ]

    def __str__(self):
        return f"{self.user.username} on comment {self.comment_id}"


class GalleryReport(models.Model):
    """Somebody flagging a post or a comment for a moderator.

    Exactly one of `post` / `comment` is set. The reporter is shown to staff in
    the admin and, while the report is open, to moderators on the item's card in
    Discord's private #calc-mod-queue (display name and handle only;
    moderation_cards.py). Never to the person reported, never in public. Cleared
    rather than deleted with their account, so the moderation record survives.
    """

    reporter = models.ForeignKey(
        CustomUser,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="gallery_reports",
    )
    post = models.ForeignKey(
        GalleryPost,
        on_delete=models.CASCADE,
        null=True,
        blank=True,
        related_name="reports",
    )
    comment = models.ForeignKey(
        GalleryComment,
        on_delete=models.CASCADE,
        null=True,
        blank=True,
        related_name="reports",
    )
    reason = models.CharField(max_length=20, choices=GalleryReportReason.choices)
    note = models.CharField(
        max_length=GALLERY_REPORT_NOTE_MAX_LENGTH, blank=True, default=""
    )
    created_at = models.DateTimeField(default=timezone.now)
    resolved_at = models.DateTimeField(null=True, blank=True)
    resolved_by = models.ForeignKey(
        CustomUser,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="+",
    )
    # Who decided, when it was a moderator clicking a card's button in Discord:
    # their Discord username and user id, "name (id)". A Discord moderator has
    # no account here and never gets one (linking is not sign-in), so
    # `resolved_by` stays empty for those decisions and this says who it was.
    # Blank for every decision made in the admin.
    resolved_by_discord = models.CharField(max_length=100, blank=True, default="")
    resolution = models.CharField(
        max_length=10, choices=GalleryReportResolution.choices, blank=True, default=""
    )

    class Meta:
        ordering = ("-created_at", "-id")
        constraints = [
            models.CheckConstraint(
                condition=(
                    Q(post__isnull=False, comment__isnull=True)
                    | Q(post__isnull=True, comment__isnull=False)
                ),
                name="gallery_report_one_target",
            ),
            # One report per person per item. Partial on the reporter too, so
            # reports left by deleted accounts (reporter cleared) never collide.
            models.UniqueConstraint(
                fields=["reporter", "post"],
                condition=Q(post__isnull=False, reporter__isnull=False),
                name="one_gallery_report_per_user_post",
            ),
            models.UniqueConstraint(
                fields=["reporter", "comment"],
                condition=Q(comment__isnull=False, reporter__isnull=False),
                name="one_gallery_report_per_user_comment",
            ),
        ]

    def __str__(self):
        target = f"post {self.post.public_id}" if self.post_id else f"comment {self.comment_id}"
        return f"{self.get_reason_display()} on {target}"

    @property
    def is_open(self):
        return self.resolved_at is None


class BlockedTerm(models.Model):
    """A word or phrase the gallery refuses in captions, comments and
    display names (gallery_moderation.check_text). Edited by staff in the
    admin. Stored lowercased; matching normalises the text the same way."""

    term = models.CharField(max_length=60, unique=True)
    match = models.CharField(
        max_length=10, choices=BlockedTermMatch.choices, default=BlockedTermMatch.WORD
    )
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ("term",)
        verbose_name = "blocked term"
        verbose_name_plural = "blocked terms"

    def __str__(self):
        return self.term

    def save(self, *args, **kwargs):
        self.term = normalise(self.term).strip()
        super().save(*args, **kwargs)
