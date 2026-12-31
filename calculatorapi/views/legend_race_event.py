"""Legend Race events on /calculator-data (`legend_race_event_data`), for the
Legend Races page (notes/carat-data-sheet-plan.md, PR 7).

A Legend Race event is a StoryEvent whose kind's `schedule` is `legend_race`,
holding two to four races (LegendRaceEntry). Its dates are the event's
(predictions.resolve_event_dates); each race's come from the fixed step
(predictions.legend_race_dates), never stored. It shows on the Legend Races
page, and on the Timeline as ONE row under the banner running when it starts
(`banner_timeline`, worked out from its date: the sheet links no banner), so an
event is never split across banners (the owner, 2026-12-01; a teammate,
2026-11-30: keep them together, so one banner lists them all).

Not DailyLegendRaceRelease: those are the permanent daily races, a different
thing on the same page.
"""

from django.db.models import Prefetch
from rest_framework import serializers

from calculatorapi.event_art import is_name_logo
from calculatorapi.models import EventKind, EventKindSchedule, LegendRaceEntry, StoryEvent
from calculatorapi.predictions import effective_sort_key, legend_race_dates

_DT = serializers.DateTimeField()


def _instant(value):
    return _DT.to_representation(value) if value is not None else None


class LegendRaceSerializer(serializers.ModelSerializer):
    """One race: the uma to beat, drawn as every uma is (FramedUma from
    `portrait`, with `portrait_layers`), the race's own picture, what it pays,
    and its dates from the context's `race_dates`."""

    uma_id = serializers.IntegerField(source="uma.id")
    name = serializers.CharField(source="uma.name")
    game_id = serializers.IntegerField(source="uma.game_id")
    portrait = serializers.ImageField(source="uma.portrait")
    portrait_layers = serializers.ReadOnlyField(source="uma.portrait_layers")
    portrait_layers_small = serializers.ReadOnlyField(source="uma.portrait_layers_small")
    start_date = serializers.SerializerMethodField()
    end_date = serializers.SerializerMethodField()
    # True when `image` is her name logo alone: the site draws her portrait
    # beside it, so every race shows a face (the owner, 2026-12-01).
    image_is_logo = serializers.SerializerMethodField()

    class Meta:
        model = LegendRaceEntry
        fields = ("id", "uma_id", "name", "game_id", "portrait", "portrait_layers", "portrait_layers_small", "image",
                  "image_is_logo", "start_date", "end_date",
                  "carat_amount", "ssr_shard_amount", "sr_shard_amount")

    def get_image_is_logo(self, obj):
        return bool(obj.image) and is_name_logo(obj.image.name)

    def _dates(self, obj):
        return self.context["race_dates"].get(obj.id, (None, None))

    def get_start_date(self, obj):
        return _instant(self._dates(obj)[0])

    def get_end_date(self, obj):
        return _instant(self._dates(obj)[1])


class LegendRaceEventSerializer(serializers.ModelSerializer):
    """An event with its dates and its races, in order."""

    name = serializers.CharField(source="shown_name")
    start_date = serializers.SerializerMethodField()
    end_date = serializers.SerializerMethodField()
    is_predicted = serializers.SerializerMethodField()
    races = serializers.SerializerMethodField()
    # The banner card it sits under on the Timeline (timeline_visibility.
    # banner_placements), null when none is running at its start; and whether
    # it shows there (an editor's Hide is the one thing that takes it off).
    banner_timeline = serializers.SerializerMethodField()
    on_timeline = serializers.SerializerMethodField()

    class Meta:
        model = StoryEvent
        fields = ("id", "name", "image", "start_date", "end_date", "is_predicted",
                  "carat_amount", "ssr_shard_amount", "sr_shard_amount", "races",
                  "banner_timeline", "on_timeline")

    def get_banner_timeline(self, obj):
        return (self.context.get("placements") or {}).get(obj.id)

    def get_on_timeline(self, obj):
        return obj.show_on_timeline is not False

    def _entry(self, obj):
        return self.context["effective_dates"].get(obj.id) or {}

    def get_start_date(self, obj):
        return _instant(self._entry(obj).get("start_date"))

    def get_end_date(self, obj):
        races = self.context["race_dates"]
        ends = [races[race.id][1] for race in obj.legend_races.all() if races.get(race.id, (None, None))[1]]
        return _instant(max(ends)) if ends else _instant(self._entry(obj).get("end_date"))

    def get_is_predicted(self, obj):
        return bool(self._entry(obj).get("is_predicted"))

    def get_races(self, obj):
        # Bare .all(): the queryset below prefetched the races with their umas.
        return LegendRaceSerializer(obj.legend_races.all(), many=True, context=self.context).data


def legend_race_event_queryset():
    """Every Legend Race event with its races and their umas: three queries."""
    kinds = EventKind.objects.filter(schedule=EventKindSchedule.LEGEND_RACE).values("slug")
    return StoryEvent.objects.filter(kind__in=kinds).prefetch_related(
        Prefetch("legend_races", queryset=LegendRaceEntry.objects.select_related("uma").order_by("order", "id")),
    )


def legend_race_event_payload(events, event_dates, request=None, placements=None):
    """The `legend_race_event_data` list: events sorted by start (undated
    last), each with its races dated by the fixed step."""
    race_dates = {}
    for event in events:
        entry = event_dates.get(event.id) or {}
        races = list(event.legend_races.all())
        for race, dates in zip(races, legend_race_dates(entry.get("start_date"), len(races))):
            race_dates[race.id] = dates
    ordered = sorted(events, key=lambda event: effective_sort_key(event_dates.get(event.id)))
    context = {"effective_dates": event_dates, "race_dates": race_dates, "request": request,
               "placements": placements or {}}
    return LegendRaceEventSerializer(ordered, many=True, context=context).data
