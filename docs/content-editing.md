# Content Editing Guide

How to manage the game data behind the Uma Musume Carat Calculator through the
admin site. Written for content editors — no technical background needed.


## Editing on the site (Admin mode)

You can now edit the site from the site itself, on the page you are looking at.
Everything below the next heading (the separate admin site) still works, and the
two stay in step: a change made in one shows in the other.

**Switching it on.** Sign in to the site as usual (Google, Discord or Patreon) with
your staff account. Open the menu at the right end of the navbar: there is an
**Admin mode** switch above Theme. Switch it on. The navbar gains an **Admin view**
button, and on a computer an **Admin** place beside Rankings (on a phone, Admin panel
is a row in the menu).

**Admin view: click a thing to edit it.** Press **Admin view**. Everything you can
edit is outlined in blue: a banner window, each banner, every uma and support card
(anywhere on the site), a Champions Meeting or League of Heroes, a course map, a
skill. Point at one and a small label says what it is. Click it and its editor opens in
a window down one side of the screen, on the side away from where you clicked, so the
thing you are editing stays in view. A button at the top of the editor moves it to the
other side. Hold **Alt** while you click to use the page normally instead. Press Admin
view again to see the page exactly as a player does.

**The editor.** It holds the same fields as that record's page in the admin site, with
the same help text, in tabs: **Details**, one for each set of rows (a window's banners),
**Sources and notes**, and **History** (that record's own changes). **Save** stays at the
bottom. After a save, **Undo** beside "Saved" puts it back. The **...** menu opens the
record's full page in the Admin panel or in the admin site, and holds Delete.
- Dates and times are in **UTC**, as in the admin site.
- A picture: **Library** picks one already uploaded, **Upload** adds a new one from
  your computer.
- A row that has a page of its own (a banner inside its window) has an **Open** arrow;
  **Back** returns to the window.
- Nothing saves until you press **Save**. If someone else saved the same record while
  you were editing, you are asked: **Reload theirs** (drop your changes) or **Keep mine**
  (save yours over theirs).
- Removing a banner from its window also removes every player's planned rows on it. You
  are shown how many and asked first, and that save cannot be undone.
- **Delete** (the bin icon) shows what goes with the record before it deletes anything.
- Greyed outlines on a page (an uma's aptitudes, a skill's "How it works") come from the
  game files: they are rewritten on every update, so they are not edited here.
- A skill row an uma or card gets from the game files comes back at the next update if
  you remove it. A row you added yourself stays.

**The admin bar** (along the bottom while Admin view is on) holds what has nothing to
click. **Add** and **Tools** are the page's own: on the Timeline, **Add a banner window**
and the other adds, **Confirm global dates**, which takes a run of predicted banners
at once, and **JP dates**, a switch that shows when each banner, Champions Meeting and
League of Heroes ran on the JP server, beside its Global dates. On the PvP page, **Add a Champions Meeting** (its number filled in) and the
other adds, **Edit this course**, **Rank rewards** and **Edit this guide**. On the
Encyclopedia, **Add an uma**, **Add a support card** and **Add a skill**: after you
save, the new page opens. **On this page** counts each kind of record the page shows and
opens the first of a kind. **Needs attention** lists what on this page wants a look.
**Changes** holds the edits you have set aside, with **Publish** beside it. **Figures**
puts a dot on each record that needs attention and shows how many players planned each
banner. **X-ray** makes a click show what a record is made of (where its date comes from,
everything stored on it, its history) instead of editing it. **Find** opens the command
bar, and **Panel** opens the Admin panel. On a phone
the bar is a strip of five and each list opens as a sheet.

**The Admin panel** (`/app/admin`) has five pages. **Today**: the banners running now or
starting in the next two weeks and whether each is ready (dates, picture, purpose lines),
what needs attention, the latest changes and what the Discord bot will post. **Schedule**:
banner windows, Champions Meetings and League of Heroes on a three-month board. **Library**:
every table as a searchable list, grouped by job, with a count beside each. A table can
hide columns (the columns button), and the uma and support card tables can show as a grid
of pictures. **Lab**: for work across many records at once. It shows a whole table as a
sheet, where every date and every carat comes from, and checks for things that can't both
be true. What you change there waits in **Review** until you publish it, all together,
with one Undo. **History**: every change anyone made, on the site or in the admin site,
newest first, each showing what changed, with **Undo** where a change can be put back. If
it can't (a delete, a list action), it says why.

**Before you save.** While you edit, the page behind shows your unsaved values, marked
**Not saved**, and the bar above Save lists what the save would change: which banners and
events would move to new dates, and what the Discord bot would post differently. Nothing
changes for players until you press Save.

**Keys** (never while you are typing in a box): **E** opens whatever is under the pointer,
**J** and **K** step to the next and previous record of the same kind, **Escape** closes
the editor, **Ctrl+Z** (Cmd+Z on a Mac) undoes your last change in this tab, and **Ctrl+K**
opens the command bar to find any record or tool by name. Before you type, it lists this
page's tools, the records you changed lately and the panel's pages. **Enter** opens a
record here and **Ctrl+Enter** opens its page in the panel. Ctrl+Z writes to the live site
like Save does, and it says what it undid. It won't undo past a delete.

**Many at once.** Tick rows in a list in the Admin panel, or Shift-click tiles on a page,
to set one thing on all of them (Recommended, a banner's category, time-limited, a
placeholder card, whether an event is on the Timeline). It shows how many would change
first, and History shows the lot as one
change with one **Undo all**. **Add to changes** beside Save sets an edit aside instead, to
publish several together with **Publish** in the admin bar. **Drop all** in the Changes
list throws them away, and asks first.

**What needs a look.** Today lists what probably wants an editor (a window with no
picture, an event with every reward at zero, cards in the game files that aren't on the
site yet), and each record shows its own. **Mark as fine** takes one off the list; **Show
dismissed** brings it back. The list is in two parts: what matters before the next banner,
and the backlog.

**From the game files.** **Add a banner from the game files** (Timeline) drafts a window
from a support banner the game has and the site doesn't; a new Champions Meeting or League
of Heroes fills its course and conditions once you type its number. A draft is only ever
unsaved values: you check it, name it, and save it.

**Schedule** (its own page in the Admin panel) shows banners and events on one calendar. Pick a
predicted one and step its offset to see where every later row would land before you save.
On the Calculator, a planner row in Admin view opens **where its income comes from**.

**Search engines.** A change shows to visitors at once. Search engines read a copy of
each page made when the site is built, so press **Rebuild website** (on the Pages list
in the admin site) once at the end of a session of edits, as before.

**Still in the admin site only:** user accounts, supporters, moderation, players' plans,
the calculation constants, and the sign-in and security pages. The History page
links to the security pages.


## Logging in

Go to `https://<your-domain>/admin/` and sign in with the staff account you
were given. Signing in takes your password and a code from an authenticator app
(Google Authenticator, Authy, 1Password and the like).

- **The first time**, type your username and password and leave **Authentication
  code** blank. The next page shows a QR code: scan it with the app and type the
  code the app gives you. You are then shown ten **backup codes**, once. Save them
  somewhere safe; each one signs you in once if you don't have your phone.
- **Every time after that**, type your password and the 6-digit code the app shows,
  or a backup code.

Five wrong passwords lock you out for 15 minutes. If you lose your phone and your
backup codes, ask the site owner to reset it. **Security → Two-factor settings** in
the sidebar shows how many backup codes you have left and makes new ones.

You'll land on the **Dashboard**, which shows a few headline usage
numbers at the top and a **Reports** card linking to the analytics dashboard.

Everything you can edit is grouped in the left sidebar into sections:
**Banners**, **Events & competitions**, **Characters**, **Income tables** and
**Site content**. **Overview** (the dashboard and analytics) sits above them and
**Security** (your two-factor settings) below. Click a section heading to expand or
collapse it. The light/dark theme toggle is in the sidebar next to your account
name.

You will only see the models you have permission to edit. User accounts and
players' saved plans are managed separately and never appear in your view.

## The banner structure

Banners are organized in three levels:

1. **Banner timeline** — the date window a set of banners runs in (e.g.
   "Almond Eye", July 10–20). Has a name, start/end dates, and an image.
2. **Uma banner / Support card banner** — the actual gacha banners inside a
   timeline. Each has a name and the number of **free pulls** it grants
   (the calculator counts these toward what players can afford).
3. The **umas / support cards featured on the banner**, each with an optional
   recommendation text.

### Adding a new banner, start to finish

This chart shows the whole job on one page, with the choices you make along the way.

![Flowchart for adding a banner. Pick an ordinary, staggered or step-up banner, check the umas and support cards are there, add the window with its JP dates (and its Global dates if they are announced), add the banners, add who is featured, then add the window to its campaign and any step-up banners if it has them, and check it on the Timeline.](banner-timeline-content-flowchart.svg)

1. **Banners → Timelines → Add**. Fill in the name, dates, and
   image, then **Save and continue editing**.
2. Still on the timeline page, add rows under **Uma banners** and/or
   **Support card banners** (name + free pulls). Save.
3. Click the **Change** link next to a banner row to open the banner's own
   page. Under **Umas on banner** (or **Support cards on banner**), pick each
   featured uma/card — start typing a name and the box searches for you — and
   optionally add a recommendation. Save.

If a featured uma or card doesn't exist yet, create it first under **Umas** /
**Support cards** (name, image and **Game id**), or use the three-dot button next to the
picker (**Add another uma**, or **Add another support card**). The game id is what
matches it to the game's files, which fill in its skills and stats. In Admin mode,
**Needs attention** lists the ones the game has and the site doesn't.

### Confirmed vs. predicted dates

A row's **JP server dates** are always filled in; the **global server dates**
stay blank until the event is officially confirmed — until then the site shows
players dates *predicted* from the JP schedule. The list shows each row's state
as a **Confirmed** (green) or **Predicted** (amber) badge, and the **Global
dates** filter in the sidebar lists everything still awaiting confirmation, so
you can spot what needs dates filled in.

This same JP/Global date system applies to **banner timelines, Champions
Meetings, and League of Heroes events** — all three have split JP/Global date
sections, the Confirmed/Predicted badge, and the Global dates filter.

### Fixing predicted dates when global falls behind schedule

Predictions assume global keeps working through JP's back-catalogue at a steady
pace. When it doesn't — a banner gets delayed, a break week gets inserted —
every predicted date after that point is wrong by the same number of days.

The **Schedule offset (advanced)** box on each row is the fix. Set it on the one
row where the delay starts, and:

- **that row moves forward by that many days**, and
- **so does every later banner, Champions Meeting and League of Heroes event.**

⚠️ **This is not a local edit.** One offset moves a large part of the calendar.
That is the whole point — a one-week delay really does push everything after it
back a week — but it means you should only reach for it when global's schedule
has genuinely slipped, not to nudge a single row you think looks wrong.

You can set more than one, and they add up. If you set **+7** on a banner in
August and later set **+3** on an event in September, everything from September
onward moves **10** days.

Two things that keep this safe:

- **It only affects predicted rows.** Once a row's global dates are confirmed,
  its offset stops doing anything — both to itself and to the rows after it.
  Confirmed dates are facts and are never moved.
- **You don't have to clean up after yourself.** When a delayed banner is finally
  confirmed, its offset switches itself off, and the rows after it start
  predicting from that banner's real date instead. The list shows a leftover
  value as *"+7d (inactive)"* so you can tell it's no longer doing anything.

The **Offset** column shows which rows are carrying one, and the **Schedule
offset** filter in the sidebar lists them all — the quickest way to see what is
currently shifting the calendar. To undo an offset, set it back to `0`.

You can also enter a negative number to pull dates *earlier*, if global gets
ahead rather than behind.

#### Placing a banner against another one (relative offset)

Most offsets aren't really delays: they keep two banners lined up the way they
are on JP, for example a second banner that ends on the same day as the first.
A plain number does that only until the predictions change. The **Relative
offset (advanced)** box on a banner does it for good:

1. **Relative to banner**: pick the earlier banner (it must start on an earlier
   day on JP).
2. **Place**: this banner's end (or start)...
3. **Days after**: ...this many days after (negative for before)...
4. **Counting from that banner's**: ...that banner's end (or start).

The defaults, end / 0 / end, mean "ends on the same day". An anniversary's Part 2
that overlaps Part 1 by one day is *start*, *-1*, *end*. The site works out the
offset that makes it true, often a fraction of a day such as **+5.04**, and every
later banner, Champions Meeting and League of Heroes event moves with it, exactly
like a plain offset. **Worked out now** on the banner's page shows the number.

Use a relative offset or a plain number on a banner, not both. A banner that
another banner is placed against can't be deleted until that rule is cleared.

### Seeing which banners players care about

The Uma banner and Support card banner lists have a **Planned by** column —
how many players currently have that banner in their pull plan. Click the
column header to sort by it.


### SR and R cards on a support banner

Each release adds the SR and R cards on rate-up to their support banner by itself, from the
game files. You don't need to add them. On the banner's page each card has **On the
Timeline**:

- **Automatic** (what new cards get): an R is listed under the banner card with its rate. On
  a banner with one SSR, the first SR gets its picture beside it and any other SRs are
  listed; with two SSRs, every SR is listed.
- **Listed under the card**, **Picture** (SRs only) or **Hidden** overrides that for one card.
  A banner never shows more than one SR picture, and none next to two SSRs: Picture picks
  which SR gets the one spot. Hidden only takes the card off the Timeline: the odds and the
  Encyclopedia still use it.

### When a banner's odds are unusual

The site works out each card's odds by itself. Two boxes on the banner's page are for the
banners that break the rule; leave both blank otherwise.

- **Rate-up picks**: only for a Select banner ("10 Select 2"), how many of the listed cards
  the player picks.
- **Rate override**, on one card's row: that card's own rate, as a decimal (`0.005` for
  0.5%). Copy it from the rates page in the game.

### Marking a banner as Recommended

Tick **Recommended** on an uma or support card banner when it is exceptionally
worth pulling on. You can tick it on the banner's own page, straight from the
**Uma banners** / **Support banners** lists (it's a column there), or on
the banner rows of a timeline's page.

Players see it two ways: the banner's **Featured Umamusume** / **Featured
Support Cards** panel on the Timeline turns gold and shimmers, and the banner
gets a gold star in the calculator's banner dropdown. The uma banner and the
support banner in the same window are separate, so ticking one leaves the other
alone. Use it sparingly — a star on everything is a star on nothing.

### Nicknames for search

Players call characters by nicknames ("Golshi" for Gold Ship). Type them once per
character and the site's search boxes find every outfit and support card of hers by any of
them. Nobody sees the nicknames themselves.

In Admin view, open any of her outfits or cards in the Encyclopedia and choose
**Nicknames for (her name)** under **Tools** in the admin bar: the editor opens on her
nicknames, or on a new record with her id filled in. One nickname per line. Spelling and
capitals are up to you;
repeats and blank lines are dropped when you save. For a long list at once, use the Lab: its
Sheet has a **Character nicknames** table under Characters, and a script can add records for
characters who have none yet.

### The stand-in uma

The "NPC uma" a player can put in a team slot when any filler will do. She is one row in
**Umas**, made once:

1. **Add uma**, and type the **Name** as players should read it: `NPC uma`, with no brackets
   (brackets mean an outfit).
2. Upload her **Image**. She isn't offered until she has one. A see-through PNG is fine until
   she has art.
3. Tick **Placeholder**, leave **Game id** and everything else blank, and save.

She then shows in the uma picker of **My team** and nowhere else. To swap her picture later,
upload a new **Image** on the same row; never delete the row, or she leaves every team that
has her.

### A card's purpose

Every uma and support card has a **Purpose** box, under **Shown to players**.
Write one short line on what the card is for, like "Great pace parent" or
"Great for front runners". It is **public**: players see it when they hover
over (or tap) the card's picture on the Timeline. Leave it blank and nothing
shows.

It's capped at 100 characters so it always fits on the smallest card. It
describes the card itself, so it appears on every banner the card is featured
on; advice about one particular banner still belongs in that banner's
recommendation text. On the **Umas** / **Support cards** lists, the **By
purpose → Empty** filter shows every card that doesn't have one yet.

## Events

Story events, main story chapters, anniversary missions, special events and the kinds in
**Event kinds** (login gifts, Legend Race events and so on) all live on one page: **Story
events** in the sidebar, headed "Free card events" once it opens. Champions Meetings, League
of Heroes and Daily legend races keep their own pages.
There is no **Game events** page any more: players' event carats now come from the events on
this page.

**An event's rewards are players' income.** When an event's **Counts in the planner** box is
ticked, its **Rewards** (carats, tickets, shards, hint books) go into every player's carat projection,
paid the way the **How it pays** section says:

- **Days it pays over:** how many days the carats are spread across. 1 pays everything when
  the event starts. A story event pays over 4.
- **First-day carats:** the part of the carats paid in one go on the first day, on top of
  that day's share. A login gift of 3,300 carats and then 300 a day for nine more days is
  6,000 carats, 3,000 of them first-day, over 10 days.
- **Later days arrive at:** the same time of day as the start, or the daily reset (15:00
  UTC). Login gifts usually follow the reset.
- **Predicted start hour:** the time of day an event lands on while its Global date is
  still a guess.

Tickets, shards and hint books always arrive on the first day. The four hint books are named
as the game names them; the Carat Data Sheet calls them Green (Book), Rare Green (Textbook),
Gold (Rare Book) and Rare Gold (Rare Textbook). A Legend Race event pays each race's
carats and shards when that race starts. Untick **Counts in the planner** and the event
stops counting, though it still shows on the site. A change here reaches players' numbers
the next time they load the page, so keep the amounts accurate to the in-game event.

### Story events

**Story events** are the game's limited-time events that run with a banner and give
away a free support card. Each one shows on the Timeline as a row under its banner, with
its logo, name, the last day to claim rewards, what it pays, and its free cards. Like every
event on this page, its rewards count toward players' carat projections while **Counts in
the planner** is ticked (see above).

You don't add them. Every deploy reads them from the game's files: the name, the dates,
the rewards and the cards. What's left for you:

- **Image:** the event's logo. The row looks fine without one, so add it when you have it.
- **Working name:** for an upcoming event Global hasn't named yet, type an English name
  for it. Global's own name replaces it on the site when the game ships
  one. An event with neither reads "Story event".
- **Rewards:** filled from the game's files. If yours differ, change them here. The page
  ticks **Rewards set by hand** for you, and from then on deploys leave the rewards alone.
  Untick it to hand them back to the game files.
- **Free cards:** tick **Must get** only on a card worth going out of your way for. Most
  cards don't get it. **Note** is optional, 80 characters, shown beside the card.
- **Banner:** matched by start date. If an event sits under the wrong banner, change it
  here and it stays changed.

The same page (**Free card events**) holds the other events that give free cards, each with a
**Kind**: **Main story** (a chapter, which never ends), **Anniversary missions** (an
anniversary's missions and login bonus) and **Special event**. The filter on the right shows
one kind at a time. They get a picture the same way, and look best as a transparent picture
twice as wide as tall, like the story event logos. If you upload a batch, name each file by
kind and number: `main-story-7.png`, `anniversary-138.png`, `special-1001.png`.

Like story events, the deploy adds main story chapters, anniversary missions and the fan
event by itself, with their free cards and characters, and leaves your picture, working name,
marks and banner choice alone. Their reward amounts (carats, tickets) start at zero, because the
game's files don't list them; fill them in if you want them shown, and tick **Counts in the
planner** if they should count.

**The rest of the page.** **On the Timeline** decides whether an event shows on the Timeline:
**Automatic** shows a story event, main story chapter, anniversary's missions or special
event, and any other event once it has a picture (its own or its kind's) if its kind says
pictures put it on the Timeline; **Show** and
**Hide** are your choice and always win. A Legend Race event shows unless you pick **Hide**.
Hiding an event never stops it counting in the planner. **Event kinds** in the sidebar holds the kinds beyond the built-in four (login gifts,
race missions and so on). Each kind's **Pictures put these on the Timeline** box decides
whether a picture shows its events by itself. It's off for Missions and Race missions: they
have the game's mission logos, and Admin view shows them with their switch off until you
turn the kind on or pick **Show** on an event. **Other rewards** keeps what else an event pays (gold and the
like) for the record; the planner never counts it and the site doesn't show it. **Sources
and notes** works as it does on a banner, and is only ever seen by the team.

**Adding one by hand.** Some free cards come from gifts and collaborations the game's files
don't describe. Click **Add**, pick the kind (usually **Special event**), leave **Game id**
blank, type the name in **Working name**, pick the banner it ran with, and add its free card
(or character) in the rows at the bottom. A reward row is a support card or a character, never
both. An event you made stays fully editable; one the deploy made locks the fields it owns.

## Daily legend races

**Events & competitions → Daily legend races** lists the batches of umas that
join the Daily Legend Races, one row per batch ("2nd Anniversary"). The site
shows them on the Legend Races tab, and as a small note on the Timeline card
of the banner each batch arrives with. The list runs newest batch first.

**Adding a batch:**

1. **Add daily legend race release**, and give it a **name** ("3rd
   Anniversary").
2. Pick the **banner timeline** the batch arrives with. That is usually the
   anniversary's last part. The batch's date is that banner's start date, so
   when the banner's dates change (confirmed, predicted, or moved by a schedule
   offset), the batch moves with it.
3. If the batch lands a few days after that banner starts, put the number of
   days in **offset days** (`3` for three days later, `-2` for two days
   earlier). Leave it at `0` otherwise.
4. Add the umas in the **Umas** rows at the bottom, one per row. Start typing a
   name to search. An uma can only be in one batch; if you add one that is
   already in another, saving tells you so.

You don't set the star groups (★3 / ★2 / ★1). The site reads each uma's own
star count.

**A batch with no banner is tentative.** That is how you enter a batch early,
before the timeline has a banner for it. The Legend Races tab lists it under
"No date yet" with a Tentative badge, after the dated batches, and the
Timeline leaves it out. Tentative batches show in the order you added them.
Link a banner later and the batch gets its date and moves up with the rest.

**A batch with no banner and no umas is not shown at all**, so you can save a
half-finished one. The **On the site** column on the list says which of the
three each batch is: "Yes, with a date", "Tentative, no date" or "Hidden: no
banner or umas". The ones with no banner sit at the bottom of the list.

**The page's text** is under **Site content → Pages → Daily Legend Races**,
edited like the other pages below.

**The grind guidance** ("Daily Legend Races reward 1 Star Piece...") is part of
the page's text, so change any number in it right there.

## Anniversary campaigns, paid banners and scenarios

All in the sidebar: **Anniversary campaigns** and **Scenarios** under **Events &
competitions**, **Paid banners** under **Banners**.

- **Anniversary campaigns**: the paid packs and selectors a campaign sells. Add its banners
  under **campaign banner parts** (Part 1, 2, 3...) and what it sells under **campaign
  products**. **JP cutoff date** limits which cards its selectors can pick: only ones out on
  JP by that day.
- **Paid banners**, kind **Select Step-Up**: one per card type (★3 Uma or SSR Support). Pick the campaign, and the
  banner timeline it runs alongside, normally Part 2. That timeline has to be one of the
  campaign's own parts, so add the parts first. **Banner count** is how many of them the
  campaign sells.
- **Paid banners**, kind **Guaranteed scout**: the paid scouts with a guaranteed ★3 or SSR. Make
  one per card type for the whole batch: ten distance scouts are one banner with a **banner
  count** of 10 and their names in **Groups**, separated by commas. The campaign is optional.
  Without one, any banner timeline can date it.
- **Paid banners**, kind **Stamp Banner**: one per banner, with a **banner count** of 1. The
  campaign is optional. Its price, its odds and the three guaranteed SSRs are the same for all of
  them, so there is nothing else to fill in.
- **JP end date** and **Global end date** on a paid banner: leave both empty when it ends with its
  banner. Some stay open longer in the game. Fill in the JP one and the site ends it as many days
  after its banner on Global as it did in JP, as an estimate. Fill in the Global one once the game
  announces it. Emptying them puts the banner's own end back.
- **Banners in the game**, at the bottom of a paid banner's page: one row for each banner the game
  sells, with its picture and a short **label** that tells it from the others ("Mile", "Medium 2").
  Ten distance scouts are ten rows here; a step-up or a Stamp Banner is one. **Cards it can give** is
  a list of game ids and only for scouts. The site shows these on the Timeline and the Selectors page;
  with none entered it shows the plain chip. The **Artwork** image above it stays empty.
- Untick **Shown on the site** to hide a paid banner of any kind. People who already planned it
  keep their row.
- **Scenarios**: a name, an image and the banner it launched with, which gives it its date.
  A scenario never ends, so there is no end date.

## Site pages and FAQ

The **About** page, the intros to the **Daily Legend Races** and **PvP guides** tabs and
the whole **FAQ** are edited here, under **Site content** in the sidebar. The list also has a
row for the **carat income guide**: that page is gone from the site, so editing it changes
nothing.

**Pages** has one row per page. Open it, change the **title**, the **meta
description** (the one or two sentences search engines show under the title;
it is not on the page itself) and the **text**, then save. You cannot add or
delete a page: each one has a route in the site's code, so a new page is a
request to whoever maintains the code. The page shows "Last updated" from the
date you saved, so there is no date to type.

**FAQ** is a list of categories. Each category is a section on the FAQ page,
with its questions edited underneath it on the same screen. Add, reorder
(lower **order** numbers come first) and delete freely. Tick **Show on
homepage** on a question to put it in the short FAQ teaser on the homepage;
the homepage shows every ticked question, in FAQ order, so three or four is
about right.

**Don't change a question's slug once it is published.** The slug is the part
after `#` in a link straight to that question (`/faq#do-i-need-an-account`),
and other pages link to some of them. Reword the question all you like; leave
the slug.

**The text is written in markdown**, which is plain text with a few marks:

| You type | You get |
|---|---|
| a blank line between two blocks of text | two paragraphs |
| `## Where the numbers come from` | a section heading |
| `**bold words**` | **bold words** |
| `*italic words*` | *italic words* |
| `[the FAQ](/faq)` | a link to the FAQ page (links to this site start with `/`) |
| `[the sheet](https://docs.google.com/...)` | a link to another site |
| `- one thing` on each of several lines | a bulleted list |
| `1. first step` on each of several lines | a numbered list |

Anything else you type shows up as written. You cannot break the site with a
typo here; the worst case is a page that reads oddly, and you can fix it by
saving again.

**When you save, visitors see the change straight away.** Search engines are
the exception: they read a copy of each page that is baked in when the site is
built. So when you are done editing for the day, go to **Pages** and press
**Rebuild website**. It takes about 5 to 10 minutes, and it picks up every edit
saved before you pressed it, so press it once at the end rather than after
each save. If you press it while a rebuild is already running, it tells you and
does nothing. If it says it is not set up, that is a message for the site
owner (see the technical section below).

## Changelog (patch notes)

**Changelog entries** are the update notes shown on the public Changelog page.
Each entry has a **title**, a **date**, and an optional **version** label (e.g.
`v1.2`; leave it blank if you don't use versions). What it says goes in **Notes**,
as plain text with a few marks:

- `- ` starts a line, and two spaces and `- ` a line that belongs to the one above it.
- `## ` starts a heading, for a part of the site (`## Calculator`). Only a long entry needs them.
- An empty line starts a new paragraph.
- `**Two stars**` make words bold, and `[the Timeline](/app/timeline)` is a link.
- `![What it shows](a-file.webp)` on a line of its own is a picture that is already on the site's
  changelog. You can't upload one here: a new picture is added in the project's code, so ask for it.
  Under a line, put two spaces before it.

Nothing else works there, and saving tells you which line is wrong. Entries appear
newest-first on the site, and the home page shows how long ago the most recent entry
was posted. Older entries have a table of **old lines** at the bottom
of their page instead, each with a category (Added / Fixed / Changed) and an order number.
Leave it empty on a new entry.

**Check the "Source" column before you edit one.** Entries marked *Written here*
are yours — they behave like every other page in this admin. Entries marked *Repo
file* are written in the project's code and copied over on each deploy, so an
edit you make to one here is replaced the next time the site updates. There is
nothing wrong with reading them; just ask for a code change rather than editing
in place. New entries you add are always *Written here*: leave the **key** field
blank, which it is by default.

## Patreon supporters

The thank-you list at the bottom of the home page. Two pages in **Site content**:

- **Patreon tiers** — your pledge tiers. Each has a name and an **order** number;
  lower numbers show first, and the first three tiers each get a colour of their own
  on the site. You can renumber the whole ladder on the list screen and save once.
  **The tier name is shown on the site**, as the heading above that tier's
  supporters, so write it as something you are happy for visitors to read.
  Put your *highest* tier on the lowest order number — the site reads the first
  tier as the top one and gives it the strongest styling.
- **Patreon supporters** — the people. Each has their **Patreon name**, an **email**,
  a tier, and whether the pledge is active.

  The email is filled in by the import and is **only ever visible to you, here**.
  It is never shown on the website. It's there so you can tell two supporters
  apart when their names look alike, or when somebody changes their Patreon name
  and turns up as a second row — you can also search the list by it.

**Names on the website take care of themselves.** The home page thanks a supporter by the
display name they set on their own account on the site, once they have linked their
Patreon there, and they can hide it from their Account page. Everyone else is counted
in the *"… and 12 anonymous supporters"* line. The Patreon name on this page is never
shown on the website: Patreon's export often lists someone's **real name from their
payment details**. There is nothing to tick.

**The list keeps itself up to date.** Once a day the site reads the member list from
Patreon: new people are added, and **Is active** and the tier follow what Patreon says,
so a change you make to either by hand on somebody Patreon lists is put back the next
day. Don't delete the row of someone whose pledge ended: keeping it means that if they
come back you still have their details, instead of starting over.

### Content creators

Somebody who makes videos or streams about the game can ask to be marked as a content
creator. They get no ads, every supporter feature, and a **Content Creator** label beside
their name. They don't have to pledge, and they don't join the supporter list.

1. **Check the channel**: at least 1,000 YouTube subscribers, or a Twitch Partner.
2. **Check that it's theirs.** Their Discord profile shows the channel as a connection, or
   they put a word you choose in the channel's description for a minute.
3. Ask for the username on their Account page. It looks like `user_a3f9c1`.
4. In the admin site open **Users**, search for that username, tick the row and run
   **Mark as content creator**.

They can then add one link to their YouTube or Twitch channel on their Account page. It shows on
their profile card, the one that opens when somebody clicks their name. The Users list has a
column with every creator's link. If a link shouldn't be there, open the user and clear it.

**Remove content creator** takes it all away again, their link too. Anyone who pays on Patreon as well keeps
what their pledge gives. To see every creator, use the **content creator** filter on the
right of the Users list.

### Importing the monthly CSV

You rarely need this. To refresh the list without waiting for the daily one, press
**Sync from Patreon** on the supporters list: it fetches the members itself. Leave
**Preview only** ticked the first time, press *Run sync*, read the summary, then untick
it and run again.

If the sync page says Patreon isn't connected or the last sync failed, download the
**members export** from Patreon and use the **Import Patreon CSV** button instead. It
only thanks people: somebody who arrives by CSV alone can't have their site account
matched, so they don't get supporter features until a sync finds them.

1. Leave **Preview only** ticked the first time and hit *Run import*. You'll get a
   summary of exactly what would change — who'd be added, deactivated or moved
   tier — without anything being saved.
2. If it looks right, untick **Preview only** and run it again.

Three things worth knowing:

- **Neither button puts a name on the website.** People are named there only by what
  they set on their own account (see above).
- Only the **Name**, **Email**, **Tier** and **Patron Status** columns are read. The
  email is saved here for you and never shown on the website. Discord handles,
  addresses and payment details in that file are ignored and never saved anywhere.
- **"Deactivate supporters missing from this file"** is off by default. Only tick
  it when you've uploaded a *complete* export — otherwise a partial file would
  switch off everyone it happens to leave out.

If new tiers appear in the file they're created for you at the bottom of the
order; set their proper order on the Patreon tiers page afterwards.

## Champions Meetings & League of Heroes

- **Champions Meetings**: the form is grouped into basic info, **JP / Global
  server dates** (see *Confirmed vs. predicted dates* above) and **Track details**
  (surface, distance, weather, …). Recommended stats, umas, skills and decks go
  in the event's PvP guide, below.
- **League of Heroes events**: the same page as Champions Meetings, section for
  section.

### Course maps (Race courses)

Each event's guide draws its course from **Course (the map)** in Track details. You rarely
pick it by hand: an event added on the site in Admin mode gets it when you type its number,
and the **Race courses** page in the sidebar fills it for the rest. The one exception is an
event the game runs on several courses. The preview below says "link it by hand" for those.

1. **Import courses** (only when new course data arrives, which Claude prepares as a
   file): upload it with *Preview only* ticked, read the list, then untick and run again.
   It adds and updates courses, and keeps anything you changed on a course.
2. **Link courses** (whenever a new Champions Meeting or League of Heroes event is added,
   once its game data is in the site; ask Claude if an event shows "not in the JP snapshot
   yet"): run the preview, then untick *Preview only*. Every event gets the course the game
   says it runs on.

The preview also lists **typed details that disagree with the game**, like a season and a
weather swapped. Those are the words on the event's page; fix them there. The link never
changes them for you.

On a course's own page you can:

- **Untick Show map** to hide a course's map everywhere, for example while its data is
  being checked.
- **Set Later laps** on a course that runs more than one lap: whether lap two is drawn
  inside or outside lap one.
- **Change Path file** where there were two to choose from. They're the same track a few
  metres apart, so the default is almost always fine.

## PvP guides

The site's PvP tab shows a guide for each Champions Meeting and League of
Heroes event: recommended stats, umas, skills, example decks and more. You
write them under **Events & competitions → PvP guides**. Every part is
optional. Fill in what you have and leave the rest empty; the site skips the
empty parts.

**Starting a guide.** Open the event's own page (Champions Meetings or League of
Heroes) and press **Write a guide for this event** in its PvP guide section, or press **Add
PvP guide** on the PvP guides list and pick the event from the dropdown. Each
event has one guide, so events that already have one are not offered. Pick the
**scenario**, leave **Visibility** on Private for now, and press **Save and
continue editing**. The tabs appear.

**The tabs.** The page has a row of tabs at the top:

- **Guide** holds what applies to the whole team: the **style ranking**
  (`Front >> Runaway >= End > Late > Pace`), the **short description** and
  **meta analysis**, the **recommended stats** table (one row per style, one
  more per variant such as "901* + 1 Gold"; a blank stat shows as a dash),
  **team comps** ("2 Front + 1 Pace") and the **general skills** every position
  should take (the sheet's Green and Debuffs groups go here, with that
  category).
- **Runaway, Front, Pace, Late, End** each hold that style's **recommended
  umas** (search by name, give 1 to 5 stars; **Role** is a short tag shown on
  the picture, the **note** shows on hover), its **advice** paragraph (the
  sheet's "Rec. Skills" text), its **recommended skills** (pick a category, and
  a tier if the guide has tiers; T0 means take it first) and its **example
  decks**. For a row of honorable mentions, add a deck with that label and tick
  **Swap-ins**: the site draws it as a row of smaller cards in a darker panel.

Nothing on a style tab asks which style it is for. A number on a tab is how
many rows it holds; a red number, after a save, is how many rows refused. The
line under the tabs says what the guide still lacks.

**Under construction.** Tick it (here, or on the site editor's Guide tab) when you publish a
guide you haven't finished: readers see a banner saying it is still being updated. Untick it
when you're done.

**Decks.** On a style tab, press **Add another deck**, give it a label
("Beginner", "Standard", "Whale", or anything you like) and fill its six cards
in the table under it: the slot is numbered already, pick the **card**, tick
**Borrow** on the borrowed one, and add a short **note** ("2SP", "Gold +
Link"). To offer an "or" under a card, press **Add another card**, give it the
same slot number and set **Alternative** to 1. A row with no card and a note
like "or any speed" is fine. A blank row you did not touch is not saved.

**Order and pictures.** Drag the handle at the left of a row to reorder umas,
skills, decks and mentions. The pickers show each uma, card and skill's picture
so you can tell two of the same name apart.

**Red text and skill links.** In any note or text box, wrap words in two
equals signs to show them in red, like the sheet's must-haves: `==Must have==`.
Put a skill's name in double square brackets to link it: `Take [[Groundwork]]
first`. Typing `[[` offers the matching skill names, with "JP only" on the ones global
doesn't have yet. Saving tells you if no skill has that name. Put an uma's name in double
round brackets to show her picture, which opens her card: `((Copano Rickey))`, or
`((Oguri Cap (Christmas)))` for an outfit. Typing `((` offers the matching names. In
the style ranking, `((Copano Rickey)) > Pace` puts her picture on rank 1. The long text boxes have
a **Preview** button that shows the text as the site will.

**Saving.** Everything on every tab is one form: one **Save** at the bottom
saves it all, and **Save and continue editing** brings you back to the tab you
were on. Leaving the page with unsaved changes asks first.

**Starting from another guide.** **Copy from another guide** at the top of the
page copies the sections you tick from any other guide into this one. Rows
are added to what is here; nothing you wrote is overwritten, and a row this
guide already has (the same uma for a style, say) is skipped. Then edit.

**Filling in the track skills.** **Fill track green skills** at the top of
the page adds the green skills this event's track calls for (racecourse,
direction, ground, season, weather and distance) to **General skills (every
position)** on the Guide tab. It shows what it will add first, then **Add** puts them in.
Skills the guide already has, in any version, are left alone, so pressing it twice is
safe. If the event's track details have a typo or aren't filled in yet, the
page says which one; fix it on the event and press the button again. Skills
that don't depend on the track (Maverick, post proficiency and so on) are
still yours to add.

**Preview, then publish.** **Open on the site** at the top of the page shows
the guide as a visitor will see it. A Private guide shows with a bar saying only
staff can see it. When it looks right, set **Visibility** (on the guide's page,
or straight from the PvP guides list) and save:

- **Private**: only staff. Use it while you're still writing.
- **Supporters**: Patreon supporters and anyone with early access. Everyone else
  gets an invite to support us.
- **Public**: everyone, signed in or not.

My team, CM Runs (once signed in) and the Gallery are open to everyone on every event,
whatever you pick here.

Nothing opens by itself any more: a guide stays on its setting until someone
changes it, even when its event starts. Out of Private, the event's card on the
Timeline gets a "PvP guide" link.

**Deleting.** An event that has a guide cannot be deleted. Delete the guide
first if you really mean to.

**The PvP tab's intro text** is under **Site content → Pages → PvP guides**,
edited like the other pages below.

## Writing a guide on the site

Since 2026-10-21 a guide can be written on the site itself, on the PvP page, instead of
in the admin. Both edit the same guide: a change made in one shows in the other. The
site's editor is the quicker of the two, and it is the one to reach for.

**Who sees it.** Sign in on the site with the account you use there (Discord, Google or
Patreon). Staff accounts get a fifth tab on the PvP page: **Edit guide**. Nobody else
sees the tab. If you sign in and it is not there, the account you signed in with is not
a staff account; ask the owner.

**Opening a guide.** Pick the event the way you would to read its guide (the dropdown,
Previous, Next), then press **Edit guide**. An event with no guide yet shows **Start
empty** or **Copy it in** from another guide (every section copied, then edited). The
guide starts as a draft that only editors see.

**The tabs.** The same as the admin's: **Guide** for what applies to the whole team
(scenario, style ranking, the short description and meta analysis, the stats table,
team comps, the general skills every position takes, and private notes for editors),
then **Runaway, Front, Pace, Late, End**, each with that style's recommended umas, the
advice paragraph, its skills and its example decks. Every tab shows how many rows it
holds; a red number is how many problems the last check found there.

**Editing.** The page you edit is the page visitors see, with controls on it:

- **Umas.** Press **Add uma** and pick from the list (it shows each uma's aptitude
  letters for this cup's course and this style). Under every tile: the drag grip, a star
  stepper, and a pencil for the role, the note, moving it with the keyboard, or removing
  it. Umas sit in star groups, most stars first, the way the site shows them; drag
  within a group to reorder. The site prints each uma's aptitude letters for the course
  and the style by itself, with weak ones in red, so leave the **role** empty when it
  would only say "Sprint F"; keep it for a real role such as "Normal Front". A note that
  names a skill (`[[Silent Letter]]`) shows that skill on the tile.
- **Skills.** Under each category, **Add skill** opens the skill list: search by name or
  description, pick the version the guide means (the tag says ○ white, ◎ white, ◎ gold or
  evolved), set the tier. The pencil on a chip changes its tier, category or note.
- **Decks.** **Add a deck**, give it a label, then fill the six slots: **Card** opens the
  card list (a card already in the deck is greyed; a card not out by the cup is marked),
  **Note** adds the small text under a card, the box under a card says how many limit
  breaks it needs, **Borrow** marks the borrowed slot, and
  **+ or card** / **+ or note** adds an alternative under a slot. A slot with only a note
  ("or any speed") is fine. Duplicate or delete a deck from its top-right corner; drag
  the grip to reorder decks. Readers see one deck at a time, picked by its label
  (Beginner, Standard, Whale) or All, with the cards every deck shares and what each one
  changes from the deck before it, so give the decks of a style labels in budget order.
- **Card notes.** Write them the way you always have, joined with `&`: `[[Unstoppable]]
  & 2SP & Scenario Link`. The site turns a `[[skill]]` into a skill box, **1SP / 2SP**,
  **Stats**, **Hints** and **Initial Friendship** into small tags, **Scenario Link** (or
  just **Link**) into a gold Link badge on the card, and **or any Spd / Wit** into a line
  with the stat icon. Anything else shows as you wrote it. Notes on cards are drawn
  plain, so `==red==` is not needed there.
- **Swap-ins.** The **Swap-ins** switch on a deck (it was "Gold box") draws that deck as
  a row of swap-ins in a darker panel instead of six slots: the guide's Honorable
  Mentions, each card with its reason.
- **Style ranking.** Write it as before: `Pace>>End>Late>Front`. `>` puts a style ahead,
  `>>` marks a clear gap and `=` or `>=` puts two level. The site draws it as a ladder at
  the top of the guide and opens the guide on the first style, unless a link names one.
- **Stats.** Add as many rows as the guide needs: one per style, or a variant with a
  label ("+ 1 GOLD", "Monster"), each with its own footnote. A single row for everyone
  with no label or footnote is drawn as five big tiles; more rows as a table.
- **Text.** In any note or text box, `==words==` shows red, `[[Skill name]]` becomes a
  skill chip and `((Uma name))` her picture. Typing `[[` or `((` offers the matching names. The long boxes have a toolbar
  (bold, italic, red, skill, link) and an eye button that previews the text as the site
  will show it.

**Saving.** There is no Save button to remember. Two seconds after your last change the
guide saves itself; the line at the top says **Saving…** then **Saved**. **Save now** shows
while a change is waiting, if you'd rather not wait. **Undo** and **Redo** are at the top
too (or Ctrl+Z / Ctrl+Shift+Z outside a text box). If something in
the guide is wrong (an uma twice in one style, a deck with two borrowed slots, a
`[[mention]]` of a skill that does not exist), the line says **Not saved: N problems to
fix**, the problem is written under the field it is about, and the tab carries a red
count; fix it and the next change saves. The chips under the top line list what the
guide still lacks ("Front: no decks"); press one to go there.

**Two people on one guide.** If someone else saved the guide after you opened it, your
next save is held and a box asks whether to **Load theirs** (start from their version)
or **Keep mine** (save yours over it). Either way both versions are in the history.

**Revision history.** **Actions → Revision history** lists every save: who, when, from
where (the site, the admin, a copy, and the sheet for older saves). **Restore** puts an earlier version back as a
new save, so nothing is ever lost.

**The two tools.** Under **Actions**: **Copy from another guide** (tick the sections;
rows are added, nothing overwritten) and **Fill track
green skills** (the green skills this cup's track calls for, added to the general
skills). Each shows what it would do before it does it.

**Seeing it as a visitor.** **View as visitor** switches to the Recommendations tab with
your latest save. Come back with **Edit guide**.

**Publishing.** Press **Publish** (it reads **Visibility** once the guide is out of
Private) and pick who can see it: Private, Supporters or Public. Leaving Private, the box
lists what the guide still lacks. From then on readers see the guide and the event's
Timeline card links
to it, and every save goes live as it lands. A guide anyone but staff can see cannot be
deleted; make it Private first. **Delete this guide** is under Actions for a Private
guide.

**The key dates** (registration, round 2, finals) come from the site owner's
settings, the same for every event, so there is nothing to fill in for them.

## Rank tables

**Club ranks, Team trials ranks, Champions Meeting ranks, League of Heroes
ranks** define how many carats (and tickets/shards, where applicable) players
earn per rank. The amounts are edited directly in the list — change as many
rows as you need, then press **Save** once at the bottom. Only change these
when the game itself rebalances payouts — they feed every player's income
projection.

**Champions Meeting and League of Heroes ranks have a second place to look.** Open a rank
and there are rows for **rewards from a later meeting** (or league): **From event #** and
the **Carats** it pays from that event on. The amount in the list only counts for events
before the first of those rows.

## Images

Anywhere you see an **Image** field, you have two ways to fill it:

- **Upload a new file** — use the upload box exactly as before. The file is
  stored automatically; you don't need to put it anywhere yourself first.
- **Choose from library** — click this button to browse every image already
  on the site. Search by file name, or switch folders (umas, support cards,
  banner timelines, …) with the dropdown to reuse an image from a different
  section — handy when an event or Champions Meeting should carry the same
  artwork as its banner.

Picking from the library does **not** make a second copy, so reusing one image
in several places is free and stays consistent everywhere it appears.

A few things worth knowing:

- If you pick from the library and upload a file in the same edit, the
  **uploaded file wins**. Use **Undo** next to the selection if you change
  your mind before saving.
- The library list is remembered for a few minutes for speed. If you just
  uploaded something in another tab and don't see it yet, press the **refresh**
  icon at the top of the picker.
- If the picker says it can't load the library, the site can still upload
  files normally — tell the site owner, it means the image storage is
  unreachable.

## A few care notes

- **Deleting a timeline deletes its banners**, and deleting a banner removes
  it from any player's saved plan. Prefer editing over deleting.
- Dates are stored with timezones; keep the same convention as existing
  entries (UTC).
- "Admin comments" fields are notes for editors.

---

## For the site owner (technical setup)

Creating a content-editor account:

1. Make sure the permission group exists. Production creates and refreshes it on
   every deploy, so there is nothing to do there. Locally, run it once:
   ```bash
   python manage.py create_content_editor_group
   ```
2. In the admin as a superuser: **Users → Add** → set username/password →
   on the next screen check **Staff status** and add the **Content editors**
   group → Save. Their first login sets up their authenticator app.
3. For Admin mode on the site, the account they sign in to the site with (Google,
   Discord or Patreon) needs the same two things: open that user and check
   **Staff status** and add the group.

The group grants add/change/delete/view on all game content, rank tables, site
content (pages and FAQ), the changelog, and the Patreon tiers and supporters (their
Patreon names and emails included), and nothing else. Rerunning the command is safe — it resets the group's
permissions to exactly the intended set (see
`calculatorapi/management/commands/create_content_editor_group.py`).

The **Rebuild website** button needs two environment variables on the API
component: `DO_APP_ID` (set) and `DO_API_TOKEN` (a DigitalOcean personal access
token that can manage apps). Until the token is set the button explains that it
is not configured and does nothing. Any staff account can press it once it is.

## One page to leave alone

There is a **Configuration → Calculation constants** page in the sidebar. You
almost certainly do not need it, and you will not normally be able to open it —
the content-editor account has no permission for it, so the section is hidden.

It holds the raw numbers behind every carat estimate on the site: how many carats
a day players earn, what a pull costs, how far ahead banner dates are predicted.
Changing one number there changes the estimate every single visitor sees, the
moment they next load the page. A wrong value there doesn't look like a mistake —
it looks like the calculator is broken.

Adding events, banners and campaigns (everything else in this guide) is safe and
reversible. That page is not. Leave it to whoever maintains the code.
