"""A PvP guide's changelog (pvp_guide_changelog.py): which entry a save belongs to,
who each entry is for, what a reader is sent, and the editors' panel. The sentences
themselves are test_pvp_guide_changes.py's."""
# pylint: disable=too-many-instance-attributes

import datetime
import json
from types import SimpleNamespace
from unittest.mock import patch

from django.db import IntegrityError, connection, transaction
from django.db.models import QuerySet
from django.test import override_settings
from django.test.utils import CaptureQueriesContext
from django.urls import reverse
from rest_framework.test import APIClient

from calculatorapi import (
    public_payload_cache,
    pvp_guide_cache,
    pvp_guide_changelog,
    pvp_guide_document,
    pvp_guide_revisions,
)
from calculatorapi.models import (
    PvpDeck,
    PvpDeckSlot,
    PvpGuide,
    PvpGuideChangelogEntry,
    PvpGuideRevision,
    PvpGuideRevisionSource,
    PvpSkillRecommendation,
    PvpStyleNote,
    PvpUmaRecommendation,
    SupportCard,
    Uma,
)
from calculatorapi.pvp_guide_changes import lines
from calculatorapi.tests.base import CalculatorTestCase, PLAIN_TEST_STORAGES
from calculatorapi.tests.factories import auth_client, make_champions_meeting, make_user
from calculatorapi.tests.test_pvp_guide_editor import doc_url, editor_client, put_body
from calculatorapi.tests.test_pvp_guides import form_data, make_skill, url

NOTE = "calculatorapi.pvp_guide_changelog"


@override_settings(STORAGES=PLAIN_TEST_STORAGES)
class ChangelogTestCase(CalculatorTestCase):
    """One guide, saved the way an editor saves it, on a clock the test sets.

    Plain file storage: CI's default storage is a bucket it has no name for,
    which cannot build the umas' picture URLs."""

    maxDiff = None
    visibility = "public"

    def setUp(self):
        self.client, self.editor = editor_client()
        self.shakur = Uma.objects.create(name="Air Shakur", image="umas/shakur.png")
        self.taiki = Uma.objects.create(name="Taiki Shuttle", image="umas/taiki.png")
        self.curve = make_skill("Professor of Curvature", 200331)
        self.groundwork = make_skill("Groundwork", 200011)
        self.creek = SupportCard.objects.create(name="Super Creek", card_type="stamina", rarity=3)
        self.cafe = SupportCard.objects.create(name="Manhattan Cafe", card_type="stamina", rarity=3)

        self.cm = make_champions_meeting(name="Aquarius Cup", cm_number=10)
        self.path = url("cm", self.cm.pk)
        self.guide = PvpGuide.objects.create(
            champions_meeting=self.cm, visibility=self.visibility, meta_analysis="Go early.",
        )
        PvpUmaRecommendation.objects.create(guide=self.guide, style="late", uma=self.shakur, stars=3)
        PvpUmaRecommendation.objects.create(guide=self.guide, style="pace", uma=self.taiki, stars=2)
        PvpStyleNote.objects.create(guide=self.guide, style="front", body="Led from the gate.")
        for order, (skill, tier) in enumerate(((self.curve, 2), (self.groundwork, 1))):
            PvpSkillRecommendation.objects.create(
                guide=self.guide, style="front", category="speed", skill=skill, tier=tier, order=order,
            )
        deck = PvpDeck.objects.create(guide=self.guide, style="front", label="Standard")
        PvpDeckSlot.objects.create(deck=deck, slot=1, support_card=self.creek)

        # The clock record() reads, and nothing else (a patched timezone.now
        # would move sign-in tokens and auto_now columns too).
        self.time = None
        clock = patch.object(pvp_guide_revisions, "timezone", SimpleNamespace(now=lambda: self.time))
        clock.start()
        self.addCleanup(clock.stop)
        # The guide's last save, long before the test's first.
        self.at("10:00")
        pvp_guide_revisions.record(self.guide, None, PvpGuideRevisionSource.COPY)

    def at(self, clock, day=3):
        hour, minute = clock.split(":")
        self.time = datetime.datetime(2026, 12, day, int(hour), int(minute), tzinfo=datetime.UTC)

    def document(self):
        return self.client.get(doc_url(self.guide)).json()

    def save(self, edit=None, client=None, **fields):
        """One save of the editor: `edit` changes the document it loaded."""
        document = self.document()
        if edit:
            edit(document)
        document.update(fields)
        res = (client or self.client).put(doc_url(self.guide), put_body(document), format="json")
        self.assertEqual(res.status_code, 200, res.content)
        return res

    def visible_to(self, visibility):
        res = self.client.patch(f"/pvp-guides/{self.guide.pk}", {"visibility": visibility}, format="json")
        self.assertEqual(res.status_code, 200, res.content)

    # The edits the tests make.

    def tier(self, skill, tier):
        def edit(document):
            next(row for row in document["skill_recommendations"] if row["skill"] == skill.pk)["tier"] = tier
        return edit

    def stars(self, uma, stars):
        def edit(document):
            next(row for row in document["uma_recommendations"] if row["uma"] == uma.pk)["stars"] = stars
        return edit

    @staticmethod
    def without(section, field, row_id):
        def edit(document):
            document[section] = [row for row in document[section] if row[field] != row_id]
        return edit

    # What came of it.

    def entries(self, *audiences):
        """[(audience, lines)] newest first, as an editor would be told them."""
        rows = PvpGuideChangelogEntry.objects.filter(guide=self.guide)
        if audiences:
            rows = rows.filter(audience__in=audiences)
        return [(row.audience, lines(row.changes, row.edits, preview=True)) for row in rows]

    def told(self, client=None):
        """The lines a reader (a guest, by default) is sent, entry by entry."""
        res = (client or APIClient()).get(self.path)
        self.assertEqual(res.status_code, 200)
        return [entry["lines"] for entry in res.json()["changelog"]]


