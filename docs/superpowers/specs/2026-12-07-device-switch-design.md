# Any-device switching + biohub Recovery — design

Date: 2026-12-07 · Status: approved approach (B), builder calls marked

## Intent

v0.6/Unreleased made WHOOP → OpenStrap seamless. This generalises it: a
user can move from **any** wearable to **any** other (Oura → Garmin,
WHOOP → Apple Watch, Garmin → WHOOP, ...) and the dashboard keeps one
continuous history with minimal disruption.

The blocker is scores. Only WHOOP, Oura and OpenStrap write a vendor
`recovery_score`; Garmin, Fitbit and Apple Health write none. A switch to
one of those would end the recovery chart. The maintainer chose
**approach B**: biohub computes its **own recovery score** from HRV,
resting HR and sleep, identically for every device, clearly labelled as
"biohub". This deliberately lifts the OpenStrap spec's "no own score"
non-goal: we still never pass one vendor's score off as another's; the
biohub score is our own, named, and computed the same way on both sides
of a switch.

## Goals

- G1. **Switch timeline for any sources.** Replace the single
  WHOOP-ranked switch with a timeline of segments, supporting several
  switches (A → B → C) and any adapter.
- G2. **biohub Recovery v1**, a device-independent 0–100 score per day
  from each source's own HRV/RHR/sleep baseline.
- G3. **Recovery display mode.** If any judged segment's (§3) primary
  source has no vendor recovery, the recovery views show biohub
  Recovery for the *whole* history (one algorithm, one line); otherwise
  vendor scores as today. A toggle on the recovery card switches between the two.
- G4. **Device-neutral continuation** of the WHOOP-raw-bound recovery
  array for any non-WHOOP primary, plus the existing OpenStrap
  workouts/sleep continuation keyed on segments instead of one date.
- G5. **Generic switching guide** `docs/guides/switching-devices.md`
  (WHOOP→OpenStrap guide stays, linked) and a README section with a
  screenshot.
- G6. **Demo data:** a seed scenario that shows a switch to a device
  without vendor recovery.
- G7. v0.7.0 release prep (CHANGELOG, CLAWSCAN, README); merge/tag only
  after the maintainer approves.

## Non-goals

- Strain for devices without one (gaps stay gaps, marker explains).
- Porting workouts/sleep-detail continuation for Garmin/Fitbit/Oura/
  Apple raw DBs (only OpenStrap has it; others' workout lists end at the
  switch).
- Bio Age HR-zone/strength markers and `whoop_pattern_engine.py` for
  non-WHOOP sources.
- Using biohub Recovery in the Python coach/insights (dashboard only).
- Cross-device calibration of absolute HRV/RHR values (devices measure
  differently; baselines are per source).

## Anti-goals

- Splicing two vendors' scores into one line without a marker.
- Presenting biohub Recovery as a WHOOP/Oura score or as medical advice.
- Flickering markers from sync lag or short charging gaps.

## Approaches (for the score)

| | Approach | Trade-off |
|---|---|---|
| A | Honest gap: recovery ends at the switch | No work, but the card is empty for Garmin/Fitbit/Apple switchers. |
| **B (chosen)** | biohub's own score from HRV/RHR/sleep for every source | Continuous line across any switch; cost: our own algorithm, labelled. |
| C | Rescale vendor scores onto each other | Fakes continuity; violates the anti-goal. Rejected. |

## Design

### 1. Switch timeline (`dashboard/src/lib/source-merge.ts`)

- **Core data** for a source on a date: `hrv_ms != null || recovery_score != null`.
- **Active intervals** per source: its core dates merged into intervals,
  joining gaps of ≤ `SWITCH_MIN_SILENT_DAYS` (3) days. If a source's last
  core date is within 3 days of the newest date in the whole table, its
  last interval extends to that newest date (sync lag is not a switch).
- **Primary per date:** the best-ranked source whose interval covers the
  date; if none covers it, the previous primary carries on (scores for
  that day stay null). Before the first covered date there is no primary;
  those dates fall back to the best-ranked row as today.
- **Excursion absorption** (maintainer to confirm): a segment whose
  primary B sits between two segments of the *same* primary A
  (A → B → A) and spans fewer than `EXCURSION_MAX_DAYS` (7) days is
  absorbed into A. Those dates keep A as primary (A's scores if A has a
  row that day, else null) and neither switch is emitted. Applied inside
  `primaryByDate`, so switches, `mergeDaily` and the recovery mode agree.
  Example: WHOOP off the wrist for 5 days while Apple Health keeps
  reporting → no marker; for 10 days → `WHOOP → Apple Health` and back.
- **Switches** = every change of primary: `SourceSwitch {date, from, to}`.
  `findSwitches(rows): SourceSwitch[]` (ascending). One source → `[]`.
