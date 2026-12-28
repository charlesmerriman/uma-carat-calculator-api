"""Admin mode's authenticator code (calculatorapi/site_admin/unlock.py and the
gate in views/site_admin.py, notes/admin-mode-code-plan.md): no route answers
without one, what ends a proof, and what a wrong code costs.

The clients here are signed in and nothing more: factories.auth_client gives a
staff account its proof, which is the thing under test.
"""

import time
from datetime import timedelta
from unittest import mock

from django.conf import settings
from django.contrib.auth.models import Group
from django.core import signing
from django.test import Client, override_settings
from django.urls import get_resolver, reverse
from django.utils import timezone
from django_otp.oath import totp
from django_otp.plugins.otp_static.models import StaticToken
from django_otp.plugins.otp_totp.models import TOTPDevice
from rest_framework.authtoken.models import Token
from rest_framework.test import APIClient

from calculatorapi import admin_site
from calculatorapi.models import ClubRank, CustomUser
from calculatorapi.site_admin import access, unlock
from calculatorapi.tests.base import PLAIN_TEST_STORAGES, CalculatorTestCase
from calculatorapi.tests.factories import make_user

HEADER = "HTTP_X_ADMIN_UNLOCK"
# A value for every kind of argument a route takes.
ARGUMENTS = {"resource": "clubrank", "name": "set-field", "check_key": "any", "number": 1,
             "batch_id": "00000000-0000-0000-0000-000000000000"}
# Not OPTIONS: it runs no view, and says only what the public API docs say.
METHODS = ("get", "head", "post", "put", "patch", "delete")


def _routes():
    """(name, address) of every /site-admin/ route in urls.py."""
    found = []
    for pattern in get_resolver().url_patterns:
        if not str(pattern.pattern).startswith("site-admin"):
            continue
        kwargs = {name: ARGUMENTS.get(name, 1) for name in pattern.pattern.converters}
        found.append((pattern.name, reverse(pattern.name, kwargs=kwargs)))
    return found


class UnlockFixture(CalculatorTestCase):
    """An owner with an authenticator, signed in to the site, no code typed."""

    def setUp(self):
        self.root = self.make_owner("root")
        self.device = TOTPDevice.objects.create(user=self.root, name="phone", confirmed=True)
        self.api = self.sign_in(self.root)

    @staticmethod
    def make_owner(username):
        user = make_user(username, is_staff=True)
        user.is_superuser = True
        user.save(update_fields=["is_superuser"])
        return user

    @staticmethod
    def sign_in(user):
        """A client with the site sign-in alone."""
        token, _ = Token.objects.get_or_create(user=user)
        client = APIClient()
        client.credentials(HTTP_AUTHORIZATION=f"Token {token.key}")
        return client

    @staticmethod
    def code_for(device, offset=0):
        """The code the app shows now, or `offset` steps of 30 s away."""
        return f"{totp(device.bin_key, t0=-offset * device.step):06d}"

    def wrong_code(self):
        """Six digits that no step near now would show."""
        near = {self.code_for(self.device, offset) for offset in range(-3, 4)}
        return next(code for code in ("000000", "111111", "222222", "333333", "444444", "555555", "666666", "777777")
                    if code not in near)

    def type_code(self, code, api=None):
        return (api or self.api).post("/site-admin/unlock", {"code": code}, format="json")

    def proof(self):
        response = self.type_code(self.code_for(self.device))
        self.assertEqual(response.status_code, 200, response.content)
        return response.json()["unlock"]

    def assert_needs_code(self, proof, api=None):
        headers = {} if proof is None else {HEADER: proof}
        response = (api or self.api).get("/site-admin/schema", **headers)
        self.assertEqual(response.status_code, 403, proof)
        self.assertEqual(response.json()["code"], "code_required")

    def assert_opens(self, proof, api=None):
        self.assertEqual((api or self.api).get("/site-admin/schema", **{HEADER: proof}).status_code, 200)


