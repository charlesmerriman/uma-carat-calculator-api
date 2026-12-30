from rest_framework import serializers

from calculatorapi.models import BannerStepUp, PaidGameBanner

from .banner_timeline import BannerTimelineSerializer


class BannerStepUpSerializer(serializers.ModelSerializer):
    """A paid banner (step-up, scout or Stamp Banner), shaped like its BannerUma / BannerSupport peers.

    `banner_timeline` is nested exactly as it is on those two, because that is
    what lets the client resolve all three kinds of row through one code path
    (`plannedBannerTarget` / `plannedBannerTimeline`).

    Two derived fields the client would otherwise have to re-derive:

      * `max_steps` — the real ceiling on a plan: banner_count x 5, or
        banner_count on a scout, or 170 pulls on a Stamp Banner. Sent rather than computed client-side so the
        count and the rule stay together.
      * `jp_cutoff_date` — the campaign's cutoff, folded in the same way
        AnniversaryEventProductSerializer folds it, so a row can show what its
        candidate pool is bounded by without joining the campaign itself.
        Null on a scout with no campaign, like `anniversary_event`.
    """

    banner_timeline = BannerTimelineSerializer()
    max_steps = serializers.IntegerField(read_only=True)
    # The model's property, never source="anniversary_event.jp_cutoff_date":
    # with no campaign DRF skips the field, and the key would go missing.
    jp_cutoff_date = serializers.DateField(read_only=True)

    class Meta:
        model = BannerStepUp
        fields = (
            "id",
            "kind",
            "banner_timeline",
            "anniversary_event",
            "name",
            "card_type",
            "banner_count",
            "groups",
            "max_steps",
            "jp_cutoff_date",
            "image",
            "admin_comments",
            "order",
        )


class PaidGameBannerSerializer(serializers.ModelSerializer):
    """One paid banner as the game sells it. Its cards are game ids only: the
    client holds every one of them already, on the ordinary banners."""

    class Meta:
        model = PaidGameBanner
        fields = ("id", "game_id", "label", "image", "card_game_ids")


class BannerStepUpCatalogueSerializer(BannerStepUpSerializer):
    """A paid banner as the catalogue sends it: with the game's own banners in it.

    Apart from BannerStepUpSerializer because that one is also nested in every
    planned row, which would repeat the lists once per row and cost a query for
    each. The queryset prefetches `game_banners`.
    """

    game_banners = PaidGameBannerSerializer(many=True, read_only=True)

    class Meta(BannerStepUpSerializer.Meta):
        fields = (*BannerStepUpSerializer.Meta.fields, "game_banners")