- **Rank** (builder call): default
  `whoop, oura, openstrap, garmin, fitbit, apple-health, libre`, then
  alphabetical; overridable with env `BIOHUB_SOURCE_PRIORITY`
  (comma-separated slugs). Concurrent devices: the better-ranked one is
  primary while active (WHOOP + Apple Watch users keep WHOOP).
- `mergeDaily(rows, switches)` takes score fields from the date's
  primary only; fill fields unchanged.
- `sourceLabel` covers every adapter (WHOOP, Oura, OpenStrap, Garmin,
  Fitbit, Apple Health, Libre).
- `summarizeDaily` averages cover the current segment (from the last
  switch on).
- Behaviour change vs. today (intended): an older source (e.g. Oura
  before WHOOP) now produces a visible `Oura → WHOOP` marker.

### 2. biohub Recovery v1 (`dashboard/src/lib/biohub-score.ts`)

Per source, per date `d` with `hrv_ms > 0` and `resting_hr != null`:

- Baseline: same source, dates `d-30 … d-1`.
  Needs ≥ 4 HRV and ≥ 4 RHR baseline points, else `null` (calibrating).
- `z_hrv = (ln hrv − mean(ln hrv_base)) / max(sd, 0.08)`
- `z_rhr = (mean(rhr_base) − rhr) / max(sd, 1.5)`
- `z_sleep = (sleep_hours − mean(sleep_base)) / max(sd, 0.5)` if today's
  sleep and ≥ 4 baseline sleep points exist, else omitted.
- `z = (0.5 z_hrv + 0.3 z_rhr + 0.2 z_sleep) / (sum of used weights)`,
  clamped to [−3, 3].
- `score = round(100 · Φ(z))` (standard normal CDF). Average day ≈ 50.
- `BIOHUB_RECOVERY_VERSION = 'v1'`; weights and floors are exported
  constants (builder call: values above).
- Merged rows get `biohub_recovery` = the score of that date's primary
  source.
- A new device calibrates for 4 days. Wearing both devices ≥ 4 nights
  before the switch removes the gap (guide says so).

### 3. Display (`whoop.ts`, `health/page.tsx`, charts)

- `WhoopData` gains `sourceSwitches: SourceSwitch[]` (replaces
  `sourceSwitch`) and `recoveryMode: 'vendor' | 'biohub'`.
- `recoveryMode = 'biohub'` iff some *judged* segment's primary has no
  `recovery_score` at all within that segment; else `'vendor'`
  (maintainer to confirm the two rules below):
  - Only segments from the start of the first segment whose primary has
    a vendor `recovery_score` on are judged; earlier pre-history (e.g.
    Apple Health HRV before WHOOP) does not force biohub. If no segment
    has a vendor score at all (Garmin-only user) → `'biohub'`.
  - A trailing (last) segment shorter than 7 days is ignored, so a stale
    tail or a new device in its first week does not flip the display.
- Recovery card (bar chart), Recovery Distribution, Daily Log recovery
  column and `stats.avgRecovery` use the shown score. Toggle
  "Vendor / biohub" on the recovery card (client state, default =
  `recoveryMode`). Badge "biohub Recovery v1" with tooltip explaining it.
- Charts take `switchMarkers: SourceSwitch[]` and draw every marker.
- `recoveryFromDaily` emits rows for every date whose primary isn't
  WHOOP (using the shown score); WHOOP-raw rows are kept only for
  WHOOP-primary dates. OpenStrap workouts/sleep continuation applies to
  OpenStrap-primary dates.

### 4. Fixtures, guide, release

- `fixtures/seed.py --scenario device-switch`: WHOOP for 120 days, then
  Garmin (daily_metrics rows only: HRV, RHR, sleep, steps; no recovery)
  for 60 days to today, 5-day overlap. Builder may write Garmin rows
  straight into `daily_metrics`.
- `docs/guides/switching-devices.md`: export old history while you
  still can, overlap ≥ 4 nights, connect new adapter, what the marker
  and biohub Recovery mean, priority override.
- README: "Switch devices without losing your history" + screenshot
  `docs/screenshots/13-device-switch.png`.
- CHANGELOG `[0.7.0]`, CLAWSCAN bump.

## Testing

- vitest: timeline (multi-switch A→B→C, sync lag, short gap bridged,
  concurrent devices keep better rank, env override, single source),
  biohub score (calibration null, known z → known score, weights
  renormalise without sleep, per-source baselines), recoveryMode, merged
  `biohub_recovery`.
- Python: seed scenario test.
- CI as today.

## Left to the builder

- Chart toggle styling; tooltip wording.
- Exact Φ implementation (erf approximation fine, |error| < 1e-4).
