"""Server-side cache for ``GET /pvp-guides/<kind>/<event_id>``, one guide's page.

A sibling of skills_cache.py and pvp_catalogue_cache.py: read those modules'
docstrings (and public_payload_cache.py's before them) for the one-process
LocMem constraint, the bulk writers signals cannot see, and why the receivers
are module-level functions connected with ``weak=False``.

WHY IT EXISTS
-------------
The guide was left uncached while it was "tens of kilobytes, never on /app
load". By 2026-12-01 one guide was ~260 KB and cost about 1.8 s of server time
to build (26 queries, most of it the skill hover cards), and at that evening's
peak 110 guide loads in 3.5 minutes took 26% of everything the one CPU did
while the API timed out for seven minutes. A guide's body is the same for
every reader in one of two groups (below), so it is built once and kept.

WHAT IS DIFFERENT
-----------------
* A GUIDE EDIT IS SCOPED TO THAT GUIDE, BY THE KEY, NOT BY A SIGNAL. Every
  path that writes a guide ends in pvp_guide_revisions.record(), which bumps
  ``PvpGuide.version``, and a ``save()`` of the row moves ``updated_at``
  (auto_now). Both are in the key, read fresh from the guide row on every
  request, so a saved guide is simply never looked up under its old key again.
  The guide's own tables are therefore NOT in ``_RELEVANT_MODELS``: the site
  editor autosaves (11 saves of one guide in that same 3.5 minutes), and a
  signal on its rows would drop every OTHER guide's body with each one.
  THE RULE THIS LEANS ON: a writer of guide rows calls record(), or
  ``invalidate()`` here. One that does neither is stale until the TTL.
  The guide's changelog is in the body too: record() writes it, in the same
  transaction as the version bump, so an autosave drops nothing else.
* A GENERATION for everything a guide embeds from the catalogue (its umas,
  cards, skills and their sources, the scenario). A write there can change any
  guide, and LocMem cannot delete by prefix, so every key carries the current
  generation and a write moves to a new one, as in skills_cache.py.
* TWO BODIES PER GUIDE, never one. A reader with early access
  (pvp_guide_editing.sees_jp_only_skills) gets JP-only skills that nobody
  else may be sent yet, so that flag is part of the key. It is the ONLY
  difference: a skill's own facts are the same in both.
* WHO MAY READ IS NOT CACHED. The view asks guide_access.can_read against the
  fresh guide row before it touches this module, so closing a guide refuses
  the very next request whatever is held here.
* COMMENT COUNTS ARE NOT IN THE BODY. They change when anyone comments, so
  the view adds them to the cached bytes on every request (one small query).

"Out on Global" (global_release.py) depends on the clock as well as on
writes, so it can lag a release by the TTL, as it does on the skill pages.
"""

import threading
import uuid

from django.core.cache import caches

CACHE_ALIAS = "pvp-guides"
GENERATION_KEY = "pvp_guide:generation"
# Bump the version suffix when the body's SHAPE changes.
BODY_KEY = "pvp_guide:body:v3:{generation}:{guide_id}:{version}:{updated_at}:{jp_only}:{origin}"

# Backstop only, as in pvp_catalogue_cache.py: it bounds how stale a body can
# be after a write nothing here saw, and how long "out on Global" can lag.
CACHE_TTL_SECONDS = 300

# One rebuild at a time, for the reason public_payload_cache.rebuild_lock
# gives: four threads that all miss at once would otherwise each pay the build.
rebuild_lock = threading.Lock()

# The catalogue tables a guide's body embeds rows from. Lower-case model names.
# NOT the guide's own tables: see "A GUIDE EDIT IS SCOPED" above.
_RELEVANT_MODELS = frozenset({
    "uma",
    "supportcard",
    "skill",
    "skillalias",  # a [[mention]] resolves through an old name kept as an alias
    "skillevolutioncondition",
    "umaskill",
    "supportcardskill",
    "scenario",
})


def _cache():
    return caches[CACHE_ALIAS]


def _generation():
    generation = _cache().get(GENERATION_KEY)
    if generation is None:
        generation = uuid.uuid4().hex
        _cache().set(GENERATION_KEY, generation, None)
    return generation


def body_key(guide, jp_only, origin):
    """The key one guide's body lives under right now.

    `guide` needs only id, version and updated_at (the view's one-query row
    read). `jp_only` is sees_jp_only_skills for the reader. `origin` is the
    request's scheme and host: image URLs are made absolute against it, so a
    body built for one host is never sent to a reader on another.

    TAKE THE KEY ONCE, BEFORE BUILDING, and store under that same key. The
    generation in it is the one the build started from; if a catalogue write
    lands mid-build, the body goes in under the old generation and is never
    read again. Reading the generation again at store time (what skills_cache
    does) would file a stale body under the new one.
    """
    return BODY_KEY.format(
        generation=_generation(),
        guide_id=guide.pk,
        version=guide.version,
        updated_at=guide.updated_at.timestamp(),
        jp_only=int(bool(jp_only)),
        origin=origin,
    )


def read(key):
    """The cached body as JSON bytes, or None on a miss."""
    return _cache().get(key)


def store(key, json_bytes):
    _cache().set(key, json_bytes, CACHE_TTL_SECONDS)


def invalidate(**_kwargs):
    """Move to a new generation: every guide's body is rebuilt on its next
    read. Also the signal receiver, hence **_kwargs."""
    _cache().set(GENERATION_KEY, uuid.uuid4().hex, None)


def _invalidate_now_and_on_commit():
    """Now AND once the write commits: public_payload_cache._invalidate_now_and_on_commit."""
    from django.db import transaction  # pylint: disable=import-outside-toplevel
    invalidate()
    transaction.on_commit(invalidate)


def affects_guides(sender):
    """True if saving/deleting `sender` should drop the cached guide bodies."""
    meta = getattr(sender, "_meta", None)
    if meta is None:
        return False
    return meta.app_label == "calculatorapi" and meta.model_name in _RELEVANT_MODELS


def _on_write(sender, **kwargs):
    if affects_guides(sender):
        _invalidate_now_and_on_commit()


def connect_invalidation_signals():
    """Wire invalidation to catalogue writes. Called from AppConfig.ready()."""
    # pylint: disable=import-outside-toplevel
    from django.db.models.signals import post_delete, post_save

    post_save.connect(_on_write, weak=False, dispatch_uid="pvp_guide_cache_save")
    post_delete.connect(_on_write, weak=False, dispatch_uid="pvp_guide_cache_delete")
