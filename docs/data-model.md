# Data Model

Entity-relationship overview for the `calculatorapi` app. All models live in `calculatorapi/models/`, one file per entity or family.

For the complete diagram, paste [database-schema.dbml](database-schema.dbml) into
[dbdiagram.io](https://dbdiagram.io). It covers every application model, the automatic join
tables and the framework tables, in PostgreSQL types, with Django defaults, deletion behavior and
partial unique indexes in notes. `python manage.py write_schema_diagram` writes it from the models:
run that after any model change and commit the file, or `tests/test_schema_diagram.py` fails. What a
model can't say goes in `calculatorapi/data/schema_notes.yaml`, never in the file itself. The Mermaid
diagram below is a selected overview.

---

## ERD

```mermaid
erDiagram
    CustomUser {
        int id PK
        string username
        string display_name
        string email
        int current_carat
        int current_paid_carat
        int uma_ticket
        int support_ticket
        bool daily_carat
        bool training_pass
        int sr_shards
        int sr_crystals
        int ssr_shards
        int ssr_crystals
        int club_rank_id FK
        int team_trials_rank_id FK
        int champions_meeting_rank_id FK
        int league_of_heroes_rank_id FK
    }

    ClubRank {
        int id PK
        string name
        int income_amount
    }

    TeamTrialsRank {
        int id PK
        string name
        int income_amount
    }

    ChampionsMeetingRank {
        int id PK
        string name
        int income_amount
    }

    LeagueOfHeroesRank {
        int id PK
        string name
        int income_amount
    }

    BannerTimeline {
        int id PK
        string name
        datetime jp_start_date "nullable"
        datetime jp_end_date "nullable"
        datetime global_start_date "nullable; set when confirmed"
        datetime global_end_date "nullable; set when confirmed"
        int schedule_offset_days "days to push this and every later date forward"
        string image
    }

    BannerUma {
        int id PK
        int banner_timeline_id FK
        string name
        int free_pulls
        bool is_recommended "editorial; presentation only"
        int rate_up_picks "select banners only; null = every listed card is a rate-up"
        string admin_comments
    }

    BannerSupport {
        int id PK
        int banner_timeline_id FK
        string name
        int free_pulls
        bool is_recommended "editorial; presentation only"
        int rate_up_picks "select banners only; null = every listed card is a rate-up"
        string admin_comments
    }

    Uma {
        int id PK
        string name
        int game_id "unique, nullable; the game's card id, e.g. 102001 = character 1020 outfit 01. The join key for imported game data; the image filename starts with it"
        string image
        string image_borderless "the same art without the rarity border; umas_borderless/ in the Space; drawn through Uma.portrait"
        string image_layer_base "layered art, the square base under the frame; umas_layered/base/ (WebP)"
        string image_layer_foreground "layered art, what sticks out past the frame, drawn over it; 392x420; umas_layered/foreground/ (WebP); sent only with the base, as Uma.portrait_layers"
        string small_layer_base "the base's 192 px copy; umas_layered_small/base/; blank until there is one"
        string small_layer_foreground "the foreground's 209 px copy; umas_layered_small/foreground/; sent only with the base's, as Uma.portrait_layers_small"
        string trained_icon "the game's trained-character icon, her portrait inside the horseshoe frame (gold _02, else silver _01); umas_trained/; Team Trials only; linked by race dress"
        string admin_comments
        string purpose "PUBLIC, max 100, never null; the Timeline tile's hover overlay"
        bool is_time_limited
        string title "IMPORTED from here down (import_game_data overwrites): the outfit's [Title]"
        int rarity "initial stars 1..3; the selector ★ gate reads it via the is_three_star property, null = ★3"
        int running_style "1 front 2 pace 3 late 4 end"
        int apt_turf "ten apt_* grades on the game's 1..8 scale (G..S): turf dirt short mile medium long front pace late end"
        int base_speed "five base_* stats at the initial star count"
        int growth_speed "five growth_* bonuses in percent"
        json star_stats "the five stats at every star level, lowest first: [{star, speed, stamina, power, guts, wit}]"
        string jp_name "the JP client's name; from the JP snapshot for every outfit it holds"
        string jp_title "the JP client's [Title]"
        json career_objectives "the character's career goals from objectives.json, the same list on each of her outfits"
    }

    Skill {
        int id PK
        int game_id "unique; the game's skill id"
        string name "global English; blank while global has none"
        string description "the game's text, shown by default"
        string description_detailed "fan translation with numbers; from gametora, optional"
        int rarity "1 white 2 gold 3/4 the two halves of a star-1/2 unique 5 unique 6 evolved"
        int group_id "white (o, and some groups a double-o), gold and x versions of one effect share it"
        int tier "group_rate: -1 penalty, 1 first, 2 double-o white or gold, 3 gold above a double-o"
        int icon_id "one of the game's generic icons, shared by many skills"
        int cost "skill points; null for uniques"
        string precondition "raw game string"
        string condition "raw game string; skill_text.py words it at read time"
        int evolves_from FK "self, nullable; an evolved skill's base, filled by the import"
        string image "skills/<icon_id>.png, set by link_skill_images"
        string admin_comments
    }

    UmaSkill {
        int id PK
        int uma FK
        int skill FK
        string source "unique | innate | awakening | evolved"
        int level "awakening rank 2..7 (6 and 7 from JP), or the star a unique applies from; null for innate"
        string notes
    }

    SupportCardSkill {
        int id PK
        int support_card FK
        int skill FK
        string source "hint (game data) | event (gametora)"
        string notes
    }

    SupportCard {
        int id PK
        string name
        int game_id "unique, nullable; anchors image to the DO Space file. ALSO ENCODES RARITY: 1xxxx R, 2xxxx SR, 3xxxx SSR. A banner may link any of the three; selectors take only an SSR"
        string card_type "IMPORTED: speed stamina power guts wit friend group; blank until imported"
        int rarity "1 R 2 SR 3 SSR; IMPORTED, else the first digit of game_id on save"
        int character_id "IMPORTED: the game's character id, a number not a FK"
        string title "IMPORTED: the card's [Title]"
        json group_members "IMPORTED: a group card's umas by name (support_card_group); [] for every other card"
        string jp_name "IMPORTED: the JP client's name (a group card's is the group's)"
        string jp_title "IMPORTED: the JP client's [Title]"
        json effects "IMPORTED: each training effect's value at the levels the game names"
        json unique_effect "IMPORTED: the unique effect's unlock level, typed effects and the game's sentence, or null"
        string image
        string image_borderless "the game's texture: no frame, no type icon; support_cards_borderless/ in the Space; the site frames it (FramedCard); no fallback to image"
        string admin_comments
        string purpose "PUBLIC, max 100, never null; the Timeline tile's hover overlay"
    }

    UmasOnUmaBanner {
        int id PK
        int banner_uma_id FK
        int uma_id FK
        string recommendation
    }

    SupportsOnSupportBanner {
        int id PK
        int banner_support_id FK
        int support_card_id FK
        string recommendation
        string timeline_display "auto | named | picture | hidden: an SR or R's look on the Timeline only"
    }

    Plan {
        int id PK
        int user_id FK
        string public_id UK "8 letters/digits: the share link"
        string name
        bool is_active "one per user"
        int income_profile_id FK "nullable: null = the account's stats"
        bool is_shared "default false: the link answers"
        bool share_stats "default false"
        bool share_notes "default false"
        int copy_count "copies taken through the link"
        datetime created_at
        datetime updated_at
    }

    IncomeProfile {
        int id PK
        int user_id FK
        int current_carat "and every other GameStats column, as on CustomUser"
        int club_rank_id FK
        datetime created_at
        datetime updated_at
    }

    UserPlannedBanner {
        int id PK
        int plan_id FK "the owner"
        int banner_uma_id FK
        int banner_support_id FK
        int banner_step_up_id FK
        int number_of_pulls "steps on a step-up row"
    }

    BannerStepUp {
        int id PK
        int banner_timeline_id FK
        int anniversary_event_id FK "null on a scout sold alone"
        string kind "step_up | scout | stamp"
        string name
        string card_type "uma | support"
        int banner_count
        datetime jp_end_date "null when it ends with its window"
        datetime global_end_date "null until announced"
        string image
        int order
    }

    PaidGameBanner {
        int id PK
        int banner_id FK
        int game_id UK "the game's own banner id"
        string label
        string image "nullable"
        json card_game_ids "what a scout can give"
        int order
    }

    StoryEvent {
        int id PK
        string kind "story | main_story | anniversary | special, or an EventKind slug"
        int game_id "nullable, unique with kind"
        string name "Global's"
        string working_name
        string jp_name
        string image
        int banner_timeline_id FK "nullable"
        datetime global_start_at
        datetime global_end_at
        datetime global_claim_end_at
        datetime jp_start_at
        datetime jp_end_at
        int carat_amount
        int uma_ticket_amount
        int support_ticket_amount
        int ssr_shard_amount
        int sr_shard_amount
        int hint_book_amount
        int hint_textbook_amount
        int rare_hint_book_amount
        int rare_hint_textbook_amount
        bool rewards_edited
    }

    StoryEventCard {
        int id PK
        int story_event_id FK
        int support_card_id FK "nullable"
        int uma_id FK "nullable, exactly one of the two"
        bool must_get
        string note
        int order
    }

    Scenario {
        int id PK
        string name
        string image "nullable; art often lands after the row"
        string light_image "the picture's 1280 px WebP copy, its 480 px one beside it; blank until there is one (light_pictures.py)"
        int banner_timeline_id FK "nullable; supplies the START only"
    }

    DailyLegendRaceRelease {
        int id PK
        string name
        string image "nullable"
        int banner_timeline_id FK "nullable; supplies the START only"
        int offset_days "signed; added to that start"
    }

    DailyLegendRaceUma {
        int id PK
        int release_id FK
        int uma_id FK "UNIQUE: one release per uma"
    }

    ChangelogEntry {
        int id PK
        string title
        string version
        date date
        string key "nullable unique; set = owned by changelog.yaml"
    }

    ChangelogChange {
        int id PK
        int entry_id FK
        string category
        string text
        int order
    }

    ChampionsMeeting {
        int id PK
        string name
        int cm_number
        datetime jp_start_date "nullable"
        datetime jp_end_date "nullable"
        datetime global_start_date "nullable; set when confirmed"
        datetime global_end_date "nullable; set when confirmed"
        int schedule_offset_days "days to push this and every later date forward"
        string image
        string light_image "the picture's 1280 px WebP copy, its 480 px one beside it; blank until there is one (light_pictures.py)"
        string track
        string surface_type
        string distance
        string length
        string track_condition
        string season
        string weather
        string direction
    }

    LeagueOfHeroes {
        int id PK
        int loh_number
        string name
        datetime jp_start_date "nullable"
        datetime jp_end_date "nullable"
        datetime global_start_date "nullable; set when confirmed"
        datetime global_end_date "nullable; set when confirmed"
        int schedule_offset_days "days to push this and every later date forward"
        string image
        string light_image "the picture's 1280 px WebP copy, its 480 px one beside it; blank until there is one (light_pictures.py)"
        string track
        string surface_type
        string distance
        string length
        string track_condition
        string season
        string weather
        string direction
    }

    UserOshi }o--|| CustomUser : "user"
    UserOshi }o--|| Uma : "uma"
    CustomUser }o--o| ClubRank : "club_rank"
    CustomUser }o--o| TeamTrialsRank : "team_trials_rank"
    CustomUser }o--o| ChampionsMeetingRank : "champions_meeting_rank"
    CustomUser }o--o| LeagueOfHeroesRank : "league_of_heroes_rank"

    BannerUma }o--|| BannerTimeline : "banner_timeline"
    BannerSupport }o--|| BannerTimeline : "banner_timeline"

    UmasOnUmaBanner }o--|| BannerUma : "banner_uma"
    UmasOnUmaBanner }o--|| Uma : "uma"

    SupportsOnSupportBanner }o--|| BannerSupport : "banner_support"
    SupportsOnSupportBanner }o--|| SupportCard : "support_card"

    UmaSkill }o--|| Uma : "uma"
    UmaSkill }o--|| Skill : "skill"
    SupportCardSkill }o--|| SupportCard : "support_card"
    SupportCardSkill }o--|| Skill : "skill"
    Skill }o--o| Skill : "evolves_from"

    Plan }o--|| CustomUser : "user"
    Plan }o--o| IncomeProfile : "income_profile"
    IncomeProfile }o--|| CustomUser : "user"
    UserPlannedBanner }o--|| Plan : "plan"
    UserPlannedBanner }o--o| BannerUma : "banner_uma"
    UserPlannedBanner }o--o| BannerSupport : "banner_support"
    UserPlannedBanner }o--o| BannerStepUp : "banner_step_up"
    BannerStepUp }o--|| BannerTimeline : "banner_timeline"
    BannerStepUp }o--o| AnniversaryEvent : "anniversary_event"
    PaidGameBanner }o--|| BannerStepUp : "banner"

    StoryEvent }o--o| BannerTimeline : "banner_timeline"
    StoryEventCard }o--|| StoryEvent : "story_event"
    StoryEventCard }o--o| SupportCard : "support_card"
    StoryEventCard }o--o| Uma : "uma"
    Scenario }o--o| BannerTimeline : "banner_timeline"
    DailyLegendRaceRelease }o--o| BannerTimeline : "banner_timeline"
    DailyLegendRaceUma }o--|| DailyLegendRaceRelease : "release"
    DailyLegendRaceUma |o--|| Uma : "uma"
    ChangelogChange }o--|| ChangelogEntry : "entry"

    AnniversaryEventBanner }o--|| AnniversaryEvent : "anniversary_event"
    AnniversaryEventBanner }o--|| BannerTimeline : "banner_timeline"
    AnniversaryEventProduct }o--|| AnniversaryEvent : "anniversary_event"
    UserPlannedPurchase }o--|| CustomUser : "user"
    UserPlannedPurchase }o--o| IncomeProfile : "income_profile"
    UserPlannedPurchase }o--|| AnniversaryEventProduct : "product"
    UserPlannedPurchase }o--o| Uma : "target_uma"
    UserPlannedPurchase }o--o| SupportCard : "target_support"
    UserCampaignNote }o--|| CustomUser : "user"
    UserCampaignNote }o--o| IncomeProfile : "income_profile"
    UserCampaignNote }o--|| AnniversaryEvent : "anniversary_event"
```

---

## Key Constraints and Design Notes

### Removing a column takes two releases

A push to `master` runs `migrate` while the old containers are still answering, and a deploy
that fails afterwards rolls the code back and keeps the migration (v2.35). So **the version
live before a release must work on the database after it**, and a column leaves in two steps:

| Release | Code | Database |
|---|---|---|
| Stop using it | the field leaves the model | `SeparateDatabaseAndState`: the state loses the field, the column stays with a `db_default` (`0184` to `0186`, `0204`, `0228`, `0238`) |
| Drop it | no change | `drop_columns()` in `migrations/_retired_columns.py`: Django no longer knows the field, so `RemoveField` can't name it (`0202`, `0227`, `0237`) |

A check constraint that names the column goes in the first step (`0204`), or is rewritten without
it (`0228`): on Postgres, dropping a column drops every constraint that names it, silently.

**An ALTER needs the table to itself, and one that waits its turn stops the site.** Every request that
arrives while it waits for a slow read waits behind it. So `drop_columns()` asks for the table for
200 ms, lets go and asks again (`with_table_to_itself`, `0229`'s way for one table). `AlterGivingWay`
does the same for the default a retired column gets, and `GivingWay` for ordinary operations that are
over in a blink (a check swapped for a wider one, `0246`). Measured on
Postgres 16 with 520,000 planned rows, the version before saving throughout, and one read of the table
that takes 2.5 s:

| | A plain `DROP COLUMN` | `drop_columns()` (`0237`) |
|---|---|---|
| Longest request while it waited | 2.2 s | 0.3 s, as with no migration at all |
| The migration, both columns | 2.2 s | 2.2 s |

A read that lasts longer than about 20 seconds fails the deploy with nothing changed, and the next
deploy tries again.

A column the live version uses to **find** rows takes one release more, before both: the code
that finds them another way, still writing the old column.

### `CustomUser.display_name` — a preference beside the handle

The generated `user_xxxxxx` username is the row's identity (the admin, every
`__str__`) and nothing can change it. Since 2026-09-13 a preference sits
**beside** it, written only by `PATCH /account`: `display_name`,
`CharField(32, blank=True, default="")`. **Unique, ignoring case, among
non-blank names** (`unique_display_name_ci`: `Lower("display_name")` with a
partial condition, so the many blank rows do not collide). Decided 2026-09-13
because display names will be visible to other users through future features,
so nobody may take a name another account goes by; the serializer also refuses
a name equal to any account's *handle*, which would impersonate it. The
serializer's pre-check gives the friendly 400 ("That name is taken."), the
constraint is the backstop for a race, and the view maps that `IntegrityError`
to the same 400. Migration `0057` blanks later duplicates before adding the
constraint (insurance for local databases; prod never held a name before it).
Personal data (a chosen name is), so `purge_user_pii` blanks it. Public in TWO places: beside
a gallery post or comment its owner made, through `public_identity.poster_block` (posting is
the opt-in; see "The gallery" below), and in the home page's supporter list while their Patreon
is linked and `show_name_on_supporters` is on (`NAMED_ON_SUPPORTER_LIST`). Blanking it is
refused while the person has a post up.

→ [auth-and-privacy.md](auth-and-privacy.md) for why this is not a profile
attribute, and [api-reference.md](api-reference.md) for the route.

### `CustomUser.early_access` — the owner's grant, not a pledge

A plain boolean (`0093`, 2026-10-15), ticked in the admin and nowhere else:
`PATCH /account`'s serializer field list is the whitelist and does not carry it.
It is one of the **four ways into `benefits.early_access_for`**, beside a live pledge,
`is_staff` and `content_creator` (below), and it opens ONLY that: not the oshi ladder, not the gallery
look, not `ad_free`. It exists so a tester or a friend can
try features still in early access without being made staff, which used to be
the habit: staff can sign in to the admin, bypass every supporter ladder, and
are excluded from analytics. No end date: revoking it is unticking it, and the
admin history says who did what when (the two bulk actions on the user
changelist log through `log_change` for the same reason). Not personal data, so
`purge_user_pii` leaves it alone.

### `CustomUser.content_creator`: the paid features without a pledge

A plain boolean (`0199`, 2026-12-26), set by staff on the Users page and nowhere else. With
`is_staff` it is what `benefits.is_complimentary` answers, and that opens all four paid
features: `ad_free`, early access, `OSHI_SLOT_CAP` favourites and costume variants. It opens
nothing that says somebody pays: no tier name, no gallery look, no supporter-list row, and
`supporter` on `GET /account` stays about the pledge. `public_identity` sends it as `creator`,
for the label beside the name.

- **It is not a copy of anything**, so it breaks no "entitlement is derived, never stored"
  rule: Patreon owns the pledge, this site owns "we accepted this person as a creator". Never
  model a creator as a `PatreonSupporter` row: the daily sync would switch it off, and the
  home page and analytics would count it.
- A field and not a Django group, because it is read on every request that asks about ads or
  early access, and a group costs a query each time.
- **`db_default`** because the code from before the column still creates accounts for a few
  minutes of a deploy, with an INSERT that leaves it out.
- **A player's own save never writes it back.** `PATCH /account` and the stats half of
  `PATCH /calculator-data` write the columns they changed and nothing else
  (`calculatorapi/save_only.py`), so a save in flight while staff remove the mark can't undo that.
- `purge_user_pii` turns it off: staff know which person each creator is.

**`CustomUser.channel_url`** (`0203`) is the YouTube or Twitch link a creator may add, blank for
everybody else. It holds only what `channel_links.clean` built, never what was pasted. The check
constraint `channel_only_for_creators` (the switch is on, or the link is blank) ties it to the
switch, and `CustomUser.save` clears it when the switch goes off. That lives in `save()` and not
only in the admin's form because Admin mode puts back every field its editor didn't touch after
the form has run (`site_admin/engine.py`, `_keep_untouched`). A `queryset.update()` that turns the
switch off has to blank the link itself, or the constraint refuses it.
→ [auth-and-privacy.md](auth-and-privacy.md)

### `UserOshi` — favourite umas, the first of which is the picture

The umas a person picked as favourites ("oshis" in the code and on the wire,
"your favorite uma musume" on screen), one row each:
`user` (FK, CASCADE, `related_name="oshis"`), `uma` (FK, **CASCADE**), `position`
(0-based). Unique on `(user, position)` and on `(user, uma)`. **The first one is
their picture** in the navbar and on the account page. Every account holds one
(`benefits.FREE_OSHI_SLOTS`); Patreon supporters hold more by tier, so the perk
is the *extra slots*. (Until 2026-10-07 the free count was 0 and the picture
itself was the perk.) `OSHI_SLOT_CAP = 7` is the table's ceiling and equals the
top rung of `benefits.OSHI_SLOT_LADDER` (asserted at import).

- **Written only by `PATCH /account`**, which replaces the whole list and
  renumbers from 0 inside one transaction, so "the first" is always position 0
  among the rows that exist.
- **Entitlement is not stored here.** How many rows the account covers is
  `benefits.oshi_slots(user)` (1 free; 3 / 5 / 7 by tier, the free slot plus
  2, 4 or 6), derived per request like every
  other benefit — except staff, who get `OSHI_SLOT_CAP` regardless of tier
  (`oshi_slots_for(supporter, is_staff=...)`). That bypass reads `is_staff`,
  CustomUser's own field, so it adds no second copy of Patreon entitlement; it
  only unlocks the slot count, `supporter`/`is_supporter` in the `/account`
  response is untouched. **A lapse or downgrade keeps every row**: `GET /account` lists
  them all, shows the picture while `oshi_slots >= 1` (which, since the free
  slot, every signed-in account clears, so a lapsed supporter keeps their
  picture), and `PATCH` refuses only a list that *adds* past the count — a
  subset of what is already held may always be kept, reordered or trimmed.
- **CASCADE on the uma, not SET_NULL**: a slot with no uma is nothing, and the
  list is shown publicly on a profile card, where a dangling slot would be a blank
  tile. The remaining rows keep their positions; the view reads "first by
  position", so a gap is harmless.
- Only a **pickable** uma may be *added*: `Uma.pickable()` is one queryset for
  both `GET /umas` (what the picker lists) and the `PATCH` check, and means
  *with an image* and *not the `(All)` placeholder* (`Uma.ALL_PLACEHOLDER_NAME`,
  exact match). **Costume variants** (`Uma.is_costume_variant`: a `(` in the
  name, `Special Week (Summer)`) are listed for everyone but may be *added*
  only by a supporter on any paid tier, a content creator or staff (`benefits.oshi_variants`,
  sent as `oshi_variants` on `/account` so the picker locks the tiles). Owner's
  call, 2026-10-07. Both checks are on what a save **adds**, like the slot
  check: a held variant survives a lapse and may still be kept or reordered.
  If an editor clears an image later the row
  stays, its `image` is `""` on the wire, and the picture falls through to the
  next oshi rather than to a broken tile.
- **Not personal data.** The site's own art; `purge_user_pii` leaves it. Public only
  through `public_identity.py`, and never with the handle: the first pick beside a gallery
  post or comment, every pick the tier covers on the profile card that opens from one, and
  the first pick on the supporter list for Champion Class (rows chosen by
  `NAMED_ON_SUPPORTER_LIST`).
- Admin: a read-only inline (removal allowed) on the user page. Not editable
  there because the entitlement check lives in the serializer.

### `CalculationConstants` — the projection's tunables

A singleton (always `pk=1`, `save()` pins it, `delete()` is refused) holding every
flat rate and schedule the carat projection uses. Read it with `.load()`, which
creates it with defaults on first access so a fresh database starts correctly
calibrated. `.load()` itself is **not cached** (it is one primary-key lookup), but the
client's copy travels in the cached public half of `/calculator-data`; saving the row drops
that cache like any other catalogue edit (`public_payload_cache.py`).

It also owns `prediction_factor`, which used to be a module constant in
`predictions.py` *and* duplicated in the frontend's `gameConstants.ts` with a
comment on each warning they be kept in sync by hand. `predictions.py` keeps its
DB-free purity: the pure functions take it as a parameter defaulting to the
module constant, and only the ORM wrappers read the model. (It owned
`game_event_end_buffer_days` and four `throughout_*` decay-curve constants too,
until `GameEvent` was dropped on 2026-12-02.) The eight `cm_*_hours` / `loh_*_hours` PvP
milestones live here as well, though the projection never reads them.

### The income ledger

`calculatorapi/ledger.py` assembles a flat, date-sorted list of reward rows (one that
pays over several days lists its instants in `payouts`) from the event rows
(`StoryEvent`, those with `in_income`), `ChampionsMeeting` and
`LeagueOfHeroes`, served as `income_ledger`. The race rows come from the querysets
and effective-date maps `/calculator-data` already has in hand; the event rows
cost a fixed handful of queries whatever their number (`_income_from_events` in
`views/calculator.py`). No model of its own. How an event's payouts are dated is
`reward_schedule.py` ("Event Rewards" in `income-calculation.md`).

It computes **no income**: it places rows on a calendar and nothing more, which
is the one narrow exception to this project's "backend carries no projection
math" rule. Race rows carry no amounts (the payout depends on the user's rank,
which only the client knows), and no row is gated on "today" — the ledger is a
set of dated facts, past ones included, so that the client's single `today`
anchor governs every income source uniformly.

Placing a row is a judgement, though, and `RACE_REWARD_LEAD_TIME` is where that
shows. A Champions Meeting's finals settle and pay out **23:59:59 before** its
listed end (a full 24 hours would land on a banner's closing second, not the reset
after it), so its ledger row is dated that instant while its timeline card
still shows the real window. League of Heroes carries the same lead time since
2026-10-29 (its last day pays then too); both kinds stay listed so a future divergence reads as
deliberate. Because the ledger owns this, every consumer inherits it: the banner
rows, the income tiles, and the uncap-crystals panel (which reads race payout
instants from `income_ledger`, not from `champions_meeting_data`, for exactly
this reason).

### Career periods: read from the game's files, never typed

`career_periods` in `/calculator-data` lists the stretches when a training career costs half the TP
or its races pay more. There is no model: `calculatorapi/career_periods.py` reads both regions'
`campaigns.json`, whose rows say an `effect` and a `value` where a campaign changes a career
(`career_effects` in `scripts/extract_master_snapshot.py`: a campaign for one scenario, or one longer
than 60 days with no per-player clock, says neither). Each is dated by the first of these that
answers:

1. Global's file has the campaign: its own dates.
2. A banner opened in Japan the same day: that banner's Global start plus Japan's length in days.
3. The banner calendar's ordinary prediction, moved by the schedule offsets like an event with dates
   of its own. The campaigns go into the calendar's own `build_effective_date_maps` call as `events`,
   so they cost no query, and they never carry an offset.

New Year's triple is dated to 2050 in both files because it runs 72 hours from the moment each player
draws the fortune; its row carries `window_seconds`, and the draw is taken to be on the first day.
`JP_ONLY_CORRECTIONS` adds an effect Japan's players saw and its file doesn't have. It is empty.

**Two changes start on a day and never end** (`LASTING_CHANGES`), served in the same list with
`end: null`. Each has the day it started in Japan; rules 2 and 3 date it on Global, so nobody types it
and it moves with the calendar:

| `kind` | From in Japan | What it does | Dated by |
|---|---|---|---|
| `reroll_pack` | 2024-08-24, the 3.5th Anniversary's part 2 | rerolls are free for whoever buys the pack | that day's banner |
| `daily_pack_rewards` 100 | 2024-12-19 (`subscription_effect` in Japan's file) | the Daily Carat Pack adds a step: normal pays double, double triple, triple quadruple | that day's banner |

What a day costs or wins is the player's own five columns on `GameStats` (`careers_enabled`,
`careers_per_day`, `races_per_career`, `0218`; `reroll_pack`, `0221`; `rerolls_per_day`, `0225`; each with a
`db_default`) and eight `CalculationConstants`: [income-calculation.md](income-calculation.md), "Careers". They are never
on a posted plan.

`0225` replaced `rerolls_per_career`. It filled the new column with the careers a day of everyone who had
typed one, so 8 careers with 1 reroll each became 8 a day at the same price. `0227` dropped the old
column with `extra_reroll_carats` and `career_max_rerolls`. A tab from before `0225` still sends
`rerolls_per_career`; the API ignores it, so it can't overwrite a number typed in a newer tab.

### `Plan` — a named list of planned banners, and nothing else

An account holds up to `benefits.PLANS` plans (5, up to 60 with a pledge: "The raised limits" below)
and the calculator opens on the active one.
`UserPlannedBanner.plan` is what a row belongs to; the row's owner is `plan.user`.

