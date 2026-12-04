"""
The command bar's record search (notes/admin-mode-plan.md, PR 12, extra e):
Ctrl+K with Admin mode on.

    GET /site-admin/search?q=  ->  {groups: [{resource, label, section, results: [{id, label, image}]}]}

Each table is searched by ITS OWN Django admin search (`get_search_fields`,
`get_search_results`), so a name finds the same rows the Django admin's
search box would; PER_RESOURCE rows a table, only tables the caller may view
and that have a search. Two letters at least. The window's tools are matched
by name on the client. `image` is the row's own picture or null, the picker's
rule (`engine._image_url`): the column is already loaded, so it costs no query.
"""

from . import access, engine, registry

PER_RESOURCE = 5
MIN_LENGTH = 2


def search(request, query):
    query = (query or "").strip()
    if len(query) < MIN_LENGTH:
        return []
    groups = []
    for section in registry.SECTIONS:
        for model in section.models():
            if not registry.is_resource(model) or not access.can(request, model, access.VIEW):
                continue
            model_admin = engine.model_admin(model)
            if not model_admin.get_search_fields(request):
                continue
            queryset, may_have_duplicates = model_admin.get_search_results(
                request, model_admin.get_queryset(request), query)
            if may_have_duplicates:
                queryset = queryset.distinct()
            rows = list(queryset[:PER_RESOURCE])
            if rows:
                meta = model._meta  # pylint: disable=protected-access
                groups.append({
                    "resource": registry.resource_name(model),
                    "label": str(meta.verbose_name_plural).capitalize(),
                    "section": section.key,
                    "results": [
                        {"id": obj.pk, "label": str(obj), "image": engine._image_url(obj)}  # pylint: disable=protected-access
                        for obj in rows
                    ],
                })
    return groups