RAISED = "Raised [[Professor of Curvature]] from Tier 2 to Tier 1 on Front."
LOWERED = "Lowered [[Groundwork]] from Tier 1 to Tier 3 on Front."
SHAKUR_GONE = "Removed ((Air Shakur)) from Late."
SWAPPED = "Changed Super Creek (Stamina) to Manhattan Cafe (Stamina) on the Front Standard."


class WorkedExampleTests(ChangelogTestCase):
    """The plan's worked example, save by save."""

    def card(self, card):
        def edit(document):
            slots = [{"slot": 1, "order": 0, "support_card": card.pk, "note": ""}] if card else []
            document["decks"][0]["slots"] = slots
        return edit

    def drag(self, document):
        document["skill_recommendations"].reverse()

    def run_the_evening(self):
        """Yields after each save with what one entry should then say."""
        def step(clock, edit, *expected, **fields):
            self.at(clock)
            self.save(edit, **fields)
            return clock, list(expected)

        yield step("14:02", self.tier(self.curve, 1), RAISED)
        yield step("14:05", self.tier(self.groundwork, 3), RAISED, LOWERED)
        yield step("14:06", self.tier(self.groundwork, 1), RAISED)
        yield step("14:11", self.card(None), RAISED, "Removed Super Creek (Stamina) from the Front Standard.")
        yield step("14:12", self.card(self.cafe), RAISED, SWAPPED)
        yield step("14:20", self.drag, RAISED, SWAPPED)
        yield step("14:31", self.without("uma_recommendations", "uma", self.shakur.pk), SHAKUR_GONE, RAISED, SWAPPED)
        analysis = "Updated the meta analysis."
        for minute in range(40, 71, 3):
            clock = f"{14 + minute // 60}:{minute % 60:02d}"
            yield step(clock, None, SHAKUR_GONE, RAISED, SWAPPED, analysis, meta_analysis=f"Rewritten, draft {minute}.")

        def typo(document):
            document["style_notes"][0]["body"] = "Lead from the gate."
        yield step("15:12", typo, SHAKUR_GONE, RAISED, SWAPPED, analysis, "Updated the Front advice.")

    def test_the_worked_example_save_by_save(self):
        expected = []
        for clock, expected in self.run_the_evening():
            with self.subTest(clock=clock):
                self.assertEqual(self.entries(), [("public", expected)])
                self.assertEqual(self.told(), [expected])

        # Another editor, more than an hour later: a second entry.
        self.at("16:40")
        other, _ = editor_client("other")
        self.save(self.stars(self.taiki, 3), client=other)
        body = APIClient().get(self.path).json()
        self.assertEqual(body["changelog"], [
            {"changed_at": "2026-12-03T16:40:00Z", "lines": ["Raised ((Taiki Shuttle)) from 2 to 3 stars on Pace."]},
            {"changed_at": "2026-12-03T15:12:00Z", "lines": expected},
        ])
        # She is no longer in the guide, and still draws as a chip in its log.
        self.assertEqual(body["uma_mentions"]["air shakur"]["id"], self.shakur.pk)
        self.assertEqual(body["skill_mentions"]["professor of curvature"]["id"], self.curve.pk)

    def test_a_change_undone_later_that_day(self):
        list(self.run_the_evening())
        back = {"style": "late", "uma": self.shakur.pk, "stars": 3, "role": "", "note": ""}
        self.at("15:20")
        self.save(lambda document: document["uma_recommendations"].append(back))
        self.assertNotIn(SHAKUR_GONE, self.told()[0])
        self.save(self.without("uma_recommendations", "uma", self.shakur.pk))
        self.at("15:20", day=5)
        self.save(lambda document: document["uma_recommendations"].append(back))
        self.assertEqual(self.told()[0], ["Added ((Air Shakur)) to Late with 3 stars."])
        self.assertIn(SHAKUR_GONE, self.told()[1])


