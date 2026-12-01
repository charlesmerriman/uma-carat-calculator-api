"""
Admin mode: editing the site from the site (notes/admin-mode-plan.md).

Staff accounts get a second way to do what the Django admin does: on the page
they are looking at, and in an Admin panel on the site. This package is the
server half. It is built in steps; what is here so far:

  tiers.py         which records the site may open at all (A content, B people
                   and settings behind an authenticator code, C never)
  registry.py      which panel page each admin page belongs to, and resource names
  access.py        `can()`, the ONE function that decides who may do what
  trail.py         the change trail: an AdminChange row for every admin write
  django_admin.py  the mixin that writes that row from the Django admin's saves
  engine.py        reads and writes any table through its Django admin page's own
                   form classes (the API in views/site_admin.py)
  codec.py         between a form field and the JSON the site sends
  undo.py          Undo of one change, through the same save
  pickers.py       foreign key search, as the admin's autocomplete
  images.py        the picture library: list a folder, upload into one

THE RULE THIS PACKAGE KEEPS
---------------------------
A content write route on the sign-in token meets the conditions the PvP guide
editor set (.claude/rules/auth-privacy.md, "A content write route on the
token"), widened to all content: one function decides from the account's own
staff flag (access.can), every write leaves a row with its author
(trail.record), and without the authenticator unlock it touches content
tables only (tiers.CONTENT). The rule file is .claude/rules/site-admin.md.
"""
