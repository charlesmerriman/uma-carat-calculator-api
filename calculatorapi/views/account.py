"""
GET    /account — who the caller is, and what they are entitled to.
PATCH  /account — change the preferences an account has: a display name, the
                  list of favourite umas ("oshis") whose first entry is their
                  picture, whether their supporter tier shows in the
                  gallery (show_supporter_badge), and whether the home page's
                  supporter list names them (show_name_on_supporters).
DELETE /account — remove the caller's account and everything that is theirs.

WHY THIS IS ITS OWN ROUTE
-------------------------
Until now the SPA decided "is someone signed in?" by asking whether a token
string was sitting in localStorage. That answers a question about the BROWSER,
not about the account: it cannot say who the user is, and it cannot say whether
they are entitled to anything. Every feature that needs a real answer — a
supporter badge in the navbar, suppressing ads for supporters, gating a
supporter-only feature — needs one place to ask, on every route.

It is deliberately NOT a key on /calculator-data, for two reasons:

  * That response is already the largest the API serves, and the answer is
    needed on the home page, the FAQ and the changelog — none of which fetch
    calculator data at all.
  * Everything in it but the user-scoped keys is served out of a shared
    process-wide cache (see public_payload_cache.py). Entitlement must never
    be answerable from a cache keyed on anything but the requesting user.

Same reasoning that gives GET /supporters its own route rather than a corner of
the calculator payload.

WHAT IT DELIBERATELY DOES NOT RETURN
------------------------------------
No `subject_id`, for any provider. That is the opaque per-provider id the whole
sign-in design exists to avoid spreading around (see models/social_account.py),
and being behind IsAuthenticated is not on its own what keeps it off the wire —
the serializer's EXPLICIT FIELD LIST is. That list plays exactly the role
PatreonSupporterSerializer's does for the supporter email: it is the one thing
standing between a private column and a response body. Add a field to it only
with a reason that survives being written down.

No provider picture either. The account holds NO profile attribute
(models/social_account.py); `avatar_url` here is the site's own art — the first
of the person's oshis — or null.

SUPPORTER STATUS IS DERIVED ON EVERY REQUEST
--------------------------------------------
`supporter` is computed from the linked PatreonSupporter row each time, never
read from a flag on the account — see calculatorapi/benefits.py for why that
matters more than it looks like it should.

`benefits` is a list of keys rather than a set of booleans so the client never
has to reimplement the tier arithmetic: whether "ad_free" needs any paid tier or
a specific one is decided in one place on the server, and adding a benefit later
does not change the response SHAPE, only its contents.

See patreon-accounts-plan.md, Phase 2.

ACCOUNT PREFERENCES
-------------------
PATCH writes the preferences and nothing else. The serializer's
field list is the whitelist: `username` is the row's identity and is never
editable, and every calculator stat has its own route (/calculator-data). One
write route for account preferences rather than one per field, so the account
page has one form to submit and one error shape to show.

None of it is provider data. The display name and a content creator's channel
link are something the person typed and the oshis are the site's own art, so
the OAuth scopes and oauth.Identity are untouched by this — the
no-profile-attribute rule in models/social_account.py is about what we LEARN
from a provider, and these are things the person TELLS us. The display name is still personal data (a chosen
name is), and so is the channel link, so purge_user_pii blanks both; the oshis
are not, and survive.

THE CHANNEL LINK
----------------
`channel_url` is written only by somebody staff marked a content creator, and
only as an address channel_links.clean() built from the one they pasted. It is
public on their profile card and nowhere else. GET answers with `channel`, the
same shape the card gets.

The display name is public in two places only: beside the gallery posts and
comments the person makes (public_identity.py), and on GET /supporters while
their Patreon is linked and `show_name_on_supporters` is on (on by default,
the team 2026-12-11; views/patreon_supporters.py). The supporter list shows no
Patreon-side name any more (notes/supporter-names-plan.md).

OSHIS: ONE FOR EVERYONE, MORE FOR SUPPORTERS (AND STAFF)
---------------------------------------------------------
`oshis` is the ordered list of favourite umas a person picked; the FIRST is
their picture. The UI calls them "your favorite uma musume"; the wire keeps
the name it shipped with. How many they may hold is `benefits.oshi_slots(user)`
— 1 for any signed-in account, 3 / 5 / 7 by tier (the free slot plus 2, 4 or
6), and OSHI_SLOT_CAP for staff and content creators regardless of tier — and GET reports it as
`oshi_slots` so the page can draw that many tiles. It is a count the server
has already resolved, not a tier order for the client to do arithmetic on.
Staff get full oshi access on top of, not instead of, a real Patreon
entitlement — `supporter` in the response is unaffected, so a staff member who
is not a patron still sees `is_supporter: false` there; only the slot count
(and therefore the picker) is unlocked.

Until 2026-10-07 the free count was 0 and the picture itself was the perk.
Now the perk is the extra slots, and the lapse rule below is what keeps a
lapsed supporter's picture: the first row is always covered.

A lapse or a downgrade never deletes a pick and never rejects a save the
person could have made before it (the same rule /calculator-data applies to
premium rows). Every stored row is returned regardless of entitlement, so the
page can show the ones no longer covered; the picture is the first row while
`oshi_slots >= 1`, which every signed-in account now clears. PATCH refuses only
what is NEW: a list longer than the slot count is a 400 unless every id in it
is already stored — reordering and removing among rows you already hold is
always allowed, adding past your entitlement never is. The same "only what is
new" test applies the picker's rules: an id being added must be on offer
(Uma.pickable: pictured, not the "(All)" placeholder), and a costume variant
("Special Week (Summer)") may be added only by a supporter or staff
(benefits.oshi_variants, reported as `oshi_variants` so the picker can lock
those tiles). A held row that a rule would now refuse may be kept.

DELETING AN ACCOUNT
-------------------
Self-serve, on the same route, because an account that holds no email has no
other way to ask. See _delete_account for exactly what goes and what stays —
the short version is that everything the PERSON entered goes with them, and
the one row that is about someone else's records (their Patreon pledge) loses
only its pointer to the account.
"""

