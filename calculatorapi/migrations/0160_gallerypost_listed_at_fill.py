"""Fill `GalleryPost.listed_at` for the plan posts already in the Library.

A fill-blanks migration for a column the same release adds (0159), as
CLAUDE.md "Safety & data" allows: it sets only NULLs, on plan posts that are
public, to the date they were posted; it creates and deletes nothing, and on a
database with no plan posts it does nothing. Without it, a plan posted before
the levels that its author takes off the Library and lists again would get
one free bump to the top of New (plan_gallery._level_fields restarts
`published_at` while `listed_at` is null).

Its own migration, never inside 0159: PostgreSQL refuses to ALTER a table
whose rows the same transaction rewrote (.claude/rules/backend-models.md).
"""

from django.db import migrations
from django.db.models import F


def fill(apps, schema_editor):  # pylint: disable=unused-argument
    GalleryPost = apps.get_model("calculatorapi", "GalleryPost")  # pylint: disable=invalid-name
    GalleryPost.objects.filter(kind="plan", visibility="public", listed_at__isnull=True).update(
        listed_at=F("published_at")
    )


class Migration(migrations.Migration):

    dependencies = [
        ("calculatorapi", "0159_gallerypost_visibility"),
    ]

    operations = [
        # Nothing to undo: going back past 0159 drops the column.
        migrations.RunPython(fill, migrations.RunPython.noop),
    ]
