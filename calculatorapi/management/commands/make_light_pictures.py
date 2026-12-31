"""
Makes the two light copies of every event picture in storage that has none
(calculatorapi/light_pictures.py), then points the events at them.

ONLY EVER ADDS FILES. No picture is written, and a copy already there is left
as it is, so a run cut short can be started again.

`--dry-run` lists the storage and writes nothing. It reads one picture of each
folder to say how big the copies come out.

The default storage is the PRODUCTION bucket even on a developer's machine: a
run there adds the live files, but links them in the local database only. The
live rows are linked by the next deploy, or by `link_event_art` there.

Usage:
    python manage.py make_light_pictures --dry-run
    python manage.py make_light_pictures
"""

from django.core.files.base import ContentFile
from django.core.files.storage import default_storage
from django.core.management.base import BaseCommand

from calculatorapi.light_pictures import FOLDERS, light_copy, light_name, link_light_pictures, missing_copies


def _read(name):
    with default_storage.open(name, "rb") as handle:
        return handle.read()


class Command(BaseCommand):
    help = "Make the light copies of the event pictures that are missing. Only adds files."

    def add_arguments(self, parser):
        parser.add_argument("--dry-run", action="store_true", help="Say what is missing without writing anything.")

    def handle(self, *args, **options):
        missing = missing_copies()
        verb = "Would make" if options["dry_run"] else "Making"
        self.stdout.write(f"{verb} {sum(len(widths) for _full, widths in missing)} copies of {len(missing)} pictures.")
        if options["dry_run"]:
            self._samples(missing)
        else:
            self._make(missing)
        link_light_pictures(options["dry_run"], self.stdout)

    def _samples(self, missing):
        for folder in FOLDERS:
            full, widths = next((pair for pair in missing if pair[0].startswith(f"{folder}/")), (None, ()))
            if full:
                content = _read(full)
                self.stdout.write(f"    {full} ({len(content)} bytes)")
                for width in widths:
                    self.stdout.write(f"      -> {light_name(full, width)} ({len(light_copy(content, width))} bytes)")

    def _make(self, missing):
        made, failed = 0, []
        for full, widths in missing:
            # One failure at a time: a picture that can't be read must not stop
            # the ones after it.
            try:
                content = _read(full)
                for width in widths:
                    default_storage.save(light_name(full, width), ContentFile(light_copy(content, width)))
                    made += 1
            except Exception as error:  # pylint: disable=broad-except
                failed.append(f"{full}: {error!r}")
        self.stdout.write(self.style.SUCCESS(f"Made {made}."))
        for line in failed:
            self.stdout.write(self.style.WARNING(f"    failed, {line}"))
