"""
Import one tab of the Carat Data Sheet into event rows (calculatorapi/event_sheet.py
says what it writes and what it never touches).

    python manage.py import_event_sheet --tab "Login Gifts" --dry-run
    python manage.py import_event_sheet --tab "Login Gifts" --apply --expect 3f9a1c2b7d10
    python manage.py import_event_sheet --tab "Login Gifts" --csv /path/Login_Gifts.csv --dry-run
    python manage.py import_event_sheet --all --csv-dir notes/carat-data-sheet/sheet-2026-12-01   # SQLite only

On production it is run by hand, one tab at a time (owner, 2026-12-01): the dry run
prints what it would add, fill and leave alone, and a fingerprint of the tab as it was
fetched; the apply writes only when given that fingerprint, so it refuses a tab that
changed after the dry run was read. Never on a deploy.
"""

import uuid
from pathlib import Path

from django.core.management.base import BaseCommand, CommandError
from django.db import connection

from calculatorapi import event_sheet


class Command(BaseCommand):
    help = "Import one tab of the Carat Data Sheet into event rows (dry run first)."

    def add_arguments(self, parser):
        parser.add_argument("--tab", choices=sorted(event_sheet.TABS), help="The sheet's tab name.")
        parser.add_argument("--csv", help="Read this CSV file instead of fetching the tab.")
        parser.add_argument("--all", action="store_true", help="Every tab (SQLite only).")
        parser.add_argument("--csv-dir", help="With --all: read <dir>/<Tab_Name>.csv instead of fetching.")
        mode = parser.add_mutually_exclusive_group(required=True)
        mode.add_argument("--dry-run", action="store_true")
        mode.add_argument("--apply", action="store_true")
        parser.add_argument("--expect", help="With --apply: the fingerprint the dry run printed.")

    def handle(self, *args, **options):
        if options["all"]:
            if connection.vendor != "sqlite":
                raise CommandError("--all runs on a SQLite database only. On production, import one --tab at a time.")
            tabs = list(event_sheet.TABS.values())
        elif options["tab"]:
            tabs = [event_sheet.TABS[options["tab"]]]
        else:
            raise CommandError("Name a --tab (or --all on SQLite).")
        if options["apply"] and not options["all"] and not options["expect"]:
            raise CommandError("--apply needs --expect <fingerprint> from the dry run.")
        batch = uuid.uuid4()
        for tab in tabs:
            text = self._text(tab, options)
            try:
                plan = event_sheet.plan_tab(tab, text)
            except event_sheet.SheetError as exc:
                raise CommandError(str(exc)) from exc
            for line in event_sheet.describe(plan):
                self.stdout.write(line)
            if options["dry_run"]:
                continue
            if options["expect"] and options["expect"] != plan.fingerprint:
                raise CommandError(
                    f"The tab changed since the dry run (now {plan.fingerprint}, expected {options['expect']}). "
                    "Run the dry run again and read it first.")
            created, filled = event_sheet.apply_plan(plan, batch=batch)
            self.stdout.write(self.style.SUCCESS(f'  "{tab.name}": added {created}, filled {filled}.'))

    @staticmethod
    def _text(tab, options):
        if options["csv"]:
            return Path(options["csv"]).read_text(encoding="utf-8")
        if options["csv_dir"]:
            return (Path(options["csv_dir"]) / f"{tab.name.replace(' ', '_')}.csv").read_text(encoding="utf-8")
        return event_sheet.fetch_tab(tab.name)
