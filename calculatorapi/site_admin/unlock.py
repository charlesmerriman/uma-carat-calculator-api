"""Admin mode's authenticator code (notes/admin-mode-code-plan.md).

A site sign-in is not enough to open Admin mode. The browser also sends proof
that this account typed a code from its authenticator app in the last 14 days:

    POST /site-admin/unlock {code}   ->  issue(): checks the code, answers the proof
    X-Admin-Unlock: <proof>          ->  is_open(): asked by the views' one gate

THE PROOF IS A SIGNED STRING, NOT A TABLE ROW. It names the account and the
authenticator, carries its own time, and is signed with SECRET_KEY plus the
account's current sign-in token. So with nothing stored and nothing to clean
up, it stops working when:

  - 14 days pass (the time is inside the signature);
  - the person signs out on any device (that deletes the token it is signed
    with; a new sign-in makes a new one);
  - the authenticator it was made with is deleted or replaced;
  - another account sends it (another token, another account inside).

The staff flag and the kill switch are asked before it, by the gate.

WHAT IT IS NOT: a second password. Anyone holding BOTH the sign-in token and
the proof from one browser can use them elsewhere until one of the above. It
closes the case where only the sign-in was taken, such as a stolen Google,
Discord or Patreon account.

WRONG CODES. django-otp counts them on the device row and doubles the wait
after each one in a row (1 s, 2 s, 4 s ...), across every browser and both
admins. The count has to be SAVED for that to mean anything, so nothing raises
inside _check's transaction: a rollback there would forgive every guess.
"""

import math
from datetime import timedelta

from django.core import signing
from django.db import transaction
from django.utils import timezone
from django_otp.plugins.otp_totp.models import TOTPDevice
from rest_framework.authtoken.models import Token

from calculatorapi import second_factor

HEADER = "X-Admin-Unlock"
# The Django admin's own sign-in lasts as long (SESSION_COOKIE_AGE's default).
MAX_AGE = timedelta(days=14)
# Its own salt: a sign-in or account-linking state is signed with the same key
# and must never pass here, nor this there.
_SALT = "calculatorapi.site-admin-unlock"

CODE_REQUIRED = {"code": "code_required", "error": "Enter your authenticator code."}


def _salt(token):
    return f"{_SALT}:{token.key}"


def _claims(user, device):
    return {"user": user.pk, "device": device.pk}


def proof_for(token, device):
    """The signed string itself. Only issue() hands one out, after a right
    code; the tests make their own here."""
    return signing.dumps(_claims(token.user, device), salt=_salt(token))


def is_open(request):
    """Whether this request carries a proof that still counts. Anything
    unreadable, from no header to somebody else's signed string, is a no."""
    if not second_factor.site_code_required():
        return True
    token = request.auth
    proof = request.headers.get(HEADER, "")
    if not proof or not isinstance(token, Token):
        return False
    try:
        claims = signing.loads(proof, salt=_salt(token), max_age=MAX_AGE)
    except signing.BadSignature:  # expired is one of these
        return False
    device = second_factor.authenticator_for(request.user)
    return device is not None and claims == _claims(request.user, device)


def state_for(user):
    """GET /account's `site_admin.code` for a site admin: "off" (this server
    asks for none), "on", or "setup" (no authenticator to check one with)."""
    if not second_factor.site_code_required():
        return "off"
    return "on" if second_factor.authenticator_for(user) else "setup"


def _check(user, code):
    """(device, seconds to wait). A device: the code was right, and is now
    spent. Seconds: too soon after a wrong one, and the code was not looked at.
    Neither: a wrong code, counted."""
    with transaction.atomic():
        # Locked, so two tries at once cannot both be judged as the first.
        confirmed = second_factor.authenticator_for(user)
        device = confirmed and TOTPDevice.objects.select_for_update().filter(pk=confirmed.pk, confirmed=True).first()
        if device is None:
            return None, 0
        allowed, why = device.verify_is_allowed()
        if not allowed:
            left = (why["locked_until"] - timezone.now()).total_seconds()
            return None, max(1, math.ceil(left))
        # Saves either way: the step just used, or one more wrong code.
        return (device if device.verify_token(code) else None), 0


def issue(request, raw):
    """Check a typed code. (HTTP status, body): 200 {unlock, expires_at}, or a
    refusal with its `code`. An answer rather than an exception, so nothing
    here can unwind _check's transaction and lose the count."""
    if second_factor.authenticator_for(request.user) is None:
        return 403, {"code": "setup_required", "error": "Set up your authenticator first."}
    wrong = 400, {"code": "wrong_code", "error": "That code didn't work. Try the next one the app shows."}
    code = second_factor.normalised_code(raw) if isinstance(raw, str) else ""
    # Six digits or nothing: a backup code belongs to the Django admin, and one
    # typed here is refused before it could count against anything.
    if not second_factor.looks_like_app_code(code):
        return wrong
    device, wait = _check(request.user, code)
    if wait:
        error = f"Too many wrong codes. Try again in {wait} seconds."
        return 429, {"code": "wait", "error": error, "retry_after": wait}
    if device is None:
        return wrong
    return 200, {"unlock": proof_for(request.auth, device), "expires_at": timezone.now() + MAX_AGE}