import unicodedata

from django.db import IntegrityError, transaction
from django.utils import timezone
from rest_framework import permissions, serializers, status
from rest_framework.decorators import api_view, permission_classes
from rest_framework.response import Response

from calculatorapi import (
    benefits, channel_links, gallery, gallery_moderation, notifications, public_identity, pvp_guide_editing,
)
from calculatorapi.save_only import save_only
from calculatorapi.site_admin import access as site_admin_access
from calculatorapi.views import notifications as notification_views
from calculatorapi.models import (
    OSHI_SLOT_CAP,
    CustomUser,
    GalleryPost,
    SocialAccount,
    Uma,
    UserOshi,
)


class LinkedProviderSerializer(serializers.ModelSerializer):
    """One linked identity, reduced to what a UI needs to draw a row.

    `provider` is the raw stored value ("google", "discord"), not its display
    label: the client keys off it to decide what is already linked, and how to
    spell it for a human is a presentation decision that belongs in the SPA.
    """

    # created_at is a DateTimeField, and DRF's DateField REFUSES to coerce a
    # datetime rather than silently dropping a timezone — so the conversion is
    # explicit here. `localdate` resolves against settings.TIME_ZONE, which is
    # UTC for this project, matching every other date the API emits.
    #
    # A date rather than a timestamp because the exact minute someone linked an
    # account is a detail about a person that no screen needs — the same
    # reasoning that keeps PatreonSupporter.patron_since a DateField.
    linked_at = serializers.SerializerMethodField()

    class Meta:
        model = SocialAccount
        # THE PRIVACY BOUNDARY — read the module docstring before adding to it.
        # `subject_id` and the internal row id are absent deliberately.
        fields = ["provider", "linked_at"]

    def get_linked_at(self, obj):
        return timezone.localdate(obj.created_at)


# The ONE format character a display name may contain: the zero-width joiner
# that glues multi-person emoji together. Every other invisible or control
# character is refused below.
_ZERO_WIDTH_JOINER = "\u200d"

# One message for both the pre-check and the constraint backstop, so a race
# reads the same as an ordinary collision.
DISPLAY_NAME_TAKEN = "That name is taken."
# The same pairing for the channel link.
CREATORS_ONLY = "Only content creators can add a channel."


