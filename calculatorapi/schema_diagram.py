"""
Writes docs/database-schema.dbml, the diagram of every table, from the models.

    python manage.py write_schema_diagram

A test (tests/test_schema_diagram.py) fails while the file and the models
disagree, so a migration and its diagram change travel together.

Almost everything in the file is read off the models: columns, types, defaults,
choices, indexes, constraints, and a field's help_text. What a model can't say
(that a column is a game id and not a foreign key, say) is written by hand in
data/schema_notes.yaml, by model and column. Don't put such a note in help_text
instead: that is text the admin shows to editors, and changing it makes a
migration.

The file has to come out the same on every machine, so nothing here asks the
connected database (SQLite in tests) or the clock. The types and the constraint
SQL come from Django's PostgreSQL backend, which can write both without ever
connecting.
"""

import inspect
import json
import re
from enum import Enum
from functools import cached_property
from pathlib import Path

import yaml
from django.apps import apps
from django.conf import settings
from django.db import models
from django.db.migrations.recorder import MigrationRecorder
from django.db.utils import ConnectionHandler
from django.utils import translation

DIAGRAM_PATH = Path(settings.BASE_DIR) / "docs" / "database-schema.dbml"
NOTES_PATH = Path(__file__).resolve().parent / "data" / "schema_notes.yaml"
COMMAND = "python manage.py write_schema_diagram"

# Where a table goes when no section in schema_notes.yaml names it.
UNSORTED = "Not in a section yet"

HEADER = f"""\
// Paste this entire file into the dbdiagram.io DBML editor.
// WRITTEN BY A COMMAND: edits made here are lost. To bring it up to date: {COMMAND}
// A note a model can't carry goes in calculatorapi/data/schema_notes.yaml.
// Covers the application models, their automatic join tables and the framework tables.
// It describes the models. Production can hold a column longer than its model does, while a retired one waits to be dropped.
// Physical PostgreSQL table/column names; aliases are the Django model names.
// PostgreSQL types are used; local development may use SQLite.
// Django defaults, choices, validators and on_delete behavior are application rules,
// documented in notes rather than misrepresented as SQL defaults/enums/cascades.
// Partial unique indexes are documented in table notes; DBML has no index WHERE setting.
// This is a schema diagram, not a replacement for Django migrations or a live DB audit.
// Derived API fields, abstract models and proxy models do not create extra tables.
// DBML reference: https://dbml.dbdiagram.io/docs/

Project UmaMusumeCalculator {{
  database_type: 'PostgreSQL'
  Note: 'Complete model diagram. Model definitions only; no stored data. Physical tables use Django model aliases.'
}}
"""


def load_notes():
    """The hand-written half: the sections, and the notes on tables and columns."""
    return yaml.safe_load(NOTES_PATH.read_text(encoding="utf-8"))


def all_models():
    """Every model with a table, by class name. Django keeps its own migration
    record outside the app registry, so that one is added by hand."""
    own_table = [model for model in apps.get_models(include_auto_created=True) if not model._meta.proxy]
    return {model.__name__: model for model in [*own_table, MigrationRecorder.Migration]}


def quoted(text):
    """A DBML string."""
    return "'" + text.replace("\\", "\\\\").replace("'", "\\'") + "'"


def one_line(text):
    return " ".join(str(text).split())


def sentence(text):
    """The text with a full stop, so the next note doesn't run into it."""
    text = one_line(text)
    return text if not text or text[-1] in ".!?" else f"{text}."