class SittingTests(ChangelogTestCase):

    def test_an_hour_without_a_save_ends_it(self):
        self.at("14:00")
        self.save(self.tier(self.curve, 1))
        self.at("14:59")
        self.save(self.tier(self.groundwork, 3))
        self.assertEqual(self.told(), [[RAISED, LOWERED]])
        self.at("15:59")
        self.save(self.stars(self.taiki, 3))
        self.assertEqual(len(self.told()), 2)

    def test_a_save_that_makes_no_line_keeps_it_going(self):
        self.at("14:00")
        self.save(self.tier(self.curve, 1))
        self.at("14:50")
        self.save(admin_comments="Ask about the pace deck")
        self.at("15:40")
        self.save(self.tier(self.curve, 2))
        self.assertEqual(self.told(), [])
        # And makes no entry of its own.
        self.at("20:00")
        self.save(admin_comments="Asked")
        self.assertFalse(PvpGuideChangelogEntry.objects.exists())

    def test_a_day_ends_it_however_close_the_saves(self):
        self.at("00:00")
        self.save(self.tier(self.curve, 1))
        for minutes in range(50, 24 * 60, 50):
            self.at(f"{minutes // 60}:{minutes % 60}")
            self.save(meta_analysis=f"Draft {minutes}")
        self.assertEqual(len(self.told()), 1)
        self.at("00:00", day=4)
        self.save(self.stars(self.taiki, 3))
        self.assertEqual(self.told(), [
            ["Raised ((Taiki Shuttle)) from 2 to 3 stars on Pace."], [RAISED, "Updated the meta analysis."],
        ])

    def test_two_editors_in_one_sitting_make_one_entry(self):
        other, _ = editor_client("other")
        self.at("14:00")
        self.save(self.tier(self.curve, 1))
        self.at("14:30")
        self.save(self.tier(self.groundwork, 3), client=other)
        self.assertEqual(self.told(), [[RAISED, LOWERED]])

    def test_changes_that_cancel_out_leave_nothing(self):
        self.at("14:00")
        self.save(self.tier(self.curve, 1))
        self.at("14:05")
        self.save(self.tier(self.curve, 2))
        self.assertEqual(self.told(), [])
        # The sitting is still going: the same change is one line again.
        self.at("14:10")
        self.save(self.tier(self.curve, 1))
        self.assertEqual(self.entries(), [("public", [RAISED])])
        self.save(self.tier(self.curve, 2))
        self.at("18:00")
        self.save(admin_comments="x")
        self.assertFalse(PvpGuideChangelogEntry.objects.exists())

    def test_only_the_open_entry_keeps_its_before(self):
        for hour in ("12:00", "14:00", "16:00"):
            self.at(hour)
            self.save(meta_analysis=hour)
        emptied = [entry.baseline is None for entry in PvpGuideChangelogEntry.objects.all()]
        self.assertEqual(emptied, [False, True, True])

    def test_an_open_entry_is_the_only_one_of_its_kind(self):
        self.at("14:00")
        self.save(self.tier(self.curve, 1))
        entry = PvpGuideChangelogEntry.objects.get()
        entry.pk = None
        with self.assertRaises(IntegrityError), transaction.atomic():
            entry.save(force_insert=True)

    def test_a_guide_s_first_save_has_nothing_to_compare_with(self):
        PvpGuideRevision.objects.all().delete()
        self.at("14:00")
        self.save(self.tier(self.curve, 1))
        self.assertEqual(self.entries(), [])
        self.save(self.tier(self.groundwork, 3))
        self.assertEqual(self.told(), [[LOWERED]])

    def test_a_save_on_the_admin_page_counts(self):
        admin = make_user(username="admin", is_staff=True)
        admin.is_superuser = True
        admin.save()
        client = self.client_class()
        client.force_login(admin)
        change_url = reverse("admin:calculatorapi_pvpguide_change", args=(self.guide.pk,))
        data = form_data(client.get(change_url))
        data["style_ranking"] = "Pace > Front"
        self.at("14:00")
        self.assertEqual(client.post(change_url, data).status_code, 302)
        self.assertEqual(self.told(), [["Set the style ranking to Pace > Front."]])


class AudienceTests(ChangelogTestCase):
    """Which edits count: each row of the plan's table."""

    def build(self, on):
        """The construction sign up or down."""
        self.save(under_construction=on)

    def test_going_under_construction_holds_the_open_entry(self):
        self.at("14:00")
        self.save(self.tier(self.curve, 1))
        self.at("14:30")
        self.build(True)
        self.assertEqual(self.entries(), [("held", [RAISED])])
        self.assertEqual(self.told(), [])
        self.assertEqual(self.told(self.client), [])

    def test_a_rebuild_reads_as_one_entry_from_the_held_before(self):
        self.at("14:00")
        self.save(self.tier(self.curve, 1))
        self.at("14:30")
        self.build(True)
        # Three internal sittings, the second undoing the first.
        self.at("15:00")
        self.save(self.tier(self.groundwork, 3))
        self.at("18:00", day=4)
        self.save(self.tier(self.groundwork, 1))
        self.at("18:00", day=5)
        self.save(self.without("uma_recommendations", "uma", self.shakur.pk))
        self.assertEqual(self.told(), [])
        # The sign comes down, in a save that also changes something.
        self.at("18:20", day=5)
        self.save(self.stars(self.taiki, 3), under_construction=False)

        taiki = "Raised ((Taiki Shuttle)) from 2 to 3 stars on Pace."
        self.assertEqual(APIClient().get(self.path).json()["changelog"], [
            {"changed_at": "2026-12-05T18:20:00Z", "lines": [taiki, SHAKUR_GONE, RAISED]},
        ])
        self.assertEqual(self.entries("internal"), [
            ("internal", [taiki, SHAKUR_GONE]),
            ("internal", ["Raised [[Groundwork]] from Tier 3 to Tier 1 on Front."]),
            ("internal", [LOWERED]),
        ])
        # Every sitting is over: nothing is left to compare with.
        self.assertFalse(PvpGuideChangelogEntry.objects.filter(baseline__isnull=False).exists())
        # A save ten minutes later is a new entry, never a half internal one.
        self.at("18:30", day=5)
        self.save(self.tier(self.curve, 2))
        self.assertEqual(self.told()[0], ["Lowered [[Professor of Curvature]] from Tier 1 to Tier 2 on Front."])
        self.assertEqual(len(self.told()), 2)
        self.assertEqual(len(self.entries("internal")), 3)

    def test_going_private_with_no_open_entry_holds_a_new_one(self):
        self.at("12:00")
        self.save(self.tier(self.curve, 1))
        self.at("14:00")
        self.visible_to("private")
        # The noon entry is over and stays; the new one has no line of its own.
        self.assertEqual(self.entries(), [("held", []), ("public", [RAISED])])
        self.at("14:10")
        self.save(self.tier(self.groundwork, 3))
        self.at("16:00")
        self.visible_to("supporters")
        self.assertEqual(self.entries("public"), [("public", [LOWERED]), ("public", [RAISED])])

    def test_closing_and_opening_a_guide_with_no_change_between_says_nothing(self):
        self.at("14:00")
        self.visible_to("private")
        self.at("14:01")
        self.visible_to("public")
        self.assertFalse(PvpGuideChangelogEntry.objects.exists())

    def test_supporters_to_public_is_no_crossing(self):
        self.visible_to("supporters")
        self.at("14:00")
        self.save(self.tier(self.curve, 1))
        self.at("14:10")
        self.visible_to("public")
        self.at("14:20")
        self.save(self.tier(self.groundwork, 3))
        self.assertEqual(self.told(), [[RAISED, LOWERED]])

    def test_every_audience_stays_inside_the_server(self):
        """Held and internal entries are in no answer a reader, or an editor,
        gets with the guide, cached or not."""
        self.at("14:00")
        self.save(self.without("uma_recommendations", "uma", self.shakur.pk))  # this one is held
        self.at("14:10")
        self.build(True)
        self.at("14:20")
        saved = self.save(self.without("skill_recommendations", "skill", self.groundwork.pk))  # internal
        self.assertEqual([audience for audience, _ in self.entries()], ["internal", "held"])

        def body(client, path):
            res = client.get(path)
            self.assertEqual(res.status_code, 200)
            return res.content

        # Each with a word it does hold, so an empty or packed body can't pass.
        reader, preview = APIClient(), f"/guide/cm-{self.cm.pk}"
        answers = {
            "the editor's save": (json.dumps(saved.json()["guide"]).encode(), b"Taiki Shuttle"),
            "a guest": (body(reader, self.path), b"Taiki Shuttle"),
            "a guest, cached": (body(reader, self.path), b"Taiki Shuttle"),
            "an editor": (body(self.client, self.path), b"Taiki Shuttle"),
            "an editor, cached": (body(self.client, self.path), b"Taiki Shuttle"),
            "the link preview": (body(reader, preview), b"Aquarius Cup"),
            "/calculator-data": (body(reader, "/calculator-data"), b"Aquarius Cup"),
            "/calculator-data, an editor": (body(self.client, "/calculator-data"), b"Aquarius Cup"),
        }
        for who, (content, there) in answers.items():
            with self.subTest(who=who):
                self.assertIn(there, content)
                for word in (b"Air Shakur", b"Groundwork", b"Removed", b"internal", b"held"):
                    self.assertNotIn(word, content)
        # Even handed to the reader's side by mistake, the loader never has them.
        self.assertEqual(list(pvp_guide_changelog.public_entries(self.guide)), [])