class AccountPreferencesSerializer(serializers.ModelSerializer):
    """The body of PATCH /account: what a person may change about their account.

    THE FIELD LIST IS THE WHITELIST. A ModelSerializer writes exactly the
    fields it lists and ignores every other key in the body, so `username`,
    `is_staff` and the calculator stats cannot be reached through this route
    no matter what is posted. The test module pins that.

    Always used with partial=True: sending one field leaves the other alone.
    """

    # The whole ordered list, replaced on every write. The queryset here is
    # looser than the picker's on purpose: every uma with a picture resolves,
    # so a row a person picked before a rule existed still parses and can be
    # kept or reordered. Whether a NEW pick is allowed is checked in
    # validate_oshis (Uma.pickable, and the costume-variant perk), next to the
    # slot rule, where "only what is added is tested" can explain itself. The
    # cap is the table's, not the person's.
    oshis = serializers.ListField(
        child=serializers.PrimaryKeyRelatedField(
            queryset=Uma.objects.exclude(image="").exclude(image__isnull=True)
        ),
        required=False,
        max_length=OSHI_SLOT_CAP,
    )
    # Declared, so the column's 100 characters don't judge what was PASTED: a
    # name in another script arrives percent-encoded and longer than that. What
    # is stored is what channel_links builds, which always fits.
    channel_url = serializers.CharField(required=False, allow_blank=True)

    class Meta:
        model = CustomUser
        # show_supporter_badge: the person's switch for their tier and look
        # beside gallery posts and comments (public_identity.poster_block).
        # show_shared_plans_on_card: the same, for their profile card.
        # show_name_on_supporters: whether the home page's supporter list
        # thanks them by their display name (views/patreon_supporters.py).
        # notifications_off: the bell's kinds this person switched off.
        # channel_url: a content creator's link. `content_creator` itself is
        # staff's to set and must never join this list.
        fields = [
            "display_name", "oshis", "show_supporter_badge", "show_shared_plans_on_card",
            "show_name_on_supporters", "notifications_off", "channel_url",
        ]

    def validate_notifications_off(self, keys):
        """A list of known kind keys (notifications.KINDS), each once, kept in
        KINDS' order so the stored list never depends on the click order."""
        if not isinstance(keys, list) or not all(isinstance(key, str) for key in keys):
            raise serializers.ValidationError("Send a list of notification kinds.")
        unknown = set(keys) - set(notifications.KINDS)
        if unknown:
            raise serializers.ValidationError(f"Unknown notification kind: {sorted(unknown)[0]}.")
        return [kind for kind in notifications.KINDS if kind in keys]

    def validate_oshis(self, umas):
        """Distinct, on offer, and never MORE than the person is entitled to hold.

        Every check tests only what the list ADDS, deliberately. A supporter
        whose tier dropped from seven slots to five still owns seven rows;
        refusing every save until they delete two would make the page unusable
        exactly when it should be helping them tidy up. So a list longer than
        the slot count is fine as long as it introduces nothing new — reorder,
        remove, keep — and a 400 the moment it adds. Likewise a held pick a
        rule would now refuse (a costume variant after a lapse) stays valid in
        the list; only a fresh one is refused.
        """
        ids = [uma.pk for uma in umas]
        if len(set(ids)) != len(ids):
            raise serializers.ValidationError("The same uma can't be picked twice.")

        stored = set(self.instance.oshis.values_list("uma_id", flat=True))
        added = [uma for uma in umas if uma.pk not in stored]
        added_ids = [uma.pk for uma in added]
        if added and Uma.pickable().filter(pk__in=added_ids).count() != len(added):
            # The picker never offers one of these, so a request naming one
            # is not coming from the page.
            raise serializers.ValidationError("That one can't be picked.")
        if any(uma.is_costume_variant for uma in added) and not benefits.oshi_variants(
            self.instance
        ):
            raise serializers.ValidationError(
                "Costume variants are a Patreon supporter perk."
            )

        slots = benefits.oshi_slots(self.instance)
        if len(ids) > slots and added:
            # The free count is the one no pledge (and no staff flag) can
            # produce, so it alone identifies a free account here.
            if slots == benefits.FREE_OSHI_SLOTS:
                message = "Free accounts get one favorite. Patreon supporters get more."
            else:
                message = f"Your tier covers {slots} favorites."
            raise serializers.ValidationError(message)
        return umas

    def update(self, instance, validated_data):
        """Write the account's own columns (save_only), then the oshis.

        Replace-all rather than a diff: the list is at most five long, the
        positions have to be renumbered from 0 anyway so that "the first" is
        always position 0, and a delete-then-insert inside one transaction
        cannot leave a half-applied order behind.
        """
        umas = validated_data.pop("oshis", None)
        with transaction.atomic():
            save_only(instance, validated_data)
            if umas is not None:
                instance.oshis.all().delete()
                UserOshi.objects.bulk_create(
                    UserOshi(user=instance, uma=uma, position=position)
                    for position, uma in enumerate(umas)
                )
        return instance

    def validate_channel_url(self, value):
        """The channel, rebuilt by channel_links.clean(). Blank removes it, and
        is all somebody who isn't a creator may send."""
        if not value:
            return ""
        if not self.instance.content_creator:
            raise serializers.ValidationError(CREATORS_ONLY)
        try:
            url = channel_links.clean(value)
            # The name is public beside a display name, so it passes the same
            # words list. Not the whole address: a channel id is random letters
            # nobody chose.
            gallery_moderation.check_text(channel_links.describe(url)["label"], allow_links=True)
        except (channel_links.NotAChannel, gallery_moderation.TextRefused) as refusal:
            raise serializers.ValidationError(str(refusal)) from refusal
        return url

    def validate_display_name(self, value):
        """Refuse invisible and control characters, and a name someone else has.

        DRF has already stripped surrounding whitespace (CharField's default
        trim_whitespace) and enforced the model's 32-character cap. What is
        left to catch is a name that LOOKS blank or breaks a line: control
        characters (category Cc), format characters such as zero-width spaces
        and bidi overrides (Cf), surrogates (Cs), private use (Co) and
        unassigned code points (Cn). The zero-width joiner is the one Cf
        character let through, because family and profession emoji need it.

        Then uniqueness, ignoring case: display names will be visible to other
        users through future features, so nobody may take a name another
        account already goes by, and nobody may take another account's HANDLE
        either (a chosen "user_b7e2d0" would impersonate whoever holds it).
        The model's constraint is the backstop for a race; this check is what
        turns it into a friendly 400 with the field named. Blank is exempt,
        and re-saving your own name is not a collision.
        """
        for char in value:
            if unicodedata.category(char).startswith("C") and char != _ZERO_WIDTH_JOINER:
                raise serializers.ValidationError(
                    "That name has characters that can't be shown."
                )
        if not value and GalleryPost.objects.filter(author=self.instance).exists():
            # A post shows the name, and a post with no name would show
            # nobody. Refused with the reason rather than taking the posts
            # down behind the person's back. Comments do not block it: with
            # the name blank they read "Unnamed trainer", which is also how
            # someone withdraws their name from old comments.
            raise serializers.ValidationError("Take your gallery posts down first.")
        try:
            # The name is public beside gallery posts and comments, so it
            # passes the same blocked-terms list. Links are not refused here:
            # 32 characters with no spaces are the account rules' business.
            gallery_moderation.check_text(value, allow_links=True)
        except gallery_moderation.TextRefused as refusal:
            raise serializers.ValidationError(str(refusal)) from refusal
        if value:
            others = CustomUser.objects.exclude(pk=self.instance.pk)
            if others.filter(display_name__iexact=value).exists() or others.filter(
                username__iexact=value
            ).exists():
                raise serializers.ValidationError(DISPLAY_NAME_TAKEN)
        return value


