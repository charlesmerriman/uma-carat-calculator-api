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

RESOURCES
---------
Each of those tables is a RESOURCE of the site's admin API, named by its
model name in lower case ("bannertimeline", "uma"): /site-admin/<resource>.
The same name the frontend's `useAdminTarget("bannertimeline", id)` uses, and
the name Django gives its own admin URLs, so one word means one table
everywhere. Only this app's tables with a Django admin page are resources.
"""

from typing import NamedTuple

from django.apps import apps
from django.contrib import admin


# A Django admin fieldset with this class is its own tab in the site's editor:
# the engine sends it as the layout section's `tab` (engine._form_schema).
# The class does nothing in the Django admin, which keeps drawing the
# fieldset in place. A marker on the fieldset, and not a guess on the site
# from the fields' types: a page's text is a fieldset of text boxes too, and
# it is not "Sources".
SITE_TAB_CLASS = "site-tab"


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
        "BannerTimeline", "BannerUma", "BannerSupport", "BannerStepUp", "GameGacha",
        "ChampionsMeeting", "LeagueOfHeroes", "RaceCourse", "PvpGuide",
        "StoryEvent", "EventKind", "Scenario", "DailyLegendRaceRelease", "AnniversaryEvent",
        "Uma", "SupportCard", "Skill", "CharacterNicknames",
        "ClubRank", "TeamTrialsRank", "ChampionsMeetingRank", "LeagueOfHeroesRank",
        "CalculationConstants", "HintBookStock",
    )),
    Section("site", ("SitePage", "FaqCategory", "ChangelogEntry", "PatreonTier")),
    Section("people", (
        "CustomUser", "SocialAccount", "PatreonSupporter",
        "Plan", "IncomeProfile", "UserPlannedBanner", "UserPlannedPurchase", "UserCampaignNote",
        "UserStepUpSelection", "UserLegendRaceMark", "UserStarPieces",
        "GalleryPost", "GalleryComment", "GalleryReport", "BlockedTerm",
    )),
    Section("history", ("GameDataVersion",), always=True),
)


# ── The panel's pages and the Library's groups (notes/admin-overhaul-plan.md) ──
#
# The 2026-12-01 overhaul redraws the panel as Today, Schedule, Library, People
# and History, and lists the Library's tables by job. SECTIONS above is still
# what a table's permissions hang off, and still what `sections` and `section`
# send, because Admin mode is live and the api deploys before the web: the web
# that is live when this ships reads only those keys. The new shape is sent
# beside them (`pages`, and each resource's `page` and `group`) and the old
# keys come out a release after the web that reads the new ones.

class Page(NamedTuple):
    key: str
    # The SECTIONS whose tables this page holds; a page opens when any does.
    sections: tuple = ()
    always: bool = False


PAGES = (
    Page("today", always=True),
    # The board draws banner windows, Champions Meetings and League of Heroes,
    # all content tables, so it opens with the content section.
    Page("schedule", ("content",)),
    Page("library", ("content", "site")),
    # The Lab (notes/data-lab-plan.md) reads and stages content across tables,
    # so it opens with the content section, like the Schedule board.
    Page("lab", ("content",)),
    Page("people", ("people",)),
    Page("history", always=True),
)

# Which page a section's tables are listed on. "history" holds one table
# (game data versions), drawn on the History page itself.
_PAGE_OF_SECTION = {"content": "library", "site": "library", "people": "people", "history": "history"}


class Group(NamedTuple):
    key: str
    label: str
    model_names: tuple


# The Library's list, by job, in the order it is drawn. Every table on the
# Library page is in exactly one group; a test fails for a new one until it is.
GROUPS = (
    Group("banners", "Banners", (
        "BannerTimeline", "BannerUma", "BannerSupport", "BannerStepUp", "GameGacha",
    )),
    Group("events", "Events", (
        "ChampionsMeeting", "LeagueOfHeroes", "StoryEvent", "Scenario",
        "DailyLegendRaceRelease", "AnniversaryEvent", "EventKind",
    )),
    Group("characters", "Characters", ("Uma", "SupportCard", "Skill", "CharacterNicknames")),
    Group("pvp", "PvP", ("PvpGuide", "RaceCourse")),
    Group("income", "Income", (
        "ClubRank", "TeamTrialsRank", "ChampionsMeetingRank", "LeagueOfHeroesRank", "CalculationConstants",
        "HintBookStock",
    )),
    Group("site", "Site", ("SitePage", "FaqCategory", "ChangelogEntry", "PatreonTier")),
)


def page_of(model):
    """The panel page a resource is listed on, or None."""
    return _PAGE_OF_SECTION.get(section_of(model))


def group_of(model):
    """The Library group a resource belongs to, or None for a table that is
    not on the Library page."""
    name = model.__name__
    for group in GROUPS:
        if name in group.model_names:
            return group.key
    return None


def library_models():
    """Every table on the Library page, in the order its groups list them."""
    return [apps.get_model("calculatorapi", name) for group in GROUPS for name in group.model_names]


def resource_name(model):
    """The resource a model is reached by: its model name, lower case."""
    return model._meta.model_name  # pylint: disable=protected-access


def resource_model(name):
    """The model behind a resource name, or None: this app's tables with a
    Django admin page only."""
    for model in admin.site._registry:  # pylint: disable=protected-access
        meta = model._meta  # pylint: disable=protected-access
        if meta.app_label == "calculatorapi" and meta.model_name == name:
            return model
    return None


def is_resource(model):
    meta = model._meta  # pylint: disable=protected-access
    return meta.app_label == "calculatorapi" and admin.site.is_registered(model)


def section_of(model):
    """The panel page a resource belongs to, or None."""
    name = model.__name__
    for section in SECTIONS:
        if name in section.model_names:
            return section.key
    return None