class NewGuideTests(ChangelogTestCase):
    """A guide nobody but staff could read yet."""

    visibility = "private"

    def test_its_first_version_is_no_news_to_a_reader(self):
        self.at("14:00")
        self.save(self.tier(self.curve, 1))
        self.at("14:10")
        self.visible_to("supporters")
        self.assertEqual(self.entries(), [("internal", [RAISED])])
        self.at("14:20")
        self.visible_to("public")
        self.assertEqual(self.told(), [])
        self.save(self.tier(self.groundwork, 3))
        self.assertEqual(self.told(), [[LOWERED]])

    def test_published_by_mistake_counts_as_its_first_version(self):
        """Taking it back makes no entry, but the guide was readable, so the
        next time it opens is compared with what was out."""
        self.at("14:00")
        self.visible_to("public")
        self.at("14:01")
        self.visible_to("private")
        self.assertEqual(self.entries(), [("held", [])])
        self.at("14:00", day=9)
        self.save(self.tier(self.curve, 1))
        self.at("14:30", day=9)
        self.visible_to("public")
        self.assertEqual(self.told(), [[RAISED]])

    def test_published_with_the_sign_up_is_still_unfinished(self):
        self.save(under_construction=True)
        self.visible_to("public")
        self.at("14:00")
        self.save(self.tier(self.curve, 1))
        self.assertEqual(self.entries(), [("internal", [RAISED])])
        self.save(under_construction=False)
        self.assertEqual(self.told(), [])

    def test_a_document_from_before_the_three_visibilities(self):
        """The last save of a guide nobody has touched since says is_published."""
        PvpGuide.objects.filter(pk=self.guide.pk).update(visibility="public")
        revision = PvpGuideRevision.objects.get()
        for old_field in ("visibility", "under_construction", "tools_public"):
            del revision.document[old_field]
        revision.document["is_published"] = True
        revision.save()
        self.at("14:00")
        self.save(self.tier(self.curve, 1))
        self.assertEqual(self.entries(), [("public", [RAISED])])


class FailureTests(ChangelogTestCase):
    """The changelog never costs an editor their save."""

    def assert_saved_without_it(self):
        self.at("14:00")
        with self.assertLogs("calculatorapi.pvp_guide_revisions", "ERROR"):
            self.save(self.tier(self.curve, 1))
        self.assertEqual(self.document()["skill_recommendations"][0]["tier"], 1)
        self.assertEqual(PvpGuideRevision.objects.first().document["skill_recommendations"][0]["tier"], 1)
        self.assertEqual(self.told(), [])

    def test_a_comparison_that_raises(self):
        with patch(f"{NOTE}.diff", side_effect=ValueError("boom")):
            self.assert_saved_without_it()

    def test_a_query_that_fails_after_a_write(self):
        """A real database error: without the savepoint it would take the
        whole transaction, the guide's rows included, with it."""
        def broken(guide, _before, after, now):
            entry = {"guide": guide, "audience": "public", "baseline": {}, "changes": [],
                     "opened_at": now, "changed_at": now}
            PvpGuideChangelogEntry.objects.create(**entry)
            PvpGuideChangelogEntry.objects.create(**{**entry, "baseline": after})
        with patch(f"{NOTE}.note", broken):
            self.assert_saved_without_it()
        self.assertFalse(PvpGuideChangelogEntry.objects.exists())

    def test_an_entry_that_cannot_be_read_costs_neither_the_save_nor_the_page(self):
        self.at("14:00")
        self.save(self.tier(self.curve, 1))
        PvpGuideChangelogEntry.objects.update(changes=[{"key": "x"}], baseline=None)
        self.at("18:00")
        with self.assertLogs(NOTE, "ERROR"):
            self.assertEqual(self.save(admin_comments="x").json()["guide"]["changelog"], [])
        with self.assertLogs(NOTE, "ERROR"):
            self.assertEqual(self.told(), [])


