"""
Comment flair: a title beside the name on some accounts' comments, and for one
title a small mark too, shown to everyone who reads them. It is how the people who
make the site are told apart from its players.

THE TITLE IS A DJANGO GROUP'S NAME
----------------------------------
An account in the group "Comment title: PvP Advisor" has "PvP Advisor" beside
its name. So a title is given, reworded or taken away in the admin with no
deploy, and no person is named in this file.

A group and not a field. `CustomUser.early_access` is a field because it is read
on every request, where a group would cost a query each time. Flair is read only
when somebody opens a comment thread (one query for the whole page), and it is a
label on a handful of accounts, so it needs no column on every row and no
migration.

A title group holds no permissions and must never be given any: it is a label
and not a role. Groups are edited in the Django admin alone, and nothing on
PATCH /account reaches them, so a person can't give themselves a mark that says
"I make this site".

WHAT LEAVES THE SERVER is the words after the prefix and the look's key. Never
another group's name, and never whether the account is staff. It is not part of
public_identity's poster block: that block follows a person onto posts, cards
and the supporter list, and this belongs to comments only.
"""

from calculatorapi.models import CustomUser

TITLE_PREFIX = "Comment title: "

# Titles that mark the comment itself, not only the line with the name on it.
# The web developer's is a joke: a thin strip of hazard tape beside the picture
# (`.comment-tape` in the frontend's App.css).
HAZARD_TAPE = "hazard_tape"
LOOK_BY_TITLE = {"Web Developer": HAZARD_TAPE}


def flairs_for(users):
    """{user id: {"title", "look"}} for the people in `users` who have a title,
    in one query for the whole page. None is fine (a deleted comment's author).
    Somebody in two title groups gets the first by name, so it never flickers.
    """
    ids = {user.pk for user in users if user is not None}
    if not ids:
        return {}
    flairs = {}
    rows = CustomUser.objects.filter(
        pk__in=ids, groups__name__startswith=TITLE_PREFIX
    ).order_by("groups__name").values_list("pk", "groups__name")
    for user_id, group in rows:
        title = group.removeprefix(TITLE_PREFIX).strip()
        if title:
            flairs.setdefault(user_id, {"title": title, "look": LOOK_BY_TITLE.get(title)})
    return flairs
