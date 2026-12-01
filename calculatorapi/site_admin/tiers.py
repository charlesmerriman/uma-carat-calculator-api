"""
The three tiers: which records the site's admin may open, and behind what.

    A  CONTENT   banners, events, umas, cards, skills, pages, the FAQ... Opened
                 with the site's sign-in, the staff flag and the account's own
                 Django permissions. Every write leaves a trail row.
    B  PEOPLE    accounts, supporters, players' plans, moderation, the numbers
                 every projection reads. Everything in A, plus an
                 authenticator code typed on the site (release 3; until then
                 nothing in B opens on the site at all).
    C  GATE      the admin's own security: staff and superuser flags, groups,
                 permissions, passwords, authenticators, tokens, the lockout
                 log. Never on the site; the Django admin only.

WHY THE LINE SITS WHERE IT DOES (owner, 2026-11-30)
----------------------------------------------------
The sign-in token is a bearer token with no second factor of its own, so
what it opens on its own is limited to content, where every write is in the
trail and can be put back. B adds the authenticator. C stays off the site
because it controls the authenticator and who is staff: if the weaker surface
could change those, a script that got onto the page during an unlocked
session could make itself an owner.

HOW A TABLE IS PLACED
---------------------
From content_snapshot's two lists, which a test already forces every table
onto, so a new table is placed the day it is added and lands in B (locked)
unless someone lists it as content:

  * Not in this app (auth's Group, tokens, django-otp, axes): C.
  * Listed in CONTENT_MODELS: A, except CalculationConstants, which is
    content but sits in B because every carat figure on the site reads it.
  * Everything else (PRIVATE_MODELS): B. The one exception is the admin's own
    trail, private because it must never leave production in a snapshot, but
    read without the code by design: the history of content is content work.
"""

from ..content_snapshot import CONTENT_MODELS

CONTENT = "A"
PEOPLE = "B"
GATE = "C"

# Content tables that still sit in B. Every projection on the site reads them.
CONTENT_BUT_LOCKED = frozenset({"CalculationConstants"})

# Private tables that read as A: the admin's own history.
ADMIN_OWN_TABLES = frozenset({"AdminChange"})

# Fields on a B table that are C: the gate itself. The site never shows or
# writes these, even unlocked; the Django admin keeps them.
GATE_FIELDS = {
    "CustomUser": frozenset({"is_staff", "is_superuser", "groups", "user_permissions", "password"}),
}


def tier_for(model):
    """CONTENT, PEOPLE or GATE for a model class."""
    meta = model._meta  # pylint: disable=protected-access
    if meta.app_label != "calculatorapi":
        return GATE
    name = meta.concrete_model.__name__
    if name in ADMIN_OWN_TABLES:
        return CONTENT
    if name in CONTENT_MODELS and name not in CONTENT_BUT_LOCKED:
        return CONTENT
    return PEOPLE