class TouchedLineTests(ChangelogTestCase):
    """What an editor did to a line, when the sitting is worked out again.
    `edits` is written by hand here; EditorPanelTests go through the route."""

    def setUp(self):
        super().setUp()
        self.key = f"skill:front:speed:{self.curve.pk}"
        self.at("14:00")
        self.save(self.tier(self.curve, 1))

    def touch(self, **edits):
        PvpGuideChangelogEntry.objects.update(edits=edits)

    def edits(self):
        return PvpGuideChangelogEntry.objects.get().edits

    def test_a_reworded_line_that_changes_further_is_automatic_again(self):
        self.touch(**{self.key: {"text": "Curvature is a must.", "at": "2026-12-03"}})
        self.at("14:05")
        self.save(self.stars(self.taiki, 3))
        self.assertIn("Curvature is a must.", self.told()[0])
        self.at("14:10")
        self.save(self.tier(self.curve, 0))
        self.assertIn("Raised [[Professor of Curvature]] from Tier 2 to Tier 0 on Front.", self.told()[0])
        self.assertEqual(self.edits(), {})

    def test_a_deleted_line_stays_deleted_until_it_is_gone(self):
        self.touch(**{self.key: {"hidden": True, "text": "Old words."}})
        self.at("14:05")
        self.save(self.tier(self.curve, 0))
        self.assertEqual(self.told(), [])
        self.assertEqual(self.edits(), {self.key: {"hidden": True}})
        self.at("14:10")
        self.save(self.tier(self.curve, 2))
        self.assertEqual(self.edits(), {})

    def test_a_rename_in_the_catalogue_is_no_new_fact(self):
        self.touch(**{self.key: {"text": "Curvature is a must."}})
        self.curve.name = "Curvature Professor"
        self.curve.save()
        self.at("14:05")
        self.save(admin_comments="x")
        self.assertEqual(self.told(), [["Curvature is a must."]])

    def test_a_rolled_up_line_keeps_its_wording_until_a_line_under_it_changes(self):
        skills = [make_skill(f"Skill {n}", 201001 + 10 * n) for n in range(8)]
        rows = [{"style": "front", "category": "speed", "tier": 1, "skill": skill.pk, "note": ""} for skill in skills]
        self.at("14:05")
        self.save(lambda document: document["skill_recommendations"].extend(rows))
        self.assertEqual(self.told(), [["Changed 9 skills on Front."]])
        self.touch(**{"many:skill:front": {"text": "Reworked the Front skills."}})
        self.at("14:10")
        self.save(lambda document: document["skill_recommendations"].reverse())
        self.assertEqual(self.told(), [["Reworked the Front skills."]])
        self.at("14:15")
        self.save(self.tier(skills[0], 2))
        self.assertEqual(self.told(), [["Changed 9 skills on Front."]])

    def test_a_deleted_entry_is_not_sent(self):
        PvpGuideChangelogEntry.objects.update(is_hidden=True)
        self.at("14:05")
        self.save(admin_comments="x")
        self.assertEqual(self.told(), [])


class ReaderTests(ChangelogTestCase):

    def test_a_skill_only_out_in_japan_waits_for_global(self):
        later = make_skill("", 200999, translated_name="Not Out Yet", availability="jp")
        row = {"style": "front", "category": "speed", "tier": 1, "skill": later.pk, "note": ""}
        self.at("14:00")
        self.save(lambda document: document["skill_recommendations"].append(row))
        line = "Added [[Not Out Yet]] to Front in Tier 1."
        tester = make_user("tester")
        tester.early_access = True
        tester.save()
        previewer, _ = auth_client(tester)

        self.assertEqual(self.told(previewer), [[line]])
        # Its only line hidden, the entry isn't sent at all; nor the name.
        self.assertEqual(self.told(), [])
        self.assertNotIn(b"Not Out Yet", APIClient().get(self.path).content)
        # A reworded one is no way round it.
        PvpGuideChangelogEntry.objects.update(
            edits={f"skill:front:new:{later.pk}": {"text": "Not Out Yet is here."}},
        )
        self.at("14:05")
        self.save(admin_comments="x")
        self.assertEqual(self.told(previewer), [["Not Out Yet is here."]])
        self.assertNotIn(b"Not Out Yet", APIClient().get(self.path).content)

        later.name, later.availability = "Out Now", "global"
        later.save()
        PvpGuideChangelogEntry.objects.update(edits={})
        self.assertEqual(self.told(), [["Added [[Out Now]] to Front in Tier 1."]])

    def test_a_refused_reader_gets_the_answer_they_always_did(self):
        self.at("14:00")
        self.save(self.tier(self.curve, 1))
        for visibility, status, body in (
            ("supporters", 403, b'{"error":"This guide is for supporters for now.","supporters_only":true}'),
            ("private", 404, b'{"error":"Guide not found"}'),
        ):
            with self.subTest(visibility=visibility):
                self.visible_to(visibility)
                res = APIClient().get(self.path)
                self.assertEqual((res.status_code, res.content), (status, body))

    def make_entries(self, count):
        PvpGuideChangelogEntry.objects.all().delete()
        document = pvp_guide_document.serialize(pvp_guide_revisions.fresh(self.guide))
        for number in range(count):
            uma = Uma.objects.create(name=f"Uma {number}")
            self.at("12:00", day=1)
            moment = self.time + datetime.timedelta(hours=2 * number)
            after = {**document, "uma_recommendations": [
                *document["uma_recommendations"],
                {"style": "end", "uma": uma.pk, "stars": 3, "role": "", "note": ""},
            ]}
            pvp_guide_changelog.note(self.guide, document, after, moment)

    def queries(self):
        """What a reader's miss costs: the save drops the cached body."""
        self.save(admin_comments=str(PvpGuide.objects.get(pk=self.guide.pk).version))
        with CaptureQueriesContext(connection) as captured:
            self.told()
        return len(captured)

    def test_a_read_costs_the_same_with_one_entry_as_with_thirty(self):
        self.at("14:00", day=20)
        none = self.queries()
        self.make_entries(1)
        self.at("14:00", day=20)
        one = self.queries()
        self.make_entries(30)
        self.at("14:00", day=20)
        self.assertEqual(self.queries(), one)
        self.assertEqual(len(self.told()), 30)
        # The umas its lines name, and the mentions of them.
        self.assertEqual(one - none, 2)

    def test_the_last_forty_go_out(self):
        self.make_entries(45)
        told = self.told()
        self.assertEqual(len(told), 40)
        self.assertEqual(told[0], ["Added ((Uma 44)) to End with 3 stars."])

    def test_an_autosave_keeps_the_public_payload(self):
        APIClient().get("/calculator-data")
        with patch.object(public_payload_cache, "invalidate") as dropped:
            self.at("14:00")
            self.save(self.tier(self.curve, 1))
        dropped.assert_not_called()
        self.assertEqual(self.entries(), [("public", [RAISED])])


