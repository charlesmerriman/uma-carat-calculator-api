"""docs/database-schema.dbml, written from the models (schema_diagram.py)."""

import difflib
import re

from django.test import SimpleTestCase

from calculatorapi import schema_diagram


class SchemaDiagramTests(SimpleTestCase):
    """No database: the writer never asks one, and SimpleTestCase refuses if it tries."""

    def test_the_file_matches_the_models(self):
        written = schema_diagram.DIAGRAM_PATH.read_text(encoding="utf-8")
        wanted = schema_diagram.render()
        if written == wanted:
            return
        changes = list(
            difflib.unified_diff(written.splitlines(), wanted.splitlines(), "the file", "the models", n=0, lineterm="")
        )
        self.fail(
            "docs/database-schema.dbml is out of date. Run this in backend/ and commit the file:\n\n"
            f"    {schema_diagram.COMMAND}\n\n" + "\n".join(changes[:20])
        )

    def test_a_note_names_a_table_and_column_that_exist(self):
        # Otherwise a renamed column would drop its note without a word.
        notes = schema_diagram.load_notes()
        models = schema_diagram.all_models()
        placed = [name for names in notes["sections"].values() for name in names]
        named = {*placed, *notes["tables"], *notes["columns"]}
        self.assertEqual(sorted(named - set(models)), [], "data/schema_notes.yaml names models that don't exist")
        self.assertEqual(len(placed), len(set(placed)), "a model is in two sections")
        for name, by_column in notes["columns"].items():
            columns = {field.column for field in models[name]._meta.local_concrete_fields}
            self.assertEqual(
                sorted(set(by_column) - columns), [], f"data/schema_notes.yaml: {name} has no such column"
            )

    def test_a_model_in_no_section_is_still_drawn(self):
        notes = {"sections": {"Everything else": []}, "tables": {}, "columns": {}}
        text = schema_diagram.Diagram(notes).render()
        self.assertIn(f"// {schema_diagram.UNSORTED}\n", text)
        self.assertEqual(len(re.findall(r"^Table ", text, re.M)), len(schema_diagram.all_models()))

    def test_quotes_and_backslashes_are_escaped(self):
        self.assertEqual(schema_diagram.quoted(r"it's a \d"), r"'it\'s a \\d'")
