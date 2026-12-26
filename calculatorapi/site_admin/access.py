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
   shorter unlock release 3 brings (so never yet), C never.
4. The table's own Django admin page says yes: its has_view_permission,
   has_add_permission, has_change_permission or has_delete_permission. So an
   account can do on the site exactly what it can do in the Django admin and
   nothing more. The "Content editors" group still cannot open Users, and
   a change-only page (SitePage, CalculationConstants) stays change-only. No
   second permission system exists to drift from the first.

THE AUTHENTICATOR CODE IS ASKED BESIDE IT, NOT IN IT. Every /site-admin/ route
refuses a request with no proof of a code before `can()` is ever reached
(views/site_admin.py `_gate`, unlock.py). `can()` stays a question about the
account, because GET /account asks it too, to say what to draw, before any
code has been typed.

HOW THIS DIFFERS FROM THE GUIDE EDITOR, ON PURPOSE
--------------------------------------------------
pvp_guide_editing.can_edit lets every staff account edit guides, and a
permission alone does not count (the owner's call for guides, 2026-10-21).
Here the staff flag is necessary but not enough: the account's permissions
decide which tables open.
"""

from django.conf import settings
from django.contrib import admin

from . import registry, tiers, unlock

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
    """Whether tier B (people and settings) is open to this request. Not yet,
    for anyone, whatever code they typed: release 3 opens it, by reading
    unlock.py's proof with a shorter age than content's 14 days."""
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
    panel pages to draw, whether to ask for the authenticator code (`code`:
    unlock.state_for, "off" for everyone else), and tier B's own unlock
    ("none" until release 3). Every request is checked again server side, so a
    spoofed block opens nothing.

    `sections` is the shape the web has read since release 1; `pages` is the
    overhaul's (registry.py). Both are sent until the web that reads `pages`
    has been live for a release."""
    on = is_site_admin(request.user)
    return {
        "on": on,
        "sections": sections_for(request) if on else [],
        "pages": pages_for(request) if on else [],
        "code": unlock.state_for(request.user) if on else "off",
        "unlock": "none",
    }