class PanelTestCase(ChangelogTestCase):
    """One public entry of two lines, and the editors' two routes."""

    def setUp(self):
        super().setUp()
        self.list_url = f"/pvp-guides/{self.guide.pk}/changelog"
        self.curve_key = f"skill:front:speed:{self.curve.pk}"
        self.at("14:00")
        self.save(self.tier(self.curve, 1))
        self.at("14:05")
        self.save(self.tier(self.groundwork, 3))

    def panel(self):
        res = self.client.get(self.list_url)
        self.assertEqual(res.status_code, 200, res.content)
        return res.json()["entries"]

    def change(self, status=200, client=None, entry=None, **asked):
        """One PATCH, of the newest entry unless told otherwise."""
        entry = entry or PvpGuideChangelogEntry.objects.filter(guide=self.guide).first().pk
        res = (client or self.client).patch(f"{self.list_url}/{entry}", asked, format="json")
        self.assertEqual(res.status_code, status, res.content)
        return res.json()

    def many_skills(self, count, **fields):
        """Adds `count` new skills to Front in one save."""
        skills = [make_skill(f"Skill {n}", 201001 + 10 * n) for n in range(count)]
        if fields:
            skills.append(make_skill("", 200999, **fields))
        rows = [{"style": "front", "category": "speed", "tier": 1, "skill": skill.pk, "note": ""} for skill in skills]
        self.save(lambda document: document["skill_recommendations"].extend(rows))
        return skills


