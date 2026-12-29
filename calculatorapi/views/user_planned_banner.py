from django.utils.functional import cached_property
from rest_framework import serializers
from calculatorapi import benefits
from calculatorapi.models import (
    UserPlannedBanner, BannerUma, BannerSupport, BannerStepUp,
)
from .banner_uma import BannerUmaSerializer
from .banner_support import BannerSupportSerializer
from .banner_step_up import BannerStepUpSerializer


# The most ANY note may hold, whoever wrote it. Enforced here rather than on the
# column because a TextField has no database-level limit on Postgres, and because
# the whole row list is re-sent on every auto-save -- an uncapped note would ride
# along in every one of those bodies.
# How long a note THIS person may write is note_limits.py's, and must never move
# here: a stored note is validated again whenever its row changes, so a shorter
# limit would refuse the whole save of somebody whose pledge ended.
NOTE_MAX_LENGTH = benefits.highest_limit(benefits.NOTE_LENGTH)

# Copies of a card: the card itself plus four limit breaks. The most a
# two-card target can ask for (the client's MAX_COPIES).
MAX_TARGET_COPIES = 5

# The ceiling on a row's option counts (tickets_to_use, pulls_already_made,
# free_pulls_left, daily_pulls_to_use). A sanity bound, not a game rule.
MAX_ROW_COUNT = 9999


class UserPlannedBannerSerializer(serializers.ModelSerializer):
    banner_uma = serializers.PrimaryKeyRelatedField(
        queryset=BannerUma.objects.all(), required=False, allow_null=True
    )
    banner_support = serializers.PrimaryKeyRelatedField(
        queryset=BannerSupport.objects.all(), required=False, allow_null=True
    )
    banner_step_up = serializers.PrimaryKeyRelatedField(
        queryset=BannerStepUp.objects.all(), required=False, allow_null=True
    )

    # Declared explicitly so it carries max_length: the ModelSerializer default
    # for a TextField has none. Optional so a client that predates notes (a
    # cached bundle during a deploy) still saves; on an existing row the update
    # is partial, so leaving `note` out keeps whatever is stored.
    note = serializers.CharField(
        max_length=NOTE_MAX_LENGTH,
        allow_blank=True,
        required=False,
        trim_whitespace=True,
    )

    # A range check, not a membership check: 1..5 is what the odds strip can
    # show, and no content edit can ever make a stored value fall outside it.
    primary_target = serializers.IntegerField(
        min_value=1,
        max_value=MAX_TARGET_COPIES,
        required=False,
        allow_null=True,
    )

    # Optional with model defaults, like `note`: a cached bundle from before
    # these existed must keep saving, and on an existing row a body without
    # them keeps what is stored. A cap rather than the column's 32767, because
    # no banner runs long enough for a player to pull more on it than this.
    tickets_to_use = serializers.IntegerField(
        min_value=0, max_value=MAX_ROW_COUNT, required=False, allow_null=True
    )
    pulls_already_made = serializers.IntegerField(
        min_value=0, max_value=MAX_ROW_COUNT, required=False
    )
    # Null and 0 differ on both: null is the banner's full number, 0 is none.
    free_pulls_left = serializers.IntegerField(
        min_value=0, max_value=MAX_ROW_COUNT, required=False, allow_null=True
    )
    daily_pulls_to_use = serializers.IntegerField(
        min_value=0, max_value=MAX_ROW_COUNT, required=False, allow_null=True
    )

    class Meta:
        model = UserPlannedBanner
        fields = (
            "id",
            "plan",
            "number_of_pulls",
            "reserved_copies",
            "note",
            # Card ids; null = the client's default / two-card odds off. No
            # membership check against the banner on purpose: see the model.
            "primary_card",
            "second_card",
            # Copies the first card is taken to on a two-card row; null = the
            # client's default for the banner type.
            "primary_target",
            # Row options; each one's unset value is the old behaviour. See
            # the model for what each overrides.
            "tickets_to_use",
            "paid_carat_use",
            "pulls_already_made",
            "free_pulls_left",
            "daily_pulls_to_use",
            "count_to",
            "excluded_from_projection",
            "banner_uma",
            "banner_support",
            "banner_step_up",
        )
        # Not writable from a row body. Which plan a row lands in comes
        # from the PATCH's top-level plan_id, resolved through
        # plans.get_owned_plan() -- a writable `plan` here would let a row name
        # somebody else's plan and skip that check entirely.
        read_only_fields = ("plan",)

    @cached_property
    def _nested_serializers(self):
        """{target field: the serializer that draws that banner on read}, built
        ONCE for this serializer and used for every row it serializes.

        WHY NOT A NEW ONE PER ROW (it was, until 2026-12-18)
        ----------------------------------------------------
        A ModelSerializer works out its fields the first time they are read:
        it walks the model, builds a field object per column and deep-copies
        every declared nested serializer. That is the same answer every time,
        and it costs far more than reading one row through the finished
        fields. `BannerUmaSerializer(row.banner_uma, ...).data` per row paid it
        again for every row, and again for the timeline and the cards nested
        inside: 119 field builds for a 24-row plan, about 40 of the 51 ms a
        signed-in GET /calculator-data took locally (~2 ms per row).

        One serializer per kind, asked for `to_representation(banner)` per
        row, builds its fields once. This is what DRF does itself for
        `many=True`: one child serializer, one `to_representation` call per
        item. The JSON is the same; `.data` only wraps that same dict.

        Safe to share between rows because none of these serializers keeps
        anything about the banner it last drew: everything per-banner comes
        from the banner or from `context`. It lives on the serializer, so it
        lasts one response and is never shared between requests (or threads).

        Lazy on purpose: `self.context` is read from the serializer's root,
        which under `many=True` is only attached after __init__ has run.
        """
        return {
            "banner_uma": BannerUmaSerializer(context=self.context),
            "banner_support": BannerSupportSerializer(context=self.context),
            "banner_step_up": BannerStepUpSerializer(context=self.context),
        }

    def to_representation(self, instance):
        # For GET requests, return nested objects
        representation = super().to_representation(instance)
        for field, nested in self._nested_serializers.items():
            banner = getattr(instance, field)
            if banner:
                representation[field] = nested.to_representation(banner)
        return representation

    TARGET_FIELDS = ("banner_uma", "banner_support", "banner_step_up")

    def validate(self, attrs):
        """Exactly one target, checked across all three FKs.

        Mirrors the model's exactly_one_banner_target check constraint. Both
        exist on purpose: the constraint is the guarantee, this is the readable
        400 the client gets instead of a 500 from the database.

        On a PARTIAL update the incoming body may name only some of the fields,
        so unmentioned ones fall back to what the instance already holds —
        otherwise PATCHing just `number_of_pulls` would read as "no target
        provided" and be rejected.
        """
        chosen = [
            field for field in self.TARGET_FIELDS
            if attrs.get(
                field,
                getattr(self.instance, field, None) if self.instance else None,
            )
        ]

        if not chosen:
            raise serializers.ValidationError(
                "One of banner_uma, banner_support or banner_step_up must be provided."
            )
        if len(chosen) > 1:
            raise serializers.ValidationError(
                f"Only one banner target may be set; got {', '.join(chosen)}."
            )

        return attrs
