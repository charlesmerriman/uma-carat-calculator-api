"""
Drafts from the game's committed files (site_admin/game_files.py,
notes/admin-mode-plan.md PR 15): the support gachas the site has no banner for
(the import's own list, with dates in the site's convention and which case
each is), the windows whose Global dates the global file already has, and a
CM's course and conditions by its number. Each test names its own snapshot
files; nothing reads the network, and a GET writes nothing.
"""

import datetime
import json
import tempfile
from pathlib import Path
from unittest import mock

from django.contrib.auth.models import Permission
from django.test import override_settings

from calculatorapi import admin_course_import, game_data_sources
from calculatorapi.models import SupportCard, SupportsOnSupportBanner
from calculatorapi.site_admin import attention, game_files
from .base import PLAIN_TEST_STORAGES, CalculatorTestCase
from .factories import auth_client, make_support_banner, make_timeline, make_user
from .test_race_courses import make_course

UTC = datetime.timezone.utc


def _gacha(gacha_id, start, end, ssrs):
    return {"id": gacha_id, "start": start, "end": end,
            "rate_ups": [{"card": card, "rarity": 3, "odds": 750} for card in ssrs]}


def _superuser():
    user = make_user("root", is_staff=True)
    user.is_superuser = True
    user.save(update_fields=["is_superuser"])
    return user