class EditorPanelTests(PanelTestCase):

    def test_the_list(self):
        self.save(under_construction=True)
        self.at("17:00")
        self.save(self.stars(self.taiki, 3))
        self.save(under_construction=False)
        # The held entry was let go; the internal one stays for editors.
        public, internal = sorted(self.panel(), key=lambda entry: entry["audience"], reverse=True)
        stars = "Raised ((Taiki Shuttle)) from 2 to 3 stars on Pace."
        self.assertEqual(internal, {
            "id": internal["id"], "changed_at": "2026-12-03T17:00:00Z", "audience": "internal", "is_hidden": False,
            "lines": [{
                "key": f"uma:pace:{self.taiki.pk}", "text": stars, "automatic": stars, "hidden": False,
            }],
        })
        self.assertEqual(public["audience"], "public")
        self.assertEqual([line["text"] for line in public["lines"]], [stars, RAISED, LOWERED])

    def test_a_held_entry_is_out_of_reach(self):
        self.save(under_construction=True)
        self.assertEqual(self.entries(), [("held", [RAISED, LOWERED])])
        self.assertEqual(self.panel(), [])
        self.change(404, is_hidden=True)
        self.assertFalse(PvpGuideChangelogEntry.objects.get().is_hidden)

    def test_an_entry_that_came_to_nothing_is_left_out(self):
        self.save(lambda document: (self.tier(self.curve, 2)(document), self.tier(self.groundwork, 1)(document)))
        self.assertEqual(PvpGuideChangelogEntry.objects.count(), 1)
        self.assertEqual(self.panel(), [])

    def test_the_newest_hundred_for_the_same_queries(self):
        def queries():
            with CaptureQueriesContext(connection) as captured:
                self.panel()
            return len(captured)

        one = queries()
        document = pvp_guide_document.serialize(pvp_guide_revisions.fresh(self.guide))
        for number in range(101):
            moment = self.time + datetime.timedelta(hours=2 * (number + 1))
            after = {**document, "uma_recommendations": [], "meta_analysis": f"Draft {number}"}
            pvp_guide_changelog.note(self.guide, document, after, moment)
        # Entries about umas as well as skills: one more table, not one more an entry.
        self.assertLessEqual(queries(), one + 1)
        self.assertEqual(len(self.panel()), 100)

    def test_only_an_editor_and_only_their_guide_s_entry(self):
        plain, _ = editor_client("plain", is_staff=False)
        for client, status in ((APIClient(), 401), (plain, 404)):
            with self.subTest(status=status):
                self.assertEqual(client.get(self.list_url).status_code, status)
                self.change(status, client=client, is_hidden=True)
        self.assertEqual(plain.get(self.list_url).json(), {"error": "Guide not found"})

        other = PvpGuide.objects.create(champions_meeting=make_champions_meeting(name="Leo Cup", cm_number=11))
        entry = PvpGuideChangelogEntry.objects.get()
        res = self.client.patch(f"/pvp-guides/{other.pk}/changelog/{entry.pk}", {"is_hidden": True}, format="json")
        self.assertEqual(res.status_code, 404)
        self.assertEqual(self.client.patch("/pvp-guides/99999/changelog/1", {}, format="json").status_code, 404)
        self.assertEqual(self.told(), [[RAISED, LOWERED]])

    def test_reword_and_back(self):
        answer = self.change(reword={"key": self.curve_key, "text": "  [[Groundwork]] is out, ((Air Shakur)) too. "})
        words = "[[Groundwork]] is out, ((Air Shakur)) too."
        self.assertEqual(answer["lines"][0], {
            "key": self.curve_key, "text": words, "automatic": RAISED, "hidden": False,
        })
        self.assertEqual([answer], self.panel())
        self.assertEqual(self.told(), [[words, LOWERED]])
        for automatic in ("", RAISED):
            with self.subTest(text=automatic):
                self.change(reword={"key": self.curve_key, "text": words})
                self.change(reword={"key": self.curve_key, "text": automatic})
                self.assertEqual(PvpGuideChangelogEntry.objects.get().edits, {})
                self.assertEqual(self.told(), [[RAISED, LOWERED]])

    def test_delete_a_line_and_put_it_back(self):
        self.change(reword={"key": self.curve_key, "text": "Curvature is a must."})
        answer = self.change(hide=[self.curve_key])
        self.assertEqual([line["hidden"] for line in answer["lines"]], [True, False])
        self.assertEqual(self.told(), [[LOWERED]])
        self.change(show=[self.curve_key])
        self.assertEqual(self.told(), [["Curvature is a must.", LOWERED]])

    def test_delete_an_entry_and_put_it_back(self):
        self.assertTrue(self.change(is_hidden=True)["is_hidden"])
        self.assertEqual(self.told(), [])
        self.assertEqual(len(self.panel()), 1)
        # Another change leaves it deleted.
        self.change(hide=[self.curve_key])
        self.assertEqual(self.told(), [])
        self.assertFalse(self.change(is_hidden=False, show=[self.curve_key])["is_hidden"])
        self.assertEqual(self.told(), [[RAISED, LOWERED]])

    def test_an_internal_entry_changes_and_stays_internal(self):
        self.save(under_construction=True)
        self.save(self.stars(self.taiki, 3))
        [entry] = self.panel()
        with patch.object(pvp_guide_cache, "invalidate") as dropped:
            answer = self.change(entry=entry["id"], reword={"key": entry["lines"][0]["key"], "text": "Taiki is up."})
        dropped.assert_not_called()
        self.assertEqual((answer["audience"], answer["lines"][0]["text"]), ("internal", "Taiki is up."))
        self.assertEqual(self.told(), [])

    def test_what_a_rewording_may_not_be(self):
        def refused(text, key=self.curve_key):
            return self.change(400, reword={"key": key, "text": text})["errors"]

        self.assertEqual(refused("a" * 301), [
            {"path": "reword.text", "message": "Ensure this field has no more than 300 characters."},
        ])
        self.assertEqual(refused("One.\nTwo."), [{"path": "reword.text", "message": "Keep it to one line."}])
        self.assertEqual(refused("Mine.", "skill:front:speed:0"), [
            {"path": "reword.key", "message": "That line isn't there any more."},
        ])
        # The very sentences a save of the guide is refused with.
        words = "[[Groundwrk]] over ((Air Shakr))."
        res = self.client.put(doc_url(self.guide), put_body(self.document(), meta_analysis=words), format="json")
        messages = [error["message"] for error in res.json()["errors"]]
        self.assertEqual(len(messages), 2)
        self.assertEqual(refused(words), [{"path": "reword.text", "message": message} for message in messages])

        self.change(reword={"key": self.curve_key, "text": "a" * 300})
        self.assertEqual(self.told()[0][0], "a" * 300)

    def test_one_bad_key_and_nothing_is_written(self):
        answer = self.change(400, hide=[self.curve_key, "text:meta_analysis"], is_hidden=True)
        self.assertEqual(answer["errors"], [{"path": "hide[1]", "message": "That line isn't there any more."}])
        self.change(400, show=["many:skill:front"])
        entry = PvpGuideChangelogEntry.objects.get()
        self.assertEqual((entry.edits, entry.is_hidden, entry.edited_by), ({}, False, None))

    def test_who_and_when_stay_on_the_server(self):
        other, colleague = editor_client("colleague")
        answer = self.change(client=other, hide=[self.curve_key])
        entry = PvpGuideChangelogEntry.objects.get()
        self.assertEqual(entry.edited_by, colleague)
        self.assertIn("at", entry.edits[self.curve_key])
        self.assertNotIn("colleague", str(answer))
        self.assertEqual(set(answer), {"id", "changed_at", "audience", "is_hidden", "lines"})
        self.assertEqual(answer["changed_at"], "2026-12-03T14:05:00Z")
        for asked in ({"is_hidden": True}, {"show": [self.curve_key]}):
            PvpGuideChangelogEntry.objects.update(edited_by=None)
            self.change(**asked)
            self.assertEqual(PvpGuideChangelogEntry.objects.get().edited_by, self.editor)
        # Asked for what already is, nobody has edited anything.
        PvpGuideChangelogEntry.objects.update(edited_by=None)
        self.change(is_hidden=True, show=[self.curve_key], reword={"key": self.curve_key, "text": ""})
        self.assertIsNone(PvpGuideChangelogEntry.objects.get().edited_by)

    def test_the_open_editor_can_still_save(self):
        """No version bump and no revision, and the reader's page is new at once."""
        document = self.document()
        revisions = PvpGuideRevision.objects.count()
        self.assertEqual(self.told(), [[RAISED, LOWERED]])  # and cached
        self.change(reword={"key": self.curve_key, "text": "Mine."}, is_hidden=False)
        self.assertEqual(self.told(), [["Mine.", LOWERED]])
        self.assertEqual(PvpGuideRevision.objects.count(), revisions)
        self.assertEqual(self.document(), document)
        res = self.client.put(doc_url(self.guide), put_body(document, admin_comments="x"), format="json")
        self.assertEqual(res.status_code, 200)
        self.assertEqual(self.told(), [["Mine.", LOWERED]])

    def test_the_entry_is_read_under_the_guide_s_lock(self):
        """An autosave that got the lock first is not written over."""
        real, locked = QuerySet.select_for_update, []

        def after_an_autosave(queryset, *args, **kwargs):
            if not locked:
                locked.append(queryset.model)
                self.save(self.stars(self.taiki, 3))
            return real(queryset, *args, **kwargs)

        with patch.object(QuerySet, "select_for_update", after_an_autosave):
            answer = self.change(hide=[self.curve_key])
        self.assertEqual(locked, [PvpGuide])
        self.assertEqual(len(answer["lines"]), 3)
        self.assertEqual(self.told(), [["Raised ((Taiki Shuttle)) from 2 to 3 stars on Pace.", LOWERED]])

    def test_the_same_thing_changes_again_under_a_touched_line(self):
        """Both rows of the plan's table, through the routes."""
        groundwork = f"skill:front:speed:{self.groundwork.pk}"
        self.change(reword={"key": self.curve_key, "text": "Mine."}, hide=[groundwork])
        self.save(lambda document: (self.tier(self.curve, 0)(document), self.tier(self.groundwork, 4)(document)))
        self.assertEqual(self.told(), [["Raised [[Professor of Curvature]] from Tier 2 to Tier 0 on Front."]])
        self.save(lambda document: (self.tier(self.curve, 2)(document), self.tier(self.groundwork, 1)(document)))
        self.assertEqual(self.told(), [])
        self.assertEqual(PvpGuideChangelogEntry.objects.get().edits, {})

    def test_a_deleted_entry_that_was_held_is_let_go_shown(self):
        self.change(is_hidden=True)
        self.save(under_construction=True)
        self.save(self.stars(self.taiki, 3), under_construction=False)
        self.assertEqual(self.told(), [["Raised ((Taiki Shuttle)) from 2 to 3 stars on Pace.", RAISED, LOWERED]])


