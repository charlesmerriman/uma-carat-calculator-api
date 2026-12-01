"""
Admin mode: editing the site from the site (notes/admin-mode-plan.md).

Staff accounts get a second way to do what the Django admin does: on the page
they are looking at, and in an Admin panel on the site. This package is the
server half. It is built in steps; what is here so far:

  tiers.py         which records the site may open at all (A content, B people
                   and settings behind an authenticator code, C never)
  registry.py      which panel page each admin page belongs to
  access.py        `can()`, the ONE function that decides who may do what
  trail.py         the change trail: an AdminChange row for every admin write
  django_admin.py  the mixin that writes that row from the Django admin's saves

THE RULE THIS PACKAGE KEEPS
---------------------------
A content write route on the sign-in token meets the conditions the PvP guide
editor set (.claude/rules/auth-privacy.md, "A content write route on the
token"), widened to all content: one function decides from the account's own
staff flag (access.can), every write leaves a row with its author
(trail.record), and without the authenticator unlock it touches content
tables only (tiers.CONTENT). The rule file is .claude/rules/site-admin.md.
"""