@override_settings(STORAGES=PLAIN_TEST_STORAGES)
class GameFilesTests(CalculatorTestCase):
    def setUp(self):
        self.api, _ = auth_client(_superuser())
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.global_dir = self.root / "master_snapshot"
        self.jp_dir = self.root / "jp_snapshot"
        self.global_dir.mkdir()
        self.jp_dir.mkdir()
        for patcher in (
            mock.patch.object(game_data_sources, "SNAPSHOT_DIR", self.global_dir),
            mock.patch.object(game_files, "JP_DIR", self.jp_dir),
            mock.patch.object(admin_course_import, "RACE_LINKS_PATH", self.jp_dir / "race_links.json"),
        ):
            patcher.start()
            self.addCleanup(patcher.stop)

    def files(self, *, global_gachas=(), jp_gachas=(), support_cards=(), race_links=None):
        (self.global_dir / "support_gachas.json").write_text(json.dumps(list(global_gachas)))
        (self.jp_dir / "support_gachas.json").write_text(json.dumps(list(jp_gachas)))
        (self.global_dir / "support_cards.json").write_text(json.dumps(list(support_cards)))
        if race_links is not None:
            (self.jp_dir / "race_links.json").write_text(json.dumps(race_links))

    def test_a_gacha_with_no_window_that_day_is_drafted_in_the_sites_own_dates(self):
        known = SupportCard.objects.create(name="Kitasan Black", game_id=30028)
        self.files(
            jp_gachas=[_gacha(30500, "2027-03-02T03:00:00+00:00", "2027-03-12T02:59:59+00:00", [30028, 30777])],
            support_cards=[{"id": 30777, "name": "[New] Durandal"}],
        )
        [draft] = self.api.get("/site-admin/game-files/gachas").json()["gachas"]
        self.assertEqual(draft["case"], "new-window")
        # JP's day at 22:00 UTC and its last day at 21:59:59 UTC, as every window keeps them.
        self.assertEqual((draft["jp_start"], draft["jp_end"]), ("2027-03-02T22:00:00Z", "2027-03-12T21:59:59Z"))
        self.assertIsNone(draft["global_start"])
        self.assertEqual(draft["ssrs"], [
            {"game_id": 30028, "name": "Kitasan Black", "id": known.pk},
            {"game_id": 30777, "name": "[New] Durandal", "id": None},
        ])

    def test_a_window_that_day_lacking_the_ssrs_is_offered_the_cards(self):
        window = make_timeline(name="That day", jp_start_date=datetime.datetime(2027, 3, 2, 22, tzinfo=UTC),
                               jp_end_date=datetime.datetime(2027, 3, 12, 21, 59, 59, tzinfo=UTC))
        make_support_banner(window)
        SupportCard.objects.create(name="Kitasan Black", game_id=30028)
        self.files(jp_gachas=[_gacha(30500, "2027-03-02T03:00:00+00:00", "2027-03-12T02:59:59+00:00", [30028])])
        [draft] = self.api.get("/site-admin/game-files/gachas").json()["gachas"]
        self.assertEqual((draft["case"], draft["windows"]),
                         ("window-lacks-ssrs", [{"id": window.pk, "label": "That day"}]))

    def test_a_matched_gacha_is_not_listed(self):
        window = make_timeline(name="That day", jp_start_date=datetime.datetime(2027, 3, 2, 22, tzinfo=UTC),
                               jp_end_date=datetime.datetime(2027, 3, 12, 21, 59, 59, tzinfo=UTC))
        card = SupportCard.objects.create(name="Kitasan Black", game_id=30028)
        SupportsOnSupportBanner.objects.create(banner_support=make_support_banner(window), support_card=card)
        self.files(jp_gachas=[_gacha(30500, "2027-03-02T03:00:00+00:00", "2027-03-12T02:59:59+00:00", [30028])])
        self.assertEqual(self.api.get("/site-admin/game-files/gachas").json()["gachas"], [])

    def test_a_gacha_older_than_the_sites_first_window_is_not_listed(self):
        # The site starts at its first window on purpose; the 2021 launch gacha
        # before it is no banner the site is missing.
        make_timeline(name="First", jp_start_date=datetime.datetime(2021, 2, 24, 22, tzinfo=UTC),
                      jp_end_date=datetime.datetime(2021, 3, 8, 21, 59, 59, tzinfo=UTC))
        SupportCard.objects.create(name="Kitasan Black", game_id=30028)
        self.files(jp_gachas=[
            _gacha(30001, "2021-01-01T03:00:00+00:00", "2023-03-30T02:59:59+00:00", [30028]),
            _gacha(30500, "2027-03-02T03:00:00+00:00", "2027-03-12T02:59:59+00:00", [30028]),
        ])
        listed = [draft["gacha"] for draft in self.api.get("/site-admin/game-files/gachas").json()["gachas"]]
        self.assertEqual(listed, [30500])

    def test_global_dates_the_global_file_already_has(self):
        predicted = make_timeline(name="Predicted", jp_start_date=datetime.datetime(2025, 3, 2, 22, tzinfo=UTC),
                                  jp_end_date=datetime.datetime(2025, 3, 12, 21, 59, 59, tzinfo=UTC))
        card = SupportCard.objects.create(name="Kitasan Black", game_id=30028)
        SupportsOnSupportBanner.objects.create(banner_support=make_support_banner(predicted), support_card=card)
        gacha = _gacha(30500, "2025-03-02T03:00:00+00:00", "2025-03-12T02:59:59+00:00", [30028])
        self.files(jp_gachas=[gacha],
                   global_gachas=[{**gacha, "start": "2026-12-09T22:00:00+00:00", "end": "2026-12-19T21:59:59+00:00"}])
        self.assertEqual(game_files.global_dates_known(), [{
            "id": predicted.pk, "label": "Predicted", "gacha": 30500,
            "global_start": "2026-12-09T22:00:00Z", "global_end": "2026-12-19T21:59:59Z",
        }])
        attention.forget()
        checks = {entry["key"]: entry for entry in self.api.get("/site-admin/attention").json()["checks"]}
        self.assertEqual([item["id"] for item in checks["window-global-dates-known"]["items"]], [predicted.pk])

    def test_a_cms_course_and_conditions_by_its_number(self):
        course = make_course(10701)
        self.files(race_links={"champions": {"52": {"course": 10701, "season": 4, "weather": 1, "ground": 1}},
                               "heroes": {"3": {"course": 99999, "season": 1, "weather": 3, "ground": 3}}})
        values = self.api.get("/site-admin/game-files/race/championsmeeting/52").json()["values"]
        self.assertEqual(values["course"], course.pk)
        self.assertEqual((values["season"], values["weather"], values["track_condition"]), ("Winter", "Sunny", "Firm"))
        self.assertEqual(values["length"], str(course.distance))
        # A course the site hasn't imported: only what the link itself states.
        self.assertEqual(self.api.get("/site-admin/game-files/race/leagueofheroes/3").json()["values"],
                         {"season": "Spring", "weather": "Rainy", "track_condition": "Soft"})
        self.assertEqual(self.api.get("/site-admin/game-files/race/championsmeeting/53").status_code, 404)

    def test_only_an_account_that_may_add_windows_sees_the_gachas(self):
        self.files()
        viewer = make_user("viewer", is_staff=True)
        viewer.user_permissions.add(Permission.objects.get(codename="view_bannertimeline"))
        client, _ = auth_client(viewer)
        self.assertEqual(client.get("/site-admin/game-files/gachas").status_code, 404)

    def test_no_files_at_all_is_an_empty_answer_not_an_error(self):
        self.assertEqual(self.api.get("/site-admin/game-files/gachas").json(), {"gachas": []})
        self.assertEqual(self.api.get("/site-admin/game-files/race/championsmeeting/1").status_code, 404)