class EveryRouteTests(UnlockFixture):
    def test_no_route_answers_the_sign_in_alone(self):
        routes = _routes()
        self.assertGreater(len(routes), 25)
        self.assertIn("site-admin-unlock", dict(routes))
        for name, address in routes:
            if name == "site-admin-unlock":
                continue
            answered = 0
            for method in METHODS:
                with self.subTest(route=name, method=method):
                    response = getattr(self.api, method)(address, {}, format="json") if method not in ("get", "head") \
                        else getattr(self.api, method)(address)
                    if response.status_code == 405:
                        continue
                    answered += 1
                    self.assertEqual(response.status_code, 403)
                    if method != "head":
                        self.assertEqual(response.json(), unlock.CODE_REQUIRED)
            self.assertGreater(answered, 0, f"{name} answered no method at all")

    def test_a_refused_save_changes_nothing_and_goes_through_after_the_code(self):
        rank = ClubRank.objects.get(pk=self.root.club_rank_id)
        body = {"fields": {"name": "Renamed"}}
        refused = self.api.patch(f"/site-admin/clubrank/{rank.pk}", body, format="json")
        self.assertEqual(refused.status_code, 403)
        rank.refresh_from_db()
        self.assertEqual(rank.name, "None")
        proof = self.proof()
        version = self.api.get(f"/site-admin/clubrank/{rank.pk}", **{HEADER: proof}).json()["version"]
        saved = self.api.patch(
            f"/site-admin/clubrank/{rank.pk}", {**body, "version": version}, format="json", **{HEADER: proof})
        self.assertEqual(saved.status_code, 200, saved.content)
        rank.refresh_from_db()
        self.assertEqual(rank.name, "Renamed")

    def test_a_player_still_gets_the_404_not_the_code_question(self):
        api = self.sign_in(make_user("player"))
        self.assertEqual(api.get("/site-admin/schema").status_code, 404)
        self.assertEqual(self.type_code("123456", api).status_code, 404)

    def test_nobody_signed_in_gets_nothing(self):
        self.assertEqual(self.type_code("123456", APIClient()).status_code, 401)

    @override_settings(SITE_ADMIN_ENABLED=False)
    def test_the_kill_switch_closes_the_unlock_too(self):
        self.assertEqual(self.type_code(self.code_for(self.device)).status_code, 404)


class ProofTests(UnlockFixture):
    """What the signed string is bound to, and what ends it."""

    def test_a_right_code_opens_the_routes_for_14_days(self):
        answer = self.type_code(self.code_for(self.device))
        self.assertEqual(answer["Cache-Control"], "no-store")
        body = answer.json()
        self.assert_opens(body["unlock"])
        with mock.patch("django.core.signing.time.time", return_value=time.time() + 14 * 86400 - 60):
            self.assert_opens(body["unlock"])
        with mock.patch("django.core.signing.time.time", return_value=time.time() + 14 * 86400 + 60):
            self.assert_needs_code(body["unlock"])

    def test_a_second_browser_on_the_same_sign_in_needs_its_own_code(self):
        self.proof()
        self.assert_needs_code(None, self.sign_in(self.root))

    def test_a_forged_or_unreadable_proof_is_refused(self):
        proof = self.proof()
        claims = {"user": self.root.pk, "device": self.device.pk}
        for forged in (
            "", "x", ":", "::", "a:b:c", "é", "{}", proof[:-1], proof + "x", proof[1:],
            # Right words, wrong salt: an account-linking or sign-in state's kind of string.
            signing.dumps(claims), signing.dumps(claims, salt="calculatorapi.site-admin-unlock"),
            signing.dumps(claims, key="not the key"),
        ):
            with self.subTest(forged=forged):
                self.assert_needs_code(forged)

    def test_the_right_signature_over_the_wrong_claims_is_refused(self):
        token = Token.objects.get(user=self.root)
        for claims in ({}, [], None, "x", {"user": self.root.pk}, {"user": self.root.pk, "device": self.device.pk + 1}):
            with self.subTest(claims=claims):
                self.assert_needs_code(signing.dumps(claims, salt=f"calculatorapi.site-admin-unlock:{token.key}"))

    def test_another_account_cannot_use_it(self):
        proof = self.proof()
        other = self.make_owner("other")
        TOTPDevice.objects.create(user=other, name="phone", confirmed=True)
        self.assert_needs_code(proof, self.sign_in(other))

    def test_another_accounts_code_is_a_wrong_code(self):
        other = self.make_owner("other")
        theirs = TOTPDevice.objects.create(user=other, name="phone", confirmed=True)
        self.assertEqual(self.type_code(self.code_for(theirs)).json()["code"], "wrong_code")

    def test_signing_out_ends_it_even_after_signing_in_again(self):
        proof = self.proof()
        self.assertEqual(self.api.post("/logout").status_code, 200)
        self.assertEqual(self.api.get("/site-admin/schema", **{HEADER: proof}).status_code, 401)
        self.assert_needs_code(proof, self.sign_in(self.root))

    def test_losing_the_authenticator_ends_it(self):
        proof = self.proof()
        self.device.confirmed = False
        self.device.save(update_fields=["confirmed"])
        self.assert_needs_code(proof)
        self.device.delete()
        self.assert_needs_code(proof)
        TOTPDevice.objects.create(user=self.root, name="new phone", confirmed=True)
        self.assert_needs_code(proof)

    def test_losing_the_staff_flag_ends_it(self):
        proof = self.proof()
        self.root.is_staff = False
        self.root.save(update_fields=["is_staff"])
        self.assertEqual(self.api.get("/site-admin/schema", **{HEADER: proof}).status_code, 404)

    def test_a_django_admin_session_is_not_a_proof(self):
        # VerifiedClient: signed in to the Django admin, code and all.
        self.client.force_login(self.root)
        self.assertEqual(self.client.get("/site-admin/schema").status_code, 401)

    def test_people_and_settings_stay_closed_with_a_good_one(self):
        proof = self.proof()
        for resource in ("customuser", "calculationconstants"):
            self.assertEqual(self.api.get(f"/site-admin/{resource}", **{HEADER: proof}).status_code, 404)
        self.assertFalse(access.unlocked(None))

    def test_a_browser_on_another_address_may_send_the_header(self):
        origin = settings.CORS_ALLOWED_ORIGINS[0]
        preflight = self.client.options(
            "/site-admin/schema", HTTP_ORIGIN=origin, HTTP_ACCESS_CONTROL_REQUEST_METHOD="GET",
            HTTP_ACCESS_CONTROL_REQUEST_HEADERS="authorization,x-admin-unlock",
        )
        self.assertIn("x-admin-unlock", preflight.headers.get("access-control-allow-headers", ""))


