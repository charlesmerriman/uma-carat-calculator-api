"""HTTP surface for the Patreon thank-you list: one public read, one keyed write.

GET /supporters is deliberately its own route rather than another key on
/calculator-data: this renders on the home page, which never loads calculator
data, and that payload is already the largest response the API serves.

The response is an object, not a bare list, because the anonymous count is not
derivable from the rows that are sent: a supporter who is not named never
leaves the server.

WHO IS NAMED (since 2026-12-11, notes/supporter-names-plan.md): a supporter is
thanked by the display name they chose on THIS site, and only that. The
Patreon-side name is never shown: it is often a billing name, and it needed an
editor's tick per person, which is the chore the team asked to retire. The one
rule is `NAMED_ON_SUPPORTER_LIST` (models/patreon_supporter.py), shared with
the admin analytics; every active supporter it leaves out is counted.

POST /patreon/sync at the bottom is the scheduled job's trigger. It is the one
write here, it is not a REST route on the viewset, and it publishes nothing —
see its docstring.
"""

import hmac

from django.conf import settings
from django.db.models import F
from django.db.models.functions import Lower
from django.http import Http404
from django.utils import timezone
from rest_framework import permissions, serializers, status
from rest_framework.decorators import api_view, permission_classes, throttle_classes
from rest_framework.response import Response
from rest_framework.throttling import AnonRateThrottle
from rest_framework.viewsets import ViewSet

from calculatorapi import benefits, patreon_api, public_identity
from calculatorapi.admin_patreon_import import apply_patreon_import
from calculatorapi.models import PatreonCredentials, PatreonSupporter, PatreonTier
from calculatorapi.models.patreon_supporter import NAMED_ON_SUPPORTER_LIST


class PatreonTierSerializer(serializers.ModelSerializer):
    class Meta:
        model = PatreonTier
        fields = ("id", "name", "order")


class PatreonSupporterSerializer(serializers.ModelSerializer):
    # Flattened rather than nested: the list renders inline, so every row needs
    # its tier's name and sort key and nothing else about the tier.
    #
    # `display_name` keeps its wire key but is no longer the model's field (the
    # Patreon name, admin-only now): it is the linked account's chosen name.
    # Only rows NAMED_ON_SUPPORTER_LIST passes reach this serializer, so the
    # account is always there with a name. Named by source, so nothing else
    # about the account (handle, id, tier order) can ride along.
    display_name = serializers.CharField(source="linked_user.display_name", read_only=True)
    tier_name = serializers.CharField(source="tier.name", default=None, read_only=True)
    tier_order = serializers.IntegerField(source="tier.order", default=None, read_only=True)
    # The Champion Class picture (benefits.SUPPORTER_LIST_PICTURE), null for
    # everyone else. Read from the `portraits` map the view puts in the
    # context, which public_identity built and which holds only the people
    # allowed one: this serializer never decides who gets a picture, it only
    # looks the row up. The map is keyed by user id, and that key stays here.
    portrait = serializers.SerializerMethodField()
    portrait_layers = serializers.SerializerMethodField()
    portrait_layers_small = serializers.SerializerMethodField()

    def _portrait(self, obj):
        return self.context.get("portraits", {}).get(obj.linked_user_id, {})

    def get_portrait(self, obj):
        return self._portrait(obj).get("portrait")

    def get_portrait_layers(self, obj):
        return self._portrait(obj).get("portrait_layers")

    def get_portrait_layers_small(self, obj):
        return self._portrait(obj).get("portrait_layers_small")

    class Meta:
        model = PatreonSupporter
        # `is_active` and `patron_since` are editorial state, not content, and
        # neither belongs on the wire. `patron_since` in particular is a fact
        # about a person that the page does not display.
        #
        # `email` is admin-only and NEVER goes on the wire. This endpoint is
        # public and unauthenticated, so adding it here would publish the
        # address of every supporter to the internet. This explicit list is the
        # thing stopping that — see the field comment on PatreonSupporter.
        fields = ("id", "display_name", "tier_name", "tier_order", "portrait", "portrait_layers",
                  "portrait_layers_small")


