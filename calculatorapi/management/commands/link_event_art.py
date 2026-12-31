"""
Give event rows the pictures uploaded for them (calculatorapi/event_art.py).

    python manage.py link_event_art --dry-run
    python manage.py link_event_art

Then points every race, campaign and scenario at the light copies of its
picture (calculatorapi/light_pictures.py).

Add-only: a row that has a picture keeps it. Runs on every deploy, after the
other art linkers; a Space that cannot be listed skips the link, never the
deploy.
"""

from django.core.management.base import BaseCommand

from calculatorapi import event_art
from calculatorapi.light_pictures import link_light_pictures


class Command(BaseCommand):
    help = "Link uploaded event pictures to the event rows, Legend Races and kinds with none."

    def add_arguments(self, parser):
        parser.add_argument("--dry-run", action="store_true")

    def handle(self, *args, **options):
        try:
            changes = event_art.plan()
        except Exception as error:  # pylint: disable=broad-except
            # On the deploy's path before gunicorn: never fail the boot.
            self.stdout.write(self.style.WARNING(f"Event art link skipped: {error!r}"))
            return
        for row, field, path in changes[:20]:
            self.stdout.write(f"  {type(row).__name__} {row.pk}: {field} = {path}")
        if options["dry_run"]:
            self.stdout.write(f"Would link {len(changes)} picture(s).")
        else:
            self.stdout.write(f"Linked {event_art.link(changes)} picture(s).")
        try:
            link_light_pictures(options["dry_run"], self.stdout)
        except Exception as error:  # pylint: disable=broad-except
            self.stdout.write(self.style.WARNING(f"Light copies not linked: {error!r}"))
