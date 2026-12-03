# The two mission kinds keep their new logos off the Timeline (the owner,
# 2026-12-02: "add them ... in a way where they remain disabled for now";
# notes/carat-data-sheet-plan.md, PR 10). Sets only the column 0164 added, on
# the two kinds by slug; creates and deletes nothing, and is a no-op on a
# database without them (a fresh one gets the same value from the sheet
# import's Tab). Its own migration: never update rows and ALTER a table in one
# (.claude/rules/backend-models.md).
from django.db import migrations

MISSION_SLUGS = ("missions", "race_missions")


def hide(apps, schema_editor):
    apps.get_model("calculatorapi", "EventKind").objects.filter(slug__in=MISSION_SLUGS).update(pictures_show=False)


def show(apps, schema_editor):
    apps.get_model("calculatorapi", "EventKind").objects.filter(slug__in=MISSION_SLUGS).update(pictures_show=True)


class Migration(migrations.Migration):

    dependencies = [
        ("calculatorapi", "0164_event_kind_pictures_show"),
    ]

    operations = [
        migrations.RunPython(hide, show),
    ]