class RolledUpPanelTests(PanelTestCase):
    """A rolled-up line, and the reader for whom it isn't one: seven changes to
    Front, one of them about a skill that reader can't see."""

    ROLLED = "many:skill:front"

    def setUp(self):
        super().setUp()
        self.skills = self.many_skills(4, translated_name="Not Out Yet", availability="jp")
        self.singles = [RAISED, LOWERED, *(f"Added [[Skill {n}]] to Front in Tier 1." for n in range(4))]

    def test_as_each_of_them_sees_it(self):
        self.assertEqual([(line["key"], line["text"]) for line in self.panel()[0]["lines"]],
                         [(self.ROLLED, "Changed 7 skills on Front.")])
        self.assertEqual(self.told(self.client), [["Changed 7 skills on Front."]])
        self.assertEqual(self.told(), [self.singles])

    def test_deleting_it_deletes_the_lines_under_it(self):
        answer = self.change(hide=[self.ROLLED])
        self.assertEqual(self.told(), [])
        self.assertEqual(self.told(self.client), [])
        # Each its own deleted line now, and never one under the "many:" key.
        self.assertEqual([line["hidden"] for line in answer["lines"]], [True] * 7)
        keys = [line["key"] for line in answer["lines"]]
        self.assertEqual(set(PvpGuideChangelogEntry.objects.get().edits), set(keys))
        self.assertNotIn(self.ROLLED, keys)
        # A later save of the sitting brings none of them back.
        self.save(meta_analysis="New.")
        self.assertEqual(self.told(), [["Updated the meta analysis."]])

        answer = self.change(show=keys)
        self.assertEqual(answer["lines"][0]["key"], self.ROLLED)
        self.assertEqual(self.told(), [[*self.singles, "Updated the meta analysis."]])

    def test_a_reader_with_the_single_lines_doesn_t_get_its_rewording(self):
        """Known and kept: the words are about all of them together."""
        self.change(reword={"key": self.ROLLED, "text": "Reworked the Front skills."})
        self.assertEqual(self.told(self.client), [["Reworked the Front skills."]])
        self.assertEqual(self.told(), [self.singles])
        # The wording outlives a deletion.
        keys = [line["key"] for line in self.change(hide=[self.ROLLED])["lines"]]
        self.change(show=keys)
        self.assertEqual(self.told(self.client), [["Reworked the Front skills."]])

    def test_a_japan_only_skill_named_in_another_line(self):
        """The same as in the guide's own text: accepted, and a reader without
        the preview gets the bare name and nothing more about the skill."""
        words = "Swap it for [[Not Out Yet]]."
        self.save(meta_analysis=words)
        self.change(reword={"key": "text:meta_analysis", "text": words})
        body = APIClient().get(self.path).json()
        self.assertEqual(body["meta_analysis"], words)
        self.assertEqual(body["changelog"][0]["lines"][-1], words)
        self.assertNotIn("not out yet", body["skill_mentions"])
        self.assertIn("not out yet", self.client.get(self.path).json()["skill_mentions"])
