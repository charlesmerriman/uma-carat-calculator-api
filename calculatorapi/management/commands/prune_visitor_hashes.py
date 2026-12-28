"""
Drops old per-visitor deduplication hashes.

VisitorHash rows exist for one reason: to answer "have we already counted this
visitor?" while a day and its month are still being counted (see
calculatorapi/visits.py). Once those uniques are rolled up into the DailyVisit
and MonthlyVisit counters, the hashes carry no information anyone can use — they
are salted per-month, so they cannot be joined across months or matched back to
an IP.

Pruning them is therefore pure housekeeping, not data loss: the counter rows are
the permanent record and this command never touches them. It exists so the
scratch table does not grow without bound.

DO NOT set --days below ~45. The monthly-unique check asks "any row for this
hash since the 1st?", so pruning a visitor's earlier rows mid-month would let
them be counted as new a second time and inflate that month's figure.

Usage:
    python manage.py prune_visitor_hashes --dry-run   # report only
    python manage.py prune_visitor_hashes             # keeps the last 90 days
    python manage.py prune_visitor_hashes --days 120

Runs on every deploy. Between deploys the bot worker asks the site for the same
thing every hour (POST /bot/upkeep), so the 90 days hold in a quiet month too.
Idempotent, and exits 0 when there is nothing to delete.
"""

from django.core.management.base import BaseCommand

from calculatorapi.visits import VISITOR_HASH_RETENTION_DAYS, prune_visitor_hashes


class Command(BaseCommand):
    help = "Delete visitor deduplication hashes older than the retention window."

    def add_arguments(self, parser):
        parser.add_argument(
            "--days",
            type=int,
            default=VISITOR_HASH_RETENTION_DAYS,
            help=(
                "Keep hashes from the last N days "
                f"(default {VISITOR_HASH_RETENTION_DAYS})."
            ),
        )
        parser.add_argument(
            "--dry-run",
            action="store_true",
            help="Report what would be deleted without writing anything.",
        )

    def handle(self, *args, **options):
        days = options["days"]
        dry_run = options["dry_run"]

        count, cutoff = prune_visitor_hashes(days, dry_run=dry_run)
        if not count:
            self.stdout.write(f"Nothing to prune (no hashes older than {cutoff}).")
        elif dry_run:
            self.stdout.write(
                self.style.WARNING(
                    f"DRY RUN: would delete {count} hash(es) dated before {cutoff}."
                )
            )
        else:
            self.stdout.write(
                self.style.SUCCESS(
                    f"Deleted {count} hash(es) dated before {cutoff}. "
                    "Daily visit counts are unaffected."
                )
            )
