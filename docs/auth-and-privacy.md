# Authentication & Privacy

Developer notes on how sign-in works and which properties must be preserved.
For endpoint request/response shapes see [api-reference.md](api-reference.md).

---

## The core privacy constraint

Ordinary accounts exist **only** as a Google/Discord/Patreon identity. The site
holds no email, no name, and no usable password for them.

This is a deliberate design constraint, not an incidental side effect of using
OAuth. Changes in this area should preserve it.

Concretely, a non-staff `CustomUser` row carries:

- blank `email`, `first_name`, `last_name`
- an unusable password
- a generated `user_xxxxxx` username
- and, since 2026-09-13, **preferences** the person may set on their account
  page: `display_name` (see below), and on/off switches for the supporter badge, the
  supporter list and the bell
- for a content creator, `channel_url`, a YouTube or Twitch link they may add there (below)
- their calculator stats, when they last opened the bell, and three switches only the admin
  sets (`publishing_blocked`, `early_access`, `content_creator`)

The linked `SocialAccount` row stores `(provider, subject_id)` — unique together —
and two dates, when it was linked and when it last signed in. No name, no email, no
picture. For an ordinary account the opaque `subject_id` is the only value that comes from
the provider. Identifying values are held in three other places: the supporter list
(Patreon names, emails and ids, admin only), an imported veteran (the player's own in-game
account id), and a report decided from Discord (the moderator's Discord name and id).
A veteran added by Partner ID holds none: she may be a stranger's, so
`trained_umas.strip_owner` removes every account id (her own `viewer_id` included), every
trainer name and her owner's memo before she is stored, whatever the client sent.
Before that, a looked-up veteran is only ever in the API's memory: `partner_lookup/strip.py`
takes her owner's name and every account id off as the game's answer arrives, the answer is kept
10 minutes, and `GET /partner-lookups/<id>` sends it `no-store`. The site never records who
looked up what. A Partner ID names one veteran, not an account; it is in that route's path, so it
appears in the request log like any path.
An account may hold **several** rows (one per provider); `SocialAccount.user` is a
ForeignKey, not a OneToOne, precisely so that linking is possible.

> For one unshipped day (2026-09-12 to 2026-09-13) the provider's profile
> picture was stored on this row and Google's `profile` scope was requested for
> it. Both were removed before reaching production: the account picture is now
> a **favourite uma the person picks** from the site's own art (see "Oshis"
> below), one for everyone and more for supporters since 2026-10-07. Any future
> profile attribute needs the same explicit decision this one got, and a policy
> edit first.

**Preferences are not profile attributes.** `CustomUser.display_name` (a name
shown beside the handle) and the person's **oshis** (`UserOshi`: an ordered
list of favourite umas from the catalogue, the first of which is their picture) are things
the person *tells* us through `PATCH /account`, never things we *learn* from a
provider — the scopes and `oauth.Identity` are untouched by them. The handle
stays the row's identity; the name sits beside it and is unique (ignoring case,
because it will be visible to other users one day). The display
name is personal data (a chosen name is), blanked by `purge_user_pii`; the oshis are the
site's own art, are not personal data, and survive the purge. The name is public in two
places: the gallery (below) and the home page's supporter list (since 2026-12-11, next
section). The picture (the first favourite with art) is public in two places too: the
gallery, and the supporter list for Champion Class only (next section). A public route for oshis from the supporter side joins through
`PatreonSupporter.linked_user` and `NAMED_ON_SUPPORTER_LIST`, never the handle.

**The supporter list names a supporter by their site display name, and only that**
(2026-12-11, `notes/supporter-names-plan.md`). `GET /supporters` names an active
supporter whose Patreon is linked to an account with a display name, whose
`CustomUser.show_name_on_supporters` switch is on (default on: choosing a name is choosing
to be seen by it) and who is not `publishing_blocked`. That rule is ONE `Q`,
`NAMED_ON_SUPPORTER_LIST` in `models/patreon_supporter.py`, shared with the admin
analytics. Everyone else is counted. The Patreon-side name is never shown (it is often a
billing name), so `PatreonSupporter` has no publish flag (its old `is_public` column was
dropped in migration `0202`).

**A Champion Class row also carries the person's picture** (`portrait` and
`portrait_layers`): for a named row whose tier clears
`benefits.SUPPORTER_LIST_PICTURE` (order 0, Champion Class on prod since 2026-12-21), built by
`public_identity.supporter_list_portraits` from the same blocks the gallery uses, so the
two can never show different umas. The view picks only rows the list already names, so
being named is the opt-in and every brake on the name hides the picture with it. Every
other row sends `null`. Nothing else from the public block (the look key, badge state, a
user id) reaches the list.