class PatreonSupporterViewSet(ViewSet):
    """GET /supporters — public, read-only, no auth header expected.

    There is no create/update/destroy pair here (unlike ChangelogEntryViewSet):
    supporters are authored in the admin only. An API write path would be one
    misconfigured permission away from letting the internet publish a name.

    `patreon_sync` below is not an exception to that: it is a separate keyed
    route that takes no caller-supplied content and never writes to an account,
    so it cannot put a name on the list.
    """

    permission_classes = [permissions.AllowAny]

    def list(self, request):
        named = list(
            PatreonSupporter.objects.filter(NAMED_ON_SUPPORTER_LIST)
            .select_related("tier", "linked_user")
            # Tier first, longest pledge first, then the name they are
            # thanked by (the model's default orders by the Patreon name).
            .order_by(
                F("tier__order").asc(nulls_last=True),
                F("patron_since").asc(nulls_last=True),
                Lower("linked_user__display_name"),
            )
        )
        # The Champion Class picture: only rows already named above, and only
        # those whose tier clears the benefit. Every row here is active and
        # linked (NAMED_ON_SUPPORTER_LIST), so the row in hand IS the
        # supporter's entitlement; one without a tier clears nothing. Built for
        # all of them at once (two queries, none when nobody qualifies), never
        # per row.
        portraits = public_identity.supporter_list_portraits([
            row.linked_user for row in named
            if benefits.has_benefit_for(row, benefits.SUPPORTER_LIST_PICTURE)
        ])
        # Counted, never named: every active supporter the rule passes over.
        anonymous_count = (
            PatreonSupporter.objects.filter(is_active=True)
            .exclude(NAMED_ON_SUPPORTER_LIST)
            .count()
        )

        return Response({
            "tiers": PatreonTierSerializer(PatreonTier.objects.all(), many=True).data,
            "supporters": PatreonSupporterSerializer(
                named, many=True, context={"portraits": portraits}
            ).data,
            "anonymous_count": anonymous_count,
        })


# ── Scheduled sync ────────────────────────────────────────────────────────────

SYNC_HEADER = "X-Patreon-Sync-Key"


class PatreonSyncThrottle(AnonRateThrottle):
    """Caps how fast the sync can be triggered from outside.

    Every accepted request spends Patreon API quota and does a full reconcile, so
    this is sized for a daily job plus the occasional manual re-run rather than
    for whatever a leaked key might attempt.
    """

    scope = "patreon_sync"


@api_view(["POST"])
@permission_classes([permissions.AllowAny])
@throttle_classes([PatreonSyncThrottle])
def patreon_sync(request):
    """POST /patreon/sync — run the supporters sync. For the scheduled job only.

    AUTHENTICATION IS A SHARED SECRET, NOT A USER. The caller is a GitHub Action,
    which has no account here and should not have one; issuing it a staff token
    would give a CI secret the run of the admin API. So it presents one key that
    authorises exactly this one action and nothing else.

    Two deliberate choices:

    - While PATREON_SYNC_SECRET is unset the route 404s, so an unconfigured
      deployment does not expose an endpoint at all. There is no state in which
      it exists but accepts anything.
    - `compare_digest` rather than `==`, so a wrong key cannot be found one
      character at a time by timing the response.

    This CANNOT publish a name: it runs the same `apply_patreon_import` as every
    other path, and the list names people only by what they set on their own
    account. The worst a stolen key does is
    refresh the list early and burn Patreon quota.
    """
    expected = getattr(settings, "PATREON_SYNC_SECRET", "")
    if not expected:
        raise Http404

    presented = request.headers.get(SYNC_HEADER, "")
    if not hmac.compare_digest(presented, expected):
        # Deliberately says nothing about whether the header was absent, the
        # wrong length, or simply wrong.
        return Response(
            {"detail": "Not permitted."}, status=status.HTTP_403_FORBIDDEN
        )

    credentials = PatreonCredentials.load()
    try:
        rows = patreon_api.fetch_members(credentials)
    except patreon_api.PatreonApiError as exc:
        credentials.last_sync_error = str(exc)
        credentials.save(update_fields=["last_sync_error"])
        # 502: the failure is upstream, and the scheduled job should go red so a
        # dead token surfaces instead of the list quietly going stale.
        return Response(
            {"detail": str(exc)}, status=status.HTTP_502_BAD_GATEWAY
        )

    summary = apply_patreon_import(rows, deactivate_missing=True)
    credentials.last_synced_at = timezone.now()
    credentials.last_sync_error = ""
    credentials.save(update_fields=["last_synced_at", "last_sync_error"])

    # Counts only. The job log is a third-party surface, so it gets numbers
    # rather than the names of people who have not been cleared for publication.
    return Response({
        "members_returned": len(rows),
        "created": len(summary["created"]),
        "reactivated": len(summary["reactivated"]),
        "tier_changed": len(summary["tier_changed"]),
        "deactivated": len(summary["deactivated"]),
        "dates_filled": len(summary["dates_filled"]),
        "emails_updated": len(summary["emails_updated"]),
        "ids_filled": len(summary["ids_filled"]),
        "linked": len(summary["linked"]),
        "ambiguous": len(summary["ambiguous"]),
        "unchanged": summary["unchanged"],
    })
