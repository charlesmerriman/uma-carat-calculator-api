"""The umas a player marked on the Legend Races page (UserLegendRaceMark): the
`user_legend_race_mark_data` collection of /calculator-data.

A plain list of uma ids in both directions. There is nothing else to say about
a mark.
"""

from django.db.models import BigIntegerField
from rest_framework import serializers, status
from rest_framework.response import Response

from calculatorapi.models import Uma, UserLegendRaceMark

# Far past every uma there is (about 250 in 2026). It only bounds the query.
MARKS_MAX = 2000

_uma_ids = serializers.ListField(
    child=serializers.IntegerField(min_value=1, max_value=BigIntegerField.MAX_BIGINT),
    max_length=MARKS_MAX,
)


def serialize_legend_race_marks(user):
    """The ids, lowest first: a stable order and nothing more."""
    return list(
        UserLegendRaceMark.objects.filter(user=user).order_by("uma_id").values_list("uma_id", flat=True)
    )


def replace_legend_race_marks(ids, *, user):
    """Make `user`'s marks the ones in `ids`. The contract of every collection in
    a save: None (the key left out) leaves them alone, `[]` takes them all off.
    Returns an error Response, or None.

    AN ID WITH NO UMA IS DROPPED, NOT REFUSED, unlike a planned row's banner. The
    same body carries the player's stats and banners, and an editor merging two
    umas while a tab is open must not cost that tab its saves.

    A save that changes no mark costs one read.
    """
    if ids is None:
        return None
    try:
        wanted = set(_uma_ids.run_validation(ids))
    except serializers.ValidationError as error:
        return Response({"user_legend_race_mark_data": error.detail}, status=status.HTTP_400_BAD_REQUEST)

    marks = UserLegendRaceMark.objects.filter(user=user)
    stored = set(marks.values_list("uma_id", flat=True))
    if stored - wanted:
        marks.filter(uma_id__in=stored - wanted).delete()
    if wanted - stored:
        known = Uma.objects.filter(id__in=wanted - stored).values_list("id", flat=True)
        # ignore_conflicts: a save locks its PLAN, so two plans open in two tabs
        # can add one mark at the same moment.
        UserLegendRaceMark.objects.bulk_create(
            [UserLegendRaceMark(user=user, uma_id=uma_id) for uma_id in sorted(known)],
            ignore_conflicts=True,
        )
    return None
