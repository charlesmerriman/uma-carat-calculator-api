"""
The picker behind a foreign key on the site: search a table the way its
Django admin's own autocomplete does (the page's `search_fields`, through
`get_search_results`), with each record's picture.

`ids` resolves records the editor already holds (a draft's choices) to their
labels instead of searching.
"""

from . import engine

RESULTS_MAX = 20


def pick(request, model, query, ids=()):
    model_admin_ = engine.model_admin(model)
    queryset = model_admin_.get_queryset(request)
    if ids:
        queryset = queryset.filter(pk__in=list(ids)[:100])
    elif query:
        queryset, _ = model_admin_.get_search_results(request, queryset, query)
    return [
        {"id": obj.pk, "label": str(obj), "image": engine._image_url(obj)}  # pylint: disable=protected-access
        for obj in queryset[: (100 if ids else RESULTS_MAX)]
    ]
