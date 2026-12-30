"""
Creates (or refreshes) the "Content editors" permission group.

Members of this group can add/change/delete/view all game content — banners,
umas, support cards, events, Champions Meetings, League of Heroes events, and
the rank/income tables — but see nothing else in the admin: user accounts,
saved plans, tokens, and auth models stay invisible (the admin hides models a
user has no permissions for).

Idempotent: safe to run repeatedly. `permissions.set(...)` replaces the
group's permission list wholesale, so rerunning after adding a model here
converges to exactly the intended set.

Usage:
    python manage.py create_content_editor_group

Run once locally and once in production (DigitalOcean API component's
Console tab) before assigning the group to the client's account.
"""

from django.contrib.auth.models import Group, Permission
from django.contrib.contenttypes.models import ContentType
from django.core.management.base import BaseCommand

from calculatorapi.models import (
    RaceCourse,
    Uma, SupportCard, Skill, CharacterNicknames,
    BannerTimeline, BannerUma, BannerSupport, BannerStepUp, PaidGameBanner,
    UmasOnUmaBanner, SupportsOnSupportBanner, GameGacha, HintBookStock,
    StoryEvent, StoryEventCard, EventKind, LegendRaceEntry,
    ChampionsMeeting,
    LeagueOfHeroes,
    PvpGuide, PvpStatConfig, PvpUmaRecommendation, PvpSkillRecommendation,
    PvpStyleNote, PvpDeck, PvpDeckSlot, PvpTeamComp,
    ChangelogEntry, ChangelogChange,
    ClubRank, TeamTrialsRank, ChampionsMeetingRank, LeagueOfHeroesRank,
    ChampionsMeetingRankReward, LeagueOfHeroesRankReward,
    AnniversaryEvent, AnniversaryEventBanner, AnniversaryEventProduct,
    Scenario,
    DailyLegendRaceRelease, DailyLegendRaceUma,
    PatreonTier, PatreonSupporter,
    SitePage, FaqCategory, FaqItem,
)

GROUP_NAME = "Content editors"

# Everything a content editor manages. The join models and the PvP guide's
# children are edited via inlines, but inline saves still require permissions
# on those models themselves.
CONTENT_MODELS = [
    Uma, SupportCard, Skill,
    # The names search finds a character by (models/character_nicknames.py).
    CharacterNicknames,
    BannerTimeline, BannerUma, BannerSupport, BannerStepUp, PaidGameBanner,
    UmasOnUmaBanner, SupportsOnSupportBanner,
    # The game's own banner list (which site banner each one is).
    GameGacha,
    # The hint books outside events: to look at only, the deploy owns them.
    HintBookStock,
    # Events on the Timeline, their free rewards, the kinds of event and a
    # Legend Race event's races. The first two were left off this list when
    # they were added (v2.21), so until 2026-12 only a superuser could edit
    # them; the rows are content like every other entry here.
    StoryEvent, StoryEventCard, EventKind, LegendRaceEntry,
    # The course map's records: an editor imports them and links the events
    # to them (both buttons are on the Race courses page).
    RaceCourse,
    ChampionsMeeting,
    LeagueOfHeroes,
    PvpGuide, PvpStatConfig, PvpUmaRecommendation, PvpSkillRecommendation,
    PvpStyleNote, PvpDeck, PvpDeckSlot, PvpTeamComp,
    ChangelogEntry, ChangelogChange,
    ClubRank, TeamTrialsRank, ChampionsMeetingRank, LeagueOfHeroesRank,
    # What a CM / LoH rank pays from a later event on, edited through an
    # inline on the rank's page (which needs permissions on the row to save).
    ChampionsMeetingRankReward, LeagueOfHeroesRankReward,
    # Campaigns are content: an editor sets up an anniversary's packs and
    # selectors. UserPlannedPurchase is deliberately absent — it's user data.
    AnniversaryEvent, AnniversaryEventBanner, AnniversaryEventProduct,
    # A scenario is content too: an editor names it, points it at its launch
    # banner, and adds the art whenever the art exists.
    Scenario,
    # Daily legend race batches and their umas (edited through an inline, which
    # still needs permissions on the junction to save).
    DailyLegendRaceRelease, DailyLegendRaceUma,
    # The Patreon thank-you list. Included because deciding who is thanked, and
    # by what name, is exactly the editorial judgement this group exists for —
    # and the sidebar links it ungated, like the Changelog. Note that `add`
    # permission also unlocks the CSV import page, which is intended: the
    # importer cannot publish a name, so the consent decision stays a separate
    # tick either way.
    PatreonTier, PatreonSupporter,
    # The About page, the carat income guide and the FAQ. Pages are change-only
    # in the admin whatever the permissions say (SitePageAdmin refuses add and
    # delete); FAQ questions and categories are fully editable.
    SitePage, FaqCategory, FaqItem,
]


class Command(BaseCommand):
    help = f'Create or refresh the "{GROUP_NAME}" group with content permissions.'

    def handle(self, *args, **options):
        group, created = Group.objects.get_or_create(name=GROUP_NAME)

        # Look permissions up through ContentType — permission primary keys
        # differ between databases, so they must never be hardcoded.
        # for_concrete_models=False: a proxy model has permissions of its own,
        # under its own content type, and the default would map it to the
        # concrete model's, so editors could not open its page. No proxy is in
        # the list today (the PvP skills proxy was folded into the guide page
        # in 2026-10), but the flag costs nothing and the next one works.
        content_types = ContentType.objects.get_for_models(
            *CONTENT_MODELS, for_concrete_models=False
        ).values()
        permissions = Permission.objects.filter(content_type__in=content_types)

        group.permissions.set(permissions)

        verb = "Created" if created else "Updated"
        self.stdout.write(self.style.SUCCESS(
            f'{verb} group "{GROUP_NAME}" with {permissions.count()} permissions '
            f"across {len(CONTENT_MODELS)} models."
        ))