**Extra oshi slots are entitlement-gated, and entitlement is derived.** How
many a person may hold is `benefits.oshi_slots(user)` — 1 for any signed-in
account (`FREE_OSHI_SLOTS`), 3 / 5 / 7 by tier via `OSHI_SLOT_LADDER`, 7 for staff and content creators — resolved
on every request from the linked `PatreonSupporter` row, never stored. A lapse
or a downgrade **keeps every row** and simply stops covering some of them:
`GET /account` still lists them all, the picture is the first one (always
covered, since the free slot), and `PATCH` refuses only a list that **adds**
past the slot count (reordering and removing among what is already held is
always allowed). Adding a **costume variant** (`Uma.is_costume_variant`) is
gated the same way (`benefits.oshi_variants`: any paid tier, a content creator, or staff) and
reported as `oshi_variants`; a held one is never taken away.
→ `views/account.py`, `models/user_oshi.py`

**A content creator is a switch staff set on the account** (`CustomUser.content_creator`,
2026-12-26). It gives the paid features with no pledge (`benefits.is_complimentary`) and is
public as `creator` in `public_identity.poster_block`, wherever that block already goes:
beside posts and comments, never on a share page or the supporter list. The request itself
reaches staff on Discord and is never stored by the site. Nothing about it reads or writes
Patreon data, and `PATCH /account` can't reach it. It says staff know whose account this is,
so `purge_user_pii` turns it off.

**A creator's channel link is the one thing on an account that can say who somebody is**
(`CustomUser.channel_url`). They type it on the Account page; no provider payload ever fills it
and no scope is asked for. The rules:

- **The pasted text is never stored, shown or logged.** `channel_links.clean` takes the channel's
  name out of it and builds a new address in one of three shapes, on `www.youtube.com` or
  `www.twitch.tv`. Anything else is refused. The site never contacts either one.
- **It is public in one place**, the profile card (`public_identity.channel_for`), and never in
  `poster_block`, which feeds, comments, the bell and the supporter list all send.
- **It cannot outlive the switch.** `CustomUser.save` clears it when `content_creator` goes off,
  the `channel_only_for_creators` check constraint refuses the pair to any other writer, and
  `channel_for` asks again before showing it.
- It goes with the account, `purge_user_pii` blanks it, and the admin's change trail records that
  it changed, never what it was.

**Somebody who asks for their data** gets it by hand; there is no export button and no command.
Send what `GET /account` answers for them with their plan data: it holds the switch
(`content_creator`) and the link (`channel`).
→ [data-model.md](data-model.md), "`CustomUser.content_creator`"

Staff accounts are the exception: they keep password login so `/admin` and the
analytics dashboard remain reachable. Since 2026-10-15 that login takes a second
factor (an authenticator app, with backup codes) and is rate-limited (→
[admin.md](admin.md), "Signing in"). Being staff is **not** how a tester gets a
look at early-access features: that is `CustomUser.early_access`, an admin-only
switch that opens early access and nothing else (→ [data-model.md](data-model.md),
"`CustomUser.early_access`"). Staff-ness opens the admin login.

What early access opens on the PvP page is each guide's own setting since 2026-11-02
(`PvpGuide.visibility`: Private, Supporters, Public). A Supporters guide and its comment
threads are refused **on the server** to anyone without early access
(`guide_access.can_read`, the 403 on `GET /pvp-guides/<kind>/<id>`). Everything else on the
page is open on every event since 2026-12-03 (CM Runs still needs an account). The Team Trials planner is
open to any account (`views/team_trials.py`, `EARLY_ACCESS_ONLY` is off). A veteran by Partner
ID is early access, refused on the server: looking her up (`/partner-lookups`, all three routes)
and adding her (`POST /trained-umas/lookup`).

---

## The OAuth2 flow

Implemented in `calculatorapi/oauth.py` (pure logic) and
`calculatorapi/views/social_auth.py` (the views). Standard authorization-code flow:

1. `GET /auth/<provider>/start` returns the provider's consent URL plus a signed `state`.
2. The provider redirects the browser to the **frontend** at `/auth/callback`.
3. The SPA posts `{provider, code, state}` to `POST /auth/social`.
4. Django exchanges the code server-to-server and returns a DRF token.

The client secret never leaves Django. The `code` that transits the browser is safe —
single-use, valid for seconds, and unredeemable without the secret — and is strictly
better than putting a long-lived token in a URL.

