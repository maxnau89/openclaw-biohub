# Daily check-in in chat + N-of-1 experiments — design

Date: 2026-12-08 · Issue #6 · Status: approach C chosen by the maintainer

## Intent

Two linked wishes:

1. **Logging must be effortless.** Today an intake is logged in the
   dashboard, one at a time. Benchmark: WHOOP's Journal, which remembers
   previous answers. biohub goes further: a **daily check-in in the
   chat window** (Telegram via an OpenClaw agent), **maximally
   pre-filled** from what the user usually does, confirmed with **one
   tap** in the normal case.
2. **N-of-1 experiments (#6).** "Does magnesium before sleep help *me*?"
   biohub randomises ON/OFF evenings, the check-in tells the user what to
   do tonight and records whether they did it, and biohub reports the
   effect with honest uncertainty. First experiment: magnesium before
   sleep; later behaviours such as a caffeine cut-off.

The check-in is the core; experiments plug into it (instruction line +
adherence).

## Goals

- G1. **Check-in items**: what the check-in asks, either a supplement
  (linked to `supplements`) or a behaviour (free label, e.g. "No caffeine
  after 2 pm"). Optional default dose/unit.
- G2. **Pre-filled proposal** per date, learned from history (v1
  heuristic below), plus tonight's experiment instructions.
- G3. **Answer channels**, all writing the same tables:
  - Telegram message by the agent with **[✓ Passt]** (accept the
    proposal as is) and **[Anpassen]** (opens the Mini App);
  - **Telegram Mini App** = mobile-first `/checkin` page in the
    dashboard, everything pre-filled, toggles + dose steppers, one
    submit;
  - CLI and the dashboard page in a normal browser.
- G4. **Experiments**: start, blocked randomisation, schedule, adherence,
  analysis, report (CLI JSON + dashboard page).
- G5. **Compatibility**: confirmed supplement answers also land in
  `supplement_log` (source `checkin`) so the existing supplement
  correlations keep working.
- G6. OpenClaw skill + guide describe the morning flow and the exact
  Telegram message/buttons, so any OpenClaw user can wire it up.

## Non-goals (v1)

- Learning by ML; the predictor is an explainable heuristic.
- Blinding, placebo, multi-arm experiments, crossover with washout.
- Nutrition/mood journal questions (the item model allows them later).
- biohub Recovery v1 as an experiment outcome (it lives in the
  dashboard's TypeScript; v1 uses `daily_metrics` columns).
- Running the agent/Telegram plumbing inside biohub (that is OpenClaw's
  job; biohub provides CLI + page + skill docs).

## Anti-goals

- A check-in that takes longer than WHOOP's journal in the normal case.
- Claiming a supplement "works" from too little data, or wording that
  sounds like medical advice.
- An LLM round-trip per toggle (that is why adjustments go to the Mini
  App, not to chat buttons).

## Approaches

Data model: **A (chosen)** a generic experiment/check-in module for
supplements *and* behaviours; B supplement-only on `supplement_log`
(rework needed for behaviours); C reuse `tracking_phases` (phases are
windows, not randomised days; rejected).

Chat UX: A agent buttons only (LLM per tap, slow, bad for doses);
B Mini App only (fast, but no one-tap path from the chat message);
**C (chosen) both**: one-tap [✓ Passt] via agent, [Anpassen] opens the
Mini App.

## Design

### Data (health.db, created idempotently by the code that uses it)

- `checkin_items(id, kind 'supplement'|'behavior', label, supplement_id
  NULL, default_dose REAL NULL, unit TEXT NULL, active INTEGER, sort
  INTEGER, created_at)`
- `checkins(date TEXT PK, answered_at, channel 'button'|'miniapp'|
  'dashboard'|'cli', edited INTEGER)` — one per day.
- `checkin_answers(date, item_id, done INTEGER, dose REAL NULL, PK(date,
  item_id))`
- `experiments(id, name, item_id, outcomes TEXT json, start_date, days,
  block_size, seed, status 'running'|'finished'|'stopped', created_at)`
- `experiment_schedule(experiment_id, date, arm 'on'|'off',
  PK(experiment_id, date))`
- Supplement answers with `done=1` upsert one `supplement_log` row
  (`source='checkin'`, `taken_at` = date + `T21:00:00` by default
  (builder call), dose from the answer); `done=0` or a later edit removes
  that checkin-sourced row. Rows from other sources are never touched.

### Pre-fill heuristic v1 (`pipeline/checkin.py`)

For date `d` and each active item:
1. If a running experiment covers `d` for this item → `done` = arm.
2. Else, look at the item's answers on the last 8 same weekdays: if ≥ 3
   answered, `done` = majority; else majority of the last 14 days with
   ≥ 3 answers; else `done` = 0 for behaviours, last known for
   supplements (or 0).
3. `dose` = dose of the most recent `done=1` answer, else
   `default_dose`.
4. Each proposed value carries `confidence` = share of the majority
   (1.0 for experiment days). Items with confidence < 0.7 are flagged
   `unsure` (shown with "?" in the message).

### What the check-in covers (timing)

The morning check-in asks about **yesterday** (`date = today − 1`)
and announces **tonight's** experiment arm. Experiment arm dates are
evening dates; the outcome of evening `d` is the night `d → d+1`. The
builder verifies which `daily_metrics.date` holds that night per source
(WHOOP cycle convention) and documents the mapping in one function
`outcome_date(evening_date)`.

### CLI (`biohub …`)

- `checkin items list|add|disable` (`add --supplement NAME` or
  `--behavior LABEL`, `--dose`, `--unit`)
- `checkin show [--date D] [--json]` → proposal: date, items (label,
  done, dose, unit, confidence, unsure, from_experiment), tonight's
  instructions, `already_answered`, `miniapp_url`
- `checkin confirm [--date D] [--channel button]` → stores the proposal
  as answers (idempotent; refuses to overwrite an edited check-in unless
  `--force`)
- `checkin set --date D --item ID --done 0|1 [--dose X]`
- `experiment start --item ID --days 28 [--outcomes …] [--start D]`,
  `experiment status`, `experiment report [ID] [--json]`,
  `experiment stop ID`

### Experiment design + analysis (`pipeline/experiments.py`)

- Blocked randomisation, block size 2 (each pair of evenings has one ON,
  one OFF), seeded and stored; default 28 days, start tomorrow.
- One experiment per item at a time.
- Default outcomes: `hrv_ms`, `resting_hr`, `deep_sleep_hours`,
  `sleep_efficiency`, `sleep_hours`, `recovery_score`.
- Source: within the experiment window, the `daily_metrics` source with
  the most core rows (hrv or recovery); named in the report.
- Analysis (intention-to-treat on the schedule; adherence reported):
  per outcome mean ON − mean OFF, 90 % interval (Welch), probability
  that the effect is in the "good" direction (normal approximation,
  flat prior; lower is better for resting_hr), effect in plain words.
  Adherence = share of schedule days whose answer matches the arm;
  < 80 % → warning. Carry-over check: OFF evenings after an ON vs after
  an OFF; flag if the difference exceeds half the main effect.
- Verdict only with ≥ 10 evenings per arm that have an outcome; else
  "still running / too little data".
- Wording: "likely helps / likely no effect / unclear", never medical.
- *Builder calls approved by the controller (2026-12-08, after Task 4
  review):*
  - **Primary outcome** = the first in the experiment's outcome list
    (`primary: true` on its entry). Primary: "likely helps" at
    P(good) ≥ 0.95, "likely harms" at ≤ 0.05; every other outcome needs
    ≥ 0.99 / ≤ 0.01. `overall_verdict` = the primary's verdict; if the
    primary lacks data it is "too little data" (no fallback to a
    secondary). Guarded by a 1,000-run null simulation test: false
    "likely helps" for the primary ≤ 7 % (measured 4.9 %).
  - **P(good) on the t scale:** z = (effect/SE) · 1.645 / t95(df),
    P = Φ(±z), so P(good) ≥ 0.95 exactly when the 90 % interval excludes
    0 on the good side (never "likely helps" while the interval includes 0).
  - **Pending outcomes:** evenings whose outcome date is today or later
    (running experiment) are left out entirely, not counted as
    `missing_outcome`.
  - **"likely no effect"** = the whole 90 % interval lies within
    ±0.5·SD of the OFF values. When the primary is "unclear" the report
    carries `hint: "extend by 28 evenings"` (CLI: "Tipp: um 28 Abende
    verlängern").
  - **Carry-over** is only tested when both groups (OFF after ON, OFF
    after OFF) have n ≥ 6; otherwise `carryover: "not_testable"`
    (`carryover_flag` null). `carryover_n` reports both group sizes.
- *Controller rulings after the whole-branch review (2026-12-08):*
  - **Extend:** `biohub experiment extend ID [--days 28]` appends `days`
    evenings (even, ≥ 2) right after the last schedule date as new
    blocks of two with a new seed, recorded in `experiment_extensions
    (experiment_id, first_date, days, seed)`; `experiments.days` grows,
    status back to running (refused for stopped, an inactive item,
    another running experiment on the item, or a first new evening in
    the past; superseded, see residual round). The report analyses the
    whole schedule. The hint (CLI:
    "Tipp: um 28 Abende verlängern — `biohub experiment extend <ID>`")
    only appears when the experiment is **finished** and unclear.
  - **Provisional:** `provisional: true` while running; CLI and page
    mark verdicts "vorläufig".
  - **Adherence** has one definition (status, report, page): the
    scheduled evenings before today; yesterday's only once answered,
    older unanswered = not kept.
  - *Residual round:* extend starts at max(today, last evening + 1); a gap
    is allowed and is neither scheduled, analysed nor counted for
    adherence. `end_date` = MAX(schedule date), auto-finish and day
    counting use the actual schedule. `open_dates` leaves out the
    proposal's own date. `start` refuses an inactive item (disabled or
    supplement deleted).
  - **Start in the past** is refused (internal `allow_past` for the demo
    seed and tests).
  - A non-checkin `supplement_log` row on D proposes done (its dose,
    `from_log: true`); on an OFF experiment evening the arm wins and the
    item is `unsure`.
  - German for "likely no effect": "kein nennenswerter Effekt".

### Dashboard

- `/checkin` page: mobile-first, dark like the rest, pre-filled
  toggles and dose steppers, experiment hint, one submit; works inside
  Telegram (uses `Telegram.WebApp` theme + `ready()`/`close()` if
  present) and in a normal browser.
- API `/api/checkin` GET (proposal) / POST (answers) calling the same
  logic as the CLI (builder call: shell out to the Python CLI with
  `--json`, like other routes use the pipeline, or a thin TS port; one
  source of truth preferred).
- **Auth inside Telegram:** if `initData` is present, verify the
  Telegram HMAC with `TELEGRAM_BOT_TOKEN` and accept only user ids in
  `BIOHUB_TELEGRAM_USER_IDS`; reject stale `auth_date` (> 24 h).
  Without `initData`, behave like the rest of the dashboard. Only
  `/api/checkin` is gated; `/api/experiments` is a read-only dashboard
  route like the others.
- `/experiments` page: running/finished experiments, schedule strip
  (ON/OFF/answered), per-outcome effect with interval.

### OpenClaw skill + guide

- `clawhub/biohub/SKILL.md`: section "Daily check-in": morning cron
  runs `biohub checkin show --json`, sends the message (sketch below)
  with buttons `[✓ Passt]` (callback → `biohub checkin confirm --date D
  --channel button`, then reply "Gespeichert ✓") and `[Anpassen]`
  (Mini App button with `miniapp_url`). Skip if `already_answered`.
- `docs/guides/daily-checkin.md`: setup incl. `BIOHUB_PUBLIC_URL`,
  Telegram bot token, user id allowlist, OpenClaw
  `channels.telegram.capabilities.inlineButtons`, cron example.

```
Check-in für gestern (Mo)
  Magnesium 400 mg ✓ · Kreatin 5 g ✓ · Kein Koffein nach 14 Uhr ✗ ?
  Experiment Magnesium: heute Abend AUS (Tag 9/28)
  [✓ Passt]  [Anpassen]
```

### Wiring the maintainer's own agent

Configuring the maintainer's OpenClaw box (cron, Telegram capability,
public URL) is a deployment step after the merge, done with the
maintainer, not part of the repo work.

## Testing

- Python: pre-fill heuristic (weekday majority, fallback, experiment
  override, dose carry-over, confidence), confirm idempotency + edit
  protection, supplement_log sync (insert/remove, other sources
  untouched), randomisation (balanced blocks, seeded, stored),
  analysis on synthetic data with a known effect (detects it) and with
  none (unclear), adherence + carry-over flags, minimum-data rule,
  outcome_date mapping.
- Dashboard: initData HMAC verification (valid, tampered, stale,
  wrong user), proposal → form state, build.
- Fixtures: seed scenario with items, 6 weeks of answers and a
  finished magnesium experiment with a small real effect, for
  screenshots.

## Left to the builder

- Exact Python/TS split for `/api/checkin`.
- Default `taken_at` time for check-in supplement rows.
- Page styling within the existing design.
