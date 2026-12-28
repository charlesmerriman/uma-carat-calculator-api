"""How long a planner note may be, for whom, and what a save does with one that
is too long (note_limits.py). The rule under every test here: a note that is
already stored is never cut or refused, and one long note never holds back the
rest of a save."""

from django.db import connection
from django.test.utils import CaptureQueriesContext
from rest_framework.test import APIClient

from calculatorapi import benefits, plan_gallery, plans
from calculatorapi.models import (
    PatreonSupporter,
    PatreonTier,
    Plan,
    UserCampaignNote,
    UserPlannedBanner,
)
from calculatorapi.tests.base import CalculatorTestCase
from calculatorapi.tests.factories import auth_client, make_anniversary_event, make_uma_banner, make_user

FREE = benefits.free_limit(benefits.NOTE_LENGTH)
MOST = benefits.highest_limit(benefits.NOTE_LENGTH)


class NoteLimitCase(CalculatorTestCase):
    def setUp(self):
        self.tier = PatreonTier.objects.create(name="Junior Class", order=3)
        self.user = make_user()
        self.client, _ = auth_client(self.user)
        self.plan = plans.get_active_plan(self.user)
        self.banner = make_uma_banner(name="First")
        self.other = make_uma_banner(name="Second")

    def pledge(self, active=True):
        PatreonSupporter.objects.update_or_create(
            linked_user=self.user,
            defaults={"display_name": "Rhondal", "tier": self.tier, "is_active": active},
        )

    def store(self, note, banner=None, plan=None):
        return UserPlannedBanner.objects.create(
            plan=plan or self.plan, banner_uma=banner or self.banner, number_of_pulls=100, note=note
        )

    def save(self, *rows, plan=None, **body):
        return self.client.patch(
            "/calculator-data",
            {"plan_id": (plan or self.plan).id, "user_planned_banner_data": list(rows), **body},
            format="json",
        )

    @staticmethod
    def row(note, banner, **fields):
        return {"banner_uma": banner.id, "number_of_pulls": 100, "note": note, **fields}

    def notes(self, plan=None):
        """The plan's note lengths, in the order its rows were made."""
        rows = (plan or self.plan).banners.order_by("id")
        return [len(note) for note in rows.values_list("note", flat=True)]


class WhoGetsWhatTests(NoteLimitCase):

    def sent(self, client=None):
        return (client or self.client).get("/account").json()["limits"]

    def test_the_two_lengths(self):
        self.assertEqual((FREE, MOST), (1000, 2000))

    def test_any_paid_tier_gets_the_most_and_a_lapse_ends_it(self):
        self.assertEqual(self.sent(), {"note_length": FREE})
        self.pledge()
        self.assertEqual(self.sent(), {"note_length": MOST})
        self.assertIn(benefits.LONGER_NOTES, self.client.get("/account").json()["supporter"]["benefits"])
        self.pledge(active=False)
        self.assertEqual(self.sent(), {"note_length": FREE})

    def test_staff_and_creators_get_the_most_and_early_access_does_not(self):
        staff = make_user("staffer", is_staff=True)
        creator = make_user("creator")
        creator.content_creator = True
        creator.save()
        tester = make_user("tester")
        tester.early_access = True
        tester.save()
        for user, length in ((staff, MOST), (creator, MOST), (tester, FREE)):
            with self.subTest(user=user.username):
                self.assertEqual(self.sent(auth_client(user)[0]), {"note_length": length})
                self.assertEqual(benefits.limit(user, benefits.NOTE_LENGTH), length)


