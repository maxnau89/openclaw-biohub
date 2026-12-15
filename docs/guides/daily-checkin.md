# Daily check-in and N-of-1 experiments

Logging should take one tap. The daily check-in asks about yesterday's
supplements and habits, **pre-filled** from what you usually do (same
weekday, last two weeks). In the normal case you confirm with one button;
otherwise you adjust in a small Telegram Mini App (the dashboard's
`/checkin` page). Confirmed supplements also land in `supplement_log`
(`source = 'checkin'`), so the supplement correlations keep working.

On top of that, biohub can run a **randomised N-of-1 experiment**: "does
magnesium before sleep help *me*?" It randomises ON/OFF evenings, the
check-in tells you what to do tonight, and the report shows the effect
with honest uncertainty. Not medical advice, see [DISCLAIMER.md](../../DISCLAIMER.md).

The chat message and the Mini App/experiment texts are German. All UI
strings of `/checkin` live in one `T` const object at the top of
`dashboard/src/app/checkin/page.tsx` for translation.

Try it without real data: `python3 fixtures/seed.py --scenario checkin`
(three items, 6 weeks of answers, a finished magnesium experiment).

![Check-in Mini App](../screenshots/14-checkin.png)

## 1. Set up the items

```bash
biohub checkin items add supplement --supplement "Magnesium" --dose 400 --unit mg
biohub checkin items add supplement --supplement "Creatine" --label Kreatin --dose 5 --unit g
biohub checkin items add behavior --label "Kein Koffein nach 14 Uhr"
biohub checkin items list          # ids, needed for experiments
biohub checkin show                # today's proposal for yesterday
```

Other commands: `checkin items disable ID`, `checkin set --date D --item ID
--done 0|1 [--dose X]`, `checkin confirm [--date D] [--channel button]`.
The first days are "unsure" (marked `?`) until there are three answers
to learn from. If a supplement already has a `supplement_log` row for that
day from another source (manual log, import), the proposal says taken,
with that row's dose (`from_log` in the JSON). During an experiment the
scheduled arm still wins; a log row on an OFF evening marks the item `?`
so the contradiction is visible.