**A plan holds choices. The account holds facts.** That line decides what goes where:

| Data | Lives on | Why |
|---|---|---|
| Planned banner rows (`number_of_pulls`, `reserved_copies`, `note`, `primary_card`, `second_card`, `primary_target`, the row options) | `Plan` | the choices |
| Which of the owner's stats blocks to read (`income_profile`, nullable) | `Plan` | a pointer, not a fact; dropped when a copy changes owner |
| Its share link and what a copy carries (`public_id`, `is_shared`, `share_stats`, `share_notes`, `copy_count`) | `Plan` | about the plan, not the person; a copy starts with all five at their defaults |
| Carats, tickets, selector tickets, shards, crystals, hint books, the date they are from (`balances_at`), ranks | `CustomUser`, or an `IncomeProfile` the account owns | facts about the person (or about their other game account) |
| The income toggles | same row as the balances | income side |
| `UserPlannedPurchase` | the same stats block as the balances (`income_profile`, nullable) | money the person spends; it feeds income, so it follows the income it feeds |
| `UserCampaignNote` | the same stats block (`income_profile`, nullable) | what the person wrote about a campaign, read beside its purchases |
| `UserStepUpSelection` | the account | already keyed to the banner, and changes no rate (its step 5 picks say which card each climb's certain copy is of, and the first one dates a step-up row's reserved copies) |
| `UserLegendRaceMark` | the account | the umas to farm, whatever is being planned |
| `UserStarPieces` | the account | how many Star Pieces they have for each, and what for |

So the same plan projected for two people gives two different answers, which is the point.
Worked example: Alice (80,000 carats, top ranks) and Bob (12,000 carats, middling ranks)
both hold a plan that says "Kitasan, 200 pulls". Alice sees it comfortably funded. Bob sees
a shortfall. Nothing on the plan differs; everything that differs is on their accounts.

That portability is deliberate. A player can share a plan and another player can take a
copy of it (next section but one, "Share links"), and that is `plans.copy_plan()` plus a
visibility rule. A plan that never
held anything about its author needs no stripping when it is copied and cannot leak what
someone holds or spends. **Do not add a field to `Plan` that describes the person.**
`reserved_copies` passes that test: only the count is stored, and which ticket or crystal
pays for each copy is derived on render from the viewer's own balances.

`note` is the one row column that does NOT pass it: it is the owner's private free text
(1,000 characters, 2,000 for supporters since 2026-12-28; `note_limits.py`, which never cuts or
refuses a note already stored). It lives on the row
because it is about the choice and should differ per plan, and `copy_plan()` keeps the
portability rule true by blanking every note when the copy changes owner, exactly as it
drops `income_profile`. The two overrides are the owner's own: a shared plan with
`share_notes` on shows its notes on the link's card and hands them to whoever copies it
(`copy_plan(carry_notes=True)`), and a Library post carries them when its author ticks
"Include my notes" (`plan_gallery.snapshot_from_plan`). It is excluded from the admin form,
and no public route serves it otherwise.

`primary_card` / `second_card` pass it too: they are catalogue card ids saying which
featured cards the row's odds are about (the first is the one the strip shows, null meaning
the client's default; the second turns on two-card odds). Plain integers, not FKs, because
whether one names an `Uma` or a `SupportCard` follows the row's target. **The server does
not check them against the banner's featured cards, on purpose**: the client ignores an id
the banner no longer features, so an editor removing a card cannot `400` a plan its owner
never touched (the trap step-up selections had to be grandfathered out of). `copy_plan()`
copies both, across accounts too.

`primary_target` (nullable, 1..5) rides with them: the copies the two-card odds take the
first card to before a free copy goes to the second. Null means the client's default for
the banner type (one copy of an uma, MLB of a support card). The serializer checks the
range, which is fine where a membership check is not: no content edit can put a stored
value outside 1..5. Copied across accounts like the ids.

**Row options** (migration `0096`): `tickets_to_use` (nullable count; a number wins over
the stats block's `spend_tickets_on_banners`, owner's call 2026-10-16),
`paid_carat_use` (nullable `none`/`discount`/`all`, overriding the two paid-pull
toggles), `pulls_already_made` (count, default 0) and `excluded_from_projection`
(boolean). Each one's unset value is the old behaviour, so adding them moved no plan's
numbers. Three are choices and copy everywhere. `pulls_already_made` is a fact about the
author's game account, so `copy_plan()` blanks it across accounts like `note`, and the
guest copy's whitelist leaves it out. An excluded row also drops out of `plan_totals()`.

Migration `0192` adds two more, both nullable, with null meaning what every row did before.
`free_pulls_left` (how many of the banner's free pulls the player still has; null = all, 0 =
none) is a fact, so it follows `pulls_already_made`: blanked to null across accounts, never
in a shared plan or a post. `daily_pulls_to_use` (at most this many daily paid pulls; null =
one per day of the banner) is a choice and copies everywhere, like `tickets_to_use`.

Migration `0197` adds `count_to` (nullable `start`/`free_pulls`): the date the row's carats
and tickets are estimated for. Null is the banner's end, what every row did before. A choice,
so it copies everywhere and goes on shared plans and posts; a post from before it has no such
key and reads as the end.

Accepted consequence: purchases are shared by every plan that reads the same stats block.
A pack planned to fund a step-up in one plan still credits its carats while another plan
on the same block is open. Since 2026-09-24 a plan with its own `IncomeProfile` reads that
profile's purchases instead (`plans.purchase_scope`, below), so the sharing follows the
income, not the account.

Step-up picks could still move onto the plan later without losing data (add the FK, copy
the one set into each plan). The reverse would have to merge several sets into one.
Account-side is therefore the choice that stays cheap to change.

**The one exception is a pointer: `Plan.income_profile`.** A person who plays several game
accounts wants a plan projected against the other account's numbers. Those numbers live on
an `IncomeProfile` row the same person owns (next section), and the plan holds only a
nullable FK to it. `plans.stats_target(plan)` returns the profile or the owner's own row,
and is the only place that decides; every read and every save of `user_stats_data` goes
through it. `plans.copy_plan()` keeps the pointer within one account (a Duplicate of "my
alt's plan" should read the alt's numbers) and drops it whenever the copy changes owner, so
the portability argument above still holds.

**`is_active`, not a `CustomUser.active_plan` FK.** That FK would be circular and could be
pointed at somebody else's plan. A boolean on the person's own row cannot. The partial
unique constraint `one_active_plan_per_user` forbids two; zero is repaired by
`plans.get_active_plan()`, which promotes the oldest.

**Every account always has a plan**, without a signal or a change to sign-up:
`plans.get_active_plan(user)` creates "Main plan" the first time anything asks. Migration
`0067` gave one to every user who already had planned rows and skipped everyone else on
purpose, so there is one way a first plan comes to exist rather than two.

**Every plan id is resolved through `plans.get_owned_plan(user, plan_id)`.** That function
is the ownership check. Somebody else's plan and a missing one are the same `DoesNotExist`.

**The cap is checked on creation only.** It never rejects a save to an existing plan and
never deletes one, so lowering it later strands nobody's data.

**Analytics count the ACTIVE plan only.** Spare plans are what-ifs; summing them would
report demand from rows nobody intends. The admin's "Planned by" column counts distinct
users for the same reason.

#### Share links: a shared plan is copied, not opened

**No new share link since 2026-12-07 (the release; built 2026-12-01).** Sharing is a Library post at a level now
(`GalleryPost.visibility`, "The gallery" below; notes/pull-plan-database-plan-3.md). The
links already out (1,014 on 2026-12-01) keep working exactly as described here until their
owners turn them off: `PATCH /plans/<id>` refuses turning one on and `regenerate_public_id`.
The five columns stay until those links retire.

A plan is editable only by its owner. Anyone else sees it by taking a **copy** through its
link, `/app/<public_id>`, and the copy is then theirs to change. The link's card lists each
banner with its pulls, and the owner's notes under `share_notes` (owner's call, 2026-10-30:
a copy already gives anyone with the link those rows), but somebody else's plan never opens
in the calculator. Routes: `views/plan_public.py`, documented in
`api-reference.md` ("Share links"). The link the owner copies is `/plan/<public_id>`, a
link-preview page (`views/plan_share.py`, 2026-10-16) that sends people on to the card. Its
picture, `/plan/<public_id>/preview.jpg` (since 2026-10-19), is drawn by `plan_preview.py`: the
brand strip, the totals and the first banner names over the first banner's art, cached in
`gallery-previews` and never stored. Decided 2026-10-12, replacing the read-only "shared
mode" first proposed in web #107.

| Column | Default | Meaning |
|---|---|---|
| `public_id` | a fresh id | 8 letters or digits (`public_ids.py`); unique. Every create path passes `plans.generate_unique_public_id()`, which redraws on a collision. It never changes now: "Reset link" is refused. |
| `is_shared` | False | Opt-in, per plan. Off, both public routes answer the same `404` as an id that was never issued (`plans.get_shared_plan` is the one visibility check, as `get_owned_plan` is the ownership one). |
| `share_stats` | False | The sharer's resources travel: a copy gets its own `IncomeProfile` seeded from the sharer's stats (`plans.stats_target(source)`) and that block's planned purchases (`plans.purchase_scope(source)`), all as the copier's own rows. Off, the copy reads the copier's own stats and purchases. |
| `share_notes` | False | A copy keeps the row notes. Off, they are blanked, the default cross-account rule. |
| `copy_count` | 0 | Copies taken through the link. `plans.count_copy` bumps it with `F() + 1` and `update()`, so `updated_at` does not move. |

What a copy (`plans.copy_shared_plan`) carries, and why:

- **The rows, always.** Catalogue ids and counts mean the same to anyone.
- **Notes and resources only by the sharer's choice**, both off by default, because both are
  the owner's own words and numbers. "Resources" is the whole stats block AND its planned
  purchases (`attach_income_profile(seed_from=source)`): purchases fund the stats they sit
  beside, so they go together or not at all. Until 2026-10-12 purchases never travelled; the
  owner reversed that. One field of the block stays behind: `balances_at`, the date the
  sharer's balances are from, is `null` on every copy to someone else.
- **The plan name, never.** The copier names the copy.
- **Nothing that points back.** No `copied_from` FK: it would tie the copier's account to the
  sharer's. The count is what the owner asked for, and it survives either plan being deleted.

The copy itself starts private: a new `public_id`, all three flags off, `copy_count` 0. The
cap applies to it like any new plan, and a refused copy is not counted (same transaction).
The owner copying their own link gets an ordinary Duplicate and no count, so the number says
how many other people took the plan.

A guest copies too: the route returns the rows (device-store shape, no row `id`, `user` or
`plan`) and the resources (stats block and its purchases) only if the owner shared them AND
the guest asked for them (`include_stats`), and the client keeps them on the device. The guest has to ask because
their device holds one set of stats, so taking the owner's costs them their own (decided
2026-10-12; an account copy needs no such choice, its seeded profile sits beside the
account's numbers and touches nothing). That is the
one place the owner's full resources leave an account, and only for a plan its owner shared
them on (a Library post can show parts of them, each behind its own box). The count can be
inflated by a script hitting that route; the `public_plan_copy` throttle caps the rate, not
the intent, which is acceptable for a number that is social proof.

**The migration is `0083`, not an edit to `0066`.** Django records migrations by name, and
production applied `0066` on 2026-09-17, so columns added to it afterwards would never reach
the production table, and every plan read would fail. A fresh test database runs the edited
file and passes, which is why neither the suite nor `makemigrations --check` can catch it.

#### Three releases: `UserPlannedBanner.user`

A row belongs to its plan, and the plan to a person. `user` on the row was what was left from
before plans. Dropping it took one release more than "Removing a column takes two releases"
above, because the version live before the first one used it to **find** a row (`user` and `plan`
together), not only to store it. If the code had stopped writing it in one step and that release was
rolled back, the older version would not have found the rows saved meanwhile, and would have refused
the whole save.

| Release | Schema | Code |
|---|---|---|
| 1 (`0209`, `0210`) | rows with no plan join one; `plan` NOT NULL | finds and reads rows by `plan` only, still writes `user` |
| 2 (`0229`) | `user_id` may be empty, its foreign key and index go | `user` leaves the model |
| 3 (`0237`) | `user_id` dropped | no change |

`0237`'s reverse puts the column back empty, and `0229`'s fills it in from each row's plan.

**`0210` does not use Django's own `AlterField` on Postgres.** That one drops the foreign key and
puts it back, which locks the plans' table after the rows', while a save locks them the other way
round (`plans.lock_plan` first). At production's size, with a few saves running, it killed saves
in every try and the migration itself in some. Any change to a foreign key on this table needs the
same care.

**`0229` drops a foreign key, so it has to lock two tables, and it gives way instead of waiting.** It
asks for both locks for 200 ms at a time, up to 40 times. Postgres only kills somebody over a deadlock
after a full second, so no save is ever the one killed. Measured on Postgres 17 at 525,000 rows with
the version before it saving throughout:

| | Django's own `AlterField` | `0229` |
|---|---|---|
| Runs where a save or the migration was killed | 6 of 10 | 0 of 29 |
| Both tables locked for | not measured | under 1 ms |
| Longest request while it ran | 1.25 s | 0.29 s |

If a read holds one of the tables for longer than about 20 seconds, it gives up, changes nothing and
fails the deploy. The next deploy tries again.

An `AlterField` subclass that replaces `database_forwards` must replace `database_backwards` too:
Django's calls `self.database_forwards`, so the reverse silently runs the forward path. The suite
runs on SQLite and can't see it.

### `IncomeProfile` — a second stats block, for a plan that reads its own numbers

The stat columns (rank FKs, income toggles, balances and the date they are from, skipped races) are defined once,
on the abstract `GameStats` model in `models/game_stats.py`, and inherited by both
`CustomUser` (the account's own numbers, as always) and `IncomeProfile` (the numbers of
another game account the same person plays). Moving the fields off `CustomUser` into the
base changed no column; `makemigrations --check` must stay quiet for `CustomUser` after any
edit to the base, and if it does not, the base drifted and the fix is the base, never a
migration on the user table. The serializers mirror it: `GameStatsSerializer` holds the
field list and `UserStatsSerializer` / `IncomeProfileSerializer` set only the model, so a
plan switch hands the client either block in the same shape and it never learns which.

A profile has `user` (CASCADE, `related_name="income_profiles"`), the stats and
timestamps. No name (decided 2026-09-21): a profile is reached only through the plans that
point at it, so a name would have nowhere to appear yet. `user` is kept even though every
pointing plan already knows its owner: it is the ownership check, the cascade on account
delete, and the admin's list column. Nothing here is personal data; `purge_user_pii`
leaves it alone.

**Lifecycle, all in `plans.py`:**

| Operation | What happens |
|---|---|
| `attach_income_profile(plan)` | creates a profile seeded from whatever the plan reads today (`stats_target`), points the plan at it. No-op if it already has one. `GameStats.field_names()` drives the copy, so a new stat column is copied without anyone remembering. |
| `detach_income_profile(plan)` | points the plan back at the account; deletes the profile if no other plan still uses it. |
| `delete_plan(plan)` | after the delete, the same unused-profile check. |
| `copy_plan(source, owner=...)` | same owner: keeps the pointer (this is how two plans come to share a profile in v1, there is no picker). Different owner: `None`. |

`Plan.income_profile` is `SET_NULL`, not `CASCADE`: deleting a profile in the admin sends
its plans back to the account's stats and never takes a banner row. The API exposes the
profile only as `separate_income: true | false` on `PATCH /plans/<id>` and a read-only
`income_profile_id` on `Plan`; a body can never name a profile by id, because attaching an
existing profile is a later feature that needs its own ownership check.

**Purchases follow the profile** (since 2026-09-24; `migration 0071`).
`UserPlannedPurchase.income_profile` is a nullable FK: null is the account's own
purchases, set is that profile's, and `plans.purchase_scope(plan)` is the companion of
`stats_target`, the one place that decides which set a plan reads and reconciles. Every
route that serves or saves `user_planned_purchase_data` goes through it: `GET
/calculator-data` (the active plan's block), `GET /plans/<id>` (the plan being switched
to, so a switch delivers the purchases beside the stats) and the purchases collection of
`PATCH /calculator-data`. `user` stays on the row as the owner and the ownership check,
and `clean()` refuses a profile of another user (the API can never produce one, the scope
comes from an owned plan).

The FK is `CASCADE`, unlike `Plan.income_profile`: turning separate resources off already
deletes an unshared profile's stats, and its purchases go with them. `SET_NULL` would fold
them into the account's list, and a product planned on both sides would become two rows
for one product, one of which the Selectors page cannot show but the projection still
credits. `attach_income_profile` copies the purchases the plan sees today onto the new
profile (including selector picks), the same way it copies the stats, so flipping the
toggle changes nothing on screen. A Duplicate shares the pointer and so shares the
purchases. Step-up picks stay on the account: they change no rate.

### `UserCampaignNote`: a note on a campaign, beside its purchases

Migration `0191`. One row is what a player wrote about one `AnniversaryEvent` on the
Selectors page: `user`, `income_profile` (null is the account's own), `anniversary_event`,
`note` (the banner note's limits, `note_limits.py`).
A campaign has no row of the user's own to put a column on, hence a table.

- **It follows the stats block exactly as purchases do**: `plans.purchase_scope()` decides
  whose notes a plan reads and saves, `attach_income_profile` copies them, the profile's
  `CASCADE` takes them.
- **One note per campaign per block takes two constraints**, `one_account_note_per_campaign`
  (`user`, campaign, where the profile is null) and `one_profile_note_per_campaign`
  (`income_profile`, campaign, where it isn't). SQL never counts two NULLs as equal, so one
  constraint over all three columns would not hold for the account's own notes.
- **An empty note is no row.** `views/user_campaign_note.py` matches rows by campaign, not
  by row id, so its save is its own function rather than `replace_user_rows`.
- **Private text.** Only its owner is ever sent it. `attach_income_profile` leaves the notes
  behind when the seed plan is another person's, even with `share_stats` and `share_notes`
  on, and no share route carries them. A Library post does only when its author ticks both
  notes and purchases (`plan_gallery.posted_purchases`). The admin page shows whose note is on which
  campaign and never the text. It is in `PRIVATE_MODELS` and `_IRRELEVANT_MODELS`.

### `UserLegendRaceMark`: an uma to farm

Migration `0235`. One row is an uma a player marked on the Legend Races page: `user`, `uma`, once each
(`one_legend_race_mark_per_uma`).

- **The uma, not her race.** Her pieces come from her daily race and from the limited event before it, and both
  name her by the same `Uma` row. An editor can also move her between batches that have no date yet.
- **The account's**, like the step-up picks: no plan, copy, share link or post carries them.
- **An id with no uma is dropped by a save, not refused** (`views/user_legend_race_mark.py`): the same body holds the
  player's stats and banners. `merge_duplicate_umas` moves a mark with its uma.
- In `PRIVATE_MODELS` and `_IRRELEVANT_MODELS`.

### `UserStarPieces`: a count, a goal and a place in the order

Migration `0241`. One row for each (user, uma), `one_star_piece_count_per_uma`: `pieces` and when they were true
(`pieces_at`), `goal_kind` with `goal`, `position`, and `revision`. Saved by `PUT /star-pieces`
(`views/star_pieces.py`) and read as `user_star_piece_data`.

- **Its own table, so a count outlives its mark.** The marks are saved as a whole list, and an old tab can take one off.
  Nothing in the route deletes a row: one left out of a save is kept, after the ones sent.
- **The day she is ready is never stored.** The page plays out one race a day in total from `pieces_at`, so the day holds
  however long the player stays away.
- **`goal`** is blank for `unlock`, the star (4 or 5) for `star`, the pieces for `number`. The star and never its cost:
  the costs are `CalculationConstants.star_pieces_to_star_4` and `_5` (200 and 300), one step each, so a correction reaches
  every saved goal. A blank cost means that star isn't offered.
- **`revision` is the save that last changed the row**, and the highest of a player's rows is their list's version. A save
  names the version it was read at and gets a 409 when the account has moved on. A counter, since a time loses its
  microseconds in a browser. The save locks the account's row, because the first one has no count to lock.
- **The account's**: no plan, copy, share link or post carries them. `merge_duplicate_umas` keeps the later count.
- In `PRIVATE_MODELS` and `_IRRELEVANT_MODELS`.

### `UserPlannedBanner` — exactly-one check constraint

A DB-level `CheckConstraint` named `exactly_one_banner_target` enforces that every row has
exactly one of `banner_uma`, `banner_support` or `banner_step_up` set and the other two
null. The serializer also validates this at the application layer before the row reaches
the database.

It replaced the two-way `only_one_support_or_uma` in migration `0039` when step-ups were
added. A three-way `Q(...) | Q(...) | Q(...)` rather than a count, because the constraint
has to be expressible in SQL and enumerating the legal combinations is what Django's
`CheckConstraint` can compile.

This is the discriminated union that the frontend mirrors — narrowed with
`plannedBannerTarget()`, never by checking which FK happens to be set.

### `BannerStepUp` — the paid banners: Select Step-Ups, guaranteed scouts and Stamp Banners

`kind` says which. A **scout** is one 10-pull with a guaranteed ★3 or SSR for a flat
`CalculationConstants.paid_scout_cost`, each sold once: one row per batch and pool, with
`banner_count` scouts and their distances or teams in `groups`. It shares the step-up's dates,
pool and paid-only rule, which is why it shares the table, and has none of the rest: no ladder,
no odds, no picks (`UserStepUpSelection` refuses it), and no campaign when it is sold alone.
`max_steps` is `banner_count` there. `step_up_needs_a_campaign` keeps `anniversary_event`
required on a step-up, where it supplies the picks' cutoff.

A **Stamp Banner** sells pulls at `CalculationConstants.stamp_pull_cost`, and stamps that unlock
three guaranteed SSRs (`stamp_odds`; `docs/income-calculation.md`). One row is one banner, so
`clean()` holds `banner_count` at 1, and `max_steps` is 170, the most pulls it can take. It has no
picks here either: the game's three rate-up cards aren't stored. A plan on it counts real pulls,
so `unit` is `pulls` and its rows join a plan's pull total, unlike steps and scouts.

`is_shown` off takes a banner of any kind out of everything a player can choose from
(`banner_step_up_data`, the Timeline, Rankings). Planned rows keep working: a signed-in row
nests its own banner, and ids are looked up in `banner_step_up_hidden_data`. PATCH accepts a
hidden banner for the same reason.

**An end of its own.** The game keeps some paid banners open after the ordinary banner they opened
with. `jp_end_date` and `global_end_date` hold that end, and both are empty on a banner that ends
with its window. `predictions.paid_banner_dates` is the only place that applies them:

| Filled in | The end |
|---|---|
| Neither | the window's |
| `jp_end_date` | the window's, moved by the whole days between the two JP ends |
| `global_end_date` | that date, whatever else is filled in |

A window that ended 2025-11-19 in JP beside a Stamp Banner that ended 2025-12-26 is 37 days. While the
site predicts that window's Global end as 2028-11-09, the stamp ends 2028-12-16, and a delay on the
window moves both. The start is always the window's, so a plan's order never depends on these columns.
An end worked out from JP is an estimate even beside a confirmed window, so those dates are served as
predicted and the bell never announces them. `clean()` wants the window's dates on the same server
first, and an end after its start. Every reader of a paid banner's dates asks this function (the
serializer, `planned_effective_start`, `analytics/banners.py` and Rankings with it,
`site_news.ending_soon`): one that looks the window up in the date map itself gets the wrong end.

The rest of this section is a step-up.

A Select Step-Up is not a banner you pull on; it is a five-step cost ladder bought with
paid carats, where the fifth step of each round hands over a card the player chooses from
the back catalogue. One row per **pool** per campaign, not one per banner: `card_type`
says which pool (`uma` = star-3, `support` = SSR) and `banner_count` says how many such
banners the campaign runs. The 5th Anniversary is therefore two rows, not five.

`max_steps` is a property, `banner_count * 5` — served rather than left to the client so
the count and the rule that turns it into steps stay together.

**Two FKs, and they must agree.** `banner_timeline` says when the ladder is buyable;
`anniversary_event` says which campaign it belongs to (and therefore which
`jp_cutoff_date` bounds its candidates). `clean()` validates that the timeline is one of
the campaign's own Parts, because nothing in the schema prevents wiring a step-up to a
window its campaign never runs in. Both use `related_name="step_up_banners"` — different
models, so no clash, and each side reads naturally.

The cutoff is **folded onto the serialized step-up** as `jp_cutoff_date`, the same way
`AnniversaryEventProductSerializer` folds it onto a selector product. The client reads it
from there rather than joining the campaign: one place resolves the cutoff, and it is the
server.

### `PaidGameBanner` — a paid banner as the game sells it

One row per banner in the game: its picture, what tells it from its batch ("Mile", "Medium 2")
and, on a scout, the ★3 umas or SSR cards it can give. A batch of eight scouts is one
`BannerStepUp` to plan and eight of these to look at; a step-up and a Stamp Banner have one each.
The Timeline and the Selectors page draw them. **The planner never reads them**: `banner_count`
alone says how much a plan may hold, so the two are never made to agree. The admin shows how many
are entered and warns when the count isn't a whole multiple of it (the game sells some scouts twice
each: a count of 4 from two banners).

`card_game_ids` is a list of the game's ids, not two link tables. The game's file owns it, nobody
edits it by hand, and the browser already has every card by game id. The price is that the database
can't check the ids, so `clean()` refuses one the site has no card for. The browser skips an id it
doesn't know.

The picture is `paid_banners/<game id>.webp`. It never goes in `BannerStepUp.image`: the planner
draws that one in a small square in place of the row's staircase, ticket or stamp.
`scripts/upload_paid_banners.py` puts the pictures in the Space, run by hand.

### `UserStepUpSelection` — the ten cards a user would pick

One row per filled slot, keyed to **`BannerStepUp`** rather than to `UserPlannedBanner`.
"Which ten cards would I pick here" is a fact about the banner, not about a plan row: it
changes no cost and no rate. So it needs no plan to exist, and survives one being deleted.

That keying is also what keeps it a **flat sibling collection** in the PATCH body.
Hanging it off `UserPlannedBanner` would have forced a writable nested serializer,
because a newly staged planner row has no id until the same request creates it — the
client could not have referenced it.

Five constraints:

| Constraint | What it says |
|---|---|
| `exactly_one_selection_card` | one of `uma` / `support`. **Exactly** one, unlike `UserPlannedPurchase.at_most_one_selector_target` — an empty slot is an absent row, so a row with no card means nothing |
| `unique_step_up_selection_slot` | one card per `(user, banner_step_up, slot)` |
| `one_step_up_target_per_banner` | partial unique index on `is_target=True` — at most one first-climb step 5 pick per banner |
| `step_up_later_pick_is_a_climb` | `later_pick` is null, 2 or 3 |
| `one_step_up_pick_per_later_climb` | partial unique index — one card per `(user, banner_step_up, later_pick)` |

**A step-up sold more than once has a step 5 pick per climb** (`0231`). A campaign sells the
same ladder up to three times (`banner_count`). `is_target` is the first climb's pick and
`later_pick` (2 or 3) a later climb's. A climb with no pick of its own repeats the one
before it, so one column holds every case of three:

| Climbs 1, 2, 3 | Stored |
|---|---|
| A, A, A | A is the target |
| A, B, B | A is the target, B has 2 |
| A, A, B | A is the target, B has 3 |
| A, B, A | A is the target and has 3, B has 2 |
| A, B, C | A is the target, B has 2, C has 3 |

A `later_pick` past `banner_count` is stored and served, never refused, and the web ignores
it: an editor correcting a count must not `400` a whole plan. Only the admin form
(`clean()`) objects. The ten cards themselves are one set for every climb.

The card FKs **CASCADE**, not `SET_NULL`. A nulled FK would leave a row the first
constraint forbids, and nothing is lost: the UI renders slots 1–10 and derives the empty
ones from *missing* rows, so a cascaded delete and a nulled FK look identical on screen.

**Eligibility is validated but grandfathered.** A card released on JP after the
campaign's `jp_cutoff_date` is rejected — *unless* the user already had that
`(step-up, card)` pair stored. Cutoffs are reference data editors keep correcting, and
re-checking untouched picks lets one narrowed cutoff `400` an entire PATCH, taking the
user's stats and banners with it. `UserPlannedPurchaseSerializer` learned this the hard
way and solves it with `_pairing_is_unchanged`; that keys off `self.instance`, which
cannot work here because selections are replaced wholesale with **id-less** rows, so
every row is a create. `_stored_selection_pairs` snapshots the prior set before the
reconcile instead.

The projection reads one thing from it: the first climb's step 5 pick is the card a row's reserved copies
are of, so its JP date decides which selectors can pay for them (`stepUpReservedCards` in
`useBannerResources.ts`). See `frontend/docs/resource-projection-logic.md`.

### `AnniversaryEvent` owns the link to `BannerTimeline`, not the other way round

A campaign spans several banner "Parts" (the 3rd Anniversary is four separate
`BannerTimeline` rows), recorded by the `AnniversaryEventBanner` through table with a
`part_number`. The link deliberately lives on the campaign side: `BannerTimeline` is
shared, heavily-used content and gains no campaign column, exactly as `StoryEvent`
and `Scenario` own their own FK to it.

**The campaign owns no dates.** `start_date` / `end_date` are resolved by spanning the
linked parts — earliest resolved start, latest resolved end — via
`predictions.anniversary_event_effective_dates`. That keeps campaigns on the one shared
prediction calendar, inheriting `is_predicted` and the cascading schedule offsets for
free. A standalone set of jp/global date fields would need its own prediction anchor,
and with only ~3 campaigns holding confirmed global dates that anchor would be far
weaker than `BannerTimeline`'s. `is_predicted` is true if **any** contributing part is
predicted: a range is only as certain as its least certain edge.

**`main_start_date` is a third date: when the event itself begins.** An anniversary opens
with a **Part 1 run-up** — "the anniversary is coming, here are some login rewards" — and
the anniversary proper starts at **Part 2**, on JP 02-24 or 08-24, the game's own launch
date. `start_date` answers "when does the campaign open"; `main_start_date` answers "when
is the anniversary", and they sit about ten days apart. `predictions._main_part` picks it:

- **Anniversaries** take the lowest `part_number` **≥ 2**. Selected on part number, never
  on date order — the 5th Anniversary's Part 4 opens *before* its Part 3 (concurrent
  banners, as the sheet records them), so "the second part by date" is not Part 2.
