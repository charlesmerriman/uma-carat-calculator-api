"""
The Library's lists (notes/admin-mode-plan.md, Design 4): a table as its
Django admin list page builds it (ChangeList), with the same columns,
search, filters, sort and pages, read from the same query parameters.

Split from engine.py, which drives the forms; a list is read-only and shares
only the cell reader with it. A needs-attention check's list
(`?attention=<key>`, site_admin/attention.py) is the same list with the
check's ids swapped in for the key.
"""

import copy
from urllib.parse import parse_qsl, urlencode

from django.contrib.admin.options import IncorrectLookupParameters
from django.contrib.admin.utils import label_for_field
from django.core.exceptions import FieldDoesNotExist
from django.utils.text import capfirst

from ..models.source_notes import SourceNotes
from . import registry
from .engine import EngineError, _cell, model_admin  # pylint: disable=protected-access

def _with_ids(request, ids):
    """A copy of the request whose query swaps `attention` for `id__in`: the
    Django admin's own lookup on a local field, which its list accepts."""
    django_request = copy.copy(getattr(request, "_request", request))
    params = django_request.GET.copy()
    params.pop("attention", None)
    # "0" matches no row: an empty check shows an empty list, not every row.
    params["id__in"] = ",".join(str(pk) for pk in ids) or "0"
    django_request.GET = params
    return django_request


def _keep_attention(query, key):
    """A filter choice's query string, with the ids put back as the check's
    key, so a filter picked on a check's list keeps it and the address stays
    short however many rows the check names."""
    params = [(name, value) for name, value in parse_qsl(query.lstrip("?"), keep_blank_values=True)
              if name != "id__in"]
    return "?" + urlencode([*params, ("attention", key)])


def list_rows(request, model, attention=None):
    """The resource's list as its Django admin page builds it (ChangeList):
    its columns, search, filters, sort and pages, read from the same query
    parameters (q, o, p and each filter's own).

    `attention` is (check key, ids): the list is that check's rows
    (site_admin/attention.py), the key carried on every filter link."""
    model_admin_ = model_admin(model)
    try:
        changelist = model_admin_.get_changelist_instance(
            request if attention is None else _with_ids(request, attention[1]))
    except IncorrectLookupParameters as exc:
        raise EngineError(400, "That filter or sort isn't valid here.") from exc
    columns = [name for name in changelist.list_display if name != "action_checkbox"]
    sortable = set(changelist.sortable_by) if changelist.sortable_by is not None else None
    headers = []
    for name in columns:
        label = label_for_field(name, model, model_admin_)
        attr_order = _orderable(name, model, model_admin_)
        headers.append({
            "name": name,
            "label": capfirst(str(label)),
            "sortable": bool(attr_order) and (sortable is None or name in sortable),
            "order_index": changelist.list_display.index(name),
        })
    rows = _list_rows(changelist.result_list, columns, model, model_admin_)
    filters = []
    for spec in changelist.filter_specs:
        filters.append({
            "title": str(spec.title),
            "choices": [
                {"label": str(choice["display"]),
                 "query": choice["query_string"] if attention is None
                 else _keep_attention(choice["query_string"], attention[0]),
                 "selected": choice["selected"]}
                for choice in spec.choices(changelist)
            ],
        })
    return {
        "resource": registry.resource_name(model),
        "columns": headers,
        "rows": rows,
        "count": changelist.result_count,
        "total": changelist.full_result_count,
        "page": changelist.page_num,
        "pages": changelist.paginator.num_pages,
        "search": bool(changelist.search_fields),
        "query": changelist.query,
        "filters": filters,
        # Columns the Django admin's list lets you edit in place; the site
        # saves each such cell as an update of its row.
        "editable": list(changelist.list_editable),
        "attention": attention[0] if attention else None,
    }


def _list_rows(objects, columns, model, model_admin_):
    rows = []
    for obj in objects:
        row = {"id": obj.pk, "label": str(obj), "cells": [_cell(name, obj, model_admin_) for name in columns]}
        if issubclass(model, SourceNotes):
            # Each row's links, so "Open all sources" lists the rows in view
            # without a read per row.
            row["sources"] = obj.source_list()
        rows.append(row)
    return rows


def _orderable(name, model, model_admin_):
    try:
        model._meta.get_field(name)  # pylint: disable=protected-access
        return True
    except FieldDoesNotExist:
        attr = getattr(model_admin_, name, None) or getattr(model, name, None)
        return bool(getattr(attr, "admin_order_field", None) or getattr(attr, "ordering", None))
