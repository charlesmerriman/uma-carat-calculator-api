"""The notes a player writes on their campaigns (models/user_campaign_note.py):
the `user_campaign_note_data` collection of /calculator-data and /plans/<id>.

A row is `{anniversary_event, note}` in both directions. The campaign is what
identifies a note, so no row id is sent and one in a body is ignored.
"""

from django.db.models import BigIntegerField
from rest_framework import serializers, status
from rest_framework.response import Response

from calculatorapi.models import AnniversaryEvent, UserCampaignNote
from calculatorapi.views.user_planned_banner import NOTE_MAX_LENGTH


class UserCampaignNoteSerializer(serializers.ModelSerializer):
    """One campaign's note. `anniversary_event` is a plain id rather than a
    PrimaryKeyRelatedField, which would look each campaign up with a query of
    its own; replace_campaign_notes checks all the new ones in one."""

    anniversary_event = serializers.IntegerField(
        source="anniversary_event_id",
        min_value=1,
        max_value=BigIntegerField.MAX_BIGINT,
    )
    # The banner note's limit (NOTE_MAX_LENGTH says what it is not). Blank is allowed: it is how a note is cleared.
    note = serializers.CharField(max_length=NOTE_MAX_LENGTH, allow_blank=True)

    class Meta:
        model = UserCampaignNote
        fields = ("anniversary_event", "note")


def serialize_campaign_notes(scope):
    """One stats block's notes. `scope` is plans.purchase_scope(plan). Ordered
    by campaign id, a stable order and nothing more: the client files each
    note under a campaign card it has already placed."""
    notes = UserCampaignNote.objects.filter(**scope).order_by("anniversary_event_id")
    return UserCampaignNoteSerializer(notes, many=True).data


def _refused(errors):
    return Response(errors, status=status.HTTP_400_BAD_REQUEST)


def replace_campaign_notes(rows, *, scope):
    """Reconcile a PATCH body's notes against `scope`'s stored ones.

    The contract of replace_user_rows (views/user_rows.py): an absent key
    leaves the notes alone, `[]` deletes them, and so does leaving a campaign
    out. A blank note counts as left out. Returns an error Response, or None.

    Not replace_user_rows itself because these rows are matched by campaign.
    Without row ids that function deletes and recreates every note when one
    changes, a lookup and an insert each, and a body naming a campaign twice
    would reach the unique constraint as a 500. Here an auto-save that changes
    no note costs one read, and an edit one write.

    A campaign that doesn't exist is a 400, as an unknown product is on a
    planned purchase. A stored note's campaign isn't looked up again: its
    foreign key already says it exists.
    """
    if rows is None:
        return None

    serializer = UserCampaignNoteSerializer(data=rows, many=True)
    if not serializer.is_valid():
        errors = serializer.errors
        # Bad rows are keyed by their index; answer with the first one's, the
        # shape the other collections' errors have. A body that isn't a list has
        # `non_field_errors` instead, and goes out as it is.
        first = next(iter(errors))
        return _refused(errors[first] if isinstance(first, int) else errors)

    wanted = {}
    for row in serializer.validated_data:
        event_id = row["anniversary_event_id"]
        if event_id in wanted:
            return _refused({"anniversary_event": ["A campaign can only have one note."]})
        wanted[event_id] = row["note"]
    wanted = {event_id: note for event_id, note in wanted.items() if note}

    stored = {
        row.anniversary_event_id: row for row in UserCampaignNote.objects.filter(**scope)
    }

    new_ids = wanted.keys() - stored.keys()
    if new_ids:
        known = set(
            AnniversaryEvent.objects.filter(id__in=new_ids).values_list("id", flat=True)
        )
        if new_ids - known:
            return _refused({
                "anniversary_event": [f"Campaign {min(new_ids - known)} does not exist."]
            })

    gone = [row.pk for event_id, row in stored.items() if event_id not in wanted]
    if gone:
        UserCampaignNote.objects.filter(pk__in=gone).delete()
    for event_id, row in stored.items():
        if event_id in wanted and row.note != wanted[event_id]:
            row.note = wanted[event_id]
            row.save(update_fields=["note"])
    if new_ids:
        # ignore_conflicts: a save locks its PLAN, and two plans can read one
        # stats block, so two saves can add the same campaign's note at once.
        # The second keeps the first's note instead of failing the whole save.
        UserCampaignNote.objects.bulk_create(
            [
                UserCampaignNote(**scope, anniversary_event_id=event_id, note=wanted[event_id])
                for event_id in sorted(new_ids)
            ],
            ignore_conflicts=True,
        )
    return None