- **Falling back to the opening part** covers two real shapes. The 0.5th Anniversary has
  no Part 2 in the timeline data at all (that banner has no `BannerTimeline` row, so only
  its Part 3 link resolves), and a campaign an editor has linked only a Part 1 to has no
  later part to point at.
- **`new_year` and `campaign` keep the opening part.** Only anniversaries run a run-up. A
  New Year campaign's Part 1 *is* the New Year banner (New Years 2025 = Katsuragi Ace +
  Mr. C.B.), and the `campaign` catch-all is a single-part promotion. For both,
  `main_start_date == start_date`.

It is never null when `start_date` isn't, and always inside `[start_date, end_date]`.
`applied_offset_days` tracks the **main** part, because that is when its products go on sale
unless one opens with a later part. Consumers that *place* a campaign on a calendar (the
planner's section bands, the Timeline's campaign card) read `main_start_date`; the projection
credits a purchase at its product's own `opens_at`; consumers describing the campaign's
window read `start_date` / `end_date`.

### `AnniversaryEventProduct` — one tagged model for packs and selectors

Carat packs and selector tickets are the same shape: a priced item attached to a
campaign, bought in some quantity, crediting paid carats. The only difference is that a
selector additionally grants a ticket, which `product_type` records
(`carat_pack` / `uma_selector` / `support_selector`). Two near-identical tables would
have duplicated every field and forced every reader to union them; this repo already
narrows on tag fields elsewhere (see `event_type` on the timeline union).

Real-money prices live in the database, never in code, so they can be corrected without
a deploy when the store changes.

`opens_with_part` (nullable; `0137`): the campaign part the product goes on sale with.
Blank = the main part (`predictions._main_part`). An anniversary's 1500 Carat Pack opens
with Part 3 (a teammate, 2026-11-12), filled by the fill-blanks migration `0138`, except the
2.5th Anniversary, which sells it with Part 2. A part, not a date, because campaign
dates are predicted and move. The API resolves it to `opens_at`
(`notes/campaign-purchase-parts-plan.md`).

### Selector eligibility: a derived gate and a stored one

Two independent gates decide whether a selector may take a card. The **temporal** one is
derived; the **intrinsic** one is stored. Both must pass — `eligibility.py`'s
`selection_refusal_reason()` is the single entry point that checks both, and callers use
it rather than `is_eligible()` alone.

#### The intrinsic gate is stored, on `Uma`

`Uma.is_time_limited` (default `False`) and `Uma.rarity` mark units a selector can
**never** take at any cutoff. Neither is derivable: a time-limited or ★1/★2 unit sits on
ordinary banners and is indistinguishable from a selectable one from the banner data
alone. Both sit in the admin under "Selector availability".

The ★ half is read through the `Uma.is_three_star` **property**: `rarity` is 3, **or
null**. Null counts as ★3 so an uma nobody has game data for (anything not on global yet)
stays selectable. `import_game_data` writes `rarity` for every uma in the global snapshot
and overwrites a hand edit there; for an uma that is not on global, an editor sets it by
hand and the import leaves it alone until the uma releases. There was a stored "Is ★3"
checkbox until migration 0065, which carried each hand-unticked row with no rarity
forward as ★2, since the box never said which of ★1/★2 it was.

This gate is **independent of the cutoff and bites even when the cutoff is `null`**, which
the temporal gate waves through. That is why neither serializer backstop may early-return
on a null cutoff — the old `if cutoff is None: return` admitted exactly these units.

`SupportCard`'s gate is its `rarity`: a support selector grants only an SSR, so an SR or R
card is refused (a null rarity, a card with no game id, counts as SSR). It used to have no
gate at all, because SR and R cards sat on no banner and their missing release date kept them
out; once the timeline listed them on banners, that stopped holding (2026-11-10). Both
predicates read the uma flags defensively (absent ⇒ unrestricted).

Like the cutoff, both flags are **grandfathered against a user's stored picks**. An editor
flagging a unit must not `400` the plan of everyone who already picked it — that rejection
takes their stats and banners down with it. The existing grandfathering in
`UserPlannedPurchaseSerializer._pairing_is_unchanged` and
`UserStepUpSelectionSerializer`'s `stored_pairs` runs *before* either gate, so it covers
both for free.

#### The temporal gate is derived

A selector may only take cards released on JP on or before its cutoff (inclusive). There
is no stored "JP release date": it is derived as `MIN(BannerTimeline.jp_start_date)` over
the banners a card has appeared on (`calculatorapi/eligibility.py`). Validated against
the source sheet's own cutoffs — `30184 Sakura Bakushin O` derives 2024-01-31, exactly
the 3rd Anniversary cutoff it is listed as selectable under; `30287 Neo Universe` derives
2026-01-30, exactly the 5th's. Deriving keeps this correct for free as banner data grows;
a stored column would drift.

Note the constraint is usually **binding**, and that is correct: a campaign's cutoff
falls before its own banners, so a selector granted at an anniversary essentially never
covers that anniversary's featured unit.

### Rank tables — static reference data

`ClubRank`, `TeamTrialsRank`, `ChampionsMeetingRank`, and `LeagueOfHeroesRank` are static reference tables seeded from fixtures. They are never written to by user-facing endpoints. `CustomUser` and `IncomeProfile` each hold a nullable FK to a tier in each table (through `GameStats`).

`ChampionsMeetingRank` and `LeagueOfHeroesRank` feed the resource projection through the income ledger: each event pays its rank's carats over its payout days (`race_payouts.py`, the ledger row's `payouts`), and a day counts once it falls inside a banner's window. → `docs/income-calculation.md` ("Rewards paid day by day")

**A CM or LoH rank's payout can change from a later event on.**
`ChampionsMeetingRankReward` / `LeagueOfHeroesRankReward` (`models/race_rank_reward.py`,
migration `0104`) hang off the rank (`related_name="rewards"`, CASCADE), one row per
`(rank, from_event_number)`: "from event #N on, pays `income_amount` carats". The largest
`from_event_number` at or below an event's number wins; below the first row the rank's own
`income_amount` pays, so a rank with no rows behaves as it always did. Carats only. They are
content (`CONTENT_MODELS`, the editor group), edited inline on the rank's page, and served
as each rank's `rewards` list. → `docs/income-calculation.md` ("Rewards that change with
the event number")
Both the rank and each row carry **`day_amounts`** (`0106`): carats per payout day, 5 for a
CM and 8 for an LoH, checked in `clean()` to have that length and to add up to the row's
carats; blank is allowed. → `docs/income-calculation.md` ("Rewards paid day by day")

**A Champions Meeting rank also says which Finals result it is** (`finals_league` `graded` /
`open`, `finals_group` `A` / `B`, `finals_place` 1..3; `0205`, filled by exact name in `0206`),
so a logged Finals finds what it paid without matching a display name. All three or none
(`cm_rank_finish_whole_or_blank`; "None" has none), and one row per result
(`one_cm_rank_per_finish`). The codes are `PvpRun`'s. The Open League's Group B finishes have
no row: they are constants. → `docs/income-calculation.md` ("What a logged Champions Meeting
ticket paid")

### `ChampionsMeeting` and `LeagueOfHeroes` are the same shape

The two hold identical data — course details (`track` … `direction`) — differing only in
their number field (`cm_number` / `loh_number`). Each may have one `PvpGuide` (below),
through a OneToOne on the guide's side, so neither model carries a guide column. They render
through one shared frontend card (`components/timeline/RaceEventCard.tsx`), so a field
added to one almost always belongs on the other; the same goes for their serializers and
`ModelAdmin` fieldsets.

They are deliberately **two concrete models, not one table with a type column**: they
predict their global dates against *separate* anchor sets (see below), and merging them
would mix those anchors. The fields are duplicated rather than pulled into an abstract base
— a conscious trade of a little repetition for keeping each model readable on its own.

The course columns are non-null, so "not announced yet" is encoded as a **sentinel**:
`"TBD"`. The frontend translates it into a pending state rather than rendering it raw.
The five `*_recommendation` int columns are gone (out of the models in `0186`, dropped in
`0202`): the PvP guide's stat rows replaced them.

Both carry a nullable `course` FK to `RaceCourse` (below), `on_delete=PROTECT`, set by the
admin's "Link courses". The typed course columns stay beside it until every event has a
course; a later release can retire them.

### `RaceCourse`: the course map's record

`models/race_course.py`, one row per game course set (a racecourse, a surface, a distance
and a variant, e.g. Kyoto's outer course), from a teammate's scraper output of the game's
course parameters. The plan: `notes/course-map-plan.md`. **Content**
(`content_snapshot.CONTENT_MODELS`, listed before the events that point at it), edited by
the "Content editors" group.

- **`region` + `game_id` are unique together.** Every row is `jp` today: no difference was
  found on the courses global's early events (before League of Heroes 3) use, so every event
  links to the JP row (owner, 2026-11-02). If one turns up, that course gains a `global` row
  and its early events are re-linked; nothing that reads a course asks which version applies.
- **The game's numbers, verbatim**: `corners` `{start, length, number}` (the game's number,
  counted back from the finish in fours; -1 is a normal corner), `straights` `{start,
  length, front}`, `slopes` `{start, length, slope}` (percent times 10,000), and
  `surface_changes` `{start, surface}`. All metres from the gate; a stretch in none of them
  is a gap, never filled in. The only clean-ups (`course_shapes.py`, each written to
  `flags`): straights re-paired in race order (the scraper's pairing broke three records),
  corner 90 on 10613 dropped (not a corner, a teammate), a part past the finish cut at the line.
- **`shape`** is the game's 1,001-point path in SCREEN axes: point i at i / 1000 of the
  distance, z flipped into SVG's downward y (the game's z points up, so an unflipped path is
  mirrored), turned so the home straight runs along the bottom, metres, 0.1 m. Null for a
  straight course or one with no path file. `path_source` names the file; `path_candidates`
  holds the other file where the name codes left two (rail variants a few metres apart),
  for the admin's swap.
- **`later_laps`** (inside / outside) and **`show_map`** are the editor's: a re-import
  never changes them, except that it may turn `show_map` OFF for a record it couldn't make
  whole. `flags` and `source_data` (the scraper's whole record, for a later layer that needs
  a field nobody modelled) are admin-only and never serialized.
- **The event's link comes from the game**, never from matching the typed columns:
  `scripts/data/jp_snapshot/race_links.json` (`extract_master_snapshot.py --region jp`)
  maps each CM and LoH number to its course set through `champions_race_condition` /
  `heroes_race_condition`, `race_instance` and `race`. JP's tables are used because they
  know every event global will run; global's stop at the events it has run.

The rows and the links are an editor's two admin imports (`admin.md`, "Race courses"),
never a deploy step. Admin mode's form for one CM or LoH can also fill in its course, from
the same `race_links.json` (`site_admin/game_files.race_draft`). A course reaches the client
nested on its events (`api-reference.md`).

### `PvpGuide`: what to build for one CM or LoH

`models/pvp_guide.py`. Written by staff in the site's guide editor or the admin, served by
`GET /pvp-guides/<kind>/<event_id>` and shown on the site's PvP page. All eight tables are
**content** (`content_snapshot.CONTENT_MODELS`).

```mermaid
erDiagram
    PvpGuide |o--o| ChampionsMeeting : "champions_meeting (PROTECT)"
    PvpGuide |o--o| LeagueOfHeroes : "league_of_heroes (PROTECT)"
    PvpGuide }o--o| Scenario : "scenario (SET_NULL)"
    PvpStatConfig }o--|| PvpGuide : "guide"
    PvpUmaRecommendation }o--|| PvpGuide : "guide"
    PvpUmaRecommendation }o--|| Uma : "uma"
    PvpSkillRecommendation }o--|| PvpGuide : "guide"
    PvpSkillRecommendation }o--|| Skill : "skill (any with a name)"
    PvpStyleNote }o--|| PvpGuide : "guide"
    PvpDeck }o--|| PvpGuide : "guide"
    PvpDeckSlot }o--|| PvpDeck : "deck"
    PvpDeckSlot }o--o| SupportCard : "support_card (nullable)"
    PvpTeamComp }o--|| PvpGuide : "guide"
```

- **One guide table for both kinds.** The CM/LoH two-model split exists because each
  predicts dates against its own anchors; a guide holds no dates (the client already has
  the event's). So `PvpGuide` points at exactly one event through two nullable OneToOnes and
  the `exactly_one_pvp_event` check constraint (the `exactly_one_banner_target` idiom),
  repeated in `clean()` as a form error. `event_type` on the wire is derived from which FK
  is set.
- **`PROTECT` on both event FKs**: a guide is weeks of an editor's work, so deleting an
  event with a guide is refused; delete the guide first.
- **Every section is optional**, the superset of the sheet's two formats (the JP-era deck
  lists and the global per-cup tables). Each child carries a `style`
  (`PvpStyle`: everyone, runaway, front, pace, late, end; TextChoices, display order
  `STYLE_ORDER`, sorted in Python) and usually an `order`.
  - `PvpStatConfig`: several rows per style is the point (variants). The five stats are
    short TEXT, because the sheet's values carry markers (`1100+`, `578*` for a footnote,
    `901* + 1 Gold`) an integer would drop.
  - `PvpUmaRecommendation`: unique `(guide, style, uma)`, stars 1..5 and never
    `style=everyone`, both as check constraints.
  - `PvpSkillRecommendation`: `category` (`PvpSkillCategory`), optional `tier` 0..4,
    unique `(guide, style, category, skill)`. **Any skill with a name** (`shown_q`,
    `models/skill.py`), JP-only ones included, in three layers: the FK's `limit_choices_to`
    (form and admin autocomplete), `clean()`, and the prefetch filter in
    `pvp_guides.guide_queryset`, so a skill that loses its name later stays stored but
    unshown. A reader without early access is sent only the skills on global
    (`pvp_guide_editing.sees_jp_only_skills`).
  - `PvpStyleNote`: one markdown block per style, unique `(guide, style)`.
  - `PvpDeck` → `PvpDeckSlot`: slot 1..6, `is_borrow`, `order` 0 = the card and 1+ =
    alternatives for the same slot, unique `(deck, slot, order)`; `support_card` is
    nullable but `slot_has_card_or_note` requires a card or a note. `limit_break` (`0129`,
    0..4, null = the guide doesn't say) is the LEAST limit break the guide recommends for
    the row's card, drawn as the game's diamonds on the deck card; only a row with a card
    holds one (`limit_break_needs_a_card`). It replaces the sheet's diamond notes ("◆◆◆◇ +
    or spd" on the "or" row): the sheet loader read them into the field, and
    `convert_deck_limit_breaks` moved the ones already stored, once. Only the diamond part
    is read; the rest of a note stays as written (`deck_limit_breaks.py`, owner 2026-11-02).
  - There is no honorable-mentions table (dropped in `0092`): a guide that wants that row
    adds a deck labelled "Honorable mentions".
    `PvpDeck.is_highlighted` ("Swap-ins", `0105`; "Gold box" until `0113`) draws a deck as a
    row of swap-ins in a darker panel instead of six slots. An editor's switch per deck,
    never keyed to the label (owner, 2026-10-22).
  - `PvpGuide.under_construction` (`0120`, a teammate's ask, 2026-10-24) puts a banner on the
    reader saying the guide is still being updated. A document field like `style_ranking` (it
    autosaves and a revision restores it; optional on input, so an older revision restores
    it off), and in the admin beside the visibility.
  - `PvpTeamComp`: free text ("2 Front + 1 Pace") and a note.
- **`[[Skill name]]` mentions** may appear in any guide text field. `SkillMentionsMixin`
  (`MENTION_FIELDS` per model) refuses a save whose mention matches no skill a guide
  may show (`Skill.objects.shown()`), ignoring case, with suggestions; the API resolves them
  into `skill_mentions`. The same check refuses a **`((Uma name))`** that names no trainee
  outfit (`find_uma_mentions`, `uma_mention_error`; a teammate's ask, 2026-11-18), and the API
  resolves those into `uma_mentions`. The style ranking is checked too, by the
  site's editor and the admin page alike.
- **There is no proxy model any more.** `PvpGuideSkills` (migration `0086`) gave the
  skills a page of their own; `0088` deleted it once the admin became one page per guide
  with a tab per style (`admin_pvp.py`, `admin.md` "PvP guides"). `0089` keeps the
  "(All)" placeholder uma out of `PvpUmaRecommendation.uma` (`limit_choices_to`).
- **Who may read a guide is `PvpGuide.visibility`** (`0126`, owner 2026-11-02,
  `notes/guide-visibility-plan.md`): `private` (staff only), `supporters` (early access),
  `public`. My team and the Gallery are open to everyone on every event since 2026-12-03.
  The switch that used to open them, `tools_public`, left the model in `0204`, together with the
  rule that kept it on Public guides only, and its column went in `0227`.
  `guide_access.py` is the one place the API decides (`can_read`, `open_to_everyone`); it
  replaced `pvp_gate.py`, a hand-kept copy of the frontend's old rule (the rolling free
  guide, `PVP_OPEN_CM_NUMBER`). `PvpGuide.objects.published()` and
  `PUBLISHED_VISIBILITIES` are "out of draft", what the retired `is_published=True`
  meant. `is_published` left the model in `0185` and its column went in `0202`.
- **`has_guide`, `guide_visibility`, `guide_under_construction`** on
  both race serializers are annotations over the guide
  (`views.pvp_guide.annotate_has_guide`). That is why `PvpGuide` is NOT in
  `public_payload_cache._IRRELEVANT_MODELS` while its seven children are. The last one lets
  the early-access card say a Supporters guide is unfinished; it is the only fact of the
  guide's own content a refused reader is sent.
- **`merge_duplicate_umas` / `_support_cards`** re-point the uma and card FKs here like
  any other; a re-point that would collide with one of the unique constraints is dropped,
  as the command does everywhere.
- **Milestones** (registration, round 2, finals registration, finals) are not on the
  guide or the event: they are per event TYPE, eight hour offsets on
  `CalculationConstants`.
- Replaced `ChampionsMeetingUmaRecommendation` (an admin inline nothing rendered; dropped
  by `0084`).
- **Content:** editors write guides in the admin or in the site's editor (below). The
  sheet loader (`load_sheet_pvp_guides`, "Load from the sheet") that seeded the first ones
  from the community sheet was removed on 2026-12-04; a revision saved by it still says
  "Load from the sheet".

### The site's guide editor: one document, revisions, a version (2026-10-21)

The PvP page's editor (`views/pvp_guide_editor.py`, `api-reference.md` "PvP guide editor")
reads and writes a guide as **one document**, `pvp_guide_document.py`: the eight tables'
content with catalogue ids, validated as a whole (one query per catalogue table, every
`[[mention]]` in one query, uniqueness in sets, `errors()` naming a `path` per problem) and
written as a whole in one transaction (`write()`: leaf rows replaced, a deck kept by id,
`order` from the array position). The tables stay the truth; the admin page edits the same
rows. Two things ride on it:

- **`PvpGuide.version`** (`0103`), bumped by every write through
  `pvp_guide_revisions.record`. The editor sends the version its document started from and a
  save over a newer one is a `409` with the current document, so two editors never silently
  overwrite each other. The version is also in the cached page's key (`pvp_guide_cache.py`), so
  a writer that skips `record()` leaves readers a stale guide for up to 5 minutes. The guide
  row is written with `update()`, never `save()`: `PvpGuide` is not in
  `public_payload_cache._IRRELEVANT_MODELS` (its `visibility` feeds `has_guide`), and a
  `save()` on every autosave would drop the whole payload, the 2026-09-23 shape.
  A new visibility (`pvp_guide_editing.set_visibility`) invalidates by hand; it records a
  `publish` revision when the guide ends up out of draft and `unpublish` when it goes
  back to Private. A save that flips `under_construction` on a guide out of draft
  (`save_document`) invalidates too, on commit; every other save leaves the payload alone.
- **`PvpGuideRevision`** (`models/pvp_guide_revision.py`): one row per save, `document`
  (the same JSON), `author` (SET_NULL; the handle is all the editor shows), `source`
  (`site`, `admin`, `sheet`, `copy`, `track_greens`, `restore`, `publish`, `unpublish`,
  `limit_breaks`), `counts`, `saved_at`; unique `(guide, number)`. Written by EVERY path that
  writes a guide's content (the site, `PvpGuideAdmin.save_related`, the actions, publish,
  `convert_deck_limit_breaks`), so both editors share one history. Site saves by one
  author within ten minutes **coalesce** into one row; the last 40 per guide are
  kept plus every `publish` row (`pvp_guide_revisions.KEEP`). PRIVATE
  (`content_snapshot.PRIVATE_MODELS`) and in `_IRRELEVANT_MODELS`. A restore is a `PUT` of an
  old revision's document.
- **`PvpGuideChangelogEntry`** (`models/pvp_guide_changelog.py`, `0195`): the guide's changelog,
  below.

#### The guide's changelog (2026-12-23)

`pvp_guide_revisions.record` hands every save to `pvp_guide_changelog.note` with the guide as it
was (the last revision's document, before it is overwritten) and as it is. An entry is **one
sitting**: saves less than 1 hour apart, 24 hours at most, whoever makes them. Each save compares
the guide before the sitting (`baseline`) with the guide now, so a change undone leaves no line.
What is compared and how it reads is `pvp_guide_changes.py`.

- **`audience`**: `public` compares one finished guide (not Private, not under construction) with
  another. When a guide stops being finished, its open entry (or a new one) becomes `held` and
  keeps its `baseline`; when it is finished again, that entry is worked out from there, dated now
  and made public. What happens in between is `internal`, which never becomes public. A guide's
  first finished version makes no public entry.
- **`baseline`** is set while an entry is open and emptied when it closes, so a guide stores two at
  most (one held, one open); a unique constraint keeps one open entry per audience.
- **`changes`** holds facts (ids and values), never sentences: they are written for each reader.
  **`edits`** (`{key: {"text", "hidden", "at"}}`, `at` being when), `edited_by` (who last) and
  `is_hidden` (the whole entry deleted) are what an editor did to it, through
  `PATCH /pvp-guides/<id>/changelog/<entry_id>` (`pvp_guide_changelog.edit_entry`, `api-reference.md`). When a sitting is worked out again, a rewording is dropped if its
  line's facts changed, a deletion stays, and an edit whose line is gone goes.
- **A deleted roll-up is stored on the lines under it**, never on its own `many:` key: a reader
  without early access may see too few of them for a roll-up, and would be shown the single
  lines. Its rewording does stay on the `many:` key, so such a reader gets the automatic single lines.
- **It never costs a save**: `note` runs in its own savepoint and a failure is logged.
- **Only `public_entries` goes out with a guide**, in the cached body. Held and internal entries
  are never in it. A change to an entry outside a save must take the guide row's lock first (an
  autosave rewrites the same columns), call `pvp_guide_cache.invalidate()` once committed, and must
  not raise the guide's version, or the open editor's next autosave is refused. So it leaves no
  `PvpGuideRevision` either. A held entry that is let go is shown, even if an editor had deleted it.
- PRIVATE (`content_snapshot.PRIVATE_MODELS`: it names an editor) and in `_IRRELEVANT_MODELS`
  (written on every autosave). No admin page.

**Who may edit** is `pvp_guide_editing.can_edit`: an active STAFF account, nobody else
(owner, 2026-10-21; the content-editor permission alone does not count). `GET /account`
sends it as `guide_editor`. Never a column of its own. Players' own guides are a
separate gallery feature (`PvpCommunityGuide`, under the gallery below) with its own table,
not a second branch of this function.

### `PvpTeam`: a player's own team for one event

`models/pvp_team.py`, all PRIVATE (`content_snapshot.PRIVATE_MODELS`, and on
`public_payload_cache._IRRELEVANT_MODELS` so a team save never drops `/calculator-data`).
The team builder on the PvP page saves here for a signed-in player; a guest keeps the same
shape on the device (frontend `services/guestPvpTeamStore.ts`).

- **`PvpTeam`**: `user` (CASCADE), the same nullable `champions_meeting` /
  `league_of_heroes` pair as `PvpGuide` under `exactly_one_pvp_team_event`, a private
  `name` (blank: the client numbers it), `is_focus` (the R2b drawer's pin, at most one per
  account by the partial `one_focus_pvp_team_per_user`, the `Plan.is_active` idiom) and
  `notes`, a JSON list of `{text, color}` (at most 10, 1,000 characters or 2,000 for supporters,
  four colours; validated by `views/pvp_team.py` `NoteSerializer` and `pvp_teams._check_notes`). A JSON column rather than a table
  because notes are only ever read and written whole, with the team.
- **`PvpTeamMember`**: `position` 0..2, `uma`, `style` (a `PvpStyle`, never `everyone`),
  `is_debuffer` (`0174`, default false: the team's debuffer, a flag beside the style and
  never a fifth style; her deck is optional when posting, and Rankings leave it out of the
  card counts; `notes/debuffer-position-plan.md`), `trained_uma` (the linked veteran,
  nullable; see `TrainedUma`). Unique per team on position and on uma.
- **`PvpTeamCard`**: `slot` 1..6 (slot 6 is the borrowed card by convention), `support_card`.
  Unique per member on slot. The same card twice is refused in code (`pvp_teams.check_deck`),
  the borrow slot included (the game refuses a borrowed copy of a card already in the deck);
  only a placeholder card may repeat (`0121` dropped the constraint).
- **`PvpTeamParent`** (`0207`; `notes/pvp-parents-plan.md`): a member's planned parents and
  grandparents. `position` 1 and 2 are the parents, 11 and 12 parent 1's own two, 21 and 22
  parent 2's; `uma`; `trained_uma`, a nullable `SET_NULL` LINK to the player's veteran; and
  `sparks`, the ids typed for one who isn't (`TeamTrialsPlannedParent`'s shape). Unique per
  member on position. The rules are `parents.check_families`, shared with Team Trials plans:
  the same ones one level down, and nobody under a veteran from the game, whose file names her
  parents. **A save whose member has no `parents` key keeps that uma's parents**
  (`pvp_teams._kept_parents`: every save recreates the members, and a tab older than the field
  autosaves without it). Parents are no part of the lineup CM Runs tickets follow
  (`_lineup_entry`), and stay saved while the member has a linked veteran.
- **Two outfits of one character** (`game_id // 100`) may not share a team. That rule spans
  rows, so `pvp_teams.py` checks it on every save, not only on posting: a draft can be
  incomplete but never unpostable.
- **`PVP_TEAM_CAP_PER_EVENT` = 5**, for everyone, checked on creation only, like the number of plans.
- Every team id goes through `pvp_teams.get_owned_team()`; somebody else's is a 404.
- `DELETE /account` cascades; `purge_user_pii` leaves teams alone, the names and notes
  typed on them included.
