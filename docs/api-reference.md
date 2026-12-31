# API Reference

All endpoints are relative to the API base URL (e.g. `http://localhost:8000` in development).

A generated OpenAPI schema is served at `/schema`, with Swagger UI over it at `/docs`
([live](https://umacaratcalculator.com/api/docs)). This file stays the fuller reference: the
generator can't infer the bodies of the function-based views, which build their requests and
responses by hand.

Token authentication is required for all protected endpoints. Include the token in every request header:

```
Authorization: Token <token>
```

The read-only reference endpoints ("Reference Data" below) and `GET /calculator-data` are public. Note that a request carrying an *invalid* token still returns `401` even on public endpoints — DRF authenticates the token before checking permissions. Clients should drop a rejected token and retry without one.

**Any route may answer `429`** with `{"detail": "Too many requests. Try again in a few minutes."}`
and a `Retry-After` header (seconds). That's the per-visitor request limit
(`calculatorapi/rate_limit.py`): more than 180 requests in a minute, or 1,200 in ten minutes,
from one account blocks it for ten minutes. An address has its own, higher numbers (300 in a
minute, 1,200 in ten: many people can share one), and only logs what it would refuse until
`RATE_LIMIT_ADDRESS_MODE` is `enforce` (notes/rate-limit-plan.md, in the private notes repo).
The numbers are `RATE_LIMIT_ACCOUNT_WINDOWS` and `RATE_LIMIT_ADDRESS_WINDOWS` in `settings.py`.
It runs before authentication, so a refused request never reaches the view. The routes with their own, lower limits (the share
links, the gallery, account linking) are listed with them below.

Not part of the public API: `/admin/analytics/` is a staff-only aggregate analytics page served inside the Django admin (session auth, not token auth) — see [analytics.md](analytics.md). `/admin/image-library/` is likewise staff-only — it lists the media bucket as JSON for the admin's image picker (`?prefix=umas/`, `?refresh=1`), and only accepts folders that back an actual `ImageField`.

---

## Authentication

Ordinary accounts are created and authenticated **only** through Google, Discord or Patreon (OAuth2 authorization code flow). There is no registration endpoint and no password login (staff sign in at `/admin`, behind a second factor; the API has no route that takes a password). A social account stores nothing but the provider's opaque subject id and a generated `user_xxxxxx` handle — no email, name, or password. See `calculatorapi/oauth.py` and `calculatorapi/views/social_auth.py`.

### `GET /auth/<provider>/start`

Public. `<provider>` is `google`, `discord` or `patreon`. Returns the provider consent URL to redirect the browser to, plus the signed `state` the caller must echo back.

**Query parameters**

| Name | Required | Meaning |
|---|---|---|
| `redirect_uri` | no | Where the provider should return the browser. Omitted → `settings.OAUTH_REDIRECT_URI`. Supplied → must appear verbatim in `settings.OAUTH_ALLOWED_REDIRECT_URIS`, else `400`. The value is sealed into the signed `state` and reused for the token exchange. → `auth-and-privacy.md` |

**Response `200`**
```json
{ "authorize_url": "https://accounts.google.com/o/oauth2/v2/auth?...", "state": "string" }
```

**Response `400`** — `redirect_uri` was supplied but is not allowlisted for this deployment. The rejected value is not echoed back.
**Response `404`** — unknown provider.
**Response `503`** — the provider's client id/secret is not configured on the server.

The `state` is signed with `django.core.signing` (salt `calculatorapi.social-auth-state`) and carries the provider name plus a nonce. It expires after `OAUTH_STATE_MAX_AGE_SECONDS` (default 600). The client should also keep its own copy and compare on return — that browser binding is what defeats login CSRF.

---

### `POST /auth/social`

Public. Redeems the one-time authorization code and returns an API token. The code is exchanged server-to-server; the client secret never leaves the backend.

**Request body**
```json
{ "provider": "google", "code": "string", "state": "string" }
```

**Response `201`** — first sign-in for this provider account (a new user was created).
**Response `200`** — returning user.
```json
{ "token": "string" }
```

**Response `400`** — one generic body for every failure (bad/expired/mismatched state, missing code, expired or replayed code, provider error). The specific reason is deliberately not disclosed.
```json
{ "error": "Could not complete sign in. Please try again." }
```

**Response `404`** — unknown provider.

The token exchange repeats the redirect URI the login started with, read back from the signed `state`: `settings.OAUTH_REDIRECT_URI` (`<FRONTEND_URL>/auth/callback`), or the allowlisted one given to `start`. It must match the value registered in the provider console exactly.

---

### `POST /logout`

Protected. Deletes the user's current auth token.

**Response `200`**
```json
{ "message": "Successfully logged out" }
```

### `GET /account`

Protected. Who the caller is, and what they are entitled to. `401` for anonymous
callers — which is what lets the SPA treat it as the source of truth: a revoked
token gets a 401 here, so the client learns the string it holds has stopped
meaning anything instead of rendering a signed-in shell around nothing.

**Response `200`**
```json
{
  "username": "user_a3f9c1",
  "display_name": "Rhondal",
  "show_supporter_badge": true,
  "show_name_on_supporters": true,
  "avatar_url": "https://…/media/umas/special-week.png",
  "avatar_layers": null,
  "avatar_layers_small": null,
  "oshis": [
    { "position": 0, "id": 42, "name": "Special Week", "image": "https://…/media/umas/special-week.png", "layers": null, "layers_small": null }
  ],
  "oshi_slots": 3,
  "oshi_uma_ids": [42, 57],
  "oshi_variants": true,
  "limits": { "note_length": 2000, "pvp_note_length": 2000, "comment_length": 1000, "plans": 10,
              "library_plans": 8, "posted_plans": 16, "saved_posts": 500 },
  "highest_limits": { "note_length": 2000, "plans": 60, "…": "the same keys" },
  "ad_free": true,
  "early_access": true,
  "content_creator": false,
  "channel": null,
  "guide_editor": false,
  "site_admin": { "on": false, "sections": [], "pages": [], "unlock": "none" },
  "unread_notifications": 0,
  "notifications_off": [],
  "linked_providers": [
    { "provider": "google", "linked_at": "2026-07-02" },
    { "provider": "patreon", "linked_at": "2026-09-08" }
  ],
  "supporter": { "is_supporter": true, "tier": "Junior Class", "benefits": ["ad_free", "longer_comments", "longer_notes", "more_plans", "more_saved_posts", "oshi"] }
}
```

- `linked_providers` is empty for staff, who sign in with a password and hold no
  `SocialAccount` rows. That is a correct answer, not an error.
- **`display_name`** is the name the person chose on their account page, or `""`
  when they have not (the client shows the handle instead). Set through
  `PATCH /account` below. Public in two places: beside the person's gallery posts and
  comments, and on `/supporters` while their Patreon is linked and
  `show_name_on_supporters` is on. **Unique**, ignoring case.
- **`show_name_on_supporters`** (default `true`): whether `/supporters` names them by
  `display_name`. Settable through `PATCH /account`.
- **`oshis`** is the ordered list of favourite umas the person picked
  (`position` is 0-based; `image` is the storage URL, or `""` if an editor has
  since cleared the picture). The UI calls them "your favorite uma musume";
  the wire keeps the name it shipped with. **Every stored row is listed,
  covered by the current tier or not**, so a page can grey out what a lapse or
  downgrade stopped covering. Empty until they pick one. Set through `PATCH`;
  the catalogue to pick from is `GET /umas`.
- **`oshi_slots`** is how many favourites the account covers: **1 for any
  signed-in account**, 3 / 5 / 7 by Patreon tier (the free slot plus 2, 4 or
  6), 7 for staff and content creators. A count the server has already resolved from
  `benefits.OSHI_SLOT_LADDER`, not a tier order — a client should draw that
  many tiles and do no arithmetic. Top-level rather than inside `supporter`
  because a free account has a count too.
- **`oshi_uma_ids`** is every uma the rainbow favourite frame goes on: each
  COVERED pick (the first `oshi_slots`) and every other outfit of its character
  (`Uma.outfit_ids`, by `game_id // 100`), sorted. A favourite Special Week gives
  Special Week (Summer) too. Resolved here because only the server knows which
  outfits share a character; a client tests membership and nothing else. `oshis`
  stays the exact picks (the picker and the account page read it).
- **`oshi_variants`** is whether a costume variant (`is_variant` on `GET /umas`)
  may be *added*: `true` for a supporter on any paid tier, a content creator and staff. The
  picker locks those tiles on `false`; the rule itself is in the `PATCH` check.
- **`limits`** are the limits a pledge raises, already resolved (`benefits.LIMITS`):
  `note_length` (characters in a planner note), `pvp_note_length` (in a note on a PvP team or a
  veteran), `comment_length`, `plans`, `library_plans`, `posted_plans` (posted at any level) and
  `saved_posts`. The numbers per tier are in `data-model.md` ("The raised limits"); a content
  creator and staff have the highest. A guest has the free numbers. A client reads the number and
  does no arithmetic, and treats a missing key as the free limit. **`highest_limits`** is the most
  anyone gets of each, so a client knows when there is no more to get.
- **A limit only ever refuses what is new or longer.** After a pledge ends, everything over the
  free numbers stays listed, open and editable; a long text can be kept or shortened.
- **`ad_free`** is whether the ad script should show this account no ads:
  `true` for a supporter on any paid tier (the `ad_free` benefit key), a content
  creator and staff (`benefits.ad_free_for`). The client adds the `ad-free-member` body
  class on `true`, which Raptive's ad layout is configured to honour
  (`notes/raptive-install-plan.md`); the API serves the same content either way.
- **`early_access`** is whether features that open to supporters first are open
  to this account: `true` for a supporter on any paid tier, a content creator, staff, and an
  account the owner granted it in the admin (`CustomUser.early_access`, which
  opens nothing else a supporter gets) (`benefits.early_access_for`). It says
  WHO; each PvP guide says WHAT is still early (`PvpGuide.visibility`, sent per event as
  `guide_visibility`, since 2026-11-02). A Supporters guide and its
  comments are refused on the server to an account without it (`guide_access.can_read`);
  `/team-trials/*` refuses the same way for a player's own data, and `/rankings/*` sends
  everyone else a shortened list. My team, CM Runs and the Gallery are not held back for early
  access on any event, since 2026-12-03 (CM Runs still needs an account).
- **`content_creator`** is whether staff marked this account a content creator
  (`CustomUser.content_creator`). It is for drawing the label on the person's own Account
  page; what it opens is already resolved in the four fields above. `supporter` describes the
  pledge alone and is unaffected. Not settable through `PATCH`.
- **`channel`** is a content creator's own link, `{ "platform": "youtube", "label": "@SomeName",
  "url": "https://www.youtube.com/@SomeName" }`, or `null`. `platform` is `youtube` or `twitch`;
  `label` is `""` for a YouTube address that carries only a channel id. The same shape is on
  their profile card and nowhere else (`public_identity.channel_for`). Set through `PATCH` as
  `channel_url`.
- **`guide_editor`** is whether the PvP page offers this account the guide
  editor: `true` for a staff account and nobody else (`pvp_guide_editing.can_edit`;
  the content-editor permission alone does not count). The client draws the Edit
  tab on it; every write under "PvP guide editor" is checked again server side.
- **`site_admin`** is Admin mode (staff editing the site from the site,
  `notes/admin-mode-plan.md`), the same shape for every account. **`on`** is whether
  to offer the "Admin mode" switch: an active staff account, while
  `SITE_ADMIN_ENABLED` is on (`site_admin/access.is_site_admin`). **`sections`** are
  the keys of the Admin panel pages this account may open, in order (`today`,
  `content`, `site`, `people`, `history`; `site_admin/registry.py`): a page opens when
  the account's own Django admin permissions let it view one table on it. `people` is
  tier B and opens for nobody until the authenticator unlock exists. **`pages`** is the same
  answer in the panel's newer page list ("Admin mode" below). **`unlock`** is
  that unlock's state, `"none"` until then. Every Admin mode route checks again server
  side through `site_admin/access.can`.
- **`avatar_url`** (top level) is the picture to show in the navbar: the first
  oshi's `image` **while `oshi_slots >= 1`** (skipping any whose picture was
  cleared), else **`null`** — null rather than `""`, so a client draws its
  default instead of loading an empty `src`. `null` until they pick one. No
  provider picture is ever held or served.
  → [auth-and-privacy.md](auth-and-privacy.md)
- **`subject_id` is never serialized, for any provider.** The serializer's
  explicit field list is the only thing keeping it off the wire — the same role
  `PatreonSupporterSerializer`'s list plays for the supporter email.
- `supporter` is **derived on every request** from the linked `PatreonSupporter`
  row — `linked_user` set, `is_active`, and a tier — never read from a flag on
  the account. → `calculatorapi/benefits.py`
- With no entitlement the block is `{"is_supporter": false}` and **nothing
  else**. No null tier, no empty benefits array: either would let a client read
  the absence of a tier as a tier, or "we checked and they have none" as "we
  have not checked".
- `benefits` is a list of capability KEYS, not tier arithmetic. Whether
  `ad_free` needs any paid tier or a specific one is decided server-side in
  `benefits.BENEFITS`; a client comparing tier orders would be a second
  implementation of the paywall, free to disagree with the real one. There is
  deliberately no tier `order` in the response. The keys today: `ad_free` and
  `oshi` (any paid tier), and `supporter_list_picture` (the top tier, Champion
  Class: their picture shows beside their name on `/supporters`).
- Nothing identifying the *supporter row* is here even for a supporter — no
  display name, no admin email, no `patreon_user_id`, no row id.

Deliberately its own route rather than a key on `/calculator-data`: that payload
is not fetched on the home page, the FAQ or the changelog, and everything in it
but the user-scoped keys is served from a shared process-wide cache, which
entitlement must never be answerable from.

---

### `PATCH /account`

Protected. Changes the preferences an account has. Partial: send any of the seven
fields below. **Responds `200` with the same body as `GET /account`**, already
reflecting the write.

**Request** — any subset of:
```json
{ "display_name": "Rhondal", "oshis": [42, 7, 113], "show_supporter_badge": false }
```

- **`notifications_off`**: the bell's kinds switched off, a list of keys from
  `notifications.KINDS` (`comments`, `changelog`, `banner_confirmed`, `banner_started`,
  `banner_ending`, `pvp_registration`, `pvp_guide`, `new_video`). `400` for an unknown key; stored once
  each, in that order. `GET /account` answers with it and with `unread_notifications`.
- **`show_supporter_badge`**, **`show_name_on_supporters`**: booleans. The first shows their tier
  and look beside their gallery posts and comments, the second names them on `/supporters`.

- **`display_name`** — stripped of surrounding whitespace, at most 32
  characters, `""` to clear. `400` for a name containing control or invisible
  characters (zero-width spaces, bidi overrides and the like); the zero-width
  joiner is allowed so multi-person emoji work. **Unique, ignoring case**: `400`
  with `"That name is taken."` if another account goes by it or has it as their
  handle. Re-saving your own name is fine; blank never collides. Also `400`: a name with a
  blocked term, and `""` while the account has a gallery post up (`"Take your gallery posts
  down first."`).
- **`oshis`** — the **whole ordered list** of uma ids, replacing what was
  stored; the first becomes the picture. `[]` clears them. `400` for an unknown
  id, a uma with no image, a repeated id, or a list longer than seven.
  **Pickable:** an id being *added* must be one `GET /umas` offers
  (`Uma.pickable()`: pictured, and no placeholder); `400` "That
  one can't be picked." otherwise. A costume variant (`is_variant`) may be
  added only while `oshi_variants` is true: `400` "Costume variants are a
  Patreon supporter perk." A held id that a rule would now refuse may still be
  kept or reordered. **Entitlement:** a list longer than `oshi_slots` is
  `400` *unless every id in it is already stored* — so a supporter whose tier
  dropped may still reorder, trim or keep what they hold, and a lapsed one may
  clear the list, but nobody can *add* past their count. Messages:
  "Free accounts get one favorite. Patreon supporters get more." /
  "Your tier covers 3 favorites."
- **`channel_url`** — a content creator's YouTube or Twitch channel as pasted, `""` to remove it.
  What is stored is an address rebuilt from the name in it (`channel_links.clean`), read back as
  `channel`. `400` `"Use your YouTube or Twitch channel link, like youtube.com/@name or
  twitch.tv/name."` for anything else, and for a name with a blocked term the display name's
  message. From an account that isn't a content creator only `""` is accepted: `400` `"Only
  content creators can add a channel."`
- **The field list is the whitelist.** Any other key in the body — `username`,
  `is_staff`, a calculator stat — is ignored, not applied. Calculator stats
  have their own route (`PATCH /calculator-data`).
- Errors come back in DRF's per-field shape, `{"display_name": ["…"]}`, unlike
  the `{"error": "…"}` of the other account routes: this one backs a form.
- `401` anonymous. Staff may set all of them like anyone else.

---

### `DELETE /account`

Protected. Removes the caller's account. **`204`**, no body.

- **Gone, by cascade:** the account row, its API token (the request's own token
  stops working immediately), its `SocialAccount` rows, its oshis, its plans with
  every planned banner, purchase and step-up selection, and its teams, runs, veterans,
  roster and Team Trials data. Signing in again with the same provider creates a fresh, empty
  account.
- **Gone first, by `gallery.erase_users`:** their gallery posts, votes, saves and
  comments, their community guides' working copies, and what the bell told them. A comment
  others replied to stays as "[deleted]", with no text and no author; reports they made stay
  with the reporter cleared.
- **Kept, with the pointer to the account cleared:** their `PatreonSupporter`
  row (`linked_user` → null — the same treatment as an unlink, a lapse or a
  purge; that table is not ours to delete from).
- `403` for staff — their accounts are managed in the admin. `401` anonymous.
- No confirmation body. The account page makes the person type a phrase first;
  the request carries the token of the very account it deletes, and there is no
  recovery afterwards (no email is held to send a reset to, by design).

---

### `GET /account/link/<provider>/start`

Protected, throttled to **20/hour per user**. Returns a consent URL for attaching
`provider` to the account already signed in.

**Response `200`** — same shape as `/auth/<provider>/start`:
```json
{ "authorize_url": "https://www.patreon.com/oauth2/authorize?...", "state": "..." }
```

`404` unknown provider · `400` unlisted `redirect_uri` · `401` anonymous ·
`503` provider credentials not configured.

The `state` is signed with salt `calculatorapi.account-link-state` — **not** the
sign-in salt — and carries the id of the user it was minted for.

### `POST /account/link/<provider>/complete`

Protected, on the same 20/hour budget as `start`. Redeems the one-time code and attaches the
identity. Linking Patreon also looks for the person's pledge straight away, running the
supporters sync once if the table doesn't know them, so a new supporter has their perks now.

**Request** `{ "code": "...", "state": "..." }`

**Response `201`** (linked) or **`200`** (already linked — completing twice is not
an error):
```json
{ "provider": "patreon", "linked_at": "2026-09-08" }
```

- `409` — that identity belongs to a different account, **or** this account
  already has a login for that provider. Never reassigns; see
  [auth-and-privacy.md](auth-and-privacy.md).
- `400` — bad or expired state, a state minted for another user, a **sign-in**
  state, or a failed exchange. One generic message for all of them.
- **This endpoint never creates a `CustomUser`.** That invariant is what separates
  it from `POST /auth/social`.

### `DELETE /account/link/<provider>`

Protected. Detaches the provider. **`204`** on success.

- `404` — not linked to this account (including when it is linked to someone else).
- `400` — it is the account's **last** sign-in method and the account has no usable
  password. An ordinary account has neither a password nor an email to reset
  through, so this would be an unrecoverable lockout. Staff are exempt.

---

## Core Calculator

### `GET /calculator-data`

Public. Returns a single aggregated payload containing all reference data and user-specific state. The frontend calls this once on mount.

For anonymous requests, all reference keys are populated as usual but the user-scoped keys are empty: `user_stats_data` and `active_plan_id` are `null`, and `user_plans` / `user_planned_banner_data` / `user_planned_purchase_data` / `user_campaign_note_data` / `user_step_up_selection_data` / `user_legend_race_mark_data` are `[]`, and `user_star_piece_data` is `{ "version": 0, "rows": [] }`. The frontend uses the `null` stats to detect guest mode and seed local defaults.

**`user_planned_banner_data` is the ACTIVE plan's rows.** `user_plans` lists every plan the
account holds (`Plan` shape below) and `active_plan_id` says which one the rows belong to.
Stats and purchases are the active plan's stats block's (the account's own, or its income
profile's); step-up selections belong to the account and are the same whichever plan is
open. A signed-in account with no plan yet is given its "Main plan" by this request.
To read another plan's rows without refetching the catalogue, use `GET /plans/<id>`.

**Everything except the six user-scoped keys is cached server-side.** The reference half is
built once, kept as rendered JSON, and reused until a content write drops it — so a cache hit
runs no catalogue queries for either a guest or a signed-in user. The user-scoped keys are
always read fresh per request and never enter the cache. Invalidation hangs off
`post_save`/`post_delete`/`m2m_changed`, so it does **not** catch `bulk_create()`,
`bulk_update()`, `queryset.update()` or raw SQL; a writer using those should call
`public_payload_cache.invalidate()` itself. Full reasoning, and the single-process deployment
assumption it rests on, in `calculatorapi/public_payload_cache.py`.

**A guest's response is the cached bytes as they are, gzipped.** The cache holds the
rendered JSON compressed once at store time, and a guest whose `Accept-Encoding` lists
`gzip` (every browser, and Cloudflare in front of the ingress) gets exactly those bytes
with `Content-Encoding: gzip`; anyone else gets them decompressed. Both carry
`Vary: Accept-Encoding, Authorization, Accept, origin`. The JSON is identical either way. **A signed-in
response is gzipped the same way**, but is never the shared bytes: the cache also keeps the
catalogue without the six user keys as an open-ended compressed stream, and each signed-in
request compresses only its own six keys and stitches them onto the end, one valid gzip
file whose JSON carries every key once (`public_payload_cache.signed_in_gzip`, "STITCHING"
in that module).

**A browser that already holds the answer gets a `304` with no body** (since 2026-12-30;
`calculatorapi/not_changed.py`, which `GET /pvp-catalogue` uses too). Every answer carries a weak
`ETag`, a digest of its JSON (a signed-in one's own keys included), and `Cache-Control: private,
no-cache`: only that browser may keep it, and it asks again before every use. So nothing in the
answer may change by itself, such as the time it was made: that would cost every visit the download.

**`?timeline=refs` is the smaller shape, and what the site asks for.** By default each
`banner_timeline_data` row nests its uma and support banners, which are also in `banner_uma_data`
and `banner_support_data`: a fifth of the download, twice. With the parameter a row has, in place of
`banner_umas` and `banner_supports`:

```json
"banner_uma_refs":     [{ "id": 5, "umas": [12, 9], "recommendations": { "12": "string" } }],
"banner_support_refs": [{ "id": 7, "recommendations": { "31": "string" } }]
```

`umas` is their order on the Timeline; `recommendations` is by card id, and holds only the ones
written (SR and R rate-ups included). Everything else is the same. The frontend joins them back
(`utils/timelineBanners.ts`), so a field added to a banner's own serializer reaches the Timeline by
itself, while one added ONLY to the Timeline's nested copy must go in `public_payload_cache.banner_refs`.
Any other value, or none, gets the nested shape: tabs opened before the parameter read that one.

**Response `200`**
```json
{
  "club_rank_data":              [ ClubRank ],
  "team_trials_rank_data":       [ TeamTrialsRank ],
  "champions_meeting_rank_data": [ ChampionsMeetingRank ],
  "league_of_heroes_rank_data":  [ LeagueOfHeroesRank ],
  "banner_uma_data":             [ BannerUma ],
  "banner_support_data":         [ BannerSupport ],
  "banner_step_up_data":         [ BannerStepUp ],
  "banner_step_up_hidden_data":  [ BannerStepUp ],
  "user_plans":                  [ Plan ],
  "active_plan_id":              12,
  "user_planned_banner_data":    [ UserPlannedBanner ],
  "champions_meeting_data":      [ ChampionsMeeting ],
  "league_of_heroes_event_data": [ LeagueOfHeroes ],
  "user_stats_data":             UserStats,
  "banner_timeline_data":        [ BannerTimeline ],
  "anniversary_event_data":      [ AnniversaryEvent ],
  "scenario_data":               [ Scenario ],
  "daily_legend_race_data":      [ DailyLegendRaceRelease ],
  "legend_race_event_data":      [ LegendRaceEvent ],
  "story_event_data":            [ StoryEvent ],
  "optional_story_event_data":   [ StoryEvent ],
  "character_nicknames":         { "1007": ["Golshi"] },
  "user_planned_purchase_data":  [ UserPlannedPurchase ],
  "user_campaign_note_data":     [ UserCampaignNote ],
  "user_step_up_selection_data": [ UserStepUpSelection ],
  "user_legend_race_mark_data":  [ 1042, 1088 ],
  "user_star_piece_data":        StarPieces,
  "income_ledger":               [ IncomeLedgerRow ],
  "career_periods":              [ CareerPeriod ],
  "calculation_constants":       CalculationConstants,
  "hint_book_stock_data":        [ HintBookStock ]
}
```

`user_stats_data` is the **active plan's** stats: the account's own, or, when that plan has `separate_income` on, its income profile's. Same shape either way (`Plan.income_profile_id` says which). `user_planned_purchase_data` follows the same rule: the purchases of that same stats block. So does `user_campaign_note_data`. Step-up selections, Legend Race marks and Star Pieces are the account's whichever plan is open.

`user_planned_banner_data`, `banner_uma_data`, `banner_support_data`, `champions_meeting_data`, `league_of_heroes_event_data`, `anniversary_event_data`, `scenario_data`, `daily_legend_race_data`, `legend_race_event_data`, `story_event_data`, `optional_story_event_data`, `banner_step_up_data`, `banner_timeline_data` and `user_planned_purchase_data` are all ordered by each row's **resolved** (confirmed-or-predicted) global start date, sorted server-side in Python since predicted dates aren't a DB column.

`banner_step_up_hidden_data` is the paid banners an editor switched off (`is_shown`), apart
from the ones to choose from. Nothing offers them. They are there so a guest's row, a shared
plan or a posted one, which hold ids, can still name a banner hidden after it was planned.

`character_nicknames` maps a character id to the names players call her by. Search matches
them; nothing displays them.

---

### `PATCH /calculator-data`

Protected. Upserts the user's planned banners, planned purchases, campaign notes and step-up
card selections, and updates their stats, in one request. `user_stats_data` is written to the
named plan's stats block: the account's own, or the plan's income profile (the body names
the plan beside the stats, so the two cannot disagree).

**`plan_id` names the plan the banner rows belong to, and a client that knows about plans
must always send it.** The reconcile deletes every row the body does not name, and
auto-save fires five seconds after the last edit, so "whichever plan is active when the save
arrives" would be a data-loss bug:

| Time | What happens |
|---|---|
| 12:00:00 | the user edits a row in plan A; the auto-save timer starts |
| 12:00:03 | they switch to plan B |
| 12:00:05 | the timer fires with A's rows |

Written to "the active plan", A's rows would land in B and B's own rows would be deleted.
With `plan_id: A` in the body they land in A and B is untouched. A `plan_id` that is not
the caller's (or not a number) is a `404` and writes nothing. A row `id` belonging to a
*different* plan of the same user is also `404`: one body reconciles one plan.

An **absent** `plan_id` means the active plan. That exists only for a tab left open across
the deploy that introduced plans, whose bundle has never heard of them.

`plan_id` scopes `user_planned_banner_data` to the plan, and `user_planned_purchase_data`
and `user_campaign_note_data` to the stats block that plan reads (the account's own, or its income profile's;
`plans.purchase_scope`). Selections are the account's and reconcile against all of the
user's rows. A row's own `plan` / `income_profile` field is read-only; only the top-level
`plan_id` decides where a row lands.

**Upsert semantics** — identical for `user_planned_banner_data`, `user_planned_purchase_data`
and `user_step_up_selection_data`:
- Key absent from the body → that collection is left completely alone
- Key present as `[]` → every row in that collection is deleted
- Row with `id` → update that row (`404` if the id isn't this user's, or for a banner or
  purchase row, isn't in the scope `plan_id` names)
- Row without `id` → create new row
- Any row in the database not present in the payload → deleted

> **`user_step_up_selection_data` must be sent WITHOUT row ids.** It is the only
> collection carrying a UNIQUE constraint, and the id-carrying form updates rows one at
> a time — so moving a card from slot 3 to slot 4 transiently duplicates slot 4 and trips
> `unique_step_up_selection_slot`. Id-less rows make the reconcile a
> delete-all-then-create, which cannot collide. A selection's content is its identity, so
> there is nothing to preserve across the replace.
>
> Send `later_pick` on every row, `null` included. A row without the key (a tab loaded
> before the column existed) keeps what is stored for that card.

**`user_campaign_note_data` is matched by campaign, not by row id.** Send the whole list as
`{ "anniversary_event", "note" }` rows:
- Key absent (or `null`) → the notes are left alone, which is how an older client saves
- A campaign left out, or sent with a blank `note` → its note is deleted; `[]` deletes all
- A `note` is trimmed, and its length is limited as a banner row's is ("How long a note may be" below)
- The same campaign twice, or a note on a campaign that does not exist, is a `400`
- An `id` on a row is ignored

**`user_legend_race_mark_data` is a plain list of uma ids**, the whole list each time (`[1042, 1088]`):
- Key absent (or `null`) → the marks are left alone; an id left out → its mark is taken off; `[]` takes off all
- An id no uma has is dropped, never refused: an uma merged while a tab is open must not cost that tab its saves
- Anything but a list of ids is a `400`

The whole request is one transaction: if any section fails validation, **nothing** is
written, including sections already applied earlier in the same request. This relies on
`transaction.set_rollback(True)` — returning a `Response` from inside an atomic block
exits it normally, so Django would otherwise commit the accepted half.

**Request body** (all keys are optional)
```json
{
  "plan_id": 12,
  "user_stats_data": {
    "current_carat":          0,
    "current_paid_carat":     0,
    "uma_ticket":             0,
    "support_ticket":         0,
    "uma_selector_ticket":    0,
    "support_selector_ticket": 0,
    "balances_at":            "2026-12-07T23:59:59Z",
    "daily_carat":            false,
    "training_pass":          false,
    "misc_earnings":          true,
    "custom_misc_earnings_monthly": null,
    "monthly_shop_tickets":   true,
    "shop_uma_tickets_bought": null,
    "shop_support_tickets_bought": null,
    "spend_tickets_on_banners": true,
    "discounted_paid_pulls":  true,
    "full_price_paid_pulls":  true,
    "daily_pulls_other_uma_banners": false,
    "daily_pulls_other_support_banners": false,
    "include_purchases_in_projection": false,
    "webstore_bonus":         false,
    "careers_enabled":        false,
    "careers_per_day":        0,
    "races_per_career":       0,
    "rerolls_per_day":        0,
    "reroll_pack":            false,
    "sr_shards":              0,
    "sr_crystals":            0,
    "ssr_shards":             0,
    "ssr_crystals":           0,
    "hint_books":             40,
    "hint_textbooks":         20,
    "rare_hint_books":        35,
    "rare_hint_textbooks":    10,
    "monthly_shop_books":     true,
    "rainbow_cleat_books":    false,
    "gold_cleat_books":       false,
    "silver_cleat_books":     false,
    "club_point_books":       false,
    "club_rank":              1,
    "team_trials_rank":       1,
    "champions_meeting_rank": 1,
    "league_of_heroes_rank":  1,
    "skipped_race_events":    { "champions_meeting": [14] }
  },
  "user_planned_banner_data": [
    { "id": 5, "number_of_pulls": 20, "reserved_copies": 0, "banner_uma": 3, "banner_support": null },
    { "number_of_pulls": 10, "reserved_copies": 2, "banner_uma": null, "banner_support": 7 }
  ],
  "user_planned_purchase_data": [
    { "id": 2, "product": 14, "quantity": 3, "target_uma": null, "target_support": null },
    { "product": 17, "quantity": 1, "target_uma": 88, "target_support": null }
  ],
  "user_campaign_note_data": [
    { "anniversary_event": 4, "note": "Uma selector here, skip the packs" }
  ],
  "user_legend_race_mark_data": [1042, 1088]
}
```

Rank fields accept the integer primary key of the corresponding rank row. Exactly one of `banner_uma` / `banner_support` / `banner_step_up` must be non-null per planned banner row (enforced by both the serializer and a DB check constraint). On a `banner_step_up` row `number_of_pulls` counts STEPS, not pulls.

`reserved_copies` is how many copies the user plans to take with a selector ticket or an
SSR crystal rather than by pulling. Only the count is stored — which resource pays is
derived client-side per render from the projected balances and JP eligibility.

`note` is an optional free-text reminder on the row, trimmed, `""` when unset. Omitting it on
a row that carries an `id` keeps the stored note; send `""` to clear it.

**How long a note may be** (`note_limits.py`; banner rows and campaigns alike): the account's
`limits.note_length`, or the length of the note stored in its place when that is longer. So a
note written while its owner was a supporter can be kept and shortened after the pledge ends,
and not lengthened. A note over that is **refused alone, never the save**: the stored note stays
(a new row gets none), everything else in the body is written, and the `200` says so:

```json
{ "message": "Data updated successfully", "refused_notes": { "count": 1, "limit": 1000 } }
```

`refused_notes` is there only when a note was refused. A row without an `id` is compared with the
stored rows the save replaces: the one with the same text, then the one on the same banner, then
any other. `note_pass` (optional, top level) is what a guest's copy of a plan carries when it holds
notes over the free limit. The client keeps it on the device and sends it with the import at
sign-in, so those notes are taken whole. It counts only in a save to a plan that has no rows yet.

`primary_card` / `second_card` are optional card ids (an uma id on an uma row, a support
card id on a support row), `null` when unset. `primary_card` names the card the odds are
about (null: the client picks the banner's first card of its highest rarity);
`second_card` turns on two-card odds for that card (null: off). Not checked against the
banner's featured cards; the client ignores an id the banner doesn't feature. On a step-up row `primary_card` is one
of the player's step 5 picks (null, or an id that isn't one: the first climb's). Omitting
either on a row with an `id` keeps the stored value; send `null` to clear it.

`primary_target` is how many copies the two-card odds take `primary_card` to before any
free copy (a 200-pull exchange or a reserved copy) goes to `second_card`: an integer from
1 to 5 (outside that is a 400), `null` for the client's default (1 on an uma row, 5 on a
support row). Omitting it on a row with an `id` keeps the stored value; send `null` to
go back to the default.

The row options, each optional (omitting one on a row with an `id` keeps the stored
value), and each one's unset value is the behaviour from before it existed:

| Field | Values | Meaning |
|---|---|---|
| `tickets_to_use` | `null` or 0..9999 | At most this many matching gacha tickets pay for the row. `null` = automatic (as many as needed, or none while `spend_tickets_on_banners` is off). A number wins over that switch. |
| `paid_carat_use` | `null`, `"none"`, `"discount"`, `"all"` | Which paid-carat pulls the row may buy. `null` = follow `discounted_paid_pulls` / `full_price_paid_pulls`. Ignored on a step-up row. |
| `pulls_already_made` | 0..9999, default 0 | Pulls already made on this live banner. Cost nothing; they move the 200-pull exchange for the odds. Blanked when a plan is copied to another account, and never sent in a guest copy. |
| `free_pulls_left` | `null` or 0..9999 | How many of the banner's free pulls the player still has. `null` = all of them, 0 = none. Ignored on a step-up row. Blanked (to `null`) when a plan is copied to another account, and never sent in a guest copy or a shared plan. |
| `daily_pulls_to_use` | `null` or 0..9999 | At most this many daily paid pulls on the row. `null` = one for each day of the banner. Ignored on a step-up row. |
| `count_to` | `null`, `"start"`, `"free_pulls"` | The date the row's carats and tickets are estimated for: the banner's start, or when its last free pulls are handed out. `null` = the banner's end. `"free_pulls"` reads as the end on a banner with no free pulls (every step-up). |
| `excluded_from_projection` | boolean, default `false` | The row spends nothing (and leaves the shared-plan totals), but stays in the plan. |

For a planned purchase, **at most one** of `target_uma` / `target_support` may be set, it
must match the product's type, and a carat pack may have neither. A selector target is
additionally rejected (`400`) when no selector can take the card (a time-limited or non-★3
uma, an SR or R support card) or when it was released on JP after the product's effective
cutoff — see `calculatorapi/eligibility.py`. A pairing already stored on the row is left alone.

**Response `200`**
```json
{ "message": "Data updated successfully" }
```

### `PUT /star-pieces`

Signed in only (`401` without). Saves the caller's Star Piece counts, goals and order: the Legend Races page's, kept out
of `PATCH /calculator-data` so that a tab left open can't put old counts back.

```json
{
  "version": 7,
  "rows": [
    { "uma": 1042, "pieces": 112, "pieces_at": "2026-12-30T18:04:11.120Z", "goal_kind": "unlock", "goal": null },
    { "uma": 1088, "pieces": 40, "pieces_at": "2026-12-28T09:00:00.000Z", "goal_kind": "star", "goal": 4 },
    { "uma": 1101, "pieces": null, "pieces_at": null, "goal_kind": "number", "goal": 90 }
  ]
}
```

- `version` is the one last read (in `user_star_piece_data`, or this route's answer); `0` for an account with none.
- The rows are in the player's order. **One left out is kept**, after the ones sent: nothing here deletes a count.
- `pieces` (0 to 99,999) and `pieces_at` are both set or both `null`. A time in the future is stored as now.
- `goal_kind`: `unlock` with `goal` null, `star` with `goal` 4 or 5 (the star, never its cost), `number` with 1 to 99,999.
- An id no uma has is dropped, never refused. The same uma twice is a `400`.

Every key is required. `200` answers with the list as stored, the shape of `user_star_piece_data`. A save that changes
nothing keeps its version.

`409` when the account's list has changed since `version`, with nothing written:
`{ "error": "...", "current": { "version": 9, "rows": [...] } }`. `400` with `{ "error": "..." }` for a new star goal whose
cost is blank in `calculation_constants`; one already saved still passes. Any other `400` is keyed by field.

---

## Plans

All protected. A guest has one unnamed plan on the device and never calls these (the share
link's two public routes are under "Share links" below). Banner **rows**
are not written here: they are saved by `PATCH /calculator-data` with a `plan_id`, because
the auto-save sends stats, banners, purchases and selections as one transaction.

Every `<id>` is resolved through `plans.get_owned_plan()`. Somebody else's plan is a `404`,
identical to one that does not exist.

### `GET /plans`

The caller's plans, oldest first. Never empty: an account with none is given its "Main plan".
Each plan carries `post_public_id`: its newest Community plans post (a plan may have several), or null,
and `post_visibility`: that post's level (`private`, `link`, `public`), or null.

**Response `200`** `[ Plan ]`

### `POST /plans`

Creates a plan, blank or as a copy. The new plan is **not** made active; the client switches
to it with a `PATCH` once it has flushed any pending save for the plan it is leaving.

```json
{ "name": "Anniversary route", "copy_from": 12 }
```

`copy_from` is optional and must be one of the caller's own plans (`404` otherwise). `name`
is required, at most 40 characters, and has runs of whitespace collapsed.

**Response `201`** `PlanWithRows` · **`400`** on a blank name, or at the cap
(`limits.plans`, checked on creation only):

```json
{ "error": "You have 5 of 5 plans. Supporters can keep up to 60.",
  "plans_full": { "count": 5, "limit": 5, "highest": 60 } }
```

`count` can be more than `limit` after a pledge ended. The second sentence is left out at the
highest number. Every route that makes a plan answers this way: `POST /plans`, the copy of a
shared plan and the copy of a posted one. `plans_full` is how a client tells this `400` from
the others.

### `GET /plans/<id>`

One plan with its banner rows, its stats and its purchases. This is what switching fetches,
so a switch never re-downloads the catalogue half of `/calculator-data`.

**Response `200`** `PlanWithRows`

### `PATCH /plans/<id>`

Renames the plan, makes it the active one, gives it its own stats, and/or turns its OLD share
link off. All keys optional.

```json
{ "name": "F2P", "is_active": true, "separate_income": true, "is_shared": false }
```

Only `is_active: true` means anything. There is no deactivate: an account always has exactly
one active plan, so the way to leave a plan is to activate another.

`separate_income: true` creates an income profile seeded from the stats AND the planned
purchases the plan reads today and points the plan at it (no-op if it already has one).
`false` points the plan back at the account's stats and deletes the profile, purchases
included, unless another plan still uses it. Anything but a boolean is `400`, checked
before anything is written. The response does not carry the stats or purchases: the
client follows up with `GET /plans/<id>`, the same path a switch uses.

`is_shared`, `share_stats` and `share_notes` are plain flags (see "Share links" below), but
**no new link is made since 2026-12-01** (sharing is a Library post's level,
notes/pull-plan-database-plan-3.md): `is_shared: true` on a plan whose link is off, and
`regenerate_public_id: true` (which handed out a fresh link), are `400` before anything is
written. An old link keeps working until its owner sends `is_shared: false`. Like
`separate_income`, anything but a boolean is `400` before anything is written. `public_id` and `copy_count` themselves are
read-only, and a body that sends them is ignored.

**Response `200`** `Plan`

### `DELETE /plans/<id>`

Deletes the plan and its rows. The account's last plan is refused (`400`). Deleting the
active plan promotes the oldest survivor.

**Response `200`** `{ "active_plan_id": 12 }`

---

## Share links

These are the OLD share links: none is made since 2026-12-01 (`PATCH /plans/<id>` above), and
the ones already out there work until their owner turns them off. A link, `/app/<public_id>`,
lets anyone take a **copy** of the plan. Nobody but the owner ever opens the plan itself: the link's card lists what the plan
holds and offers a copy, and neither route below writes to the source beyond its copy count. Code:
`views/plan_public.py`.

Both routes are public (`AllowAny`) and answer `404` unless the plan's `is_shared` is on,
with the same body as an id that does not exist (`{"error": "Plan not found"}`), so a probe
cannot tell a private plan is there. Both are throttled per account, or per address for a
guest: `public_plan` (120/hour) and `public_plan_copy` (30/hour).

### `GET /plans/public/<public_id>`

The summary the landing card shows. Reading it never creates or changes anything, so a link
preview or a crawler fetching it is harmless.

**Response `200`**
```json
{
  "public_id": "aB3dE5gH",
  "updated_at": "2026-10-12T18:04:11Z",
  "copy_count": 4,
  "share_stats": false,
  "share_notes": true,
  "row_count": 2,
  "pull_count": 120,
  "step_count": 0,
  "rows": [
    { "banner_uma": 31, "banner_support": null, "banner_step_up": null, "number_of_pulls": 120,
      "reserved_copies": 0, "note": "Skip if the selector covers her", "...": "..." }
  ]
}
```

`rows` are in the order the owner's planner shows them, in the same shape a guest copy takes
(`SharedPlannedBannerSerializer`, the one whitelist): catalogue ids, counts and the row's
choices, with `note` only under `share_notes`, and never `pulls_already_made` or
`free_pulls_left`. The client
resolves names and art from the `/calculator-data` catalogue it already holds. Nothing else
leaves the account here: no stats, no plan id, no plan name, nothing about the owner. `share_stats` / `share_notes` say what a copy would bring besides the rows.
`pull_count` sums the ordinary rows' pulls, `step_count` the step-up rows' steps and
`scout_count` the scout rows' scouts (that column counts what the banner sells, and on a Stamp
Banner that is pulls, which are in `pull_count`); none is ever
converted into another. All leave out
rows with `excluded_from_projection` on; `row_count` counts every row.

### `GET /plan/<public_id>` (not under `/api`)

The link the owner copies. An HTML page, not JSON, served on the site's host through the
`/plan` ingress rule in `.do/app.yaml`, the same way `/post/<id>` is: Discord's and X's
crawlers don't run JavaScript, and the static site serves every `/app/<id>` from one shell,
so only a page the server builds per plan can describe it. Crawlers read the tags; a
browser runs one line of script and lands on `/app/<public_id>`. Code:
`views/plan_share.py`, template `share/link_preview.html` (shared with `/post`).

The tags carry the pull and step totals, the banner count, the first three banner names,
the plan's notes (only when `share_notes` is on, trimmed to 200 characters) and the picture
below. Never the plan name, the plan id or anything about the owner. A plan that is
not shared and an unknown id get the same answer: the site's own tags, a **200**, still
redirected to `/app/<public_id>`. Opening it creates and counts nothing. Throttled per
address at `plan_share` (600/hour), counted in the `gallery` cache.

### `GET /plan/<public_id>/preview.jpg?v=<version>` (not under `/api`)

The picture the tags point at (since 2026-10-19): a 1200x630 JPEG drawn by
`plan_preview.py`, the brand strip, "Shared pull plan", the totals and the first banner names
over the first banner's art, blurred and shaded. The same facts as the tags; the notes never
go on it. When three names don't fit it lists fewer and counts the rest ("and 9 more"). The
version is a hash of everything drawn plus the drawing's `LAYOUT`, so an edited plan gets a new
address; an old version redirects to the current one, and the picture is served `immutable`.
Drawn on request and kept in the `gallery-previews` cache, never stored.
**`404`** for a plan that is not shared and for an unknown id.

An older `/app/<public_id>` link keeps working; it just unfurls as the plain site.

### `POST /plans/public/<public_id>/copy`

Takes a copy. A `POST`, never a side effect of opening the link.

**Signed in.** Body `{ "name": "Their anniversary plan" }`, validated like `POST /plans`.
Creates a new plan in the caller's account, **inactive** (the client switches to it), and
returns it the way `POST /plans` does. The copy carries the rows; each row's `note` only when
the sharer turned `share_notes` on; and, when they turned `share_stats` on, a new income
profile **owned by the copier**, seeded from the sharer's resources: their stats and the
planned purchases of the same block, copied as the copier's own rows. The copy itself starts private: its own
`public_id`, sharing off, `copy_count` 0. The source's `copy_count` goes up by one. The owner
copying their own link gets an ordinary duplicate and no count.

**Response `201`** `PlanWithRows` · **`400`** on a blank name, or at the cap

**Guest.** Body `{ "include_stats": false }` (optional, default false; anything but a
boolean is `400`, not counted). Nothing is created on the server; the client keeps the copy
on the device. The source's `copy_count` goes up by one.

**Response `200`**
```json
{
  "user_planned_banner_data": [
    { "number_of_pulls": 40, "reserved_copies": 1, "note": "pity here",
      "primary_card": null, "second_card": null, "primary_target": null,
      "tickets_to_use": null, "paid_carat_use": null, "daily_pulls_to_use": null, "count_to": null,
      "excluded_from_projection": false,
      "banner_uma": 31, "banner_support": null, "banner_step_up": null }
  ],
  "user_stats_data": null,
  "user_planned_purchase_data": null
}
```

Rows are in the device store's shape (`PATCH /calculator-data` row bodies: ids, no row `id`,
no `user`, no `plan`); `note` is present only when `share_notes` is on. `user_stats_data` is
the `UserStats` block, and `user_planned_purchase_data` that block's purchases
(`[{ "product", "quantity", "target_uma", "target_support" }]`, ids only), only when the
owner turned `share_stats` on AND the guest sent `include_stats: true`; else both are
`null`. A device holds one set of resources, so taking the owner's replaces the guest's own: that is the guest's choice, made on the landing card, never a
consequence of the owner's. When a row's `note` is over the free limit there is a `note_pass` too
("How long a note may be" above), and a posted plan's copy does the same. This is the one route that hands
a plan's full rows to someone other than its owner, and only for a plan its owner shared.

---

## Reference Data (read-only)

The rank tables and the site's other small public lists. All are public and read-only.

| Endpoint | Resource |
|---|---|
| `GET /clubranks` | Club rank tiers and monthly income amounts |
| `GET /teamtrialranks` | Team Trials rank tiers and weekly income amounts |
| `GET /championsmeetingranks` | Champions Meeting placement tiers and per-event income amounts |
| `GET /leagueofheroesranks` | League of Heroes rank tiers and income amounts |
| `GET /leagueofheroes` | The League of Heroes **events**, not the ranks, with confirmed dates only (`LeagueOfHeroes` below). There is no Champions Meeting equivalent: those reach a client only through `/calculator-data` |
| `GET /changelog` | Patch-note entries (newest first), each its `notes` or its older change lines |
| `GET /site-content` | The admin-editable pages (About, the Daily Legend Races intro, the PvP guides intro, ...) and the whole FAQ, plus the YouTube channel's latest video, in one object — **not** an array, see below |
| `GET /supporters` | Patreon thank-you list — **not** an array, see below |
| `GET /umas` | The uma catalogue as picker options: `{ id, name, image, portrait_layers, portrait_layers_small, is_variant, game_id }` (`game_id`, the outfit id, is what the picker's search reads her nicknames by), **`Uma.pickable()` only** (with an image, minus the `(All)` placeholder and the stand-in uma), sorted by name. The same list for everyone; `is_variant` flags costume variants, which only supporters, content creators and staff may add (`oshi_variants` on `GET /account`). `image` is the uma's portrait: the borderless art (`Uma.image_borderless`) when the row has it, else the bordered card art; the oshi rows and `avatar_url` on `GET /account` follow the same rule (`Uma.portrait`). Feeds the oshi picker on `/account`, which never loads `/calculator-data`. Nothing else from the uma row (no `admin_comments`, no selector gates). |

All list responses return an array of the resource object, **except `/supporters`** (an object — the anonymous count is not derivable from the rows) **and `/site-content`** (an object of `pages`, `faq` and `latest_video`; it is a plain view, not a viewset). Retrieve by appending `/<id>`; `/supporters`, `/site-content` and `/leagueofheroes` have no retrieve action.

`GET /events` (the old game events) was removed on 2026-12-02 with the `GameEvent` model;
events reach a visitor only through `/calculator-data` (`story_event_data`,
`legend_race_event_data` and `income_ledger`).

---

## PvP guides

### `GET /pvp-guides/<kind>/<event_id>`

One event's PvP guide (`views/pvp_guide.py`). Public, read-only, no throttle. **Cached**
in `pvp_guide_cache.py` (its own `pvp-guides` cache alias, TTL 300): the body is built once
per guide version and kept as JSON bytes, two per guide (with and without the skills
preview). The key holds the guide's `version` and `updated_at`, so a saved guide is read
fresh at once and never drops another guide's body; a write to the catalogue it embeds
(umas, cards, skills and their sources, the scenario) moves a generation and drops them all.
A guide writer must end in `pvp_guide_revisions.record()` (they all do) or call
`pvp_guide_cache.invalidate()`. Never cached, and run on every request: the guide row
(one query), who may read it, and `comment_counts`. A miss costs one row plus a fixed set
of prefetches (`test_query_count_does_not_grow_with_decks` pins it). `kind` is `cm` or `loh`; `event_id` is the event's database id, the `id` in
`champions_meeting_data` / `league_of_heroes_event_data`.

**`404`** `{"error": "Guide not found"}` for an unknown kind, an unknown event, an event
with no guide, **and a Private guide**: the same body for all four, so the response
never reveals that a draft exists. **`403`** `{"error": "This guide is for supporters for
now.", "supporters_only": true}` for a **Supporters** guide to a reader without early
access (`guide_access.can_read`; the payload's `guide_visibility` already says the guide
exists, and a page loaded before the guide closed draws the early-access card from it).
**Staff** (`pvp_guide_editing.can_edit`, by token) get any guide, a draft with
`visibility: "private"`, so an editor can preview it on the site.

Every section is optional and may be an empty array. Rows come sorted: by style in the
order everyone, runaway, front, pace, late, end; then stat rows and decks by the editor's
`order`, umas by most stars first, skills by tier (0 first, untiered last). Umas, cards
and skills are embedded small objects, since the client's banner data only knows cards that
were on a banner. `skill_recommendations` and `skill_mentions` hold any skill with a name
(`Skill.objects.shown()`), JP-only ones included, for a reader with early access
(`pvp_guide_editing.sees_jp_only_skills`); anyone else gets only the skills on global
(`Skill.objects.on_global()`), a Public guide included. A skill that is sent carries the
same fields for every reader: the site draws its whole card for everyone. `unique_of` names
the outfit whose unique the skill is, or `null`; `is_inherited` is true on a unique's
inherited copy (a white, game id 9 then five digits), which the site frames in the unique's
purple; the other way round, each recommended uma's
`unique` is her unique skill as `{id, name, image}` (a ★1/★2 character's level-3 form), or
`null`, so the course map lights it from her tile without the catalogue. Every skill object
also carries:
`name` / `description` as a player reads them (global's, else UmaTL's);
`availability` (`"global"`, `"announced"`, `"jp"`: the site tags `"jp"` as "JP only");
`uses_translation` (true when the name or description shown is UmaTL's: the site credits
UmaTL); `readable` (when it fires and what it does, `skill_text.describe`: `{"wit_check",
"complete", "chained", "slots": [{"after", "when", "effects", "duration", "cooldown"}]}`, where
`chained` is true when a later slot waits for the first to fire (the page calls the slots Part
1, 2; otherwise they are alternatives, Trigger 1, 2), and a timed
`duration` and a repeating `cooldown` are the game's base values per 1,000 m of race
("2.4 s per 1,000 m": the game scales both by the race's length); each
condition `{"all": [phrase], "any": [[phrase]]}`, each phrase `{"text", "raw"}` where `raw`
is the game's own code, not yet translated). A number or duration that scales
(`skill_scaling.py`) reads as a range and what it depends on ("Velocity +0.28 to +0.42, by
fan count", "5 to 20 s per 1,000 m, by HP left when it fires"), and carries its bands for the
skill page's table: `scaling` on the effect phrase, `duration_scaling` on the slot, each
`{"heading", "rows": [{"when", "value"}]}`; a scaling code nobody has explained yet ends
"(varies)" with no table. And `sources` (`{"umas": [{"id", "name", "source",
"level", "on_global"}], "uma_count", "cards": [{"id", "name", "source", "on_global"}],
"card_count"}`, at most 4 of each, on-global first; `id` is the outfit's or card's row id,
for its card; a unique's inherited copy lists its unique's owners with `source: "inherited"`
and `level: null`). A `[[mention]]` resolves by global's
name, the translation, or an old name kept as an alias, keyed by the name as written. **A guide names one version of a skill per row; the other versions ride along.**
`version` is the skill's own label (`"○ white"`, `"◎ white"`, `"◎ gold"`, `"evolved"`) and `versions`
lists its other forms a player may be shown (same `group_id`, plus `evolves_from` both
ways; never the × penalty row, never a skill not on global), each with `id`, `name`,
`description`, `image`, `rarity`, `tier` (the game's `group_rate`: 1 a ○, 2 a ◎ white or a
gold, 3 the gold above a ◎; read the colour from `rarity`), `version` and `is_evolved`,
ordered ○ white, ◎ white, gold, evolved; the skill itself carries `tier` and `is_evolved` too.
Derived from the game data by `models.skill.skill_families` in one query per guide, never
stored. The team builder counts a source that teaches the pick or a HIGHER version: a card
that teaches the gold teaches the white too, so a gold on the team covers a white pick and
a white never covers a gold (owner, 2026-10-14), while the ○ and ◎ of one white count as one
(owner, 2026-10-16); an evolved pick is covered by its base,
which is what gets evolved. `style` values: `everyone`, `runaway`, `front`, `pace`, `late`, `end` (never
`everyone` on an uma). `category`: `acceleration`, `early_mid` (Early-Race / Mid-Game), `late`
(Late-Race), `speed`, `green`, `recovery`, `debuff`, `other` (the sheet's ungrouped list, read as
"Core skills"); every one stays pickable, and the reader hides a group with no skills. Stat values are short TEXT as the guide writes them (`"1100+"`, `"578*"`), `""` where it gives none. Text fields are
markdown (`short_description`, `meta_analysis`, style note `body`) or one-line notes; both
may hold `==highlight==` spans the client renders red.

```json
{ "event_type": "champions_meeting", "event": 12, "visibility": "public",
  "updated_at": "ISO8601",
  "scenario": {"id": 3, "name": "Grand Live", "image": "url | null", "image_small": "url | null"},
  "style_ranking": "Front >> Runaway >= End > Late > Pace",
  "short_description": "markdown", "meta_analysis": "markdown", "under_construction": false,
  "team_comps": [{"text": "2 Front + 1 Pace", "note": "61% in sims"}],
  "stat_configs": [{"style": "everyone", "label": "Minimum", "speed": "1200", "stamina": "578*",
                    "power": "1100+", "guts": "", "wit": "1100+", "footnote": "*Bonus Speed every 300 Power."}],
  "uma_recommendations": [{"style": "front", "stars": 5, "role": "", "note": "Use as runaway",
                           "uma": {"id": 41, "name": "Maruzensky", "image": "url | null", "portrait": "url | null",
                                   "apt": {"turf": 7, "dirt": 1, "short": 5, "mile": 7, "medium": 6, "long": 3,
                                           "front": 8, "pace": 6, "late": 2, "end": 1},
                                   "unique": {"id": 210, "name": "Lead the Pack", "image": "url | null"}}}],
  "skill_recommendations": [{"style": "front", "category": "acceleration", "tier": 0, "order": 0, "note": "",
      "skill": {"id": 210, "game_id": 100021, "name": "Lead the Pack", "description": "string", "image": "url | null",
                "rarity": 5, "unique_of": "Maruzensky", "is_inherited": false, "version": "○ white", "tier": 1, "is_evolved": false,
                "cost": null, "total_cost": null, "type": "velocity",
                "versions": [{"id": 211, "name": "Lead the Pack ◎", "description": "string", "image": "url | null",
                              "rarity": 2, "tier": 2, "version": "◎ gold", "is_evolved": false}]}}],
  "style_notes": [{"style": "front", "body": "markdown"}],
  "decks": [{"id": 7, "style": "front", "label": "Standard", "note": "", "is_highlighted": false,
      "slots": [{"slot": 1, "order": 0, "is_borrow": false, "note": "Gold + Link", "limit_break": 3,
                 "support_card": {"id": 302, "name": "Kitasan Black", "image": "url | null",
                                  "image_borderless": "url | null", "card_type": "speed", "rarity": 3}},
                {"slot": 1, "order": 1, "is_borrow": false, "note": "or any speed", "limit_break": null, "support_card": null}]}],
  "changelog": [{"changed_at": "ISO8601", "lines": ["Raised [[Groundwork]] from Tier 2 to Tier 1 on Front."]}],
  "skill_mentions": {"groundwork": {"id": 88, "name": "Groundwork", "description": "string", "image": "url | null",
                                     "rarity": 2, "unique_of": null, "version": "◎ gold", "tier": 2,
                                     "is_evolved": false, "versions": []}},
  "uma_mentions": {"oguri cap (christmas)": {"id": 61, "name": "Oguri Cap (Christmas)",
                                             "portrait": "url | null", "portrait_layers": "object | null"}},
  "comment_counts": {"": 4, "front": 2} }
```

A skill's `total_cost` is its `cost` plus every weaker version under it in the same group (a
gold's white, or its ○ and ◎; `models.skill.total_costs`): what learning it takes from
nothing. Null when nothing is under it, for an evolved skill, and when any part's cost is unknown.

Each guide uma carries `apt`, its ten aptitudes as `/pvp-catalogue` sends them (1..8 for
G..S, null when not imported). The guide draws this course's distance and the row's style
as letters on the tile.

`changelog` is what changed in the guide, one entry per sitting of edits, newest first, the
last 40 (`pvp_guide_changelog.py`, `data-model.md` "The guide's changelog"). `lines` are plain
sentences with `[[Skill]]` and `((Uma))` mentions, never empty; `changed_at` is the sitting's last
save. A line about a skill only out in Japan is left out for a reader without early access,
and an entry with no line left isn't sent. Entries made while the guide was Private or under
construction are never here, for staff either. `[]` for a guide with none and for a player's
community guide.

`skill_mentions` resolves every `[[Skill name]]` written in the guide's text or its changelog: `{lower-case
name: skill object}` (the same shape as `skill` above, and the same skills: JP-only ones for
early access alone), matched ignoring case. `[[Name (inherited)]]` names a unique's inherited
copy; the bare name is the unique. The client renders a mention it finds here as a skill chip
and any other as its plain name. A save refuses a mention that matches no skill, so a missing
key means the skill went stale since, or is one this reader isn't sent.

`uma_mentions` does the same for every `((Uma name))` in the guide's text, the style
ranking and the changelog included: `{lower-case name: {id, name, portrait, portrait_layers}}`, matched
ignoring case against the trainee outfits' exact names (`Uma.trainees()`, what
`/pvp-catalogue` offers; a nickname never matches). An outfit's own brackets sit inside:
`((Oguri Cap (Christmas)))`. The client draws a mention it finds here as her framed
picture, which opens her card, and any other as its plain name.

A deck slot's `order` 0 is the card and 1+ are alternatives for the same slot; a slot row
always has a card, a note, or both. Whether an event HAS a published guide is `has_guide`
on the event itself (below), so the client never probes this route to find out.

### `GET /guide/<kind>-<event_id>` (not under `/api`)

A guide's link, `/guide/cm-21` (the event's database id, as the page's own `?event=` names
it): what the PvP page's "Copy link" copies since 2026-10-24 (`guide-visuals-plan-2.md`
release D). An HTML page of link-preview tags on the site's host, through the `/guide`
ingress rule in `.do/app.yaml`, exactly as `/post` and `/plan`; a browser lands on
`/app/pvp?event=cm-21`. A `?style=` (one of the running styles or `all`) passes through to
both addresses; anything else is dropped. Code: `views/guide_share.py`, template
`share/link_preview.html`.

- **A Public guide** (`guide_access.open_to_everyone`): title "Capricorn
  Cup PvP guide"; description the facts only, the ranking ("Pace ≫ End > Late > Front"), the
  stats (the `everyone` row, else the first, "and N more stat rows"), the course. Never the
  guide's prose, an editor or a comment.
- **A Supporters guide, a Private one, or no guide:** the event alone, its name, course
  and dates. The guide's own setting decides (guide-visibility-plan.md, 2026-11-02); the
  calendar no longer opens a guide by itself.
- **An address naming no event:** the site's own tags, a **200**.

Opening it creates and counts nothing. Throttled per address at `guide_share` (600/hour),
counted in the `gallery` cache. The old `/app/pvp?event=…` address keeps working, with the
plain preview.

### `GET /guide/<kind>-<event_id>/preview.jpg?v=<version>` (not under `/api`)

A 1200x630 JPEG drawn by `guide_preview.py`: the event's own art, blurred and shaded, the
brand strip with "CM 21", "PvP guide", the cup and the course; an open guide adds the
ranking in the style colours ("»" for a clear gap, "›" ahead, "=" level: the card's fonts
have no "≫"), the stats and its three highest rated umas (since 2026-12-23; a tie goes to the
style the guide ranks higher, then to its own order), a held-back one the dates and never an
uma. Versioned, redirected and cached exactly as the plan's picture. **`404`** for an address naming no event.

### `GET /banner/<timeline_id>` (not under `/api`)

A Timeline banner's link, `/banner/73` (the `BannerTimeline` id, as the Timeline's own
`?focus=banner-73` names it): what a banner card's "Copy link" copies. An HTML page of
link-preview tags on the site's host, through the `/banner` ingress rule in `.do/app.yaml`,
like `/guide`; a browser lands on `/app/timeline?focus=banner-73`. Code:
`views/banner_share.py`, template `share/link_preview.html`.

- **Title:** who it features, worded as the Timeline card's title (frontend `featuredTitle`):
  umas then support cards, each name once, "A, B and C", past three "A, B and 3 more". The
  row's own `name` (an editor's label) only when nobody is on it yet. **Description:** its
  effective dates ("2026/6/11 through 2026/6/20", ", estimated from the JP schedule" when
  predicted) and, when the title cut its list, "Featuring" everyone (twelve, then "and N
  more"). Catalogue names only; placeholder cards, and the SR and R rate-ups the card only
  lists, left out.
- **Picture:** the branded card below.
- **An address naming no banner** (unknown or not a number): the site's own tags, a **200**,
  still sending a browser to `/app/timeline`.

Opening it creates and counts nothing. Throttled per address at `banner_share` (600/hour),
counted in the `gallery` cache. The old `/app/timeline?focus=banner-…` address keeps working,
with the plain preview.

### `GET /banner/<timeline_id>/preview.jpg?v=<version>` (not under `/api`)

A 1200x630 JPEG drawn by `banner_preview.py` (owner, 2026-11-25): the brand strip with
"Banner Timeline", then the page's title and dates (and "Estimated from the JP schedule" when
predicted) at the left, over the banner's art blurred and shaded, with the art itself sharp at
the right (16:9, as banner art is). No art, or art that can't be read: the umas and support
cards it features, up to five, on the plain background (since 2026-12-23). Versioned,
redirected and cached exactly as the guide's picture. **`404`** for an address naming no banner.

### `GET /help/<slug>` (not under `/api`)

A FAQ question's link, `/help/how-do-step-up-banners-work` (the `FaqItem` slug, the
question's `#anchor` on `/faq`): what each question's "Copy link" copies. A `#fragment` never
reaches a server, so `/faq#slug` can only ever unfurl as the FAQ page. Through the `/help`
ingress rule; **never `/faq/<slug>`**, because ingress matches prefixes only and a `/faq` rule
would take the static FAQ page too. A browser lands on `/faq#<slug>`. Code:
`views/faq_share.py`.

- **Title:** the question. **Description:** the answer as plain text (markdown taken out), cut
  at a word near 300 characters. The team's words, as written in the admin.
- **Picture:** the site card.
- **A slug naming no question:** the FAQ page's own tags, a **200**, still sending a browser
  to `/faq`.

Throttled at `faq_share` (600/hour), in the `gallery` cache. Creates and counts nothing.

### Community guides

Players' own PvP guides (`views/guide_gallery.py`, `guide_gallery.py`, 2026-11-28,
`notes/community-guides-plan.md`). A **working copy** is the writer's private draft in the
site editor's document shape (below, "PvP guide editor"), content keys only, plus `title`,
`kind`, `post` (the post's `public_id` or null) and `changed_since_posted`. Posting freezes
it onto a gallery post of kind `pvp_guide`, read, voted on, commented on, reported and taken
down through the shared `/gallery/posts/<public_id>` routes. Open to everyone since
2026-12-01 (early access before): reading needs nothing, writing an account. Reading a posted
guide or the event's list still asks `guide_gallery.can_use`; starting, saving, starting over
and posting ask `can_write`, which refuses a `publishing_blocked` account with
`403 {"error": "Your account can't post in the gallery."}`.
Someone else's working
copy answers the same `404` as one that does not exist. Refusals answer the editor's shape,
`{error, errors: [{path, message}]}`.

| Route | Body | Answer |
|---|---|---|
| `GET /community-guides?kind=cm&event=<id>` | | `{guides: [{id, kind, event, title, version, updated_at, post, changed_since_posted}], cap: 5, can_write}` (all events when `kind` is left out) |
| `POST /community-guides` | `{kind, event, title?, start: "empty" \| "official" \| <one of my guide ids for this event>}` | `201` the document; `400` at 5 for the event (`"You can have 5 guides for one event. Delete one to write another."`), or `"official"` when the event's site guide is not Public (a posted copy would be public) |
| `GET /community-guides/<id>/document` | | `{document, guide}` (`guide`: the reader's shape, for the preview) |
| `PUT /community-guides/<id>/document` | `{version, title?, ...content}` | `{document, guide}`; `400` with every problem's path (the site editor's checks plus the caps: 60 umas, 250 skills, 30 decks of up to 24 rows, 15 team comps, 15 stat rows, 6,000 / 500 / 4,000 characters of meta analysis / short description / an advice box, 100 KB in all); `409 {error, current}` on a stale `version` |
| `POST /community-guides/<id>/start-over` | `{version, start: "official" \| <another of my guides>}` | `{document, guide}` |
| `DELETE /community-guides/<id>` | | `204`; `400 "Take the post down first."` while posted |
| `POST /community-guides/<id>/publish` | `{confirm_public_identity: true}` | the post (`201` new, `200` updated); `400` naming the field (`title`, or a document path such as `decks[0].label`) for a missing title or a refused word or link |
| `GET /pvp-guide-gallery/<kind>/<event_id>?sort=top\|new` | | `{count, sort, has_more, results}`: at most 50 post rows with `event` and `umas` (the three lead umas, most stars first) |

A guide post's `GET /gallery/posts/<public_id>` adds `guide`: the posted guide in exactly the
shape `GET /pvp-guides/<kind>/<event_id>` sends, drawn for the reader, with `comment_counts`
empty (a guide post has one thread, the post's). `POST /gallery/posts/<public_id>/copy` on a
guide counts a "Use this deck" and answers `204`. Its `/post/<public_id>` link preview names
the site and the event only. Throttles: `community_guide_save` (1200/hour) on the
document (GET and PUT) and the list, `community_guide_action` (60/hour) on starting and
starting over, `gallery_publish` on posting.

### PvP guide editor

The site's guide editor (`views/pvp_guide_editor.py`, 2026-10-21): a guide read and
written as **one document**, the tables' content with catalogue ids where the public
route embeds objects. All `IsAuthenticated`, then `pvp_guide_editing.can_edit` (staff
accounts only; players' own guides are "Community guides" above); a guide
the caller may not edit answers the public route's `404 {"error": "Guide not found"}`,
and the list and create routes answer `403 {"error": "Only guide editors can do that."}`
to a signed-in non-staff account. Every write
leaves a `PvpGuideRevision` with its author (`pvp_guide_revisions.record`), except the
changelog's, whose trail is in its entry. Throttles:
`guide_editor` (1200/hour) on the document (GET and PUT), `guide_editor_action` (60/hour)
on create and the actions, `guide_editor_changelog` (300/hour) on both changelog routes.

| Route | Body | Answer |
|---|---|---|
| `GET /pvp-guides/editable` | | `{guides: [{id, kind, event, name, visibility, version, updated_at, filled: [styles]}], events: [{kind, event, name}]}`: every guide, newest edit first, and the events with no guide yet |
| `POST /pvp-guides` | `{kind, event, scenario?, copy_from?}` | `201` the document of a new draft; with `copy_from` every section of that guide is copied in. `400` for an event with a guide, an unknown event or source |
| `GET /pvp-guides/<id>/document` | | the document |
| `PUT /pvp-guides/<id>/document` | `{version, ...document}` | `{document, guide}`: the saved document and the public route's shape, so the client primes the page's cache. `400 {error, errors: [{path, message}]}`; `409 {error, current}` when `version` is behind the guide's (someone else saved) |
| `PATCH /pvp-guides/<id>` | `{visibility: "private" \| "supporters" \| "public"}` | the document; drops the public payload (`has_guide`, `guide_visibility`, `guide_under_construction`) |
| `DELETE /pvp-guides/<id>` | | `204`; `400` for a Supporters or Public guide (make it Private first) |
| `GET /pvp-guides/<id>/revisions` | | `[{number, saved_at, by, is_you, source, counts}]`, newest first; `by` is the author's handle (never a display name) or `null` |
| `GET /pvp-guides/<id>/revisions/<n>` | | `{number, source, saved_at, document}` |
| `GET /pvp-guides/<id>/changelog` | | `{entries: [entry]}` (below), newest first, the last 100 |
| `PATCH /pvp-guides/<id>/changelog/<entry_id>` | any of `{reword: {key, text}, hide: [key], show: [key], is_hidden}`, JSON only | the entry. `400 {error, errors}`; `404 {"error": "That entry isn't there any more."}` for another guide's entry, a held one, or one whose changes came to nothing |
| `POST /pvp-guides/<id>/actions/copy-from` | `{source, sections?, preview?}` | `{counts}` on a preview (nothing written); `{counts, document, guide}` applied |
| `POST /pvp-guides/<id>/actions/track-greens` | `{preview?}` | `{add, already, problems}` on a preview, each skill `{id, name, version, image}`; `{added, document, guide}` applied |

`preview` defaults to `true` on every action. The actions apply to the SAVED guide: the
client flushes its autosave first and replaces its copy with the answer.

**A changelog entry**, as an editor is told it (`pvp_guide_changelog.for_editor`):

```json
{ "id": 31, "changed_at": "2026-12-03T14:05:00Z", "audience": "public", "is_hidden": false,
  "lines": [{"key": "skill:front:speed:88", "text": "Groundwork is a must now.",
             "automatic": "Raised [[Groundwork]] from Tier 2 to Tier 1 on Front.", "hidden": false}] }
```

`audience` is `"public"` or `"internal"` (made while the guide was Private or under construction,
never sent to a reader). A `held` entry isn't listed: its lines are worked out when the guide is
finished again. `is_hidden` is a deleted entry and `hidden` a deleted line, both still listed here
and never sent with the guide. `text` is what readers get, `automatic` the site's own wording.
Nothing names who edited it.

- **`reword`**: up to 300 characters on one line; blank, or the automatic wording itself, brings the
  automatic wording back. A `[[Skill]]` or `((Uma))` that matches nothing is a 400 on `reword.text`
  with the document's own sentence.
- **`hide` / `show`** take the `key`s of the entry's lines as they are now. **Deleting a rolled-up line**
  (`many:skill:front`, "Changed 9 skills on Front.") deletes each line under it, so the answer lists
  those nine, each `hidden`, in its place; `show` with their keys brings the one line back.
- A key the entry doesn't have (the guide was saved since) is a 400 on it, and nothing is written.
- **The guide's version doesn't move**, so an open editor can still save. The reader's page changes at once.

**The document** (`pvp_guide_document.py`), both ways:

```json
{ "id": 7, "version": 12, "event_type": "champions_meeting", "event": 20,
  "visibility": "private", "updated_at": "…", "scenario": 3,
  "style_ranking": "Front >> End", "short_description": "markdown", "meta_analysis": "markdown",
  "under_construction": false, "admin_comments": "never public",
  "stat_configs": [{"style": "everyone", "label": "", "speed": "1100+", "stamina": "578*",
                    "power": "", "guts": "", "wit": "", "footnote": ""}],
  "team_comps": [{"text": "2 Front + 1 Pace", "note": ""}],
  "uma_recommendations": [{"style": "front", "uma": 41, "stars": 5, "role": "RA", "note": ""}],
  "skill_recommendations": [{"style": "front", "category": "acceleration", "tier": 0, "skill": 88, "note": ""}],
  "style_notes": [{"style": "front", "body": "markdown"}],
  "decks": [{"id": 90, "style": "front", "label": "Standard", "note": "", "is_highlighted": false,
             "slots": [{"slot": 1, "order": 0, "is_borrow": false, "support_card": 302, "note": "2SP",
                        "limit_break": 3},
                       {"slot": 1, "order": 1, "is_borrow": false, "support_card": null, "note": "or any speed"}]}] }
```

On a `PUT`, `id`, `event_type`, `event`, `visibility` and `updated_at` are ignored;
every section key is required (a missing one is a `400`, never a wiped section); **order is
the array position** (the client never sends `order`, except a slot's, which says card or
alternative); leaf rows are replaced and a deck keeps its `id` when the body names one of
this guide's. The checks and their messages are `pvp_guide_document.errors`: a catalogue id
that is not there, an uma twice in a style, a skill twice in a style and category, two advice
boxes for a style, a slot with neither card nor note, a limit break with no card, two rows
sharing a slot and `order`, two borrowed slots, a `[[mention]]` that names no skill or a
`((mention))` that names no trainee outfit (both with "did you mean"), and the column
lengths. A `path` reads like `decks[2].slots[5].note` or `uma_recommendations[3].uma`; a
refusal with no field has `""`.

### `GET /skills` and `GET /skills/<game_id>`

Every skill a player may read about (`views/skills.py`): the Skills page and the guide
editor's picker. **Public** since 2026-11-18 (supporters and staff had it first, from
2026-11-12). Cached as rendered bytes in the `skills` cache alias
(`skills_cache.py`, a new generation on any write to the skill, alias, condition, junction,
uma or card tables). Keyed by the game's skill id, the same in every database. What every
detail page shares (whose skill each one is, the names its text needs, what is out on
Global) is built once per generation and kept beside the pages (`views/skills.SharedLookups`),
and a page expires with it, so the on-Global tag still lags a release by at most the TTL.

`GET /skills` is a list, ordered by shown name, of every `Skill.objects.shown()` row (any
skill with a name: global's, UmaTL's, or the Japanese one when it has neither; Japanese
names sort last):
`id`, `game_id`, `name`, `image`, `rarity`, `tier`, `group_id`, `version`, `is_evolved`,
`availability`, `uses_translation`, `cost` (null for a unique), `type` (the Type filter's
key, `skill_types.py`: the icon family, e.g. `velocity`, `recovery`, `scenario`; a sub-type as
its parent plus a suffix, `stat_speed` ... `stat_several` and `debuff_speed` ...
`debuff_vision`; `current_speed` for a Speed-family skill that raises its runner's current
speed; `other` for an unplaced icon), `tags` (the condition and effect filters' keys,
`skill_tags.py`, sorted: when `early` ... `final-straight`, `uphill`, `downhill`; the race
`sprint` ... `long`, `turf`, `dirt`; a strategy the skill asks for, `front-runner` ...
`end-closer`; what it does, `speed`, `current-speed`, `accel`, `recovery`, `stats`, `vision`,
`navigation`, `debuff`; read off the parsed condition and the ability types, never the
English), `owners` (the
outfits a unique, its inherited copy or an evolution belongs to, for search), `owner_umas`
(the same outfits as rows a page can draw: `id`, `game_id`, `name`, `portrait`), `pair` (the
game id of a unique's inherited copy or the copy's unique, else null), and `other_names`
(`Skill.search_names`: the translation when global's name is shown, every alias including
GameTora's names, the Japanese name when it isn't the shown one), for search.

`GET /skills/<game_id>` is one skill in full: the list fields (with `pair` as a list row
instead of an id) plus `total_cost` (as on a guide), `colours` (`[main, sub]` when the skill belongs to ONE character, the
game's pair for her from `character_colours.py`; else null), `description`, `readable`
(as on a guide), `raw_conditions` (`[{"after", "when"}]`, the game's own precondition and
condition strings per slot in `readable.slots`' order, for the page's Detailed view; not on a
guide), `sources` (every outfit and card: `id`, `name`, `game_id`, `image`,
`source`, `level` for an outfit, `title`, `title_translated` (whether the title is UmaTL's),
`image_borderless`, `rarity` and `card_type` for a card, `on_global`, and `via`: null, or on a
◎ white the ○'s name when the row gives the ○, whose hint counts for the ◎ too;
on-global first), `evolution` (`from` and `into` as list rows, `into` in release order
(out on global first, then game id), each `into` row with the
`owners` and `owner_umas` that evolve it, `conditions` as `[{"text", "uses_translation", "is_japanese"}]`,
`scenario`), and `versions` (its forms on global, as on a guide, less the `from` and `into`
rows already shown). 404 for a skill with no
name at all, or no such id.

### `GET /encyclopedia/umas/<game_id>` and `GET /encyclopedia/cards/<game_id>`

One outfit's or one support card's Encyclopedia page (`views/encyclopedia.py`), keyed by
the game's id. Public, like `/skills`, with the same cache alias and
generation (`skills_cache.read_page`). **No dates and no banners**: the client reads them
from `/calculator-data`, so date prediction stays in one place; `id` (the row's pk) is
sent so it can find them there and in the Collection. Never `admin_comments`.

- **Both pages:** `colours` is the character's two colours from the game files, `[main, sub]`
  as `#RRGGBB` (`character_colours.py`), or null when the files hold none for her (and always
  null on a group card, which stands for several characters). `title` is the shown one (Global's or an editor's, else UmaTL's), and
  `uses_translation` is true when anything on the page is UmaTL's fan translation (a title,
  a row's title, a unique effect sentence, a race name), so the page credits UmaTL.
  `title_translated` is true when the page's OWN `title` is UmaTL's: the web leaves that
  title out of the page's search title and description, which can't carry the credit. Each
  `outfits` / `cards` row carries `title_translated` too.
- **Uma** (trainees only, `Uma.trainees()`; 404 for a casual outfit or an NPC): `id`,
  `game_id`, `name`, `title`, `uses_translation`, `jp_name`, `jp_title`, `portrait`, `image`, `rarity`,
  `running_style`, `on_global`, `purpose`, `apt` / `base` / `growth` (keyed objects),
  `star_stats`, `objectives` (her goals in order: `turn`, `when` "Classic Year, Early Feb", `kind`
  "race" / "fans" / "placings", `race`, `grade` G1 to OP or null, `need` "Win" / "Top 5" / "Run it";
  a "fans" or "placings" goal carries its whole sentence in `race` ("Get 3,000 fans", "Place 3rd
  or better in 2 G1 races") with a null `grade` and an empty `need`; career.py) and `objectives_hidden`
  (goals of kinds not decoded yet), `skills` (the `/skills` list row plus `source`, `level`, `cost`,
  `evolves_from` as a game id, and `conditions`, an evolution's unlock conditions in the
  skill page's shape, empty for any other row, and a unique skill's `description`; unique,
  innate, awakening by rank (2 to 5, and 6 and 7 where JP has them), then evolutions in release
  order, out on global first), `outfits` (the
  character's other outfits), `cards` (her own cards and every group card listing her; each
  row carries `image_borderless` beside `image`, so the page frames the card itself).
- **Card** (404 for a placeholder): `id`, `game_id`, `name`, `title`, `jp_name`,
  `jp_title`, `image`, `image_borderless`, `card_type`, `rarity`, `character_id`,
  `on_global`, `released_at`, `group_members`, `purpose`, `effects` (its training effects in the
  order it gains them: `type`, `name`, `help`, `format` "percent" / "number" / "level", `unlock`
  the first level it has the effect, `values` one per level from 1 to its top cap with `null`
  before `unlock`), `caps` (its level cap at each limit break, 0 to 4), `unique_effect`
  (`{"level", "text", "translated", "from_amounts", "amounts", "multiplies"}` or `null`; `text`
  is the game's sentence, else UmaTL's (`translated` true), else the parts' own lines
  (`from_amounts` true: the numbers are already in it); `amounts` lists each part as `type`
  (null for one that isn't an effect type), `name`, `value` (the most it gives), `format`,
  `condition` ("Friendship Gauge 80+" or null), `line` (the phrase to show, e.g. "Training
  Effectiveness 1% per 10,000 fans, up to 20%") and `scope` ("card", or "deck" for an effect on
  other cards), or `null` when a part can't be read yet; `multiplies` names the effects, of
  Friendship Bonus and Specialty Priority, that it multiplies with the card's own instead of adding
  to; `level` is an assumption when `level_latest` is there too, the latest it may turn out to be:
  no level is on file for a card Global doesn't have yet, so the page shows none
  (`support_effects.unlock`); support_effects.py, notes/unique-effects-plan.md), `skills` (hints, then events),
  `outfits` (a group card's are its members'), `cards` (the character's other cards; `[]`
  on a group card).

### `GET /encyclopedia/card-effects`

Every game card's effects, for the card list's "By effect" sort (notes/card-effect-sort-plan.md).
Public, with the same cache as the pages. `types` lists every effect
type any card has (`type`, `name`, `format`), in type order. `cards` is keyed by the card's pk (the
list's id from `/pvp-catalogue`): `caps` (the level cap at limit break 0 to 4), `effects` (type to
its value at each of those caps, `null` before it unlocks; `support_effects.at_caps`) and `unique`
(`level`, `values`: type to the most the unique gives the card itself, deck effects left out,
`varies`: the types in `values` that depend on a condition or a scale, at least in part, so that value is
a most and Compare writes "up to",
`conditional`: true when a part no reader can read was left out,
`level_latest`: only when `level` is assumed, so at a cap below it the unique counts as an estimate and Compare
writes "est."; null for no unique). A card with no effects is left out.

```json
{"types": [{"type": 19, "name": "Specialty Priority", "format": "number"}],
 "cards": {"42": {"caps": [30, 35, 40, 45, 50], "effects": {"19": [20, 25, 30, 35, 35]},
                  "unique": {"level": 30, "values": {"19": 40}, "varies": [], "conditional": false}}},
 "trainings": [{"id": 5, "name": "Grandmasters", "start": "2026-12-01T22:00:00+00:00",
                "trainings": {"speed": {"speed": [10, 11, 12, 13, 14], "power": [3, 3, 3, 4, 5],
                                        "sp": [5, 5, 5, 5, 5]}}}]}
```

- `trainings` (2026-12-30, notes/card-compare-plan-2.md) is what a successful training gives in each Global
  scenario before any card or mood, for Compare's Training table: per training, each gain (a stat or `sp`, skill
  points) at facility levels 1 to 5. In release order; `start` is null for the scenario there from launch.
  `[]` when the files are missing. Where the numbers come from: `docs/data-model.md`, "What a training gives".
- `unique.training` is there only on a unique whose amount the training itself settles: effect type to
  `{"rule", "value"}` (`support_effects.training_rules`). `level`: `value` per facility level (30107, whose
  `values` say 25, gives 5 at level 1). `card`: `value` per support card on the training. `friendship`: only on
  Friendship Training. `off_type`: only on a training that isn't the card's type. `values` and `varies` are the
  same with it, so the sort and Compare's effects table read as before.

### `GET /encyclopedia/index`

The game id of every Encyclopedia page that exists, per kind, in id order. Public, with the
same cache as the pages, so a new uma, card or skill joins it on the write. The web's build
reads it to know which documents to write and which URLs go in its sitemap
(notes/encyclopedia-open-plan.md). It lists exactly what the page routes serve: the same
querysets (`views/encyclopedia._uma_pages`, `_card_pages`, and `Skill.objects.shown()`), so
an id here never 404s.

```json
{"umas": [100101, 100102], "cards": [20001, 30001], "skills": [100011, 200011]}
```

### `GET /game-gachas`

Every banner Global has run so far, by the game's own id, newest first (`GameGacha`,
`views/game_gacha.py`). Public, `Cache-Control: public, max-age=300`. A banner that hasn't started is
left out; one with no `starts_at` was there from launch and is listed.

```json
{"gachas": [{"id": 30151, "kind": "rate_up", "card_type": "support", "title": "2nd Anniversary Support Card Scout",
             "starts_at": "2026-12-14T22:00:00Z", "ends_at": "2026-12-20T21:59:59Z", "once_only": false,
             "pull_cost": 150, "daily_cost": 50, "featured": [30101], "banner_uma": null, "banner_support": 75}]}
```

- `kind`: `rate_up`, `paid_once`, `ticket` or `other`. `card_type`: `uma` or `support`.
- `featured` is GAME ids (`game_id` on an uma or a card). `banner_uma` / `banner_support` are the site's.
- `pull_cost` and `daily_cost` are carats, 0 where there is none.

### `GET /gacha-pools/<uma|support>/<banner id>`

Everything one of our banners can give, by name and art, with its chance (`views/gacha_pool.py`,
`calculatorapi/gacha_pools.py`). Public, `Cache-Control: public, max-age=3600`, up to about 110 KB raw and
10 KB gzipped. The planner's pull simulator asks for it when its window opens; it is never part of
`/calculator-data`. The id is the site's, the one in `banner_uma_data` / `banner_support_data`.

```json
{"pool": {"gacha": 30250, "odds": {"1": 0.775, "2": 0.18, "3": 0.045},
          "cards": [{"id": 159, "game_id": 105602, "name": "Jungle Pocket", "rarity": 3, "rate": 0.0075,
                     "image": "...", "portrait": "...", "portrait_layers": {"base": "...", "foreground": "..."}},
                    {"id": 1, "game_id": 101501, "name": "T.M. Opera O", "rarity": 3, "rate": null, "...": "..."}]}}
```

- **`{"pool": null}` when the game's files have no pool for the banner**, an ordinary answer. An unknown
  banner or kind is a 404.
- `odds` is each rarity's chance on a pull. A featured card has its own `rate`; every other card of a rarity
  shares what is left of it evenly.
- `rarity` is the pool's, since an uma not on Global yet has none on our row. `id` is null for a card
  the site has no row for; it still has its name.
- A support card has `image`, `image_borderless` and `card_type` in place of the portraits.
- On a "10 Select 2" banner the ten have no `rate`: only the player knows which two are picked.

### `GET /team-trials/rules`

Team Trials' rule tables as the game's own files give them (`views/team_trials.py`). Public,
the same for everyone, `Cache-Control: public, max-age=3600`. The Team Trials planner takes
them as a parameter; nothing on the web hard-codes a score or a rate.

```json
{
  "scores": [{"id": 19, "condition_type": 1, "condition_value_1": 0, "condition_value_2": 0,
              "score": 5000, "name": "Nose", "description": "Score obtained for winning by a nose"}],
  "bonuses": [{"id": 1, "condition_type": 1, "condition_value_1": 1, "condition_value_2": 0,
               "score_rate": 1000, "name": "Ace Bonus"}],
  "support_bonus": [{"level": 20, "score_rate": 1}],
  "evaluation_rates": [{"proper_type": 1, "proper_rank": 7, "rate": 10000}],
  "rank_steps": [{"step": 33, "group": 8, "min": 280000, "max": 284999, "carats": 500, "name": "SS3"}],
  "classes": [{"team_class": 6, "runners_per_race": 3, "class_up_range": 0, "class_down_range": 60}]
}
```

- `scores`: one row per line of a runner's race score. `condition_type` 8 is a skill firing:
  `condition_value_1` is the skill's rarity (1 white, 2 rare, 3 a 1-2★ unique, 4 and 5 a 3★+
  unique, 6 evolved) and `condition_value_2` a unique's level. A penalty's `score` is negative.
- `bonuses` and `support_bonus`: `score_rate` is hundredths of a percent (1000 is +10%). The
  Opponent Rating Bonus row's 200000 is the constant in its formula, not a rate.
- `evaluation_rates`: how much of a runner's evaluation counts toward Team Rank at each
  aptitude letter. `proper_type` 1 and 2 are distance and surface, 3 the strategy;
  `proper_rank` 1..8 is G..S; `rate` 10000 is 100%.
- `rank_steps`: `name` is what the game draws on the step's icon. It is `null` for a step the
  game has added since the list was last read, never a guess.

### `GET /team-trials/affinity`

What a lineage's affinity (the game's △ ○ ◎) is added up from, as the game's own file gives it
(`affinity.json` in the global snapshot, served whole like the rules). Public,
`Cache-Control: public, max-age=3600`. The sum is the web's; `notes/affinity-notes.md` says
which parts of it are confirmed.

```json
{
  "relations": [{"type": 301, "point": 2, "members": [1001, 1002]}],
  "ranks": [{"rank": 1, "min": 0, "max": 50}, {"rank": 2, "min": 51, "max": 150},
            {"rank": 3, "min": 151, "max": 9999}],
  "saddles": [{"id": 10, "group": 37, "type": 3, "grade": 100}]
}
```

- `relations`: each relation group's points and its members, by character id (`card_id // 100`).
  Two or three umas score the points of every group holding all of them. Only the characters
  out on Global are listed, and a group with fewer than two of them is left out; a character in
  no group is one the file doesn't know yet, not one with no affinity.
- `ranks`: the three bands, 1 △, 2 ○, 3 ◎.
- `saddles`: every win saddle, the ids a veteran's `win_saddle_id_array` lists. `group` is shared
  by the same race at another venue. `type` 3 is a single G1; `type` 0 is a title (Triple
  Crown and the like), whose `grade` is its first race's, so a G1 is told by `type`. `grade` is
  `race.grade` (100 G1, 200 G2, 300 G3), `null` if the file lacks the race.

### `GET /team-trials/sparks`

Every spark the game has (the `Spark` table), for typing a borrowed parent's sparks on a planned
runner. Public, `Cache-Control: public, max-age=3600`, ordered by id.

```json
{"sparks": [{"id": 101, "kind": "stat", "stars": 1, "name": "Speed"},
            {"id": 103, "kind": "stat", "stars": 3, "name": "Speed"}]}
```

`id` is the game's factor id (the spark's own number, then its stars); `kind` is `stat`,
`aptitude`, `unique`, `skill`, `race`, `scenario` or `carnival`.

### `/team-trials/lineups`

A player's two Team Trials lineups (`views/team_trials.py`, `team_trials_lineups.py`). Token
auth, any account. (`EARLY_ACCESS_ONLY` in the view is the switch back to early access; it is
off.) A guest's lineup is kept on their device and never reaches these routes.

| Route | Body | Answer |
|---|---|---|
| `GET /team-trials/lineups` | | `{"current": lineup or null, "goal": lineup or null, "planned_runners": [plan, ...]}`; `null` for one never saved |
| `PUT /team-trials/lineups/<kind>` | `{"races": {...}}` | the saved lineup. `kind` is `current` or `goal` |

```json
{
  "kind": "current", "updated_at": "2026-12-14T19:40:00Z",
  "races": {
    "sprint": [null, null, null],
    "mile": [
      {"uma": 12, "style": "pace", "trained_uma": 340,
       "target_score": null, "target_distance": null, "target_surface": null, "target_style": null,
       "retrain": false, "planned_runner": null},
      null,
      {"uma": 31, "style": "end", "trained_uma": null,
       "target_score": 18000, "target_distance": 8, "target_surface": 7, "target_style": 7,
       "retrain": false, "planned_runner": null}
    ],
    "medium": [null, null, null], "long": [null, null, null], "dirt": [null, null, null]
  }
}
```

- Catalogue ids only, like a PvP team: names and art come from `GET /pvp-catalogue`, veterans
  from `GET /trained-umas`.
- **Position is order.** A race's first place is its Ace. A `null` is an empty place and keeps
  the places after it where they are. Out, every race is three long; in, a race may be shorter
  or left out.
- `trained_uma` `null` is a plan: an uma the player has not trained yet. The targets are a
  score and three aptitude letters (1..8, G..S), all nullable. On the current lineup a slot
  with a veteran is saved without them.
- `retrain` (`true`/`false`) is "the same uma, stronger": her veteran trained again. It is kept
  only on the goal lineup on a slot with a veteran, and saved `false` anywhere else (dropped,
  not refused); `null` is a `400`. **Left out, it is an old tab's save** (a page loaded before
  the field), read the old way: `true` on a goal veteran with a target score, else `false`;
  and `true` on a goal veteran that keeps her plan (below), since only a stronger veteran holds
  one. Out, it is always present.
- `planned_runner` is the `key` of the plan the slot runs (below), or `null`. In, it must be
  one of the caller's plans, of the slot's race and uma; the slot then takes the plan's
  `style`, and its own `target_score` is saved `null` (the plan holds it). A plain veteran (no
  `retrain`, or any veteran on the current lineup) holds no plan: one sent is dropped. `null`
  unlinks; the plan stays on the bench. **Left out, it is an old tab's save**: each slot keeps
  the plan the lineup's old slot held in the same race, matched by the same veteran, or for a
  slot with no veteran the same uma; a number it sends as `target_score` is written to that
  plan, and a `null` leaves the plan's target alone (the tab reads a linked slot's target back
  as `null`). Nothing is refused on that path.
- **A save replaces the whole lineup.** Refused with `400 {"error": "<a sentence>"}`: one
  veteran in two places, one character twice whatever the outfit, a veteran that is not the
  caller's or not of the slot's outfit, an uma that cannot race, a fourth runner in a race, a
  plan in two places, a plan key the caller does not hold, a plan of another uma or race than
  its slot's. A refused save changes nothing.

### `/team-trials/planned-runners`

The umas a player plans for each race, with the deck and the two parents she is to be trained
with (`views/team_trials.py`, `team_trials_plans.py`; notes/team-trials-plan-2.md PR 5.2). One
list per race, shared by both lineups; a lineup slot points at one by `key`. The list comes with
`GET /team-trials/lineups`. Token auth, any account, behind the same switch. Not `/plans`: `Plan` is
the pull planner's.

| Route | Body | Answer |
|---|---|---|
| `PUT /team-trials/planned-runners/<key>` | `{race, uma, style, target_score?, note?, cards?, parents?}` | the plan: `201` created, `200` replaced |
| `DELETE /team-trials/planned-runners/<key>` | | `204`, also when there was no row; `400` while a slot holds her |
| `PUT /team-trials/planned-runners/order` | `{"race": "mile", "keys": [key, ...]}` | `{"planned_runners": [plan, ...]}`, that race's bench in its new order |

```json
{"key": "3f0c2a8e-5d1b-4c7e-9a62-1b0d7e4f9c31", "race": "mile", "uma": 12, "style": "late",
 "target_score": 21000, "note": "Wit build", "order": 0, "updated_at": "2026-12-17T09:12:00Z",
 "cards": [{"slot": 1, "support_card": 501}, {"slot": 6, "support_card": 77}],
 "parents": [{"position": 1, "uma": 31, "trained_uma": 340, "sparks": []},
             {"position": 2, "uma": 8, "trained_uma": null, "sparks": [103, 3202, 10040102, 2000101]}]}
```

- **`key` is a UUID the page makes**, unique per account, so a plan made and slotted in one
  gesture needs no wait for a server id and a retried PUT never makes a second row. Another
  account's key is just a key this one has not used.
- **A PUT saves the plan whole**: the deck and parents it sends replace the stored ones. A new
  plan goes to the foot of its race's bench (`order`). `race` and `uma` are fixed at creation
  ("A plan keeps its uma and race."). A new `style` is copied onto every slot holding her.
- **The deck** follows a PvP team's rules (`pvp_teams.check_deck`, then
  `check_cards_on_site`): up to six cards, slot 6 the borrowed one, one card a slot, no card
  twice unless it is a placeholder, every card on the site.
- **The parents**: positions 1 and 2; each an outfit that can be trained; never the runner's
  own character, in any outfit; the two parents never one character (two outfits, or one twice); a linked
  `trained_uma` is the caller's own veteran of that outfit; one veteran is never both parents.
- **A borrowed parent's `sparks`** (one with no `trained_uma`) are the ones the player typed,
  as factor ids from `GET /team-trials/sparks`: each spark once at one star level, at most one
  blue (`stat`), one pink (`aptitude`) and one green (`unique`, her own outfit's), up to 30.
  Refused on a linked veteran, whose sparks are read from her game data. Always a list on the
  way out. A parent sent **without** the key (a page older than the field) keeps the sparks she
  had when she is the same outfit in the same place; `[]` clears them.
- **`note`** is the player's own text about her, up to 1,000 characters (notes/team-trials-plan-3.md,
  T13). A planned uma's note is her plan's; a veteran's is on the veteran (`/trained-umas`).
  Always a string on the way out. A PUT **without** the key (a page older than the field) keeps
  the note the plan holds; `""` clears it; a new plan without one starts blank. It reaches no
  route but the owner's own.
- **Refused** with `400 {"error": "<a sentence>"}`, changing nothing: the rules above, a 31st
  plan in one race (a full bench can still be edited), and a DELETE while a slot in either
  lineup holds her ("Take her off the lineup first.").
- **The order PUT** is forgiving: a key the race does not hold is skipped, a repeated key
  counts once, and a plan it leaves out follows the listed ones in its old order.

### `/team-trials/weeks`

A player's Team Trials weekly log (`views/team_trials.py`, `team_trials_weeks.py`): one row a
week, the week's best match. Token auth, any account, behind the same switch as the lineups.

| Route | Body | Answer |
|---|---|---|
| `GET /team-trials/weeks` | | `{"this_week": "2026-12-14", "weeks": [...]}`, newest first |
| `PUT /team-trials/weeks/<monday>` | `{best_score, class_name?, races_won?, matches?, top_uma?, top_score?, ended?, note?}` | the saved week |
| `DELETE /team-trials/weeks/<monday>` | | `204`, also when there was no row |

```json
{ "week_start": "2026-12-07", "class_name": "Class 6", "best_score": 512640, "races_won": 5,
  "matches": 5, "top_uma": 41, "top_score": 43110, "ended": "stayed", "note": "Swapped the Mile Ace",
  "updated_at": "2026-12-14T19:40:00Z" }
```

A PUT replaces the row with what it sends, except `note` (the player's own text about the week,
up to 1,000 characters): **left out, the row keeps its note** (a page older than the field, or a
save of how the week ended), and `""` clears it. A stored match counted into the week never
touches it.

- **A week is named by its Monday** (UTC), the day whose 15:00 reset opens it, as
  `YYYY-MM-DD` in the URL. `team_trials_weeks.week_start()` is the one place a moment becomes
  a week: Monday 14:59 UTC is still last week's. `this_week` is the week running now, so the
  page never works the reset out for "today" itself.
- **A PUT replaces the week's row.** Only a week's best match counts toward the class, and
  which of two matches is the better one is the page's to decide before it sends
  (`utils/teamTrialsWeeks.ts`); `matches` is how many were logged, the best one included.
- `ended` is `up`, `stayed`, `down` or `""` (still running, or not said). `top_uma` is a
  catalogue id, the best match's highest scorer.
- Refused with `400 {"error": "<a sentence>"}`: a day that is not a Monday, a week that has
  not started or is before the game, an ending for the week still running, a top runner that
  cannot race, an address that is no date.

### `/team-trials/matches`

A player's stored Team Trials matches, read from umadump files in their browser, for a runner's
figures over many matches (`views/team_trials.py`, `team_trials_matches.py`). Token auth, any
account, behind the same `EARLY_ACCESS_ONLY` switch as the lineups. A guest has no stored matches.

| Route | Body | Answer |
|---|---|---|
| `GET /team-trials/matches` | | `{"matches": [...]}`, the newest 500, newest first |
| `POST /team-trials/matches` | `{"matches": [match, ...]}`, 1 to 50, 60 requests an hour | `{"matches": [{id, played_at, new}], "weeks": [week, ...]}` |
| `DELETE /team-trials/matches/<id>` | | `204`, also when there was no row; its week stays as it is |
| `GET /team-trials/matches/skills` | `?since=YYYY-MM-DD`, optional | `{"runners": [{import_key, card, race, skills: [[id, fired, of], ...]}]}` |

```json
{ "played_at": "2026-12-15T09:15:00Z", "score": 905945, "victory": 26829, "races_won": 4,
  "won_races": ["sprint", "mile", "long", "dirt"], "support": 1229, "class_name": "Class 6",
  "counted": false,
  "runners": [{ "race": "sprint", "position": 1, "card": 100601, "import_key": 7001,
                "style": "front", "place": 1, "score": 45000, "base": 36000,
                "skills": [[200012, 1]], "fired": [200012] }] }
```

- **`played_at` is the match's address**: posting it again updates the match (its runners
  replaced). `new` in the answer says which were new to the account.
- **A new match counts into its week once** (matches + 1, the best and its top runner raised
  when beaten, a tie keeps the row), oldest first. A match seen before only raises the best. A
  match sent with `counted: true` (the page logged it before this route) is stored and not
  counted. A match never starts a week that is not counted, and a week is never rebuilt from
  stored matches. `weeks` is every week row the save changed, in the `/team-trials/weeks`
  shape.
- **An account keeps its newest 1,000** (`team_trials_matches.MATCHES_KEPT`). A save past that
  deletes the oldest for good, and their weeks keep the counts. On a full account a match older
  than all it keeps is not stored or counted: it is answered `id: null, new: false`.
- **Past 60 saves an hour** (`MatchSaveThrottle`; reads are not counted): `429 {"error": "<a
  sentence with the wait>"}` with `Retry-After`, nothing saved.
- **The server links**: `card` is the outfit's game id and `import_key` the veteran's; the
  answer's runners carry `uma` and `trained_uma` (the caller's own veterans only), `null`
  when the site has no such row. `style` may be `""`.
- `score` is the game's total with the Victory line; a runner's `score` is hers as the game
  shows it, `base` before bonuses. `skills` (`[id, level]` pairs) and `fired` are stored and
  not sent back here; `/team-trials/matches/skills` sends them as a tally.
- GET's match also carries `id` and `week_start`; its runners are in the game's race order,
  Ace first: `{race, position, card, uma, trained_uma, import_key, style, place, score, base}`.
- **The skill tally** (`GET /team-trials/matches/skills`), for the race page's "fired in 4 of
  6": per veteran (`import_key`) and race, over the same newest 500 matches, each skill she
  carried as `[game id, fired, of]`, `of` the matches she carried it in. A match where no
  runner fired anything had no readable replay and is left out; a runner with no
  `import_key` is left out; a fired id she does not carry is ignored. One query.
  **`since`** keeps only the matches, of those 500, whose `week_start` is that day or later, for
  the page's choice of recent weeks (it narrows its averages from the list by the same rule). Left
  out, all 500 count; a day whose week has not started answers `{"runners": []}`; anything that is
  not a date, blank included, is `400 {"error": "That is not a date."}`.
- Refused with `400 {"error": "<a sentence>"}`, nothing saved: a match from a week that has
  not started or is before the game, the same `played_at` twice, two runners in one place,
  more than 50 matches, a place past 12.

### `GET /pvp-catalogue`

The team builder's catalogue (`views/pvp_catalogue.py`). Public, the same for everyone, and
**cached** in `pvp_catalogue_cache.py` (`CACHE_KEY`, TTL 300, dropped by any
save or delete of an Uma, SupportCard, Skill, SkillAlias, CharacterNicknames, UmaSkill or SupportCardSkill; the same
one-process caveat as `/calculator-data`). About 910 KB raw, 105 KB gzipped; the client
fetches it once, when a picker first opens. Beside `umas`, `support_cards` and `skills` it
carries `character_colours`: `{"1006": ["#3A7AD2", "#ECE7E7"], ...}`, every character's two
colours from the game files, looked up by an uma's or a card's `character_id`, and
`skill_count`, how many skills `GET /skills` lists (JP-only ones included), for the
Encyclopedia's Skills tab, and
`character_nicknames`: `{"1007": ["Golshi", ...]}`, the names the team typed for a character
(`CharacterNicknames`), which every uma and card search matches by `character_id` and nothing
shows. A character with none is absent. Never on an uma's or a card's own row, or on any
`/encyclopedia/*` payload (those are embedded in prerendered pages). `/calculator-data`
carries the same map as a top-level key for the planner's, Timeline's, Legend Races' and
Selectors' searches, which is why its cards carry `character_id` and `/umas` and the legend
races' umas carry `game_id`.

An uma's `trained_icon` (`Uma.trained_icon`, notes/team-trials-plan-2.md PR 3) is the game's
own portrait already inside its gold (or silver) horseshoe frame, or `null` until linked. Only
the Team Trials page draws it, in place of its drawn ring, so this is the one route that sends it.

`placeholder_umas` holds the stand-ins a team slot may hold ("NPC uma", `Uma.is_placeholder`),
`[]` until the row exists: an uma's fields with `placeholder: true`, and null `game_id`,
`character_id` and aptitudes and no skills. They are never in `umas`.

```json
{ "umas": [{"id": 41, "name": "Maruzensky", "game_id": 100101, "image": "url", "portrait": "url",
            "portrait_layers": "object | null", "trained_icon": "url | null", "title": "string",
            "rarity": 3, "running_style": 1, "character_id": 1004, "is_variant": false, "on_global": true, "in_gacha": true,
            "apt": {"turf": 8, "dirt": 1, "short": 6, "mile": 8, "medium": 7, "long": 4,
                    "front": 8, "pace": 5, "late": 2, "end": 1},
            "growth": {"speed": 20, "wit": 10},
            "skills": [{"skill": 210, "source": "unique", "level": 1}]}],
  "support_cards": [{"id": 302, "name": "Kitasan Black", "game_id": 30086, "image": "url",
                     "image_borderless": "url | null", "card_type": "speed",
                     "rarity": 3, "title": "[Fire at My Heels]", "character_id": 1068,
                     "group_members": [], "on_global": true, "in_gacha": true, "placeholder": false,
                     "released_at": "2026-03-12T00:00:00+00:00",
                     "gold_types": ["recovery"],
                     "skills": [{"skill": 88, "source": "hint"}]}],
  "skills": [{"id": 88, "name": "Groundwork", "description": "string", "image": "url | null",
              "rarity": 1, "tier": 1, "group_id": 2001, "cost": 120,
              "game_id": 200061, "version": "○ white", "availability": "global",
              "other_names": ["Ground Work", "下準備"]}] }
```

**`gold_skills` is only on a card that is not out on Global** (`on_global` false), whose `skills`
is always `[]`: the gold skills it will give, hints before events, each once, `[]` when it gives
none. Whole rows, since most are not in `skills` above, which stays Global only. `name` is the
shown name (Global's, else UmaTL's, else the Japanese one) and `uses_translation` says when to
credit UmaTL. The Team Trials planner's card picker and deck draw them.

```json
"gold_skills": [{"id": 910, "game_id": 203011, "name": "Clean Sweep", "image": "url | null",
                 "rarity": 2, "tier": 2, "version": "◎ gold", "is_evolved": false,
                 "availability": "jp", "cost": 170, "uses_translation": true}]
```

Two fields are for the Encyclopedia's list filters. An uma's `growth` holds only the stats with a
growth bonus, in percent (`{}` when every one is 0, `null` when not imported). A card's
`gold_types` is the kinds of gold skill it gives, each once, as `GET /skills`' `type` keys
(`skill_types.py`): on every card, out on Global or not, and counting a gold not on Global yet.

A skill's `other_names` (`Skill.search_names`) are every name a search should match besides
`name`: UmaTL's when global's is shown, its aliases (old names, and GameTora's names, which
are never displayed), and the Japanese name.

`in_gacha` (umas and cards) is false for one only events or the story give away, which no banner
has ever had in its pool (`outside_gacha.py`, from the game's file). The Collection's Pulls tab
leaves those out of its search.

`umas` is `Uma.trainees()` (no casual outfit, no NPC); `support_cards` is every card
with art. `released_at` is `SupportCard.global_release_at`, null for a card not out on Global: the
Collection's and the Encyclopedia's Release date sorts read it, and selectors never do. A card's
`character_id` is the game's 4-digit character (null when unknown), the same number an uma's
`game_id` starts with; the Encyclopedia's search matches it. `skills` holds skills on global only, and a uma's or card's skill link to any
other skill is left out. Each says so in `availability`: `global`, or `announced` for one coming to
Global and not out yet (guides for upcoming events name those), which the course map's skill search
leaves out. Aptitudes are 1..8 = G..S, `null` when not imported. A uma's
`source` is `unique` / `innate` / `awakening` / `evolved` (`level` means different things
per source, `models/uma_skill.py`); a card's is `hint` / `event`. `on_global` (umas and cards): out
on Global right now, by `global_release.py`: a confirmed global banner has started, or the game's
own release date has passed. A row that isn't out has `skills: []`. The builder uses it for cards
on no banner, which have no release date.
`group_members` names the umas a group card stands for (`[]` on any other card); the
builder's deck rules count it as a card of each of them. A card's `image_borderless` is the
game's texture with no frame or type icon (`support_cards_borderless/`), which the site frames
itself (`FramedCard`); it is `null` until uploaded and never falls back to `image`, whose
picture has a frame of its own. The guide's deck cards (`GET /pvp-guides/<kind>/<event_id>`) carry
it too. `game_id` (all three) is what the game-file imports match on; a skill's `version` label
(`○ white`, `◎ white`, `◎ gold`, `evolved`: `Skill.version_label`) is for the guide editor's pickers.

### Who gets what on `/rankings/*`

Since 2026-12-02 (notes/rankings-public-plan.md) every route below answers **anyone**,
guests included (`AllowAny`, `RankingsThrottle`: 600/hour per guest IP, 1200 per account).
Early access gets the payload described under each route. Anyone else gets the same route
cut where the page's "Show all" sits, tagged `"limited": true` (`rankings_public.py`): each
list's top 10 (Pull plans and the favourites wall: 20) after the rows the page can't draw,
`previous` holding only the sent rows at their old index (null elsewhere), and a `lookup` of
the rows an opened row reads. Each limited answer is an allow-list (`rankings_public.SENT` /
`LEFT_OUT`, tested). One URL, two answers, so every route sends `Cache-Control: private`
and `Vary: Authorization`.

### `GET /rankings/guides`

The Rankings page's Guide rankings tab (`/app/rankings`, `views/rankings.py`): every pick in
the published guides, which the client counts (`utils/guideRankings.ts`), for early access.
**A free reader never gets the rows** (most are Supporters-only decks): the server counts by
the same rules (`rankings_guides.py`, kept in step by `tests/fixtures/guide_rankings_parity.json`)
under the reader's query string, `events` (the client's calendar order, refs like `cm-21`),
`kinds`, `scenarios` (ids and `none`), `styles`, `tiers`, `types` (each absent = every box,
present = exactly those), `window` (3, 5 or 10) with `from`, and `lens` (`overall`, a card
type, `umas`). The answer: `scenarios`, `guided` and `unset` (event refs), `guide_scenarios` (each guided
event's scenario id, `null` when unset: the page's opening scenario boxes), `menu_counts` (the
filter menus' counts over every guide), `counted_events`, `decks`, `scenario_count`,
`lens_counts`, the top 10 `cards` (overall, for the search's places), `lens_cards` (under the
lens) and `umas`, each with its totals by
event, strategy and tier and its `usage` per counted event (never the deck rows), and
`previous` (sparse). A card's figures count decks; **an uma's count the stars the guides gave
her** (since 2026-12-27, times recommended before): `stars` is her score, `share` her part of
every star counted, and `by_event`, `by_style` and `usage` add stars. `picks` (how many guides
and strategies name her) is no longer the score; it is sent for a page loaded before the switch. Under `FREE_MIN_DECKS` (30) counted decks it says `too_narrow` and sends
no rows: one strategy, one tier and one guide is one deck. About 4 ms a request on prod's
51 guides. **Built at most once every half day** and never invalidated
(`rankings_cache.py`, the `rankings` cache alias); `generated_at` says when. Four queries on
a miss, gzipped.

**Shares, never a count of people** (owner, 2026-10-28; `rankings_shares.py`): every
route but `guides` (editors' content) is built with counts, which the week's snapshot keeps,
and SENT as shares from 0 to 1, rounded to the whole percent (`0.001` for a sliver under
half a percent, the page's "<1%"). No payload says how many players, planners, saved teams,
races or buyers there are. A test walks every payload for a count key
(`SharesNeverCountsTests`).

**Every `/rankings/*` payload carries `previous`**: its lists as they stood at the start of
the week (`RankingsSnapshot`, rotated by the first rebuild after Monday 00:00 UTC), or null
before a first snapshot exists. For `guides` it is `{"generated_at", "guides": [...]}` (the
rows, so the client counts them under its filters); for the rest the ranked ids in order,
`{"generated_at", "umas", "cards", "runs"}` (PvP; `runs` as `"<uma>-<style>"`, ranked from
100 races), `{"umas", "cards"}` (gallery), `{"banners"}` (pull plans, `"<type>-<id>"` by
planners), `{"favourites"}` (players) or `{"umas", "sprint", "mile", "medium", "long", "dirt"}`
(Team Trials, uma ids).

```json
{ "generated_at": "2026-10-27T20:15:03.120000+00:00",
  "scenarios": [{"id": 12, "name": "Trackblazer"}],
  "guides": [
  { "kind": "cm", "event": 22, "scenario": 12,
    "cards": [{"card": 12, "deck": 310, "style": "front", "tier": "whale", "role": "main"}],
    "umas": [{"uma": 41, "style": "front", "stars": 3}] }
] }
```

`deck` is the deck's id, so the client can count decks (a card's share). `scenarios` lists only the scenarios some published guide names, in JP release order; a
guide's `scenario` is null when the editor hasn't set one. `tier` is `beginner` / `standard` /
`whale` from the deck's label, `honorable` for a label starting "honorable mention" (any
case), else `other` (one-off decks). `role` is `main`, `borrow` (counted like a main pick,
owner) or `alt` (an alternative, shown but not counted). Placeholder cards, note-only slots
and drafts are never sent; past events are, and the client picks the window.

### `GET /rankings/gallery/<kind>/<event_id>`

The Rankings page's PvP tab reads its post count and each uma's share of the posts: one
event's visible gallery posts (`gallery.visible_posts()`), counted on the server. Same
half-day cache as `/rankings/guides`; 404 for an unknown event or kind (`cm` / `loh`).
A limited answer carries `posts`, `decks` and the `umas` rows of the umas
the PvP tab's limited answer shows, nothing else.

```json
{ "generated_at": "2026-10-27T20:15:03.120000+00:00", "posts": 143, "decks": 429,
  "umas": [{"uma": 41, "share": 0.84, "styles": {"pace": 0.49, "end": 0.35}}],
  "cards": [{"card": 12, "share": 0.93, "borrowed": 0.05}],
  "trios": [{"umas": [41, 52, 77], "share": 0.08}] }
```

Posts are public (the post page shows them), so `posts` and `decks` stay counts. An uma's `share` is of every post (a team never repeats a character),
each style's of every post too; a card's of every full deck (`decks`), `borrowed` of the card's
own decks. The counting is `views/rankings.count_teams`, shared with the PvP tab, and the shares
`rankings_shares.team_shares`. Only a team of three counts, and of its decks only those with six
cards, never a debuffer's (her uma and style still count). A card counts once per deck, the
borrowed card (slot 6) included and counted apart; placeholder cards never count, nor does a
stand-in uma or her deck (the team still does). Most first,
ties by id. `trios` is the top ten exact three-uma teams (sorted ids,
any styles).

### `GET /rankings/pull-plans`

The Rankings page's Pull plans tab: the admin analytics' Popular banners tables and demand
by month (`analytics/banners.py`), half-daily like every `/rankings/*` route. Open to
everyone since 2026-12-02 (guide editors only before, the Raptive gate). A limited answer
follows `?type=uma|support|step_up` (else every type), `?sort=date|planners` (default
`date`) and `?ended=1`: `banners` is the first 20 under them (`pull_plan_rows`, the port of
the client's `pullPlanRows`, kept in step by `tests/fixtures/pull_plan_rows_parity.json`),
`band` the figures the page reads from every banner (`ahead`, `most_planned`, and `leader`,
the largest share under the filters), and `demand` whole.

```json
{ "generated_at": "...",
  "banners": [{"type": "uma", "unit": "pulls", "id": 88, "name": "Gentildonna",
               "start_date": "...", "end_date": "...", "predicted": true, "status": "upcoming",
               "share": 0.36, "average": 165.0, "median": 150,
               "spread": {"edges": [0, 100, 133, 134, 200, 201], "shares": [0.1, 0.12, 0.3, 0.14, 0.27, 0.07]},
               "also": [{"type": "support", "id": 90, "name": "Kitasan Black", "share": 0.36}]}],
  "demand": [{"month": "2026-11", "share": 0.4}, {"month": "Later", "share": 0.1}] }
```

`type` is `uma`, `support` or `step_up`; a step-up's figures are **steps** and a guaranteed
scout's are **scouts** (`unit`), never pulls. A Stamp Banner is a `step_up` too, in `pulls`. A paid banner an editor hid is not sent. A banner's `share` is of everyone with any banner in their active plan, each once
(that total is never sent, nor a banner's total pulls: over its median it would give its
planners away). Staff are left out and only active plans count; an implausible pull count
still counts its planner but not the figures. Pulls count the ones already made
(`number_of_pulls + pulls_already_made`), so a running banner's figures don't sink as people
pull; steps never do. Every banner anyone plans is sent, ended ones
included (`status`). `spread` is each planner once by what they plan there, as shares of the
planners with a sane figure, in buckets that start at each edge (the last is open). The
edges depend on the banner's kind and sit on what people plan: uma `[0, 100, 133, 134, 200,
201]`, support `[0, 200, 201, 400, 401, 600]`, and a step-up's are STEPS `[0, 5, 6, 10, 11,
15]` (a round is five). A bucket one wide (`133`, `200`) is that exact number
(`rankings_figures.EDGES`). `also` is the three running or upcoming
banners most often in the same plans, as a share of this banner's planners
(`rankings_figures.PlanFigures`). `demand` is each month's share of every planned pull,
by the month a banner ends: this month and the next seventeen one by one, then `Later`
(`PULL_PLAN_DEMAND_MONTHS`). The client draws six months, then quarters, then Later.

### `GET /rankings/pvp/<kind>/<event_id>`

The Rankings page's PvP tab for one event, same half-day cache as every `/rankings/*`
route; 404 for an unknown event. A limited answer cuts built umas and cards, What wins
(ranked rows first, then thin ones, ten in all) and What beats players to ten, trios to
five, with `lookup.runs` (a shown built uma's other CM Runs rows) and `lookup.umas` (a What
wins uma's build shares). `built` is **every finished saved team**
(`PvpTeam` with three umas, posted or not, staff out) by the gallery route's rule and shares
(`count_teams`, `team_shares`), without the gallery's `posts` and `decks`. `runs` is CM Runs per uma and
strategy: a runner ran every race of her ticket that has a result and won those whose
winner is her spot; skipped tickets and staff never count, and a ticket with a win nobody was
named for (`winner: 9`) counts only in the places and `beaten_by`.

```json
{ "generated_at": "...",
  "built": {"umas": [{"uma": 41, "share": 0.29, "styles": {"pace": 0.17}}],
            "cards": [{"card": 12, "share": 0.22, "borrowed": 0.03}], "trios": [...]},
  "runs": [{"uma": 41, "style": "pace", "rate": 0.32, "marks": 3, "ranked": true,
            "avg_place": 2.4, "top3": 0.8}],
  "beaten_by": [{"uma": 77, "share": 0.43}] }
```

`runs` holds a win `rate`, never races or wins (`rankings_shares.run_shares`): only rows
from 20 races (`MIN_RACES`), `ranked` from 100, in order (ranked best rate first, more races
breaking a tie, then the rest most races first). `marks` is how much to trust the rate: 1
from 20 races, 2 from 100, 3 from 300. `avg_place` (one decimal) and `top3` (the rate of
1st to 3rd finishes) count only the races she has a place in (places are optional), and
are null under 20 such races.

`beaten_by` ("What beats players", `rankings_shares.beaten_by_shares`) is each uma's share
of the event's NAMED losses (a loss whose `lost_to_uma` is set), most first: empty until
the event has 20 named losses, and a row only from 5 (`BEATEN_BY_MIN`). Neither the losses
nor their total is sent. A payload cached before this field existed lacks it; the client
reads a missing `beaten_by` as empty.

### `GET /rankings/players`

The Rankings page's Players tab, same cache (a limited answer: the favourites cut to 20,
the rest whole): the admin analytics among engaged
accounts, staff out, as shares of them (that total is never sent). `favourites` (uma id,
`people`: a COUNT, the one list that sends one, by the owner's call of 2026-11-13), `ranks` (Team Trials and club rank: the share who set one, and each rank's share of
them, no "Not set" row), `income` (the share with each income option on, and `default_on`:
where a new account starts), `budget` (per Team Trials class, highest first: the MEDIAN
carats held and pulls planned (already made ones included), a class of one never shown), `selectors` (per campaign
selector: `buyers` of every player, `picked` of the buyers, the top five picks, each
`{"uma": id}` or `{"card": id}` with its share of the pickers, and `status`: `on_sale` /
`upcoming` / `past` from the campaign's derived dates, with `end_date`).

```json
{ "generated_at": "...",
  "favourites": [{"uma": 41, "people": 12}],
  "ranks": [{"label": "Team Trials", "share": 0.75, "rows": [{"name": "Class 6", "share": 0.38}]}],
  "income": [{"key": "daily_carat", "label": "Daily Carat Pack", "share": 0.42, "default_on": false}],
  "budget": [{"name": "Class 6", "carats": 24000, "pulls": 150}],
  "selectors": [{"campaign": "1st Anniversary", "label": "SSR Uma Selector", "buyers": 0.05, "picked": 0.75,
                 "top": [{"uma": 41, "share": 0.2}], "status": "on_sale", "end_date": "..."}] }
```

### `GET /rankings/team-trials`

The Rankings page's Team Trials tab, same cache and the same two answers (a limited answer:
the most-run list cut to 20, each race's umas and Aces to 10): who runs where in the saved
Team Trials lineups, from `analytics/team_trials.tally`, the staff dashboard's own figures.
Current lineups and linked runners only, staff out; a slot with no veteran is a plan and is
not counted. Shares are `rankings_shares.team_trials_shares`.

This route follows the planner's switch (`views/team_trials.EARLY_ACCESS_ONLY`, off). Turned
on, it answers `403` with the planner's own `{"error": ...}` to a guest or an account without
early access, as the lineup routes do.

```json
{ "generated_at": "...", "floor": 30, "needs": 0,
  "umas": [{"uma": 41, "share": 0.62}],
  "by_race": [{"race": "sprint", "needs": 0,
               "umas": [{"uma": 41, "share": 0.48}], "aces": [{"uma": 41, "share": 0.31}],
               "styles": {"front": 0.41, "pace": 0.33, "late": 0.18, "end": 0.08},
               "spread": 0.57}] }
```

`umas` is an uma's share of every lineup with a runner, in any race. A race's `umas` and
`aces` are out of the lineups with a runner in THAT race, its `styles` out of its runners,
and `spread` is the share of its three-runner lineups that run three different strategies
(null under 30 such lineups). `by_race` is always the five races in the game's order.

**The floor** (`TEAM_TRIALS_RANKINGS_FLOOR`, 30 lineups, the Guides tab's figure): a list
from fewer lineups is not sent, and `needs` says how many more it waits for, at the top for
`umas` and per race. That is the one figure here that is not a share. Last week's order of
a list that stood under the floor is not kept in `previous` either
(`rankings_snapshots.ranked_lists`). No Team Rank figure: the rating sum lives in the web
app (`utils/teamTrialsRating.ts`).

**Across every player** (`analytics/team_trials_sitewide.py`, owner 2026-12-17; no floor):
each race also carries, and the top level carries for every race together,

```json
"scores":  [{"uma": 41, "average": 8412, "marks": 2, "ranked": true}],
"skills":  [{"skill": 310, "rate": 0.62, "carried": 0.4}],
"cards":   [{"card": 88, "share": 0.71}],
"parents": [{"uma": 12, "share": 0.33}]
```

plus `by_uma: [{"uma", "cards", "parents"}]` at the top (each uma's own veterans, her top 6
cards and 4 parents). `scores` (per race only) is each uma's average score in stored matches,
the game's figure with bonuses, whole points; from 10 runs she is `ranked` and sorted by
average, thinner rows follow most runs first, and `marks` is 1, 2 (10 runs) or 3 (50 runs).
A skill's `rate` is its fires out of the runners carrying it, `carried` its share of runners,
counting only races of a match with a replay (a race whose three runners fired nothing reads
as no replay). A card's `share` is out of the fielded veterans with a deck, a parent's out of
those with a lineage; a fielded veteran is one on a non-staff Current lineup or in a stored
match, counted once. Every id is the site's. The limited answer cuts each list to 10 after
what the page can't draw, and `by_uma` to the umas of the race lists it sends.

### `/pvp-teams`

A signed-in player's teams (`views/pvp_team.py`, rules in `pvp_teams.py`). All
`IsAuthenticated`; a guest's teams stay on the device. Every id goes through
`pvp_teams.get_owned_team()`: somebody else's team is `404 {"error": "Team not found"}`,
the same as one that does not exist.

| Route | Body | Returns |
|---|---|---|
| `GET /pvp-teams` | | every team, every event, oldest first |
| `POST /pvp-teams` | `{kind, event, name?, members?, notes?}` | `201` the team |
| `GET /pvp-teams/<id>` | | the team |
| `PUT /pvp-teams/<id>` | `{members, notes?}` | the team, plus `tickets_followed` (how many unraced CM Runs tickets took the new lineup). Replaces every member and card in one transaction; `notes` left out = unchanged |
| `PATCH /pvp-teams/<id>` | `{name?, is_focus?}` | the team. `is_focus: true` moves the account's one pin here; `false` clears it |
| `DELETE /pvp-teams/<id>` | | `204` |

A team, both ways (catalogue ids only):

```json
{ "id": 5, "kind": "cm", "event": 12, "name": "", "is_focus": false,
  "notes": [{"text": "Pull Kitasan", "color": "yellow"}],
  "members": [{"position": 0, "uma": 41, "style": "front", "is_debuffer": false, "trained_uma": null,
               "cards": [{"slot": 1, "support_card": 302}, {"slot": 6, "support_card": 88}],
               "parents": [{"position": 1, "uma": 12, "trained_uma": null, "sparks": [103, 3202]},
                           {"position": 11, "uma": 40, "trained_uma": 7, "sparks": []}]}],
  "updated_at": "ISO8601", "post": null }
```

`post` (out only) is the public id of the gallery post copied from this team, or `null`.
`trained_uma` is the member's linked veteran (`/trained-umas`), or `null`; left out on the way
in means none. It must be the caller's own veteran of the member's own outfit, else `400`.
A gallery post never carries it, nor a parent's. `is_debuffer` marks the team's debuffer (any number of
members may be one); left out on the way in means no. Posting a team needs six cards for
every member but a debuffer, whose deck is optional (`gallery.snapshot_from_team`). A post's
snapshot member, its feed row's `umas` entry and a copy carry `"is_debuffer": true` only for
a debuffer; a missing key means no (posts from before the flag have none).

`parents` are the ones planned for that member, one flat list: `position` 1 and 2, then 11 and
12 (parent 1's own two), 21 and 22 (parent 2's). `trained_uma` is the caller's veteran of that
outfit or `null`; `sparks` are game ids (`GET /team-trials/sparks`) typed for a parent who isn't
one, at most 30. Out, always a list. In, **a member without the key keeps the parents that uma
has on the team** (a tab older than the field), and `[]` clears them; `null` is a `400`. The
refusals are a Team Trials plan's (never her own parent, never one character twice, the spark
rules), again one level down, plus a grandparent with no parent above her and anybody under a
veteran from the game (`parents.py`). A parent edit moves no CM Runs ticket.

`kind` is `cm` or `loh`. `style` is `runaway` / `front` / `pace` / `late` / `end`. A draft
may leave positions and slots empty (no entry). **`400 {"error": "<one sentence>"}`**,
written for the player, for: an unknown event, more than 3 umas or 6 cards, two members in
one position or two cards in one slot, the same uma twice (a stand-in from
`placeholder_umas` may repeat, and takes no `parents`), **two outfits of one character**,
a casual outfit or an NPC, the same card twice in one deck (borrow slot included; a
placeholder card may repeat), an unknown uma or card, more than 10
notes, a note over `limits.pvp_note_length` ("Keep notes to 1,000 characters.") or an unknown
colour (`yellow` / `pink` / `blue` / `green`), and creating a sixth team for one event (`PVP_TEAM_CAP_PER_EVENT`; a save to an
existing team is never refused for it). A refused `PUT` leaves the team as it was.

**Long notes after a pledge ended** (`note_limits.py`, "A PvP TEAM'S NOTES"): a note over the
limit is kept while it is no longer than one the team holds, whatever order the notes are sent
in. A team with a note over 1,000 characters also carries a **`note_pass`**, signed for its owner.
Send the team's latest one back with a `PUT` (Undo can then bring back a note already erased) and
with the `POST` of a duplicate. Without it, only what the team holds counts.

### `/pvp-runs`

A signed-in player's logged CM / LoH results, for the PvP page's CM Runs view
(`views/pvp_run.py`, rules in `pvp_runs.py`). All `IsAuthenticated`, and account only: a
guest has no device copy. A run is addressed by its **slot**, never an id, so an
auto-save is idempotent; every query is scoped to the caller.

| Route | Body | Returns |
|---|---|---|
| `GET /pvp-runs` | | every run the caller logged in every event, grouped by event (the Collection's CM history); each run names its `kind` and `event` |
| `GET /pvp-runs/<kind>/<event_id>` | | every run the caller logged for the event, days first, then the final |
| `PUT /pvp-runs/<kind>/<event_id>/day/<d>/ticket/<t>` | `{runners?, races?, note?, skipped?, team?}` | the run. Creates it on the first save; replaces its runners and races after. `team`: the caller's team it was filled from; left out keeps the link, `null` drops it |
| `PUT /pvp-runs/<kind>/<event_id>/final` | `{runners?, races?, finals_league?, round_two_group?, missed_finals?, finals_group?, placement?, note?}` | the run. `finals_league` (`graded` / `open`), `round_two_group` (`A` / `B`) and `missed_finals`: a Champions Meeting only; left out keeps what is stored, `""` (or `false`) clears it. On LoH this is the Top 96: `{runners?, placement?, note?}`, no races |
| `DELETE` either path | | `204`, also when nothing was logged there. A final that holds a league, a Round 2 group or a missed Finals keeps those and loses the rest |
| `PUT /pvp-runs/<kind>/<event_id>/slots` | `{slots: [{stage, day?, ticket?, run}]}` | the event's runs afterwards, as the `GET` returns them. Writes or clears many slots, all or nothing (below) |

A run, out (a `PUT` body is the part the URL does not already say):

```json
{ "kind": "cm", "event": 21, "stage": "day", "day": 1, "ticket": 2,
  "finals_league": "", "round_two_group": "", "missed_finals": false,
  "finals_group": "", "placement": null, "note": "", "skipped": false, "team": 7,
  "runners": [{"position": 0, "uma": 41, "style": "front", "is_debuffer": false, "trained_uma": null}],
  "races": [{"race": 1, "winner": 0, "places": [{"position": 0, "place": 1, "loss_reason": ""}], "lost_to": null, "lost_to_style": ""},
            {"race": 2, "winner": null, "places": [], "lost_to": 61, "lost_to_style": ""}],
  "updated_at": "ISO8601" }
```

`finals_league`, `round_two_group` and `missed_finals` ("did not qualify") are about the whole
Champions Meeting and live on its final, so a player can answer them on Day 1: the first two
don't count as logged (the final still follows its team), a missed Finals does. A missed Finals
with a race, a group or a placement is a `400`.

A runner's `trained_uma` is the veteran that ran, under the same rule as a team member's.
`is_debuffer` (left out = no) is copied from the team like the style, and is part of the
lineup a followed ticket compares: a ticket that changes it lets go of its team.
`places` are where the player's umas finished, 1st to 9th in a CM and 1st to 12th in a
League of Heroes (`PVP_RACE_RUNNERS`; the client adds a LoH's points up from them), each
optional: no two share a place, the winner is 1st when placed, and a loss has
none of them 1st. `lost_to` is the uma that won a loss (catalogue id), or null; only a loss
has one. `lost_to_style` and `loss_reason` come from "Fill from replays" and are blank on a
race logged by hand. **A race whose PUT leaves `places` or `lost_to` out keeps what is stored**
(while it still agrees with the race as sent), so a tab on an older build never wipes them.

`winner` is the `position` of the player's uma that won, `null` for a loss; a race that is
not in the list has not been run. **`9` is a win whose uma the player didn't name**, on a
Champions Meeting's day ticket with umas on it only: the Finals, a League of Heroes and an empty
lineup refuse it. It goes with any places but a 1st, and not with every uma placed. `skipped: true` (a day's ticket only) is the player saying
the races not in the list never will be: with none listed the ticket went unused, with some
they stopped after those. A `PUT` without it un-skips, which is how a player who was only
slow to type takes it back. Slots: CM days 1..4 with tickets 1..4, plus the final;
LoH days 1..6 with tickets 1..5, plus the Top 96 (`PVP_RUN_DAYS` / `PVP_RUN_TICKETS`). A LoH
ticket can be saved for later, so its `day` only groups the 30 tickets. An
unknown kind, event, day or ticket is **`404`**. **`400 {"error": "<one
sentence>"}`** for: more than 3 runners or two in one spot, the team rules on the lineup
(the same uma twice unless a stand-in, two outfits of one character, an unknown uma; shared through
`pvp_teams.check_lineup`), more than 5 races (1 in a final) or the same race twice, a
winner in a spot with no runner, a league, group or placement on a day's ticket, a league or
group on a League of Heroes, a placement
outside 1..3 (a LoH Top 96: 1..1,000,000, since every player is ranked), a note over 120 characters, `skipped` on the final or on a ticket with all 5
races listed. A refused `PUT` leaves the slot as it was.

**Many slots in one request** (`pvp_run_slots`, `pvp_runs.write_slots`). "Use Team 1 for all
of them", "Clear them", their Undo and "Fill from replays" change up to 30 slots at a click
(a League of Heroes' tickets; 17 in a Champions Meeting, its 16 tickets and the final). Sent
one `PUT` each, a click and its Undo were 60 requests in a few seconds, which is why the
account request limit could not be lowered (`calculatorapi/rate_limit.py`). This route takes
them as one list:

```json
{ "slots": [
    { "stage": "day", "day": 1, "ticket": 1, "run": { "runners": [...], "team": 7 } },
    { "stage": "day", "day": 1, "ticket": 2, "run": null },
    { "stage": "final", "run": { "runners": [...], "placement": 1, "finals_group": "A" } } ] }
```

- `run` is **exactly the single route's `PUT` body** for that slot, or `null` to clear the
  slot (what a `DELETE` does). The key is required: left out is a `400`, never a clear.
- A day's ticket names its `day` and `ticket`; the final names neither.
- **One code path.** Each `run` is read by the single route's serializer and saved by the
  single route's function, in list order, so the list leaves what the same requests sent one
  by one would leave. That includes a veteran picked on an unraced ticket going to its team
  and that team's other unraced tickets.
- **All or nothing.** The list is one transaction. If any slot is refused, nothing is saved,
  and the answer is the single route's `400 {"error": "<one sentence>"}` plus the slot it
  was about: `"slot": {"stage": "day", "day": 1, "ticket": 3}` (`day` and `ticket` are
  `null` for the final). A slot the kind does not have is refused this way too (it is a
  `404` on the single route, where the slot is the URL). An unknown kind or event is still
  **`404`**.
- **A slot appears once**, and a list holds **at most 40** (`pvp_runs.BULK_SLOT_CAP`; the
  largest event has 31 slots, a League of Heroes' 30 tickets and its Top 96). Either mistake
  is a `400` with nothing saved.
- The answer is every run the caller has in the event after the write, cleared slots gone,
  in the shape above.

Cost: a fixed 7 queries plus 16 a slot (23 for one, 487 for thirty; the same thirty as single
`PUT`s are 690). Each slot still runs the single save, so the cost grows with the list; it is
the requests that drop from thirty to one. A single ticket's edits stay on the single routes.

### `/trained-umas`

A signed-in player's veterans, for the Collection page (`views/trained_uma.py`, rules in
`trained_umas.py`). All `IsAuthenticated`, account only. Every id goes through
`trained_umas.get_owned()`: somebody else's is `404 {"error": "Veteran not found"}`. Every
read on these routes starts from one ownership queryset (`trained_umas._held_by`), the batch
included.

| Route | Body | Returns |
|---|---|---|
| `GET /trained-umas` | | every veteran, newest first (`trained_at`, the game's own time, else when it was added) |
| `POST /trained-umas` | `{uma, label?, note?, speed, stamina, power, guts, wit, apt?, skills?, rank_score?}` | `201` the veteran (`source: "manual"`) |
| `GET /trained-umas/<id>` | | the veteran, with `game_data` (the raw game object; the list leaves it out) and `sparks`: `{"<factor_id>": {name, kind, stars}}` for every spark in it, hers and her lineage's (`{}` for a hand entry; an id the `Spark` table doesn't know is left out) |
| `GET /trained-umas/details?ids=1,2,3` | | a list of veterans, each exactly as `GET /trained-umas/<id>` returns her (`game_data` and `sparks` included), newest first. See "The batch" below |
| `GET /trained-umas/sparks` | | who holds which spark, for every veteran the caller has. See "Every spark at once" below |
| `PATCH /trained-umas/<id>` | any of the above | the veteran. A game veteran takes `label` and `note` only; nobody changes `uma` |
| `DELETE /trained-umas/<id>` | | `204`. Teams and runs that linked it keep their uma, link `null` |
| `POST /trained-umas/import` | `{items: [{import_key, uma, rank_score?, speed..wit, apt?, skills?, game_data?}], replace_account?}`, plain or gzipped | `{created, updated, removed, kept, veterans}`. 30 an hour per account, then `429` |
| `POST /trained-umas/lookup` | one import item, bare: `{import_key, uma, rank_score?, speed..wit, apt?, skills?, game_data}` | `201` the saved veteran (`source: "lookup"`), `200` the one already held. Early access: `403` without it. See "A veteran by Partner ID" below |

A veteran:

```json
{ "id": 7, "uma": 41, "label": "", "note": "", "speed": 1200, "stamina": 800, "power": 1000, "guts": 400, "wit": 900,
  "apt": {"turf": 8, "dirt": 1, "short": 3, "mile": 7, "medium": 7, "long": 6,
          "front": 2, "pace": 7, "late": 7, "end": 4},
  "rank_score": 12000, "rank_grade": 13, "source": "import", "import_key": 12, "missing_from_import": false,
  "memo": "Ace", "is_locked": true, "favorite_icon": 1, "spark_upgrades": 0, "is_borrowed": false, "trained_at": "2026-09-01T10:00:00Z",
  "running_style": 2, "has_game_data": true,
  "skills": [{"skill": 310, "level": 2}], "created_at": "ISO8601", "updated_at": "ISO8601" }
```

`note` is the SITE's note on her, the player's own text, up to `limits.pvp_note_length` characters
or the stored note's length when that is longer (`400` past it; typed in Team Trials or the Collection; notes/team-trials-plan-3.md, T13), never the game's `memo`. An import
never writes it: an import item's `note` is ignored, and a re-import keeps it like the label.
`running_style` is the strategy she was trained on, the game's 1..4 (Front Runner, Pace Chaser,
Late Surger, End Closer), `null` for a hand entry. `is_locked` is the game's lock on her,
which the game calls a favorite (`game_data["is_locked"]`, read in SQL so the list still
defers `game_data`), `false` for a hand entry. `favorite_icon` is the icon the player gave that
favorite, as the game's asset number 1..15 (`game_data["icon_type"]` 0..14, plus one; asset 0 is
the game's "no favorite"), `null` when she is no favorite, for a hand entry, and for any other
`icon_type` (matched exactly in SQL, never cast). `spark_upgrades` is how many spark upgrades her
file lists, her parents' included (`game_data["factor_extend_array"]`), 0 for a hand entry: the
umadump watch compares it with the file.
`apt` is the game's 1..8 (G..S), `null` when not known. `rank_grade` is the game's grade
number for `rank_score` (1 G ... 18 SS+, 19 UG, 20 UG1 ... 29 UF), from an import only; a
hand entry may carry a score but never a grade (the thresholds aren't published). The
letters are the frontend's (`utils/veteranGrade.ts`). **The import** is the game's export
read in the player's browser (umadump's `trained_chara_data.json`); `import_key` is the game's
`trained_chara_id`. It updates veterans already imported in place (labels kept; the same veteran
is the same `import_key`, outfit and `create_time`), adds new
ones, and removes the ones the file no longer has EXCEPT any a logged run links: those stay,
`missing_from_import: true`, so a re-import never strips CM history. Hand entries are never
touched. **`game_data`** is the veteran's whole game object (sparks, parents, the training
deck, the career's races, the player's own game account id and memo; owner, 2026-10-26).
The server takes `memo` and `is_borrowed` from it and strips OTHER players' account ids and
any trainer name at every depth again (`trained_umas.strip_other_players`), whatever the
client sent. **Gzip:** send `Content-Encoding: gzip` (a full account is megabytes raw,
kilobytes gzipped); `GzipJSONParser` refuses a body that unpacks past 24 MB or doesn't
unpack, with `400`. **`400 {"error": "<one sentence>"}`** for: a stat over 2000, an aptitude outside
1..8, an unknown uma or skill, a skill twice, more than 80 skills, a label over 40, the same
`import_key` twice in one file, a `game_data` over 64 KB. **There is no limit on how many
veterans an account keeps** (owner, 2026-10-26).

**Another game account's file** (`game_account.py`) is **`409 {"error": "<one sentence>", "code":
"different_account"}`** and nothing is written, on this route and on `POST /roster/import`: the
`viewer_id` in the items' `game_data` is not the one on the veterans already imported (not
counting `missing_from_import`), or on an owned support card when there are none. Ask the player, then send the same body with `replace_account: true`. Items without an id
(all of `card_data.json`), or an account holding none, are never refused. Items carrying two
different ids are `400` with `code: "mixed_accounts"`, `replace_account` or not. Neither id is
ever in the answer. A refusal spends one of the 30 an hour. Because of a replacement two
veterans can share an `import_key`, at most one of them not `missing_from_import`: match on
that one.

**A veteran by Partner ID**, `POST /trained-umas/lookup`: keeps one veteran that was found by her
Partner ID (`trained_umas.add_lookup`). It never does the lookup itself. Signed in and early
access (`benefits.early_access`), both checked on the server.

- **The body is the item itself**, not `{items: [...]}`, through the import's own item serializer,
  so the same limits and sentences apply. `game_data` is required, and `import_key` must equal
  its `trained_chara_id`, else `400`. It is compared and never stored: the veteran comes back
  with `import_key: null`.
- **`source` is `"lookup"`.** Her numbers are the game's: `has_game_data` is `true`, and `PATCH`
  takes `label` and `note` only. `is_borrowed` is always `false`, `memo` blank, `is_locked` `false`
  and `favorite_icon` `null`: whose she is is not stored, and her owner's marks are not the player's.
- **Nobody is left in her `game_data`** (`trained_umas.strip_owner`): every `*viewer_id` at any
  depth, her own included, every trainer name, and her owner's memo, lock and icon.
- **The same veteran** is the same uma, `trained_chara_id`, `create_time` to the second and five
  stats; a missing part never matches. One already held, from a file or a lookup, is answered
  with `200` and nothing is written.
- **An import** never removes or flags her. A file that has her turns her row into the import row:
  the same `id`, `label`, `note` and links, counted in `updated`.

**The batch**, `GET /trained-umas/details?ids=1,2,3`: many veterans in one request, for a
page that needs several at once (Team Trials reads every plan's linked parents and each
Stronger runner's veteran). It answers a plain list, newest first like `GET /trained-umas`
and never in the order asked, so match them up by `id`. Each item comes from the same
serializer call as `GET /trained-umas/<id>`, so the two shapes cannot drift.

- **Who may read what** is the one-veteran route's own read (`trained_umas.owned_in_full`).
  An id that is somebody else's, or that doesn't exist, is **left out of the list**: there is
  no `404` for the request, and the two cases look the same. Treat an id missing from the
  answer as that route's `404`.
- **At most 100 ids a request** (`DETAILS_MAX_IDS`; an id sent twice counts once). More is
  `400 {"error": ...}`: ask again with the rest. Each veteran carries about 7 KB of game data
  (64 KB at the very most), so a full answer is usually under 1 MB.
- `ids` is whole numbers with commas between them and nothing else. Anything else (a
  letter, a space, an empty piece, a number over 18 digits) is `400`. No `ids`, or an empty
  one, is `200 []`.
- **At most four queries however many ids**: the token, the veterans, their skills, and
  every spark they hold named once (no spark query when none of them has a spark).

**Every spark at once**, `GET /trained-umas/sparks`: what a filter on sparks needs, for all of
the caller's veterans in one answer (`trained_umas.sparks_held`). Ask for it when a filter
opens, not with the list.

```json
{ "sparks": {"1103": {"name": "Dirt", "kind": "aptitude", "stars": 3}},
  "veterans": {"7": [[1103], [1103], []]} }
```

- **`veterans`** has three lists of spark ids under each veteran's id: hers, then those of the
  parent the game keeps at position 10, then of the one at 20. A parent the file doesn't have
  is an empty list. Her grandparents aren't in it.
- **`sparks`** names every id in those lists, once. An id the `Spark` table doesn't know is in
  neither part. Every kind is sent, the Carnival Bonus too, as on `GET /team-trials/sparks`.
- **Each spark is as it is now**, after any upgrade. The id it replaced is not sent, unlike in
  the `sparks` of `GET /trained-umas/<id>`.
- **A veteran with no game data** (typed by hand, or imported before it was kept) is left out:
  her sparks aren't known. Borrowed and looked-up veterans are in it.
- **At most three queries however many veterans**: the token, the veterans, and their sparks
  named once. Only the three parts of `game_data` that hold sparks are sent by the database.

### `/partner-lookups`

Finding a veteran by her Partner ID, the 9 digits the game gives a player to share one veteran
(`views/partner_lookup.py`; the client is `partner_lookup/`). Signed in and early access on every
route, checked on the server: `403` without it. Nothing here is saved; keeping her is
`POST /trained-umas/lookup`, above.

| Route | Body | Returns |
|---|---|---|
| `GET /partner-lookups` | | `{"available": true \| false}`: whether lookups are set up. `false` while they are off or a secret is missing. Still `true` while they rest after a failure, when the `POST` answers `503` |
| `POST /partner-lookups` | `{"partner_id": "012345678"}` | `202` the lookup, below |
| `GET /partner-lookups/<partner_id>` | | `200` the lookup |

```json
{ "partner_id": "012345678", "status": "waiting", "veteran": null, "owned": null }
```

- **`partner_id` is a string of 9 digits, always.** It can start with 0.
- **`status`**: `waiting`, `found`, `not_found`, `expired` (an ID stops working after a while),
  `unavailable`, or `unknown` (never asked for, or forgotten: an answer is kept 10 minutes and an
  API restart forgets them all).
- **No request waits on the game.** `POST` adds the ID to a waiting list and answers at once; ask the
  `GET` once a second until `status` isn't `waiting`. A `POST` for an ID already answered carries the
  answer, `veteran` included.
- **`veteran`** is her raw game object, the shape `game_data` has, with her owner's block, every
  `*viewer_id` and every trainer name removed at any depth. `null` unless `found`.
- **`owned`** is the `id` of the same veteran in the caller's own Collection (`trained_umas.same_veteran`,
  the rule under "A veteran by Partner ID"), or `null`. An outfit the site doesn't have is `null`.
- **Refusals** are `{"error": "<a sentence for the player>"}`: `400` not 9 digits, `403` no early
  access, `429` past 10 lookups in 10 minutes for the account (with `Retry-After`), `503` lookups
  unavailable or the waiting list full (15), each with its own sentence.
- **The `GET`s have no limit of their own.** The per-visitor one (180 a minute, 1,200 in ten minutes)
  holds: ten lookups each waited on for a minute are 610 requests.

### `/pull-records`

What a signed-in player pulled on each banner, for the Collection's Pulls tab (`views/pull_record.py`,
rules in `pull_records.py`). All `IsAuthenticated` and scoped to the caller. Writes: 600 an hour.

| Route | Body | Returns |
|---|---|---|
| `GET /pull-records` | | `{records: [record]}` |
| `PUT /pull-records/gacha/<id>`, `PUT /pull-records/product/<id>` | `{full_price_pulls?, daily_pulls?, free_pulls?, ticket_pulls?, cards?: [{card, pulled?, exchanged?}]}` | the record, written whole: what is left out is 0 or none |
| `DELETE` on the same two | | `204`, whether or not there was one |
| `DELETE /pull-records` | | `204`, every record gone (start over) |
| `POST /pull-records/import` | `{banners: [{gacha, use_file?, draws: [[time, count, kind, carats, [card]]]}]}` | `{banners: [{gacha, new, typed}], unknown: [id], records: [record]}` |

`record` = `{gacha, product, full_price_pulls, daily_pulls, free_pulls, ticket_pulls, cards: [{card, pulled,
exchanged}], source, carats, updated_at}`. `source` is `hand` (typed) or `file` (an import); `carats` is what a
file's draws cost, null on a typed record. `gacha` is the game's banner id (`GET /game-gachas`), `product` a campaign's
selector; one is null. **`card` is a game id** (`game_id` on an uma or a card).

- `404` for an unknown banner, one that hasn't started, or a product that is no selector.
- `400` `{"error": "<a sentence>"}`: a count past 9,999, a card count past 999, more than 60 cards or 32 KB, a
  card twice, a card of the other kind or below ★3/SSR (★2/SR on a ticket scout), pulls on a selector. A
  card already in the record is always accepted.
- **The import** adds the draws of umadump's gacha history, which the page reads in the browser. `time` is a
  UTC second, `kind` 0 full price, 1 daily, 2 free, 3 tickets, and `card` one of the ids above, once per copy.
  It only ever adds (the rules are in `data-model.md`, "`PullRecord`"), all of it or none.
  `typed` says the record was typed and stayed as it is; `use_file: true` takes the file's instead. `unknown`
  is the banners the site doesn't have yet, left out.
  - 30 an hour, counted apart from the other writes. Up to 5,000 draws, 2,000 a banner, 1 MB.
  - **Any other key is a `400`**, at every level: no game account id is taken.

### `/roster`

What a signed-in player owns, for the Collection's Umas and Support cards tabs
(`views/roster.py`, rules in `roster.py`). All `IsAuthenticated`, account only.

| Route | Body | Returns |
|---|---|---|
| `GET /roster` | | `{umas: [uma], support_cards: [card]}` |
| `PATCH /roster` | `{umas?: [{uma, owned, stars?, talent_level?}], support_cards?: [{support_card, owned, limit_break?, spare_copies?}]}` | the roster. `owned: false` removes the row; every change applies or none does |
| `POST /roster/import` | `{umas?: [{uma, stars?, talent_level?, game_data?}], support_cards?: [{support_card, limit_break, spare_copies?, game_data?}], replace_account?}`, plain or gzipped | `{umas?: counts, support_cards?: counts, roster}`, counts `{added, updated, removed}` per list sent. 30 an hour per account, counted apart from the veterans' import, then `429` |
| `DELETE /roster/umas`, `DELETE /roster/support-cards` | | the roster, that list emptied (start over) |

`uma` = `{uma, stars, talent_level, source, obtained_at, hint_levels}`; `card` = `{support_card,
limit_break, spare_copies, source, obtained_at}`. Stars and potential are 1..5 (null when not
set), a limit break 0..4 (4 is MLB), `spare_copies` the game's `stock`. `hint_levels` is
`{skill game id: level}` (string keys) read from an imported uma's `skill_data_array`: the
hint levels the game keeps on each owned outfit for her own innate and awakening skills,
shown on her Encyclopedia page. `{}` for a hand-ticked uma; malformed entries are skipped. **The file is the
truth** (owner, 2026-10-26): each list an import sends REPLACES that table, hand edits
included, and removes every row the file lacks; a list left out of the request is untouched.
The player edits afterwards. `source` says where a row's values last came from. An imported
row keeps the game's whole object (`game_data`, not on the wire; other players' ids stripped as
for veterans). **`400 {"error": ...}`** for an
unknown uma or card, one twice in a request, a value out of range, a `game_data` over 64 KB.
**`409`, `code: "different_account"`** for another game account's cards, as for veterans above.

## Admin mode (`/site-admin/`)

Staff editing the site from the site (`views/site_admin.py`, `calculatorapi/site_admin/`,
`notes/admin-mode-plan.md`). Every table with a Django admin page is a **resource**, named
by its model name in lower case (`uma`, `bannertimeline`, `clubrank`), and is read and
written **through that page's own form classes** (`site_admin/engine.py`): its fields,
validation, read-only fields, inline rows, permissions and save hooks. All
`IsAuthenticated`, then `site_admin.access`: Admin mode switched on (`SITE_ADMIN_ENABLED`)
and an active staff account. Anyone else, a resource the caller may not open (including
every tier B table until the authenticator unlock is built, and tier C always), and a missing
id all get the same `404 {"error": "Not found."}`. Refusals otherwise use the guide editor's shape:
`{error, errors: [{path, message}]}`, a `path` like `fields.name` or
`inlines.uma_banners.12.free_pulls` (`new.0` for an added row). Every write to a record leaves an
`AdminChange` row with `source: "site"`. Throttles: `site_admin` (600/hour) on saves,
deletes and batches; `site_admin_action` (120/hour) on list actions and uploads;
`site_admin_lab_check` (240/hour) on the Lab's dry run. Reads spend none of them.

**The overhaul's keys sit beside the old ones (2026-12-01, `notes/admin-overhaul-plan.md`).**
Admin mode is live and the api deploys before the web, so nothing the live web reads
changed shape:

- `sections` (on `GET /account` and the schema) and each resource's `section` are as they
  were. **`pages`** is the panel's new page list (`today`, `schedule`, `library`, `lab`,
  `people`, `history`; `registry.PAGES`), a resource's **`page`** is the one it is listed on, its
  **`group`** is its place in the Library (`registry.GROUPS`: Banners, Events, Characters,
  PvP, Income, Site; `groups` carries them in order, each with its tables' names in order),
  and **`count`** is the table's row count by the Django admin's own queryset. The old keys
  come out a release after the web that reads the new ones.
- The banner window, Champions Meeting and League of Heroes lists carry **`starts`** and
  **`ends`** in place of `global_start_date` and `global_end_date`, and `image_preview` at
  the end: the dates the site shows, predicted when global is empty, sortable through `o=`
  like any column, with a `when` filter (`around`, `running`, `upcoming`, `past`). The
  first three columns keep their places, because the site's Confirm dates tool sorts the
  list by position (`o=3` is the JP start). The list opens newest first by `starts`.
- A layout section's **`tab`** is true when the Django admin's fieldset carries the class
  `site-tab` (`registry.SITE_TAB_CLASS`; today only "Sources and notes").
- A change carries **`labels`**: `{field key: the Django admin's label for it}`, so History
  reads like the form. `by` is a handle, `source` is `site`, `django` or `import`, `since`
  is a date (one that is not a date matches nothing), `q` is a word in the record's name.
- An attention check's **`urgency`** is `soon` or `backlog` (`attention.Check.urgency`).
- "Planned by" has no route of its own: `GET /site-admin/banneruma?id__in=1,2,3` (and
  `bannersupport`) answers for a page's banners with the Django admin's `planned_by` cell.

**Values** use the change trail's format both ways (`site_admin/codec.py`): a foreign key
is its id, a many-to-many a sorted list of ids, a picture its storage key, a date
`"2026-12-01"`, a date and time ISO 8601 in UTC (`"2026-12-01T15:00:00Z"`), a decimal a
string, a JSON field its JSON. A save sends only what changed; every field it does not send
is kept exactly as stored.

| Route | Body | Answer |
|---|---|---|
| `GET /site-admin/schema` | | `{sections, pages, groups: [{key, label, resources: [name]}], resources: [{name, label, label_plural, section, page, group, count, tier, can: {view, add, change, delete}, actions: [{name, label}], bulk: [{name, label, type, choices?}]}]}`: what this account may open; `bulk` the fields set-field may set on many rows |
| `GET /site-admin/<resource>` | `?q=&o=&p=` and each filter's own parameter | the Django admin list's own result: `{columns: [{name, label, sortable, order_index}], rows: [{id, label, cells}], count, total, page, pages, search, query, filters: [{title, choices: [{label, query, selected}]}], editable}`. A cell is a value, `{image: url}` or `null`; `o` takes a column's `order_index` (`-` for descending); a filter choice's `query` is the query string to send. `400` for a filter or sort the page does not have. A table with source links (windows, CMs, LoHs, events) also gives each row `sources: [{label, url}]`. `?attention=<check>` lists that needs-attention check's rows (`attention` in the answer names it, and every filter choice's `query` keeps it); `400` for a check of another table |
| `GET /site-admin/<resource>/new` | | the add form: as a record below, with a null `id` and no `version` or `changes`. The query string fills fields in (`?cm_number=22`), and `?from=<id>` on `storyevent` starts from another event's kind and rewards |
| `POST /site-admin/<resource>` | `{fields, inlines?}` | `201` the new record, with `saved_change` as below |
| `GET /site-admin/<resource>/<id>` | | `{resource, id, label, layout: [{title, description, fields, row_starts, tab}], fields: {name: {name, type, label, help, required, locked, ...}}, values, display, inlines: [{prefix, label, model, resource, fields, can_add, can_change, can_delete, min_num, max_num}], rows: {prefix: [{id, label, values, display}]}, refs: {"app.model": {id: {label, image}}}, can: {change, delete}, version, changes}`. A field's `type` is one of `text`, `textarea`, `slug`, `url`, `email`, `integer`, `number`, `boolean`, `date`, `datetime`, `time`, `choice` (with `choices`), `one` / `many` (with `resource` to search through the picker, or `choices`), `image` / `file` (with `folder` and `pickable`), `json`, `links` (a JSON list of `{label, url}`, drawn as rows), or `display` (read-only, its value in `display`). `row_starts` names the fields that open a new line in the editor. `refs` names every record a foreign key points at; `changes` are the last five trail rows; a window, CM, LoH or event also carries `sources: [{label, url}]`, its saved links, JP and Global first |
| `PATCH /site-admin/<resource>/<id>` | `{version, fields?, inlines?: {prefix: {change: [{id, fields}], add: [{fields}], delete: [id]}}, confirm_removals?}` | the saved record, with `saved_change`: the id of the trail row this save wrote, or `null` when it changed nothing (the site's Ctrl+Z undoes exactly that row). `409 {error, current}` when `version` is behind (someone saved since). Removing a row other records hang off (a banner in its window takes players' planned rows with it) is `409 {error, code: "confirm_removals", preview}` until `confirm_removals` equals `preview.others`; its trail row then offers no Undo |
| `GET /site-admin/<resource>/<id>/delete` | | `{counts: [{label, count}], total, others, players, protected, blocked}`: what a delete takes with it (the Django admin's collector). `blocked` names tables this account may not delete from; `protected`, records that refuse it |
| `POST /site-admin/<resource>/<id>/impact` | `{fields, inlines?}` (a save's body, unsaved) | `{dates: [{resource, id, label, before: {start, end, predicted}, after}], bot: [{key, kind, milestone, name, before, after, claimed}], removes: preview \| null, notes: [text]}`: what saving these values would change, worked out in memory and writing NOTHING (`site_admin/impact.py`). `dates` for a window, CM or LoH whose dates or offset change: every row of the three calendars that moves. `bot`: each Discord post that moves, `claimed` when the bot already took its key (it won't post again). `removes`: the delete preview of the rows the edit removes. Not throttled as a write |
| `DELETE /site-admin/<resource>/<id>` | `{confirm}` | `{deleted: true}` once `confirm` equals the preview's `total`, else `409 {code: "confirm_delete", preview}` |
| `POST /site-admin/<resource>/actions/<name>` | `{ids}` | `{messages}`: one of the page's list actions (not `delete_selected`), what it told the editor |
| `GET /site-admin/pick/<resource>` | `?q=` or `?ids=1,2` | `{results: [{id, label, image}]}`, searched as the page's own autocomplete does (20 at most) |
| `GET /site-admin/images` | `?prefix=umas/&refresh=1` | `{prefix, images, available}`: one picture folder (the Django admin picker's allow-list) |
| `POST /site-admin/images` | multipart `{prefix, file}` | `201 {key, url}`: an upload (8 MB at most, an image Pillow reads), to pick by its key. Layered uma art is stored as lossless WebP |
| `POST /site-admin/batch` | `{writes: [{op: "create" \| "update" \| "delete" \| "action", resource, id?, body?, confirm?, name?, ids?}]}` | `{batch, results}`: all in ONE transaction, all or nothing (a refusal is the failing write's own, `400` or `404` for example, plus its `index`). A later write names an earlier create's new id as `{"$ref": index}`. The trail rows share the batch id |
| `GET /site-admin/changes` | `?resource=&id=&batch=&by=&source=&since=&q=&p=` | `{results: [{id, at, by, is_you, source, action, resource, object_id, label, note, before, after, rows, batch, reverts, undo_blocked}], page, pages, count}`: the trail for the content this account may view, newest first; `by` is a handle |
| `GET /site-admin/attention` | `?dismissed=1` for the rows marked fine | `{checks: [{key, kind, urgency, resource, title, issue, count, items, can_dismiss}], built_at}`: what needs an editor (`site_admin/attention.py`), only the checks whose table this account may view. `kind` `records`: `items` are `[{id, label}]` (`window-global-dates-known` adds `gacha`, `global_start` and `global_end`), and the Library shows them as `GET /site-admin/<resource>?attention=<key>`. `kind` `missing`: `items` are `[{game_id, name, existing}]`, cards in the game snapshot no row holds, `existing` an unlinked row whose name fits. Built at most every five minutes and dropped on every admin write. With `?dismissed=1`: `{dismissed: [{check, title, resource, object_id, label, by, at}]}` |
| `POST /site-admin/attention/<check>/<id>` | | `201`: Mark as fine (one row out of one check). `404` for an unknown check or one this account may not change. Throttled as a write |
| `DELETE /site-admin/attention/<check>/<id>` | | `204`: its Undo |
| `GET /site-admin/bot-preview` | | `{moments: [{key, kind, milestone, name, at, predicted, claimed}]}`: the Discord bot's moments for the next 14 days (`announcements.upcoming`, the function `GET /bot/upcoming` serves), `claimed` when the bot already took the post's key |
| `GET /site-admin/timeline/events` | | `{hidden: [story event row], switches: {id: true \| false \| null}}`: the events the Timeline does not show, for Admin view to draw beside the shown ones, each in the public `StoryEvent` shape with its resolved dates and the banner it would sit under (one with no banner to sit under is left out), and every event's stored switch (`null`: automatic). Never cached. `404` unless the caller may view events |
| `GET /site-admin/search` | `?q=` (two letters at least) | `{groups: [{resource, label, section, results: [{id, label, image}]}]}`: the command bar's search (`image` is the row's own picture or null), each table by its own Django admin search (`get_search_results`), five rows a table, only tables this account may view (`site_admin/search.py`) |
| `POST /site-admin/<resource>/actions/set-field` | `{ids, field, value, preview?}` | one field on up to 200 rows (`site_admin/bulk.py`): only the fields the schema's `bulk` lists for that table. With `preview`: `{rows, changing}`, nothing written. Else `{batch, changed}`: each changing row saved through the engine in one batch and one transaction (rows already holding the value are skipped) |
| `POST /site-admin/changes/batch/<uuid>/revert` | | `{batch, undone}`: Undo every change of one batch as one, newest first, in one transaction. Any change that can't be undone refuses the lot (its reason, prefixed with the record's name) |
| `GET /site-admin/game-files/gachas` | | `{gachas: [{gacha, jp_start, jp_end, global_start, global_end, ssrs: [{game_id, name, id}], case, windows}]}`: support gachas in the committed snapshots that the site has no banner for (the deploy import's own unmatched list, `site_admin/game_files.py`), leaving out any gacha that starts before the site's first window (the 2021 launch gacha). JP dates in the site's convention (the Japan-time day at 22:00 UTC, the last day at 21:59:59 UTC); `case` `new-window` (no window starts that JP day) or `window-lacks-ssrs` (`windows` start that day but lack the SSRs); an SSR's `id` is null when the site has no card for it. Accounts that may add a window only; reads files, writes nothing |
| `GET /site-admin/game-files/race/<resource>/<number>` | `championsmeeting` or `leagueofheroes` | `{values: {track_condition, season, weather, course?, track?, surface_type?, distance?, length?, direction?}}`: what the JP race links state for that event number (the course's details only when the site has imported the course). `404` when the file has no such event |
| `POST /site-admin/changes/<id>/revert` | `{confirm_removals?}` | `{record, skipped}`: Undo. Only a change (`action` `change` or `revert`) with no `undo_blocked`, and only if nothing it set has moved since (`409 {moved, current}` otherwise). `skipped` names fields the page's form does not edit (left to its save hooks) |
| `GET /site-admin/lab/snapshot` | `?tables=skill,uma` (optional) | `{as_of, tables: [{resource, label, label_plural, group, count, fields: [{name, label, type, editable, resource?, choices?, translated?}], computed: [{name, label, type}], rows: [{id, label, picture, <field>: value, computed?}]}], left_out}` (`picture` is the row's own image URL or null): the Lab's one read (`site_admin/lab.py`). Every tier A table the caller may view, each row's stored columns in the trail's format (a foreign key its id, a picture its storage key), and for a banner window, a Champions Meeting, a League of Heroes and an event the dates the site works out, under `computed` (`starts`, `ends`, `predicted`, `applied_offset_days`, and for a banner window `rule_offset_days` and `rule_met`), from `predictions.build_effective_date_maps`. Without `tables`, `skill`, `supportcard` and `uma` are left out (nine tenths of the size) and named in `left_out`; with it, only the named tables. Tier B is never in it, named or not. Not cached: about 0.5 MB and 120 ms. `404` unless the account's `site_admin.pages` holds `lab` |
| `GET /site-admin/lab/as-of` | | `{as_of, earliest_day}`: the newest change-trail row's id (the Lab reads the snapshot again when it moves), and the first past day `?as_of=` can show: the UTC day of the oldest trail row, `null` while there is none |
| `GET /site-admin/lab/snapshot?as_of=YYYY-MM-DD`, `GET /site-admin/lab/dates?as_of=YYYY-MM-DD` | `tables` as above | The same answer for the END of that day in UTC, rebuilt by undoing every change-trail row written since (`site_admin/lab_replay.py`). Read-only. `as_of` is `0`, never the live id. Beside it, `replay: {day, until, undone, changed: [{resource, id, label, op: "changed" \| "added" \| "removed", fields}], changed_total, gaps}` where `changed` is what differs between that day and now, and `gaps` is what the trail cannot vouch for: `mismatch` (`[{resource, id, label, field}]`: a field that does not hold what the last trailed change left in it, so something wrote it with no trail row; `field: null` for a record that went without a delete row), `no_values` (list actions since, which do not say what they changed), `partial` (a deleted record put back without its non-editable columns, `missing`), `constants` (the constants changed since: the dates use today's factor) and `import_columns` (`{resource: [column]}`: what each deploy's import sets again). Each list holds 500 at most, with a `_total`. `400` for a malformed day, for today or later, for a day before `earliest_day` (sent in the body), and past 20,000 trail rows |
| `GET /site-admin/lab/dates` | | `{as_of, factor, rows: [{resource, id, label, jp_start, jp_end, global_start, global_end, offset, rule, starts, ends, predicted, applied_offset_days, rule_offset_days, rule_met, steps}]}`: every banner window, Champions Meeting and League of Heroes the caller may view, in calendar order. `steps` (null for a confirmed or undated row) is the working behind a predicted date, written by the prediction itself (`steps` on `compute_effective_dates` and `apply_schedule_offsets`): `{anchor: {resource, id, label, jp_start, global_start}, jp_days, factor, factor_days, raw_start, raw_end, base_start, base_end, offsets: [{resource, id, label, days, rule}], offset_days, shifted_start, shifted_end, rule: {target, own, days}?}`. The date is `shifted_start` on its day's 22:00 UTC reset. `factor` is the public prediction factor |
| `POST /site-admin/lab/dry-run` | `{writes: [{op: "create" \| "update", resource, id?, body: {fields}}], as_of?}` | `{as_of, cap, ok, writes: [{index, op, resource, id, label, ok, deferred, version, stale, errors, changes: [{field, before, after}], import_owned}], dates: {moved: [{resource, id, label, before, after}], rows}, bot, warnings: [{kind: "stale" \| "import" \| "peak", index, message, fields?}]}`: the Lab's change set, checked and NOT saved (`site_admin/lab_changes.py`). Each write runs the page's own form and inline formsets up to and including validation, never a save and a rollback (a rolled-back save still drops the caches). A form's refusal comes back under its `index` and the rest is still checked. `version` is the record's current one, which Publish sends back. `stale` means the record has a trail row newer than `as_of` (the snapshot's). `deferred` marks a write that points at a record the same set adds (`{"$ref": n}`): it is checked at Publish. `import_owned` lists the edited columns the next deploy's game-file import sets again. `dates.rows` is the whole calendar as it would be, in `GET /site-admin/lab/dates`'s row shape (a new row's id is below zero, minus its place in the set); `null` when the set touches no dated table. `bot` is the Discord bot's moves, as the editor's preview lists them. `400` for the whole set when a write is not a create or an update, names a table outside the snapshot, removes an inline row, or the set is over `cap` (100, `code: "cap"`). Throttle scope `site_admin_lab_check` |
| `POST /site-admin/lab/publish` | `{writes, note?}` (each update carrying its dry run's `version`) | `POST /site-admin/batch`'s answer: the same guard, then the engine's batch, all or nothing, one History entry, one Undo. Each trail row's note is `Lab` or `Lab: <note>`. The only way a Lab change is saved |
| `GET /site-admin/lab/scripts` | none | `{scripts: [{id, name, kind: "script" \| "check", source, by, mine, can_change, updated_at}], cap}`: the team's saved scripts, everyone's, the newest save first (`site_admin/lab_scripts.py`). `by` is the saver's handle, `null` once that account is gone. The text is stored and handed back; the server never runs it |
| `POST /site-admin/lab/scripts` | `{name, source, kind?}` | `201` with the script's row. The saver is the caller, whatever the body says. `400` with `errors: [{path, message}]` for a blank or over-long name (80), an empty or over-long source (20,000), an unknown kind, or a value that is not text; `400` with `code: "cap"` at 200 scripts. Throttle scope `site_admin`. No trail row |
| `PATCH /site-admin/lab/scripts/<id>` | any of `{name, source, kind}` | The script's row, with the caller as its saver now. `403` unless the caller saved it or is a superuser; `404` for an unknown id |
| `DELETE /site-admin/lab/scripts/<id>` | none | `204`. The same `403` and `404`. It is gone: nothing keeps a copy |

## Gallery

Posting a PvP team and everything about a post (`views/pvp_gallery.py`, `views/gallery.py`,
`views/gallery_lists.py`, `views/gallery_share.py`; rules in `gallery.py`). A refusal is `{"error": "<one sentence>"}`
written for the player: `400` for something they can fix, `403` for something they may not
do. A hidden post, a blocked author's post and an unknown id are the same `404`, except to
the post's own author.

Every row and post says its `kind`: `"pvp_team"`, `"plan"` (a Community plans post,
`notes/pull-plan-database-plan.md`) or `"pvp_guide"` (a community guide: "Community guides"
above has its fields). The common keys are the same for all three. A team adds
`umas` (and `team`, `event` in full); a debuffer's entry carries `is_debuffer: true`, a key left
out for everyone else. A team also adds `win`: `null`, or `{"group": "A" | "B" | null}` when its
player chose to show their Champions Meeting Finals win ("A Finals win on a post" below); the uma
who won it then carries `won: true` in `umas` (and in `team`), a key left out for the others.
A plan adds `visibility`, `untitled` (true when `caption` is the made-up
"Pull plan, N banners"), `plan: {row_count, pull_count, step_count,
lead: [{banner_uma, banner_support, banner_step_up}], has_notes, has_income, has_purchases, has_resources}`, `yearly_spend`
(whole US dollars its author typed; `0` is an answer, null is "didn't say"),
`sweat`, `sticker` (`advice`, `plan_guide` or `oshi`; each a value or null), `strategies` (a list), `range` (`{id, label}` of the scenario it
runs up to, or null) and `stats.copies` on the row too (the list has a Copies column); in full also `can_edit` (its author's Edit button: true for them, false for anyone else), `rows` (the share link's row shape, with `note` only when
the author posted notes) and `income` (the eleven income settings in `user_stats_data`'s shape,
or null; never a balance), `resources` (what the author held when they posted it, or null when
they didn't tick that box or held nothing: `current_carat`, `current_paid_carat`, `uma_ticket`,
`support_ticket`, `ssr_shards`, `ssr_crystals`,
`sr_shards`, `sr_crystals`), and the three keys of the author's selectors and packs, each null
when the post has none: `purchases` (`[{product, quantity, target_uma, target_support}]`),
`step_up_picks` (`[{banner_step_up, uma, support, slot, is_target}]`, `is_target` the guaranteed
one of the first climb, and `later_pick` beside it only on a card picked for a later climb) and `campaign_notes` (`[{anniversary_event, note}]`). They are ids into `/calculator-data`'s
`anniversary_event_data` and `banner_step_up_data`; one that left the catalogue is dropped, and a
selector whose card left has both targets null. `has_notes` counts campaign notes. `lead` is the first four banners still ahead, else the first four.
Reading a plan post is open to everyone since the opening release (2026-11-30; early access
before). The team copy route below answers `404`
for a plan post.

| Route | Who | Returns |
|---|---|---|
| `POST /pvp-teams/<id>/publish` `{confirm_public_identity: true, caption?, strategy?, show_win?, show_win_rates?, show_parents?}` | owner | `201` a new post, `200` a re-post (link, comments and votes kept, see below). Needs the flag literally `true`, a display name, three umas, six cards for each one that isn't a debuffer, no repeated character, a caption (140) and strategy (2,000) that pass the filters. A refusal about one of the two texts carries `"field": "caption"` or `"strategy"` beside `error`. `show_win` and `show_win_rates`: see "A Finals win on a post" and "Win rates on a post" below; `show_parents`: "Parents on a post" |
| `GET /pvp-gallery/<kind>/<event_id>?sort=hot\|top\|new&uma=<id>&card=<id>&styles=front,front,late&supporters=all\|<tier name>&won=1&limit=N` | anyone | `{count, sort, limit, has_more, results: [row], umas, cards, styles, supporters, won}`: the top `limit` rows (20 by default, at most 200), and what each filter offers ("The feed's filters" below) |
| `GET /gallery/posts/<public_id>` | anyone | the full post. Every route on a plan post asks `gallery_access.can_open`, which lets everyone in since 2026-11-30. A PRIVATE plan post answers every route but its author's exactly as a missing id (`404`, same body); a link-only one answers anyone holding its address |
| `PATCH /gallery/posts/<public_id>` `{visibility?: "private" \| "link" \| "public", confirm_public_identity?, sticker?, yearly_spend?, caption?, strategy?, sweat?, strategies?}` | author | the post in full, at its new level (`plan_gallery.set_visibility`). `sticker` (`advice`, `plan_guide`, `oshi` or `""`) changes a plan's sticker alone or with the level, moving no date (`plan_gallery.set_sticker`), and so does `yearly_spend` (a whole number from 0 to 100,000, or null for none; `plan_gallery.set_spend`). `caption`, `strategy`, `sweat` and `strategies` change those words alone, by the publish route's rules and moving no date (`plan_gallery.set_words`): the banners and notes stay as posted, so it works when the plan behind the post was deleted. All or nothing: one refusal changes none of them. A body with none of the keys is refused as a level change. The agree flag is needed coming out of `private`; joining `public` needs a title and room under the Library cap, and restarts `published_at` the FIRST time only (`listed_at`), so listing again is never a bump. Throttled as a publish (`429`). `400` on a team (without a key of the next row) or guide post (only a plan has levels); `404` for anyone but the author |
| `PATCH /gallery/posts/<public_id>` `{show_win?: true \| false, show_win_rates?: true \| false}` | a team post's author | the post in full, with their Finals win or win rates shown or taken off ("A Finals win on a post" and "Win rates on a post" below). Either key or both; with both, a refusal of one changes neither. Moves no date. `400` with one sentence when there is nothing to show, `404` for anyone but the author, throttled as a publish (`429`) |
| `DELETE /gallery/posts/<public_id>` | author | `204`, the post with its votes, comments and reports |
| `PUT` / `DELETE /gallery/posts/<public_id>/vote` | signed in | PUT takes `{value: "up" \| "down"}` (no body = up; a second PUT switches); answers `{score, my_vote}`, plus `split` for staff; `400` on another value, `403` on your own post |
| `POST /gallery/posts/<public_id>/view` | anyone | always `204`; counted once per viewer per day |
| `POST /gallery/posts/<public_id>/copy` | anyone | a team post: `{kind, event, members}` (here `kind` is the event's, `cm` or `loh`); the client adds the team through its own path. A guide post counts a "Use this deck" and answers `204`; `404` for a plan post |
| `GET /gallery/my-posts` | signed in | a plain list of the caller's posts in full, every kind and level, last edited first, hidden ones too (`"hidden": true`) |
| `PUT` / `DELETE /gallery/posts/<public_id>/save` | signed in | keep the post in your saved list, or take it out; answers `{my_save}`. Saving twice is not an error; a NEW save past `limits.saved_posts` is `403` ("You can save up to 200 posts. Remove one to save another."); a post you can't open is `404`. Saving is throttled at `gallery_save` (120/hour), taking back at `gallery_unsave` (600/hour, so a full list can be cleared at once) |
| `GET /gallery/saved?before=T&limit=N` | signed in | `{results: [row], has_more, next}`, newest save first, every kind, link-only plans included. A row is the feed's, with `stats.copies` and a team's `event`; a post's contents are on its own route. A post now private, hidden or by a blocked author is left out with no count of what was left out. `next` is when the last row was saved, sent back as `before` for the page after it, and `null` on the last page; a `before` that isn't a moment is `400`. `limit` is 20 by default and at most 50. |
| `GET /gallery/upvoted?before=T&limit=N` | signed in | the same shape, the posts you upvoted, newest vote first, from your newest 200 upvotes. Taking one off is `DELETE .../vote` |
| `GET /gallery/posts/<public_id>/comments?page=N` | anyone | `{count, page, has_more, results: [comment]}`, 50 top comments per page |
| `POST /gallery/posts/<public_id>/comments` `{body, parent?}` | signed in, display name | `201` the comment; `400` past `limits.comment_length` characters. An edit may also be as long as the comment is already |
| `PATCH` / `DELETE /gallery/comments/<id>` `{body}` | its author | the comment / `204` |
| `PUT` / `DELETE /gallery/comments/<id>/vote` | signed in | the same body and answer as a post's vote; `403` on your own comment, `404` on one you can't see |
| `GET /pvp-guides/<kind>/<event_id>/comments?section=<style>&page=N` | anyone who can read the guide | a guide section's thread, the same shape as a post's; no `section` = the whole guide |
| `POST /pvp-guides/<kind>/<event_id>/comments` `{body, parent?, section}` | signed in, display name | `201` the comment; `400` for a section that isn't `""` or a running style |
| `POST /gallery/reports` `{post: public_id}` or `{comment: id}`, `reason`, `note?` | signed in | `201`, no body; `409` on a repeat |
| `POST /plans/<id>/publish` `{caption, strategy?, yearly_spend?, sweat?, sticker?, strategies?: [style], include_notes?, include_income?, include_purchases?, include_resources?, confirm_public_identity, as_new?, visibility?}` | the plan's owner, with a display name | `201` a new post, `200` an update of the plan's NEWEST post (link, comments, votes kept). `as_new: true` always makes a new post (a plan may have several since 2026-11-24); left out, a plan with posts updates its newest. `sticker` is one of `advice`, `plan_guide`, `oshi` or `""` for none; left out, an update keeps the post's sticker. `yearly_spend` is a whole number of US dollars from 0 to 100,000, or null for none; left out, an update keeps the post's amount. `visibility` is the level (`private`, `link` or `public`, notes/pull-plan-database-plan-3.md); left out, a new post is `public` and an update keeps its level. `caption` is the title, required for `public` only (an untitled post is sent to readers as "Pull plan, N banners" with `untitled: true`); `strategy` is "About this plan"; the four include flags and the agree flag count only when literally `true` (`include_resources` posts the balances of the stats block the plan reads; `include_purchases` posts the planned selectors, packs and picked step-up cards of campaigns that have not ended; with `include_notes` also the notes on those campaigns), and the agree flag is needed for `link` and `public`. Refusals name a `field` (`caption`, `strategy`, `yearly_spend`, `sweat`, `sticker`, `strategies`, `notes`, `visibility`); a note refusal names its banner or campaign. At most 5 plan posts per person in the Library and 10 at every level together |
| `GET /plan-gallery?sort=top\|new&window=day\|week\|month\|all&range=<scenario id>&strategy=front,pace&spend_min=<dollars>&spend_max=<dollars>&sweat=<v>&sticker=<v>&limit=N` | anyone | `{count, sort, window, limit, has_more, results: [row], filters}`. Top counts points received inside a rolling window (default `week`), plus up to 3 extra for a long write-up posted inside it (`gallery_ranking.py`; `stats.score` stays the real votes); `window` is null for `new`. `strategy` matches ANY listed style; `range` matches plans running up to that scenario or an earlier one; `spend_min` and `spend_max` include both ends, and a plan with no amount is left out once either is set. Unknown values are ignored. `filters` lists every choice with its `label`, the scenarios some visible plan reaches, and `spend_stops`, where the yearly spend slider can stop (the last one means "or more"; empty while no listed plan has an amount). |
| `POST /plan-gallery/posts/<public_id>/copy` `{name}` | anyone | signed in: `201` `PlanWithRows` of a new, inactive plan with the posted rows (and their notes, if posted), never an income profile, a purchase or a campaign note; `400` at the plan cap. A guest: `{user_planned_banner_data, user_stats_data: null, user_planned_purchase_data: null}`. Counts a copy unless it is the author's own; `404` for a team post |
| `GET /post/<public_id>` | anyone | HTML: link-preview tags, then on to the post in the app (`gallery.app_path`; a plan's own page, `/app/plans/<public_id>`, if the site's `/version.json` says `plan_pages`, else `/app/plans?post=<public_id>`). **Not under `/api`** |
| `GET /post/<public_id>/preview.jpg?v=<version>` | anyone | the 1200x630 preview JPEG: the brand strip with the event's name, then the three umas (`gallery_preview.py`). The version is the team's hash plus the drawing's `LAYOUT`; an old one redirects. A plan post's shows its totals and its first five banners (`plan_preview.py`); a guide post has none (`404`, its page uses the site's own picture) |

A feed row (the full post adds `strategy` (the long text, `""` when none; never on a row), `team`, `event` (`{kind, id, label}`, the label being the event's name), `hidden` and `stats.copies`):

A re-post keeps its votes and its place in Hot, Top and New, which rank from `published_at`
(decided 2026-10-26). A re-post whose team is unchanged (same umas, styles and cards in the
snapshot) only replaces the words. Any change to the team is a new version:
`content_updated_at` moves (the page shows "Edited" when it is later than `published_at`) and
older comments are flagged `earlier_version`.

```json
{ "public_id": "k3Df8aQ2", "kind": "pvp_team", "caption": "Runaway blocker", "published_at": "ISO8601",
  "content_updated_at": "ISO8601", "is_mine": false,
  "umas": [{"uma": 41, "style": "runaway"}], "win": null, "win_rates": null,
  "stats": {"views": 212, "score": 14, "comments": 5},
  "my_vote": "up", "my_save": false,
  "poster": {"display_name": "MooncakeMile", "portrait": "https://...png", "portrait_layers": null,
             "tier_name": "Senior Class", "gallery_style": "ssr", "creator": false} }
```

**"Load more" asks for a longer `limit`, never a next page.** Hot and Top are re-ranked on
every request, so an offset page cut from a fresh ranking would repeat a post that sank and
skip one that rose since the page before.

**A Finals win on a post** (`gallery_wins.py`). CM Runs are private, so a team post shows its
player's Champions Meeting Finals win only when they ask, with `show_win` on
`PATCH /gallery/posts/<public_id>` or on `POST /pvp-teams/<id>/publish`:

- `true` shows it, `false` takes it off (fine when none is on show). The server reads which uma
  won, and the group, from the caller's own logged Finals; neither is ever in the request.
- On a publish the key may also be left out or `null`: nothing is added, and a win already on show
  stays only while the team posted has the same umas in the same styles. On a `PATCH` it must be
  `true` or `false`. Any other value is a `400` on both.
- `true` is refused with `400 {"error"}`, checked in this order: "Only a Champions Meeting team can
  show a Finals win.", "The Finals haven't started yet." (the meeting's start plus `cm_finals_hours`;
  a predicted or undated meeting hasn't started), "Log your Finals win in CM Runs first." (no
  winner logged, or a placement of 2nd or 3rd), "You won the Finals with different umas or
  styles." A refused publish changes nothing on the post.
- Saving or clearing the Finals through `/pvp-runs`, the bulk route included, moves a win on show
  to the corrected uma or group, or takes it off. It never adds one: a winner cleared and set again needs
  `show_win: true` again.

**Parents on a post** (`gallery_parents.py`). `show_parents: true` on
`POST /pvp-teams/<id>/publish` adds each uma's parents and grandparents to her entry in the open
post's `team` and in a copy's `members`; never on a feed row (`umas`), the share page, the picture
or the rankings:

```json
"parents": [{"position": 1, "uma": 12, "sparks": [103, 3202]}, {"position": 11, "uma": 40, "sparks": []}]
```

- **Those three keys are all a post says.** Not whose she is, that she was borrowed or found by
  Partner ID, that she is a veteran, or her name, note, grade or wins. `position` as on `/pvp-teams`.
  An uma with none has no key.
- The request says yes or no only. The parents are read from the saved team: typed sparks as typed,
  a veteran's from her game file with her own two parents, and an uma with a linked veteran shows
  that veteran's real ones (none if she was typed by hand).
- Left out, `null` or `false` means no, **on a re-post too**: a page that doesn't ask takes them
  off. Any other value is a `400` ("Parents can be shown or hidden."). There is no `PATCH`.
- Showing or hiding them doesn't make the post read "Edited". Other parents do, when both show them.
- What a team save would refuse (an unknown outfit or spark, one character twice, a 31st spark) is
  left out when posting, and checked again on a copy, so a copied team always saves.

**Win rates on a post** (`gallery_wins.py`). The same idea with a key of its own, `show_win_rates`,
on the same two routes: `true`, `false`, or left out (`null` too, on a publish only) to keep what
shows. Every team row and open post carries `win_rates`, null when none are shown (always null for
a League of Heroes team):

```json
"win_rates": { "races": 20, "umas": [{"uma": 41, "wins": 12}, {"uma": 7, "wins": 3}, {"uma": 9, "wins": 0}] }
```

- `races` is how many races that team (the post's umas in the post's styles, any order) has logged at
  that Champions Meeting, tickets and the Finals together. It is one number for all three umas.
  A loss counts as a race; a race not logged, or skipped, doesn't, and a ticket with a win nobody was
  named for (`winner: 9`) is left out whole. The wins can add up to less than
  `races`, by the races lost. Numbers only, never a percentage.
- `umas` is in the team's order, without an uma who left the catalogue. `umas` and `team` on the
  post itself are unchanged, and a copy of the team carries none of this.
- `true` is refused with `400 {"error"}`: "Only a Champions Meeting team can show win rates." or "Log
  a race with these umas and styles in CM Runs first." There are no Finals to wait for. A value that isn't
  a boolean is `400` ("Win rates can be shown or hidden.").
- Every save or clear of that meeting's runs, the bulk route included, counts them again, and the last
  race going takes them off. A save never puts them back.
- A re-post without the key keeps them only for the same umas in the same styles.

**The feed's filters** (`gallery_filters.py`). A team must match every one that is set;
`count` and `has_more` follow them. An unreadable value is no filter, and a readable one
nobody used is an empty feed.

| Parameter | Keeps a team that | Choices in the answer |
|---|---|---|
| `uma=<id>` | has that uma | `umas: [{uma, count}]` |
| `card=<id>` | has that support card in any deck, the borrowed slot included | `cards: [{support_card, count}]` |
| `styles=front,front,late` | runs at least that many of each style (here two Front and one Late) | `styles: [{style, at_least, count}]`, a row per number of a style that finds something |
| `supporters=all` or a tier's name | was posted by somebody whose tier shows on the post | `supporters: {count, tiers: [{tier_name, gallery_style, count}]}` |
| `won=1` | shows a Champions Meeting Finals win ("A Finals win on a post" above); with `uma` too, one that SHE won. Any other value is no filter | `won: <int>`, how many teams `won=1` finds beside the other filters |

A filter's choices are counted over the teams that match the OTHER filters, so every choice
offered finds its `count` (each team once, most-used first, catalogue rows only). They come from
the event's visible teams alone. `supporters` reads the same rule as the post's chip
(`public_identity.shown_tier`): a hidden badge or a lapsed pledge is neither matched nor counted,
and the tiers are ordered by their counts, never by tier. The filters run on the ranked list
already in memory, so they add no query, and nothing about a feed is cached.

While `won=1` is on, `umas` counts winners only: each uma's `count` is the teams she won, and one
who only ran beside a winner is left out. `cards`, `styles` and `supporters` count whole teams as
always, over the winning teams (with `uma`, the ones she won). `won` is the same number whether the
filter is on or off, so with `uma` set and `won` off it is already the ones she won. It is `0` for a
League of Heroes, and for a win whose uma has left the catalogue.

`my_vote` is `"up"`, `"down"` or `"none"`, and `null` for a guest; `my_save` is `true` or
`false`, `null` for a guest, and the only place a save is ever on the wire. `score` is ups minus downs,
blocked accounts not counted, and never below `0` for anyone; the ranking uses the real number
(`gallery_ranking.py`). Staff also get `stats.split`, `{up, down}`. `poster` is
`public_identity.poster_block`: `tier_name` and `gallery_style` (`ssr` / `sr` / `rose`) are
`null` without a live pledge or with the badge off, and `creator` is whether staff marked them a
content creator, pledge or not. Never in any gallery payload: a username,
a user id, the team's name, notes or pin, a tier order, who voted, viewed or reported.

A comment: `{id, state, body, created_at, edited, earlier_version, is_author, is_mine,
poster, flair, score, my_vote, split?, replies: [comment]}`, the vote fields as on a post; who voted
is never sent. `flair` is `null`, or `{title, look}` for an author who helps make the site: `title` is
the words beside their name, and `look` is `hazard_tape` for the web developer's and `null` for every
other. An account has a title by being in a group named "Comment title: <the title>" in the admin
(`calculatorapi/comment_flair.py`). A top comment with a negative score comes after the others. On a guide's
comment `earlier_version` and `is_author` are always false. The guide payload
(`GET /pvp-guides/<kind>/<event_id>`) carries `comment_counts`, `{section: visible
comments}` with `""` for the whole guide. `state` is `visible`, `deleted` ("[deleted]"), `removed`
("[removed]") or `under_review` (your own hidden comment); only `visible` and
`under_review` carry `body` and `poster`. `reason` is `spam`, `harassment`,
`sexual_or_violent`, `personal_info` or `other`.

Throttles (all in the `gallery` cache): reads (feed, post, comment thread GET) spend
`gallery_read` 120/h per IP for a guest, `gallery_read_account` 600/h per account once signed
in (`views/gallery.py` `read_scope`); `gallery_vote` 120/h,
`gallery_view` 300/h (dropped quietly), `gallery_copy` 30/h, `gallery_publish` 20/h,
`gallery_comment` 20/h (5/h for accounts younger than a day), `gallery_report` 20/day,
`gallery_share` 600/h.

---

### Profile cards

`GET /profile-cards/post/<public_id>` and `GET /profile-cards/comment/<id>`, both `AllowAny`
(`views/profile_card.py`). Clicking a name on a post or comment opens the person's card, reached
through what they posted because an account has no public id.

```json
{ "favorites": [{"uma": 41, "label": "Oguri Cap", "image": "url", "layers": null, "layers_small": null}],
  "posts": [{"public_id": "aB3dE5gH", "kind": "pvp_team", "caption": "Pace core", "score": 12,
             "event": {"kind": "cm", "id": 21, "label": "Capricorn Cup"}}],
  "channel": null,
  "plans": [] }
```

`channel` is a content creator's YouTube or Twitch link in the shape `GET /account` gives it, or
`null`. This card is the only place it is public. `favorites` is every favorite the account's slots cover, in order. `posts` is their visible posts
of every kind, newest 10; a plan's has `totals: {row_count, pull_count, step_count}` in place of
`event`. `plans` is always empty since 2026-12-01: the old share links are listed nowhere, and
a plan in the Library is already in `posts` (the key goes when no client reads it). The name, picture and tier aren't sent: the client
already has them from the post or comment. A hidden post, a blocked author, a deleted or hidden
comment, a comment on a hidden post or unpublished guide, and an unknown id all answer one `404`
body. Throttled by `profile_card`.

## Notifications

The bell (`views/notifications.py`, `notes/comment-notifications-plan.md`). All three are
protected; `401` signed out.

### `GET /notifications`

The newest 30 items of every kind the caller has switched on, newest first, and the unread
count. Every item has `id` (a stable string), `kind` (one of `notifications.KINDS`),
`created_at`, `read` and `link` (an in-app path, except `new_video`'s YouTube URL). A
comment item:

```json
{
  "unread": 1,
  "items": [{
    "id": "comment-12", "kind": "comments", "reason": "post",
    "created_at": "2026-11-30T12:00:00Z", "read": false,
    "who": {"display_name": "Alice", "portrait": "...", "portrait_layers": null,
            "tier_name": null, "gallery_style": null, "creator": false},
    "snippet": "Why Pace first?",
    "where": {"kind": "team", "own": true, "event": "CM 21", "section": ""},
    "link": "/app/pvp?event=cm-21&view=gallery&post=k3Df8aQ2&comment=481"
  }]
}
```

- `reason`: `post` (a comment on the caller's post), `guide` (a comment on one of the site's guides, for a guide editor) or `reply` (a reply to the caller).
- `who`: `public_identity.poster_block`, the block shown beside the comment itself.
- `snippet`: the comment's first 140 characters, `…` when cut.
- `where.kind`: `team`, `plan` or `guide` (a post), or `official_guide`; `own` is whether the
  post is the caller's; `event` the CM or LoH name (`null` on a plan); `section` an official
  guide's running style, `""` for the whole guide.
- `link`: the in-app path that opens the thread (`gallery.app_path_for_any_build`, or the guide's section) at
  the comment. A plan's is `/app/plans?post=<public_id>&comment=<id>`, which the site moves on to the plan's page. `comment` is the comment's own id, the one the thread's route sends, and a
  reply's link names the reply. Only the bell adds it.

The site's news (`site_news.py`, only confirmed Global dates, the last 14 days). A news item
is read when it is older than the account's `notifications_seen_at` (blank: `date_joined`).

| `kind` | Extra keys | `link` |
|---|---|---|
| `changelog` | `version` | `/changelog#<anchor>`, open at that entry |
| `banner_confirmed`, `banner_started`, `banner_ending` | `banner: {id, title, names, image, starts_at, ends_at}` | the Timeline card (`/app` for `banner_ending`) |
| `pvp_registration`, `pvp_guide` | `event` (the CM or LoH name) | the event's PvP page |
| `new_video` | `title` (the video's) | the video's YouTube watch page (`https://www.youtube.com/watch?v=<id>`) |

`banner_ending` is the caller's own: a banner on their active plan (rows not excluded from
the projection) whose confirmed end is within 24 hours. A paid banner with an end of its own is
listed at that end, under its own name (`names` is then empty), and not when its window ends.

`new_video` is a long-form upload on Henry Handsome Derby's channel (`youtube_feed.py`; no
streams, no Shorts), `id` `video-<YouTube id>`, `created_at` its publish time. Only videos
published on or after `site_news.VIDEO_NEWS_FROM` (the day the kind shipped) are news.

### `GET /notifications/count`

`{"unread": 1}`. The bell polls it every 5 minutes while a tab is visible: the comment rows'
indexed count, the cached news filtered in memory, and one active-plan lookup.

### `POST /notifications/read`

Opening the bell: marks every row read and sets the account's `notifications_seen_at`.
`{"unread": 0}`.

## Telemetry

### `POST /visit`

Public. Records one site visit for the admin analytics dashboard. Takes no
request body — anything sent is ignored — and returns `204 No Content` with an
empty body.

Two optional query parameters (since 2026-10-09), so the request stays a bare
POST that needs no CORS preflight:

| Param | Sent as | Counted as |
|---|---|---|
| `path` | the landing pathname, lowercased, no trailing slash or query | the route if it is in `visits.KNOWN_ROUTES`; `/app/<shared>` for a shared plan's link, `/app/plans/<id>` for a Library plan's page and `/app/umas/<id>` (`cards`, `skills`) for an Encyclopedia page, never the id itself; else `other` |
| `ref` | the referring page's hostname without `www.`, `""` when there is none | the hostname, or `direct` (empty, or our own site), or `other` (malformed, or a new site past the day's cap of 100) |

A parameter that is ABSENT writes nothing, which is how an older frontend build
is told apart from "no referrer". Both are counted into totals tables
(`LandingPageVisit`, `ReferrerVisit`) with no visitor hash beside them, and only
after the bot filter.

The frontend is a separate static site on the CDN, so Django never sees a page
load; this beacon is the only way it learns of one. `frontend/src/services/visitBeacon.ts`
fires it **once per browser session**, not per route change, and suppresses it
entirely when a dev server is pointed at a remote API (`npm run dev:live`).

The response is deliberately uninformative. A request filtered as a bot and a
request that was counted both return `204`, so the filter cannot be probed by
trial and error.

Throttled at 60/hour per address (`visit_beacon` scope) — far above one beacon
per session, with headroom for several people behind one NAT. Over the limit
returns `429`.

No IP address is stored. See `backend/docs/analytics.md` for what is recorded,
and for why the monthly unique-visitor count is deliberately smaller than the
sum of the daily ones.

---

### `POST /patreon/sync`

The scheduled trigger for the Patreon supporters sync, called once a day by
`.github/workflows/patreon-sync.yml`. Takes no body.

**Authorised by a shared secret, not by a user.** The caller is a GitHub Action,
which has no account here and should not be given one — a staff token would hand
a CI secret the run of the admin API. So it presents `X-Patreon-Sync-Key`, which
authorises this one action and nothing else, compared with `hmac.compare_digest`
so a wrong key cannot be recovered a character at a time by timing.

| Condition | Response |
|---|---|
| `PATREON_SYNC_SECRET` unset | `404` — the route does not exist |
| Header missing or wrong | `403`, generic body |
| Patreon unreachable / token dead | `502`, message recorded on `PatreonCredentials` |
| Success | `200` with counts |

The `404` is deliberate: there is no state in which the endpoint exists but
accepts anything. The `502` is deliberate too — the scheduled job fails on
non-200, so a dead token surfaces as a red X rather than a list going quietly
stale.

```json
{
  "members_returned": 22, "created": 1, "reactivated": 0,
  "tier_changed": 0, "deactivated": 2, "dates_filled": 1,
  "emails_updated": 0, "ids_filled": 0, "linked": 1, "ambiguous": 0,
  "unchanged": 19
}
```

`linked` counts patrons newly matched to a website account. `ambiguous` counts
rows the reconcile **refused to act on** because two stored supporters share
that display name and the incoming row carried no Patreon id to tell them
apart — nothing was written for those, and they need an editor.

**Counts, never names** — the job log is a third-party surface, and most
supporters have not been cleared for publication. Throttled at 12/hour
(`patreon_sync` scope).

This endpoint **cannot publish a name**: it takes no caller-supplied content and
runs the same `apply_patreon_import` as every other path, which never writes to
an account, and only an account's own display name is ever listed. The worst a stolen key achieves is an early refresh and some spent
Patreon quota.

---

### `GET` / `POST /game-data/versions`

The daily masterdata check's state, called by `.github/workflows/masterdata-check.yml`
(`scripts/masterdata_check.py`). Same lock as `/patreon/sync`: `X-Game-Data-Sync-Key`
against `GAME_DATA_SYNC_SECRET`, `404` while it is unset, a generic `403` on a wrong key.
Touches no game content: game data still arrives only as a committed snapshot. Throttled at
30/hour (`game_data_sync` scope).

- `GET` returns `{"versions": [...]}`, every known version, newest first per region.
- `POST {"findings": [{"region", "version", "master_size", "master_hash"}]}` (at most 50;
  the hash is 32 hex characters) records what one run saw on the CDN and returns
  `{"changes": [{"region", "version", "change": "new" | "revised" | "unchanged"}], "versions": [...]}`.
  A new version or a revision posts one line to #calc-ops (`DISCORD_OPS_CHANNEL_ID`), once per
  `game-data:<region>:<version>:<hash>`. A post never changes a status; only the admin does.

A version row: `region`, `version`, `master_size`, `master_hash`, `status`
(`new` / `live` / `old` / `ignored`), `first_seen_at`, `revised_at`.

### The bot API: `/bot/*`

What the Discord bot worker calls when a moderator clicks a report card's button
or runs a `/mod` command (`views/bot_api.py`, discord-bot-plan.md Steps 3b and 4).
Same lock as `/patreon/sync`: `X-Bot-Key` against `BOT_API_SECRET`, compared with
`compare_digest`; **every route 404s while the secret is unset**, and a missing or
wrong key is a generic `403`. Throttled at 600/hour (`bot_api` scope). The secret
is the third lock: `#calc-mod-queue` is `@Moderator`-only in Discord, and the
worker checks that role on every click before calling.

Items are named `<kind>/<ref>`: `post/<public_id>` (the id in its `/post/` link)
or `comment/<row id>` (comments have no public id). Unknown kind or item: `404`.

| Route | Body | Answers |
|---|---|---|
| `GET bot/reports` | | `{items: [{kind, ref, preview, open_reports, is_hidden, latest_report_at}], total}`, most recently reported first, at most 25. No names. |
| `GET bot/items/<kind>/<ref>` | | A reported item as its card shows it (below). `404` when nobody has reported it. |
| `POST bot/items/<kind>/<ref>/moderate` | `{action: keep\|remove\|block, moderator}` | `200 {done, item}`; `409 {detail, handled_by, resolution}` when no report is open (someone got there first); `400` on a bad action or moderator. |
| `POST bot/items/<kind>/<ref>/undo` | `{moderator}` | `200 {item}`: the last decision reversed (its reports open again, a block it set lifted, hidden again only if the auto-hide rule says so); `409` when there is nothing to undo (never decided, or already open). |
| `POST bot/items/<kind>/<ref>/unblock` | `{moderator}` | `200 {item}`; `409` when the author isn't blocked. The item stays as decided. |
| `POST bot/blocked-terms` | `{term, match: word\|anywhere, moderator}` | `201 {term, match}` (stored normalised); `409` when already blocked; `400` on a blank or over-60 term. |

**The worker's never-twice records** (`bot/messages`): the worker claims a key before it
posts something that must happen once (today `promote:<public post id>`, "Send to team
board"), in the same `DiscordMessage` table the site's own posts use. Only keys under
`WORKER_KEY_PREFIXES` are reachable (listed under "Worker key prefixes" below; `upnext:<channel>`,
the pinned Up next message, is retired and only its old record remains); the changelog's and
the cards' rows 404. `GET bot/messages?message_id=<id>` finds the worker record whose
message is that id (the status mirror: team copy → its `promote:` key).

| Route | Body | Answers |
|---|---|---|
| `POST bot/messages` | `{key, channel_id}` | `201` claimed; `409` with the existing `{key, channel_id, message_id}` |
| `GET bot/messages/<key>` | | `200 {key, channel_id, message_id}` or `404` |
| `PATCH bot/messages/<key>` | `{message_id}` | `200`: the message the claim produced |
| `DELETE bot/messages/<key>` | | `204`: a claim given back after a failed post; `409` once a message is recorded |

**The daily digest**: `GET bot/digest` returns yesterday's (UTC) numbers for `#calc-ops`,
**aggregates only** (a test holds it to numbers plus the date): visits yesterday / the day
before / the 7-day average, accounts (total, new yesterday, the day before, last 7 days),
saved in the last 7 days, active supporters, gallery posts / comments / reports in the last
24 hours, and items with an open report. It reads the admin dashboard's cached report
(`analytics/digest.py`), so reading it also keeps the day's analytics snapshot.

**The health snapshot**: `GET bot/health?minutes=5` (1 to 10) returns what the API has been
busy with, for Oguri Bot's health alert: `{minutes, in_flight, requests, payload_cached,
database, partner_lookup, routes: [{route, count, total_ms, max_ms, db_ms, queries}]}`, the eight routes with the most
total time first. A route is its method and URL PATTERN (`PATCH calculator-data`, `GET
plan/<str:public_id>`), never a path, so it carries no ids. `in_flight` leaves out the health
request itself. It counts this process's requests (`calculatorapi/middleware.py`), which is
all of them while production runs one gunicorn process. Aggregates only.
`database` is `{connections: {state: count}, waiting_on_locks}` from `pg_stat_activity`
(`database_stats.activity`), or `null` off Postgres.
`partner_lookup` is how the Partner ID lookups are doing (`partner_lookup.health`): `{state, waiting,
last_success, failures: {code: count}, memory_mb: {before, after}, steam_token_expires}`, or `null` if
reading it failed. `state` is `off`, `incomplete` (on, but a secret or a library is missing or wrong), `asleep` (on, and
nobody has looked anyone up lately, or yet), `signing_in`, `running` or `backing_off`.
No id, name or veteran. Oguri Bot reads it every 45 seconds (`bot/bot/lookups.py`).

**The database's week**: `GET bot/database` returns `{overview: {size_bytes, cache_hit_pct,
deadlocks, temp_files, temp_bytes, since}, top_queries: {since, queries: [{query, calls,
total_ms, mean_ms, rows}]}}` for the Monday post in `#calc-ops` (`database_stats.py`).
`top_queries` is `null` until `pg_stat_statements` is installed, and both are `null` off
Postgres. A query's text is its normalised SHAPE (every literal is `$1`, `$2`...), cut to 200
characters: table and column names, never a value.

**The hourly upkeep**: `POST bot/upkeep` deletes visitor hashes older than 90 days and sends
again any moderation card whose last edit Discord never took (five a call). Safe to repeat.
Answers `{visitor_hashes_deleted, cards_retried}`, counts only.

**Announcements**: `GET bot/upcoming?days=14` (max 60) returns every banner and event
moment due from 6 hours ago to `days` ahead (`announcements.py`), from the same
`build_effective_date_maps` the Timeline uses: `{moments: [{key, kind, milestone, at,
predicted, name, starts_at, ends_at?, image?, url, umas?, cards? (SSRs only), event_type?, schedule?}]}`. Kinds:
`banner`, `cm`, `loh`, `campaign` (its main part), `legend_races` (dated batches only).
Milestones: `tomorrow` (24 h before the start, or before CM/LoH registration opens) for any
date, and for CONFIRMED dates only `live`, or for CM/LoH `registration_opens`, `round_one`,
`finals_registration_closing` (12 h before) and `finals` (LoH milestones only once their
constants are set). Catalogue names only.

Worker key prefixes, each with its own shape: `promote:`/`upnext:` a Discord id,
`weekly:`/`digest:`/`database:` a `yyyymmdd`, `deploy:` a DigitalOcean deployment uuid, `announce:` a
moment key (`<kind>-<id>-<milestone>`), and `lookups:stopped` / `lookups:token-<yyyymmdd>`.
`lookups:stopped` is the one that is never recorded: it is claimed with the line saying Partner ID
lookups stopped and given back with the one saying they work again.

**The team board's queue** (`team_queue.py`, `TeamQueueEntry`): post ids in order, always
1..N. Which posts are in it follows the board's status tags (the worker adds a post tagged
Planned or In progress, and removes one that leaves both or is deleted); the order is the
team's, set with `/queue`.

| Route | Body | Answers |
|---|---|---|
| `GET bot/queue` | | `{thread_ids: [...]}` in order |
| `POST bot/queue` | `{thread_id}` | `201` added at the bottom; `200` already queued (keeps its place) |
| `DELETE bot/queue/<thread_id>` | | `200` with the queue; `404` if it wasn't in |
| `POST bot/queue/<thread_id>/move` | `{position}` | `200`; 1 is the top, past the end is the bottom; `404` if not queued |
| `POST bot/queue/sync` | `{thread_ids}` | `200`: exactly these, places kept, new ones appended in the order sent |

`moderator` is the clicker as the worker sends them, `"discord username (discord id)"`,
required in that shape. A decision stores it in `GalleryReport.resolved_by_discord` and
leaves `resolved_by` empty: **a Discord moderator is a name, never an account**, and
nothing here creates, finds or signs in one. Unblocks and new terms log the moderator.

The item payload while a report is open. Reporters carry a display name and the site
handle, the author a display name alone (never an email, provider, linked account or user
id; names plain, the worker escapes):

```json
{
  "kind": "post", "ref": "aB3dE5fG", "url": "https://umacaratcalculator.com/post/aB3dE5fG",
  "text": "Caption: ...", "status": "Visible", "is_hidden": false,
  "author": {"display_name": "SpeedySuzuka"},
  "author_blocked": false, "report_count": 1,
  "open_reports": [{"reason": "Spam", "note": "posted five times",
                    "reporter": {"display_name": "MooncakeMile", "handle": "user_9a2b"},
                    "created_at": "2026-10-21T09:00:00+00:00"}],
  "decided": null
}
```

With no open report, **`text` and `author` are left out** and `open_reports` is empty; the
rest stays, so a decision can still be undone or its author unblocked. (`author: null` on an
open item is a comment that was deleted and stays as "[deleted]" for its replies.)

`decided` is `{resolution, by, at}` once every report is closed (`resolution` is `kept`,
`removed`, or `blocked` for Remove plus Block author); `by` is a display
name, `"name (Discord)"`, or `"a moderator"`. A decision takes a row lock, so two
moderators clicking at once get one `200` and one `409`.

---

## Shape Reference

### `UserStats`
```json
{
  "current_carat":          0,
  "current_paid_carat":     0,
  "uma_ticket":             0,
  "support_ticket":         0,
  "uma_selector_ticket":    0,
  "support_selector_ticket": 0,
  "balances_at":            null,
  "daily_carat":            false,
  "training_pass":          false,
  "misc_earnings":          true,
  "custom_misc_earnings_monthly": null,
  "monthly_shop_tickets":   true,
  "shop_uma_tickets_bought": null,
  "shop_support_tickets_bought": null,
  "spend_tickets_on_banners": true,
  "discounted_paid_pulls":  true,
  "full_price_paid_pulls":  true,
  "daily_pulls_other_uma_banners": false,
  "daily_pulls_other_support_banners": false,
  "include_purchases_in_projection": false,
  "webstore_bonus":         false,
  "careers_enabled":        false,
  "careers_per_day":        0,
  "races_per_career":       0,
  "rerolls_per_day":        0,
  "reroll_pack":            false,
  "sr_shards":              0,
  "sr_crystals":            0,
  "ssr_shards":             0,
  "ssr_crystals":           0,
  "hint_books":             0,
  "hint_textbooks":         0,
  "rare_hint_books":        0,
  "rare_hint_textbooks":    0,
  "monthly_shop_books":     true,
  "rainbow_cleat_books":    false,
  "gold_cleat_books":       false,
  "silver_cleat_books":     false,
  "club_point_books":       false,
  "club_rank":              1,
  "team_trials_rank":       1,
  "champions_meeting_rank": 1,
  "league_of_heroes_rank":  1,
  "skipped_race_events":    {}
}
```

Rank fields are returned as integer IDs (primary keys).

`skipped_race_events` lists the race events the player is not taking part in:
`{"champions_meeting": [ids], "league_of_heroes": [ids]}`, keyed by the income ledger's
race row kinds, each id an event pk. The client drops those events' ledger rows, so they
pay nothing anywhere in the projection. `{}` (the default) means taking part in
everything. Either key may be absent; lists come back de-duplicated and sorted, and an
empty one is not stored. Ids are deliberately not checked against the event tables (an
editor deleting an event must not 400 the owner's next save); an unknown kind, a non-list,
a non-positive or boolean id, or more than 500 ids per kind is a `400`.

`balances_at` is the moment the balances in the block are from, or `null` for "now" (the
default). The client projects from it: income paid after it is added, and banners that ended
before it take nothing. Any date is accepted, future ones included, so a bad one never `400`s
the rest of the block; the client reads a future date as `null`. It is never on a community
post, and a copy of someone else's shared plan always carries `null`.

`hint_books` and its three siblings are the hint books held. `monthly_shop_books` (the Friend Point
Exchange, on by default), `rainbow_cleat_books`, `gold_cleat_books`, `silver_cleat_books` and
`club_point_books` (off by default) say which monthly shops the player clears of hint books. The
planner's Hint Books panel and the forecast's Hint Books view are all that read them, and they are never on a community post.

`uma_selector_ticket` / `support_selector_ticket` are **not** gacha tickets. A gacha
ticket is worth one pull and is spent by the pull strategy; a selector takes a specific
card outright and never funds a pull. They are the user's current holdings and are
treated as unrestricted (no JP cutoff); tickets projected from campaigns carry their
campaign's cutoff instead.

### `Plan` (from `user_plans`, and the `/plans` routes)

```json
{ "id": 12, "public_id": "aB3dE5gH", "name": "Main plan", "is_active": true,
  "income_profile_id": null, "is_shared": false, "share_stats": false, "share_notes": false,
  "copy_count": 0, "post_public_id": null, "post_visibility": null,
  "updated_at": "2026-09-17T18:04:11Z" }
```

`name`, `is_shared`, `share_stats` and `share_notes` are the writable fields (`POST /plans`
reads only `name`, so a plan is never created shared). There is deliberately no `user`: the
owner is always the caller. `updated_at` moves when the plan is renamed, activated, has its
sharing changed, gains or loses its own stats, or has its rows saved; being copied does not
move it. `post_public_id` and `post_visibility` (see `GET /plans`) are read-only.
`income_profile_id` is non-null when the plan reads its own stats (`separate_income`); it is
read-only, and a body that sends it is ignored. `public_id` (the share link's id) and
`copy_count` (copies taken through it) are read-only too. This shape only ever reaches the
plan's owner; the share routes have their own.

### `PlanWithRows` (from `POST /plans` and `GET /plans/<id>`)

```json
{
  "plan": Plan,
  "user_stats_data": UserStats,
  "user_planned_banner_data": [ UserPlannedBanner ],
  "user_planned_purchase_data": [ UserPlannedPurchase ],
  "user_campaign_note_data": [ UserCampaignNote ]
}
```

Every key is shaped exactly as on `GET /calculator-data`, so a switch stores them with the
same code. `user_stats_data` is THIS plan's stats (its income profile's, or the account's)
and `user_planned_purchase_data` and `user_campaign_note_data` are that same block's. A copy
of another person's plan never carries their campaign notes, whatever they share.

### `UserPlannedBanner` (response)

On GET, `banner_uma`, `banner_support` and `banner_step_up` are expanded to nested objects (not IDs). On PATCH request bodies they must be integer IDs. `plan` is read-only.

```json
{
  "id": 1,
  "plan": 12,
  "number_of_pulls": 20,
  "reserved_copies": 0,
  "note": "",
  "primary_card": null,
  "second_card": null,
  "primary_target": null,
  "tickets_to_use": null,
  "paid_carat_use": null,
  "pulls_already_made": 0,
  "free_pulls_left": null,
  "daily_pulls_to_use": null,
  "count_to": null,
  "excluded_from_projection": false,
  "banner_uma": { ... BannerUma object ... },
  "banner_support": null,
  "banner_step_up": null
}
```

### `AnniversaryEvent` (from `anniversary_event_data`)

A dated campaign that sells discounted carat packs and grants selector tickets. Public.

It owns **no dates**: `start_date` / `end_date` are resolved by spanning the
`BannerTimeline` "Parts" it links to (earliest start, latest end), so it follows exactly
the same confirmed-or-predicted rules as everything else on the calendar. Both are
`null` when the campaign has no linked parts with resolved dates, and `is_predicted` is
true if **any** contributing part is predicted.

`main_start_date` is a **third** date, and the one most consumers want: when the event the
campaign is named after actually begins. An anniversary opens with a Part 1 run-up of
login rewards and only reaches the anniversary itself at Part 2, ~10 days later — so
`start_date` places the campaign's opening while `main_start_date` places the anniversary.
It is null exactly when `start_date` is, always falls inside the window, and equals
`start_date` for `new_year` and `campaign` rows, which have no run-up. Use it to place a
campaign on a calendar or to date a purchase; use `start_date`/`end_date` to describe the
campaign's span. Full rule: `backend/docs/data-model.md`.

```json
{
  "id": 8,
  "name": "3rd Anniversary",
  "event_type": "anniversary",
  "jp_cutoff_date": "2024-01-31",
  "image": null, "image_small": null,
  "accent_label": "",
  "start_date": "2027-07-17T22:00:00Z",
  "main_start_date": "2027-07-27T22:00:00Z",
  "end_date": "2027-08-19T21:59:59Z",
  "is_predicted": true,
  "applied_offset_days": 0,
  "products": [ AnniversaryEventProduct ],
  "banner_parts": [ { "banner_timeline": 142, "part_number": 1 } ]
}
```

`event_type` is one of `anniversary` / `new_year` / `campaign`: New Years campaigns and
one-off promotions sell and grant the same things as anniversaries, and this keeps them
in one table without the name lying about what a row holds.

> `AnniversaryEvent.event_type` is the **campaign kind**. It is not the timeline
> discriminated-union tag of the same name emitted by `EventTypeMixin` on
> `banner_timeline_data` / `champions_meeting_data` / `league_of_heroes_event_data`.
> Don't merge the two.

### `Scenario` (from `scenario_data`)

A training scenario — a new, optional way to play the game (URA Finals, Aoharu, Grand
Live, Hashire! Mecha Umamusume). Public. Grants no resources: it is purely a marker on
the timeline and in the calculator's section bands.

**There is no `end_date` key in this payload, and that is deliberate.** A scenario is
released and then stays available permanently — a newer scenario does not retire an older
one, it just tends to get played more because it is more rewarding. So there is no end to
report. It is omitted rather than emitted as a permanent `null`, because a
structurally-always-null field invites a consumer to render a range that doesn't exist.
This is the only collection on `/calculator-data` with a start and no end.

`start_date` is borrowed from the scenario's launch banner (`banner_timeline`) and follows
the same confirmed-or-predicted rules as everything else on the calendar; `is_predicted`
and `applied_offset_days` propagate from that banner. `start_date` is `null` when the
scenario has no linked banner, or that banner has no resolved start.

`image` is frequently `null`: scenarios get entered before their art exists, and every
consumer is expected to render without it.

**`image` and `image_small`** on a scenario, an `AnniversaryEvent`, a `ChampionsMeeting`, a `LeagueOfHeroes` and a guide's
`scenario`: `image` is the picture's light copy (WebP, at most 1280 px wide) once there is one, else the file the editor
uploaded; `image_small` is the 480 px copy for a thumbnail, `null` until there is one, and then `image` is the one to draw.
→ `calculatorapi/light_pictures.py`

```json
{
  "id": 3,
  "name": "Hashire! Mecha Umamusume",
  "image": null, "image_small": null,
  "banner_timeline": 142,
  "start_date": "2028-02-08T22:00:00Z",
  "is_predicted": true,
  "applied_offset_days": 0
}
```

`banner_timeline` is a bare id, not a nested object — the frontend already holds every
banner in `banner_timeline_data`, and it needs the id to pin the scenario's band directly
above that banner's row in the planner.

### `DailyLegendRaceRelease` (from `daily_legend_race_data`)

A batch of umas joining the Daily Legend Races. Public, cached with the rest of the
public payload. Start-only like `Scenario`: **no `end_date` key**, because a batch
arrives and stays.

`start_date` is the release's banner's resolved start plus the release's own
`offset_days`; `is_predicted` and `applied_offset_days` come from the banner
(`applied_offset_days` does **not** include the release's offset).

A release with no banner yet is **tentative**: it is sent with `start_date: null` and
`banner_timeline: null`, after every dated release, in the order the tentative ones
were entered (by `id`). The Legend Races tab lists it with no date; the Timeline skips
it. A release with no banner **and** no umas is a draft and is **not sent at all**.
`banner_timeline` is a bare id: the Timeline shows a release as a note on that banner's
card. `offset_days` is not sent; the date already includes it.

`umas` are sorted by rarity (★3 first), then name. `rarity` is resolved on the
server (`1` / `2` / `3`, blank counts as `3`), so the client never repeats that rule.

```json
{
  "id": 4,
  "name": "2nd Anniversary",
  "image": null,
  "banner_timeline": 75,
  "start_date": "2026-12-22T22:00:00Z",
  "is_predicted": true,
  "applied_offset_days": 0,
  "umas": [
    { "id": 12, "name": "Hishi Amazon", "image": "https://…/umas/…png", "portrait": "https://…/umas_borderless/…png", "portrait_layers": null, "rarity": 3, "game_id": 101201 }
  ]
}
```

### `AnniversaryEventProduct`

One purchasable line on a campaign. Packs and selectors share one shape, tagged by
`product_type` (`carat_pack` / `uma_selector` / `support_selector`) — narrow on the tag,
never on which fields happen to be set.

```json
{
  "id": 14,
  "product_type": "carat_pack",
  "name": "7500 Carat Pack",
  "usd_cost": 70.0,
  "paid_carat_amount": 7500,
  "webstore_multiplier": 1.1,
  "max_quantity": 10,
  "jp_cutoff_date": "2024-01-31",
  "jp_cutoff_date_override": null,
  "opens_with_part": null,
  "opens_at": "2026-12-01T22:00:00Z",
  "order": 1
}
```

`usd_cost` and `webstore_multiplier` are JSON **numbers**, not DRF's default
Decimal-as-string, so the client can do arithmetic on them directly.

`jp_cutoff_date` is already resolved against the campaign's — the client never has to
reimplement the fallback. `jp_cutoff_date_override` exposes the product's own value and
is `null` when the cutoff came from the campaign.

`opens_at` is the instant the product's paid carats credit: the start of part
`opens_with_part` when that part is linked and dated, else the campaign's
`main_start_date`. `opens_with_part` is the editor's raw value (`null` = the main part).

### `UserPlannedPurchase` (from `user_planned_purchase_data`)

`product` stays an integer id on both read and write — unlike planned banners, nothing is
nested, because the client already holds the whole campaign catalogue and joins on it.

```json
{
  "id": 2,
  "user": 1,
  "product": 14,
  "quantity": 3,
  "target_uma": null,
  "target_support": null
}
```

Which stats block a row belongs to (`income_profile`, null for the account's own) is not
serialized: the server sets it from the `plan_id` of the save, and a body can never name
one.

### `UserCampaignNote` (from `user_campaign_note_data`)

What the user wrote on one campaign. The same two keys in a response and in a save, in
`anniversary_event` order. There is no row id: the campaign identifies the note, and a
campaign without one has no row.

```json
{ "anniversary_event": 4, "note": "Uma selector here, skip the packs" }
```

### Legend Race marks (`user_legend_race_mark_data`)

The umas the user marked on the Legend Races page, as `Uma` ids, lowest first: `[1042, 1088]`.
The same ids as `daily_legend_race_data[].umas[].id` and `legend_race_event_data[].races[].uma_id`.

### `StarPieces` (from `user_star_piece_data`)

```json
{
  "version": 7,
  "rows": [
    { "uma": 1042, "pieces": 112, "pieces_at": "2026-12-30T18:04:11.120Z", "goal_kind": "unlock", "goal": null }
  ]
}
```

In the player's order, the umas they unmarked included. Written by `PUT /star-pieces`, never by `PATCH /calculator-data`.

### `UserStepUpSelection` (from `user_step_up_selection_data`)

One of the ten cards the user intends to select at a Select Step-Up banner. Keyed to the
**banner**, not to a planned row — "which ten would I pick here" is a fact about the banner,
so it needs no plan to exist and survives one being deleted.

`is_target` marks the step 5 pick, the copy the player chooses outright rather than being
handed at random. At most one per (user, banner).

`later_pick` is `null`, `2` or `3`: the later climb whose step 5 takes this card, on a
step-up sold more than once (`banner_count`). A climb nobody picked for repeats the one
before it. At most one row per (user, banner, climb). A climb past `banner_count` is stored
and served back, and the client ignores it.

Exactly one of `uma` / `support` is set, and it must match the step-up's `card_type`. An
empty slot is an **absent row**, never a row with no card.

**No rate reads this.** The step-up target rate is 3% ÷ 10 and holds whichever ten are
chosen, so a partial or empty selection changes no carat or odds figure. The
client takes two things from it: which card each climb's certain copy is of, and the
`is_target` card's release date when the row reserves a copy (a reserved copy on a step-up
is a copy of that card, and its date decides which selector tickets can pay).

```json
{
  "id": 7,
  "user": 1,
  "banner_step_up": 3,
  "uma": 41,
  "support": null,
  "slot": 5,
  "is_target": true,
  "later_pick": null
}
```

Validation returns `400` for: a card whose type does not match the pool, a `slot` outside
1–10, a `later_pick` other than 2, 3 or `null`, a row naming neither card or both, a card no selector can take (a time-limited or
non-★3 uma, an SR or R support card), and a card released on JP after the campaign's
`jp_cutoff_date`. The last two **grandfather pairs the user already had stored**, so an
editor narrowing a cutoff cannot 400 a plan its owner never touched.

### `BannerUma`
```json
{
  "id": 1,
  "name": "string",
  "free_pulls": 0,
  "is_recommended": false,
  "admin_comments": "string | null",
  "banner_timeline": { ... BannerTimeline below, without event_type, banner_umas, banner_supports, anniversary_event and banner_step_ups ... },
  "umas": [ { "id": 1, "name": "string", "image": "url | null", "portrait": "url | null", "portrait_layers": "object | null", "admin_comments": "string | null", "purpose": "string", "first_jp_date": "ISO8601 | null", "is_time_limited": false, "is_three_star": true, "rarity": "1 | 2 | 3 | null", "game_id": "int | null" } ],
  "rate_up_picks": "int | null",
  "rate_overrides": { "<uma id>": 0.005 }
}
```

An uma's `image` is the game's bordered card art and `portrait` is `Uma.portrait`: the
borderless cut when the row has one, else the same bordered art. The site draws umas from
`portrait` inside a frame of its own (frontend `FramedUma`); `image` stays for anything
that still wants the game's frame. Every uma on `/calculator-data` carries both, the Daily
Legend Races ones included.

**`portrait_layers`** rides beside `portrait` on every route that sends it: `{"base": url,
"foreground": url}` or `null` (`Uma.portrait_layers`, notes/layered-uma-art-plan.md). The
layered art: a square base, the site's frame over it, then a foreground on a canvas a sixth
taller (above) and 16/360 wider each side, drawn over the frame. Only a full pair is sent;
a framed uma draws it in place of `portrait`, a frameless one never does. The same key is on
the PvP catalogue and guide umas, the Daily Legend Races umas, the Encyclopedia's uma page
and outfit rows, the skill pages' umas, and the gallery `poster`. `GET /umas` rows,
`GET /account`'s `oshis` (as `layers`) and the profile card's `favorites` (as `layers`)
carry it too, and `GET /account` sends `avatar_layers` beside `avatar_url`.

**`portrait_layers_small`** is beside every `portrait_layers`, in the same shape: lossless copies of the two files (the base
192x192, the foreground 209x224), for wherever that is as many pixels as the screen shows: 64 px wide on a phone's 3x
screen, 192 on a plain one. The site lets the browser pick (frontend `utils/smallArt.ts`). `null` until both
copies exist, and then `portrait_layers` is the one to draw. Beside a `layers` it is `layers_small`, and beside
`avatar_layers`, `avatar_layers_small`. → `calculatorapi/small_uma_art.py`

`support_cards` are the banner's SSRs (rarity 3 or null), the cards a planner row draws;
`other_rate_ups` its SR and R rate-ups, SRs first, each with `display`, how the Timeline
shows it (`data-model.md`, "Rate-up rates"). A Timeline row's `banner_supports` carry both lists
too, with each card's `recommendation`. The odds read both.

`rarity`, `rate_up_picks` and `rate_overrides` are the **inputs to the rate-up rule** the
client applies (`data-model.md`, "Rate-up rates"). `rarity` is the game's star count, null
until imported (read it as 3). `rate_up_picks` is set only on select banners: how many of
the listed cards the player picks. `rate_overrides` maps a card id to its rate as a decimal,
for the cards on this banner that break the rule; it is `{}` on nearly every banner, and
its keys are strings because JSON object keys always are.

`is_recommended` is the editorial "Recommended" flag, set **per banner** — the uma and
support banners sharing a window are flagged independently, and `BannerStepUp` has no such
field. Presentation only: it stars the planner dropdown's option and gives the Timeline
panel its SSR treatment; no projection reads it.

`purpose` on a nested uma or support card is its **public** one-liner (at most 100
characters), rendered as the overlay on its Timeline tile. Never `null` — `""` means none.
Unlike the per-banner `recommendation` on `banner_timeline_data`'s cards, it describes the
card itself, so it is identical on every banner the card appears on.

`game_id` on a nested uma or support card is the key of its Encyclopedia page
(`/app/umas/<game_id>`, `/app/cards/<game_id>`), which the Timeline's tiles link to. `null`
until the card is imported, and always `null` for a placeholder card, which has no page.

`first_jp_date` on a nested uma or support card is the earliest JP banner it appeared
on, derived server-side (never stored) and the key the **temporal** half of selector
eligibility is judged on: a selector may only take cards released on JP on or before its
cutoff, inclusive. `null` means the card has never been featured on a banner in our data —
treat that as *unknown*, not *ancient*; eligibility refuses `null` under a real cutoff.

`is_time_limited` / `is_three_star` are the **intrinsic** half, and appear on umas only. A
support card's intrinsic gate is its `rarity`: an SR or R card is refused at any cutoff
(null counts as SSR). `is_three_star` is computed from the uma's `rarity` (3,
or unknown, reads `true`); the wire field is a plain boolean either way. Both are
independent of the cutoff: a `true` / `false` here bars the uma from every selector and step-up there is,
including one with a `null` (unrestricted) cutoff. A client must check both halves. See
`calculatorapi/eligibility.py`.

### `BannerSupport`
```json
{
  "id": 1,
  "name": "string",
  "free_pulls": 0,
  "is_recommended": false,
  "admin_comments": "string | null",
  "banner_timeline": { ... },
  "support_cards": [ { "id": 1, "name": "string", "image": "url | null", "admin_comments": "string | null", "purpose": "string", "first_jp_date": "ISO8601 | null", "rarity": "1 | 2 | 3 | null", "game_id": "int | null", "image_borderless": "url | null", "card_type": "speed | stamina | power | guts | wit | friend | group | ''", "character_id": "int | null (the key into `character_nicknames`)" } ],
  "other_rate_ups": [ { "...": "a support card, as above", "display": "named | picture | hidden" } ],
  "rate_up_picks": "int | null",
  "rate_overrides": { "<support card id>": 0.005 }
}
```

The rate-up inputs mean what they do on `BannerUma`; a support card's `rarity` is R / SR /
SSR as 1 / 2 / 3. `image_borderless` and `card_type` are what the client's card frame
(`FramedCard`) builds a card from, as the PvP catalogue sends them; the art is null until
uploaded, and the card then keeps its bordered `image`. A story event's cards carry the same two.

### `BannerStepUp` (from `banner_step_up_data`)
```json
{
  "id": 1,
  "kind": "step_up | scout | stamp",
  "banner_timeline": { ... },
  "own_end": false,
  "anniversary_event": "12 | null",
  "name": "5th Anniversary ★3 Select Step-Up",
  "card_type": "uma | support",
  "banner_count": 2,
  "groups": "",
  "max_steps": 10,
  "jp_cutoff_date": "ISO8601 date | null",
  "image": "url | null",
  "admin_comments": "string | null",
  "order": 0,
  "game_banners": [
    { "id": 1, "game_id": 50201, "label": "Mile", "image": "url | null", "card_game_ids": [100201, 100301] }
  ]
}
```

`game_banners` is what the game sells under this one row, in order: eight for a batch of eight
scouts, one for a step-up or a Stamp Banner, none until an editor enters them. `card_game_ids` are
the ★3 umas or SSR cards that scout can give, `game_id`s of `/umas` or `/support-cards`; empty on the
other two kinds. It is only sent here and in `banner_step_up_hidden_data`: a planned row's nested
`banner_step_up` leaves it out.

`banner_timeline` is nested exactly as it is on `BannerUma` / `BannerSupport`, which is
what lets the client resolve all three kinds of planner row through one code path. Its `end_date`
and `is_predicted` are this banner's, though: a paid banner can stay open after its window
(`docs/data-model.md`, "An end of its own"). `own_end` is true when it does, and every other key is
the window's, `jp_end_date` and `global_end_date` included. A planned row's nested
`banner_step_up` is resolved the same way.

`kind` is what the banner sells: a five-step ladder with ten picks, guaranteed scouts at
one flat price each (`calculation_constants.paid_scout_cost`), or pulls that collect stamps
(`stamp_pull_cost` each, with the chances of 1 to 5 stamps in `stamp_odds`, in percent). `groups` is a scout batch's
own words for what each one gives cards from; it is empty on a step-up.

Two fields are derived server-side rather than left to the client:

* `max_steps` — `banner_count * 5`, `banner_count` on a scout, or 170 pulls on a Stamp Banner. A step-up runs five steps
  per banner, and sending the product keeps the count and the rule that interprets it together.
* `jp_cutoff_date` — the **campaign's** cutoff, folded in the same way
  `AnniversaryEventProduct` folds it. A step-up's candidates are back-catalogue cards
  released on JP on or before this date. `null` means unrestricted. Read it from here
  rather than joining `anniversary_event_data`.

`anniversary_event` and `jp_cutoff_date` are both `null`, never missing, on a scout or
Stamp Banner sold with no campaign.

`anniversary_event` is the campaign's **FK id only** — the campaign itself arrives in
full under `anniversary_event_data`, and nesting it here would repeat the whole product
catalogue once per step-up.

There is **no step-up equivalent of `free_pulls` or featured cards.** A step-up grants no
free pulls, and the player picks their own cards from the back catalogue, so there is no
`umas` / `support_cards` array to send.

### `StoryEvent` (from `story_event_data`)

An event and the free rewards it gives, for the Timeline row under its banner: a story
event, a main story chapter, an anniversary's missions or a special event (`kind`). This key
is what the Timeline draws; the planner's event income comes from the same rows, but through
`income_ledger` (every row with `in_income` on, shown or not), never from this key. Its cards
and umas never reach selector eligibility. Only events the Timeline shows
(`timeline_visibility.shown_events`: an editor's switch, else a built-in kind or a picture) and
can place under a banner are sent (their own banner, else the one running at their start).
Legend Race events are never here; they are `legend_race_event_data`.

`optional_story_event_data` is the same shape: the events the Timeline leaves out by default
that a reader can switch on, a kind at a time, in its filter (`timeline_visibility.optional_events`:
hidden by the automatic rule alone). An event an editor set to Hide is in neither list. The two
never share an event, and only the Timeline reads this one.

- `kind` is one of the four built-in kinds, `"story"`, `"main_story"`, `"anniversary"` or
  `"special"`, or the slug of a kind the editors added (`EventKind`, e.g. `"login_gift"`). An
  added kind brings its label and its place among a banner's events as `kind_label` and
  `kind_order` (both null for the built-in four), and its picture as `image` when the event
  has none. `game_id` is the game's id within its kind, null on an event an editor made by hand.
- `end_date` is null on a `main_story` chapter, which never closes. `claim_end_date` is set on
  `story` events only. Any other kind of event, predicted from its banner, runs its JP length
  from the banner's start.
- `umas` lists free characters (a main story chapter's), with what a framed uma tile needs
  (`portrait`, `portrait_layers`) and no selector keys. `cards` stays support cards only.

- `name` is the name a player reads: Global's, else the editors' working name, else `""`
  (the client says "Story event"). The Japanese name is never sent.
- Dates are the game's own once Global has run the event (`is_predicted: false`), else the
  linked banner's resolved window (with its `is_predicted`) or, for a kind with dates of its
  own (`EventKind.date_source`), a prediction from its JP dates. `claim_end_date` is the last
  moment to claim rewards: the game's, else `end_date` + 3 days
  (`predictions.STORY_EVENT_CLAIM_DAYS`).
- Rewards are the event's own, not its banner window's income.
- Each card's `title` is Global's only, never UmaTL's (it would need a credit line); a card
  Global hasn't titled sends `""`. `game_id` is null for a placeholder. There is no
  `first_jp_date` on purpose. Every event gives five copies of each card, so no count is sent.

```json
{
  "id": 1,
  "kind": "story",
  "kind_label": null,
  "kind_order": null,
  "game_id": 1022,
  "name": "Sweet Memories Teatime",
  "image": "url | null",
  "banner_timeline": 72,
  "start_date": "ISO8601 | null",
  "end_date": "ISO8601 | null",
  "claim_end_date": "ISO8601 | null",
  "is_predicted": false,
  "applied_offset_days": 0,
  "carat_amount": 2160,
  "uma_ticket_amount": 2,
  "support_ticket_amount": 2,
  "ssr_shard_amount": 3,
  "sr_shard_amount": 3,
  "cards": [
    {
      "id": 412, "name": "Hishi Akebono", "title": "[Fondente Smile]",
      "image": "url | null", "image_borderless": "url | null", "card_type": "speed",
      "rarity": 3, "purpose": "", "game_id": 30133,
      "must_get": false, "note": ""
    }
  ],
  "umas": [
    {
      "id": 199, "name": "Special Week (Commander)", "title": "[Ruler of Japan]",
      "image": "url | null", "portrait": "url | null", "portrait_layers": "object | null",
      "rarity": 3, "purpose": "", "game_id": 100103, "must_get": false, "note": ""
    }
  ]
}
```

(`umas` is empty on a story event; the example shows a main story chapter's shape.)

### `LegendRaceEvent` (from `legend_race_event_data`)

A limited-time Legend Race event and its races, for its rows on the
Timeline (the Legend Races page lists only the daily races). Not a `DailyLegendRaceRelease`: those are the permanent daily races. It is a
`StoryEvent` row whose kind's `schedule` is `legend_race`. `start_date` / `is_predicted` follow
the event's own rule (`StoryEvent` above); each race's dates are the fixed step from it, three
days apart at the daily reset (`predictions.legend_race_dates`), and `end_date` is the last
race's end. `banner_timeline` is the banner running at its start, or `null`; `on_timeline` is
`false` when an editor hid it there. `image_is_logo` is true when the race's `image` is only
her name logo, so the site draws her portrait beside it.

```json
{
  "id": 310, "name": "string", "image": "url | null",
  "start_date": "ISO8601 | null", "end_date": "ISO8601 | null", "is_predicted": true,
  "carat_amount": 0, "ssr_shard_amount": 0, "sr_shard_amount": 0,
  "races": [
    {
      "id": 41, "uma_id": 12, "name": "Hishi Amazon", "game_id": "int | null",
      "portrait": "url | null", "portrait_layers": "object | null",
      "image": "url | null", "image_is_logo": false,
      "start_date": "ISO8601 | null", "end_date": "ISO8601 | null",
      "carat_amount": 0, "ssr_shard_amount": 0, "sr_shard_amount": 0
    }
  ],
  "banner_timeline": 72, "on_timeline": true
}
```

### The ranks (`club_rank_data`, `team_trials_rank_data`, `champions_meeting_rank_data`, `league_of_heroes_rank_data`)

A club or Team Trials rank is `{ "id", "name", "income_amount" }`. A Champions Meeting or
League of Heroes rank adds its tickets, shards and payouts (the last two keys are explained
under `IncomeLedgerRow`):

```json
{
  "id": 1, "name": "string", "income_amount": 3800,
  "uma_ticket_amount": 0, "support_ticket_amount": 0, "ssr_shard_amount": 0, "sr_shard_amount": 0,
  "day_amounts": [],
  "rewards": [ { "from_event_number": 30, "income_amount": 3800, "day_amounts": [] } ],
  "finals_league": "graded", "finals_group": "A", "finals_place": 1
}
```

The last three are on a Champions Meeting rank only: the Finals result the finish is
(`graded` / `open`, `A` / `B`, 1 to 3), or `""`, `""` and `null` on a rank that is none.

### `IncomeLedgerRow` (from `income_ledger`)

The flat, date-sorted timeline the projection queries for cumulative income totals, instead of accruing income window by window as it walks. Assembled by `calculatorapi/ledger.py` from the event rows (`StoryEvent` with `in_income` on), `ChampionsMeeting` and `LeagueOfHeroes`, with the dates resolved for this request; no prediction of its own.

`kind` is `event`, `champions_meeting` or `league_of_heroes`; every row has the same keys. An
event row (a story event paying 2,160 carats over 4 days):

```json
{
  "date": "2026-12-01T22:00:00Z",
  "kind": "event",
  "source_id": 1,
  "name": "Sweet Memories Teatime",
  "is_predicted": false,
  "event_number": null,
  "payouts": ["2026-12-01T22:00:00Z", "2026-12-02T22:00:00Z", "2026-12-03T22:00:00Z", "2026-12-04T22:00:00Z"],
  "tickets_at": null,
  "shards_at": null,
  "event_kind": "story",
  "day_carats": [540, 540, 540, 540],
  "carats": 2160,
  "uma_tickets": 2,
  "support_tickets": 2,
  "ssr_shards": 3,
  "ssr_crystals": 0,
  "sr_shards": 3,
  "sr_crystals": 0,
  "hint_books": [10, 6, 2, 1]
}
```

Seven things to know:

- **`date` is the instant the reward lands** — an event's resolved start (on a Legend Race event, each race's start); for a race event, its resolved **end less that kind's `RACE_REWARD_LEAD_TIME`**. A Champions Meeting or League of Heroes settles its placements at the daily reset **a day before** its window closes, so its row sits a day ahead of the end date the timeline shows (LoH since 2026-10-29; it used to be dated at its end). The offset is a `timedelta` of 23:59:59, so it preserves time of day — a CM closing 21:59:59 pays at 22:00:00 the day before. The client credits each payout to a banner when its instant is `<= banner end`, so a CM ending the day after a banner gives that banner its earlier days but not what lands on `date`, which arrives after the banner closes.
- **`event_kind` and `day_carats` are set on `event` rows** (`ledger._event_rows`): the event's kind, and on a multi-day event the carats each of `payouts` brings (`reward_schedule.py`; day k is `round(rest x k / days) - round(rest x (k - 1) / days)`, the first day also carrying `first_day_carats`; the rule is in `income-calculation.md`, "Event Rewards"). `carats` is the WHOLE event, so a client that predates `day_carats` counts it all at `date`. An event that pays in one go has `payouts` and `day_carats` empty. Tickets and shards always come at `date`. A Legend Race event is one row per race, at that race's start, with that race's carats and shards. Null / `[]` on race rows.
- **`hint_books` is `[Book, Textbook, Rare Book, Rare Textbook]`**, what an event pays at `date` (`StoryEvent.hint_book_amount` and its siblings), and null on every row that pays none. An event that pays only hint books is a row with every amount field at 0.
- **`payouts` lists the instants a row pays, one per payout day.** On a multi-day `event` row the first is `date` and the later days follow the event's `later_days_at`. On a race row there are 5 for a CM and 8 for an LoH (`calculatorapi/race_payouts.py`), the last always equal to `date`. **`tickets_at` / `shards_at`** are when a race event pays the rank's tickets and its shards (a CM both with the finals, at `date`; an LoH shards on day 3, tickets on day 4), each one of `payouts`; null on `event` rows. Each CM / LoH rank, and each of its `rewards` rows, carries `day_amounts`, the carats paid at each of those instants (`[]` = the rank pays everything at `date`; on a `rewards` row, the rank's own split scaled to the row's total).
- **Race rows carry no amounts.** `champions_meeting` / `league_of_heroes` rows are indicators; what a placement pays depends on the user's rank row, which only the client knows. Every amount field is still present (as `0`), so the client never guards on shape. The crystal fields are `0` on `event` rows too: events carry no crystals.
- **`event_number` says which race event a row is**: `cm_number` / `loh_number` on race rows, `null` on `event` rows. It exists because what a rank pays depends on the event's number: each CM / LoH rank in `/calculator-data` carries `rewards`, `[{"from_event_number": 30, "income_amount": 3800}, ...]` ascending, and the client pays the largest `from_event_number` at or below the row's number, else the rank's own `income_amount` (`raceRewardAmount` in `frontend/src/utils/incomeLedger.ts`). The public `/championsmeetingranks` and `/leagueofheroesranks` carry the same list. The number rather than `source_id`, because it is the identity the game uses, and it is stable across databases.
- **No rows are filtered by "today".** The ledger is a set of dated facts, past ones included; the projection applies its window client-side, to each payout instant on its own rather than to the row: `now <= instant <= end` for event rows, and `today <= instant <= end` for race rows, where `today` is midnight UTC and the instants are each of `payouts` (that day's carats), `tickets_at` and `shards_at`. So a banner that ends mid-event gets the days already paid, and the next banner the rest. Rows with no *resolvable* date are dropped, since a ledger row's only purpose is its position on the calendar.

### `HintBookStock` (from `hint_book_stock_data`)

The hint books no event pays, in date order within each `source`. **Once, at `start`:** `shop_club_once`,
`transfer_event`, `monies_shop`, `outing`, `daily_race`. **One row per change:** `shop`, `shop_rainbow`,
`shop_gold`, `shop_silver`, `shop_club` (a month), `transfers` (a week), `pass_free` (a finished pass) and
`pass_paid` (added on top by buying it). Such a row is in force from `start` until the same source's next one; before the first,
that source gives none. `start` may be a prediction, and is null on a paid step that is there from the
pass's launch. → `data-model.md` ("`HintBookStock`")

```json
{
  "source": "shop", "start": "2025-11-11T22:00:00Z",
  "hint_book_amount": 4, "hint_textbook_amount": 2, "rare_hint_book_amount": 2, "rare_hint_textbook_amount": 1
}
```

### `CareerPeriod` (from `career_periods`)

When starting a career costs half the TP, or its races pay two or three times the carats, and the
two changes to careers that start on a day and never end. Oldest first, past ones included, the same for every visitor
(`calculatorapi/career_periods.py`; the dating rule is in `data-model.md`, "Career periods").

```json
{ "kind": "tp", "value": 15, "start": "2027-01-18T22:00:00Z", "end": "2027-02-07T21:59:59Z" }
```

- **`kind`** is `tp` (`value` is what a career costs in TP: 15, or 10) or `rewards` (`value` is a
  percentage of the usual race carats, 200 or 300).
- **A change that never ends has `end: null`**: `reroll_pack` (a reroll costs its owner `value`, 0) and `daily_pack_rewards` (`value` is
  the percentage points the Daily Carat Pack adds to whatever a race pays that day: 100 makes 100 into
  200 and 300 into 400). One that is missing has no date yet, so it hasn't started. A client skips a
  kind it doesn't know.
- **A daily reset (15:00 UTC) between `start` and `end` is a day of the period.** The client asks
  each reset whether it is inside one, so two periods of a kind that overlap count once.
- **No carats.** What a day costs or pays depends on the player's own numbers.

### `CalculationConstants` (from `calculation_constants`)

Every tunable number the carat projection uses, from a singleton row edited in
Django admin under **Configuration → Calculation constants**. Served on every
request so an edit takes effect on the next page load without a deploy.

Field names and meanings come straight from
`calculatorapi/models/calculation_constants.py`, where each carries a `help_text`
saying what it is. The frontend mirrors the shape in
`src/types/constants.ts` and falls back to `DEFAULT_CONSTANTS` when the key is
absent.

Five things to know:

- **`star_pieces_to_star_4` (200) and `star_pieces_to_star_5` (300) are one step each**: what a player at 3 stars has to
  hold, then at 4. `null` means that star isn't offered as a goal.
- **The Champions Meeting ticket table is lists**: `cm_carats_graded_round1`,
  `cm_carats_graded_round2_a`, `cm_carats_graded_round2_b` and the three `cm_carats_open_...`
  are carats for 0 to 5 wins (six numbers each); `cm_finals_open_b_carats`, `..._later_carats`,
  `..._uma_tickets` and `..._support_tickets` are 1st to 3rd (three each).
  → `docs/income-calculation.md` ("What a logged Champions Meeting ticket paid")
- **The decimal fields arrive as numbers, not strings.** DRF serialises
  `DecimalField` as a string by default; these are coerced to floats because the
  client feeds them straight into arithmetic, and `"0.664" * 2` is a silent `NaN`
  in JavaScript rather than an error. Affects `prediction_factor`,
  `step_up_target_rate` and the
  ten rate-up constants (`rate_up_rate_1..3`, `rate_up_pool_1..3`, and the support
  cards' `support_rate_up_rate_1..2`, `support_rate_up_pool_1..2`) and `total_rate_2`.
  **Every `DecimalField` added here needs the same coercion**, and a test walks the
  model to enforce that — a missed one is not a type error anywhere, just a `NaN`
  deep in the odds.
- **`training_pass_start_date` is a plain `YYYY-MM-DD` calendar day**, not a
  datetime.
- **The eight PvP milestones are hours after an event's start date** (negative = before):
  `cm_registration_opens_hours` (-72), `cm_round_two_hours` (48),
  `cm_finals_registration_closes_hours` (108), `cm_finals_hours` (120), and the same four
  `loh_*` names, which are `null` until League of Heroes' schedule is known. Round 1 is
  the start date itself. The PvP page shows a date per non-null milestone.

`id` is deliberately excluded — there is only ever one row.

### `ChangelogEntry` (from `GET /changelog`)

Entries are returned newest-first by `date`, then `id`. `version` is an optional label
(empty string when unset). `anchor` names the entry in a link, `/changelog#<anchor>`: its
version, else its key, else its id.

`notes` holds the entry's words in a small slice of Markdown: paragraphs, `## ` headings, `- `
lines, `  - ` lines under them, `**bold**`, links to `/...` or `https://...`, and
`![words](name.webp)` pictures (`changelog_notes.py`). It is `""` on an entry from before 2026-12-31, whose words are its
`changes`, ordered by `order`, each `category` one of `"added"`, `"fixed"`, `"changed"`.
An entry with `notes` also gets `changes`, made from them for a page that can't read `notes`:
every line flat, `"changed"`, with a negative `id`. Draw `notes` when there are any. That
copy goes one release after it ships.

`pictures` is there only when the notes have some: `{"name.webp": {"src":
"/static/changelog/name.1a2b3c4d5e6f.webp", "width": 1440, "height": 900}}`, by the name in the
notes. `src` is on the API's server, outside `/api`. Draw nothing for a name that isn't in it.

```json
{
  "id": 1,
  "anchor": "v1.2",
  "title": "string",
  "version": "v1.2",
  "date": "YYYY-MM-DD",
  "notes": "",
  "changes": [
    {
      "id": 1,
      "category": "added",
      "text": "string",
      "order": 0
    }
  ]
}
```

### `SiteContent` (from `GET /site-content`)

Public, read-only. Everything the admin's **Site content → Pages** and
**FAQ** hold, uncached, in one response, plus `latest_video` and `changelog_date`. The frontend build fetches it once and bakes the
words into the prerendered HTML (`scripts/prerender.mjs`); a loaded page fetches
it once more after hydration and swaps in anything edited since. Writes happen
only in the Django admin.

`pages` is ordered by `slug`. `faq` is ordered by category `order`, then each
category's `items` by their `order`. `body` and `answer` are markdown. `slug` on a
FAQ item is its anchor on the FAQ page (`/faq#do-i-need-an-account`); on a page it
is one of a fixed set (`about`, `carat-income-guide`, `daily-legend-races`, `pvp-guides`) that the frontend routes
by. `updated_at` is the last save, shown on the page as "Last updated".

`latest_video` is the one field not from the database: the newest long-form upload on Henry
Handsome Derby's channel (no streams, no Shorts), which the home page plays. The server reads
YouTube's public feed at most every 15 minutes (`youtube_feed.py`, 5 s timeout) and keeps the
last good answer for 7 days through a failed fetch. `null` when no fetch has ever worked; the
home page then plays its fixed video.

`changelog_date` is the newest changelog entry's date, `null` with no entries: the home page's
"Updated 2 days ago", which used to cost it the whole of `GET /changelog`.

```json
{
  "pages": [
    {
      "slug": "about",
      "title": "About",
      "meta_description": "string",
      "body": "markdown",
      "updated_at": "YYYY-MM-DDTHH:MM:SS.ffffffZ"
    }
  ],
  "faq": [
    {
      "slug": "using-the-calculator",
      "title": "Using the calculator",
      "items": [
        {
          "slug": "do-i-need-an-account",
          "question": "string",
          "answer": "markdown",
          "show_on_homepage": true
        }
      ]
    }
  ],
  "latest_video": {
    "video_id": "string (11 characters)",
    "title": "string",
    "published_at": "YYYY-MM-DDTHH:MM:SSZ"
  },
  "changelog_date": "YYYY-MM-DD"
}
```

### `Supporters` (from `GET /supporters`)

The public Patreon thank-you list rendered on the home page. Read-only by
construction: `PatreonSupporterViewSet` defines `list` and nothing else, so the
router never routes a write to it.

**A row's `display_name` is the supporter's SITE display name**, never their Patreon
name. Only active supporters whose Patreon is linked to an account with a display name,
`show_name_on_supporters` on and not `publishing_blocked` appear as rows
(`NAMED_ON_SUPPORTER_LIST`); everyone else who is active is represented solely by
`anonymous_count`. Rows are ordered by tier, then pledge date, then name.
`is_active` and `patron_since` are editorial state and are deliberately absent from the
wire.

`tiers` is the full ordered tier list, sent so a client can render an ordering
or legend; `tier_name`/`tier_order` are flattened onto each supporter because
the list renders inline and needs nothing else about the tier. Both are `null`
for a supporter with no tier.

`portrait` and `portrait_layers` are the supporter's account picture (their first
favourite uma with art, and its layered pair `{"base", "foreground"}` or `null`),
the same picture the gallery shows beside their posts, built by
`public_identity.supporter_list_portraits`. **Only for a row whose tier clears
`benefits.SUPPORTER_LIST_PICTURE`** (Champion Class, the top tier); `null` for every
other row, and for a Champion with no favourite that has art. Draw it with
`FramedUma`. The picture rides on being named, so every brake on the name above
also hides it. An API older than this field omits both keys, which a client reads
as no picture.

```json
{
  "tiers": [
    { "id": 1, "name": "Champion Class", "order": 0 },
    { "id": 2, "name": "Junior Class", "order": 3 }
  ],
  "supporters": [
    {
      "id": 7,
      "display_name": "string",
      "tier_name": "Champion Class",
      "tier_order": 0,
      "portrait": "https://…/umas/100101.png",
      "portrait_layers": { "base": "https://…", "foreground": "https://…" }
    },
    {
      "id": 1,
      "display_name": "string",
      "tier_name": "Junior Class",
      "tier_order": 3,
      "portrait": null,
      "portrait_layers": null
    }
  ],
  "anonymous_count": 16
}
```

### `BannerTimeline` (from `banner_timeline_data`)

The `banner_timeline_data` key uses an expanded serializer that nests uma and support banners (including per-card/uma recommendation text from the through table), distinct from the flat `BannerTimelineSerializer` used inside `BannerUma`/`BannerSupport` objects.

**Date fields.** `start_date`/`end_date` are the **resolved** global dates: the confirmed global dates when set, otherwise dates **predicted** from the JP schedule (see `backend/calculatorapi/predictions.py`). `is_predicted` is `true` when they are an estimate. The raw source fields (`jp_start_date`, `jp_end_date`, `global_start_date`, `global_end_date`) are also exposed; `global_*` is null until a banner is officially confirmed. The same resolved values and `is_predicted` appear on every nested `banner_timeline` (inside `banner_uma_data`, `banner_support_data`, and `user_planned_banner_data`), keyed consistently by timeline id.

**Schedule offsets.** `schedule_offset_days` is the row's own manual correction to the prediction (0 for almost every row); `applied_offset_days` is the cumulative total — its own plus every offset earlier in the calendar — **already baked into** `start_date`/`end_date`. Both are 0 on confirmed rows, which offsets never touch. The cascade spans banners, Champions Meetings and League of Heroes together, so a banner's offset can show up as a non-zero `applied_offset_days` on a later Champions Meeting. `applied_offset_days` is diagnostic only — the dates are complete without it. See `backend/docs/data-model.md` for the rule. **Relative offsets** (banners only): `offset_relative_to` / `offset_own_point` / `offset_relative_days` / `offset_reference_point` place a banner against an earlier one; `rule_offset_days` is the offset the pass worked out for it (a decimal, null without a rule or when it can't apply) and `rule_met` whether the final dates obey it. `applied_offset_days` can then be a decimal (two places). See "Relative offsets" in `backend/docs/data-model.md`.

**`event_type`.** A constant tag identifying which model a row came from. The frontend merges `banner_timeline_data`, `champions_meeting_data` and `league_of_heroes_event_data` into one sorted timeline array and narrows on this. It exists because the three shapes are **not** reliably distinguishable structurally: `ChampionsMeeting` and `LeagueOfHeroes` are field-identical apart from their number, and a `BannerTimeline` shares every base field with both. Emitted by `EventTypeMixin` (`calculatorapi/views/mixins.py`) on the three serializers that feed those keys — *not* on the flat `BannerTimelineSerializer` used for nested banners.

```json
{
  "id": 1,
  "name": "string",
  "event_type": "banner_timeline",
  "banner_category": "standard",
  "start_date": "ISO8601 (resolved: confirmed or predicted)",
  "end_date": "ISO8601 (resolved: confirmed or predicted)",
  "is_predicted": false,
  "jp_start_date": "ISO8601 | null",
  "jp_end_date": "ISO8601 | null",
  "global_start_date": "ISO8601 | null",
  "global_end_date": "ISO8601 | null",
  "schedule_offset_days": 0,
  "applied_offset_days": 0,
  "offset_relative_to": "banner id | null",
  "offset_reference_point": "start | end",
  "offset_own_point": "start | end",
  "offset_relative_days": 0,
  "rule_offset_days": "number | null (5.04)",
  "rule_met": "bool | null",
  "image": "url | null",
  "banner_umas": [ { "id": 1, "name": "string", "free_pulls": 0, "is_recommended": false, "admin_comments": "string | null", "umas": [ { ...uma + "recommendation": "string | null" } ] } ],
  "banner_supports": [ { ... } ],
  "anniversary_event": { "id": 8, "name": "3rd Anniversary", "event_type": "anniversary", "accent_label": "", "image": "url | null", "part_number": 2 },
  "banner_step_ups": [ { "id": 1, "name": "string", "card_type": "uma | support", "banner_count": 2 } ]
}
```

**`banner_category`** is what kind of window this is (standard, race-prep rerun, revival...),
which picks its look on the Timeline. It is not the uma / support "banner type". Values and
rule: `data-model.md`, "`BannerTimeline.banner_category`".

**`banner_step_ups`.** Paid banners (step-ups, scouts and Stamp Banners, told apart by `kind`) running in this window, as a summary — the full
records are sent under `banner_step_up_data`. Reusing `BannerStepUpSerializer` here would
nest `banner_timeline`, which is the very row this hangs off, sending each timeline back
inside itself.

A hidden one (`is_shown` off) is left out. Because a step-up's FK points at the campaign
**Part** it runs in, its step-ups are on exactly one timeline row per campaign. The frontend sums it
per pool into a chip such as "2 ★3 + 3 SSR Step-Up".

**`anniversary_event`.** The campaign this banner is a Part of, or `null`. A flat summary
rather than the full `AnniversaryEvent`: the timeline only needs enough to draw the
attached strip, and the same campaign is already sent in full — with its products — under
`anniversary_event_data`. Nesting it here would repeat the whole catalogue once per Part.
Note the link is owned entirely by `AnniversaryEventBanner`; `BannerTimeline` itself has
no campaign column.

### `ChampionsMeeting` (from `champions_meeting_data`)

Same **resolved-date** contract as `BannerTimeline`: `start_date`/`end_date` are the confirmed global dates when set, otherwise dates **predicted** from the JP schedule; `is_predicted` flags an estimate; the raw `jp_*`/`global_*` fields are exposed (`global_*` null until confirmed). Champions Meetings resolve against their own anchor set, independent of banners and League of Heroes. Schedule offsets are the one exception — they cascade across all three content types, so `applied_offset_days` here may originate from a banner.

**Course details.** `track` through `direction` are hand-entered in the admin and unknown until a meeting is announced. The columns are non-null, so "unknown" is a **sentinel, not a null**: `"TBD"`. Clients should treat it as "not announced" rather than displaying it raw.

**`course`**: the course the map draws, from the game's own files (`RaceCourse`, `views/race_course.py`), or `null` when the event has none yet or an editor hid its map. Every number is metres from the gate; a stretch in none of `corners`, `straights` and `slopes` is a gap the game leaves. `corners[].number` is the game's own (counted back from the finish in fours, so the final corner is 4; -1 is a normal corner the game numbers oddly). `straights[].front` is the game's straight type. `slopes[].slope` is percent times 10,000 (20000 is a 2% climb, negative is downhill). `surface_changes` lists where the ground changes, e.g. a dirt course that starts on turf. `later_laps` (`inside` / `outside`) is how a course over one lap draws its later laps. The real shape is not here: it has its own endpoint, below. About 0.5 to 1.3 KB an event (2 KB gzipped for every event together).

**`GET /race-courses/<course id>/shape`** (public; 404 for a missing course or a hidden map): `{"shape": [[x, y], ...]}`, the course path the map's track view draws, fetched when a map is drawn (the guide's track view, the Timeline card's drawer). 1,001 points in metres, point i at i / 1000 of the race, already in screen axes (y down, finish along the bottom; see `RaceCourse.shape` in `data-model.md`). `shape` is `null` for a course with no path file; the guide then draws the schematic. About 10 KB, so it never rides `/calculator-data`. It is game data, so it is public whoever may read the event's guide.

```json
"course": {
  "id": 1, "region": "jp", "game_id": 10701, "racecourse": "Chukyo",
  "surface": "turf", "distance": 1200, "variant": "", "direction": "left",
  "corners": [{"start": 300, "length": 250, "number": 3}, {"start": 550, "length": 238, "number": 4}],
  "straights": [{"start": 0, "length": 300, "front": 2}, {"start": 788, "length": 412, "front": 1}],
  "slopes": [{"start": 100, "length": 775, "slope": -10000}, {"start": 875, "length": 100, "slope": 20000}],
  "surface_changes": [],
  "later_laps": "inside"
}
```

**`GET /race-courses/<course id>/skill-zones`** (public; 404 for a missing course or a
hidden map): where every global skill can fire on that course, from its condition
(`skill_zones.py`), keyed by the skill's `id`. One map per course, built on the first
request and cached in its own `course-zones` cache until a course or a skill is saved. About
130 KB, 9 KB gzipped, with the verdicts below.

```json
{"88": {"kind": "place", "zones": [{"start": 550, "end": 788, "kind": "random"}], "styles": ["front"]},
 "91": {"kind": "anywhere", "zones": [], "styles": null}}
```

`kind`: `place` (it fires in `zones`), `anywhere` (an alternative no place narrows: by
position, HP, a timer, or a variable whose meaning isn't verified), `passive` (an
alternative of course or event gates only, which hold here: a track green), or `never` (it
can't fire here: a course gate fails, as on another racecourse's skill, or the course has no
such place, or its precondition, what must have held earlier in the race, can't hold here, as
a mid-race corner on a course with no corners). Each effect slot is judged alone: one that
can't fire here drops out of the entry, and a skill is `never` when none is left. A `never`
entry has no timing fields and no `paths`. A slot can't fire before the first metre where its
precondition can hold, so its `fixed` and `point` zones start there at the earliest (Blue Rose
Closer needs something from the late race, so on Niigata's 1,000 m it fires from 666.7, not 0),
and a slot that names no place gets one `fixed` zone from there to the finish. `random` zones
stay whole, since their point is picked before the race, and a slot whose zones all end before
that metre drops out. One whose place can't be read here stays `anywhere`. A zone's `kind` is
`fixed` (fires there),
`random` (at one random point in it) or `point` (one spot; `start` equals `end`). `styles` is
the runner gate as the guide's style keys (`front`, `pace`, `late`, `end`), or `null` for
every style. Event gates (season, weather, ground) narrow nothing. A skill that fires once a
race and whose alternatives are only random points fires at the first one reached, so its zones
stop where the earliest alternative's last metre is (Swinging Maestro: its first numbered corner).

Each entry also carries its verdict (`skill_verdicts.py`; notes/course-map-plan-2.md), every
field only when it says something: `effects` (`accel`, `speed`, `heal` for the runner,
`debuff` for others), `fires_at` (a fixed zone's first metre), `instant` (`true`: it
fires at `fires_at` or not at all on this course, so the rest of its zone is no place to
expect it. My True Strength asks only for the late race, and its precondition can only be met
before that. Sent only for a once-a-race skill with no `paths` whose every way of firing starts
at that metre, with nothing unpredictable left to wait for there; absent otherwise, never
`false`), `spread` (`[first, last]` metre
of a random trigger), `spurt` (`{"from", "to"}` metres from the late-race start, negative
before it, plus for an accel `odds`, the share landing well: still running 0.5 s into the late race, at most 50 m after its start, and `useful`, a ranking score: that share times the speed its acceleration adds over its duration on this course (the base stretched by distance / 1000), plus the share its speed carries into the late race times that speed, the two parts also given as `accel` and `carry` for the accels column's chips; a fixed zone gated by a clause the map can't predict, a placing or an event, counts the zone's metres before the window as chances to fire early, so its share is the window's share of the zone clipped to [zone start, window end]), `before_spurt` (a heal's share
landing before the late-race start), `carry` (a speed skill's share that carries its speed into the late race; a target-speed-only one must fire early enough to reach its speed first; absent when no part of the trigger lies before the late-race start) and `carry_window` (the metres it must fire in for that; absent too when the whole trigger is in the late race, so the map draws no band), with `carry_speed` (the target speed it adds, m/s) and `carry_seconds` (how long it runs on this course) whenever the window exists,
`effect_words` (an accel or speed skill's effect on its own runner in its skill card's words, the base value: `["Acceleration +0.4"]`; the course map's Skills list shows it), `speed_kind` (a speed skill's `"target"`, raising the speed cap, or `"current"`, raising the speed itself), `speed_rank` (a speed skill's ranking score for the course map's Speed list: `{"useful", "speed", "carry"[, "accelerating"]}`, the speed added times how often it fires here (once, or for a short-cooldown corner skill its average count: it fires at its first point, then at the next point past its stretched cooldown), cut by `accelerating`, the share of its firings landing while the runner is still speeding up (the late race's first metres, and the race start for a front-runner-only skill), plus the accel's carry part, uncut; a skill with no place on the course ranks at its full strength; rule 9 in `skill_verdicts.py`),
`repeats` (how many times a short-cooldown skill can fire here), `needs` (what else must hold,
in words), `placing` (where in the field it must be, one band per way it can fire here:
`{"order": [first, last]}` in places, `last` null when open since the field size is the
event's, and/or `{"rate": [low, high]}` in percent back, from `order_rate` and the
`order_rate_in/outNN_continue` family; absent when any way has no place clause; the accels
column's style pills read it), `unreadable` (`true`: a clause isn't confirmed yet, so no timing fields), and `chain`
(`{"counts": "heal" | "all" | "start" | "middle" | "end_after" | "later_half", "at_least": 3}`, set off by other skills;
`middle`, `end_after` and `later_half` bound where it fires, from the mid-race start, the
late-race start or half-way, so such a skill with no place of its own gets that fixed zone).
`repeats` is absent for `straight_random`, since how many points it places is unknown.
`paths` appears when the skill's ways of firing need different things: one entry per way
that can fire here, each with `zones`, `fires_at` or `spread`, `spurt`, `before_spurt`,
`carry`, `carry_window`, `needs`, `placing`, `unreadable` and `speed_rank` as above; the top-level fields then
summarise them (`zones` merged, `spread` the whole stretch, `spurt.useful` and `speed_rank` the best path's,
no odds or shares). `straight_front_type==2` is a place (the course's `front: 2` straights,
the backstretch); `lastspurt==2` ("still going strong") is a state, worded in `needs`.

**`has_guide`**: whether the event has a PvP guide out of draft, Supporters or Public (`GET /pvp-guides/cm/<id>`); a Private guide counts as none. **`guide_visibility`**: `"supporters"`, `"public"`, or `null` (no guide, or a Private one). The page reads it to draw the early-access card on a Supporters guide; the API refuses that guide itself. **`guide_under_construction`**: whether that guide's editors marked it unfinished; `false` with no guide or a Private one. The early-access card says so to a reader who can't open the guide. Annotations (`views.pvp_guide.annotate_has_guide`), so changing who may read a guide, or turning its under construction switch on or off, drops the cached payload. The five `*_recommendation` stat fields left the wire with the PvP guide (2026-10); the guide's `stat_configs` replace them.

```json
{
  "id": 1,
  "name": "string",
  "event_type": "champions_meeting",
  "cm_number": 1,
  "start_date": "ISO8601 (resolved: confirmed or predicted)",
  "end_date": "ISO8601 (resolved: confirmed or predicted)",
  "is_predicted": false,
  "jp_start_date": "ISO8601 | null",
  "jp_end_date": "ISO8601 | null",
  "global_start_date": "ISO8601 | null",
  "global_end_date": "ISO8601 | null",
  "schedule_offset_days": 0,
  "applied_offset_days": 0,
  "image": "url | null", "image_small": "url | null",
  "track": "string", "surface_type": "string", "distance": "string", "length": "string",
  "track_condition": "string", "season": "string", "weather": "string", "direction": "string",
  "course": "RaceCourse (above) | null",
  "has_guide": false,
  "guide_visibility": null,
  "guide_under_construction": false
}
```

### `LeagueOfHeroes` (from `league_of_heroes_event_data`, and `GET /leagueofheroes`)

Same resolved-date contract as above, with its own anchor set (schedule offsets excepted — those cascade across all three content types). Note the standalone `GET /leagueofheroes` route serves raw confirmed dates only (`is_predicted` is always `false` and `applied_offset_days` always 0 there); predictions and offsets are emitted only via `GET /calculator-data`.

**Identical to `ChampionsMeeting` apart from `event_type` and `loh_number`** — same course details, same `"TBD"` sentinel, same `course`, same `has_guide` — because the two render through one shared timeline card. Treat them as one shape with two tags: a field added to one belongs on the other.

```json
{
  "id": 1,
  "name": "string",
  "event_type": "league_of_heroes",
  "loh_number": 1,
  "start_date": "ISO8601 (resolved: confirmed or predicted)",
  "end_date": "ISO8601 (resolved: confirmed or predicted)",
  "is_predicted": false,
  "jp_start_date": "ISO8601 | null",
  "jp_end_date": "ISO8601 | null",
  "global_start_date": "ISO8601 | null",
  "global_end_date": "ISO8601 | null",
  "schedule_offset_days": 0,
  "applied_offset_days": 0,
  "image": "url | null", "image_small": "url | null",
  "track": "string", "surface_type": "string", "distance": "string", "length": "string",
  "track_condition": "string", "season": "string", "weather": "string", "direction": "string",
  "course": "RaceCourse (above) | null",
  "has_guide": false,
  "guide_visibility": null,
  "guide_under_construction": false
}
```