def _supporter_block(supporter):
    """The caller's Patreon entitlement, from the already-resolved row (or None).

    When there is no entitlement the block carries `is_supporter` and NOTHING
    ELSE — no null tier fields, no empty benefits list. A null tier name sitting
    next to `is_supporter: false` is an invitation for a client to render an
    empty badge or read the absence of a tier as a tier.

    NOTE WHAT IS ABSENT even when they ARE a supporter: no display name, no
    email, no `patreon_user_id`, no supporter row id. The account owner has no
    use for any of it, and it is the same field-list discipline the linked
    providers are under above.
    """
    if supporter is None:
        return {"is_supporter": False}
    return {
        "is_supporter": True,
        # The tier NAME, which is what a badge shows. Not `order` — that is an
        # internal display rank the client has no business doing maths on; the
        # server has already done that maths to produce `benefits`.
        "tier": supporter.tier.name,
        "benefits": benefits.benefit_keys_for(supporter),
    }


def _delete_account(user):
    """Delete `user` and everything that is theirs. 204, or 403 for staff.

    WHAT GOES: the CustomUser row and, by cascade, its API token, its
    SocialAccount rows, its oshis, its pull records and every planned banner,
    purchase, campaign note and step-up selection. Signing in again with the same provider
    creates a fresh, empty account — the (provider, subject_id) pair is gone,
    so nothing resolves back to this one. There is no undo and no recovery
    path: we hold no email to send anything to, by design, which is why the
    account page makes the person type a confirmation before it sends this.

    Their gallery content goes through gallery.erase_users first: posts,
    votes and comments (a comment others replied to stays as "[deleted]",
    with no text and no author).

    WHAT STAYS, with its pointer cleared:
      * Their PatreonSupporter row (linked_user is SET_NULL). It is a fact
        about a pledge, not about this account: it keeps its publication
        consent and pledge date exactly as it does on an unlink, a lapse or a
        purge. That table is not ours to delete from.
    That is the model's on_delete rule doing the work, so this function
    cannot drift from them; the tests pin the outcome rather than the code.

    STAFF ARE REFUSED. Their accounts carry a real password and admin
    permissions and are managed in the admin, where a deletion is deliberate
    and logged. A route reachable with a bearer token should not be able to
    remove an administrator.
    """
    if user.is_staff:
        return Response(
            {"error": "Staff accounts are managed in the admin."},
            status=status.HTTP_403_FORBIDDEN,
        )
    with transaction.atomic():
        # Before the row goes: a comment's author is SET_NULL, which would
        # leave its text behind. erase_users clears it, or removes it.
        gallery.erase_users([user])
        user.delete()
    return Response(status=status.HTTP_204_NO_CONTENT)


