"""
Which page of the site's Admin panel each Django admin page belongs to.

The Django admin groups its pages by table (its sidebar, settings.UNFOLD).
The panel groups them by job (notes/admin-mode-plan.md, Design 9):

    today     what changed, what starts soon, what needs a look. Open to
              every site admin: it shows only what they may open anyway.
    content   the schedule, the library of every content table, the rank
              tables and the calculation constants.
    site      the pages, the FAQ, the changelog, the supporter tier names.
    people    accounts, supporters, moderation, players' plans (tier B).
    history   the change trail with Undo, imports, game data versions, and
              links to the Django admin's security pages. Open to every site
              admin: the trail of content is content work (tiers.py).

GET /account sends the keys of the pages an account may open (access.py).
Every app table with a Django admin page is placed in exactly one, and a test
fails for a new admin page until it is.
"""

from typing import NamedTuple

from django.apps import apps


class Section(NamedTuple):
    key: str
    # Model class names in this app. Empty for a page built from no one table.
    model_names: tuple = ()
    # Open to every site admin, whatever their permissions.
    always: bool = False

    def models(self):
        return [apps.get_model("calculatorapi", name) for name in self.model_names]


SECTIONS = (
    Section("today", always=True),
    Section("content", (
        "BannerTimeline", "BannerUma", "BannerSupport", "BannerStepUp",
        "ChampionsMeeting", "LeagueOfHeroes", "RaceCourse", "PvpGuide",
        "GameEvent", "StoryEvent", "Scenario", "DailyLegendRaceRelease", "AnniversaryEvent",
        "Uma", "SupportCard", "Skill",
        "ClubRank", "TeamTrialsRank", "ChampionsMeetingRank", "LeagueOfHeroesRank",
        "CalculationConstants",
    )),
    Section("site", ("SitePage", "FaqCategory", "ChangelogEntry", "PatreonTier")),
    Section("people", (
        "CustomUser", "SocialAccount", "PatreonSupporter",
        "Plan", "IncomeProfile", "UserPlannedBanner", "UserPlannedPurchase", "UserStepUpSelection",
        "GalleryPost", "GalleryComment", "GalleryReport", "BlockedTerm",
    )),
    Section("history", ("GameDataVersion",), always=True),
)