`oauth.py` is a pure-logic module (no views, no ORM), mirroring the
`predictions.py` / `analytics/` split used elsewhere in this app.

---

## Invariants

### Scopes are the narrowest that yield an id — do not widen them

- Google: `openid` — yields `sub` and nothing about the person. `profile` (name,
  picture, locale) and `email` are separate scopes and are not requested.
- Discord: `identify` — id, username, avatar hash, …; only `id` is read. Discord
  has no narrower scope that yields the id.
- Patreon: `identity` — the sparse fieldset names one throwaway boolean
  (`hide_pledges`), so the response carries the id and nothing about the person.
  (It must name *something*: an empty `fields[user]=` is an HTTP 400 from
  Patreon, which took sign-in down on 2026-09-09; with no fieldset at all
  Patreon sends the full default profile, picture included.)

None of them transmits an email address, a name or a picture we keep.
`exchange_code()` returns an `oauth.Identity(subject_id)` — a one-field
`NamedTuple`, so a second value cannot ride through without editing the type.
Widening a scope or an extractor changes what the privacy policy promises;
change the policy first.

**Patreon's email has its own scope, `identity[email]`. Never request it.** Unlike
the creator token used by the supporters sync — which carries every v2 scope
automatically, so `MEMBER_FIELDS` is the only thing narrowing it — this is a
user-consented app where the scope list genuinely is the boundary. Asking for the
email here would put an address in the response for every person who signs in.

### `state` is signed and provider-bound

Signed with `django.core.signing.dumps`, salt `calculatorapi.social-auth-state`,
`max_age` = `OAUTH_STATE_MAX_AGE_SECONDS`. It carries the provider name, so a Google
state cannot be replayed at Discord.

The frontend keeps a matching copy in `localStorage` under `oauthState.v1` — **that
browser binding is what actually defeats login CSRF**, not the signature alone.

localStorage, not sessionStorage (since 2026-12-27): the binding is to the browser, not the
tab, because the Discord app on Android can take over the consent link and come back in a
new tab. The copy still works once, for ten minutes. Not a cookie, because dev is
cross-origin (`:5173` → `:8000`) and one would need `SameSite=None; Secure`.

### Linking is a different door from sign-in, with its own salt

`views/social_auth.py` is `AllowAny` and **creates an account** for an identity it
does not recognise. `views/account_linking.py` is `IsAuthenticated` and **must never
create one** — it attaches an identity to the account already signed in.

They are separate views deliberately. Behind one view and a `mode` flag, a single
mis-evaluated branch turns "link my Patreon" into "sign me in as whoever owns this
Patreon".

Two things make the link flow safe, and **both** are required:

1. **The state is bound to the user**, carrying `u` (the user id it was minted for).
   Without it, an attacker starts a link on their own account, gets a victim's
   browser to complete it, and the attacker's identity lands on the victim's
   account — after which they can sign in as the victim at will.
2. **A separate salt**, `calculatorapi.account-link-state`. A *sign-in* state carries
   no `u` at all, so if the link view accepted sign-in salts, check 1 would pass
   vacuously and provide nothing.

The redirect-URI allowlist check is **imported** from `social_auth.py` rather than
reimplemented. Two copies could drift, and a drifted copy is an open redirector.

### An identity belongs to one account, and is never moved

Completing a link for an identity another account already owns returns **409**. We
do not reassign it: that would let anyone who can complete a consent screen strip
another account of its sign-in method.

A second identity for a provider the account already has is also **409** — one per
provider per account, so `DELETE /account/link/<provider>` stays unambiguous.

Consequence, and it is a real one: someone who signs in with Google today and
Patreon tomorrow lands in **two separate accounts**, and we cannot tell. `/login`
carries a line telling people to sign in the way they did before and link
afterwards. Merging two accounts means reconciling two plans, two purchase sets and
two selection sets — a real feature, deliberately out of scope here.

### Unlinking never removes the last way in

An ordinary account has an unusable password and no email to send a reset to, so
removing its only provider is an **unrecoverable lockout**, not an inconvenience.
`DELETE /account/link/<provider>` refuses with 400 when it would leave a
password-less account with no providers. Staff are exempt — their password works.

Enforced server-side. Hiding the button is a suggestion; this has to be a rule.

### Deleting an account is self-serve and takes the person's data with it