def _account_summary(request):
    """The GET /account body. PATCH returns the same thing after writing.
    Takes the request, not the user: `site_admin` asks the Django admin's own
    permission checks, which take a request.

    Staff are not a special case. They sign in with a password and so hold no
    SocialAccount rows at all, which simply makes `linked_providers` empty —
    a correct answer, not an error, and worth a test so it stays that way.
    """
    user = request.user
    linked = SocialAccount.objects.filter(user=user).order_by("created_at")
    # One entitlement lookup feeds the supporter block, the slot count and the
    # picture, so the three can never disagree within one response.
    supporter = benefits.entitled_supporter(user)
    complimentary = benefits.is_complimentary(user)
    slots = benefits.oshi_slots_for(supporter, complimentary=complimentary)
    oshis = public_identity.oshi_rows(user)

    return {
        # The generated handle ("user_a3f9c1"), never a real name — social
        # sign-in deliberately never learns one. Included so the account
        # page has something to show and two accounts can be told apart.
        "username": user.username,
        # The name they chose, or "" when they have not. Not null: "" is the
        # stored value, and the client shows the handle in its place.
        "display_name": user.display_name,
        # Whether their tier and look show beside their gallery posts and
        # comments. Their own switch; the pledge itself is unaffected.
        "show_supporter_badge": user.show_supporter_badge,
        # Whether the home page's supporter list names them by display_name
        # while their Patreon is linked. On by default.
        "show_name_on_supporters": user.show_name_on_supporters,
        # Whether their shared plans are listed on their profile card.
        "show_shared_plans_on_card": user.show_shared_plans_on_card,
        # null, not "", when there is no picture: the client draws its own
        # fallback on null and would try to load "" as an image.
        "avatar_url": public_identity.current_avatar_url(oshis, slots),
        # The same picture's layered art, or null: drawn where the picture is
        # framed (the favorites card), never in the frameless navbar.
        "avatar_layers": public_identity.current_avatar_layers(oshis, slots),
        # Every pick, in order, covered or not; and how many the account
        # covers (1 free, more by tier). Top-level and not inside the
        # supporter block because a free account has a count too.
        "oshis": oshis,
        "oshi_slots": slots,
        # The umas the rainbow frame goes on: every outfit of each COVERED
        # pick (Uma.outfit_ids). Resolved here because only the server knows
        # which outfits share a character; the pages just test membership.
        # `oshis` keeps the exact picks, for the picker and the account page.
        "oshi_uma_ids": Uma.outfit_ids(row["id"] for row in oshis[:slots]),
        # Whether a costume variant may be ADDED. Resolved here like the slot
        # count (supporter, creator or staff), so the picker locks the right tiles
        # without a second copy of the rule.
        "oshi_variants": benefits.oshi_variants_for(supporter, complimentary=complimentary),
        # The limits a pledge raises, as numbers (benefits.LIMITS), and the most
        # anyone gets of each, so "supporters can keep up to 60" is said with
        # the real number and never to somebody who has it.
        "limits": benefits.limits_for(supporter, complimentary=complimentary),
        "highest_limits": benefits.highest_limits(),
        # Whether the ad script should show this account no ads (supporter,
        # creator or staff). The client adds a body class on true and Raptive's layout
        # honours it; nothing here changes what the API serves.
        "ad_free": benefits.ad_free_for(supporter, complimentary=complimentary),
        # Whether features still in early access open for them (supporter,
        # creator, staff, or granted in the admin); the client knows which features
        # those are.
        "early_access": benefits.early_access_for(
            supporter, complimentary=complimentary, granted=user.early_access
        ),
        # Whether staff marked them a content creator. Draws the label on
        # their own Account page; what it opens is already in the fields
        # above, and `supporter` below stays about the pledge alone.
        "content_creator": user.content_creator,
        # Their channel link as their profile card shows it, or null.
        "channel": public_identity.channel_for(user),
        # Whether the PvP page offers this account the guide editor (staff
        # only: pvp_guide_editing.can_edit). The client draws the tab on it;
        # every write is checked again server side, so a spoofed flag opens
        # nothing.
        "guide_editor": pvp_guide_editing.can_edit(user),
        # Admin mode (site_admin/access.py): {on, sections, unlock}. `on` offers
        # the switch in the profile menu (active staff, while the kill switch
        # is on); `sections` are the Admin panel pages this account's Django
        # permissions open. Same shape for everyone, so the client never
        # checks for a missing key. Every write is checked again server side.
        "site_admin": site_admin_access.account_block(request),
        # The bell's badge on page load, before its first poll
        # (notes/comment-notifications-plan.md).
        "unread_notifications": notification_views.unread_total(user),
        # The kinds they switched off; the Account page draws the switches.
        "notifications_off": user.notifications_off,
        "linked_providers": LinkedProviderSerializer(linked, many=True).data,
        "supporter": _supporter_block(supporter),
    }


