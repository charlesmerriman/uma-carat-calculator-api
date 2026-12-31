"""
Which tables a content snapshot may carry, and where one may be loaded.

A content snapshot copies production's admin-authored content DOWN to a local
development database (`manage.py pull_prod_content`). Data only ever moves in
that direction: the old seeding script was deleted because `loaddata` upserts
by primary key, and one run against production would overwrite live admin
edits with a stale file. Two rules here keep that from coming back:

1. `CONTENT_MODELS` is an include list. A snapshot holds these tables and
   nothing else, so a new table holding accounts, tokens or anything about a
   person stays out of every snapshot until someone deliberately lists it.
   An exclude list would fail the other way: forget to update it and the new
   table leaks. `tests/test_content_snapshot.py` fails when a model is in
   neither list, so the decision cannot be skipped.
2. `require_local_database()` is called before anything is fetched or written.
   It refuses every database that is not SQLite, and production is PostgreSQL.
"""

from django.apps import apps
from django.core.management.base import CommandError
from django.db import connection

# Content: authored in the admin (or imported from game files) and the same
# for every visitor. Model class names, all in the `calculatorapi` app.
CONTENT_MODELS = (
    # Rank tables and constants
    "ClubRank",
    "TeamTrialsRank",
    "ChampionsMeetingRank",
    "LeagueOfHeroesRank",
    "ChampionsMeetingRankReward",
    "LeagueOfHeroesRankReward",
    "CalculationConstants",
    # The hint books no event pays (shops, Training Pass, transfers).
    "HintBookStock",
    # Characters, cards and skills
    "Uma",
    "SupportCard",
    "Skill",
    "SkillAlias",
    # Search-only names for a character, typed by the team (never shown).
    "CharacterNicknames",
    "SkillEvolutionCondition",
    "Spark",
    "UmaSkill",
    "SupportCardSkill",
    # The timeline and everything hanging off it
    "BannerTimeline",
    "BannerUma",
    "BannerSupport",
    "BannerStepUp",
    # Each paid banner's own picture, name and cards.
    "PaidGameBanner",
    "UmasOnUmaBanner",
    "SupportsOnSupportBanner",
    # The game's own banner list, tied to the two above.
    "GameGacha",
    # Before the events, which point at it (models/race_course.py).
    "RaceCourse",
    "ChampionsMeeting",
    "LeagueOfHeroes",
    # The PvP guide and its children (models/pvp_guide.py)
    "PvpGuide",
    "PvpStatConfig",
    "PvpUmaRecommendation",
    "PvpSkillRecommendation",
    "PvpStyleNote",
    "PvpDeck",
    "PvpDeckSlot",
    "PvpTeamComp",
    # After the cards and banners they point at. An event names its kind by
    # slug, not by key, so the kinds can come in either order; before, for
    # reading's sake.
    "EventKind",
    "StoryEvent",
    "StoryEventCard",
    "LegendRaceEntry",
    "Scenario",
    "DailyLegendRaceRelease",
    "DailyLegendRaceUma",
    "AnniversaryEvent",
    "AnniversaryEventBanner",
    "AnniversaryEventProduct",
    # Pages, FAQ and patch notes
    "SitePage",
    "FaqCategory",
    "FaqItem",
    "ChangelogEntry",
    "ChangelogChange",
    # Tier NAMES only. The supporters themselves are private, below.
    "PatreonTier",
)

# Private: about a person, an account, a credential, site traffic or the
# analytics built from them. Never leaves production. Listed so the test can
# tell "decided" from "forgotten".
PRIVATE_MODELS = (
    "CustomUser",
    "SocialAccount",
    "IncomeProfile",
    "Plan",
    "UserPlannedBanner",
    "UserPlannedPurchase",
    # What a player wrote about a campaign.
    "UserCampaignNote",
    "UserStepUpSelection",
    # The umas a player wants to farm (the Legend Races page).
    "UserLegendRaceMark",
    # How many Star Pieces they have for each, and what they are saving for.
    "UserStarPieces",
    "UserOshi",
    "PvpTeam",
    "PvpTeamMember",
    "PvpTeamCard",
    "PvpTeamParent",
    # A player's logged CM / LoH results (the CM Runs view).
    "PvpRun",
    "PvpRunRunner",
    "PvpRunRace",
    "PvpRunRacePlace",
    # The Rankings page's start-of-week copy of each payload, for rank movement.
    "RankingsSnapshot",
    # A player's veterans (the Collection page).
    "TrainedUma",
    "TrainedUmaSkill",
    # A player's Team Trials lineups (the Team Trials planner).
    "TeamTrialsLineup",
    "TeamTrialsSlot",
    "TeamTrialsWeek",
    "TeamTrialsMatch",
    "TeamTrialsMatchRunner",
    "TeamTrialsPlannedRunner",
    "TeamTrialsPlannedCard",
    "TeamTrialsPlannedParent",
    # What the player owns (the Collection page's Umas and Support cards).
    "OwnedUma",
    "OwnedSupportCard",
    # What the player pulled on each banner (the Collection page's Pulls).
    "PullRecord",
    # A guide's saves name who saved them. The guide itself is content.
    "PvpGuideRevision",
    # So does a changelog entry an editor reworded.
    "PvpGuideChangelogEntry",
    # A player's own guide, as they are writing it (community-guides-plan.md).
    # The site's guides are content; a player's are that player's data.
    "PvpCommunityGuide",
    # The gallery: posts, votes, comments and reports are people's own
    # activity. Blocked terms are moderation config, not content: a local
    # database starts with an empty list rather than a copy of prod's.
    "GalleryPost",
    "GalleryVote",
    # Which posts a person saved: theirs alone, never shown to anyone else.
    "GallerySave",
    "GalleryCommentVote",
    "GalleryComment",
    "GalleryReport",
    "BlockedTerm",
    # Who was told about which comment (the bell).
    "Notification",
    "PatreonSupporter",
    "PatreonCredentials",
    "DailyVisit",
    "MonthlyVisit",
    "VisitorHash",
    "LandingPageVisit",
    "ReferrerVisit",
    # Aggregates only, but production's usage figures are not local content.
    "AnalyticsSnapshot",
    # Which Discord message the site sent for what. Routing for production's
    # Discord; a local database copying it would believe it had already posted.
    "DiscordMessage",
    # The team board's order (Discord thread ids): production's board only.
    "TeamQueueEntry",
    # Which game data version production has marked live: ops state, not content.
    "GameDataVersion",
    # The admins' change trail (site_admin/trail.py): who changed what, when.
    "AdminChange",
    # Admin mode's "Mark as fine" (site_admin/attention.py): who dismissed what.
    "AttentionDismissal",
    # The Lab's shared scripts (site_admin/lab_scripts.py): who saved what. The
    # editors' tooling, not site content.
    "LabScript",
)


def content_models():
    """The content model classes, in the order listed above."""
    return [apps.get_model("calculatorapi", name) for name in CONTENT_MODELS]


def content_labels():
    """`calculatorapi.Uma`-style labels, the form `dumpdata` takes."""
    return [f"calculatorapi.{name}" for name in CONTENT_MODELS]


def require_local_database():
    """Raise unless the default database is a local SQLite file.

    Checked on the live connection rather than on `DATABASE_URL`, so it holds
    however the settings came to point where they point.
    """
    if connection.vendor != "sqlite":
        raise CommandError(
            f"Refusing to run: the default database is {connection.vendor}, not SQLite. "
            "A content snapshot is only ever loaded into a local development database."
        )
