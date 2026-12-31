# Development

Local setup, content, commands, deployment and configuration. The [README](../README.md) has
the overview.

## Local setup

```bash
python -m venv .venv && source .venv/bin/activate
pip install -r requirements-dev.txt    # runtime dependencies plus lint tooling
cp .env.example .env
python manage.py migrate
python manage.py createsuperuser       # a staff account for /admin
# The first /admin login sets up an authenticator app (admin.md, "Signing
# in"); ADMIN_REQUIRE_OTP=False in .env keeps the local admin password-only.
python manage.py runserver
```

[`.env.example`](../.env.example) is annotated and runs as-is locally: Django falls back to SQLite
and an insecure development secret key. Sign-in additionally needs the OAuth client credentials
for the provider you test with, and `FRONTEND_URL` must produce the exact redirect URI
registered in that provider's console.

## Local content

A fresh database starts empty. No content snapshot is ever loaded INTO production: content is
authored in the admin and Admin mode (the deploy's `import_game_data` writes only what the
game's own files say), and `loaddata` upserts by primary key, so a seeding script is one stray run
(or one wrong `DATABASE_URL`) away from overwriting live edits with a stale snapshot. The
JSON in `calculatorapi/fixtures/` is a one-way export that nothing loads.

Content does travel the other way, from production down to a local SQLite database:

```bash
python manage.py migrate
python manage.py pull_prod_content      # needs doctl signed in, and DO_SPACES_* in .env
python manage.py createsuperuser        # accounts are never copied, so make your own
```

`pull_prod_content` dumps the content tables in the production container (a read), carries
the file out through the media Space as a private object it deletes afterwards, and replaces
the local content tables with it. Run it again whenever local content has fallen behind.
It copies only the tables listed in `calculatorapi/content_snapshot.py`: no accounts, plans,
supporters, credentials, traffic counts or analytics snapshots. Both it and
`load_content_snapshot` refuse any database that is not SQLite.

A refresh keeps local accounts and their rows. If one of those rows points at content that
production has since deleted, the load stops and changes nothing; delete the row it names,
or start over by moving `db.sqlite3` aside and running the three commands above.

Local `.env` points at production's media Space, which is why pulled rows show their images.
It also means a file uploaded through the local admin lands in the production bucket.

For a quick look at real content with no local database at all, run the frontend against
the production API with `npm run dev:live`
([details](https://github.com/charlesmerriman/uma-carat-calculator-web/blob/HEAD/docs/development.md#choosing-a-backend)).
Sign-in there is real: signed in, a save writes to the live database under your own account.

## Tests and linting

```bash
python manage.py test --parallel                                     # the whole suite
python manage.py test calculatorapi.tests.test_ledger                # one module
python manage.py test calculatorapi.tests.test_ledger.LedgerTests    # one class
pylint calculatorapi/ calculatorproject/ partner_lookup/
```

CI runs both on every push to `develop` and `master`, never on a pull request, with the tests in
four shards. The tests live in `calculatorapi/tests/`, one module per feature area. The Discord
bot worker has its own: `python -m unittest discover -s tests -t .` from `bot/`, a third CI job.
Every test starts with an empty cache (`CalculatorTestCase` in `tests/base.py`), so no
result depends on which tests ran before it.

## Management commands

**Event pictures** (`notes/carat-data-sheet-plan.md` PR 9): `scripts/data/event_art.csv` lists
which of a teammate's Drive files becomes which picture (`scripts/build_event_art_list.py`
builds it from a listing of the Drive's `Output/Event Images` folder). `python
scripts/upload_event_art.py` reports; `--upload` fetches each file, converts it to WebP and
puts it in the Space, skipping names already there: it writes to the production bucket, so
it runs by hand on the owner's go. `link_event_art` (on every deploy, after the other art
linkers) gives each race, story event and kind with no
picture the file named for it; add-only, except that a race on its own name logo moves to
the banner with the uma once one arrives. Then it points every Champions Meeting, League of
Heroes, campaign and scenario at the light copies of its picture (`make_light_pictures`, below).

**No Google Sheet is read any more** (2026-12-04). `import_event_sheet` (the Carat Data
Sheet's event tabs), `load_sheet_pvp_guides` and the PvP guide's "Load from the sheet" were
removed when the site stopped depending on the sheets: events and guides are edited in the
admin, Admin mode and the Lab. Git history has them.

| Command | What it does |
|---|---|
| `sync_changelog` | Writes `calculatorapi/data/changelog.yaml` into the changelog table. Runs on every deploy; use `--dry-run --strict` locally to validate the file |
| `create_content_editor_group` | Creates or refreshes the "Content editors" permission group. Runs on every deploy after `migrate`; locally run it by hand, after `migrate` |
| `pull_prod_content` | Local only. Replaces the local content tables with a fresh snapshot of production's; see "Local content" |
| `load_content_snapshot` | Local only. Loads a snapshot file kept with `pull_prod_content --keep` |
| `seed_anniversary_campaigns` | Local only (refuses anything but SQLite). Adds any missing anniversary campaigns, parts and products; never changes or deletes one that exists |
| `sync_patreon_supporters` | Syncs supporters from the Patreon API; the daily Action reaches the same reconcile over HTTP |
| `set_patreon_tier_order` | Sets supporter tier order from `NAME=ORDER` pairs |
| `seed_plan_gallery_demo` | Local only (refuses anything but SQLite). Ten fake accounts post plans to Community plans, with votes and comments; `--clear` removes them. Needs upcoming banners, so run it after `pull_prod_content` |
| `seed_gallery_demo` | Local only (refuses anything but SQLite). Twelve fake accounts post teams to the PvP gallery for the event the PvP page opens on, with votes, views and comments; `--clear` removes them |
| `prune_visitor_hashes` | Deletes visitor de-duplication hashes older than the retention window (90 days, never below 45). Runs on every deploy; the bot worker asks for the same every hour (`POST /bot/upkeep`) |
| `snapshot_analytics` | Keeps today's copy of the admin analytics report unless one exists (the admin also keeps one on its first rebuild each day). Runs on every deploy; never fails it |
| `purge_user_pii` | On every non-staff account: blanks the email, name, display name and password, deletes the API token (everyone is signed out), erases their gallery content (posts, comments, votes, saves, guide drafts) and clears their supporter link. Plans and linked sign-in providers stay, so an account with a provider linked can sign in again; one without can't. `--include-patreon` also blanks supporters' emails. **Irreversible**, so run it with `--dry-run` first |
| `import_game_data` | Fills the game-data columns on Uma and SupportCard and creates or updates every Skill and Spark from `scripts/data/master_snapshot/`, then the JP-only skills, evolutions, JP outfits' and cards' links and JP-only cards' types from `jp_snapshot/`, UmaTL's English from `umatl/`, and GameTora's skill names from `gametora/` as search-only aliases (global always wins; `--global-only` skips all three). Runs on every deploy with `--no-input`, after `migrate`; by hand, `--dry-run` first; `--gametora skills.json` adds the detailed descriptions |
| `import_game_data` also creates every `StoryEvent` and its free cards from `story_events.json` in both snapshot folders (Global's events with English names, JP's for the ones still to come), matching each to its banner by start date. It never touches what editors own (logo, working name, a card's mark and note, a banner set by hand, rewards once changed): `calculatorapi/story_event_import.py`. The other events that give free cards (main story chapters, anniversary missions, fan events) come from `free_card_events.json` the same way: `calculatorapi/free_card_event_import.py` |
| `import_game_data` also adds each support gacha's SR and R rate-ups (`support_gachas.json`, both folders) to the site's banner with the same day and SSRs, as `auto` links the Timeline lists at once. It never removes a link or touches an SSR or an editor's choices, and reports the gachas it couldn't place: `calculatorapi/rate_up_import.py` |
| `import_game_data` also keeps the game's own banner list (`gachas.json`, Global only) in `GameGacha` and ties each normal banner to the site's: `calculatorapi/gacha_import.py`. Read its report for a banner matched by the day alone, or one whose cards differ |
| `import_game_data` also mirrors the hint books no event pays, from the monthly shops, the Training Pass, the weekly transfers and a few one-offs (`hint_book_stock.json`, both folders) into `HintBookStock`, removing a step neither file has any more: `calculatorapi/hint_book_import.py` |
| `import_game_data` also reads `support_events.json` in both snapshot folders, written by `scripts/convert_jp_support_events.py` from a JP server capture (the mdb has no clean table for support card event skills) |
| `write_schema_diagram` | Writes `docs/database-schema.dbml` from the models. Run it after any change to a model and commit the file with the migration; `tests/test_schema_diagram.py` fails until you do. A note the models can't carry goes in `calculatorapi/data/schema_notes.yaml`. Reads no database |
| `link_skill_images` | Points every Skill without an image at `skills/<icon_id>.png` in the Space, after `scripts/fetch_skill_icons.py --upload` put the files there. Runs on every deploy |
| `link_borderless_art --kind umas\|cards` | Points every Uma (six-digit ids, `umas_borderless/`) or SupportCard (five-digit ids, `support_cards_borderless/`) without a borderless image at the file whose name starts with its `game_id`, after `scripts/upload_borderless_umas.py <export.zip> --upload` or `scripts/upload_borderless_cards.py <the Data zips> --upload` put the files there. Never touches a hand pick; reports files with no row and rows with no file; `--dry-run` first. `--kind cards` runs on every deploy (a Space it can't list skips the link, never the deploy). `link_borderless_umas` is the older name for `--kind umas`. **`--kind layers`** sets `Uma.image_layer_base` and `image_layer_foreground` together from `umas_layered/base/` and `umas_layered/foreground/`, only for a full pair and only when both are empty, after `scripts/upload_layered_umas.py <the Characters export> --upload` (lossless WebP; the 392x420 foregrounds, and a small copy of each file); it then points every uma at her small copies, and runs on every deploy too. **`--kind trained`** sets `Uma.trained_icon` (Team Trials' horseshoe portrait) from `umas_trained/`, whose files keep the game's names, `trained_chr_icon_<character>_<dress>_<variant>.png` (or `.webp`; the `__<number>` the Drive export adds before the dot may stay), uploaded by hand from a teammate's Drive (no upload script). The dress is the outfit's race dress at her top star, read from the snapshots' `cards.json` (`race_dress_id`), never the card id; `_02` (gold) where there is one, else `_01` (silver), `_03` never. Only blanks are filled, so a silver link stays when a gold file arrives later; runs on every deploy too |
| `make_small_uma_art` | Makes the small copy (192 px wide, the foreground 209) of every layered uma picture in storage that has none (`umas_layered_small/`), then points the umas at them. Only ever adds files. New art doesn't need it: the upload script and both admins make the copy as they go. `--dry-run` first; the default storage is the production bucket even locally. `calculatorapi/small_uma_art.py` |
| `make_light_pictures` | Makes the two WebP copies (1280 and 480 px wide, `light_pictures/`) of every Champions Meeting, League of Heroes, campaign and scenario picture in storage that has none, then points the events at them. Only ever adds files. A new upload doesn't need it: both admins make the copies as they go. `--dry-run` first; the default storage is the production bucket even locally. `calculatorapi/light_pictures.py` |
| `set_picture_cache` | Lets browsers keep the pictures already in storage for a week, not an hour. Changes only that header, on files in the picture folders that have none. One file first (`--prefix event_kinds --limit 1`), and look at the address it prints: whether the CDN passes the header on has never been seen. `--dry-run`. Run it from a developer's machine; it needs no database |
| `merge_duplicate_support_cards` | The same merge for support cards (it subclasses the uma command): folds "Daiichi Ruby (Rerun)", which has no `game_id` and so can never be reached by the import, into the card with the same image id. `--dry-run` first |
| `merge_duplicate_umas` | Folds a `(Rerun)` copy of an uma into the original by image id, re-pointing every row that referenced it. Run before any migration that makes uma ids unique; `--dry-run` first |

**The course map's data** (notes/course-map-plan.md) is two scripts and two admin buttons,
never a deploy step:

- `scripts/build_course_bundle.py <Data-*.zip ...> --out <scratch>/course_bundle_jp.json`
  turns a teammate's Drive zips into the bundle an editor uploads on Race courses ("Import
  courses"). It reads the zips directly (the unzipped folders miss files), takes English
  racecourse names from the Global client's `master.mdb`, and prints what it cleaned up; run
  `--report-only` first. `--out` must be outside the workspace.
- `scripts/extract_master_snapshot.py --region jp` also writes `jp_snapshot/race_links.json`
  (each CM's and LoH's course), which "Link courses" reads. A JP snapshot refresh is what
  brings a new event's course.

**Refreshing the Global snapshot needs no game install.** The game's CDN serves the same
`master.mdb` the client downloads. `pip install -r requirements-dev.txt` (it carries `lz4`),
then, from `backend/`:

```bash
python scripts/cdn_masterdata.py scan 10008790 20       # which version numbers exist
python scripts/cdn_masterdata.py scan 10008900 200 --step 5   # 1,000 ahead, multiples of 5
python scripts/cdn_masterdata.py check 10008795         # one version's mdb size and hash
python scripts/extract_master_snapshot.py --cdn-version 10008795 --dry-run   # counts first
python scripts/extract_master_snapshot.py --cdn-version 10008795
python manage.py import_game_data --dry-run              # what the deploy would change
```

**Prefer the version the game is running.** Upcoming versions sit on the CDN days before
release (10008800 went up about a week before 2026-12-01). A staged snapshot is safe to
ship since 2026-11-28: its new skills read "Coming to global" until that version is marked
live in the admin, and outfits and cards already wait for their release dates. The CDN
can't say which version is live; whoever marks it decides. Writing `characters.json` also refreshes `calculatorapi/data/character_colours.json`,
which belongs in the same commit.

The global extract also writes `team_trials.json`, Team Trials' rule tables, and
`affinity.json`, the game's affinity tables. Nothing imports them: the API serves each file as
it is (`GET /team-trials/rules`, `GET /team-trials/affinity`), so a change to either is live on
the next deploy (`docs/data-model.md`, "Team Trials rules"). It writes `trainings.json` too, what
each training gives at levels 1 and 5; the levels between are checked in by hand, and a new scenario or a moved
number fails `test_trainings` until they are (`docs/data-model.md`, "What a training gives"). Both extracts write
`gacha_pools.json` the same way, which `GET /gacha-pools/<kind>/<banner id>` reads.

**The daily masterdata check does this by itself** (`.github/workflows/masterdata-check.yml`,
06:47 UTC at the earliest: GitHub starts this repo's scheduled runs hours late, so expect
it some time that day; `scripts/masterdata_check.py`). It reads the CDN (the versions it
knows, then every multiple of 5 for 1,000 numbers past the newest: Global's versions end in
0 or, rarely, 5), posts what it saw to
`/game-data/versions` (new versions and revisions go to #calc-ops), and when the version
marked **live** in the admin (Site content → Game data versions) differs from the committed
snapshot, opens a PR into `develop` on `data/global-masterdata-<version>-<hash8>`. Staged
versions are only reported. To move to a new version: once the game runs it, Mark live in
the admin, then wait for the next run or press "Run workflow" on the Actions tab. Review
the PR with `import_game_data --dry-run` on its branch; it ships with the next release.
**A version the check never reports** is further ahead than the scan looks, and nothing on
the CDN lists it: Actions → Masterdata check → Run workflow, and type its number in
"versions" (several with commas or spaces; `--also-check` by hand). The run records it like
any other, and later scans start above it, so name any earlier missed version in the same
box. A number that isn't on the CDN fails the run and records nothing. A
red run otherwise means the CDN refused the runner, a known version disappeared, or the API is
unreachable; the log's `::error::` line says which.

**JP rides along** (since 2026-12-01). JP's current build token comes from
`https://uma.moe/api/ver?region=jp` (a community site); the run walks the JP CDN to its
`master.mdb`, reports it to #calc-ops, and opens a JP snapshot PR (`data/jp-masterdata-...`)
with UmaTL's slice refreshed whenever the build differs from `jp_snapshot/meta.json`. No
Mark live for JP. Skill icons the game leaves blank are kept from the committed snapshot;
the PR names any new skill still without one, to fill from a teammate's
`skill_data_processed.csv` (`--skill-icons`) before merging. If uma.moe or the JP CDN fails,
Global's part still runs and the run ends red with `::error::JP skipped`. By hand:
`python scripts/cdn_masterdata.py jp-check`.
If UmaTL is down when a JP PR opens, the PR says its slice was not refreshed.

**The same workflow keeps two translation files fresh** (since 2026-12-27; a second job,
`scripts/translations_check.py`, so neither job can stop the other). It downloads UmaTL's
text and GameTora's skill names, compares them with `scripts/data/umatl/` and
`scripts/data/gametora/` by content (a new commit or fetch date alone is no change), and
opens one PR into `develop` from the fixed branch `data/translations`, with counts and ids
of what is new, changed or gone upstream. Never the text: UmaTL's terms keep it away from AI
features, so read it in the PR's file diff, and don't paste it into one. While that PR waits:

- Same content the next day: nothing happens. Content moved on: the branch is rebuilt on the
  current `develop` and the same PR's text is updated. Nothing differs any more: it is closed.
- Commit to the branch yourself and the check leaves it alone from then on (a `::warning::`
  in the log says when it has gone out of date).
- Close it unmerged and leave the branch: it isn't opened again until the content moves.
- While a JP snapshot PR is open, UmaTL waits for it, because that PR carries the slice.

An entry UmaTL drops is kept and called out in the PR (`docs/data-model.md`, "The JP snapshot
and the UmaTL slice"). A source that can't be read, or answers with less than half of what we
hold, ends the run red with `::error::UmaTL skipped` or `::error::GameTora skipped`; the other
one still goes through. By hand: `python scripts/translations_check.py --report-only`, with
`GH_TOKEN="$(gh auth token)"` in front if GitHub answers 429 (anonymous calls are limited per
address).

Five more are one-off data repairs, kept for the record: `classify_banner_categories`,
`backfill_race_prep_supports`, `fix_support_card_variants`, `repair_launch_banner` and
`convert_deck_limit_breaks` (the sheet-era diamond notes into `PvpDeckSlot.limit_break`,
one revision per guide; `--dry-run` first, run on prod on the owner's go).

## Deployment

App Platform builds on every push to `master`: `pip install -r requirements.txt` and
`collectstatic`, then on start, in this order: `migrate`, `create_content_editor_group`,
`sync_changelog`, `import_game_data --no-input`, `link_skill_images`, `link_borderless_art` for
`cards`, `layers` and `trained`, `link_event_art`, `prune_visitor_hashes`, `snapshot_analytics`
and gunicorn. The same push rebuilds the Discord bot worker from `bot/`. `develop` is where
work integrates; `master` only moves by merging it.

[`.do/app.yaml`](../.do/app.yaml) is a reference copy of the app spec with its secrets blanked.
Change the live spec with `doctl apps spec get` and `doctl apps update` rather than by applying
this file, which would overwrite every secret with an empty string.

## Configuration

[`.env.example`](../.env.example) documents every variable. The ones that matter most:

| Variable | |
|---|---|
| `DJANGO_SECRET_KEY` | Required in production |
| `DATABASE_URL` | PostgreSQL connection string; SQLite when unset |
| `FRONTEND_URL` | The OAuth redirect URI is derived from it and must match each provider console exactly |
| `GOOGLE_OAUTH_*`, `DISCORD_OAUTH_*`, `PATREON_OAUTH_*` | The sign-in apps |
| `PATREON_CLIENT_*`, `PATREON_SYNC_SECRET` | The creator app and the shared secret behind the supporters sync |
| `GAME_DATA_SYNC_SECRET` | The shared secret behind the daily masterdata check; blank turns its route off |
| `ADMIN_REQUIRE_OTP`, `SITE_ADMIN_ENABLED` | Off switches: `False` drops the admin's second factor, or turns Admin mode off. Both on when unset |
| `DISCORD_*`, `BOT_API_SECRET` | The Discord bot's token, its channels and the worker's key. Blank: nothing is posted |
| `DO_SPACES_*` | Media storage |
| `API_PUBLIC_PREFIX` | The path the API is served under (`/api` in production), so the docs page's "Try it out" calls the API |
| `RATE_LIMIT_ACCOUNT_MODE`, `RATE_LIMIT_ADDRESS_MODE` | The per-visitor request limit (`calculatorapi/rate_limit.py`): `enforce`, `observe` (log only) or `off`. Defaults `enforce` and `observe`; anything else fails the boot. The limits themselves are not environment variables: `RATE_LIMIT_ACCOUNT_WINDOWS` and `RATE_LIMIT_ADDRESS_WINDOWS` in `settings.py`, one line per kind |
| `PARTNER_LOOKUP_ENABLED` | Partner ID lookups (`partner_lookup/`). Only `True` turns them on. **Never on a developer's machine**: the game allows one login per account, so a second one breaks the live site's. Off, the routes answer `available: false` and `503`, and the site hides the box |
| `PARTNER_LOOKUP_STEAM_REFRESH_TOKEN`, `PARTNER_LOOKUP_ACCOUNT` | The two logins of the site's own game account (`partner_lookup/account.py`). Either one blank or wrong: lookups stay off, the log says which, and Oguri Bot posts it in `#calc-ops`. The token runs out; the bot warns 30 days before |
| `RATE_LIMIT_BUILD_KEY` | Requests with a matching `X-Build-Key` skip the limit: the web build's prerender, which fetches every Encyclopedia page. Same value as the static site's `PRERENDER_API_KEY` |