class Diagram:
    """One run of the writer. `render()` is the whole file as text."""

    def __init__(self, notes=None):
        self.notes = load_notes() if notes is None else notes
        self.models = all_models()

    @cached_property
    def postgres(self):
        """PostgreSQL's side of Django, never connected."""
        handler = ConnectionHandler(
            {"default": {"ENGINE": "django.db.backends.postgresql", "NAME": "never-connected"}}
        )
        return handler["default"]

    @cached_property
    def editor(self):
        return self.postgres.schema_editor(collect_sql=True)

    def sections(self):
        """[(title, [model])], with any table no section names in one at the end."""
        sections = [
            (title, [self.models[name] for name in names if name in self.models])
            for title, names in self.notes["sections"].items()
        ]
        placed = {model for _, group in sections for model in group}
        unsorted = [self.models[name] for name in sorted(self.models) if self.models[name] not in placed]
        return [*sections, (UNSORTED, unsorted)] if unsorted else sections

    def render(self):
        sections = self.sections()
        parts = [HEADER]
        # The untranslated words, whatever language is active where this runs.
        with translation.override(None):
            for title, group in sections:
                parts.append(f"// {title}\n")
                parts.extend(self.table(model) for model in group)
        parts.append(
            "// Foreign keys. One-to-one relationships put the FK on the right.\n"
            "// Django on_delete rules are documented on each FK column.\n"
            + "".join(line for _, group in sections for model in group for line in self.refs(model))
        )
        for title, group in sections:
            names = "".join(f"  {model.__name__}\n" for model in group)
            # DBML takes one word for a group's name.
            word = re.sub(r"\W+", "_", title).strip("_")
            parts.append(f"TableGroup {word} {{\n{names}}}\n")
        return "\n".join(parts)

    # ---- tables ----

    def table(self, model):
        meta = model._meta
        lines = [f"Table {meta.db_table} as {model.__name__} {{"]
        lines += [f"  {self.column(field)}" for field in meta.local_concrete_fields]
        lines += self.block("indexes", self.indexes(model))
        lines += self.block("checks", self.checks(model))
        lines += ["", f"  Note: {quoted(self.table_note(model))}", "}", ""]
        return "\n".join(lines)

    @staticmethod
    def block(name, rows):
        return ["", f"  {name} {{", *(f"    {row}" for row in rows), "  }"] if rows else []

    def table_note(self, model):
        meta = model._meta
        parts = [f"Django model: {meta.label}."]
        if meta.auto_created:
            parts.append("Automatic Django many-to-many join table.")
        elif meta.app_label == "calculatorapi":
            source = Path(inspect.getfile(model)).relative_to(settings.BASE_DIR)
            parts.append(f"Source: {source.as_posix()}.")
        parts.append(sentence(self.notes["tables"].get(model.__name__, "")))
        for constraint in meta.constraints:
            if self.is_plain_unique(constraint) or isinstance(constraint, models.CheckConstraint):
                continue
            # CREATE UNIQUE INDEX "x" ON "table" (columns) WHERE ...
            sql = str(constraint.create_sql(model, self.editor))
            rule = sql.split(f'ON "{meta.db_table}" ', 1)[1]
            kind = "Partial unique index" if constraint.condition is not None else "Unique index"
            parts.append(f"{kind} {constraint.name}: UNIQUE {rule}.")
        return " ".join(part for part in parts if part)

    # ---- columns ----

    def column(self, field):
        kind = field.db_type(self.postgres)
        kind = f'"{kind}"' if " " in kind and "(" not in kind else kind.replace(", ", ",")
        rules = []
        if field.primary_key:
            rules.append("pk")
        if isinstance(field, models.AutoField):
            rules.append("increment")
        rules.append("null" if field.null else "not null")
        if field.unique and not field.primary_key:
            rules.append("unique")
        if field.has_db_default():
            rules.append(f"default: {self.database_default(field)}")
        check = field.db_check(self.postgres)
        if check:
            rules.append(f"check: `{check}`")
        note = self.column_note(field)
        if note:
            rules.append(f"note: {quoted(note)}")
        return f"{field.column} {kind} [{', '.join(rules)}]"

    @staticmethod
    def database_default(field):
        value = getattr(field.db_default, "value", field.db_default)
        value = value.value if isinstance(value, Enum) else value
        if isinstance(value, bool):
            return str(value).lower()
        if isinstance(value, str) and not isinstance(field, models.DecimalField):
            return quoted(value)
        if isinstance(value, (list, dict)):
            return f"`'{json.dumps(value)}'`"
        return str(value)

    def column_note(self, field):
        parts = []
        if field.has_default():
            parts.append(f"Django default: {self.django_default(field)}.")
        if field.remote_field:
            on_delete = field.remote_field.on_delete
            parts.append(f"Django on_delete: {getattr(on_delete, '__name__', on_delete)}.")
        if field.choices:
            choices = "; ".join(f"{value} ({one_line(label)})" for value, label in field.flatchoices)
            parts.append(f"Django choices: {choices}.")
        if getattr(field, "auto_now_add", False):
            parts.append("Django sets this timestamp on creation.")
        if getattr(field, "auto_now", False):
            parts.append("Django updates this timestamp on every save.")
        if isinstance(field, models.FileField):
            parts.append("Stored file path, not binary data.")
        parts.append(sentence(field.help_text))
        by_column = self.notes["columns"].get(field.model.__name__, {})
        parts.append(sentence(by_column.get(field.column, "")))
        # Only the validators written on the field: a field type adds its own
        # (a length, a number's range), which the type already says.
        own_rules = field._validators  # pylint: disable=protected-access
        parts += [f"Application validator: {self.validator(rule)}." for rule in own_rules]
        return " ".join(part for part in parts if part)

    @staticmethod
    def django_default(field):
        default = field.default
        # A list or dict default has to be a function, so it is never shared.
        # Calling it says more than its name does. Any other function may be a
        # clock or a random id, so that one is named instead.
        if isinstance(field, models.JSONField):
            return json.dumps(default() if callable(default) else default)
        if callable(default) and not isinstance(default, Enum):
            return f"{default.__module__}.{default.__qualname__}()"
        default = default.value if isinstance(default, Enum) else default
        return f'"{default}"' if isinstance(default, str) else str(default)

    @staticmethod
    def validator(rule):
        limit = getattr(rule, "limit_value", None)
        if limit is not None and not callable(limit):
            return f"{type(rule).__name__}({limit})"
        return getattr(rule, "__name__", type(rule).__name__)

    # ---- indexes, constraints, relationships ----

    @staticmethod
    def is_plain_unique(constraint):
        """One DBML can draw: columns only, on every row."""
        return isinstance(constraint, models.UniqueConstraint) and bool(
            constraint.fields and constraint.condition is None
        )

    def indexes(self, model):
        meta = model._meta

        def columns(names):
            shown = []
            for name in names:
                column = meta.get_field(name.lstrip("-")).column
                shown.append(f"`{column} DESC`" if name.startswith("-") else column)
            return shown[0] if len(shown) == 1 else f"({', '.join(shown)})"

        rows = [f"{columns(names)} [unique]" for names in meta.unique_together]
        rows += [
            f"{columns(constraint.fields)} [unique, name: {quoted(constraint.name)}]"
            for constraint in meta.constraints
            if self.is_plain_unique(constraint)
        ]
        rows += [f"{columns(index.fields)} [name: {quoted(index.name)}]" for index in meta.indexes]
        rows += [
            field.column for field in meta.local_concrete_fields if field.db_index and not field.unique
        ]
        return rows

    def checks(self, model):
        rows = []
        for constraint in model._meta.constraints:
            if isinstance(constraint, models.CheckConstraint):
                # ALTER TABLE ... ADD CONSTRAINT "x" CHECK (rule)
                sql = str(constraint.create_sql(model, self.editor))
                rule = sql.split(" CHECK (", 1)[1].removesuffix(")")
                rows.append(f"`{rule}` [name: {quoted(constraint.name)}]")
        return rows

    @staticmethod
    def refs(model):
        for field in model._meta.local_concrete_fields:
            if field.remote_field:
                target = field.target_field
                here = f"{model.__name__}.{field.column}"
                there = f"{target.model.__name__}.{target.column}"
                yield f"Ref: {there} - {here}\n" if field.one_to_one else f"Ref: {here} > {there}\n"


def render():
    """The whole file, as the models are now."""
    return Diagram().render()
