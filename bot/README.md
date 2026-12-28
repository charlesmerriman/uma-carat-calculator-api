# The Discord bot worker

The always-on half of the site's Discord bot: it answers moderators' clicks on report
cards and the `/mod` commands (`reports`, `post`, `unblock`, `term`). Django sends the
cards and edits them; this process listens (Discord only delivers clicks over a connection
that stays open, which a web server can't hold). Plan and decisions: `discord-bot-plan.md`
in the private notes repo.

It never imports Django. It reaches the site over HTTPS through the bot API
(`../calculatorapi/views/bot_api.py`) with the shared secret `BOT_API_SECRET`.

## Run it locally

Use the **dev** bot and the practice server, never the community one. A second process
on the real bot's token would answer real moderators' clicks.

```bash
cd backend/bot
python3 -m venv .venv && .venv/bin/pip install -r requirements.txt   # once
# Django on :8000 with the same BOT_API_SECRET in backend/.env
BOT_ENV_FILE=~/.config/uma-discord/bot.env .venv/bin/python -m bot
```

`bot.env` needs `DISCORD_BOT_TOKEN`, `DISCORD_GUILD_ID`, `DISCORD_MODERATOR_ROLE_ID`,
`DISCORD_MOD_QUEUE_CHANNEL_ID`, `API_BASE_URL` (`http://localhost:8000` locally) and
`BOT_API_SECRET`. A missing one stops the worker with a line naming it.

Run it from this directory: `python -m bot` from the api root finds the outer folder,
not the package.

## The team board (Step 6a)

`/request`, the message menus **Make this a request** and **Send to team board**, and
filling a missing priority and area on new `#calc-team-board` posts (`bot/team.py`). On
only while `DISCORD_TEAM_BOARD_ID`, `DISCORD_TEAM_ROLE_ID` and
`DISCORD_WEBSITE_FEEDBACK_ID` are all set.

Tags are matched by NAME, ignoring upper and lower case, against the groups at the top of
`bot/team.py`. **Renaming a tag in either forum means changing it there too**: a name the bot
can't find is skipped with a log warning, never an error. Both forums use the same type,
priority, area and status tags (only the team board has Polish). "Send to team board" copies the
type, priority and area across (Feature, Normal, General when missing), tags the public post
Not Done unless it already has a status, and replies in it.

`actions/requests_sync.py` is not the worker: GitHub runs it (`.github/workflows/requests-sync.yml`,
also called from the web repo) when a PR into develop merges, to move the team-board posts
the PR's description links to "In progress". Standard library only; `--dry-run` writes nothing.

## The board (Step 6b)

`bot/board.py`: the ordered queue (stored on the site, `TeamQueueEntry`; membership follows
the Planned / In progress tags, repaired hourly), `/queue show | move | top` (answered
privately), the Monday 09:00 UTC summary, and the status mirror onto the public post a team
copy came from: Planned, In progress, Done and Won't do carry over with a short reply, its other
tags stay, and Not Done goes at Done or Won't do. On only while the team settings AND
`DISCORD_OPS_CHANNEL_ID` are set.

There is no pinned "Up next" any more (owner, 2026-10-21): the board's own pinned post,
the hand-written Priority list, is the order, and a tag-sorted copy in `#calc-ops` only
repeated it.

### Posts that close by themselves come back

`bot/keep_open.py`, right after the hourly queue repair, on the team board and the public
feedback forum: a post is reopened when it is archived, not locked, has a tag but neither Done
nor Won't do, and **nobody closed it**. Nothing is posted and nobody is pinged. At most five per
forum and run, latest closed first, and none once the server has 800 open threads.

- **A post a person or the bot closed stays closed**, whatever its tags. The server's audit log
  has an entry for every such closing and none for Discord's own. It is read once per run, only
  when a new closed post needs it. A post closed before what the log still holds (45 days) stays
  closed, and so does everything when the log can't be read.
- A post closed in the last ten minutes waits for the next run, in case its tag is on the way,
  and every post is read again right before it is reopened.
- **Renaming Done or Won't do** stops the reopening in that forum, with a log warning, until
  `bot/team.py` and `FINISHED` in `bot/board.py` know the new name. A post carrying a tag its
  forum has deleted is left alone.
- Reopening takes *Send Messages in Threads* on an unlocked post, listing the closed ones *Read
  Message History*, and the audit log *View Audit Log*. The production bot has all three.
- The auto-archive time only decides how long a post stays in the channel list, so the bot leaves
  it alone: posts set to one or three days close after about 30 days without a message (seen on
  these forums; Discord's documentation gives no figure).

## The hourly upkeep

Always on: `POST bot/upkeep` every hour, because the site has no clock of its own. The site
deletes visitor hashes past their 90 days and tries again the moderation cards whose last edit
Discord never took. Nothing is posted.

## Ops (Step 7)

`bot/ops.py`, `bot/health.py`, `bot/digitalocean.py`, on while `DISCORD_OPS_CHANNEL_ID` is set:

- **Daily digest** at `DIGEST_HOUR_UTC` (08:00) in `#calc-ops`, from `GET bot/digest`
  (numbers only), plus the probe's day (uptime, 95th-percentile first byte) and its
  slowest hour for the API request, the one place a request queue shows from outside.
  On Mondays, from the same loop, **the database's week**: its size, the share of reads served
  from memory, deadlocks and temp files, and the five most time-consuming queries once
  `pg_stat_statements` is installed (`GET bot/database`, claimed as `database:<yyyymmdd>`).
- **Health probe** every minute: `/api/calculator-data` and `/` from outside (`SITE_URL`,
  else `API_BASE_URL` minus `/api`), one `probe api 200 0.31s, home 200 0.08s` log line per
  check. Bad on an error, a timeout, a non-200, the wrong page or first byte over
  `PROBE_SLOW_SECONDS` (3). Three bad in a row post ONE alert, pinging `@Web Developer`
  (`DISCORD_TEAM_ROLE_ID`), with the API's CPU, memory and restarts when DigitalOcean is
  configured, and the five busiest routes and the database's connections from
  `GET bot/health` when the API answers (one try, no retry); three good post ONE recovery
  line, no ping.
- **Resource warnings** every 2 minutes (`bot/resources.py`, needs the DigitalOcean token): the
  API's memory, CPU and restarts against the same lines as the owner's DigitalOcean emails (80%
  for 5 minutes, any restart). ONE post per episode with the likely reason (a fast jump, a
  creep since the last restart and its biggest climb, the daily peak or a busier-than-yesterday
  rush, out of memory before a restart), and ONE line when it's back under 75% memory / 70% CPU,
  so a number hovering at 80% posts once. Only a crash pings `@Web Developer`. A memory or CPU
  warning also says whether the Partner ID lookup client was running.
- **Partner ID lookups** every 45 seconds (`bot/lookups.py`), from `GET bot/health`: ONE line when
  they stop (the client is backing off, or its settings are incomplete), ONE when they work again,
  and one warning when the Steam token has under 30 days left. A back-off ends by itself, so
  "work again" is a newer `last_success`, never the state. The site holds whether a stop is open
  (claimed as `lookups:stopped`), so a deploy or a restart neither repeats the first line nor loses
  the second. Switched off: silent. No pings.
- **Deploy news** in `#calc-dev-log` (`DISCORD_DEVLOG_CHANNEL_ID`): one line per finished
  deploy (live, failed, cancelled), polled every 2 minutes. Needs `DO_API_TOKEN` (a
  READ-ONLY token: custom scopes app read + monitoring read, never the admin's) and
  `DO_APP_ID`.

## Announcements (Step 8)

`bot/announce.py`, on while `DISCORD_ANNOUNCE_CHANNEL_ID` is set: every 10 minutes the
moments from `GET bot/upcoming` that came due in the last 2 hours are posted once each
(claimed as `announce:<key>`). Predicted dates only ever get a "tomorrow" reminder, which
says so. Times are Discord timestamp tags (each reader's own time zone).
Posts go to `#banner-annoucement`. `DISCORD_ANNOUNCE_PING_ROLE_ID` (`@Carat Calc Ping`)
is pinged by the "live" and race-milestone posts only, never a reminder; blank means no ping.

## Tests and lint

```bash
.venv/bin/python -m unittest discover -s tests -t .
.venv/bin/pip install pylint==3.3.9 && .venv/bin/pylint bot actions tests
```

Fakes stand in for Discord and the site (`tests/fakes.py`); the client's tests use a
throwaway server on 127.0.0.1. Nothing reaches the network.

## In production

A `workers:` component on the DigitalOcean app, `source_dir: /bot`,
`run_command: python -m bot`, `apps-s-1vcpu-0.5gb` ($5/month). It has no URL and takes
no requests; DigitalOcean restarts it if it exits.