`DELETE /account` (`views/account.py`) exists because an account that holds no
email has no other way to ask. It deletes the `CustomUser` (display name with it)
and lets the models' `on_delete` rules decide the rest: the token, the
`SocialAccount` rows, the oshis, the whole plan cascade, their campaign notes, and their income profiles, PvP
teams and runs, veterans, roster, pull records, Team Trials data and bell rows (gallery content first goes
through `gallery.erase_users`, below); the `PatreonSupporter` row
is `SET_NULL` and survives with its pointer cleared — the same treatment a
pledge gets on an unlink, a lapse or a purge. Staff are refused (`403`); admin
accounts are deleted in the admin, deliberately and logged. There is no undo.

### A pull record is sent to its owner alone, and may be counted

`PullRecord` (what a player pulled on each banner, how it was paid for, what they got, and what they
chose with a selector) is sent to nobody but its owner: every `/pull-records` route is scoped to the
caller and reaches a record by its banner, never by an id of its own. It has no admin page and no
share. **The Privacy Policy also says the site may count everyone's records into totals with no
names** (the owner's choice, 2026-12-26), so it never promises that only the owner's screen uses them.
Nothing counts them today; a feature that does publishes figures only, never a row or an account.
A person can remove one record, start over, or delete the account, and there is no other copy.

A record filled from umadump's gacha history also keeps each draw: when, how many cards, what it cost and
the cards worth keeping. The page reads the file in the browser and sends those numbers alone. **The game
account id is in the file's folder name and never reaches the API**: the import route refuses a body with
any key it doesn't know.

### A campaign note is shown to nobody but its author, unless they post it

`UserCampaignNote.note`, the text a player writes on a campaign (Selectors page), is sent
only on `GET /calculator-data` and the `/plans` routes, to the account that wrote it. A share
link hands out the planned purchases of the same stats block when its owner shares their
resources, and still never these notes, whatever `share_notes` says: that switch was offered
for the notes on banner rows. The one way out is a Library post whose author ticks both the
notes box and the selectors box, every time they post (below). The admin shows whose note is on
which campaign, not the text. `tests/test_campaign_notes.py` pins each way out.

### Google's `id_token` is decoded without signature verification

In `_decode_jwt_payload`. This is Google's documented approach for the authorization-code
flow: the token comes straight from their token endpoint over TLS, in exchange for the
client secret. `iss` / `aud` / `exp` are still asserted.

**If an `id_token` ever arrives from any other source, this must become a verifying parse.**

### `get_or_create` is passed the callable, not a call

```python
SocialAccount.objects.get_or_create(
    provider=..., subject_id=...,
    defaults={"user": _create_anonymous_user},   # NOT _create_anonymous_user()
)
```

Django only invokes the callable when it actually creates. Adding `()` would create an
orphan `CustomUser` on **every returning sign-in** — silently, because nothing else
breaks. Covered by `test_returning_user_same_account_no_orphan`.

### The display name in public: beside a post, and on the supporter list

Until the gallery the display name and the picture were shown to their owner alone. A
gallery post or comment is the person choosing to show them: the post dialog and the
comment box say exactly what will appear, and `POST /pvp-teams/<id>/publish` refuses
without `confirm_public_identity: true`. `public_identity.poster_block(user)` is the ONE
function that builds a person's public block (display name, first favourite uma's art, and
the tier NAME plus look key while `show_supporter_badge` is on and a pledge is live).
Never the generated handle, a user id, a Patreon handle, a tier order or a vote weight.
(The supporter list is the one place outside the gallery: the name by
`NAMED_ON_SUPPORTER_LIST`, and for Champion Class the picture, through
`public_identity.supporter_list_portraits`; see "The supporter list" above.)

The brakes: `publishing_blocked` (admin), `show_supporter_badge` (the person), taking a post
down, deleting a comment, and blanking the display name (refused while a post is up;
comments then read "Unnamed trainer"). Votes are stored per account and never shown.
**Saves** (`GallerySave`) are stored per account and are the saver's alone: no count, no
list of savers, no admin page; only the saver's own `my_save` and Saved list carry them.
Views store nothing about the viewer in the database.

**Two things from CM Runs can appear on a post, and only when its player asks**
(`gallery_wins.py`), each by its own choice, for a Champions Meeting only: **a Finals win** (which
of their umas won, and the group) and **win rates** (how many races the posted umas ran in those
styles at that event, and how many each won). Never a ticket, a day, a place, a note, a veteran or
who beat them. The request says "show" or "hide" and the server reads the rest from the player's own
log. The post keeps a copy, so no public route reads the private tables. A later save of their runs
can correct or remove what is on show, never add it, so a result taken back in CM Runs leaves the
post in the same save, and deleting the runs takes the win rates with them. They are on the post's
rows only: not on the share page, its picture, the profile card or a copy of the team. Both are
columns on the post, so deleting the post, the account or a purge (`gallery.erase_users`) removes
them with nothing of their own to clean up.

