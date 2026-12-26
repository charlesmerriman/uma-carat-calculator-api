"""Say which Finals result each Champions Meeting rank is, for the nine rows
that are one. The names are the site's own: "Champion" is the Graded League's
Group A winner, and the Open League's three are Group A too (a teammate,
2026-12-26). "None" is no result, and stays blank.

Fills blanks only. A row is matched by its exact name, one that already says
its result is left alone, and a name two rows share or a result another row
holds is skipped, so the unique rule can never fail a deploy. Creates nothing;
a database without these rows is left as it was.

Apart from 0205 because PostgreSQL refuses to ALTER a table whose rows the same
transaction has rewritten.
"""

from django.db import migrations

FINISHES = {
    "Champion": ("graded", "A", 1),
    "Second": ("graded", "A", 2),
    "Third": ("graded", "A", 3),
    "Group B 1st": ("graded", "B", 1),
    "Group B 2nd": ("graded", "B", 2),
    "Group B 3rd": ("graded", "B", 3),
    "Open League 1st": ("open", "A", 1),
    "Open League 2nd": ("open", "A", 2),
    "Open League 3rd": ("open", "A", 3),
}


def fill(apps, _schema_editor):
    ranks = apps.get_model("calculatorapi", "ChampionsMeetingRank").objects
    for name, (league, group, place) in FINISHES.items():
        result = {"finals_league": league, "finals_group": group, "finals_place": place}
        if ranks.filter(name=name).count() != 1 or ranks.filter(**result).exists():
            continue
        ranks.filter(name=name, finals_league="", finals_group="", finals_place__isnull=True).update(**result)


class Migration(migrations.Migration):

    dependencies = [
        ("calculatorapi", "0205_cm_ticket_carats"),
    ]

    operations = [
        migrations.RunPython(fill, migrations.RunPython.noop),
    ]
