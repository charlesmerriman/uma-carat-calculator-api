"""Drop the column `0238` retired, step 2 of 2.

`CustomUser.show_shared_plans_on_card` left Django's model in v3.4 and stayed in
the database, so the version live before this one doesn't name it: it runs the
same with or without the column, during the deploy and if the deploy is rolled
back. The list of shared plans it switched is gone, so the answers go too.
"""

from django.db import migrations

from ._retired_columns import drop_columns


class Migration(migrations.Migration):

    atomic = False

    dependencies = [
        ("calculatorapi", "0244_changelog_notes"),
    ]

    operations = [
        drop_columns("calculatorapi_customuser", {"show_shared_plans_on_card": "boolean NOT NULL DEFAULT false"}),
    ]
