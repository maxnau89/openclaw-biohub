# Daily check-in + N-of-1 experiments Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** One-tap, pre-filled daily check-in (chat + Telegram Mini App) that also drives randomised N-of-1 experiments with an honest effect report.

**Architecture:** Python package modules `biohub/checkin.py` and `biohub/experiments.py` own all logic and state in `health.db`; `biohub` CLI subcommands expose them with `--json`; the dashboard calls the same CLI via `execFile` for `/api/checkin` and `/api/experiments` and renders `/checkin` (Mini App) and `/experiments`; the OpenClaw skill describes the Telegram flow.

**Tech Stack:** Python 3.11+ (stdlib only: sqlite3, statistics, random, math), pytest; Next.js + TypeScript + vitest.

**Spec:** `docs/superpowers/specs/2026-12-08-checkin-experiments-design.md`

## Global Constraints

- Tables exactly as in the spec: `checkin_items`, `checkins`, `checkin_answers`, `experiments`, `experiment_schedule`; created idempotently (`CREATE TABLE IF NOT EXISTS`) by an `ensure_schema(conn)` in `biohub/checkin.py`, called by every entry point; also appended to `db/schema.sql`.
- DB path: `HEALTH_DB` from `pipeline/paths.py` (follow how `biohub/body_comp.py` resolves it); every public function takes an optional `db_path` for tests.
- Pre-fill v1: experiment arm wins; else majority over last 8 same weekdays if ≥ 3 answers; else majority of last 14 days if ≥ 3 answers; else 0 (behaviour) / last known or 0 (supplement); dose = last `done=1` dose else `default_dose`; `confidence` = majority share (1.0 on experiment days); `unsure` iff confidence < 0.7.
- Check-in default date = today − 1 (local date); experiment instruction = tonight (today).
- Supplement sync: `done=1` → upsert one `supplement_log` row with `source='checkin'`, `taken_at = '<date>T21:00:00'`, dose from the answer; `done=0`/edit → delete that checkin row; never touch other sources.
- Experiments: block size 2, seeded, stored; default 28 days, start tomorrow; one running experiment per item; default outcomes `hrv_ms, resting_hr, deep_sleep_hours, sleep_efficiency, sleep_hours, recovery_score`; lower is better for `resting_hr`.
- Analysis: ITT on schedule; mean ON − mean OFF; 90 % Welch interval; P(good direction) by normal approx; adherence warning < 80 %; carry-over flag if |OFF-after-ON − OFF-after-OFF| > 0.5·|effect|; verdict only with ≥ 10 evenings with outcome per arm; verdict words: "likely helps" (P ≥ 0.9 good), "likely harms" (P ≤ 0.1), "likely no effect" (90 % interval within ±0.2 SD of OFF values), else "unclear".
- Telegram Mini App auth: verify `initData` HMAC-SHA256 per Telegram spec (secret = HMAC_SHA256("WebAppData", bot_token)), `TELEGRAM_BOT_TOKEN`, allowlist `BIOHUB_TELEGRAM_USER_IDS` (comma-separated), reject `auth_date` older than 24 h; without initData behave like other routes.
- `miniapp_url` = `$BIOHUB_PUBLIC_URL` + `/checkin?date=<D>` (respect `NEXT_PUBLIC_BASE_PATH` if the public URL doesn't include it — builder documents); `null` if unset.
- Dashboard → Python: `execFile('python3', ['-m','biohub', ...], {cwd: BIOHUB_HOME, input/stdin JSON})` — never string-interpolated shell commands.
- No medical claims; wording "likely helps / likely no effect / unclear". No personal data in committed files.
- Tests run on a machine with node and pytest (this Mac has neither): Python `python3 -m pytest -q`, dashboard `cd dashboard && npx tsc --noEmit -p . && npx vitest run && npm run build`.

## Review Focus

1. Check-in answered twice (button tap + later Mini App edit) → the edit wins, supplement_log stays consistent (exactly one checkin row or none). Pinned in Task 1.
2. Item disabled mid-experiment or supplement deleted → `show`/`report` don't crash; experiment shows "item inactive". Pinned in Task 3.
3. Days without any outcome data (band not worn) → excluded from analysis, counted and reported. Pinned in Task 4.
4. Tampered / foreign / stale Telegram initData → 401, nothing written. Pinned in Task 5.
5. Brand-new user with zero history → proposal is all-OFF with `unsure`, no exception; `checkin show` works on an empty DB. Pinned in Task 2.

---

### Task 1: Check-in store, items, answers, supplement sync

**Files:**
- Create: `biohub/checkin.py`, `tests/test_checkin_store.py`
- Modify: `biohub/cli.py` (subcommands `checkin items list|add|disable`, `checkin set`), `db/schema.sql`

**Interfaces — Produces:**
- `ensure_schema(conn) -> None`
- `add_item(kind: str, label: str | None = None, supplement: str | None = None, dose: float | None = None, unit: str | None = None, db_path=None) -> dict` (supplement name resolved/created in `supplements`; label defaults to supplement name)
- `list_items(active_only=True, db_path=None) -> list[dict]`, `disable_item(item_id, db_path=None) -> None`
- `save_answers(date: str, answers: list[dict{item_id, done, dose}], channel: str, edited: bool, db_path=None) -> dict` (replaces that date's answers, writes `checkins`, syncs supplement_log)
- `get_answers(date, db_path=None) -> dict | None`

- [ ] **Step 1: Failing tests:** add supplement item creates/links `supplements` row; behaviour item; list/disable; `save_answers` writes checkins + answers; supplement `done=1` creates exactly one `supplement_log` row `source='checkin'`, `taken_at='2026-12-07T21:00:00'`, dose; re-save with `done=0` removes it; re-save with new dose updates it (still one row); a manual `supplement_log` row on the same day is untouched (Review Focus 1); `ensure_schema` twice is a no-op.
- [ ] **Step 2:** run → FAIL. **Step 3:** implement + CLI subcommands (JSON output like `log phase`). **Step 4:** full pytest → PASS. **Step 5:** commit `feat(checkin): items, answers store, supplement_log sync`.

### Task 2: Pre-filled proposal + show/confirm

**Files:**
- Modify: `biohub/checkin.py`, `biohub/cli.py`; Test: `tests/test_checkin_proposal.py`

**Interfaces:**
- Consumes: Task 1.
- Produces: `propose(date: str | None = None, db_path=None, today: date | None = None) -> dict` returning `{date, weekday, already_answered, items: [{item_id, kind, label, done, dose, unit, confidence, unsure, from_experiment}], tonight: [{experiment_id, item_id, label, arm, day, days}], miniapp_url}`; `confirm(date=None, channel='button', force=False, db_path=None) -> dict` (stores the proposal; if the date was answered with `edited=1` and not `force` → returns `{status: 'kept_edit'}` without writing); CLI `checkin show [--date] [--json]`, `checkin confirm [--date] [--channel] [--force]`. Human (non-JSON) `show` prints the chat message format from the spec.
- Experiment hooks are called via `experiments.arm_for(item_id, date, conn)` and `experiments.tonight(date, conn)` — in this task implement them as functions in `biohub/experiments.py` returning `None` / `[]` (Task 3 fills them).

- [ ] **Step 1: Failing tests:** weekday majority (3 of last Mondays ON → ON on a Monday, confidence 1.0 or share); fallback to 14-day majority; empty DB → all OFF, `unsure`, no exception (Review Focus 5); dose carry-over from last ON; default_dose fallback; `unsure` at 0.6; `already_answered`; `confirm` idempotent; `confirm` after an edited save → `kept_edit`, `--force` overwrites; `miniapp_url` from env `BIOHUB_PUBLIC_URL` (None when unset); `today` injectable for determinism.
- [ ] **Step 2–4:** RED → implement → full pytest GREEN.
- [ ] **Step 5:** commit `feat(checkin): pre-filled proposal, show/confirm CLI`.

### Task 3: Experiments — schedule, lifecycle, check-in integration

**Files:**
- Modify: `biohub/experiments.py`, `biohub/cli.py`; Test: `tests/test_experiments_schedule.py`

**Interfaces:**
- Consumes: Task 1–2.
- Produces: `start(item_id, days=28, outcomes=None, start=None, seed=None, db_path=None, today=None) -> dict` (refuses a second running experiment for the item; days must be even ≥ 8); `status(db_path=None, today=None) -> list[dict]` (day x/N, adherence so far, item_active); `stop(experiment_id, db_path=None)`; `arm_for(item_id, date, conn) -> 'on'|'off'|None`; `tonight(date, conn) -> list[dict]`; status auto-`finished` after the last date; `outcome_date(evening_date: str, source: str) -> str` (document the per-source night convention found in the adapters' rollups; tests pin WHOOP and one other source).
- CLI: `experiment start --item ID [--days] [--outcomes a,b] [--start D]`, `experiment status`, `experiment stop ID` (JSON).

- [ ] **Step 1: Failing tests:** each block of 2 evenings has exactly one ON; same seed → same schedule; stored rows = days; second start for same item refused; proposal on an experiment evening uses the arm with confidence 1.0 and `from_experiment`; `tonight` lists today's arm with day index; disabled item mid-experiment → `status` reports `item_active: false`, `propose` skips it without crash (Review Focus 2); auto-finish; `outcome_date` mapping.
- [ ] **Step 2–4:** RED → implement → full pytest GREEN.
- [ ] **Step 5:** commit `feat(experiments): blocked randomisation, lifecycle, check-in arms`.

### Task 4: Experiment analysis + report

**Files:**
- Modify: `biohub/experiments.py`, `biohub/cli.py`; Test: `tests/test_experiments_report.py`

**Interfaces:**
- Produces: `report(experiment_id=None, db_path=None, today=None) -> dict` (latest experiment if None): `{experiment, source, evenings: {on, off, with_outcome_on, with_outcome_off, missing_outcome}, adherence, adherence_warning, outcomes: [{key, label, unit, mean_on, mean_off, effect, ci90: [lo, hi], p_good, verdict, carryover_flag}], overall_verdict, enough_data}`; CLI `experiment report [ID] [--json]` (human output: one line per outcome in plain words).

- [ ] **Step 1: Failing tests:** synthetic 28-evening experiment with +6 ms HRV on ON nights and noise sd 3 → `likely helps` for hrv_ms, p_good ≥ 0.9; no-effect data → `likely no effect` or `unclear`, never `likely helps`; resting_hr lower = good direction; < 10 per arm → `enough_data: false`, verdict `unclear`/"too little data"; missing outcome days excluded and counted (Review Focus 3); adherence 70 % → warning; carry-over flag on constructed carry-over data; source = most core rows in window.
- [ ] **Step 2–4:** RED → implement (stdlib only; Welch df + t quantile via a small approximation or normal for df ≥ 30 — document) → full pytest GREEN.
- [ ] **Step 5:** commit `feat(experiments): effect report with uncertainty`.

### Task 5: Dashboard API + Telegram initData auth

**Files:**
- Create: `dashboard/src/lib/telegram-auth.ts` (+ `.test.ts`), `dashboard/src/lib/biohub-cli.ts` (execFile wrapper), `dashboard/src/app/api/checkin/route.ts`, `dashboard/src/app/api/experiments/route.ts`

**Interfaces:**
- Produces: `verifyInitData(initData: string, botToken: string, allowedIds: string[], now?: number): { ok: true; userId: string } | { ok: false; reason: string }`; `runBiohub(args: string[], stdin?: string): Promise<unknown>` (JSON parse, timeout 20 s, error → thrown with stderr tail); GET `/api/checkin?date=` → proposal; POST `/api/checkin` body `{date, answers, initData?}` → `save_answers` with channel `miniapp` (header/body initData verified when present; if `TELEGRAM_BOT_TOKEN` set and request comes with initData that fails → 401); GET `/api/experiments` → status + reports.
- Python side: add `checkin save --date D --channel C --json-stdin` to the CLI (reads answers JSON from stdin, calls `save_answers(edited=True)`).

- [ ] **Step 1: Failing tests (vitest):** valid initData (built in the test with a known token) → ok + user id; tampered hash → fail; user not in allowlist → fail; `auth_date` 25 h old → fail (Review Focus 4). Python test for `checkin save --json-stdin`.
- [ ] **Step 2–4:** RED → implement → `npx tsc --noEmit`, vitest, build, full pytest GREEN.
- [ ] **Step 5:** commit `feat(dashboard): check-in/experiments API with Telegram initData auth`.

### Task 6: `/checkin` Mini App page

**Files:**
- Create: `dashboard/src/app/checkin/page.tsx` (+ small components if needed)

**Interfaces:** Consumes Task 5 API. Page: date header ("Check-in für gestern (Mo)"), one row per item (toggle, dose stepper ±, unit; `?` marker for unsure), experiment hint line, one primary "Speichern" button; after save: "Gespeichert ✓" and `Telegram.WebApp.close()` when inside Telegram (load `https://telegram.org/js/telegram-web-app.js`, call `ready()`, use theme colours if present); sends `initData` with POST. Not wrapped in the dashboard's heavy layout; mobile-first, matches the dark style. UI copy German as in the spec sketch (the maintainer's language) — builder call: keep strings in one const object so they can be localised later.

- [ ] **Step 1:** implement; pure helpers (proposal → form state, form state → answers payload) in a `.ts` file with vitest tests (dose stepper bounds ≥ 0, unchanged form → identical payload).
- [ ] **Step 2:** tsc + vitest + build GREEN. **Step 3:** commit `feat(dashboard): /checkin Telegram Mini App`.

### Task 7: `/experiments` page

**Files:**
- Create: `dashboard/src/app/experiments/page.tsx`; Modify: dashboard navigation (add link where other pages are linked)

**Interfaces:** Consumes `/api/experiments`. Running experiment: name, day x/N, schedule strip (ON/OFF cells, answered/adherent marker), adherence %. Report per outcome: effect with 90 % interval bar around 0, verdict word, data counts, warnings (adherence, carry-over, too little data), disclaimer "Not medical advice".

- [ ] **Step 1:** implement; pure helpers (interval → bar geometry, verdict → colour) with vitest tests.
- [ ] **Step 2:** tsc + vitest + build GREEN. **Step 3:** commit `feat(dashboard): experiments page`.

### Task 8: Skill, guide, seed scenario, release notes

**Files:**
- Modify: `clawhub/biohub/SKILL.md`, `fixtures/seed.py`, `README.md`, `CHANGELOG.md` (`[Unreleased]`)
- Create: `docs/guides/daily-checkin.md`, `tests/test_checkin_seed.py`, `docs/screenshots/14-checkin.png`, `docs/screenshots/15-experiment.png`

- [ ] **Step 1:** SKILL.md "Daily check-in" section: morning flow, exact commands, the message format and the two buttons (OpenClaw `presentation.blocks` buttons: `[✓ Passt]` callback value `checkin:confirm:<date>`, `[Anpassen]` Mini App/web_app button with `miniapp_url`), what to do on callback, skip when `already_answered`, experiment report on request ("Wirkt Magnesium?" → `experiment report`).
- [ ] **Step 2:** guide: env vars (`BIOHUB_PUBLIC_URL`, `TELEGRAM_BOT_TOKEN`, `BIOHUB_TELEGRAM_USER_IDS`), OpenClaw `channels.telegram.capabilities.inlineButtons`, cron example, Mini App registration via BotFather not required for web_app inline buttons (verify and state), privacy note.
- [ ] **Step 3:** `seed.py --scenario checkin`: items Magnesium 400 mg, Kreatin 5 g, behaviour "Kein Koffein nach 14 Uhr"; 6 weeks of answers with weekday patterns; a finished 28-evening magnesium experiment with a small real deep-sleep/HRV effect in the WHOOP daily_metrics; test asserts tables populated and `report` returns `enough_data: true`.
- [ ] **Step 4:** screenshots (controller step on the test machine): `/checkin` at 390×844 @3x, `/experiments` report.
- [ ] **Step 5:** README "New" section + CHANGELOG Unreleased; full pytest + vitest + build GREEN; commit `docs: daily check-in + experiments guide, seed, screenshots`.
