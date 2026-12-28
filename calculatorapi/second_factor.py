"""The authenticator code, asked the same way in both admins: the Django admin
(admin_site.py) and Admin mode on the site (site_admin/unlock.py).

An account has at most one authenticator app (`authenticator_for`), set up at
its first Django admin login and nowhere else. Both admins check codes against
that one device, so a code used in one is spent in the other, and wrong codes
count together.

THE OFF SWITCH, AND WHY IT MEANS LESS ON THE SITE
-------------------------------------------------
ADMIN_REQUIRE_OTP=False drops the Django admin's code anywhere, production
included: it is the way back in for an owner who lost the phone and the backup
codes, and a password still stands in front of it. Admin mode has no password
in front of it, only the site sign-in, so there the switch counts on a local
server alone (DEBUG on). Flipping it in production to let one person back into
the Django admin must not open every table on the site to a sign-in by itself.
"""

import re

from django.conf import settings
from django_otp.plugins.otp_totp.models import TOTPDevice

# [0-9] and not str.isdigit(), which says yes to digits of other scripts.
_APP_CODE = re.compile(r"[0-9]{6}")


def otp_required():
    """Whether the Django admin asks for a second factor right now. Read at
    call time, not import time, so override_settings works in tests and a flip
    in the dashboard takes effect on the next restart with no code change."""
    return settings.ADMIN_REQUIRE_OTP


def site_code_required():
    """Whether Admin mode on the site asks for the code: always, except on a
    local server that switched it off (see the module docstring)."""
    return settings.ADMIN_REQUIRE_OTP or not settings.DEBUG


def authenticator_for(user):
    """The user's CONFIRMED authenticator-app device, or None. One left
    unconfirmed by an abandoned setup proves nothing and is never returned."""
    return TOTPDevice.objects.devices_for_user(user, confirmed=True).first()


def normalised_code(raw):
    """What people type: "123 456", or a backup code in capitals."""
    return (raw or "").replace(" ", "").strip().lower()


def looks_like_app_code(code):
    return bool(_APP_CODE.fullmatch(code))
