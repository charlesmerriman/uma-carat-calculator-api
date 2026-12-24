"""
Comment flair: a look some accounts' comments wear, for everyone who reads them.

Today there is one, the web developer's, and it is a joke: the site puts the
comment in a hazard-taped frame (frontend components/pvp/gallery/LoudComment.tsx).

WHO HAS IT IS A DJANGO GROUP, not a field and not a name in this file
--------------------------------------------------------------------
`CustomUser.early_access` is a field because it is read on every request, where
a group would cost a query each time. Flair is read only when somebody opens a
comment thread (one query for the whole page), and it is a label on a handful
of accounts, so it needs no column on every row and no migration. Adding or
removing an account in the admin is the on and off switch, with no deploy.

The group need not exist: without it nobody has flair. It holds no permissions
and must never be given any, because it is a costume and not a role.

Groups are edited in the Django admin alone. Nothing on PATCH /account reaches
them, so a person can't give themselves the mark that says "I built this".

WHAT LEAVES THE SERVER is a key on the comment, never the group's name, and
never whether the account is staff. It is deliberately not part of
public_identity's poster block: that block follows a person onto posts, cards
and the supporter list, and this belongs to comments only.
"""

from calculatorapi.models import CustomUser

WEB_DEVELOPER = "web_developer"

# Group name (what the admin shows) -> the key the site draws a look from.
# Another look is one line here and one component on the site.
FLAIR_BY_GROUP = {
    "Comment flair: Web Developer": WEB_DEVELOPER,
}


def flairs_for(users):
    """{user id: flair key} for the people in `users` who have one, in one
    query for the whole page. None is fine (a deleted comment's author)."""
    ids = {user.pk for user in users if user is not None}
    if not ids:
        return {}
    return {
        user_id: FLAIR_BY_GROUP[group]
        for user_id, group in CustomUser.objects.filter(
            pk__in=ids, groups__name__in=FLAIR_BY_GROUP
        ).values_list("pk", "groups__name")
    }
