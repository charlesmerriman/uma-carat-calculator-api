"""Drop the two columns `0228` and `0229` retired, the last step for both.

Both left Django's models in v3.3 and stayed in the database, so the version
live before this one names neither: it runs the same with or without them, during
the deploy and if the deploy is rolled back.

- `GalleryPost.plan_spending`: F2P to Whale on a posted plan. The yearly amount
  an author types replaced it in v3.1. The labels are lost here, as decided; none
  was ever turned into an amount.
- `UserPlannedBanner.user_id`: whose row it is. The row's plan knows, so nothing
  is lost, and `0229`'s reverse fills it in again from there.

Not atomic: two tables, one lock at a time (see `_retired_columns`).
"""

from django.db import migrations

from ._retired_columns import drop_columns


class Migration(migrations.Migration):

    atomic = False

    dependencies = [
        ("calculatorapi", "0236_stamp_banners"),
    ]

    operations = [
        drop_columns("calculatorapi_gallerypost", {"plan_spending": "varchar(12) NOT NULL DEFAULT ''"}),
        drop_columns("calculatorapi_userplannedbanner", {"user_id": "bigint NULL"}),
    ]
