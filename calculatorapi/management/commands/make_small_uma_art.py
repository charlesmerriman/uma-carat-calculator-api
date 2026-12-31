"""
Makes the small copy of every layered uma picture in storage that has none
(small_uma_art.py), then points the umas at the copies.

ONLY EVER ADDS FILES. No full file is written, and a copy already there is left
as it is, so a run cut short can be started again.

`--dry-run` lists the storage and writes nothing. It reads one picture of each
layer to say how big the copies come out.

The default storage is the PRODUCTION bucket even on a developer's machine: a
run there adds the live files, but links them in the local database only. The
live rows are linked by the next deploy, or by
`link_borderless_art --kind layers` there.

Usage:
    python manage.py make_small_uma_art --dry-run
    python manage.py make_small_uma_art
"""

from django.core.files.base import ContentFile
from django.core.files.storage import default_storage
from django.core.management.base import BaseCommand

from calculatorapi.management.commands.link_borderless_art import link_small_layers
from calculatorapi.small_uma_art import LAYERS, layer_of, missing_copies, small_copy


def _read(name):
    with default_storage.open(name, "rb") as handle:
        return handle.read()


class Command(BaseCommand):
    help = "Make the small copies of the layered uma art that are missing. Only adds files."

    def add_arguments(self, parser):
        parser.add_argument("--dry-run", action="store_true", help="Say what is missing without writing anything.")

    def handle(self, *args, **options):
        missing = missing_copies()
        verb = "Would make" if options["dry_run"] else "Making"
        self.stdout.write(f"{verb} {len(missing)} small copies.")
        if options["dry_run"]:
            self._samples(missing)
        else:
            self._make(missing)
        link_small_layers(options["dry_run"], self.stdout, self.style)

    def _samples(self, missing):
        for layer in LAYERS:
            full, name = next((pair for pair in missing if f"/{layer}/" in pair[0]), (None, None))
            if full:
                content = _read(full)
                small = len(small_copy(content, layer))
                self.stdout.write(f"    {full} ({len(content)} bytes) -> {name} ({small} bytes)")

    def _make(self, missing):
        made, failed = 0, []
        for full, name in missing:
            # One at a time and one failure at a time: a picture that can't be
            # read must not stop the ones after it.
            try:
                default_storage.save(name, ContentFile(small_copy(_read(full), layer_of(full))))
                made += 1
            except Exception as error:  # pylint: disable=broad-except
                failed.append(f"{full}: {error!r}")
        self.stdout.write(self.style.SUCCESS(f"Made {made}."))
        for line in failed:
            self.stdout.write(self.style.WARNING(f"    failed, {line}"))