class CodeTests(UnlockFixture):
    """What the unlock route says to a code."""

    def test_a_code_works_once(self):
        code = self.code_for(self.device)
        self.assertEqual(self.type_code(code).status_code, 200)
        again = self.type_code(code)
        self.assertEqual((again.status_code, again.json()["code"]), (400, "wrong_code"))
        self.assertNotIn("unlock", again.json())

    @override_settings(STORAGES=PLAIN_TEST_STORAGES, ADMIN_REQUIRE_OTP=True)
    def test_a_code_used_in_the_django_admin_is_spent_here(self):
        self.root.set_password("correct-horse-battery")
        self.root.save()
        code = self.code_for(self.device)
        login = Client().post(reverse("admin:login"), {
            "username": self.root.username, "password": "correct-horse-battery", "otp_token": code})
        self.assertEqual(login.status_code, 302)
        self.assertEqual(self.type_code(code).json()["code"], "wrong_code")

    def test_a_code_typed_with_a_space_works(self):
        code = self.code_for(self.device)
        self.assertEqual(self.type_code(f"{code[:3]} {code[3:]}").status_code, 200)

    def test_anything_but_six_digits_never_reaches_the_authenticator(self):
        for typed in ("", "12345", "1234567", "abcdef", "١٢٣٤٥٦", "12345\n", None, 123456, ["123456"], {"a": 1}):
            with self.subTest(typed=typed):
                self.assertEqual(self.type_code(typed).json()["code"], "wrong_code")
        self.assertEqual(self.api.post("/site-admin/unlock", ["123456"], format="json").json()["code"], "wrong_code")
        self.device.refresh_from_db()
        self.assertEqual(self.device.throttling_failure_count, 0)

    def test_a_backup_code_is_refused_and_not_spent(self):
        backup = admin_site.issue_backup_codes(self.root)[0]
        self.assertEqual(self.type_code(backup).json()["code"], "wrong_code")
        self.assertTrue(StaticToken.objects.filter(token=backup).exists())

    def test_wrong_codes_are_counted_and_the_wait_doubles_per_account(self):
        # Through the route, so a rolled back count would show here.
        for count, wait in ((1, 1), (2, 2), (3, 4), (4, 8)):
            self.assertEqual(self.type_code(self.wrong_code()).json()["code"], "wrong_code")
            self.device.refresh_from_db()
            self.assertEqual(self.device.throttling_failure_count, count)
            # From another browser on the same account: the wait is the account's.
            refused = self.type_code(self.wrong_code(), self.sign_in(self.root))
            self.assertEqual((refused.status_code, refused.json()["code"]), (429, "wait"))
            self.assertLessEqual(refused.json()["retry_after"], wait)
            self.assertGreaterEqual(refused.json()["retry_after"], 1)
            self.device.refresh_from_db()
            self.assertEqual(self.device.throttling_failure_count, count, "a try during the wait is not judged")
            self.past_the_wait()

    def past_the_wait(self):
        self.device.throttling_failure_timestamp = timezone.now() - timedelta(hours=1)
        self.device.save(update_fields=["throttling_failure_timestamp"])

    def test_a_right_code_during_the_wait_is_told_to_wait_and_works_after(self):
        self.type_code(self.wrong_code())
        code = self.code_for(self.device)
        self.assertEqual(self.type_code(code).json()["code"], "wait")
        self.device.refresh_from_db()
        self.past_the_wait()
        self.assertEqual(self.type_code(code).status_code, 200)
        self.device.refresh_from_db()
        self.assertEqual(self.device.throttling_failure_count, 0)

    def test_one_accounts_wrong_codes_do_not_hold_up_another(self):
        other = self.make_owner("other")
        theirs = TOTPDevice.objects.create(user=other, name="phone", confirmed=True)
        self.type_code(self.wrong_code())
        self.assertEqual(self.type_code(self.code_for(theirs), self.sign_in(other)).status_code, 200)

    def test_no_confirmed_authenticator_means_set_one_up(self):
        # One left unconfirmed by an abandoned setup must not count, even with its right code.
        self.device.confirmed = False
        self.device.save(update_fields=["confirmed"])
        answer = self.type_code(self.code_for(self.device))
        self.assertEqual((answer.status_code, answer.json()["code"]), (403, "setup_required"))
        self.assert_needs_code(None)