**An uma's parents can appear on a team post, when its player ticks "Show parents"**
(`gallery_parents.py`). A posted parent is three things: her place, her outfit, her spark ids. Never whose
she is, that she was borrowed or found by Partner ID, that she is a veteran, or anything else in her game
file. The request says yes or no and the server reads the saved team; without the tick the parents aren't
read at all, and a re-post that doesn't ask takes them off. A full spark list is close to a fingerprint: a
reader could match a borrowed parent to a listing on another site, which is why the box starts unticked.

**A link preview carries no identity and no user text.** `/post/<id>` is built from the
event and the uma names, and its picture is the site's brand strip with the event's name
over the three umas with their styles (the strip since 2026-10-19). A shared plan's picture
(`/plan/<id>/preview.jpg`, `plan_preview.py`) draws the totals and catalogue banner names
over the first banner's art: the same facts as its tags, never the notes or the plan's name.
Discord and X keep their own copies after a take-down, so the preview must not hold a name,
a portrait of the poster or a caption.

### The profile card: reached through a post, never an address

Clicking a name on a post or comment opens a card (`views/profile_card.py`, 2026-10-30). **A person
has no public id, and a card doesn't give them one**: the two routes take a post's `public_id` or a
comment's id, so a card can't be bookmarked and reaches only what those threads already show.