- A team's `gallery_posts` are the gallery posts copied from it (at most one). The post is a
  frozen copy, so editing or deleting the team never changes it.

### `PvpRun`: a player's logged CM / LoH results

`models/pvp_run.py`, all PRIVATE and in `_IRRELEVANT_MODELS`, like `PvpTeam`. Written by the
PvP page's CM Runs view through `/pvp-runs`; account only (no guest copy). Design and the
plan for linking veterans: `notes/pvp-planner-plan.md` ("R3 CM Runs").

- **`PvpRun`**: one ticket of one day (`stage` `day`, `day`, `ticket`) or the final
  (`stage` `final`, both NULL, plus `finals_group` `A` / `B` and `placement` 1..3, or on a LoH 1..1,000,000 since every
  player is ranked: a `PositiveIntegerField`, `0147`), for one
  event through the `PvpTeam` FK pair and XOR (`exactly_one_pvp_run_event`). The shape is
  `pvp_run_stage_shape`; it spells out `isnull=False` because a CHECK passes on NULL.
  `finals_league` (`graded` / `open`, `0196`) is the league the final was run in, a Champions
  Meeting only: the Finals title depends on league, group and place together. Blank = the
  player hasn't said, and every final from before `0196` is blank (nothing was guessed). A
  day's ticket can't have one (`pvp_run_league_final_only`, a constraint of its own so the
  live table never went without the shape rule); a LoH's is refused by `pvp_runs.py`. A `PUT`
  that leaves the key out keeps it, so a tab on an older build can't blank it.
  `round_two_group` (`A` / `B`, blank = not said) and `missed_finals` ("did not qualify") sit
  beside it (`0208`) under the same rule: three answers about the whole event, kept on the final's
  row, because a ticket's carats need the league and the group long before the Finals. So the
  league and the Round 2 group **don't count as logged** (a final holding only those still
  follows its team: `pvp_teams.unraced_runs` and `pvp_runs._write_slot`, one rule in two
  places), a missed Finals does, and clearing the final empties the row down to the three
  instead of deleting it (`pvp_runs._clear_slot`). A missed Finals has no race, group or
  placement.
  One row per slot is a PAIR of partial unique constraints per rule (one per event FK),
  since NULLs never collide. `note` (120). `skipped` (a day's ticket only, also in
  `pvp_run_stage_shape`; `0118`): the player's word that the races the ticket does not list
  were never run, so no races = an unused ticket and some = stopped after those. Only the
  player sets it, never the clock ("not logged" on a past day may be slow typing), and a
  `PUT` without it takes it back. Win rates are unchanged by it: an unlisted race was never
  in a denominator. `team` (nullable FK to `PvpTeam`, `SET_NULL`; `0141`, backfilled by
  `0142` on exact unique matches): the team an UNRACED ticket follows. A team save rewrites
  the runners of its unraced followers (`pvp_teams.sync_followers`); a veteran picked on an
  unraced follower goes back to the team; any other lineup change drops the link. A raced
  ticket keeps its lineup, because `PvpRunRace.winner` is a spot
  (`notes/runs-follow-team-plan.md`).
- **`PvpRunRunner`**: `position` 0..2, `uma`, `style` (never `everyone`), `is_debuffer`
  (`0174`, copied from the team with the style and part of the compared lineup), unique per
  run on position and uma. A **copy** of the lineup, rewritten from its team only while the ticket
  is unraced (`PvpRun.team` above): editing or deleting a team must not rewrite results,
  and results belong to the account and the event. `trained_uma` (nullable, SET_NULL) is a LINK to the veteran
  that ran, the same column `PvpTeamMember` has (stats live only on the veteran).
