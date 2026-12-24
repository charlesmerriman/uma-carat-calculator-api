from django.utils.functional import cached_property
from rest_framework.viewsets import ViewSet
from rest_framework.response import Response
from rest_framework import serializers
from rest_framework import status
from calculatorapi.models import (
    BannerTimeline, BannerSupport, BannerUma, BannerStepUp,
)
from .uma import UmaSerializer
from .support_card import SupportCardSerializer
from .mixins import EffectiveDateMixin, EventTypeMixin, RelativeOffsetMixin
from ..banner_rate_ups import split_rate_ups


class BannerTimelineSerializer(RelativeOffsetMixin, EffectiveDateMixin, serializers.ModelSerializer):
    class Meta:
        model = BannerTimeline
        fields = (
            "id", "name", "banner_category",
            "start_date", "end_date", "is_predicted",
            "jp_start_date", "jp_end_date", "global_start_date", "global_end_date",
            "schedule_offset_days", "applied_offset_days",
            "offset_relative_to", "offset_reference_point", "offset_own_point",
            "offset_relative_days", "rule_offset_days", "rule_met",
            "image",
        )


class RateUpCardsMixin:  # pylint: disable=too-few-public-methods
    """For a serializer that draws a support banner's cards: ONE
    SupportCardSerializer for all of them, in `card_serializer`.

    Until 2026-12-18 serialize_rate_ups built a new SupportCardSerializer for
    every card. A ModelSerializer works out its fields the first time they are
    read (a walk over the model, a field object per column), so that was one
    field build per card: 56 of them for ten planned support rows on a
    signed-in GET /calculator-data, and one per card on the Timeline in every
    catalogue rebuild. One serializer, asked for `to_representation(card)` per
    card, builds its fields once; it is how DRF's own `many=True` works.

    The serializer keeps nothing about the card it last drew (first_jp_date
    comes from `context`), so sharing it changes no output. It lives on the
    serializer that owns it: one response long, never shared between requests.
    Lazy, because `self.context` is read from the root serializer, which a
    nested or `many=True` serializer only has once it is attached.
    """

    @cached_property
    def card_serializer(self):
        return SupportCardSerializer(context=self.context)


def serialize_rate_ups(banner, card_serializer, with_recommendation=False):
    """(support_cards, other_rate_ups) for one support banner: the SSRs, and its
    SR and R rate-ups with their resolved `display` (calculatorapi/banner_rate_ups.py).

    `card_serializer` is the calling serializer's shared one (RateUpCardsMixin).

    BARE .all() ON PURPOSE -- do not "optimise" this to
    .select_related('support_card'). Calling select_related() on a related
    manager builds a NEW queryset, which bypasses the prefetch cache the view
    filled and re-queries once per banner (an N+1). The join lives in the
    Prefetch() in views/calculator.py instead; the two must stay paired.
    """
    ssrs, others = split_rate_ups(banner.supportsonsupportbanner_set.all())

    def card(link):
        # to_representation returns a NEW dict on every call, so adding a key
        # to it here never reaches another banner's copy of the same card.
        # The serializer carries the caller's context, which is where the
        # nested card resolves first_jp_date from the request-wide map.
        data = card_serializer.to_representation(link.support_card)
        if with_recommendation:
            data["recommendation"] = link.recommendation
        return data

    support_cards = [card(link) for link in ssrs]
    other_rate_ups = [{**card(link), "display": display} for link, display in others]
    return support_cards, other_rate_ups


def cached_rate_ups(banner, card_serializer, with_recommendation=False):
    """serialize_rate_ups, once per banner object, for the two fields that read it."""
    cached = getattr(banner, "_rate_up_split", None)
    if cached is None:
        cached = serialize_rate_ups(banner, card_serializer, with_recommendation)
        banner._rate_up_split = cached  # pylint: disable=protected-access
    return cached


class BannerSupportNestedSerializer(RateUpCardsMixin, serializers.ModelSerializer):
    # The SSRs, drawn as tiles; the SR and R rate-ups beside them, each with
    # how the Timeline shows it (named in the row, a picture, or hidden).
    support_cards = serializers.SerializerMethodField()
    other_rate_ups = serializers.SerializerMethodField()

    class Meta:
        model = BannerSupport
        # is_recommended gives this panel its SSR treatment on the Timeline.
        fields = ("id", "name", "free_pulls", "is_recommended", "admin_comments",
                  "support_cards", "other_rate_ups")

    def get_support_cards(self, obj):
        return cached_rate_ups(obj, self.card_serializer, with_recommendation=True)[0]

    def get_other_rate_ups(self, obj):
        return cached_rate_ups(obj, self.card_serializer, with_recommendation=True)[1]


