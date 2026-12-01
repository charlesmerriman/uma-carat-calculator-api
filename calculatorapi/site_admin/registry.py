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
        "GameEvent", "StoryEvent", "EventKind", "Scenario", "DailyLegendRaceRelease", "AnniversaryEvent",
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