class SavedRowTests(NoteLimitCase):
    """Rows that carry an id."""

    def refused(self, response, count=1, limit=FREE):
        self.assertEqual(response.status_code, 200, response.data)
        self.assertEqual(response.json().get("refused_notes"), {"count": count, "limit": limit})

    def kept(self, response):
        self.assertEqual(response.status_code, 200, response.data)
        self.assertNotIn("refused_notes", response.json())

    def test_a_supporter_writes_up_to_the_most(self):
        self.pledge()
        self.kept(self.save(self.row("x" * MOST, self.banner)))
        self.assertEqual(self.notes(), [MOST])

    def test_a_free_account_stops_at_its_limit_and_the_rest_is_saved(self):
        stored = self.store("short")
        self.kept(self.save(self.row("x" * FREE, self.banner, id=stored.id)))
        self.refused(self.save(
            self.row("y" * (FREE + 1), self.banner, id=stored.id, number_of_pulls=250),
            self.row("fine", self.other),
            user_stats_data={"current_carat": 5},
        ))
        stored.refresh_from_db()
        self.assertEqual((stored.note, stored.number_of_pulls), ("x" * FREE, 250))
        self.assertEqual(self.notes(), [FREE, 4])
        self.user.refresh_from_db()
        self.assertEqual(self.user.current_carat, 5)

    def test_after_a_lapse_a_long_note_can_shrink_but_not_grow(self):
        stored = self.store("x" * 1600)
        self.pledge(active=False)
        # Untouched, while something else on its row and beside it changes.
        self.kept(self.save(self.row("x" * 1600, self.banner, id=stored.id, number_of_pulls=5)))
        self.refused(self.save(self.row("x" * 1700, self.banner, id=stored.id)))
        self.assertEqual(self.notes(), [1600])
        self.kept(self.save(self.row("y" * 1500, self.banner, id=stored.id)))
        self.refused(self.save(self.row("y" * 1600, self.banner, id=stored.id)))
        self.assertEqual(self.notes(), [1500])

    def test_the_length_is_counted_as_it_is_stored(self):
        """Trimmed, as the serializer trims it."""
        self.kept(self.save(self.row(f"  {'x' * FREE}\n", self.banner)))
        self.assertEqual(self.notes(), [FREE])

    def test_nobody_gets_past_the_most(self):
        self.pledge()
        self.refused(self.save(self.row("x" * (MOST + 1), self.banner)), limit=MOST)
        self.assertEqual(self.notes(), [0])

    def test_a_row_of_another_plan_is_still_a_404(self):
        elsewhere = self.store("x" * 1600, plan=Plan.objects.create(user=self.user, name="Alt"))
        self.assertEqual(self.save(self.row("x" * 1600, self.banner, id=elsewhere.id)).status_code, 404)

    def test_a_save_without_a_long_note_asks_nothing(self):
        rows = [self.row("fine", self.banner, id=self.store("fine").id)]
        with CaptureQueriesContext(connection) as queries:
            self.kept(self.save(*rows))
        self.assertFalse([query for query in queries if "patreonsupporter" in query["sql"]])


class RowsWithoutAnIdTests(NoteLimitCase):
    """A banner added since the page loaded is deleted and created again by
    every save, because a save never tells the page its id."""

    def setUp(self):
        super().setUp()
        self.pledge()
        self.save(self.row("x" * 1600, self.banner), self.row("y" * 900, self.other))
        self.pledge(active=False)

    def count(self, response):
        self.assertEqual(response.status_code, 200, response.data)
        return response.json().get("refused_notes", {}).get("count", 0)

    def test_a_long_note_survives_being_created_again(self):
        rows = [self.row("x" * 1600, self.banner), self.row("y" * 900, self.other, number_of_pulls=1)]
        self.assertEqual(self.count(self.save(*rows)), 0)
        self.assertEqual(self.notes(), [1600, 900])

    def test_a_longer_one_is_refused_and_the_stored_one_comes_back(self):
        rows = [self.row("x" * 1700, self.banner), self.row("y" * 1100, self.other)]
        self.assertEqual(self.count(self.save(*rows)), 2)
        self.assertEqual(self.notes(), [1600, 900])

    def test_a_row_moved_to_another_banner_keeps_its_note(self):
        third = make_uma_banner(name="Third")
        self.assertEqual(self.count(self.save(self.row("x" * 1600, third))), 0)
        self.assertEqual(self.notes(), [1600])

    def test_two_rows_that_trade_banners_keep_their_notes(self):
        self.pledge()
        self.save(self.row("x" * 1600, self.banner), self.row("y" * 1100, self.other))
        self.pledge(active=False)
        rows = [self.row("y" * 1100, self.banner), self.row("x" * 1600, self.other)]
        self.assertEqual(self.count(self.save(*rows)), 0)
        self.assertEqual(self.notes(), [1100, 1600])

    def test_one_stored_note_vouches_for_one_row(self):
        third = make_uma_banner(name="Third")
        rows = [self.row("z" * 1500, third), self.row("x" * 1600, self.banner)]
        self.assertEqual(self.count(self.save(*rows)), 1)
        self.assertEqual(self.notes(), [0, 1600])


class CampaignNoteLimitTests(NoteLimitCase):

    def setUp(self):
        super().setUp()
        self.first = make_anniversary_event(name="Half Anniversary")
        self.second = make_anniversary_event(name="New Year")

    def save_notes(self, *notes):
        rows = [{"anniversary_event": event.id, "note": note} for event, note in notes]
        response = self.client.patch(
            "/calculator-data", {"plan_id": self.plan.id, "user_campaign_note_data": rows}, format="json"
        )
        self.assertEqual(response.status_code, 200, response.data)
        return response.json().get("refused_notes", {}).get("count", 0)

    def stored(self):
        return {
            row.anniversary_event_id: len(row.note) for row in UserCampaignNote.objects.filter(user=self.user)
        }

    def test_the_same_rule_as_a_banners_note(self):
        self.pledge()
        self.assertEqual(self.save_notes((self.first, "x" * MOST)), 0)
        self.pledge(active=False)
        self.assertEqual(self.save_notes((self.first, "x" * MOST), (self.second, "fine")), 0)
        self.assertEqual(self.save_notes((self.first, "x" * 1600), (self.second, "y" * 1100)), 1)
        self.assertEqual(self.stored(), {self.first.id: 1600, self.second.id: 4})
        self.assertEqual(self.save_notes((self.first, "x" * 1601), (self.second, "fine")), 1)
        self.assertEqual(self.stored(), {self.first.id: 1600, self.second.id: 4})

    def test_a_new_note_over_the_limit_is_not_saved_at_all(self):
        self.assertEqual(self.save_notes((self.first, "x" * 1100), (self.second, "fine")), 1)
        self.assertEqual(self.stored(), {self.second.id: 4})