class BannerUmaNestedSerializer(serializers.ModelSerializer):
    umas = serializers.SerializerMethodField()

    class Meta:
        model = BannerUma
        # is_recommended gives this panel its SSR treatment on the Timeline.
        fields = ("id", "name", "free_pulls", "is_recommended", "admin_comments", "umas")

    @cached_property
    def uma_serializer(self):
        # One for every uma this serializer draws, for RateUpCardsMixin's
        # reason: a new UmaSerializer per uma rebuilt its fields per uma, on
        # every Timeline banner of a catalogue rebuild.
        return UmaSerializer(context=self.context)

    def get_umas(self, obj):
        result = []
        # Bare .all() for the same reason as serialize_rate_ups above: the
        # select_related belongs in the view's Prefetch(), not here.
        for junction in obj.umasonumabanner_set.all():
            # A new dict per call (see serialize_rate_ups), so the key added
            # below stays on this banner's copy of the uma.
            uma_data = self.uma_serializer.to_representation(junction.uma)
            uma_data['recommendation'] = junction.recommendation
            result.append(uma_data)
        return result


class BannerStepUpSummarySerializer(serializers.ModelSerializer):
    """Just enough of a step-up to draw a chip on the Timeline.

    Deliberately not BannerStepUpSerializer: that one nests the whole
    banner_timeline, which is the very row this is attached to, so using it here
    would send each timeline back inside itself. The Timeline only needs to say
    "this campaign runs 2 star-3 and 3 SSR step-ups"; the full records are
    already sent under banner_step_up_data for the calculator.
    """

    class Meta:
        model = BannerStepUp
        fields = ("id", "name", "card_type", "banner_count")


class BannerTimelineForViewingSerializer(EventTypeMixin, RelativeOffsetMixin, EffectiveDateMixin,  # pylint: disable=too-many-ancestors
                                         serializers.ModelSerializer):
    # Only this serializer is tagged, not BannerTimelineSerializer above — the
    # tag exists for the merged timeline array, which is fed exclusively by
    # /calculator-data's banner_timeline_data.
    event_type_value = "banner_timeline"

    banner_umas = BannerUmaNestedSerializer(source="uma_banners", many=True, read_only=True)
    banner_supports = BannerSupportNestedSerializer(source="support_banners", many=True, read_only=True)
    anniversary_event = serializers.SerializerMethodField()
    # Step-ups attach to the campaign PART they run in, so this lands on exactly
    # one timeline row per campaign with no extra filtering -- see the FK's
    # related_name on BannerStepUp.
    banner_step_ups = BannerStepUpSummarySerializer(
        source="step_up_banners", many=True, read_only=True
    )

    class Meta:
        model = BannerTimeline
        fields = (
            "id", "name", "event_type", "banner_category",
            "start_date", "end_date", "is_predicted",
            "jp_start_date", "jp_end_date", "global_start_date", "global_end_date",
            "schedule_offset_days", "applied_offset_days",
            "offset_relative_to", "offset_reference_point", "offset_own_point",
            "offset_relative_days", "rule_offset_days", "rule_met",
            "image", "banner_umas", "banner_supports", "anniversary_event",
            "banner_step_ups",
        )

    def get_anniversary_event(self, obj):
        """The campaign this banner is a part of, if any, plus which part it is.

        Deliberately a flat summary rather than the full AnniversaryEventSerializer:
        the timeline only needs enough to draw the attached strip, and the same
        campaign is already sent in full (with its products) under
        anniversary_event_data. Nesting it here would repeat the whole catalogue
        once per part.

        A banner in more than one campaign is not meaningful, so the first link
        wins rather than the field becoming a list for a case that never occurs.
        """
        link = next(iter(obj.anniversary_links.all()), None)
        if link is None:
            return None
        event = link.anniversary_event
        return {
            "id": event.id,
            "name": event.name,
            "event_type": event.event_type,
            "accent_label": event.accent_label,
            "image": event.image.url if event.image else None,
            "part_number": link.part_number,
        }


class BannerTimelineViewSet(ViewSet):
    def list(self, request):
        banner_timelines = BannerTimeline.objects.all().order_by("global_start_date")
        serializer = BannerTimelineSerializer(banner_timelines, many=True)
        return Response(serializer.data)

    def retrieve(self, request, pk=None):
        try:
            banner_timeline = BannerTimeline.objects.get(pk=pk)
            serializer = BannerTimelineSerializer(banner_timeline)
            return Response(serializer.data)
        except BannerTimeline.DoesNotExist:
            return Response({"message": "Banner Timeline not found."}, status=status.HTTP_404_NOT_FOUND)
