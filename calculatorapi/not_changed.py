"""Telling a browser that the answer it already holds is still the right one.

Until 2026-12-30 every visit downloaded /calculator-data (210 KB) and
/pvp-catalogue (150 KB) again, changed or not: neither answer said what it was,
so a browser had nothing to ask about. Now each carries an ETag, a fingerprint
of its JSON. The browser keeps the answer, sends the fingerprint with its next
request, and gets an empty 304 when it is still the same.
"""

from django.utils.cache import get_conditional_response, patch_vary_headers


def answer_or_not_changed(request, tag, answer):
    """A 304 for a browser that already holds the answer `tag` names, else
    `answer()`. Either way it may be kept by that browser alone, and only to be
    checked here again before every use.

    `tag` must change whenever any byte of the JSON does, whoever is asking.
    """
    # Weak ("W/"): one answer goes out plain, gzipped and as the edge's brotli.
    etag = f'W/"{tag}"'
    response = get_conditional_response(request, etag=etag) or answer()
    response["ETag"] = etag
    # `private`: a signed-in answer is that person's plan, so nothing between
    # here and their browser may keep it. `no-cache` is "ask every time", not
    # "don't keep it".
    response["Cache-Control"] = "private, no-cache"
    # Two people may share a browser: one account's copy is never the other's.
    patch_vary_headers(response, ("Accept-Encoding", "Authorization"))
    return response
