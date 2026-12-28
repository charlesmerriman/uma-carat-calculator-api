"""The cache in front of GET /pvp-guides/<kind>/<id> (pvp_guide_cache.py):
what is kept, what drops it, and the three things that are never kept (who may
read, who gets the JP-only skills, the comment counts)."""

from unittest.mock import patch

from django.db import connection
from django.test.utils import CaptureQueriesContext
from rest_framework.test import APIClient

from calculatorapi import pvp_guide_cache, pvp_guide_revisions
from calculatorapi.models import (
    GalleryComment,
    Plan,
    PvpGuide,
    PvpGuideRevisionSource,
    PvpSkillRecommendation,
    PvpStyleNote,
)
from calculatorapi.tests.base import CalculatorTestCase
from calculatorapi.tests.factories import make_champions_meeting, make_user
from calculatorapi.tests.test_pvp_guides import make_skill, url

# Where the view builds a body; patched to see whether a request built one.
BUILD = "calculatorapi.views.pvp_guide.serialize_guide"


class GuideCacheTests(CalculatorTestCase):

    def setUp(self):
        self.client = APIClient()
        self.cm = make_champions_meeting(name="Aquarius Cup", cm_number=10)
        self.guide = PvpGuide.objects.create(
            champions_meeting=self.cm, short_description="Mile on turf.", visibility="public",
        )
        self.skill = make_skill("Groundwork", 200011)
        PvpSkillRecommendation.objects.create(
            guide=self.guide, style="front", category="speed", skill=self.skill,
        )
        self.path = url("cm", self.cm.id)

    def fetch(self, client=None):
        res = (client or self.client).get(self.path)
        self.assertEqual(res.status_code, 200)
        return res.json()

    def skill_names(self, client=None):
        return {row["skill"]["name"] for row in self.fetch(client)["skill_recommendations"]}

    def save_through_the_editor(self, guide):
        """What every guide write ends in: the version bump (record())."""
        pvp_guide_revisions.record(guide, None, PvpGuideRevisionSource.COPY)

    # ── What is kept ─────────────────────────────────────────────────────────

    def test_a_second_fetch_is_the_same_bytes_and_builds_nothing(self):
        first = self.client.get(self.path)
        with CaptureQueriesContext(connection) as queries:
            with patch(BUILD) as build:
                second = self.client.get(self.path)
        build.assert_not_called()
        self.assertEqual(second.content, first.content)
        self.assertEqual(second["Content-Type"], "application/json")
        # A guest's hit: the guide row (who may read, which body) and the
        # comment counts. Everything else is the cached bytes.
        self.assertEqual(len(queries), 2)

    def test_another_guide_s_save_and_a_plan_save_keep_it(self):
        """The site editor autosaves; one guide's saves must not make every
        reader of another guide pay a rebuild (the 2026-12-01 peak)."""
        other = PvpGuide.objects.create(
            champions_meeting=make_champions_meeting(name="Pisces Cup", cm_number=11),
        )
        self.fetch()
        PvpStyleNote.objects.create(guide=other, style="front", body="Lead.")
        self.save_through_the_editor(other)
        Plan.objects.create(user=make_user(), name="Main")
        with patch(BUILD) as build:
            self.fetch()
        build.assert_not_called()

    # ── What drops it ────────────────────────────────────────────────────────

    def test_a_save_through_the_editor_is_read_at_once(self):
        self.assertEqual(self.fetch()["style_notes"], [])
        PvpStyleNote.objects.create(guide=self.guide, style="front", body="Lead from the gate.")
        self.save_through_the_editor(self.guide)
        self.assertEqual(self.fetch()["style_notes"], [{"style": "front", "body": "Lead from the gate."}])

    def test_a_save_of_the_guide_row_is_read_at_once(self):
        """The Django admin's path: save() moves updated_at, which is in the key."""
        self.fetch()
        self.guide.short_description = "Medium on dirt."
        self.guide.save()
        self.assertEqual(self.fetch()["short_description"], "Medium on dirt.")

    def test_a_catalogue_write_reaches_the_guide(self):
        self.assertEqual(self.skill_names(), {"Groundwork"})
        self.skill.name = "Foundations"
        self.skill.save()
        self.assertEqual(self.skill_names(), {"Foundations"})

    def test_a_body_built_across_a_catalogue_write_is_never_read(self):
        """The key is taken before the build. A write that lands mid-build
        moves the generation, so the body filed under the old one is dead."""
        row = PvpGuide.objects.get(pk=self.guide.pk)
        key_before_the_build = pvp_guide_cache.body_key(row, False, "http://testserver/")
        pvp_guide_cache.invalidate()  # the write, while the build runs
        pvp_guide_cache.store(key_before_the_build, b'{"stale":true}')
        key_now = pvp_guide_cache.body_key(row, False, "http://testserver/")
        self.assertNotEqual(key_now, key_before_the_build)
        self.assertIsNone(pvp_guide_cache.read(key_now))

    # ── What is never kept ───────────────────────────────────────────────────

    def test_closing_a_guide_refuses_the_next_request_whatever_is_cached(self):
        self.fetch()
        # update(), the write that moves neither version nor updated_at: the
        # body is still held under a live key, and must still not be served.
        PvpGuide.objects.filter(pk=self.guide.pk).update(visibility="supporters")
        self.assertEqual(self.client.get(self.path).status_code, 403)
        PvpGuide.objects.filter(pk=self.guide.pk).update(visibility="private")
        self.assertEqual(self.client.get(self.path).status_code, 404)

    def test_the_body_with_jp_only_skills_is_never_sent_to_anyone_else(self):
        """A JP-only skill reaches early access only. Each order: the guest
        must not get the tester's cached body, nor the tester the guest's."""
        jp_only = make_skill("Not Out Yet", 900001, availability="jp")
        PvpSkillRecommendation.objects.create(
            guide=self.guide, style="front", category="speed", skill=jp_only,
        )
        self.save_through_the_editor(self.guide)
        tester = make_user("tester")
        tester.early_access = True
        tester.save()
        previewer = APIClient()
        previewer.force_authenticate(tester)

        self.assertEqual(self.skill_names(previewer), {"Groundwork", "Not Out Yet"})
        self.assertEqual(self.skill_names(), {"Groundwork"})
        # And both bodies are now held: each reader keeps getting their own.
        with patch(BUILD) as build:
            self.assertEqual(self.skill_names(previewer), {"Groundwork", "Not Out Yet"})
            self.assertEqual(self.skill_names(), {"Groundwork"})
        build.assert_not_called()

    def test_comment_counts_are_live_on_a_cached_body(self):
        self.assertEqual(self.fetch()["comment_counts"], {})
        GalleryComment.objects.create(
            guide=self.guide, author=make_user("reader"), section="pace", body="Why Pace first?",
        )
        with patch(BUILD) as build:
            self.assertEqual(self.fetch()["comment_counts"], {"pace": 1})
        build.assert_not_called()