It adds two things to what sits beside a post: every favorite the slots cover
(`public_identity.favorite_umas`, so a lapsed supporter's greyed-out picks stay private), and their
visible gallery posts (Library posts only: a link-only or private plan is listed nowhere). The
shared-plans list and its switch (`show_shared_plans_on_card`) retired on 2026-12-01 with the old
share links; `plans` is always empty. The card opens through `gallery.get_post` and
`readable_posts` (so from a link-only post too) and lists `visible_posts`: `publishing_blocked`
and a hidden post close it, and `gallery.erase_users` removes it with
the account. The Privacy Policy and the post dialog both mention the card.

### A Community plans post: a plan beside a name, the author's choices only

A plan post (`plan_gallery.py`, `notes/pull-plan-database-plan.md`) is the second thing a
person can show beside their name, and posting it is its own opt-in: none of a person's
share links posts anything, and a share link's `share_notes` / `share_stats` never tick a
post's boxes. A post always shows the plan's banners and pulls, the title and words its author
wrote, and `poster_block`. **How much they spend in a year** (`yearly_spend`, 2026-12-27) shows when they
typed one: typing it is the choice, so it has no box. It is their own number, never worked out from the
account, on the row and the open post only, and never on the profile card, the link preview, a moderation
card or a copy. Four more things show **only when the author ticks them, every
time they post**: their row notes (through the gallery's text filters, 1,000 characters each),
their **income** (`POSTED_INCOME_FIELDS`: ranks and income settings, which the page turns
into "average a month"), **what they hold** (`POSTED_BALANCE_FIELDS`, the owner, 2026-12-23:
free and paid carats, tickets, shards and crystals, as they stood when posted),
and their **selectors and packs** (`plan_gallery.posted_purchases`,
the owner, 2026-12-23): what they plan to buy at campaigns that have not ended (the product, how
many, and the card picked for a selector) and the step-up cards they picked themselves, as
catalogue ids. With notes ticked as well, their notes on those campaigns, through the same
filters. **A balance goes on a post only through its own box** (`include_resources`, counted only
when literally `true`): until 2026-12-23 no post showed one, the income box still never does, and
only a post sent in full carries the numbers: the open post, and a person's own, saved and upvoted
lists, which send whole posts and only ones that person may open. A Library row has a flag
(`has_resources`); the profile card, the link preview, a moderation card and a copy have nothing. Never the spending switches, the
webstore bonus or the "count my purchases" switch, whatever is ticked; a test pins every
`GameStats` field to income, balances or never. Never the plan's name, its id,
`pulls_already_made`, `free_pulls_left` or the source plan. A copy of a post is a plain plan on the copier's own
stats, with none of the author's income, balances, purchases, step-up picks or campaign notes. The link preview (`/post/<id>`) carries only counts and catalogue names, as a shared
plan's does. One gate (`plan_gallery.can_use`), which every route that reaches a plan post
asks through `gallery_access.can_open`: the detail (a 403), and votes, comments, reports,
views and the profile cards (the same 404 as a missing post). It was early access first and
has answered yes to everyone, guests included, since the opening release (2026-11-30); it
stays the one place to close it again. Posting still needs an account with a display name.
Each plan post has a level (`GalleryPost.visibility`): `private` (its author only; anyone else gets
the same 404 as an id never issued), `link` (anyone with the address, listed nowhere) or
`public` (in the Library). Link and public show the name, so they need the agree box.

### Reports reach moderators in a private Discord channel, and leave it again

Since 2026-10-20 a reported post or comment gets a card in `#calc-mod-queue`
(`moderation_cards.py`), a Discord channel only moderators (and the `@Web Developer` team)
can see. While a report is open the card shows the reported text, the author's display
name, and each reporter's display name and generated handle (owner's decision: moderators
see who reported, e.g. to spot mass-reporting). Never an email, a provider, a linked account
or a user id; the person reported is never told.

Discord is a third party that keeps what we send, so the card holds names and text only
while a decision is pending:

- **Decided** (here or from the bot's buttons): edited down to one line with the
  outcome, the moderator and the date. No text, no names but the moderator's.
- **Deleted** (a take-down, a comment delete, account deletion, the purge, a staff delete):
  edited to "reported, then deleted". Deleted rows strip their cards through `post_delete`;
  the "[deleted]" comment placeholders and the reporter-clearing `update()` in
  `gallery.erase_users` call `moderation_cards` by hand, because `update()` sends no signal.

The privacy policy's "Reports" bullet says this in plain words; change the two together.
A Discord-only moderator decides through the card's buttons: the bot worker checks the
`@Moderator` role and calls the bot API (`views/bot_api.py`, shared secret). The decision is
recorded as their Discord "username (id)" in `GalleryReport.resolved_by_discord`, with
`resolved_by` left empty; **nothing on that path creates, finds or signs in an account**,
the same rule as "linking is not sign-in". The bot API follows the card: text, the author's
display name and the reporters only while a report is open, the status and the outcome once
decided, and a `404` for an item nobody has reported. Never an email, provider, linked
account or user id.

### There is no password login on the API

`POST /login` (staff-only, token-issuing) was removed on 2026-10-15: a password alone
bought a bearer token, around the admin's second factor, and that token could write
changelog entries and game events through the API with no admin history row. Those write
actions went with it; the changelog viewset is read-only by construction now, and the game
events one was deleted with `GameEvent` on 2026-12-02. Staff sign in at
`/admin` (→ [admin.md](admin.md), "Signing in"); nothing on the API takes a password.
Covered by `test_password_login_endpoint_no_longer_exists`.

### A content write route on the token (the guide editor)

The site's PvP guide editor (2026-10-21, `views/pvp_guide_editor.py`) is the first route
since then that writes content on the API's token. It is not an admin page and does not
pass the admin's gate; what makes that acceptable, and what any later content write route
must match, is three conditions:

1. **One function decides from the account's own staff flag**
   (`pvp_guide_editing.can_edit`: `is_staff`, nothing else; the content-editor
   permission alone does not count). The token itself comes only from a Discord, Google
   or Patreon sign-in, behind the provider's own second factor; nothing on the API takes
   a password.
2. **Every write leaves a revision with its author** (`PvpGuideRevision`), which is the
   "admin history row" the old `POST /login` tokens lacked. **One write leaves none**:
   rewording or deleting a line of a guide's changelog changes no guide content, and a
   revision would raise the version and refuse the open editor's next save. Its trail is in
   the entry (`PvpGuideChangelogEntry`): who last edited it (`edited_by`), the time on each line
   that is reworded or deleted, and the automatic wording, which an edit never overwrites.
   Deleting a whole entry keeps who, not when.
3. **The route touches its own tables and nothing else**: the eight guide tables, their
   revisions and the changelog, no
   account, no PII, no other content.

Supporters writing guides of their own is a separate gallery feature with its own rules
(next section); it does not widen this function. The revision list shows authors by
handle, never by display name; the changelog names no editor at all.

### The second content write route: Admin mode (`/site-admin/`)

Admin mode (2026-12-01, `calculatorapi/site_admin/`, `views/site_admin.py`,
`notes/admin-mode-plan.md`) lets staff edit every content table on the site, through
the Django admin's own form classes. It meets the three conditions above, widened to
all content, and adds a fourth:

1. **One function decides**: `site_admin.access.can(request, model, action)`. An active
   staff account first (the staff flag is required, as for the guide editor), then the
   table's tier, then the table's own Django admin permission check. So an account does
   on the site exactly what it can do in the Django admin, minus the tiers below. Anyone
   else gets the same 404 as a path that does not exist.
2. **Every write leaves a row with its author**: `AdminChange` (data-model.md), written
   inside the write's transaction. The Django admin writes the same rows, so History is
   one list.
3. **Never on the token alone**: every route but `POST /site-admin/unlock` needs proof that
   the account typed its authenticator code in that browser in the last 14 days, reads
   included (below). And content tables only: tier A in `site_admin/tiers.py` (every
   content table but the calculation constants). Accounts, supporters, players' plans,
   moderation and the constants (tier B) never open on the site today, code or not.
   The admin's own security (staff flags, groups, permissions,
   passwords, authenticators, the lockout log: tier C) never opens on the site.
4. **The change trail copies nothing personal**: a row about a record that is not
   content keeps field names and on/off values only, with a label like "User #93";
   `gallery.erase_users` blanks what it says about an erased account.

`SITE_ADMIN_ENABLED=False` turns it all off (every route 404, `site_admin.on` false on
`GET /account`) without touching the Django admin.

**The proof** (`site_admin/unlock.py`) is a string signed by the server and held by the
browser, sent as `X-Admin-Unlock`. Nothing is stored on the server. It names the account and
the authenticator, and is signed with the sign-in token mixed in, so it ends by itself after
14 days, at a sign-out on any device, or when the authenticator is deleted, and another
account's sign-in cannot use it. The sign-in token alone is not enough because one token
serves every device and comes from Google, Discord or Patreon: whoever takes over one of
those accounts would otherwise edit the site. It does not stop a script running inside the
site's own page, which can read both, so staff browsers still load no ad script. Setting up
an authenticator stays in the Django admin, behind a password. `ADMIN_REQUIRE_OTP=False`
drops the code on a local server only.

### A player's own guide is that player's data, not content (community guides)

Community guides (2026-11-28, `guide_gallery.py`, `views/guide_gallery.py`,
`notes/community-guides-plan.md`) let any signed-in person write a PvP guide of
their own and post it. Its write routes are on the token too, but they are **not** a
content write route: a working copy (`PvpCommunityGuide`) is the person's own private
draft, like a team or a plan, kept as JSON in a PRIVATE table and never in the site's
guide tables. So the three conditions above do not apply to it; the gallery's do:

- **One gate, `guide_gallery.can_use`** (open to everyone, guests included, since
  2026-12-01; early access before), asked on every route to a guide post through
  `gallery_access.can_open`; writing also needs `can_write` (an account, not
  `publishing_blocked`). A guide may start from the site's guide only while that guide is
  Public: a post is public, so a copy of a Supporters guide would hand it to everyone. `pvp_guide_editing.can_edit` is untouched: it still decides who
  edits the SITE's guides and nobody else.
- **Posting is the opt-in.** Only a post is public, beside `public_identity.poster_block`
  (the one place a name shows), after `confirm_public_identity: true` and a display name.
- **Every word is filtered when posting**: the title and every text field of the guide,
  links refused, a refusal naming its field. A community guide's text draws no remote
  pictures on the site.
- **What never leaves**: a working copy, the site guide's editor notes (a guide started
  from the site's guide copies its content without them), who voted. The `/post/<id>`
  preview names the site and the event only, never the title, the author or the guide.
- **Erasure**: `gallery.erase_users` removes a person's guide posts and working copies.

### The bell shows only what the comment already shows

The bell (`views/notifications.py`, `notes/comment-notifications-plan.md`) tells a person
about comments on their posts and replies to them. It discloses nothing new:

- A row holds a recipient, a comment id, a reason and a read time. **No name, text or
  picture is copied**: they're read off the comment when the list loads, through
  `public_identity.poster_block`, the same block shown beside the comment.
- A row's link names the comment by the id its thread already sends, and nothing about who
  wrote it. Following it is still the thread's own request, with the thread's own checks.
- A comment the thread wouldn't show the reader (hidden, deleted, a blocked author, a hidden
  post) is left out, and so is a post or guide the reader may no longer open
  (`gallery_access.can_open`, `guide_access.can_read`).