class CopiesAndPostsTests(NoteLimitCase):
    """Every way a long note reaches somebody without a pledge keeps it whole."""

    def setUp(self):
        super().setUp()
        self.author = make_user("author", is_staff=True)
        self.author.display_name = "Author"
        self.author.save()
        self.source = plans.get_active_plan(self.author)
        self.store("x" * 1800, plan=self.source)

    def post(self):
        post, _ = plan_gallery.publish_plan(
            self.author, self.source, caption="My plan", include_notes=True, confirm_public_identity=True
        )
        return post

    def link(self):
        Plan.objects.filter(pk=self.source.pk).update(is_shared=True, share_notes=True)
        self.source.refresh_from_db()
        return self.source

    def copy_paths(self):
        return (
            f"/plan-gallery/posts/{self.post().public_id}/copy",
            f"/plans/public/{self.link().public_id}/copy",
        )

    def test_a_copied_post_or_link_keeps_the_note_through_the_next_save(self):
        for path in self.copy_paths():
            with self.subTest(path=path):
                data = self.client.post(path, {"name": "Copy"}, format="json").json()
                copy = Plan.objects.get(pk=data["plan"]["id"])
                row = {**data["user_planned_banner_data"][0], "banner_uma": self.banner.id, "number_of_pulls": 7}
                response = self.save(row, plan=copy)
                self.assertEqual(response.status_code, 200, response.data)
                self.assertNotIn("refused_notes", response.json())
                self.assertEqual(self.notes(copy), [1800])

    def test_anyone_reads_a_posted_note_whole(self):
        body = APIClient().get(f"/gallery/posts/{self.post().public_id}").json()
        self.assertIn("x" * 1800, str(body))

    def test_a_duplicate_and_separate_resources_keep_long_notes(self):
        event = make_anniversary_event()
        UserCampaignNote.objects.create(user=self.user, anniversary_event=event, note="x" * 1600)
        self.store("x" * 1600)
        self.assertEqual(self.notes(plans.create_plan(self.user, "Copy", copy_from=self.plan)), [1600])
        plans.attach_income_profile(self.plan)
        self.assertEqual(len(self.plan.income_profile.campaign_notes.get().note), 1600)

    def test_a_post_can_be_updated_after_a_lapse(self):
        plan_gallery.publish_plan(
            self.author, self.source, caption="My plan", include_notes=True, confirm_public_identity=True
        )
        self.author.is_staff = False
        self.author.save()
        post, created = plan_gallery.publish_plan(
            self.author, self.source, caption="New title", include_notes=True, confirm_public_identity=True
        )
        self.assertFalse(created)
        self.assertEqual(len(post.plan_snapshot["rows"][0]["note"]), 1800)

    def test_a_guests_copy_can_be_brought_into_a_free_account(self):
        for path in self.copy_paths():
            with self.subTest(path=path):
                data = APIClient().post(path, {}, format="json").json()
                rows = [
                    {**data["user_planned_banner_data"][0], "note": "x" * 1700},  # shortened on the device
                    self.row("y" * 1100, self.other),
                ]
                plan = Plan.objects.create(user=self.user, name=f"Device {path[-13:-5]}")
                response = self.save(*rows, plan=plan, note_pass=data["note_pass"])
                self.assertEqual(response.json()["refused_notes"], {"count": 1, "limit": FREE})
                self.assertEqual(self.notes(plan), [1700, 0])
                # Good for the import alone: not into a plan that has rows.
                self.store("short")
                response = self.save(self.row("x" * 1700, self.banner), note_pass=data["note_pass"])
                self.assertEqual(response.json()["refused_notes"]["count"], 1)

    def test_a_pass_is_only_what_the_server_signed(self):
        for note_pass in (None, 5, "[2000]", "WzIwMDBd:1abc:nope"):
            with self.subTest(note_pass=note_pass):
                response = self.save(self.row("x" * 1100, self.banner), note_pass=note_pass)
                self.assertEqual(response.json()["refused_notes"]["count"], 1)

    def test_a_copy_without_long_notes_has_no_pass(self):
        self.source.banners.update(note="short")
        data = APIClient().post(f"/plans/public/{self.link().public_id}/copy", {}, format="json").json()
        self.assertNotIn("note_pass", data)