def _update_preferences(request):
    """PATCH: write the preferences in the body, then answer as GET would.

    Errors come back in DRF's per-field shape ({"display_name": ["..."]})
    rather than this module's {"error": "..."} — this is the one route here
    that backs a FORM, and a form needs to know which field to mark.
    """
    serializer = AccountPreferencesSerializer(
        request.user, data=request.data, partial=True
    )
    serializer.is_valid(raise_exception=True)
    try:
        serializer.save()
    except IntegrityError:
        # A pre-check passed and the database then said no, because something
        # changed in between. Either staff took the creator switch off while
        # this link was being saved,
        if serializer.validated_data.get("channel_url") and not CustomUser.objects.filter(
            pk=request.user.pk, content_creator=True
        ).exists():
            return Response({"channel_url": [CREATORS_ONLY]}, status=status.HTTP_400_BAD_REQUEST)
        # or two people claimed the same display name in the same instant and
        # validate_display_name saw neither. Answer as the pre-check would have.
        # (The oshi write cannot collide: its constraints are per user, and the
        # rows are replaced inside one transaction.)
        return Response(
            {"display_name": [DISPLAY_NAME_TAKEN]}, status=status.HTTP_400_BAD_REQUEST
        )
    return Response(_account_summary(request))


@api_view(["GET", "PATCH", "DELETE"])
@permission_classes([permissions.IsAuthenticated])
def account_detail(request):
    """The signed-in user's account: read it, change its preferences, or remove it.

    401 for anonymous callers, which is what makes this usable as the client's
    source of truth: a token that has expired or been revoked server-side gets a
    401 here, so the SPA finds out and can drop it, rather than trusting a
    string in localStorage that stopped meaning anything.
    """
    if request.method == "DELETE":
        return _delete_account(request.user)
    if request.method == "PATCH":
        return _update_preferences(request)
    return Response(_account_summary(request))