class SwitchTests(UnlockFixture):
    """ADMIN_REQUIRE_OTP=False counts on a local server alone, and /account
    says what this server asks."""

    def account_code(self, api=None):
        return (api or self.api).get("/account").json()["site_admin"]["code"]

    @override_settings(ADMIN_REQUIRE_OTP=False, DEBUG=True)
    def test_a_local_server_can_switch_it_off(self):
        self.assertEqual(self.api.get("/site-admin/schema").status_code, 200)
        self.assertEqual(self.account_code(), "off")

    @override_settings(ADMIN_REQUIRE_OTP=False, DEBUG=False)
    def test_production_cannot(self):
        # The recovery flip for the Django admin leaves the site's code in place.
        self.assert_needs_code(None)
        self.assertEqual(self.account_code(), "on")

    @override_settings(ADMIN_REQUIRE_OTP=True, DEBUG=True)
    def test_a_local_server_asks_unless_told_not_to(self):
        self.assert_needs_code(None)

    def test_the_account_says_on_setup_or_off(self):
        self.assertEqual(self.account_code(), "on")
        self.device.delete()
        self.assertEqual(self.account_code(), "setup")
        self.assertEqual(self.account_code(self.sign_in(make_user("player"))), "off")
        with override_settings(SITE_ADMIN_ENABLED=False):
            self.assertEqual(self.account_code(), "off")


@override_settings(STORAGES=PLAIN_TEST_STORAGES, ADMIN_REQUIRE_OTP=True)
class FirstCodeTests(CalculatorTestCase):
    """The whole way in for a staff account that signs in with Google, Discord
    or Patreon and has no password: the steps in docs/admin.md, walked."""

    def setUp(self):
        self.owner = UnlockFixture.make_owner("owner")
        self.person = make_user("user_a1b2c3", is_staff=True)
        self.person.set_unusable_password()
        self.person.save()
        self.person.groups.add(Group.objects.get_or_create(name="Content editors")[0])

    def test_alone_they_cannot_reach_the_setup_page(self):
        browser = Client()
        login = browser.post(reverse("admin:login"), {"username": "user_a1b2c3", "password": "", "otp_token": ""})
        self.assertEqual(login.status_code, 200)
        setup = browser.get(reverse("admin:two_factor_setup"))
        self.assertRedirects(setup, reverse("admin:login"), fetch_redirect_response=False)

    def test_an_owner_sets_a_password_and_they_set_up_the_app(self):
        # 1. The owner, in the Django admin.
        self.client.force_login(self.owner)
        password = "a-first-password-91"
        answer = self.client.post(
            reverse("admin:auth_user_password_change", args=[self.person.pk]),
            {"password1": password, "password2": password, "usable_password": "true", "set-password": "Set password"},
        )
        self.assertEqual(answer.status_code, 302)
        # 2. The person, at /admin: handle and password, the code left blank.
        browser = Client()
        login = browser.post(
            reverse("admin:login"), {"username": "user_a1b2c3", "password": password, "otp_token": ""})
        self.assertRedirects(login, reverse("admin:two_factor_setup"), fetch_redirect_response=False)
        browser.get(reverse("admin:two_factor_setup"))
        device = TOTPDevice.objects.get(user=self.person)
        first = UnlockFixture.code_for(device)
        browser.post(reverse("admin:two_factor_setup"), {"code": first})
        device.refresh_from_db()
        self.assertTrue(device.confirmed)
        # 3. The site, with its own sign-in: the first code is spent, the next one opens it.
        person = CustomUser.objects.get(pk=self.person.pk)
        api = UnlockFixture.sign_in(person)
        self.assertEqual(api.post("/site-admin/unlock", {"code": first}, format="json").json()["code"], "wrong_code")
        device.refresh_from_db()
        device.throttle_reset()
        following = UnlockFixture.code_for(device, 1)
        answer = api.post("/site-admin/unlock", {"code": following}, format="json")
        self.assertEqual(answer.status_code, 200, answer.content)
        self.assertEqual(
            api.get("/site-admin/schema", **{HEADER: answer.json()["unlock"]}).status_code, 200)