- The switches (`notifications_off`) are a preference the person sets, on `PATCH /account`'s
  whitelist; the seen time is written when they open the bell (`POST /notifications/read`).
  Nothing comes from a provider.
- **Erasure**: `gallery.erase_users` deletes the rows a person received. Rows about their
  comments go with the comments or drop out once a comment is a "[deleted]" placeholder.
- **New videos** (`new_video`, and the home page's `latest_video`): the server reads the channel's
  public YouTube feed (`youtube_feed.py`), at most every 15 minutes, with no key and nothing
  about any visitor in the request. The bell's row is text only (no thumbnail, which would
  be a request from every reader's browser to Google).

### Redirect URI must match byte-for-byte

Derived once as `settings.OAUTH_REDIRECT_URI = f"{FRONTEND_URL}/auth/callback"`. It must
match the provider console entry exactly — a trailing slash breaks it.

Note the frontend owns the `/auth/callback` route: the SPA's `catchall_document:
spa.html` serves it, and DigitalOcean ingress does **not** proxy it to Django.

### The redirect URI allowlist

`GET /auth/<provider>/start` accepts an optional `?redirect_uri=`. Omitted, it uses the
canonical `OAUTH_REDIRECT_URI` — which is what the deployed SPA does and what every
client did before the parameter existed. Supplied, it must appear **verbatim** in
`settings.OAUTH_ALLOWED_REDIRECT_URIS`, which is `OAUTH_REDIRECT_URI` plus the
comma-separated `OAUTH_EXTRA_REDIRECT_URIS` env var. An unlisted value is refused with a
400 rather than quietly falling back.

**The allowlist is the security boundary.** Honouring an arbitrary client-supplied
`redirect_uri` would make this an open redirector that mails single-use authorization
codes to whatever address the caller named. The server decides; the client only asks.

**Why it exists:** `npm run dev:live` runs the local Vite server against a *deployed*
backend. Without this, a sign-in started on `localhost:5173` returns to the deployed site
and the developer can never be authenticated while looking at real content. Production
sets `OAUTH_EXTRA_REDIRECT_URIS=http://localhost:5173/auth/callback` to permit exactly
that one address.

The consequence is that **`dev:live` can write to production**: a signed-in local
frontend saves to the live database under a real account. Staying signed out is what
keeps a session read-only.

**The chosen URI is sealed into the signed `state`** (`{"p": provider, "n": nonce,
"r": redirect_uri}`) and recovered from it at completion. Providers bind the code to the
redirect URI, so the token exchange must repeat it byte-for-byte — and a value the
browser could edit between the two halves of the flow would be worthless as a binding.
**Never read it from the client's `POST /auth/social` body.** At completion it is no
longer a redirect target (the browser is already back), so it is not re-checked against
the allowlist; that also keeps a login that was in flight during an allowlist change from
failing. A state with no `"r"` — one minted by a previous release, mid-deploy — falls
back to the canonical URI.

Covered by `SocialAuthRedirectUriTests` and `SocialAuthDefaultAllowlistTests`.

---

## `purge_user_pii`

Retires PII from **every** non-staff account. It was written for the ones created before the
social-login cutover, but it does not pick them out: newer accounts lose their chosen name
and gallery content too.

```bash
python manage.py purge_user_pii --dry-run   # report only
python manage.py purge_user_pii             # prompts for confirmation
```

Strips email, name, password, the chosen `display_name` and a creator's `channel_url` from all
non-staff accounts, and turns off `content_creator`. The `SocialAccount` rows survive untouched — the `(provider,
subject_id)` pair identifies nobody without the provider's own database — and
so do the oshis: they are the site's art, not personal data. **Irreversible.**
It deletes every purged account's API token, so everyone is signed out. An account with a
linked provider can sign in again and is the same account; one without (password only, from
before the cutover) cannot sign in at all, and its plans stay in the database but are
unreachable. Intended to be run once in production.

**It is not a deletion.** The account row stays with everything saved to it: plans, campaign
notes, teams (the parents planned for their umas included), runs, Team Trials lineups and weeks, and trained umas, including the names and notes typed
there and the raw game object an import stored (`TrainedUma.game_data`). `DELETE /account`
is what removes those.

It also erases the purged accounts' gallery content through `gallery.erase_users`, the
same function `DELETE /account` uses: posts, votes and saves go, and comments go too except where
others replied, which stay as "[deleted]" with no text and no author.

**It always clears `PatreonSupporter.linked_user` for the accounts it purges**,
flag or no flag. The link comes back for an account that still has Patreon linked: at its
next Patreon sign-in (`benefits.link_supporter_to_user`) or at the next Patreon sync
(`benefits.link_user_to_supporter`). The supporter **row** is
untouched; only the link goes. Blanking supporter *data* is separate and still needs
`--include-patreon`.

---

## Related

- Client-side flow, `oauthState.v1` handling, and the StrictMode double-mount guard:
  [state-and-guest-mode.md, in the web repo](https://github.com/charlesmerriman/uma-carat-calculator-web/blob/develop/docs/state-and-guest-mode.md)
- Endpoint shapes: [api-reference.md](api-reference.md)