**"Today" is the server's local date.** "Yesterday", the experiment's
evening and the open days are computed from the local date of the machine
running `biohub` (the dashboard server, the cron host). Set `TZ` there
(e.g. `TZ=Europe/Berlin` in the dashboard's environment and the cron),
otherwise a UTC server switches days at 01:00/02:00 German time.

## 2. Environment

| Variable | Purpose |
|----------|---------|
| `BIOHUB_PUBLIC_URL` | Public HTTPS base URL of the dashboard, e.g. `https://biohub.example.org`. Used for the Mini App link (`miniapp_url`). |
| `TELEGRAM_BOT_TOKEN` | The bot's token. Turns on Telegram `initData` verification for `/api/checkin` (only that route). |
| `BIOHUB_TELEGRAM_USER_IDS` | Comma-separated Telegram user ids allowed to use the Mini App. |
| `BIOHUB_CHECKIN_ALLOW_UNAUTHENTICATED` | `1` allows requests without `initData` even when a token is set (browser use). |

**Only `/api/checkin` is Telegram-gated.** `/api/experiments` (and the
`/experiments` page) is a read-only dashboard route like all the others:
no Telegram check, so protect the dashboard yourself (see Privacy).

**Fail-closed rule** for `/api/checkin`. Without `TELEGRAM_BOT_TOKEN` it
behaves like the rest of the dashboard (open). With a token set, a
request needs valid, fresh (< 24 h) `initData` from an allowed user id,
or it gets 401. A plain browser visit has no `initData`, so it only works
with `BIOHUB_CHECKIN_ALLOW_UNAUTHENTICATED=1`. Saves are stored with
channel `miniapp` when `initData` came along, else `dashboard`.

## 3. OpenClaw / Telegram

Enable inline buttons in your OpenClaw config:

```json5
{ channels: { telegram: { capabilities: { inlineButtons: "allowlist" } } } }
```

(`"dm"` or `"all"` also work.) The agent sends the message with two
buttons; the exact payload is in the `biohub` skill (`clawhub/biohub/SKILL.md`,
section "Daily check-in"):

- **[✓ Passt]**, a callback `checkin:confirm:<date>`. The agent runs
  `biohub checkin confirm --date <date> --channel button`.
- **[Anpassen]**, a `web-app` button opening `miniapp_url`.

`biohub checkin show --json` also lists `open_dates`: days of the last
week without a check-in (oldest first; today and the date the message is
about are left out). The skill offers
to fill them, one message per date, at most three.

**Do I need to register the Mini App with BotFather?** Believed no, not
verified end to end: Telegram's `web_app` buttons in *inline keyboards*
open any HTTPS URL, with no BotFather Mini App registration (that is only
needed for menu buttons and `t.me/bot/app` links). What I verified: the
OpenClaw docs describe this `web-app` button type and state it only works
in private chats between a user and the bot. The Mini App needs a
publicly reachable **HTTPS** URL.

### Morning cron

```bash
openclaw automations create "0 8 * * *" \
  "Run the biohub daily check-in flow from the biohub skill." \
  --name "biohub check-in" --tz "Europe/Berlin" --session isolated
```

No `--announce`: the agent sends the message itself (with buttons).

## 4. Run an experiment

```bash
biohub experiment start --item 1                 # 28 evenings from tomorrow
biohub experiment start --item 1 --days 28 --outcomes deep_sleep_hours,hrv_ms
biohub experiment status
biohub experiment extend ID [--days 28]          # append more evenings
biohub experiment stop ID
```

Evenings are randomised in blocks of two (each pair has one ON and one
OFF). The check-in then proposes the arm automatically and the morning
message adds "Experiment Magnesium: heute Abend AN/AUS (Tag 9/28)". One
experiment per item at a time. `--days` must be even and at least 8.
`--start` may be today (tonight is the first evening) or later, never in
the past: evenings that already happened can't be randomised.
The first outcome is the **primary** one (default list starts with
`hrv_ms`); the night after evening D is read from `daily_metrics` on D+1.

## 5. Read the report

```bash
biohub experiment report [ID] [--json]
```

or the dashboard page `/experiments`.

![Experiment report](../screenshots/15-experiment.png)

- **Haupt-Messwert** = the primary outcome. The overall verdict is
  *only* its verdict.
- Per outcome: mean ON minus mean OFF, a 90 % interval, and the
  probability that the effect is in the good direction (lower is better
  for resting HR).
- **vorläufig** (provisional): while the experiment is still running,
  every verdict is marked "vorläufig" ("Gesamt (vorläufig): …"); it can
  still change.
- **wirkt wahrscheinlich** (likely helps): primary at 95 %, other outcomes
  at 99 % (the 90 % interval excludes 0). Same thresholds mirrored for
  "harms". **kein nennenswerter Effekt** (likely no effect): the whole
  interval is tiny (within ±0.5 SD).
- **unklar**: neither. Once the experiment is finished the report
  suggests "Tipp: um 28 Abende verlängern — `biohub experiment extend
  <ID>`". `extend` appends 28 more evenings (`--days`, even, ≥ 2),
  randomised in new blocks of two with a new seed (stored in
  `experiment_extensions`), and sets the experiment back to "läuft".
  The new block starts right after the last evening if that is still
  ahead, else tonight; the days in between are a gap that is neither
  analysed nor counted for adherence. The report then analyses all
  scheduled evenings. A stopped experiment can't be extended.
- **zu wenig Daten**: fewer than 10 evenings with a measurement per arm.
  Nothing is claimed; the page shows only the counts (no effect,
  interval or chance).
- **Eingehalten** (adherence): share of the scheduled evenings so far
  (before today) where your answer matched the arm. Yesterday's evening
  only counts once answered (that answer is due in this morning's
  check-in); an older unanswered evening counts as not kept. The same
  number in `status`, `report` and on the page. Under 80 % shows a
  warning; analysis still uses the scheduled arm (intention-to-treat).
- **Carry-over**: "möglicher Übertrag" means OFF evenings after an ON
  evening look different from OFF after OFF. `not_testable` (JSON)
  means fewer than 6 evenings in a group, so the check was skipped.

## Privacy

The dashboard's other routes are **unauthenticated**. If it is reachable
from the internet, put it behind your own auth or VPN (reverse proxy
basic auth, Tailscale, ...), and let only `/checkin`, `/api/checkin` and
the Next.js assets bypass it for Telegram. Alternatively set
`TELEGRAM_BOT_TOKEN` and `BIOHUB_TELEGRAM_USER_IDS` so check-in requests
need a verified Telegram user. That gate covers `/api/checkin` only:
`/api/experiments` and `/experiments` are read-only dashboard routes like
the others, **not** Telegram-gated; keep them behind your own auth too.
