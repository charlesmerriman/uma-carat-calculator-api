"""
Who may do what in Admin mode. `can()` is the ONE function that decides.
Every site admin route asks it, and GET /account reads it (through
`account_block`) to tell the client what to draw.

THE ANSWER, IN ORDER
--------------------
1. Admin mode is switched on for the whole site (settings.SITE_ADMIN_ENABLED,
   the kill switch).
2. The account is active and staff. The staff flag is required; a permission
   held without it opens nothing, as in the Django admin.
3. The table's tier allows it (tiers.py): A always, B only after the
   authenticator unlock (release 3, so never yet), C never.
4. The table's own Django admin page says yes: its has_view_permission,
   has_add_permission, has_change_permission or has_delete_permission. So an
   account can do on the site exactly what it can do in the Django admin and
   nothing more. The "Content editors" group still cannot open Users, and
   a change-only page (SitePage, CalculationConstants) stays change-only. No
   second permission system exists to drift from the first.

WHAT IT DOES NOT ASK: the Django admin's second factor. The site is signed in
through Google, Discord or Patreon, never a password (nothing on the API takes
one), and tier A is the guide editor's arrangement widened to all content.
The authenticator comes back for tier B, as its own unlock.

HOW THIS DIFFERS FROM THE GUIDE EDITOR, ON PURPOSE
--------------------------------------------------
pvp_guide_editing.can_edit lets every staff account edit guides, and a
permission alone does not count (the owner's call for guides, 2026-10-21).
Here the staff flag is necessary but not enough: the account's permissions
decide which tables open.
"""

from django.conf import settings
from django.contrib import admin

from . import registry, tiers

VIEW = "view"
ADD = "add"
CHANGE = "change"
DELETE = "delete"
_CHECKS = {
    VIEW: "has_view_permission",
    ADD: "has_add_permission",
    CHANGE: "has_change_permission",
    DELETE: "has_delete_permission",
}


def enabled():
    """The kill switch. Off, nobody is a site admin and every route is 404."""
    return bool(settings.SITE_ADMIN_ENABLED)


def is_site_admin(user):
    """An active staff account, while Admin mode is switched on."""
    if not enabled():
        return False
    if user is None or not user.is_authenticated or not user.is_active:
        return False
    return bool(user.is_staff)


def unlocked(request):  # pylint: disable=unused-argument
    """Whether this request carries a live authenticator unlock (tier B).
    The unlock arrives in release 3 (`POST /site-admin/unlock`); until then
    nothing is unlocked, so nothing in tier B opens on the site."""
    return False


def can(request, model, action):
    """Whether `request.user` may `action` ("view", "add", "change",
    "delete") records of `model` on the site. Model-level, like the Django
    admin's own checks with no object."""
    if action not in _CHECKS:
        raise ValueError(f"Unknown admin action {action!r}")
    if not is_site_admin(request.user):
        return False
    tier = tiers.tier_for(model)
    if tier == tiers.GATE:
        return False
    if tier == tiers.PEOPLE and not unlocked(request):
        return False
    if not admin.site.is_registered(model):
        return False
    model_admin = admin.site.get_model_admin(model)
    return bool(getattr(model_admin, _CHECKS[action])(request))


def sections_for(request):
    """The keys of the Admin panel pages this account may open, in order: a
    page opens when the account may view at least one table on it, or when
    it is open to every site admin (registry.py)."""
    if not is_site_admin(request.user):
        return []
    return [
        section.key
        for section in registry.SECTIONS
        if section.always or any(can(request, model, VIEW) for model in section.models())
    ]


def pages_for(request):
    """The keys of the panel's pages this account may open, in order, in the
    overhaul's shape (registry.PAGES): a page opens when one of its sections
    does, or when it is open to every site admin."""
    open_sections = set(sections_for(request))
    if not open_sections:
        return []
    return [
        page.key for page in registry.PAGES
        if page.always or open_sections.intersection(page.sections)
    ]


def account_block(request):
    """GET /account's `site_admin`: whether to offer Admin mode at all, which
    panel pages to draw, and the unlock's state ("none" until release 3).
    Every write is checked again server side, so a spoofed block opens
    nothing.

    `sections` is the shape the web has read since release 1; `pages` is the
    overhaul's (registry.py). Both are sent until the web that reads `pages`
    has been live for a release."""
    on = is_site_admin(request.user)
    return {
        "on": on,
        "sections": sections_for(request) if on else [],
        "pages": pages_for(request) if on else [],
        "unlock": "none",
    }
