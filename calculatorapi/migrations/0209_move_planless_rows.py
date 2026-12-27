"""Every planned banner row into a plan, before `0210` makes `plan` required.

`plan` was added empty in `0066` and filled in `0067`. The version before that
was still answering players while it ran, so rows it saved in those minutes had
an owner and no plan. The site moved a person's leftovers the next time they
opened it; this does the same for anyone who hasn't been back:

- an active plan: the rows join it;
- plans, none of them active: the oldest becomes active, and the rows join it;
- no plan: they get a "Main plan", and the rows join it.

Production had no such row left when this was written (2026-12-26), so there it
changes nothing.

Rows only. The ALTER is a migration of its own: Postgres refuses to alter a
table whose rows the same transaction has just rewritten, and SQLite, which the
tests run on, does not.
"""

from django.db import migrations
from django.db.models import OuterRef, Subquery

# A copy, not an import of models.plan.DEFAULT_PLAN_NAME: a migration keeps
# doing what it did on the day it ran, even if that name changes.
MAIN_PLAN_NAME = "Main plan"


def move_rows(apps, _schema_editor):
    Plan = apps.get_model("calculatorapi", "Plan")
    UserPlannedBanner = apps.get_model("calculatorapi", "UserPlannedBanner")
    planless = UserPlannedBanner.objects.filter(plan__isnull=True)

    owners = set(planless.values_list("user_id", flat=True))
    if not owners:
        return
    owners -= set(Plan.objects.filter(user_id__in=owners, is_active=True).values_list("user_id", flat=True))

    # Oldest first (the plan list's own order), so each owner's first one wins.
    oldest = {}
    for user_id, plan_id in (
        Plan.objects.filter(user_id__in=owners).order_by("created_at", "id").values_list("user_id", "id")
    ):
        oldest.setdefault(user_id, plan_id)
    Plan.objects.filter(id__in=oldest.values()).update(is_active=True)

    # public_id has a random default, drawn per plan, so each gets its own.
    Plan.objects.bulk_create(
        Plan(user_id=user_id, name=MAIN_PLAN_NAME, is_active=True) for user_id in sorted(owners - set(oldest))
    )

    # One UPDATE however many rows there are, as in 0067.
    active_plan_of_owner = Plan.objects.filter(user_id=OuterRef("user_id"), is_active=True).values("id")[:1]
    planless.update(plan_id=Subquery(active_plan_of_owner))


class Migration(migrations.Migration):

    dependencies = [
        ("calculatorapi", "0208_pvp_run_event_answers"),
    ]

    operations = [
        # Nothing to undo: the rows are where the site would have put them.
        migrations.RunPython(move_rows, migrations.RunPython.noop),
    ]
