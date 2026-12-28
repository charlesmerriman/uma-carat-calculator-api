"""
Writes docs/database-schema.dbml from the models. Run it after any change to a
model or to data/schema_notes.yaml, and commit the file with that change; a test
fails until you do.

Usage:
    python manage.py write_schema_diagram

It only reads the models, never the database, so it is safe anywhere.
-> calculatorapi/schema_diagram.py
"""

from django.core.management.base import BaseCommand

from calculatorapi import schema_diagram


class Command(BaseCommand):
    help = "Writes docs/database-schema.dbml from the models."

    def handle(self, *args, **options):
        path = schema_diagram.DIAGRAM_PATH
        text = schema_diagram.render()
        if path.exists() and path.read_text(encoding="utf-8") == text:
            self.stdout.write(f"{path.name} is already up to date.")
            return
        path.write_text(text, encoding="utf-8")
        self.stdout.write(f"Wrote {path}.")