- **`PvpRunRace`**: `race` 1..5 and `winner`, the spot of the player's uma that won, NULL
  for a loss. **No row = not raced yet**, which a win rate leaves out of its denominator.
  **9 (`PVP_WINNER_NOT_SAID`, `0246`) = one of theirs won and they didn't say which**, on a
  Champions Meeting's day ticket only. A `winner` value and not a flag, so "empty means a loss"
  holds and whatever only asks "won or lost" needs no change. Whatever compares umas and can't
  show the unnamed wins beside them (Rankings, a post's win rates) leaves the whole ticket out
  (`notes/runs-without-winners-plan.md`).
- **`PvpRunRacePlace`** (`0146`, notes/cm-runs-plan-2.md; LoH `0148`, notes/loh-places-plan.md):
  where one of the player's umas finished a race, 1st to 9th in a CM and 1st to 12th in a LoH
  (`PVP_RACE_RUNNERS`; the CHECK holds the largest, `pvp_runs._check_places` each kind's own; a
  LoH's points are the client's, from the places, never stored), one row per runner per race, unique
  on (race, position) and (race, place); `loss_reason` holds the game's code from a replay
  (`PvpLossReason`), filled only by the CM Runs replay import ("Fill from replays",
  `utils/replayTickets.ts`) and blank otherwise. Optional detail: `winner` stays the one
  fact win rates read. `PvpRunRace.lost_to_uma` / `lost_to_style` name the uma that won a
  loss (`pvp_run_lost_to_only_on_loss`), the style again only from a replay; never another
  player's name, account or build.
- **Two things can leave these tables**, each when the player asks: a Champions Meeting Finals
  win, and the posted team's win rates there, copied onto their own gallery post
  (`gallery_wins.py`, "The gallery" below). Every save or clear of a Champions Meeting's runs ends in
  one `gallery_wins.sync`, called by `pvp_runs.write_run`, `clear_run` and `write_slots` inside
  their transaction, so the copy follows a correction. Once per request, not per slot: a bulk
  write would count the same runs up to 17 times. Not a signal: a save recreates the runners and
  races, and a signal would read half of one.
- Day and ticket limits per kind are constants (`PVP_RUN_DAYS`, `PVP_RUN_TICKETS`), checked
  in `pvp_runs.py`, not the database. The lineup obeys the team rules through
  `pvp_teams.check_lineup`.
- `DELETE /account` cascades; `purge_user_pii` leaves runs alone, any typed note
  included.

### `TrainedUma`: a player's veterans

`models/trained_uma.py`, PRIVATE and in `_IRRELEVANT_MODELS`. The Collection page writes it
through `/trained-umas`; account only. Design: `notes/pvp-planner-plan.md` (R2, "Veterans
for CM Runs").

- **`TrainedUma`**: `user` (CASCADE), `uma` (one outfit), `label` (40), the five stats
  (0..2000), ten nullable aptitudes `apt_<key>` (1..8 = G..S, the catalogue's keys),
  `rank_score` (an import's, or typed by hand), `rank_grade` (the game's grade number for it,
  from an import only; promoted out of `game_data["rank"]` by `0117`, which also fills
  existing rows), `source` `import` | `manual` | `lookup` (`0190`), `import_key` (the game's
  `trained_chara_id`, set exactly for an import: `trained_uma_source_matches_key`; unique per
  account among the rows not flagged `missing_from_import`, `one_trained_uma_per_import_key`, `0189`),
  `imported_at`, `missing_from_import`, `game_data` (the whole raw game object, NULL for a
  hand entry, deferred by every list), `memo` (the player's own game note, shown only to
  them), `note` (`0187`, up to 1,000 characters, 2,000 for supporters since `0234`: the SITE's note, typed in Team Trials or the
  Collection, never written by an import, so a re-import keeps it like the label;
  `db_default=""`), `is_borrowed` (another player's veteran, a rental) and `trained_at` (the game's
  `create_time`, UTC; NULL for a hand entry). Ordered by `Coalesce(trained_at, created_at)`
  descending: one import saves every row at the same instant, so `created_at` alone would
  not order them.
- **`running_style`** (1..4: Front Runner, Pace Chaser, Late Surger, End Closer; NULL for a
  hand entry) is the strategy she was trained on, promoted out of `game_data` for the Team
  Trials planner (`0171` the column, `0172` the fill-blanks migration, kept apart). An import
  sets it (`trained_umas.trained_style`).
- **All of it is kept, minus other people** (owner, 2026-10-26). `game_data` keeps sparks,
  parents, the training deck, career races, titles, the player's OWN game account id and
  memo; features promote a field to a column when they need to query it. Other players'
  account ids (a borrowed veteran's owner, a borrowed parent's owner) and any trainer name
  are stripped in the browser and again by `trained_umas.strip_other_players`.
- **`TrainedUmaSkill`**: `skill` and `level` (1..10), unique per veteran.
- **A fact about the person, never a choice.** Teams (`PvpTeamMember.trained_uma`) and logged
  runs (`PvpRunRunner.trained_uma`) LINK one, nullable SET_NULL, and never copy the numbers:
  a game veteran is frozen once trained. `trained_umas.check_links` refuses a link to
  somebody else's veteran or to another outfit on every team and run save. A gallery
  snapshot never carries it (`gallery.snapshot_from_team` lists its fields). The one thing a post
  may copy from a veteran is her parents' outfits and sparks, or her own as somebody's parent, when
  the player ticks "Show parents" (`gallery_parents.py`).
- **The import** (`trained_umas.import_veterans`) updates in place, keeps labels and hand
  entries, and deletes a veteran gone from the file UNLESS a logged run links it (then
  `missing_from_import`). The same veteran means the same `import_key`, outfit AND `trained_at`
  (an unknown `trained_at` counts as agreeing; `trained_umas._pick_held`). One transaction. **No cap
  on how many veterans an account keeps** (owner, 2026-10-26). The game file is parsed in the
  browser and the request is gzipped (`views/trained_uma.GzipJSONParser`, 24 MB unpacked at most).
- **One game account at a time** (`game_account.py`). `import_key` is unique only inside one
  game account, so another account's file is refused (409 `different_account`) unless the
  request says `replace_account: true`. The account the site knows is the player's own
  `viewer_id` in the `game_data` of an imported veteran that is not flagged, or an owned
  support card's when there is no such veteran (the uma file carries no id). No id known, or none in the import: no refusal. The ids are only compared, never in a
  refusal or a log. After a replacement, a veteran kept for a logged run can share her number with a new
  one: **a lookup by `import_key` takes the unflagged row** (`team_trials_matches._links`), and
  importing the first account again finds the kept one and unflags her.
- **A looked-up veteran** (`source` `lookup`, `trained_umas.add_lookup`,
  `notes/partner-lookup-plan.md`) was found by her Partner ID and may be anybody's. Her numbers
  are the game's and locked (`TrainedUma.from_game`, asked in place of `source == "import"`), but
  she is no part of the player's file, so no import removes or flags her. Whose she is is never
  stored (`strip_owner`; `is_borrowed` stays false), and she has no `import_key`: the game's id is
  unique only inside one game account.
- **"The same veteran"** (`trained_umas._identity`) is the same uma, `trained_chara_id`,
  `create_time` to the second and five stats; a missing part never matches. An import that has a
  looked-up veteran turns her row into the import row in place, so her label, note and every link
  stay. If an import row already holds her key (an old import with no `game_data` can't be
  matched), both rows stay. A stored Team Trials match never links her: it names the game's id
  alone.
- `DELETE /account` cascades; `purge_user_pii` leaves veterans as they are, including the
  label, `memo`, `note` and the player's own game account id in `game_data`.

### `TeamTrialsLineup` / `TeamTrialsSlot`: a player's Team Trials lineups

The Team Trials planner's saved state (`models/team_trials.py`, `0170`;
`notes/team-trials-plan.md` in the notes repo).

- **Two lineups an account, told apart by `kind`**: `current` (the team fielded today) and
  `goal` (the team being built toward), unique `(user, kind)`. One table and one save; only
  the analytics treat them differently ("who is running what" reads `current` alone).
- **A slot is a race, a position, an uma, a strategy and maybe a veteran.** `race` is
  sprint / mile / medium / long / dirt; `position` 1..3, and **1 is the Ace**; `style` is
  front / pace / late / end (its own choices: `PvpStyle` also holds runaway and everyone).
  `trained_uma` is a LINK to the player's veteran, nullable `SET_NULL`, the way
  `PvpTeamMember` links one: no stats are copied. **A slot with no veteran is a plan**, an
  uma the player means to train, which is why a deleted veteran leaves the slot standing.
- **`target_score` and `target_distance` / `target_surface` / `target_style`** (the 1..8
  aptitude scale) say what a slot aims for. Read on a plan, and on the GOAL lineup for a slot
  with a veteran ("the same uma, stronger"). The current lineup never reads them on a slot
  with a veteran, so `save_lineup` clears them there.
- **`retrain`** (`0180`, `default=False` and `db_default=False`, so the old app's inserts while
  `migrate` runs get `false`) says "the same uma, stronger" outright; before it, a target on a
  goal veteran implied it. `0181` set it on every goal slot with a veteran and a target score,
  in one `UPDATE`. It means something only on the goal lineup with a veteran: `save_lineup`
  saves it `false` anywhere else, and a reader treats it without a veteran (a deleted one) as a
  plan. Not a CHECK, since `kind` is on the lineup and the veteran FK is `SET_NULL`. A save
  with no `retrain` key (an old tab) reads it from the target score, the fill's rule, never
  from the stored flag (`team_trials_lineups._retrain`; `notes/team-trials-plan-2.md` PR 5.1).
- **A lineup is saved whole** (`team_trials_lineups.save_lineup`): delete every slot, create
  the ones sent, one transaction, no slot ids on the wire; position is the order in each
  race's list. It refuses what the game refuses: one veteran in two places (also a partial
  unique constraint), **one character twice whatever the outfit** (`pvp_teams.check_lineup`,
  reused), a veteran that is not the player's own or not of the slot's outfit
  (`trained_umas.check_links`, reused). An incomplete lineup is fine.
- **`planned_runner`** (`0182`, nullable `SET_NULL`) points a slot at a plan on the account's
  bench (`TeamTrialsPlannedRunner`, below), which then owns her style and target: a partial
  unique `(lineup, planned_runner)` keeps one plan to one place in a lineup, and a CHECK keeps
  a linked slot's `target_score` NULL. A plain veteran holds no plan (`save_lineup` drops it);
  a stronger one and a slot with no veteran may. A save with no `planned_runner` key (an old
  tab) keeps the plan the old slot held in the same race, the same veteran or the same uma,
  read inside the save's lock before the delete (`team_trials_lineups._plans`); a goal veteran
  that keeps one stays stronger, whatever target the tab sends.
- **Open to every account** since the page opened (early access first before).
  `views/team_trials.EARLY_ACCESS_ONLY` is the switch, off: on, it answers 403 to an
  account without early access. A guest's lineup lives on their device and reaches the server
  only when they sign in, into a lineup the account has empty.
- Private (`PRIVATE_MODELS`, `_IRRELEVANT_MODELS`: the page auto-saves), no admin entry.
  Its free text (`label`, `memo`, `note`) is served only to the owner's own routes, and
  `purge_user_pii` handles none of it; `DELETE /account` cascades.

### `TeamTrialsPlannedRunner` / `TeamTrialsPlannedCard` / `TeamTrialsPlannedParent`: planned runners

The umas a player plans for each race, with a deck and two parents
(`models/team_trials_planned_runner.py`, `0182`; `notes/team-trials-plan-2.md` PR 5.2). Their
own rows, not slot columns, because `save_lineup` recreates every slot on each autosave.

- **One list per account and race**, shared by both lineups; a slot points at a plan
  (`TeamTrialsSlot.planned_runner`). `key` is a UUID the page makes, unique `(user, key)`;
  ordered `(user, race, order, id)` with no unique on `order` (a reorder would fight it).
- **The plan owns what it and a slot both carry**: `uma` and `race`, fixed at creation;
  `style`, copied onto every slot holding her when it changes (`team_trials_plans.save_plan`,
  one transaction); `target_score` (nullable, at most `TEAM_TRIALS_TARGET_SCORE_MAX`).
- **`note`** (`0187`, up to 1,000 characters, `db_default=""`): the player's own text about a
  PLANNED uma (a veteran's is `TrainedUma.note`). A save that leaves the key out keeps it
  (`team_trials_plans._replace`), so a page older than the field never wipes it.
- **The bench** may hold the same uma twice in a race (one character once is the fifteen
  slots' rule only), up to `TEAM_TRIALS_PLANS_PER_RACE` (30). Deleting a plan a slot holds is
  refused by the route; the FK stays `SET_NULL` so erasing an account never trips on it.
- **`TeamTrialsPlannedCard`**: `slot` 1..6 (6 borrowed) and `support_card`, unique
  `(planned_runner, slot)`, named like `PvpTeamCard`'s so `pvp_teams.check_deck` takes it.
- **`TeamTrialsPlannedParent`**: `position` 1..2, `uma`, and `trained_uma`, a nullable
  `SET_NULL` LINK to the player's veteran (never a copy of her sparks); unique
  `(planned_runner, position)`. Never the runner's own character, and never one
  character twice (by `Uma.character_id`).
  `sparks` (`0183`, JSON list, `default=list`, `db_default=[]`) is a BORROWED parent's own
  sparks as the player typed them: `Spark` ids, so each carries its kind and stars. Empty on a
  linked veteran (the save refuses both). `parents.sparks_refusal` has the rules:
  each spark once, at most one blue, one pink and one green (her own unique's), up to
  `TEAM_TRIALS_TYPED_SPARKS_MAX` (30).
- Every write locks the account row, as `save_lineup` does. Private (`PRIVATE_MODELS`,
  `_IRRELEVANT_MODELS`), no admin page; its only free text is `note`, served only to the
  owner, and `purge_user_pii` and `gallery.erase_users` need nothing; `DELETE /account` cascades. The analytics read slots
  only, so a plan on the bench is counted nowhere.

### `TeamTrialsWeek`: the Team Trials weekly log

One row per account and week (`models/team_trials.py`, `0173`): the week's best match,
because only a week's best counts toward the class.

- **`week_start` is the Monday (UTC) whose 15:00 reset opens the week**, unique with `user`.
  `team_trials_weeks.week_start()` is the only place a moment becomes a week; its docstring
  has the worked examples.
- `class_name` is the class as text ("Class 6"), so a row still reads right after the player
  moves class. `best_score`, `races_won` (0..5, nullable), `matches` (logged that week, the
  best one included), `top_uma` (`SET_NULL`) and `top_score` (the best match's highest
  scorer), and `ended`: `up` / `stayed` / `down`, blank while the week runs. `note` (`0187`,
  up to 1,000 characters, `db_default=""`) is the player's own text about the week.
- It hangs off the account, not a lineup: it records what happened, and a lineup is a plan.
- A save replaces the row (`save_week`), bar a `note` it leaves out, which stays; the page
  decides which of two matches is the better one before it sends. Same early-access gate as
  the lineups.
- Private (`PRIVATE_MODELS`, `_IRRELEVANT_MODELS`), no admin entry; its only free text is
  `note`, served only to the owner; `DELETE /account` cascades.
- Stored matches add to it (`team_trials_weeks.tally`, the page's `addMatch` on the server);
  they never rebuild it, and never touch its `note`. See `TeamTrialsMatch` below.

### `TeamTrialsMatch` / `TeamTrialsMatchRunner`: stored Team Trials matches

One row per match an account read from an umadump file, with its runners (`models/team_trials.py`,
`0178`; `notes/team-trials-plan-2.md` PR 7): the page works out a runner's figures over many
matches from them (average, median, best).

- **`played_at` is the address**, unique with `user`: reading a file again updates the row.
  `score` is the game's total with Victory; `victory`, `races_won`, `won_races` (race keys),
  `support` (hundredths of a percent) and `class_name` as text.
- **A runner's statistics key is `import_key`**, the game's id for the veteran, not
  `trained_uma`: a re-import can delete a veteran and bring her back as a new row. `card` is
  the outfit's game id; `uma` and `trained_uma` are links the server sets from them, both
  `SET_NULL`, so a record outlives the site's rows. `score` as the game shows it, `base`
  before bonuses, `place` 1..12. `skills` / `fired` (JSON, the game's skill ids) are kept
  because a file's replay ages out; `GET /team-trials/matches/skills` counts how often each
  skill fired from them (`team_trials_matches.skill_tally`).
- **A record, not a tally**: a new match counts into its `TeamTrialsWeek` once when the server
  first sees it (`team_trials_matches.save_matches`), and typed matches leave no row here, so
  the weekly log is never rebuilt from these. Removing a match leaves its week alone.
- **Newest 1,000 an account** (`team_trials_matches.MATCHES_KEPT`, owner 2026-12-24): a save past
  that deletes the oldest, and their weeks keep the counts. The page reads the newest 500.
- Private (`PRIVATE_MODELS`, `_IRRELEVANT_MODELS`), no admin entry, no personal text;
  `DELETE /account` cascades. `purge_user_pii` keeps them, as it keeps plans and lineups.

### `Spark`: what a veteran's spark ids mean

`models/spark.py`, CONTENT and in `_IRRELEVANT_MODELS`, no admin page. A veteran's
`game_data` lists her sparks (the game's "factors") and each parent's and grandparent's as
bare ids; `GET /trained-umas/<id>` names them from this table (`trained_umas.spark_names`,
one query; an upgraded spark both before and after), and so does its batch, `GET /trained-umas/details` (one query for every veteran
asked for, `trained_umas.name_sparks`). `GET /trained-umas/sparks` names, in one query too, what all of a player's
veterans and their parents hold now (`trained_umas.sparks_held`). The primary key is the game's `factor_id`; `kind` is `stat`, `aptitude`,
`unique`, `skill`, `race`, `scenario` or `carnival` (the game's `factor_type` 1..7), `stars`
is 1..3 (the game's `rarity`; the export's own `level` is 0 on every spark) and `name` is
global's English. Filled by `import_game_data` from `sparks.json` on every deploy, created
when missing, never deleted. Checked 2026-10-27 against the owner's export: all 256 veterans
carry exactly one stat, one aptitude and one unique spark, and every id in it and in each
lineage is in the table. Design: `notes/collection-redesign-plan.md`. `GET /team-trials/sparks`
serves the whole table for typing a borrowed parent's sparks (`TeamTrialsPlannedParent.sparks`).
**An upgraded spark keeps its old id in her list**: the Agnes Tachyon event writes the new one in
`game_data["factor_extend_array"]`, by position (1 is her, 10 and 20 her parents). Read sparks through
`trained_umas.sparks_of` with `spark_upgrades`, never `factor_info_array` on its own.

### `GameGacha`: the game's own list of banners

`models/game_gacha.py`, CONTENT and in `_IRRELEVANT_MODELS` (its own route, `GET /game-gachas`). One
row per banner Global has run, keyed by the GAME's id: the normal ones, the paid ones each player can
pull once (`paid_once`) and the guaranteed ticket scouts (`ticket`); a type the game adds later is
`other` until it has a name. The last three have no site banner and shouldn't: a `BannerUma` or
`BannerSupport` is a thing to plan. A player's pull history hangs off this table, so nothing deletes a
row, and both links are `SET_NULL`.

- **Filled by `import_game_data`** from `gachas.json` (`gacha_import.py`): `GAME_COLUMNS` are
  overwritten on every deploy, a missing row is created, and `banner_uma` / `banner_support` are
  filled only while both are blank, so an editor's link stays.
- **The match**, for a normal banner: the site banner of its kind that starts on the same UTC day and
  holds every card the game rates up, else the only one of its kind that day (reported). On 2026-12-26
  that placed all 151 past site banners, 149 by their cards. `30130` and `30131` (July 13 to 16, 2025)
  have no site banner. A linked banner that lacks a card the game rates up is reported on every run.
- `starts_at` is blank where the game's date is before launch, `ends_at` where it is 2050. `featured`
  is game ids, and empty when the banner marks its whole ★3 pool.
- An editor can add a banner by hand before a release's game file knows it; the import takes it over
  by its id. On a row that exists only the two links can be edited.

### `HintBookStock`: the hint books no event pays

`models/hint_book_stock.py`, CONTENT. In the four hint books, two shapes of row. A table
because the amounts change on a date.

- A **step**, in force until the same source's next one: what a monthly shop sells (`shop` is the Friend
  Point one, `shop_rainbow`, `shop_gold`, `shop_silver`, `shop_club`), what a finished Training Pass gives
  everyone (`pass_free`) and what buying it adds (`pass_paid`), and a week's transfer requests
  (`transfers`).
- A **one-off**, given once on its date, with the game's id in `game_id` (0 on a step):
  `shop_club_once` (that shop's first lot), `transfer_event`, `monies_shop`, `outing`, `daily_race`.

Rules:

- **Filled by `import_game_data`** (`hint_book_import.py`) from `hint_book_stock.json` in both
  snapshot folders, and a MIRROR of them: rows are created, dated and removed. The admin page is
  read-only. A file that isn't there says nothing: its dates stay and nothing is removed.
- **A row is its source, `game_id` and four amounts** (unique), which is how Global's file finds JP's row:
  `jp_start_at` from one, `global_start_at` from the other. The game going back to old amounts can't
  be held; the import reports it and keeps the first date.
- **Dates** (`hint_book_stock.stock_payload`, sent as `hint_book_stock_data`): Global's own, else
  predicted from JP's like an event with dates of its own (banner anchor, schedule offsets). A
  predicted step JP had before one Global confirmed is left out. The paid pass's first step goes out
  with `start: null` while it is only predicted: a payout can't precede `training_pass_start_date`,
  so a second estimate of the same launch would only disagree with it.
- **An Uma Outing is a `StoryEvent` too** (kind `special`, the campaign's id), where its carats are. The
  payload dates its books by that event, and drops them once the event carries books itself.
- **Transfers are stored as a week's total.** The file has what each request gives once and its
  `limited_type`; `hint_book_import.TRANSFER_TIMES` says how often that is: once for type 1, twice for type 2 (confirmed by a player, 2026-12-27).
- What one uma takes is four constants, `hint_books_per_uma` and its siblings (60 / 30 / 48 / 24).

### `PullRecord`: what a player pulled on a banner

`models/pull_record.py`, rules in `pull_records.py`, routes in `views/pull_record.py`. PRIVATE and in
`_IRRELEVANT_MODELS`; no admin page. A fact about the person, so nothing of it is on `Plan`, and
`UserPlannedBanner.pulls_already_made` is never added to it or read from it.

- **One row per user and target**: a `GameGacha` or a selector (`AnniversaryEventProduct`), exactly one
  (`pull_record_exactly_one_target`). A selector's record has no pulls.
- Four counts (`full_price_pulls`, `daily_pulls`, `free_pulls`, `ticket_pulls`, each to 9,999). The
  page works out the total, and a typed record's carats from the banner's own prices; a file's are the
  sum of what its draws cost.
- `cards` is `[{card, pulled, exchanged}]`, up to 60, the ★3 umas and SSR cards (★2 and SR too on a
  ticket scout). **`card` is the GAME's id**, not the site's: a merge of duplicate rows re-points foreign
  keys and can't see a number inside JSON. A new card must be on the site and of the target's kind; one
  already in the record is always accepted.
- **Both targets are `PROTECT`**: an editor can't delete a selector, or its campaign, that somebody has a
  record on (the admin and Admin mode say so). Removing or merging a site banner only blanks
  `GameGacha`'s link.
- **`source` is `hand` or `file`, and the two never add up.** A `file` record came from umadump's gacha
  history (`POST /pull-records/import`): its `draws` (`[time, count, kind, carats, [cards]]`, up to 2,000,
  `pull_draws.py`) are kept, and its counts and pulled copies are what they come to. An import only adds.
  A draw is the same one when banner, second and number of cards agree, so a file read twice, or an older
  one, changes nothing. An import leaves a `hand` record alone unless the player chose the file's.
  - Typing over a `file` record makes it `hand`; its draws stay. Changing only `exchanged` doesn't, and
    `exchanged` survives every import: no file has it.
  - Read `pull_records.source_of(record)`, never the column: a server on the release before could type over
    a `file` record and leave the column as it was. Both columns have a database default for its new rows.
  - Known limit: when umadump later moves a draw's time (its own clock repair), it counts twice. Removing
    the record and importing again fixes it.
- Deleted with the account. Design: `notes/pull-history-plan.md`.

### `OwnedUma` / `OwnedSupportCard`: what a player owns

`models/roster.py`, PRIVATE and in `_IRRELEVANT_MODELS`. The Collection's Umas and Support
cards tabs write them through `/roster`; account only. Not veterans: owning an outfit is
not having trained her.

- **`OwnedUma`**: `uma` (one per account), `stars` and `talent_level` (1..5, nullable).
  **`OwnedSupportCard`**: `support_card` (one per account), `limit_break` (0..4),
  `spare_copies` (the game's `stock`). Both: `source` `manual` | `import` (`RosterSource`, its own
  two choices: a veteran's third, `lookup`, can't reach the roster), `game_data` (the
  game's whole object for an import), `obtained_at` (the game's `create_time`).
- **The file is the truth** (owner, 2026-10-26): each list an import sends replaces that
  table, hand edits included, and removes what the file lacks; a list not sent is untouched
  (`roster.import_roster`). `DELETE /roster/<list>` starts one list over.
- `DELETE /account` cascades.

### The gallery: `GalleryPost` and what hangs off it

`models/gallery.py`, all PRIVATE (`content_snapshot.PRIVATE_MODELS`) and on
`public_payload_cache._IRRELEVANT_MODELS`, so a vote or a comment never rebuilds
`/calculator-data`. The rules live in `gallery.py` (posting, votes, views, copies, comments,
reports, erasure), `gallery_wins.py` (a Finals win and win rates on a team post), `gallery_ranking.py` (Hot / Top / New), `gallery_filters.py` (a feed's
filters and the choices they offer), `gallery_moderation.py` (text
filters, auto-hide, the moderator's decisions, the Discord alert) and `public_identity.py`
(the one place a person is shown beside public content).

**One generic parent, three kinds.** A post is a PvP team (`pvp_team`), a pull plan (`plan`,
Community plans, `0144`) or a player's own PvP guide (`pvp_guide`, below). Players
see the plans page as the **Pull Plan Library** (renamed 2026-11-24,
`notes/pull-plan-database-plan-2.md`); the code, these docs and `/app/plans` keep "Community
plans" as the internal name. Votes, comments and reports point at `GalleryPost` by a real FK,
and the kind-specific columns are tied to their kind by check constraints on SCALAR columns
only: `gallery_post_event_matches_kind` (the `PvpTeam` XOR idiom: a team has one event, a
plan none) and `gallery_post_plan_matches_kind` (the plan columns are blank on a team). A
`GenericForeignKey` would lose FK integrity and cascades; tables per gallery would write this
twice. Code that reads a post's content asks its kind by name first (`post.is_team`,
`is_plan`, `is_guide`), never "not a plan"; code that works on any post (votes, comments,
reports, moderation, erasure) never needs to.

**The third kind: a player's own PvP guide** (`pvp_guide`, migration `0151`, 2026-11-28,
`notes/community-guides-plan.md`). It has an event like a team (the event constraint now
reads "a team or a guide has one event, a plan none"), so every read of an event's TEAMS
goes through `gallery.visible_teams()` (the PvP Gallery's feed, Rankings), and one post per
person per event is a TEAM rule only (`one_gallery_post_per_author_cm` / `_loh` carry
`kind = pvp_team`). Its columns: `guide_snapshot` (JSON, the guide's content as posted) and
`source_guide` (the working copy, SET_NULL, never serialized; `one_gallery_post_per_source_guide`
makes posting again an update; `gallery_post_guide_matches_kind`). `caption` is the guide's
title; `strategy` stays blank. Every route to a post asks ONE gate, `gallery_access.can_open`
(teams anyone's, plans `plan_gallery.can_use` and guides `guide_gallery.can_use`, both open
to everyone today, since 2026-11-30 and 2026-12-01; an author always their own).

- **`PvpCommunityGuide`** (PRIVATE, `_IRRELEVANT_MODELS`, not in the admin): the working
  copy a writer's editor autosaves. `author` (CASCADE), the CM / LoH pair (exactly one,
  `exactly_one_community_guide_event`), `title` (140), `document` (JSON: the CONTENT keys of
  the site editor's document, `community_guide_document.CONTENT_KEYS`; never editor notes or
  the banner), `version` (the save's concurrency token), timestamps. Up to
  `guide_gallery.COMMUNITY_GUIDE_CAP` = 5 per person per event, a count taken under a lock on
  the person's row, not a constraint. Kept as JSON rather than in the site's guide tables on
  purpose: those are CONTENT (`pull_prod_content` copies them) and Rankings, previews and the
  Timeline read them, so a player's guide in them would need a filter everywhere. A saved
  document is checked as a site guide is (`pvp_guide_document.DocumentInput` and `errors()`)
  plus `guide_gallery.cap_errors`; posting runs every word through the gallery's filters.
- **Drawn by the site guide's own serializer.** A posted guide is sent in the reader's shape by
  `views/pvp_guide.serialize_guide`, fed an in-memory stand-in (`guide_gallery._standin`), so
  skill versions, owners, JP-only tags, readable text, sources and the UmaTL flag come out
  exactly as on the site's guide. A row whose uma, skill or card left the catalogue drops out.

- **`GalleryPost`**: `public_id` (8 characters, the permanent link `/post/<public_id>`, kept
  through re-posts), `author` (CASCADE), `kind`, `caption` (140, the line on the feed's row;
  the team's name is never shown), `strategy` (2,000, the longer text only the open post
  shows; not "notes", which is a `PvpTeam`'s PRIVATE notes and forbidden in any gallery
  payload), `published_at`, `content_updated_at` (moves on a re-post that changes the team,
  not on one that only changes the words; it drives the "Edited" mark, while Hot and New
  both read `published_at`), `is_hidden` / `hidden_reason` (`reports` or `moderator`) /
  `hidden_at` (`gallery_post_hidden_has_reason`), `view_count` and `copy_count`
  (bumped with `F() + 1`). PvP columns: the `champions_meeting` /
  `league_of_heroes` pair, `team_snapshot` (JSON, the same member shape as a team; `is_debuffer` only when true; `parents` only when shown, each `{position, uma, sparks}`), the
  `preview_version` hash (umas and styles; part of the preview image URL) and `source_team`
  (SET_NULL, never serialized). **One post per person per event** in the database
  (`one_gallery_post_per_author_cm` / `_loh`). **A Finals win** (`0193`, `gallery_wins.py`,
  `notes/gallery-winner-plan.md`): `winning_uma` (SET_NULL; empty = none shown) and
  `winning_group` (`A`, `B` or blank), the post's own copy of what its player logged in CM Runs,
  never read live. It counts only when one of their umas won the Finals race and the placement
  isn't 2nd or 3rd, and only for the same umas in the same styles as the post (any order; decks
  aren't compared, since a run holds none). The player adds it, on the post or when posting, once the
  meeting's Finals have begun; a later save of the Finals moves or removes it and never adds one, and a
  re-post with a different uma or style removes it. It moves no date. `gallery_post_win_matches_kind`
  holds both columns to Champions Meeting teams, and does not tie the group to the uma: deleting
  her from the catalogue empties `winning_uma` alone, and a leftover group means nothing.
  **Win rates** (`0194`): `run_record`, nullable JSON, `{"races": 20, "umas": [{"uma", "wins"}]}` in
  the team's order, null = none shown. The same kind of copy, by a choice of its own: every race
  logged for that meeting, tickets and the Finals, by a lineup with the post's umas and styles (any
  order). A loss is a race nobody on the team won; a race not logged or skipped isn't counted; the
  Finals placement isn't read. One logged race is enough, with no Finals to wait for. Any later
  save of that meeting's runs counts it again, and the last race going takes it off. A re-post that
  doesn't name `show_win_rates` keeps it for the same umas and styles only, even if the new team has
  races of its own. No check constraint, since it is JSON. Plan columns (`0144`): `plan_snapshot` (JSON,
  the plan as posted: `{"rows": [...], "ends": [...]}` (`ends` = each row's banner end when posted)
  plus `"income"` when the author chose to show it, `"resources"` (what they held when posting)
  when they chose to show that, and `"purchases"`, `"step_up_picks"` and,
  with notes ticked too, `"campaign_notes"` when they chose to show their selectors and packs:
  catalogue ids, choices and note text, for campaigns not ended when posted. The purchases and
  notes are `plans.purchase_scope()`'s; the step-up picks are the account's, whichever plan is
  posted, as on the Selectors page),
  the sidebar's filter values: `plan_yearly_spend` (`0214`, whole US dollars from 0 to
  `plan_gallery.SPEND_MAX`, the number the author typed and never one worked out from their account;
  null is "didn't say" and 0 is an answer; changed on the post like the sticker, moving no date;
  `notes/yearly-spend-plan.md`), `plan_sweat` (`PlanSweat`, blank for "not said"), `plan_sticker` (`0175`, `PlanSticker`: `advice` "Advice Wanted",
  `plan_guide` "Guide", `oshi` "Oshi Player", blank for none; what the post is FOR, one at
  most, which its author may change on the post without re-posting and which moves no date,
  `notes/plan-post-stickers-plan.md`), `plan_strategies` (`PLAN_STRATEGIES` keys joined by commas, a
  scalar so it can sit in the check constraint), `plan_range` (the `Scenario` the plan runs
  up to, worked out at posting, SET_NULL) and `source_plan` (SET_NULL, never serialized;
  a plan may have several posts since `0145`, 2026-11-24). `plan_spending`, the F2P to Whale label
  the amount replaced, left the model in `0228` and the table in `0237`, and was never turned into an
  amount. `caption` is a plan's title and `strategy`
  its "About this plan". **`visibility`** (`0159`, `GalleryPostVisibility`): `public`
  (listed, the default and the only level a team or guide post may have, by the
  `gallery_post_levels_are_plans` check), `link` (anyone with the address, listed nowhere) or
  `private` (the author's draft); Share and Post became one action on 2026-12-01
  (notes/pull-plan-database-plan-3.md). `gallery.visible_posts()` is the LIST filter (public
  only), `gallery.readable_posts()` what a holder of the address may read, and
  `gallery.get_post()` hides a private post from all but its author like a missing id. The
  rules are `plan_gallery.py`: posting (`publish_plan`, at most `benefits.LIBRARY_PLANS` plan
  posts per person in the Library and `benefits.POSTED_PLANS` at every level),
  `set_visibility` (joining the Library restarts `published_at` once: `listed_at`, filled for the posts before it by `0160`), the income whitelist (`POSTED_INCOME_FIELDS`,
  what the Average Monthly Income tiles read, never a balance), the balance whitelist
  (`POSTED_BALANCE_FIELDS`, posted only with its own box ticked), the range (`range_for`: the
  newest scenario started by the plan's last banner's end), and the feed. **Two copy counts,
  never mixed**: `Plan.copy_count` is copies through a share link, `GalleryPost.copy_count`
  copies of the post (`plans.plan_from_snapshot`, which never brings the author's income, balances or purchases).
  **The feed's order is remembered** for 60 seconds per sort in the `gallery` cache (ids with
  their filter values, filtered in memory per request); it decides order only, since every
  page is fetched through `gallery.visible_posts()`, and publishing forgets it. See
  `notes/pull-plan-database-plan.md`.
- **A post is a FROZEN COPY.** Posting again for the same event replaces the copy, keeps the
  `public_id`, the comments (older ones read "On an earlier version") and **the votes**
  (a teammate, 2026-10-26; until `0123` a team change cleared them). The post reads "Edited" once
  `content_updated_at` passes `published_at`, and the ranking ages it from `published_at`, so
  a re-post is never a bump. A hidden post stays hidden when re-posted.
- **`GalleryPost.written_words`** (`0216`, filled for the posts already up by `0217`;
  `notes/long-posts-boost-plan.md`): how many DIFFERENT words a team's or plan's author wrote where
  readers can see it (the long text, and a plan's posted notes; never the title or a team's
  caption). `post_text.py` counts, with a table of what filler comes to; a formatting mark is no
  word and never splits one. A note identical to one on an older listed post of the same list
  (the Library, or the event's teams) counts for nothing, so a copied plan earns only for what is
  new in it (`gallery.count_written_words`). Counted on posting, updating and joining the Library,
  so taking the older post down changes nothing until the later one is next saved. Hot and Top sort
  as if a post with 75, 175 or 400 words had 1, 2 or 3 more upvotes from the moment it went up, each
  downvote taking one back (`gallery_ranking.EXTRA_VOTE_STEPS`, worked through in that module's
  opening notes); the count beside the arrows stays the real votes. Null means not
  counted: every guide post. Shown in the admin and never sent by the API.
- **`GallerySave`** (`0176`, `notes/saved-posts-plan.md`): `(post, user)` unique, `created_at`;
  CASCADE both ways. Any kind of post, a link-only plan included. **Private to the saver**:
  never counted or listed for anyone else, no admin page or inline, in `PRIVATE_MODELS` and
  `_IRRELEVANT_MODELS`, deleted by `gallery.erase_users`. At most `benefits.SAVED_POSTS`
  (200, 500 with a pledge) per account, checked on a new save. The saver's list comes a page at a time, each
  starting after the moment the last row was saved, so taking posts off it never skips one. It reads `gallery.readable_posts()`,
  so a post that turned private, was hidden or whose author is blocked drops out silently
  and its row stays, bringing it back once it is readable again.
- **`GalleryVote`**: `(post, user)` unique, `value` +1 or -1 (`VoteValue`, a check
  constraint; `0123` made every earlier vote +1). Switching is an update of the one row.
  **Every vote counts the same** (the owner, 2026-10-30, removing the supporter vote weight
  and the author's head start). A post whose score reaches -10 tells `#calc-mod-queue` once
  (`gallery.DOWNVOTE_ALERT_SCORE`, key `downvoted:post:<id>`), with the link and the split only.
- **`GalleryComment`**: one level of replies (`parent`; a reply to a reply attaches to its top
  comment), `body` (500 characters, 1,000 for supporters since `0234`), `edited_at`, the hidden trio, and `is_deleted`: a comment deleted
  while it has replies keeps its place as "[deleted]" with no text and no author.
  `author` is SET_NULL for the same reason. **Two kinds of parent** (`0107`, owner
  2026-10-22, `guide-comments-plan.md` option A): a post OR a PvP `guide`, never both
  (`gallery_comment_one_parent`), and a guide comment's `section` (`""` for the whole guide,
  else a running style; always `""` on a post's). Anything that shows where a comment is asks
  the comment: `where()` for staff, `link_path()` for the site's link, so reports, moderation
  cards and `erase_users` need no branch of their own.
- **`GalleryCommentVote`**: a thumbs-up or thumbs-down, `(comment, user)` unique, `value` as on
  `GalleryVote`. Never on your own comment; blocked accounts' votes don't count; who voted
  never leaves the server. A top comment below 0 is listed after the others (`gallery._thread`).
- **`GalleryReport`**: exactly one of `post` / `comment` (`gallery_report_one_target`), a
  reason, an optional note, and `resolved_at` / `resolved_by` / `resolution` (`kept` /
  `removed` / `blocked`; `blocked` since migration `0101`, so an undo knows to lift the
  block, and older blocks read `removed`). A decision made from Discord's card buttons (the bot API) leaves
  `resolved_by` empty and fills `resolved_by_discord` with the moderator's
  "discord username (id)" instead (migration `0100`): a Discord moderator has no account
  and never gets one. One per person per item. Three open reports from different accounts hide the
  item (`gallery_moderation.AUTO_HIDE_REPORTS`). `reporter` is SET_NULL so the record
  survives the account.
- **`TeamQueueEntry`** (migration `0102`, not a gallery table): the Discord team board's
  committed posts in order, `thread_id` (unique) and a gap-free `position`. Written only
  through `team_queue.py` by the bot API; which posts are in it follows the board's status
  tags, the order is the team's. PRIVATE, and in `_IRRELEVANT_MODELS`.
- **`BlockedTerm`**: words refused in anything posted (captions, longer texts, a plan's
  notes, a guide's text), comments and display names, stored normalised
  (NFKC, invisible characters removed, casefolded), matched as a whole word or anywhere.
  Staff edit it in the admin; PRIVATE, so a local database starts empty.
- **`CustomUser`** gains `show_supporter_badge` (their switch for their
  tier name and look on posts and comments), `show_name_on_supporters` (`0168`, default on:
  their switch for being named by their display name on the home page's supporter list,
  `notes/supporter-names-plan.md`) and `publishing_blocked` (admin only: no posting, commenting,
  voting or reporting, everything they posted hidden through the read filter
  `gallery.visible_posts()` without being deleted, and their votes stop counting).
- **Views are counted without storing viewers**: a cache key per viewer per post per day in
  the `gallery` cache (an account id, or a day-salted digest of IP and user agent), never a
  table. That cache and the gallery's throttle counters are kept out of `default` so they
  cannot evict the `/calculator-data` payload from its 40 slots.
- **Erasure**: `gallery.erase_users()` is the one function `DELETE /account` (before the row
  goes) and `purge_user_pii` both call: posts, votes and comments go (a comment others
  replied to becomes "[deleted]"), community guides' working copies, saved posts and
  the bell's rows go, reports keep their record with the reporter cleared, the admins'
  change trail is blanked down to the account id, and Lab scripts lose their saver's name.
- **Demo data** for local work: `manage.py seed_gallery_demo` and, for Community plans,
  `seed_plan_gallery_demo` (both SQLite only; `--clear`).

### `Notification` and the bell

`models/notification.py`, `notifications.py` (who is told), `views/notifications.py` (the
list); `notes/comment-notifications-plan.md` has the design. PRIVATE and on
`_IRRELEVANT_MODELS`, no admin page.

- **One row per person per comment** (`one_notification_per_comment`): the comment, the
  recipient and a `reason`, `post` ("commented on your post"), `guide` ("commented on a
  guide": every guide editor, on each comment on one of the site's own guides) or `reply`
  ("replied to you"; it wins when two apply). Written by `gallery.add_comment` in the comment's own
  transaction: the post's author, the guide editors on a guide, the top comment's author on a reply, and the author of
  the reply that was answered (a reply to a reply is stored under its top comment, so
  `add_comment` passes that author along before flattening). Never the commenter. Edits,
  votes and reports write nothing.
- **Nothing is copied.** Name, picture and text are read off the comment when the list loads,
  so a hidden, deleted or erased comment drops out by itself (hard delete: CASCADE; a
  "[deleted]" placeholder or a hidden comment: filtered on read). The list also asks
  `gallery_access.can_open` / `guide_access.can_read` per row.
- **Each person keeps their newest 50** (`notifications.KEEP_PER_PERSON`), trimmed on every
  write; there is no scheduled sweep.
- **On `CustomUser`**: `notifications_off`, a JSON list of the kinds switched OFF
  (`notifications.KINDS`; empty = everything on, so a new kind starts on with no migration),
  and `notifications_seen_at`, when the bell was last opened (blank = since `date_joined`).
  A kind switched off writes no rows and leaves the count.
- **Erasure**: `gallery.erase_users` deletes the rows a person received (the purge keeps the
  account row, so the CASCADE alone would miss them).
- **Site news has no rows** (`site_news.py`): it's worked out from the tables that hold it (a new
  video from the YouTube feed, `youtube_feed.py`), cached 5 minutes in the `site-news` cache,
  the same list for everyone, and read against `notifications_seen_at`. The one personal kind,
  `banner_ending` (a banner on the active plan ends within 24 hours, a paid one on its own end), is never cached
  (`ending_soon`). Three columns exist for it, all set by code and blank on rows
  older than the bell, so old content never makes news:
  `ChangelogEntry.created_at` (set on creation; `date` is the day a release is about, often
  days before the deploy creates the row), `BannerTimeline.global_confirmed_at` (set by
  `save()` the first time `global_start_date` is filled) and `PvpGuide.public_at` (set once,
  the first time a guide is Public, by `pvp_guide_editing.stamp_public` from
  `set_visibility` and the admin's `save_related`). Only confirmed dates make news, the
  Discord bot's rule (`announcements.py`).

### Through tables carry recommendation text

`UmasOnUmaBanner` and `SupportsOnSupportBanner` are explicit through models (not Django's auto-generated M2M table) because they carry a `recommendation` field — freeform admin notes about whether a card/uma on a banner is worth pulling. This text is exposed by the `BannerTimelineForViewingSerializer` used in `banner_timeline_data`.

### Three editorial notes on a card, and which of them is public

They are easy to confuse, and every one of them reaches the public payload:

| Field | Lives on | Scope | Rendered? |
|---|---|---|---|
| `recommendation` | the two through tables | one card **on one banner** | yes — a badge on the Timeline tile |
| `purpose` | `Uma`, `SupportCard` | the card itself, on every banner | yes — the tile's hover / focus / tap overlay, and the lead line on its Encyclopedia page |
| `admin_comments` | cards and banners | notes for editors | **no** — but `/calculator-data` still serializes it |

`purpose` is a `CharField(max_length=100, blank=True, default="")`: capped so the overlay
always fits the narrowest tile, and never null, so "no purpose" has one representation. The
admin gives it its own **Shown to players** fieldset so it can't be mistaken for
`admin_comments` — which nothing renders, but which is public all the same.

### `is_recommended` — per banner, presentation only

`BannerUma.is_recommended` / `BannerSupport.is_recommended` is the editorial "Recommended"
flag: the Timeline panel's SSR treatment and the planner dropdown's gold star. It sits on the
banner, not on `BannerTimeline`, because the uma and support banners in one window are pulled
on independently — and because a `BannerStepUp` points at its campaign's timeline too, so a
window-level flag would recommend all three. No projection reads it (the same contract as
`banner_category`).

The admin toggles it with `list_editable`, deliberately not a bulk action: bulk actions are
`queryset.update()`, which fires no `post_save`, so `public_payload_cache` would keep serving
the old flag until its TTL expired.

### Rate-up rates — a client-side rule, with per-banner exceptions

A rate-up card's per-pull chance is **not** a flat 0.75%. The global client's own gacha
table (`gacha_available` in `master.mdb`, read 2026-10-06) shows one rule behind every
ordinary banner: each card gets its rarity's usual rate-up chance, unless more cards share
the rate-up than the rarity's pool allows, in which case the pool is split evenly.

```
rate = min(rate_up_rate_N, rate_up_pool_N / rate-up cards of rarity N on the banner)
```

| Rarity | `rate_up_rate_N` | `rate_up_pool_N` | Seen in the game data |
|---|---|---|---|
| ★3 / SSR | 0.75% | 3% | 1-2 cards 0.75% each; 9 umas 0.333%; 20 supports 0.15% |
| ★2 / SR | 2.25% | 3% | one ★2 uma 2.25%; three SRs 1% each |
| ★1 / R | 3.75% | 5% | one 3.75%; two 2.5% each; three 1.67% each |

**SR and R support cards have their own pair** (`support_rate_up_rate_2/_pool_2`,
`support_rate_up_rate_1/_pool_1`, defaults 2.25% / 3% and 3.75% / 5%), because the game rates
them differently from ★2 and ★1 umas (a ★1 uma rate-up is 10%) and the live ★2/★1 values are
set for umas. The six above serve umas, and SSRs of both kinds. A select banner's
`rate_up_picks` splits the SSR pool only.

**Every SR and R rate-up is linked** (notes/banner-sr-r-plan.md): the deploy's
`import_game_data` adds them from `support_gachas.json` (`calculatorapi/rate_up_import.py`:
the banner with the same day and the same SSRs; it never removes a link or touches an SSR or
an editor's choices). The API sends a support banner's SSRs as `support_cards` and its SRs and
Rs as `other_rate_ups`, each with `display`, its look on the Timeline:
`SupportsOnSupportBanner.timeline_display`, resolved in `calculatorapi/banner_rate_ups.py`.
`auto` (the default): an R is `named` (listed under the banner card); on a banner with one
SSR its first SR is a `picture` and the rest `named`; beside two SSRs every SR is `named`. **A
banner draws at most one SR picture, and none beside two SSRs** (the panel is laid out for two
tiles, owner 2026-11-27): an editor's `picture` puts its SR first in line, and one the cap
leaves out reads as `named`. An editor's `named` and `hidden` always win. It changes the Timeline only: the odds, release dates and the
Encyclopedia use every card.

Two inputs bend it, both set per banner in the admin:

- **`BannerUma.rate_up_picks` / `BannerSupport.rate_up_picks`** — a select banner ("10 Select
  2") lists every card the player *could* pick, but only the picks are rate-ups, so the
  pool is split by the picks rather than the list. Null on every ordinary banner.
- **`UmasOnUmaBanner.rate_override` / `SupportsOnSupportBanner.rate_override`** — one
  card's rate when it breaks the rule outright. Per card *on a banner*, because the same
  card can be 0.75% on one banner and 0.5% on another (the 2025-07-16 anime-collab doubles
  were 0.5% each).

**The rule runs on the client** (`frontend/src/utils/rateUpRates.ts`), matching "the backend
carries no projection math". The API serves its inputs: each featured card's `rarity`, the
banner's `rate_up_picks` and `rate_overrides`, and the ten constants (plus `total_rate_2`,
the 18% of any ★2 / SR, for a ten-pull's last pull: ★2 / SR or better, so a featured 2.25%
card is 97% x 2.25 / 18 = 12.125% there. Worked out from the ratio; no SR was featured to read
it from. `frontend/docs/resource-projection-logic.md`, "A ten-pull's last pull"). A missing `rarity`
reads as ★3/SSR, the same default `Uma.is_three_star` applies.

### `BannerTimeline.banner_category` — presentation only

A `TextChoices` field recording what *kind* of banner window a row is. Nothing in the projection math reads it; it exists to drive the timeline card's layout and the category filter. An editor sets it on a new banner.

Its values began as the "Banner Type" column (`BC`) of the source sheet's Timeline tab. The sheet as first recorded here:

| Sheet code | `banner_category` | Rows in sheet | Shape |
|---|---|---|---|
| `1` | `standard` | 105 | 1–2 umas + 1–2 supports |
| `2` | `race_prep_support` | 29 | 1 uma + **10** supports |
| `-2` | `golden_week_revival` | 4 | 3–11 umas, **zero** supports |
| `0` | `rerun` | 2 | 1 uma |
| `-1` | *(no member)* | 46 | Champions Meeting / League of Heroes |

**Sheet code `-1` deliberately has no member.** Those rows are `ChampionsMeeting` and `LeagueOfHeroes`, which are their own models and never become `BannerTimeline` rows.

Two rules that keep the field from rotting:

- **Category drives the chrome; count drives the grid.** Accent, label and column arrangement key off `banner_category`, but how many tiles fit per row stays derived from the actual `umas` / `support_cards` length. A miscategorised row then still renders every card it has instead of clipping them.
- **It is `banner_category`, not `banner_type`.** "Banner type" already means Uma-vs-Support across the frontend (`initialBannerType`, `bannerKey(bannerType, id)`, the `banner-type-tab--uma` class). These are different axes and must not share a name.

`golden_week_revival` is the only category derivable from the data: more than 2 umas *and* zero SSR supports, because the supports for that window live on a separate, concurrently-running standard banner. `manage.py classify_banner_categories --dry-run`, a one-off repair kept for the record, applies exactly that rule, and reports `rerun` for confirmation rather than applying it.

`race_prep_support` is **not** derived at all. Those 29 rows shipped with their uma side only and no support cards, which makes them indistinguishable from an ordinary one-uma banner, so `manage.py backfill_race_prep_supports` (a one-off, already run) read the category from the sheet's CSV export and wrote it in the same transaction as the 290 support-card links. That moved ~24 support cards' derived `first_jp_date` earlier, which widened selector eligibility; see the command's docstring.

### `BannerTimeline` has two serializers

`BannerTimelineSerializer` — the flat version, embedded inside `BannerUma` and `BannerSupport` objects.

`BannerTimelineForViewingSerializer` — the expanded version returned under `banner_timeline_data`, which nests the full `banner_umas` and `banner_supports` lists including the per-card/uma recommendation text from the through tables.

Both serializers share an `EffectiveDateMixin` that emits **resolved** `start_date`/`end_date` (plus an `is_predicted` flag) under the original field names.

### JP-based dates with predicted global dates

The site targets the **global** server, but global dates are only confirmed ~1 month out. `BannerTimeline`, `ChampionsMeeting`, and `LeagueOfHeroes` all store JP dates (`jp_start_date`/`jp_end_date`, always known) and confirmed global dates (`global_start_date`/`global_end_date`, null until confirmed). For unconfirmed rows the global dates are **predicted** from the JP schedule. The three serializers share `EffectiveDateMixin`, and each content type is resolved into its **own** effective-date map (its own anchor set) — rows are never mixed across models.

Prediction (fixed anchor, in `calculatorapi/predictions.py`):
- **Anchor** = the row with the greatest `jp_start_date` among those having BOTH a confirmed `global_start_date` and a `jp_start_date`.
- `predicted_global_start = anchor.global_start_date + (target.jp_start_date − anchor.jp_start_date) × factor`
- `predicted_global_end = predicted_global_start + (target.jp_end_date − target.jp_start_date)`
- **Both are then snapped to the daily reset** (`snap_to_reset`): the start to 22:00:00 UTC and the end to 21:59:59 UTC on the UTC calendar day the raw instant falls on. The raw result has a fractional time of day that no real banner has, and it made the displayed day flip per viewer timezone on a random subset of predicted rows. The rule began as the source sheet's (datetime → date → fixed time). The raw instants are kept beside the snapped dates (`raw_start`, `raw_end`): the offset pass adds its offsets to them and snaps once more, last, so an offset with a fraction is added before the date is rounded (`notes/relative-offsets-plan.md`). Whole-day offsets land on the same day either way, and every "at or before" test is made on the snapped base dates.

The factor is `CalculationConstants.prediction_factor`, admin-editable (0.64 on the live site as of 2026-10-06); `PREDICTION_FACTOR` in `predictions.py` is only the fallback for the DB-free functions.

The calculator view builds one effective-date map per content type (keyed by row id) once per request and injects each via serializer context, so the resolved dates are consistent across every serialization path. **Prediction requires the anchor to have a `jp_start_date`** — historical rows migrate with JP dates null, so the most-recent confirmed rows must have their JP dates backfilled in the admin for prediction to activate.

### Schedule offsets: correcting a prediction that has drifted

The prediction factor assumes global keeps a steady pace. When it doesn't — a delayed banner, an inserted break week — *every* prediction after the slip is wrong by the same number of days. `schedule_offset_days` (an `IntegerField(default=0)` on all three models) is the manual correction, applied by `apply_schedule_offsets()` as a **second layer on top of** the anchor math, which it leaves untouched.

- The offset pushes **its own row and every dated row after it** forward by that many days. Both ends move, so the run length is preserved.
- Offsets **stack**: a row's applied offset is the sum of `schedule_offset_days` from every offset-carrying row whose base start date is at or before its own. "At or before" is counted in **days**: every predicted banner, CM and LoH starts at 22:00:00, so for them it is the same as comparing instants, and an event that opens at 15:00:00 on the day a banner slips is delayed with it (see "An event's own dates").
- The cascade **spans all three content types at once** — one shared calendar. This is the one place rows *are* mixed across models; anchors remain strictly per-model. `build_effective_date_maps()` is the composed entry point (per-model base maps, then one shared offset pass) and is what `/calculator-data` calls; don't call `build_effective_date_map()` per model there or offsets will be resolved against an incomplete calendar.
- **Only predicted rows take part, as source or target.** A confirmed date is a fact and is never shifted — and because a confirmed row stops *contributing* too, an offset goes inert by itself once its row is confirmed. That second half matters: the newly confirmed row becomes the anchor, so its real date already carries the slip, and a still-live offset would count the same delay twice. Nothing has to be cleaned up by hand.
- **An offset at or before the target's own anchor is skipped.** Same reasoning, one step further out. A prediction is measured forward from its model's anchor, whose global date already embodies every slip up to itself; re-applying those slips double-counts them. `compute_effective_dates()` stamps `anchor_start` on every entry so the (model-blind) offset pass can tell where each row was measured from. The rule above can't cover this on its own — it only sees a slip and the row that absorbed it being *the same row*, never a different model's anchor sitting after the offset.
- Negative values are allowed (pulling the schedule earlier). Unlike positive offsets, a negative one can reorder rows relative to each other.

> **Why the anchor rule exists — the League of Heroes case (fixed 2026-08-13).** Global had never run a League of Heroes event, so `LeagueOfHeroes` had no genuinely confirmed row; the one global date it carried was entered by hand, copied off the already-slip-corrected calendar. That row became the anchor. Every other LoH row inherited the accumulated offset *through* the anchor and then had it applied a second time, putting all 14 predicted events **6–7 days late** against the source spreadsheet while banners and Champions Meetings tracked it to within a day. The trap is generic: it fires whenever a model's anchor is a hand-filled far-future date rather than a near-term confirmation, which is unavoidable for content global hasn't reached yet.

Worked example — a confirmed banner on Aug 10, then predicted rows on Aug 24 (offset **+7**), Sep 2 (a Champions Meeting), Sep 7, Sep 12 (a League of Heroes event, offset **+3**) and Sep 21:

| Row | Offsets at or before it | Applied | Final start |
|---|---|---|---|
| Banner, Aug 10 (confirmed) | — (skipped) | 0 | Aug 10 |
| Banner, Aug 24 | its own +7 | +7 | Aug 31 |
| Champions Meeting, Sep 2 | the banner's +7 | +7 | Sep 9 |
| Banner, Sep 7 | the banner's +7 | +7 | Sep 14 |
| League of Heroes, Sep 12 | +7, plus its own +3 | +10 | Sep 22 |
| Banner, Sep 21 | +7 and +3 | +10 | Oct 1 |

Serializers expose both `schedule_offset_days` (the row's own value) and `applied_offset_days` (the cumulative total already baked into `start_date`/`end_date`). The latter is diagnostic only — the dates are complete without it — but a cascading rule is hard to debug from outside without it.

**Known limitation:** the self-healing is per-model. When a banner confirms, its offset also stops reaching later Champions Meeting / League of Heroes rows, whose own anchors have not moved, so those can snap back. Set an offset on the CM/LoH row itself if that matters in practice.

### Relative offsets: a banner placed against another

Most hand offsets keep two banners lined up as they are on JP (a second banner that ends with the first), and go stale whenever the predictions move. A **relative offset** states the relation instead and lets the pass work out the number (`notes/relative-offsets-plan.md`; a teammate's request, 2026-11-03). Four columns, on `BannerTimeline` only (Champions Meetings and League of Heroes keep the plain number):

| Column | Meaning |
|---|---|
| `offset_relative_to` | the reference banner (FK to self, `PROTECT`: a referenced banner can't be deleted) |
| `offset_own_point` | `start` / `end`: which of THIS banner's dates is placed (default `end`) |
| `offset_relative_days` | days after (negative: before) |
| `offset_reference_point` | `start` / `end`: counted from which of the reference's dates (default `end`) |

`BannerTimeline.clean()` refuses a rule together with a plain `schedule_offset_days` (a teammate's call, 2026-12-03: one rule per banner), a self-reference, and a reference that doesn't start on an earlier JP day.

**How the pass works it out** (`schedule_offsets.py`; the pass moved out of `predictions.py` with this feature). Offsets are added to each predicted row's RAW instants (`raw_start`/`raw_end`, kept by `compute_effective_dates` beside the snapped dates) and the row is snapped once, last, so a fraction stacks before the date is rounded. The offset points are walked in base-start order (plain numbers before rules on a day); a rule's number is (where the reference's chosen date stands + N days) - (where this banner's chosen date stands), each "where it stands" being its raw instant plus every point walked so far that reaches it. Its banner's raw date then sits exactly N days from the reference's, so the snapped dates do too. That number cascades to every later row like any offset. Offsets are carried as `timedelta`s, so there is no float rounding.

The board post's example (sheet serials + 22 h = the site's UTC instants):

| | JP | Raw prediction | Offset | Rounded |
|---|---|---|---|---|
| A | 2030-02-24..03-31 | 2031-08-21 12:24..09-25 12:24 | | 08-21..09-25 |
| B, "ends with A" | 2030-03-10..03-31 | 2031-08-30 11:26..09-20 11:26 | 09-25 12:24 - 09-20 11:26 = **+5.04** | 09-04..09-25 |

On the local copy (2026-12-03), Transcend's hand **+6** replaced by "ends with Duramente" works out **+5.71** and lands on the same dates, as does the banner after it.

**When a rule does nothing** (`rule_offset_days` null, `rule_met` false): the reference is gone or undated, or it doesn't start on an earlier day than the banner (a later reference would be moved by the banner's own offset). After the pass each rule is checked against the final dates (`rule_met`); two rules on one day can each move the other, and that shows as false rather than as a silently wrong date. A confirmed banner's rule is inert, like the plain number; a confirmed REFERENCE is fine (the banner counts from its real date).

The serializers expose the four columns plus `rule_offset_days` and `rule_met` on banners, and `applied_offset_days` becomes a decimal (two places) wherever a rule reaches. The Django admin's banner page shows the worked-out number ("Worked out now"); Admin mode's preview (`site_admin/impact.py`) reads the same columns, so a rule edit previews the same as a save.

**Seeing an offset before saving it (Admin mode).** `POST /site-admin/<resource>/<id>/impact`
(`site_admin/impact.py`) reads the three tables' date rows once, lays the editor's unsaved
values over one row of that copy, and runs `compute_effective_dates` and
`apply_schedule_offsets` before and after: neither reads the database, so nothing is saved,
rolled back or dropped from a cache. The answer is every row whose dates or
Confirmed/Predicted state differ, and the bot's posts that move with them. A worked example,
on a smaller calendar whose only offset is the League of Heroes event's own +3: an editor types
+7 on the Sep 7 banner.

| Row | Start now | After +7 on the Sep 7 banner | Listed? |
|---|---|---|---|
| Banner, Aug 30 | Aug 30 | Aug 30 | no: before the offset |
| Banner, Sep 7 | Sep 7 | Sep 14 | yes, +7 (an offset applies to its own row) |
| League of Heroes, Sep 12 (own +3) | Sep 15 | Sep 22 | yes, +7 |
| Banner, Sep 21 | Sep 24 | Oct 1 | yes, +7 |
| Any confirmed row | its date | its date | no: a confirmed date never moves |

`test_site_admin_impact.test_the_preview_agrees_with_a_real_save` runs one change both ways
and asserts the dates match.

### `StoryEvent`: every in-game event, and the planner's event income

A **story event** is the game's limited-time event that runs alongside a banner and gives away
a free ("welfare") support card. `StoryEvent` holds one, `StoryEventCard` its free cards, and
the Timeline draws them as a row under the banner (`story_event_data`). Plan:
`notes/story-events-plan.md`. The table has since grown into the row for every in-game event
(kinds below, `notes/carat-data-sheet-plan.md`).

**Its rewards are the planner's event income.** Every row with `in_income` on is paid into the
income ledger on the days the game pays it (`ledger._event_rows`, `reward_schedule.py`; the
rule is in `income-calculation.md`, "Event Rewards"). Its rewards are that event's own (2,160
carats for a recent story event). The odds and selector eligibility never read it.

**`GameEvent` was dropped on 2026-12-02** (release 2 of the Carat Data Sheet rework, migration
`0163_drop_game_events`). It was one income bucket per banner window (about 200, named after
the banner's umas), dated from its banner (end + 4 days), with a "throughout" carat pool the
client spread by a decay curve; its `/events` route and `events_data` key went with it.

**Columns have owners.** The deploy's `import_game_data` writes what the game states
(`game_id`, Global's `name`, `jp_name`, the five instants, the cards, and the rewards while
`rewards_edited` is false). The rewards and cards are Global's, else JP's; Global's all-zero
rewards or empty card list count as not filled in yet, so JP's stay. Editors own `image`,
`working_name` (shown while `name` is blank), each card's `must_get` and `note`, and the
rewards once they change one (the admin then ticks `rewards_edited`). The import matches
`banner_timeline` by start date and writes it only while empty, so a correction sticks.

**Dates: the game's, else the banner's.** `story_event_dates()` uses the game's own instants
when Global has scheduled the event (never predicted), and otherwise borrows the linked banner's
resolved window, `is_predicted` and offset included (shape 2 below): an event ends with its
banner. The extra key is `claim_end_date`, the last moment to
claim rewards: the game's, else `end_date` + `STORY_EVENT_CLAIM_DAYS` (3 days, which every
Global event so far has had).

**Its cards never look like catalogue cards.** `StoryEventCardSerializer` sends no
`first_jp_date`, and eligibility is built from banner links alone, so a welfare card stays out
of selectors (owner, 2026-10-30; pinned in `test_story_events.py`).

**Four kinds in one table** (`StoryEvent.kind`, migration `0143`, `notes/story-events-plan-2.md`).
The same row under a banner serves every event that gives free cards: `story` (story events,
every row imported from `story_events.json`), `main_story` (a main story chapter, which arrives
with a banner and never closes), `anniversary` (an anniversary's Part 2 missions and login bonus, which outlast the
banner) and `special` (a fan event, or a gift or collaboration an editor adds by hand). The
game numbers each kind on its own, so `game_id` is unique *with* `kind`
(`one_story_event_per_kind_and_game_id`) and is blank on an event made by hand. Rejected: a
table per kind (four admin pages, four payload keys, four strips for one row), and hanging an
anniversary's card off `AnniversaryEvent` (that is the paid campaign, drawn above the banner).

- **Dates by kind**, in `story_event_dates()`: a `main_story` chapter has a start and
  `end_date: None` on both paths (the `Scenario` rule); `anniversary` and `special` keep their
  own end, and a predicted one runs its JP length (`jp_end_at - jp_start_at`) from the banner's
  start, falling back to the banner's end; only `story` has a `claim_end_date`.
- **A reward is a support card or an uma**, never both (`story_event_reward_is_a_card_or_an_uma`).
  Special Week (Commander) is a main story chapter's uma. On the wire they come as two lists,
  `cards` and `umas`, so every reader of `cards` stays about support cards. An uma here never
  reaches eligibility either (`test_event_kinds.py`).
- **The deploy's import creates the other kinds too** (`free_card_event_import.py`, from each
  snapshot's `free_card_events.json`): main story parts (`main_story_part` + a chapter's
  `add_reward_*`), anniversary missions (`mission_data` by `event_id`, the story event replay
  `28` skipped) and fan events (`fan_raid_*`), keyed by kind and id. It writes names, the four
  instants and missing rewards; never the picture, the working name, a mark, a reward amount or
  a link already set. Placement adds two steps after the story event matcher's (the Global or JP
  banner *running* at the start, counting only banners with both ends) and puts a part with no
  start at all (the client dates parts 1 and 2 to 2017) under the first Global banner. 22 of 22
  land where the old sheet shows them (2026-11-20). `mission_data`'s dates are text in the
  client's clock: UTC on Global, Japan time on JP.
- **Every kind has the picture slot** (`image`, `upload_to="story_events/"`). Best as a
  transparent 2:1 PNG like the story event logos; a batch is named by kind and id
  (`main-story-7.png`, `anniversary-138.png`, `special-1001.png`).

### `EventKind`, the event row's newer columns, and `LegendRaceEntry`

`StoryEvent` is the row for every in-game event, and the planner's event income comes from
the events themselves (plan: `notes/carat-data-sheet-plan.md`). The Carat Data Sheet rework
added the schema below: the "How it pays" columns and `in_income` feed the income ledger,
`show_on_timeline` decides which events the Timeline draws, and a Legend Race event's
`LegendRaceEntry` rows are its races, each paid at its own start.

**A kind is text, checked against two lists.** `StoryEvent.kind` has no `choices`. It holds
one of the four built-in kinds (`StoryEventKind`: story, main_story, anniversary, special) or
the `slug` of an `EventKind` row, and `StoryEvent.clean()` refuses anything else.
`event_kind_choices()` is the one list of both, which the admin form offers. Editors add a
kind as a row; it is never a deploy. Three rules stop a kind's events being stranded, since
no foreign key protects them: a slug is never a built-in kind, it can't change once events
use it, and a kind in use can't be deleted (`EventKind.delete()` raises `ProtectedError`).

| `EventKind` column | Holds |
|---|---|
| `slug`, `name`, `order` | The value stored on an event, the label a player reads, the sort order |
| `image` | One picture for every event of the kind that has none of its own (`event_kinds/`) |
| `date_source` | `banner` (the event runs with its banner) or `own` (its own JP dates) |
| `prediction_anchor` | `banners` (the banner calendar) or `own_kind` (the last confirmed event of the kind) |
| `schedule` | `standard`, or `legend_race` (the event holds races, three days apart) |
| `pictures_show` | Whether a picture (the event's own or the kind's) puts an event of the kind on the Timeline by itself. Default on; off for `missions` and `race_missions` (migration `0165`, PR 10), whose logos would crowd the banners |

| `StoryEvent` column | Holds |
|---|---|
| `carat_amount` (unchanged) | The event's WHOLE carat total, as the import, the Timeline and every row already mean it |
| `hint_book_amount`, `hint_textbook_amount`, `rare_hint_book_amount`, `rare_hint_textbook_amount` | The hint books it pays (game items 160 to 163), at its start. Rewards like the others: the import writes a story event's, and an edit ticks `rewards_edited`. Migration `0212` filled them once from `other_rewards`, where the sheet's import had left them as Green, Rare Green, Gold and Rare Gold, and corrected fifteen events from the game's files |
| `payout_days` | How many days the carats are paid over. Default 1: everything at the start |
| `first_day_carats` | The part of the total paid in one go at the start. A check constraint keeps it within `carat_amount` |
| `later_days_at` | `start_time` or `reset` (15:00 UTC): when day 2 onward arrives |
| `start_hour` | 22 or 15: the hour a predicted start snaps to |
| `other_rewards` | JSON, `[{"label", "amount"}]`: what the planner never counts. Kept for the record. The four hint book labels stay in it on the sheet's rows; the columns above are what is read |
| `in_income` | Whether the planner counts the row's rewards as income ("counts in the planner"). Default off |
| `sheet_key` | Which Carat Data Sheet row made it, from the one-time import; unique when set, blank on every other row |
| `show_on_timeline` | Yes, no, or NULL. NULL is automatic: shown when the event is a built-in kind, or has a picture (its own or its kind's) and its kind's `pictures_show` is on. Yes and no are an editor's choice. What only the automatic rule hides, a reader can switch on by its kind in the Timeline's filter (`optional_story_event_data`); a No never leaves the server |
| `jp_link`, `global_link`, `extra_links`, `editor_notes` | `SourceNotes`, as on banner windows: for the team, never public |

**A mission row's `game_id` is the game's campaign id** (PR 10, `calculatorapi/campaign_import.py`):
the game import gives a `missions` or `race_missions` row with none the one campaign with a
mission logo that starts on its day (Global's day once Global has dated it, else JP's), one to
one per kind, and `link_event_art` gives it `story_events/campaign-<id>.webp`. Only the four
built-in kinds come from the game import, so a mission row with a campaign id stays editable
in the admin. The campaign table is `campaigns.json` in both snapshots.

A login gift of 3,300 carats then 300 a day for nine more days is `carat_amount` 6,000,
`first_day_carats` 3,000, `payout_days` 10: day 1 pays the 3,000 and its own 300.

**`LegendRaceEntry`** is one race of a Legend Race event (an event whose kind's `schedule` is
`legend_race`): the `uma`, an `order`, carats and shards, `other_rewards` and a picture
(`legend_races/`). It has no dates: race 1 starts with the event and each later race three
days on, so dates come from the event's start and the row's order. No uniqueness on the uma
(one has run in two events).

### `Scenario` borrows a start and never has an end — the fourth date shape

A **training scenario** is a new, optional way to play the game (URA Finals, Aoharu, Grand Live, Hashire! Mecha Umamusume). It grants nothing: it exists to mark *when the game changed* on the timeline and in the calculator's section bands.

There are now four ways a model gets dates from `BannerTimeline`, and it is worth reading them together:

| # | Shape | Who | Dates |
|---|---|---|---|
| 1 | Content on a banner | `BannerUma`, `BannerSupport`, `BannerStepUp` | none of its own, but a paid banner can end on its own day |
| 2 | Borrow the banner's window | `StoryEvent` with no dates of its own | start = banner start; end = banner end (the end varies by kind: see `StoryEvent` above) |
| 3 | Span several "Parts" | `AnniversaryEvent` | earliest part start → latest part end |
| 4 | **Borrow the banner's START only** | **`Scenario`**, `DailyLegendRaceRelease` | **start = banner start (+ `offset_days` on a release); no end, ever** |

**Shape 4 is the only one with no end at all, and that is a fact about scenarios rather than a gap in the data.** A scenario is released and then stays available permanently — a newer scenario does *not* retire an older one, it just tends to get played more because it is more rewarding. There is therefore nothing for an end date to mean, and deriving one from the launch banner would invent an expiry the scenario has never had. `scenario_effective_dates()` returns `end_date: None` unconditionally, and `StartInstantDateMixin` drops the field from the wire entirely rather than emitting a permanent `null`.

Otherwise it follows shape 2's precedent: a nullable `banner_timeline` FK (`on_delete=SET_NULL`, because a scenario's name and image stay real content if its launch banner is later deleted), resolved against the *existing* `BannerTimeline` effective-date map, with `is_predicted` and `applied_offset_days` propagating from the banner — so a scenario inherits its banner's schedule offset for free.

`scenario_effective_dates()` is deliberately its **own** function rather than a generalisation shared with `anniversary_event_effective_dates()`. `predictions.py`'s convention is one function per derivation shape: the mechanisms are shared (`_ResolvedDateMixin`, `effective_sort_key`), the policies are not. An anniversary's range is a *sales window* whose start is the instant purchases are credited; a scenario's start is just when a new way to play appeared. Merging them would put a scenario-only concern inside anniversary date maths the first time the two diverge.

`image` is nullable by workflow, not by accident: scenarios get entered while a feature is being built and the art arrives later. Every consumer must render without it.

### An event's own dates

A story event runs with its banner and borrows the banner's window. A login gift, a race
mission or a Trainer Skill Test does not: it has JP dates of its own. `predictions.py`
resolves an event in this order (`story_event_dates`, plan: `notes/carat-data-sheet-plan.md`):

1. **Global's own start is set** (`global_start_at`): a fact, never predicted.
2. **The kind's `date_source`.** `banner` (the four built-in kinds, and a kind that says so):
   the linked banner's resolved window. `own`: the event's JP dates, predicted with **the
   banner calendar's anchor and factor** through the same `compute_effective_dates` the
   banners use, so an event that shares a banner's JP day lands on that banner's day.
3. **Whichever is missing falls back to the other.** Neither: no date.

| Rule | Why |
|---|---|
| An event kind has no anchor of its own | Most kinds have no confirmed event to be one (Masters Challenge has none). The banner calendar's anchor is the last thing Global confirmed |
| Except `prediction_anchor = own_kind` | Race missions are measured from the last confirmed race mission, so none is predicted before it; the banner anchor stands in until one has run |
| Events are TARGETS of schedule offsets, never a source | A slip on the calendar delays a predicted event. An offset on an event would push every later banner, so events carry none |
| The offset pass compares DAYS | An event can open at 15:00 (`start_hour`), seven hours before the banner that slips the same day, and is delayed with it. Every banner, CM and LoH starts at 22:00, so nothing changed for them |
| `jp_day_instant` first | The game files give a real JP instant (12:00 JST); a banner stores the JP calendar day at 22:00 UTC. Both are put on the banner's convention before a gap is measured, or an event would come out 19 hours short of its own banner |

`build_effective_date_maps(events=..., event_kinds=...)` adds the events' own dates under
the key `StoryEvent`, resolved inside the same offset pass; `resolve_event_dates(events)` is
the one call that does everything (six queries at most, whatever the number of events). Without
`events` the maps are exactly what they were. `/calculator-data` calls
`resolve_event_dates` for the events it sends to the Timeline, for the Legend Race events,
and for the events in income (`_income_from_events`), so one event has one date everywhere.

**Where the Timeline puts an event** (`timeline_visibility.banner_placements`): under its linked
banner, else under the banner running at its resolved start. It is worked out as the payload is
built, never stored, and an event that can't be placed isn't sent. A Legend Race event ignores
`show_on_timeline`: it goes out as `legend_race_event_data`, drawn on the Timeline
under the banner running when it starts. With no banner running then, no page shows it.

**A Legend Race event's races follow a fixed step** (`legend_race_dates`): race 1 opens
with the event, each later race three days on at 15:00:00, and each closes at 14:59:59
three days after its own day. The dates come from the event's resolved start and the race's
place in the order; none is stored.

### `DailyLegendRaceRelease`: shape 4 with a day offset

A batch of umas joining the **Daily Legend Races** (one race a day in total, for one uma of the player's choice, one Star Piece a win). It began as the source sheet's "Daily Legend Race Schedule" tab and backs the `/app/legend-races` page and a note on its banner's Timeline card (hence `banner_timeline` on the wire). Plan and decisions: `notes/archive/legend-races-plan.md`.

- **Shape 4, like `Scenario`**: a nullable `banner_timeline` FK (`SET_NULL`), a start borrowed from it, no end. A batch arrives and stays. Resolved by `daily_legend_race_effective_dates()`, serialized with `StartInstantDateMixin`.
- **Plus a signed `offset_days`.** A batch often lands a day or three after the banner it arrives with (the sheet's `+1` / `+3`). The offset is added **after** `apply_schedule_offsets` and is **not** counted in `applied_offset_days`: it is a nudge for this one release, not a schedule slip that cascades to later rows. A schedule offset on the banner still moves the release, because the banner's date already includes it.
- **Linked to a banner, never to an `AnniversaryEvent`.** A batch arrives with one specific part, usually the anniversary's last, not when the campaign opens. The 1.5th batch arrived with a banner that is not one of its campaign's parts at all.
- **Unlinked means tentative.** An editor can enter a future batch (6th, 6.5th) before the timeline has a banner for it. It resolves to a null start, is sent that way, and the Legend Races tab lists it under "No date yet" with a Tentative badge; the Timeline has no banner to put it on and skips it. Tentative releases sort after every dated one, in `id` order (the order entered), because by name "6.5th" sorts before "6th". Owner's call, 2026-10-05; before that an unlinked release was hidden.
- **No banner and no umas means draft.** `_build_public_payload` leaves such a release out of the payload, on the server because the payload is public. Adding an uma or a banner makes it appear. The admin's "On the site" column names the three states.
- **`image` is unused.** It was art for a Timeline card of the batch's own; a batch is a pill on its banner's card now, nothing draws the image, and the admin form leaves the field off. The column and the wire key stay, so bringing the art back needs no migration.
- **One release per uma**, as the `one_daily_legend_race_per_uma` `UniqueConstraint` on `DailyLegendRaceUma.uma`. The admin inline reports a clash as a form error; `merge_duplicate_umas` treats the clash as "drop the duplicate's row", with no change needed.
- **Rarity is derived, never stored.** The serializer sends `rarity` as `Uma.rarity or 3` (blank counts as ★3, the `is_three_star` rule), and the page groups on it.
- **No income.** Star Pieces buy nothing the projection counts, so nothing here reaches the ledger. The day an uma is ready is worked out in the page from the player's own count (`UserStarPieces`). The grind guidance (1 a day, ~80 from the original event, 70 or 140 days) is prose in the `daily-legend-races` site page, so an editor changes the numbers where they change the words. Three `CalculationConstants` fields briefly held them (0073) and were dropped before release (0075) once the page stopped calculating.

### The changelog is authored in the repo, and synced on deploy

`ChangelogEntry` is the one content model with a second authoring route.
`calculatorapi/data/changelog.yaml` holds patch notes as text, and
`manage.py sync_changelog` writes them into the table. Production runs that
command in the service's `run_command`, after `migrate` — a deploy is the
only route to the production database, since the app's database (a managed
cluster since 2026-10-29) accepts connections from the app alone.

The reason is that the changelog is the one piece of site content that describes
the **code**: an entry is written in the same pull request as the work it
announces, reviewed with it, and ships when it ships. Nothing else here has that
property, which is why nothing else gets this treatment.

`key` is what divides the two routes:

| `key` | Written by | On a deploy |
|---|---|---|
| set | `changelog.yaml` | title, version, date, `notes` and **every** change line are replaced from the file |
| NULL | a person, in the admin | untouched |

**An entry's words are its `notes`** (since 2026-12-31): one block of text in a small slice of
Markdown. `changelog_notes.parse()` is the only definition of what it may hold, and the file, the
Django admin and Admin mode all go through it. A paragraph, `## ` headings, `- ` lines, `  - `
lines under them (one level), `**bold**`, links to `/...` or `https://...`, 300 characters to a
line, and pictures (below). Everything else is refused by line number, because the page, Discord
and an old tab would each draw it differently. Entries from before keep their `ChangelogChange` rows (added / fixed /
changed) and a blank `notes`; nothing converts them, and the file refuses an entry with both.
`GET /changelog` still sends `changes` for an entry with `notes`, flattened from them, for a page
from before; that copy can go one release later.

**An entry's link is `ChangelogEntry.path`**, `/changelog#<anchor>`: the version, else the key,
else the id. The page's Copy link, the bell and the Discord post's title all use it, so a version
may be used once in the file.

**A picture is a file in `calculatorapi/static/changelog/`** (`changelog_pictures.py`), committed
with the entry that names it: `![what it shows](name.webp)` on a line of its own. No table, no
upload.

- **Limits**: `.webp`, `.png` or `.jpg`, 2000 px on the long side, 300 KB, four to an entry. The
  same check runs for the file, the admin and Admin mode (`notes_problems`), and
  `ShippedChangelogFileTests` checks every file in the folder, named by an entry or not.
- **Its indent is the words' above it**: two spaces under a line, four under an indented one, none
  under a paragraph or heading. Markdown puts it inside that line whatever its indent, so any other
  is refused. After an empty line it stands at the entry's own edge.
- **The page** reads it from `/static`, under the fingerprinted name `collectstatic` gives it.
  `GET /changelog` adds each one's address and size. One whose file isn't there is left out:
  during a deploy the old release already reads the new entry from the database.
- **Why not the website's repo:** the static site answers a file it lacks with the app's page and a
  200 that the edge keeps for a day. `/static` answers 404.
- **Discord gets the file itself**, never the address. `sync_changelog` posts before the new release
  answers requests, so `/static` is still the old release's, without the file. An embed has room
  for one, so it is the entry's first; an edit replaces it or takes it off.
- **A shipped file is never changed.** The notes would read the same, so the sync would see nothing
  to update and Discord would keep the old one. A better picture gets a new name.

Consequences worth knowing:

- **The sync creates the oldest entry first**, whatever the file's order, because the page and
  Discord take the higher id for the newer of two entries with one date.
- **`key` is NULL, not `""`, for a hand-written entry.** It is `unique`, and a
  unique column permits any number of NULLs but only one empty string — so a
  blank default would make the *second* admin-written entry an `IntegrityError`.
  `ChangelogEntry.save()` normalises falsy to `None` so every write path agrees.
- **Change lines are replaced wholesale**, not reconciled row by row. The file is
  the authority on the whole list, and delete-then-create is immune to the
  ordering collisions a per-row update hits when a line moves position — the same
  reasoning as `user_step_up_selection_data`'s id-less PATCH.
- **Removing an entry from the file does not delete it.** It only stops being
  managed. A deploy silently deleting published content is a worse failure than a
  stale line, so that direction is deliberately not automated.

`sync_changelog` **exits 0 on a file it cannot parse** and writes nothing, because
it runs on the path that starts the web service: a typo in a patch note must not
be able to keep the API from booting. `--strict` inverts that for local checks,
and `ShippedChangelogFileTests` validates the committed file so a broken one
never reaches a deploy in the first place.

**After the sync, patch notes post to Discord's `#changelog`** (`changelog_discord.py`)
when `DISCORD_BOT_TOKEN` and `DISCORD_CHANGELOG_CHANNEL_ID` are both set. Any entry
**dated in the last 7 days** with no post yet is posted, file or admin alike; an
entry the sync rewrote edits its post. A week, not "created by this sync", so a post
that failed or predates the token goes out on the next deploy, while the first
deploy with a token never floods the channel with history. An entry's `notes` go out as Discord
Markdown with whole links; too long, they are cut between whole lines (a line and what is under
it) and never end on a heading. With
`DISCORD_CHANGELOG_PING_ROLE_ID` set, a new post pings that role (and only it); an
edit never pings again. `DISCORD_CHANGELOG_START_DATE` (YYYY-MM-DD) keeps anything dated
before it off Discord, so releases announced by hand before the bot went live don't repeat;
an unreadable value posts nothing rather than risk history.

### `DiscordMessage` — what the site has sent to Discord

One row per message the site sent as the bot (`discord_messages.py`): a unique
`key` such as `changelog:<entry id>`, the `channel_id`, and Discord's
`message_id`. Two jobs:

- **The site never posts twice for one key.** `send()` claims the key by inserting
  the row before posting, so two runs racing each other (the deploy race runs
  `sync_changelog` more than once) can't both post. A refused or failed post
  deletes the claim, so the next run retries. A row with a blank `message_id` is a
  claim in flight.
- **Edits need the message id**, which only Discord's answer to the post carries.
  `edit_failed` marks a message whose last edit never landed. For a moderation card that
  means reported text and names still showing in Discord, so the bot worker asks every hour
  (`POST /bot/upkeep`) for the marked cards to be rebuilt and sent again
  (`moderation_cards.retry_failed`).

Routing only: no message text and nothing about a person. PRIVATE in
`content_snapshot` (a local copy would believe it had already posted), in
`public_payload_cache._IRRELEVANT_MODELS`, and not registered in the admin.

### `RankingsSnapshot` — the start of the week, for rank movement

One row per Rankings cache name (`guides`, `pull-plans`, `players`, `team-trials`,
`pvp:cm:21`, `gallery:cm:21`): the payload as the first rebuild after Monday 00:00 UTC built it
(`rankings_snapshots.py`), so each `/rankings/*` payload can carry `previous` and the
page can draw "▲2" beside a row. A table, not the cache: the `rankings` LocMem cache
empties on every deploy, which would make "a week ago" rarely a week. The rotation also
sends the Monday movers post to `DISCORD_RANKINGS_CHANNEL_ID` (one `DiscordMessage` key
per list and ISO week) for three lists: Guides overall, Pull plans, and the PvP umas of an event
running now or in the next two weeks. The payload is stored with `DjangoJSONEncoder` (it carries
datetimes). Analytics built from people's plans: PRIVATE in `content_snapshot`, in
`public_payload_cache._IRRELEVANT_MODELS`, not in the admin.

### `SitePage`, `FaqCategory`, `FaqItem` — the prose the team edits

The About page, the intros to the Legend Races and PvP guides pages, and the FAQ. The
About page and the FAQ used to ship in the frontend bundle; since 2026-09-15 this prose
is rows the admin edits and `GET /site-content` serves (→ `api-reference.md`).
Terms and the Privacy Policy are **not** here and should not be moved here: they make claims the code has to
keep true, so they change with the code.

`SitePage.slug` is a `choices` field (`about`, `daily-legend-races`, `pvp-guides` and
`carat-income-guide`), and `SitePageAdmin` refuses add and delete. A page's text only
shows because the frontend draws it, and that is code; adding a page is a new choice, a
seed file and the frontend code that reads it, never an admin action. The carat income
guide's row is a leftover: its page was removed on 2026-10-13 and nothing renders it.
`FaqCategory` and `FaqItem` are fully editable: an item's `slug` is its deep-link anchor on the FAQ page and is
`unique` across the whole FAQ, so a link never needs to know the category.
`FaqItem.show_on_homepage` is what the homepage teaser reads; the frontend shows
however many are ticked, in FAQ order.

Why typed models and not a generic key/value table: the same reasoning as
`CalculationConstants`. Real forms, ordering fields, the homepage flag, and no
stringly-typed lookups on the client. Why markdown and not HTML: the site
already rendered markdown, it is plain text in the database, and react-markdown
does not render raw HTML by default, so a row can never put script on the site.

**The seed runs once.** Migration `0058_site_content` creates the tables and
then `get_or_create`s the rows from `calculatorapi/data/site_content/`
(`about.md`, `carat-income-guide.md`, `faq.yaml`) through
`calculatorapi/site_content_seed.py`; `0074` and `0085` add the Legend Races and PvP
guides intros the same way (`seed_page()`). From then on the database owns the text;
editing a seed file changes what the *next* fresh database starts from and
nothing already deployed. That is the opposite of the changelog's arrangement
above, on purpose: patch notes describe the code, these pages do not.

All three are in `public_payload_cache._IRRELEVANT_MODELS`, since they have
their own endpoint and are absent from `/calculator-data`.

### `CharacterNicknames`: search-only names for a character

`notes/character-nicknames-plan.md` (`0177`). One record per character: `character_id` (the
game's 4-digit id, unique, no foreign key since there is no character table; an uma's is
`game_id // 100`, a card's is its own column) and `names`, one nickname per line. `clean()`
trims each line, drops blanks and repeats ignoring case, and holds a line to 60 characters and a
record to 30. Typed by the team by hand in Admin view (the admin bar on a character's
Encyclopedia page), the Django admin or the Lab; never imported, and a character nobody typed
for has no record. **Never shown**: it travels only as the `character_nicknames` map on
`/pvp-catalogue` and `/calculator-data` (`CharacterNicknames.as_map()`), which search matches.
Content (`CONTENT_MODELS`, tier A, in the Lab's Characters group), in the catalogue cache's
`_RELEVANT_MODELS`, and not in `_IRRELEVANT_MODELS`, so a save drops both payloads.

### `Skill` is imported, and "versions" are a group, not a table

Every `Skill` row comes from `manage.py import_game_data` reading the committed snapshot,
which creates missing skills and overwrites the game-owned columns on every run. The two
editor-owned columns are `image` and `admin_comments`. `image` is set in bulk by
`manage.py link_skill_images` from `icon_id` (a few dozen generic icons cover every skill, hosted on
the Space under `skills/<icon_id>.png` by `scripts/fetch_skill_icons.py --upload`); a
hand-picked image survives re-runs because the linker only fills empty ones.

"Is this the gold version of something" is answered by `group_id`, `tier` and `rarity`,
which the game itself uses: the white (○), gold and penalty (×) versions of one effect share
a `group_id`, and `tier` says where in the group this row sits. **`tier` alone never says
the colour.** The common group is a ○ at 1 and its gold at 2, but 58 groups (most green
skills, and the Straightaways / Corners whites) hold a second WHITE at 2, the ◎, and twelve
of those put their gold at 3 (Right-Handed ○ / ◎ / Demon). `rarity` is the colour. No card
or uma teaches a ◎ in the game data, and a team treats a ○ and its ◎ as one skill (owner,
2026-10-16): the team builder's search and its "on your team" count both do. The admin's read-only "Versions" column lists
the siblings. `evolves_from` is the other relationship, for evolved skills: see
"Evolutions" below.

**A skill's family is derived from those two columns, never stored.** `skill_families()`
(`models/skill.py`) answers "the other versions of these skills" for many skills in one
query: the rows in the same group, plus the evolutions of that group (and an evolved
skill's base group), minus the × penalty row, minus anything not on global.
`Skill.version_label` is the label a picker or a chip shows (`○ white`, `◎ white`,
`◎ gold`, `evolved`), its colour read from `rarity`. The PvP guide stores ONE row per effect, pointing at the version the author
named (the sheet tiers the white and gold separately when their usefulness differs), and
the API sends the rest as `versions` (`api-reference.md`, `GET /pvp-guides`). A stored link
would be a second truth that goes stale the day the import adds a version; this one picks
up an evolved skill the day it is on global.

`UmaSkill` records which outfit carries which skill and how (`source`), unique on
`(uma, skill, source)`. `level` is one nullable column with a per-source meaning: the
awakening rank for `awakening` rows, the star count a unique applies from for `unique` rows
(so a ★1/★2 outfit has two `unique` rows, at 1 and at 3), null for `innate`. The import adds
rows and updates a level but never deletes, so a row an editor adds by hand survives.
Edited as an inline on the uma's admin page.

`SupportCardSkill` does the same for support cards, unique on `(support_card, skill,
source)`: `hint` rows come from the game's own hint table in the snapshot, `event` rows from
the JP game server's per-card lists (`scripts/convert_jp_support_events.py` writes
`support_events.json` into both snapshot folders; the mdb has no clean table for them). A hint
listed under two hint groups is one row. Edited as an inline on the support card's page.

`description` is the game's own text and is what a page should show by default;
`description_detailed` is gametora's fan translation with the concrete numbers, imported
only when `--gametora skills.json` is passed, for a future "detailed" toggle. It has never
been imported, and stays that way until the user confirms gametora's text may be used.

**Where a skill is: `availability`, stored (since 2026-10-23).** `global` exactly when
the skill is in the global client's skill table, `announced` when the global client has
only its official English text, `jp` for a JP-only skill. Import-owned and read-only in the
admin (column and filter). It used to be derived from the text (an English description
meant on global); it became a column when the JP snapshot came in, because a JP-only skill
can carry English too (a translation, or a name an editor filled in early).

**A defined skill waits for its version (owner, 2026-11-28).** The CDN holds upcoming game
data days before release, so a snapshot can define skills that aren't out yet (10008800
defines 253, 236 of them evolved). `Skill.global_since_version` (migration `0152`) is the
Global version whose snapshot first defined the skill, stamped once by the import from
`meta.json`'s `cdn_version`; null for every skill defined before 2026-11-28. While it is
newer than the version marked live in `GameDataVersion`, the import stores the skill as
`announced`, so it reads "Coming to global" and an evolved one stays out of `on_global_q()`.
"Mark live" flips them in one update (`game_data_versions.apply_live_version`; marking an
older version rolls back). With no live version recorded, nothing is held. A release-date
rule like the cards' was measured first and rejected: released outfits already teach 232 of
those 253 through the JP evolution links, and 156 Global skills have nothing teaching them.

**Two rules say where a skill may appear**, both in `models/skill.py`. **`shown_q()`**
(`Skill.objects.shown()`), the wider one, is any skill with a name: global's, UmaTL's or the
Japanese one. The Skills list, the Encyclopedia, the guide's skill prefetch, its `[[mentions]]`
and the recommendation FK's `limit_choices_to` read it (the FK by reference, so the migration
holds no copy). **`on_global_q()`** (`Skill.objects.on_global()` / `.not_on_global()`,
`Skill.is_on_global`) is what counts as in the game on global: on global; or announced and not
evolved. The team builder's catalogue, a skill's "other versions", the track greens and the
course map read it, and so does a guide for a reader without early access
(`pvp_guide_editing.sees_jp_only_skills`), who sees no other skills there. The admin filter
titled "shown to players" is this second rule.

**Announced skills count (2026-10-16).** The global client ships the official English
name and description of upcoming skills before it defines them (388 on 2026-10-14: the
next months of uniques and their inherited copies, new general skills, two evolved skills
per outfit, event bonus skills). The import makes rows of the uniques, inherited copies and
general skills, and of an evolved one once the JP snapshot defines it, so the PvP guide writers
can name skills for CMs that are not out yet. An announced row takes the JP snapshot's exact
structure (icon and cost included) on every run. Only when JP lacks the id does it have no
`icon_id` and no `cost`, with `rarity`, `group_id` and `tier` guessed from the id and name
(`import_game_data.guessed_structure`) and written once, so an editor's correction sticks. The
day the client defines the skill, every column becomes the game's and `availability` turns
`global`. An announced EVOLVED skill is outside `on_global_q()`: global
names every outfit's evolutions long before it has evolution, and a gold skill's "other
versions" would list them as if they were in the game.

**Three text slots, global first** (owner, 2026-10-16): `name` / `description` hold
global's English, `translated_name` / `translated_description` UmaTL's, `jp_name` /
`jp_description` the JP client's (admin only). A player reads `shown_name` /
`shown_description` (global's text if any, else the translation, each field on its own; a
name with neither is the Japanese one, shown in Japanese, owner and a teammate 2026-11-12, and
a description with neither stays blank, the readable "when / does" text standing in);
the admin labels a row `admin_label` (the shown name, else the Japanese). `SkillAlias`
keeps every other name a skill answers to: its older names, so a `[[mention]]` that used
one still resolves, and **GameTora's name** for it, so search finds a skill by the name
players know it by (owner and a teammate, 2026-11-12). Aliases are searched, never shown,
and the import only ever adds them.
`effects` holds the game's raw effect numbers (see the snapshot section).

**Evolutions.** An evolved skill (rarity 6) points at its base through `evolves_from`. An
outfit's evolution is an `evolved` `UmaSkill` row (`level` = the awakening rank, 3, 5 or
7), at most one per skill (`one_outfit_per_evolved_skill`); a training scenario's has
`Skill.evolution_scenario` instead. What unlocks it is `SkillEvolutionCondition`, one row
per requirement, hung off the evolved skill (the one place all three kinds share), with
the raw numbers and the text in the same three slots. JP data and UmaTL text reach these
columns through the import (`import_game_data`, whose docstring has the per-skill
precedence). An outfit evolution's base comes from the rank rule (the outfit's one gold
skill at that awakening rank, owner-approved 2026-10-23), written only while empty.

**Readable conditions and effects are built in code, never stored**
(`calculatorapi/skill_text.py`, since 2026-10-23). `describe(skill)` turns `effects` (each
slot with its own precondition and condition) into phrases: "When" as `{"all", "any"}`
(clauses every alternative shares, then the alternatives), "Only after" for a
precondition, the effects with units, duration and cooldown, and `wit_check` from
`Skill.activate_lot`. Its phrase tables hold only meanings verified against global's own
English descriptions; anything else is returned as the game's code, flagged `raw`. 79% of
the skills players can see read in full (2026-10-23). The parser is
`skill_conditions.py`, shared with "Fill track green skills". The Skill admin shows the
result ("In plain English") with "Where it comes from".

**`SupportCard.global_release_at`** is import-owned too: the game's `start_date`, Global's launch
for a card the client dates before it (every launch card reads JP's 2021-02-24), stored even
when still ahead (the client's JP-only cards read 2099), NULL for a card the global snapshot
doesn't hold. `Uma.global_release_at` (`0135`) is the same for an outfit, from its first gacha or main story reward.
Both are half of "on global" (below), and the card's also feeds the Collection's Release date
sort, since 172 Global cards sit on no banner; the API shows it only once it has passed. **It is
never selector eligibility**, which stays derived from JP banner dates (`eligibility.py`): a card
on no banner staying unknown there is what keeps it out of selectors, so it never reaches
`/calculator-data`.

**"On global" means released on global** (owner, 2026-11-14), decided by one module,
`calculatorapi/global_release.py`, when a page is served: an outfit or card is out once a
CONFIRMED global banner for it has started (a predicted date never counts), or once its
import-owned `global_release_at` has passed (the game's own date: a card's `start_date`, an
outfit's first gacha or main story reward, either possibly still ahead; None when the global snapshot doesn't hold
it). The banner half needs no snapshot refresh; the date half is what releases the launch
roster and every card on no banner. Every `on_global` the API sends (Encyclopedia, skill
pages, guides, the PvP catalogue) reads it, and the catalogue ships skill links for released
outfits and cards only. Until `0135` it was a stored `is_on_global` meaning "in the global
client", which ran ahead of the game and, with a stale snapshot, behind it.

**`SupportCard.is_placeholder`** (`0121`, owner 2026-10-27, a team ask): a
stand-in for "your best SSR Speed card" in a shared team. The 21 rows (R, SR and SSR of each
type, made-up game ids `11000`-`37000`: rarity digit, then type) were added in the admin and
ticked by `0121`'s fill step. The catalogue sends `placeholder`; the team builder treats one
as always out, skips the uma-clash rules for it, and a deck may hold it twice (the
`unique_pvp_deck_card` constraint went in `0121`; `pvp_teams.check_deck` checks repeats).
Placeholders teach no skills and stay out of any ranking or team analytics. Guides don't use
them: a guide's "Any Wit" slot already says that.

**`Uma.is_placeholder`** (a team ask) is the same for an uma: a stand-in ("NPC uma")
for a team slot when any filler will do. The row is made by hand (`content-editing.md`, "The
stand-in uma"), with no game id, so she has no character, aptitudes or skills, and shows once
she has a picture. She departs from the cards in one way, on purpose:

- **She is not in the lists of umas.** `Uma.pickable()` and so `trainees()` leave her out, and
  the catalogue sends her under its own key, `placeholder_umas` (`Uma.placeholders()`). Some
  twenty places read `umas` (favourites, the Collection, the Encyclopedia, mentions, guides);
  only the team builder asks for her. `Uma.kind` is `placeholder`, so whatever refuses a casual
  outfit or an NPC (parents, Team Trials) refuses her too.
- **Teams and the runs copied from them may hold her twice**, so `unique_pvp_team_uma` and
  `unique_pvp_run_uma` are gone and `pvp_teams.check_lineup(placeholders=True)` checks repeats.
  Code that keys a team by uma must allow for it. She has no parents, no veteran, and nobody
  "lost to" her.
- **Nothing counts her**: Rankings drop her and her deck (the umas beside her still count), and a
  gallery post shows no Finals win or win rate of hers.

### `GameDataVersion`: which game data version is live

One row per version the daily masterdata check has seen on the game's CDN
(`models/game_data_version.py`, migration `0150`). The CDN can't say which version the game
runs, and staged versions sit there days early, so **live is a person's choice**, made with
the admin's "Mark live" action. The check (`scripts/masterdata_check.py`) makes a Global
snapshot PR only from the live version. JP has no Mark live: its token names the build JP is
running, so any new build gets a PR. `master_size` / `master_hash` are the CDN manifest's, and
change on a revision (`revised_at`). Constraints: unique (`region`, `version`); at most one
`live` row per region. `mark_live()` also moves the previous live row, and any `new` row
below it, to `old`, and releases (or, going back, holds) the skills that version first
defined (`Skill.global_since_version`, above). Ops state, not content: PRIVATE in `content_snapshot`, ignored by the
payload cache.

### `AdminChange`: the admins' change trail

One row per write an admin makes, whichever admin made it (`models/admin_change.py`,
migration `0156`; `notes/admin-mode-plan.md`, Design 5). The import tools (the Patreon sync and
CSV, Import courses, Link courses) leave none yet; the `import` source is kept for them.
Who (`actor`, SET_NULL, shown by handle at read time), when, where from (`source`: `site`, `django`, `import`), which record
(`content_type` + `object_id`, and `object_label`, what it was called then), what (`action`:
`add`, `change`, `delete`, `revert`, or an admin action's name), and the values: `before` /
`after` for the record's changed fields (the whole record on an add or a delete) and `rows`
for the inline rows the same save added, changed or removed, each kept whole on its side.
`batch` groups one batch's rows; `reverts` points an Undo at the row it put back;
`undo_blocked` says why Undo is not offered (always on a delete).

Every Django admin save writes one through `site_admin/django_admin.ChangeTrailMixin`, which
`CalculatorAdminSite.register` mixes into every app model's admin; Django's `LogEntry` is
still written beside it. Only this app's tables are recorded. **For a record that is not
content** (tier B or C, `site_admin/tiers.py`), a row keeps field names and on/off values
only, and its label is neutral ("User #93"): no email, handle or name is ever copied in.
`gallery.erase_users` (account deletion and `purge_user_pii`) blanks the rows about an
account down to its id. PRIVATE in `content_snapshot`, ignored by the payload cache.


### `SourceNotes`: where a record's facts came from

An abstract model (`models/source_notes.py`, migration `0157`) under `BannerTimeline`,
`ChampionsMeeting`, `LeagueOfHeroes` and `StoryEvent` (the event rows, since the Carat Data
Sheet rework), so all four carry the same four fields: `jp_link` and
`global_link` (where each server announced it), `extra_links` (a list of `{label, url}`,
http(s) only, at most 20: `validate_extra_links`) and `editor_notes`. Editors' data: edited in
the Django admin's "Sources and notes" section and its "Sources" list column, and on the site;
**never on a public route** (each public serializer lists its fields, and
`test_site_admin_engine.SourceNotesTests` pins `/calculator-data`).


### `AttentionDismissal`: "Mark as fine"

One row per record an editor marked fine on one needs-attention check (`models/attention_dismissal.py`,
migration `0158`; the checks are `site_admin/attention.py`): `check_key` (never `check`, which
would shadow `Model.check()`), `object_id` (the record's id, or a game id for the "missing from
the game files" checks), `label` (the record's name then, content only), `dismissed_by`
(SET_NULL, shown by handle at read time) and `dismissed_at`. One per check and record
(`attentiondismissal_once`). The row leaves that check's count; deleting it is the Undo.
PRIVATE in `content_snapshot`, ignored by the payload cache.

### `LabScript`: the Lab's shared scripts

One row per script an editor saved in the Lab for the team (`models/lab_script.py`, migration
`0167`; the routes' rules are `site_admin/lab_scripts.py`): `name` (80), `kind` (`script`, run
when an editor presses Run, or `check`, run read-only when Checks opens), `source` (the text,
20,000 characters at most), `saved_by` (SET_NULL, shown by handle at read time), `created_at`
and `updated_at`.

- **The server stores the text and never runs it.** A script runs only in the browser of
  whoever opens it, in the Lab's cage, and what it proposes waits in Review.
- **The same shape as `AttentionDismissal`**: the editors' tooling, PRIVATE in
  `content_snapshot`, ignored by the payload cache, no Django admin page, written by its own
  gated routes. It is NOT a tier A table, so the Lab's snapshot, the generic
  `/site-admin/<resource>` routes and the change trail never see it. A save leaves no
  `AdminChange` row: the row itself is the only record, and an overwritten or removed script
  is gone.
- **`saved_by` is set by the server on every write**, so it always names whoever wrote the
  stored text. Only that person or a superuser may change or remove a script (a `check` runs
  in every editor's browser without anyone pressing Run).
- The caps are validators on the model, checked with `full_clean()`: there is no serializer.
  `lab_scripts.CAP` (200) bounds the rows.
- Account deletion and `purge_user_pii` clear `saved_by` (`gallery.erase_users`); the script
  stays.

## The game's master database (`master.mdb`) and the committed snapshot

The skills work imports from the global game client's own database rather than a fan
site. The Steam client keeps it as a plain SQLite file that it re-downloads on every
update (`.../AppData/LocalLow/Cygames/Umamusume/master/master.mdb`, about 18 MB, English
text, global content only). `scripts/extract_master_snapshot.py` reads it and writes the
slice this project needs to `scripts/data/master_snapshot/*.json`, which **is committed**;
the mdb never is. `manage.py import_game_data` reads the JSON, so an import is reviewable
as a diff and reproducible on a machine without the game. `meta.json` records the mdb's
size and modification time and every file's row count.

The same file is on the game's public CDN, so no install is needed:
`extract_master_snapshot.py --cdn-version N` downloads version N's mdb
(`scripts/cdn_masterdata.py`, which also documents the manifest format) and records
`cdn_version`, `cdn_master_size` and `cdn_master_hash` in `meta.json` in place of the
modification time. The size and hash are the CDN manifest's own, so a later check can tell
a revised mdb from the committed one without downloading it. The CDN has no listing and
doesn't say which version the game runs: a version number is always a person's choice.

The tables the extractor reads, and the two places the schema is not what it looks like (row counts
are from early extracts; `meta.json` has the current ones for the files it counts):

| Need | Table | Notes |
|---|---|---|
| skills | `skill_data` (718 rows) | `rarity` 1 white, 2 gold, 3/4 the pre- and post-★3 uniques of a ★1/★2 character, 5 unique, 6 evolved. `group_id` groups white with gold; `group_rate` is the tier (-1 the × penalty version, 1 the ○, 2 a ◎ white or the gold, 3 the gold above a ◎; `rarity` says which colour). `icon_id` is one of a few dozen generic icons. `condition_1` is the activation condition, kept verbatim, and so are the effects (`effects`: per condition slot, the duration, cooldown and up to three `ability_type` / value / target rows, in the game's raw units; durations ÷ 10,000 = seconds). `activate_lot` 1 = a wit check before it fires |
| skill text | `text_data` cat 47 (name), 48 (description) | keyed by skill id; every skill has both. The text runs ahead of `skill_data`: names and descriptions of skills the client does not define yet go to `skill_text_ahead.json` (id, name, description; 388 on 2026-10-14) |
| skill point cost | `single_mode_skill_need_point` | absent for every unique, every evolved skill and about 20 white/gold ones, so nullable |
| uma outfits | `card_data` (105, of which 2 are tutorial variants above id 9,000,000, skipped) | `default_rarity` is the initial star count; `running_style` 1 front, 2 pace, 3 late, 4 end; `talent_*` are the growth bonuses in percent |
| per-star stats and aptitudes | `card_rarity_data` (334) | one row per outfit per star. `speed`..`wiz` are the base stats at that star; `max_*` is the cap (1200 everywhere); `proper_*` aptitudes on the game's 1..8 scale (G F E D C B A S). **`skill_set` is not a skill id**: it keys the `skill_set` table, whose `skill_id1` is the unique skill that star carries |
| innate and awakening skills | `available_skill_set` (721) | keyed by `card_data.available_skill_set_id`; `need_rank` 0 innate, 2..5 the awakening level (up to 7 in JP's) |
| outfit text | `text_data` cat 4 (full), 5 (title), 6 (character name by character id) | |
| support cards | `support_card_data` | `rarity` 1 R, 2 SR, 3 SSR; `command_id` is the training command, named by `text_data` category 55 and read from there by the extractor (101 speed, 102 **power**, 103 **guts**, 105 **stamina**, 106 wit: not stat order), and 0 with `support_card_type` 2 friend / 3 group |
| group card members | `support_card_group` | one row per (`support_card_id`, `chara_id`): every uma a group card stands for. `support_card_data.chara_id` files the card under just one of them (Team Sirius under Special Week). Written as names (`text_data` category 6), because the team builder's deck rules match cards to umas by name |
| support card hints | `single_mode_hint_gain` (2063) | **keyed per card by `support_card_id`**, not by the card's `skill_set_id` (several cards of one character share that as `hint_id`, with different rows each). `hint_gain_type` 0 rows are skills (`hint_value_1`); type 1 are stat hints, skipped. The cards with none are friend, group and Haru Urara cards |
| support card text | `text_data` cat 75 (full), 76 (title), 77 (character) | |
| the game's banners | `gacha_data` (187), `gacha_available`, titles in `text_data` cat 26 | `type` 1 tutorial (left out), 2 guaranteed ticket, 3 normal, 5 paid once; `card_type` 1 uma, 2 support; `recommend_order` above 0 marks a rate-up, which on a banner with no feature is the whole ★3 pool. Written to `gachas.json`, global only. The pools of the normal banners and JP's "10 Select 2" (type 12) go to `gacha_pools.json`, both clients ("Banner pools") |
| sparks | `succession_factor` (1,205), names in `text_data` cat 147 | keyed by `factor_id`, which a veteran's export uses. `rarity` is the stars (1..3); `factor_type` the kind: 1 stat (blue), 2 aptitude (pink), 3 unique (green), 4 skill, 5 race, 6 scenario, 7 carnival. Written to `sparks.json`, global only |

What the ids encode, which the import asserts on: an outfit id `100101` is character
`1001`, outfit `01`, so the character is `id // 100`; a support id's leading digit is its
rarity; a unique skill id embeds the character (`100011` is Special Week's base outfit,
`110011` her second, `120011` her third), and a ★1/★2 character carries a rarity-3 unique
(`10271`) until ★3, when the rarity-4 one (`100271`) replaces it. `card_skills.json`
therefore lists two `unique` rows for those outfits, with `level` the star at which
each first applies.

**Awakening ranks 6 and 7** (since 2026-11-17, the team board post "Awakening Level 6 and
7"): JP raised seven outfits' awakening cap to 7 (Special Week, Silence Suzuka, Tokai Teio,
Mejiro McQueen, El Condor Pasa, Mihono Bourbon, Nakayama Festa, as of JP version 10021510). A global
outfit otherwise takes its skill rows from global's files only, which stop at 5, so
`game_data_sources.jp_awakening_ahead` adds JP's awakening rows at the ranks global lacks
for that outfit, and never a rank global has. The skills are JP-only, so the pages tag them
and the team builder (global skills only) leaves them out; when global adds the ranks, its
own rows match. If global fills a rank with a DIFFERENT skill, the borrowed row is removed
(`game_data_sources.jp_awakening_superseded` and `superseded_uma_skills`): the one
junction row the import ever deletes, and only one matching JP's row exactly, so an editor's
own row stays. An outfit JP raises later arrives with the next JP snapshot.

Support card **event** skills are not in any clean table (they come from story choice
data), but the client asks the server for each card's list, and a teammate captured those
answers from the JP server on 2026-11-14 (`support_skill_lists.json`, 568 cards).
`scripts/convert_jp_support_events.py <capture>` turns it into `support_events.json` in
both folders: a global card keeps only skills global's snapshot knows (5 rows of skill
202992 dropped), a JP-only card keeps all of its own; 695 global and 856 JP-only rows.
Ids only. Until 2026-11-17 these came from gametora's card pages
(`fetch_support_events.py`, retired); the capture covered every row gametora had and
six cards it missed.

`scripts/check_against_gametora.py` is the other use of gametora, and it stores nothing:
`--numbers` compares every snapshot card's rarity, stats, growth, aptitudes and support
type with their pages, and `--stale` lists cards whose global release date has passed but
which the snapshot lacks (so: launch the game, re-extract). Its first run, 2026-09-17,
found the extractor's hand-typed `command_id` table had stamina, power and guts rotated;
the extractor now reads the command names from the game (`text_data` category 55).

### Character colours (2026-11-17)

`chara_data.ui_color_main` and `ui_color_sub` are the two colours the game paints a
character's training screens in. `extract_master_snapshot.py` writes them to
`characters.json` in each snapshot (`extract_characters`: a row left at white is "unset" and
skipped, and anything that is not six hex digits stops the run), and merges both snapshots
into `calculatorapi/data/character_colours.json` (global's pair wins), the file the API reads
(`character_colours.py`). The Encyclopedia paints a character's pages and tiles with them.

They are a file and not columns because they belong to a CHARACTER, which has no row here,
and nothing filters or edits them. `test_character_colours.py` holds the file to the
snapshots and to plain hex. The JP half comes from the JP snapshot, which the
masterdata check refreshes (`scripts/masterdata_check.py`), so a character newer than it has
no pair until the next refresh; the page then wears the theme's accent.

### Banner pools: a snapshot file with no model (2026-12-27)

`gacha_pools.json`, in both snapshots, holds every normal banner's full pool (`extract_gacha_pools`), for
the planner's pull simulator. `calculatorapi/gacha_pools.py` reads it and `GET /gacha-pools/<kind>/<banner id>`
serves one.

- **Written as changes.** A pool is nearly the one before it, so each banner lists what joined (`add`, by rarity)
  and left (`drop`) since the last banner of its kind. `odds` is each rarity's chance out of 1,000,000 and
  `featured` the rate-ups with theirs; the rest of a rarity share what is left evenly, which gives the
  game's own numbers to 1 in 1,000,000. The API keeps the changes in memory (under 1 MB) and builds one pool
  a request.
- **The match to our banner**: the same kind and day (JP's, or Global's once it is confirmed) and exactly
  the same featured ★3s or SSRs. Global's pool wins where it has the banner. No match is no pool, never a
  guess. On 2026-12-27 it found 403 of the live site's 410 banners; the other seven are the two "(All)" rows, a
  banner that merges two of JP's, one waiting for its `rate_up_picks`, and three newer than JP's file.
- **A "10 Select 2" pool holds slots, not cards**: 301 and 302 at 0.75% are the player's two picks, 201 to 208 the
  eight left. The slots are dropped and the banner's own ten put in, matched by the day alone.
- **Nine JP uma banners give a ★3 on 4.5% of pulls** (`rarity_odds_id` 4001, Jungle Pocket's first) and a ★1 on
  77.5%. The featured ★3 is still 0.75%, so the planner's odds are right on them.
- The guaranteed SR of a ten-pull (`draw_guarantee_rarity`, `draw_guarantee_num`) has no odds in either file.

### Team Trials rules: a snapshot file with no model (2026-12-14)

`team_trials.json` in the global snapshot holds Team Trials' six rule tables, about 210 rows:
`team_stadium_raw_score` (each score line, named by `text_data` 140 and 141 on the row's own
id), `team_stadium_score_bonus` (named by 148), `support_card_team_score_bonus`,
`team_stadium_evaluation_rate`, `team_stadium_rank` and `team_stadium_class`
(`extract_team_trials`). `calculatorapi/team_trials_rules.py` reads the file once per process
and `GET /team-trials/rules` serves it whole.

**It and `affinity.json` are the two snapshot files the API serves whole, with no import
and no model** (`gacha_pools.json` and `trainings.json` have none either, but the first goes out one banner at
a time and the second is joined with a file of ours). Every
other game table goes `master.mdb` → snapshot JSON → `import_game_data` → a model. These are
only ever read whole, by one page, and never joined to anything, so a model each would be
five models, five admin decisions and a migration for no query anyone runs. The cost is a
second way for game data to reach the site, so the file sits beside the other snapshots, is
written by the same extractor and is refreshed by the same daily check. If a later feature
needs to query a row, promote that table then.

`affinity.json` (2026-12-17) is the second, for the same reasons: the relation groups with their
points and members (`succession_relation`, `succession_relation_member`), the three bands
(`succession_relation_rank`) and every win saddle with its group, type and first race's grade
(`single_mode_wins_saddle`), written by `extract_affinity` and served by
`GET /team-trials/affinity`. The Team Trials planner adds a lineage's affinity up from it; what
is confirmed about that sum is in `notes/affinity-notes.md`.

**A Team Rank step's name is not in the game's database.** It is drawn into the step's icon,
so `TEAM_RANK_NAMES` in the extractor is a hand list of 75, read off the icons. A step the
game adds later comes out with `name: null`; add its name to the list once its icon has been
seen. A test holds the list to the committed file.

### What a training gives: two files and no model (2026-12-30)

Compare's Training table needs what each training gives at facility levels 1 to 5, before any card
(`notes/card-compare-plan-2.md`). `calculatorapi/trainings.py` joins two files once per process, and
`GET /encyclopedia/card-effects` sends the result as `trainings`:

- **`trainings.json` in the global snapshot: levels 1 and 5**, from `single_mode_training_effect`
  (`extract_trainings`; `result_state` 2, `sub_id` 1), with each scenario's start and full name. The game has a
  row for level 1 and one for the summer camp, and a camp trains at level 5. The daily check refreshes it.
- **`calculatorapi/data/training_levels.json`: all five levels, checked in by hand**, with the short name the
  page shows. Only 2 to 4 are read from it. Its 1 and 5 are held to the snapshot by a test, so a game update
  that moves a number fails there.

**Levels 2 to 4 can't be worked out from the ends.** URA's Guts goes 8, 9, 10, 12, 13 where every other
training's own stat climbs by one, and Guts training's second stats don't climb alike. So a scenario with no
levels checked in isn't served, and the same test names it. **When a scenario comes to Global**, add its five
levels and a short name (words from its own title) to `training_levels.json`. Nothing on the web changes.

### The JP snapshot and the UmaTL slice (2026-10-23)

JP is about three and a half years ahead of global, so its database holds the skills,
outfits, cards and skill evolutions global hasn't released. Nobody on the team runs the JP
client: since 2026-12-01 the daily masterdata check reads JP's data from its CDN and opens the
snapshot PR. Before that it arrived as a teammate's **CSV export** of a JP `master.mdb` (626
tables; the first, received 2026-10-23, holds JP game data of 2026-10-02), and that route still
works by hand, all from `backend/`:

```bash
python scripts/jp_export_to_mdb.py <export folder> /tmp/jp/master.mdb   # rebuild the SQLite file
python scripts/extract_master_snapshot.py --region jp --mdb /tmp/jp/master.mdb
python scripts/fetch_umatl.py                                           # after the JP snapshot
python scripts/fetch_gametora_skill_names.py                            # any time
```

**From the JP CDN**, what the daily check does (`backend/docs/development.md`); by hand,
`--cdn-token <build:token> --keep-icons` in place of `--mdb` (the current token: `python scripts/cdn_masterdata.py jp-check`). `meta.json` then
records `cdn_version`, `cdn_token` and the master entry's size and hash.

**From a shared `master.mdb`** (a teammate's, on Drive since 2026-12-01, `Output/Masterdata/JP/`),
the rebuild step is skipped and the extractor reads the file as it is:

```bash
python scripts/extract_master_snapshot.py --region jp --mdb <folder>/master.mdb \
    --skill-icons <folder>/skill_data_processed.csv
python scripts/fetch_umatl.py                                           # as before
```

On 2026-12-01 the new folder held no `skill_data_processed.csv`: the one used was the copy
in the teammate's old `masterdata` folder, updated that same day. Download both files
yourself; wherever the CSV comes from, the extractor's check below decides if it fits.

- `--skill-icons` is what the rebuild used to do for icons. JP's `skill_data` leaves
  `icon_id` at 0 on some released skills (227 on 2026-12-01); the teammate's
  `skill_data_processed.csv` is the same table with those filled in. The extractor fills
  only an icon the mdb leaves at 0, and refuses the CSV unless it has the same skills and
  every other value matches, so a CSV from another day's data can't slip in. Without the
  option those skills come out with icon 0: check `skills.json` before committing.
- **A JP skill can have three effect slots** (global's table has two). The first is 100751
  (2026-12-01), whose three parts fire one after another. Its entry in `skills.json`
  carries `precondition_3` / `condition_3`, written only on a skill that fills the slot,
  and the import pairs each slot with the condition at its own position. The extractor
  stops on a shape it hasn't been taught (a slot 4, or a slot with no slot before it).
- `jp_export_to_mdb.py` (the CSV route, still there for an export that comes as CSVs)
  recreates every table with its declared column types (from the
  export's `masterdata_schema_and_previews.json`), so ids come back as integers, and
  checks each table's row count against the export's catalogue.
- `--region jp` writes the same files as global to `scripts/data/jp_snapshot/`, in
  Japanese, plus `evolutions.json` (global writes it too, 240 outfit evolutions so far, but
  the import reads JP's). **Ids are shared
  between the clients**: every global skill exists in JP under the same id, and that is
  how the import matches them. JP's numbers are not always global's (over a hundred shared
  skills have different conditions), so for anything on global, global's values win.
- `evolutions.json` has three kinds. `outfit` (`skill_upgrade_description`): one outfit's
  evolution at awakening `rank` 3, 5 or 7. The game stores **no base skill** for these.
  `scenario` (`skill_upgrade_speciality`) and `succession` (`skill_upgrade_succession_skill`)
  name theirs (`base_skill_id`). Every evolution carries its unlock conditions
  (`skill_upgrade_condition`, joined on the evolution row's own `id`, which for a
  succession row is not the skill id), each with its text from `text_data` category 290.
  The global client already ships the official English for many of those conditions, ahead
  of the evolutions themselves: `master_snapshot/evolution_condition_text.json`.
- `fetch_umatl.py` saves the slice of **UmaTL**'s English translation (`UmaTL/hachimi-tl-en`,
  `localized_data/text_data_dict.json`) the JP snapshot needs: categories 47, 48, 290,
  5 and 76 (outfit and card titles), 155 (unique effects) and 28 (race names),
  to `scripts/data/umatl/` with the pinned commit (`meta.json`) and `ATTRIBUTION.md`. UmaTL
  is not openly licensed: attributed use only, credited wherever its text shows. Its text
  ranks below global's official English, always.
  **An entry UmaTL drops is kept** (2026-12-27): on 2026-12-06 it removed 51 support card
  titles whose text was exactly the JP game's own title, already in English, so nothing was
  being translated. Nothing falls back to `jp_title`, so 23 of those cards would have shown
  no title at all. `meta.json`'s `kept` names the last commit that had each kept entry, and
  `ATTRIBUTION.md` says they are older than its commit. `--drop-vanished` lets them go.
- `fetch_gametora_skill_names.py` saves **GameTora's English skill names** (from
  `gametora.com/loc/umamusume/skills.json`, `id` and `name_en` only) to
  `scripts/data/gametora/`. The import makes each one a `SkillAlias` when the skill doesn't
  already answer to it. **The site never displays GameTora's text** (owner and a teammate,
  2026-11-12: their loc files read as meant for projects that don't compete with GameTora),
  so only the names are kept, and only for search.
  The file mirrors theirs, a dropped name included: aliases are only ever added, so the live
  site loses none.
- **Both are refreshed by the daily check** (`scripts/translations_check.py`,
  `docs/development.md`), in a PR of their own; UmaTL's also inside each JP snapshot PR.

**What the JP snapshot gives an outfit or card global doesn't have** (since 2026-11-12, for
the Encyclopedia): an outfit takes its running style, aptitudes, base stats, growth and
`star_stats`; a card its `card_type` and `character_id`. Each only after the same English
name check as its skill links, and never once the id is in global's snapshot. **Never
`Uma.rarity`** (it feeds `is_three_star`, so selectors and rate-up odds: an unreleased
uma's stays blank or hand-set) **and never the English `title`**. Every outfit and card the
JP snapshot holds, global ones included, takes `jp_name` and `jp_title`, and UmaTL's English
title in `translated_title` (shown only while `title` is blank: `shown_title`; since
2026-11-14). The pages mark the JP-only facts as the JP game's, liable to change on global,
and credit UmaTL wherever its text shows.

**Career objectives** (`master_snapshot/objectives.json`, since 2026-11-12): each character's
goals on the default route, from `single_mode_route` / `single_mode_route_race` (`target_type`
1; the scenario's finals are left out). A race goal names its race through
`single_mode_program` and `text_data` 28, with the grade code and the placing needed. The other
two kinds are kept as the files give them (`condition_id`, `value_1`, `value_2`). The import
writes a character's list to each of her outfits (`Uma.career_objectives`);
`calculatorapi/career.py` words the race goals, a fan count (kind 3: `value_1` fans by that
turn) and placings in G1s (kind 2 with `condition_id` 100: `value_1` the placing, `value_2` how
many races), as a teammate read them off the game on 2026-11-12, and counts the rest. A kind 2
goal for a lower grade means that grade or higher, and a placing of 1 is a win (a teammate,
2026-11-13): 300 reads "at G3 or higher" and 700 "at Pre-OP or higher", the only two codes
in the files; any other stays unworded. The file was added with `--only objectives.json`,
which writes one file from a newer mdb without refreshing the others. Since 2026-11-14 JP's
routes come too (`jp_snapshot/objectives.json`) for the characters
global doesn't have: each race goal carries its `race_instance_id` (the same id in both
clients), and the import names it from global's `race_names.json`, else UmaTL's (the goal is
marked `translated`), else leaves it blank and counted as hidden. Global's route wins for a
character it has. notes/encyclopedia-jp-fills-plan.md.

**Support card effects** (`master_snapshot/support_effects.json` and `jp_snapshot/support_effects.json`,
since 2026-11-12): each card's `support_card_effect_table` rows, kept as the game states them (an
effect's value at SOME of the levels 1, 5, 10 ... 50), and its `support_card_unique_effect` row
(the unlock level, up to two typed effects, and on global the game's own sentence, `text_data`
155). The import writes them to `SupportCard.effects` and `SupportCard.unique_effect`, global's
when the global client defines the card, else JP's. `calculatorapi/support_effects.py` works out
the value at every level (a straight line between named levels, rounded down; nothing before the
first; flat after the last), which a teammate checked on 2026-11-12 at five levels of one SSR; the
module's docstring has the table. Effect names and help text are the game's English
(`master_snapshot/support_effect_types.json`, `text_data` 151 and 154), committed for the API as
`calculatorapi/data/support_effect_types.json` with each type's `format`: sixteen are confirmed (seven
from the teammate's screenshots, nine from their list of 2026-11-13), and every other type is sent as a plain number.
A unique effect's Friendship Bonus or Specialty Priority multiplies with the card's own instead of
adding to it (the teammate, same reply), so the page never sums the two and is told which apply
(`unique_effect.multiplies`). JP already has a type (32) the global client doesn't
name; an effect of an unnamed type is left out of the page until its name is extracted.

**The level a unique effect unlocks at is known only from Global's file** (since 2026-12-30). JP's file says
level 1 for every card, the ones Global has at 25 to 40 included. `support_effects.unlock()` decides it
when a payload is built, so the stored row stays a copy of the file and nothing needs a migration: a card without the
game's English sentence is taken to unlock at 30 (SSR) or 25 (SR), sent with `level_latest` (40 or 35),
the latest any Global card of its rarity does. The site shows no level for it, and marks as "est." a
number the assumption can change: at 0LB and 1LB only, since both levels are reached from 2LB. Once the import
brings the card's Global row, its real level is used and both marks go.

## `PatreonTier` / `PatreonSupporter`

The public thank-you list on the home page (`GET /supporters`). Since 2026-12-11 it
names a supporter ONLY by the display name on their linked site account, under one rule,
`NAMED_ON_SUPPORTER_LIST` (active, linked, a display name,
`CustomUser.show_name_on_supporters` on, not `publishing_blocked`); everyone else is
counted. The Patreon-side `display_name` below is admin-only. Two models: `PatreonTier` is the pledge ladder (`name` + a hand-set
`order`), `PatreonSupporter` is one person on it.

**This is the only table holding data about people who never signed up to this
site**, which is what shapes every decision in it.

**It holds a display name, an email, a tier, a pledge start date and Patreon's
opaque user id, and nothing else — keep it that way.** Patreon's members export
is a wide PII file: email, Discord handle, postal address, phone, charge
history, lifetime totals. None of that is needed to say thank you or to run the
admin.

Both import paths exclude the rest by construction rather than by filtering
afterwards:

- `admin_patreon_import.py` names the four CSV columns it reads (`Name`, `Email`,
  `Tier`, `Patron Status`) and drops the rest of the row before returning — there
  is no passthrough dict, so adding a field is a visible change rather than a
  silent one. `Email` is read but **not required**: an export predating the column
  still imports, leaving the field empty.
- `patreon_api.py` names the fields it requests (`MEMBER_FIELDS`), so the excluded
  data is never sent at all. Note this is the *only* thing excluding it: a creator
  access token automatically holds every v2 scope, so the token is capable of
  reading patron addresses and phone numbers and simply never asks. There are no
  scopes to leave unticked.

### `patreon_user_id` and `linked_user` — the join to a website account

The daily sync always knew **who is pledging**; `SocialAccount` always knew **who
is signed in**. Nothing joined the two, so no site feature could depend on a
pledge. These two fields are that join, and they are the whole of Phase 2.

`patreon_user_id` is Patreon's opaque id for the *person* — the same value
`SocialAccount.subject_id` stores when they sign in with Patreon. Storing it is a
deliberate exception to the paragraph above, on four grounds:

- It is **opaque**: it identifies nobody without Patreon's own database, exactly
  like the subject ids already held for every account.
- It arrives as a **relationship** (`include=user` → `relationships.user.data.id`)
  whose sideloaded resource is held empty by `fields[user]`. That fieldset names
  one throwaway boolean (`hide_pledges`) rather than nothing: an **empty**
  `fields[user]=` is an HTTP 400 from Patreon, and an absent one brings back the
  full default profile. `MEMBER_FIELDS` — the privacy boundary — did not change
  to get this id, and a test asserts that.
- The alternative was matching patrons to accounts **by email**, which would mean
  collecting an email from every site user. This id exists precisely to avoid that.
- It is **never serialized**, the same treatment as `email`.

`linked_user` is `OneToOneField(..., on_delete=SET_NULL)`. Deleting a site account
must not delete a supporter row — they are still a patron, they just have no
account here any more — and the same holds when they unlink by hand or
`purge_user_pii` runs. In every one of those cases the row survives with its
tier and `patron_since` intact. Identical treatment to a lapse.

**Entitlement is derived from these, never stored as a flag.**
`is_supporter = linked_user is set AND is_active AND tier is not None`, computed
per request in `calculatorapi/benefits.py`. A cached boolean would be a second
truth that drifts the moment a pledge lapses or resumes — invisibly, in the
direction nobody reports.

**CSV and hand-entered rows never get an id** and therefore can never be linked
to an account. That is a real limitation and the strongest reason to prefer the
API sync over the CSV upload.

**Backfill needs no data migration.** The first API sync after deploy matches
existing rows by name and writes the id in (`ids_filled` in the summary); from
then on that patron is matched the reliable way.

#### The raised limits

`benefits.LIMITS`, by tier order. A creator and staff have the Champion column; a tier added below
Junior gets Junior's numbers.

| Limit | Free | Junior (3) | Classic (2) | Senior (1) | Champion (0) |
|---|---|---|---|---|---|
| `plans` | 5 | 10 | 15 | 30 | 60 |
| `library_plans` | 5 | 8 | 10 | 15 | 20 |
| `posted_plans` (at any level) | 10 | 16 | 20 | 30 | 40 |
| `saved_posts` | 200 | 500 | 500 | 500 | 500 |
| `comment_length` | 500 | 1,000 | 1,000 | 1,000 | 1,000 |
| `note_length` (planner) | 1,000 | 2,000 | 2,000 | 2,000 | 2,000 |
| `pvp_note_length` (a PvP team's, a veteran's) | 1,000 | 2,000 | 2,000 | 2,000 | 2,000 |

**A lapse never deletes, hides, cuts or refuses what is there.** The person's own number is asked only
when something is added or lengthened (`benefits.full_at`, `benefits.too_long`, `note_limits.py`);
whatever reads a list, accepts a body that resends stored text or sizes a column uses
`benefits.highest_limit()`. Team Trials' own notes stay at 1,000 for everyone.

### `email` — admin-only, and why it is the exception

Patreon display names are not stable and not distinctive: a patron who renames
themselves imports as a *second* row beside the one they already had, and two
people can pick names differing only in punctuation. The email is the one value
in the export that is stable and unique per person, so it is what lets an editor
tell those rows apart.

Three things keep it contained, and all three are load-bearing:

1. **It is not on the wire.** `PatreonSupporterSerializer` lists its fields
   explicitly and `email` is not among them. `GET /supporters` is public and
   unauthenticated, so serializing it would publish every consenting supporter's
   address to anyone loading the home page. `test_email_never_reaches_the_public_endpoint`
   asserts this on its own rather than leaving it to the field-set check.
2. **It is shown in the admin and nowhere else** — `list_display`, `search_fields`
   and the first fieldset of `PatreonSupporterAdmin`. The import summaries name
   *who* had an email updated, never the address itself.
3. **It is overwritten, but never cleared.** Unlike `patron_since`, a non-empty
   incoming value wins (a patron who changes their Patreon address should show
   the new one, and there is no editorial judgement to preserve). An **empty**
   incoming value means "don't know" — a CSV with no `Email` column, or a member
   Patreon holds no address for — so the stored value survives.

`purge_user_pii` still does not touch this table on an ordinary run: supporters
are not accounts, and wiping the field the admin identifies them by should not be
a side effect of the legacy account purge. Pass **`--include-patreon`** to blank
supporter emails deliberately — for a takedown request, or when decommissioning
the Patreon integration. It blanks the email only; rows, tiers and `patron_since`
survive.

**A Patreon name never reaches the site, and no import can publish one.** Patreon's
`full_name` is frequently a real billing name rather than a chosen handle, so
"is a patron" cannot mean "is publishable", and Patreon has no field recording
consent to be named on someone else's website. So the list names a supporter only
by the display name they set on their own account (`NAMED_ON_SUPPORTER_LIST`), and
everyone else is counted in `anonymous_count`. A sync can add, deactivate and
re-tier people, but it never writes to an account, so it can neither publish a
name nor un-publish one. **This is the rule that makes the unattended daily sync
safe**: without it, an automated job would put a stranger's legal name on the home
page at 06:17 UTC with nobody watching. (Before 2026-12-11 an editor's
"Show name publicly" tick, `is_public`, did this job. Migration `0184` took it out
of the model and `0202` dropped the column, ticks included.)

**`patron_since` is filled, never overwritten.** Only the API supplies it; a date
an editor corrected by hand survives every later sync.

**Lapsed supporters are deactivated, not deleted** (`is_active`), so a returning
patron keeps their `patron_since` and their account link, instead of being
re-entered from scratch.

**Two uniqueness constraints, and which one applies depends on where the row
came from.** `unique_patreon_supporter_patreon_user_id` covers rows that HAVE an
id; `unique_patreon_supporter_display_name` (over `Lower("display_name")`) covers
only rows that do **not**, and that partial condition is load-bearing.

Two patrons are free to choose the same display name. While this table only fed a
thank-you list, collapsing them was harmless. Once entitlement hangs off the row
it costs one of them the thing they paid for — and nothing reports it, because a
dropped row looks exactly like a lapsed one, after which `deactivate_missing`
retires whichever row already existed. So API rows are keyed on the id and are not
name-constrained at all, while CSV and hand-entered rows keep the collision
protection they still need.

The reconcile matches the same way: **id first, display name as the fallback**. A
name match against a row with no id yet *adopts* it. The one case it refuses to
guess at is an id-less row whose name matches two stored rows — nothing is written
and the import summary reports it (`ambiguous`) for an editor to sort out.

**`tier` is `on_delete=SET_NULL`.** Deleting a tier must not delete the people on
it; they fall back to the unstyled base rendering until re-tiered.

`PatreonTier` deliberately carries **no money column**. The pledge amount is
Patreon's to change and would only go stale here, and the CSV's `Lifetime Amount`
is a running total that would reorder the list every month as long-standing
entry-tier patrons overtake newer higher-tier ones. `order` is set by hand.

---

## `PatreonCredentials`

The OAuth token pair for the API sync, in one row (singleton, `pk=1`, read with
`load()` — the same pattern as `CalculationConstants`).

**Tokens live here rather than in the environment because they are mutable
state, not configuration.** A Patreon access token expires roughly monthly, and
refreshing one **rotates the refresh token too** — the one just used is spent. So
the pair has to be written somewhere the running process can write to, and App
Platform env vars are read-only at runtime. The client id and secret stay in the
environment, where they belong: they never rotate on their own, and keeping them
out of the database means a database dump does not carry the half that mints
tokens.

**`load()` seeds from `PATREON_ACCESS_TOKEN` / `PATREON_REFRESH_TOKEN` only when
the row is empty.** That is what lets production bootstrap itself on the first
sync — the production database accepts connections from the app alone, so the only other route
is the POST_DEPLOY job recipe in `.do/app.yaml`. Once a pair is stored, the
environment is ignored: after the first refresh those values are stale, and
honouring them would resurrect a spent token.

**Deliberately not registered in the admin.** A live API token has no business
being rendered into a web page, and nothing here is editable by hand. It is
therefore also absent from `UNFOLD["SIDEBAR"]["navigation"]` and from
`create_content_editor_group`'s `CONTENT_MODELS` — an editor can run a sync
without being able to read the credentials it uses.

`last_sync_error` holds our own diagnostic string, never a Patreon response body,
so an upstream error cannot smuggle member data into this row.
