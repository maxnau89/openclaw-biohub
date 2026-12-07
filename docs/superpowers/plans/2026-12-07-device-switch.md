# Any-device switching + biohub Recovery Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Let users switch from any wearable to any other with one continuous dashboard history, backed by a device-independent biohub Recovery score.

**Architecture:** A segment timeline in `source-merge.ts` replaces the single WHOOP-ranked switch; a pure `biohub-score.ts` computes per-source baseline z-scores into a 0–100 score; `whoop.ts` wires both into `WhoopData`, and the health page shows every switch marker plus a vendor/biohub recovery toggle.

**Tech Stack:** TypeScript (Next.js dashboard, vitest), Python 3.11+ (fixtures, pytest).

**Spec:** `docs/superpowers/specs/2026-12-07-device-switch-design.md`

## Global Constraints

- Core data on a date: `hrv_ms != null || recovery_score != null`.
- `SWITCH_MIN_SILENT_DAYS = 3` (gap bridging and sync-lag tail).
- Default rank: `whoop, oura, openstrap, garmin, fitbit, apple-health, libre`, then alphabetical; env override `BIOHUB_SOURCE_PRIORITY` (comma-separated slugs, listed first in that order, unlisted fall back to default rank after them).
- Labels: WHOOP, Oura, OpenStrap, Garmin, Fitbit, Apple Health, Libre; unknown → slug.
- biohub Recovery v1: baseline window `d-30 … d-1`, same source; min 4 HRV and 4 RHR points; sd floors ln-HRV 0.08, RHR 1.5 bpm, sleep 0.5 h; weights 0.5 HRV / 0.3 RHR / 0.2 sleep, renormalised over used terms; z clamped to [−3, 3]; `score = round(100·Φ(z))`; `BIOHUB_RECOVERY_VERSION = 'v1'`.
- `recoveryMode = 'biohub'` iff some segment's primary has no `recovery_score` within that segment.
- User-facing label for our score: "biohub Recovery v1". Never call it WHOOP/Oura recovery.
- Tests run on a machine with node and pytest, in an isolated clone; the Mac has no working node/pytest. Dashboard: `cd dashboard && npx vitest run <file>`; Python: `python -m pytest -q <file>`.
- No personal data (names, hosts, emails) in committed files.

## Review Focus

1. A device with HRV but no RHR on some days (Apple Health often) → biohub score `null` that day, no crash, no NaN. Pinned in Task 1.
2. Two concurrent devices where the better-ranked one has a 2-day charging gap → no marker flicker. Pinned in Task 2.
3. Bad `BIOHUB_SOURCE_PRIORITY` (spaces, unknown slugs, empty) → trimmed, unknown slugs harmless, empty = default. Pinned in Task 2.
4. Only fill-field sources (Libre glucose, phone steps) besides one device → no switch, no marker. Pinned in Task 2.
5. Switch to a vendor-scored device (WHOOP → Oura) → `recoveryMode` stays `'vendor'`, marker still shown. Pinned in Task 3.

---

### Task 1: biohub Recovery v1 (pure scoring)

**Files:**
- Create: `dashboard/src/lib/biohub-score.ts`
- Test: `dashboard/src/lib/biohub-score.test.ts`

**Interfaces:**
- Produces:
  - `export const BIOHUB_RECOVERY_VERSION = 'v1'`
  - `export const BIOHUB_WEIGHTS = { hrv: 0.5, rhr: 0.3, sleep: 0.2 }`, `BIOHUB_MIN_BASELINE = 4`, `BIOHUB_WINDOW_DAYS = 30`
  - `export function normalCdf(z: number): number`
  - `export interface ScoreInput { source: string; date: string; hrv_ms: number | null; resting_hr: number | null; sleep_hours: number | null }`
  - `export function biohubRecoveryBySource(rows: ScoreInput[]): Map<string, Map<string, number>>` — source → date → score (only dates with a score).

- [ ] **Step 1: Write failing tests** (`describe('biohub-score')`):
  - `normalCdf(0)` ≈ 0.5, `normalCdf(1)` ≈ 0.8413, `normalCdf(-1.96)` ≈ 0.025 (tolerance 1e-4).
  - calibrating: a source with 4 days of data → no score on days 1–4, score on day 5.
  - a day exactly at the baseline means (HRV, RHR, sleep all equal to constant history) → 50.
  - HRV above baseline by `ln`-sd 1 (history alternating so sd is known, or sd below floor → floor 0.08 used), RHR and sleep at mean → `round(100·Φ(0.5/1.0 · z_hrv … ))` per renormalised weights; assert exact integer computed in the test from the constants.
  - missing sleep today → weights renormalise over HRV+RHR (assert equals score with `z = (0.5 z_h + 0.3 z_r)/0.8`).
  - RHR null on a day → that day has no score, no NaN anywhere (Review Focus 1).
  - z clamps: extreme HRV → score ≤ `round(100·Φ(3))` = 100 and ≥ 0.
  - baselines are per source: two sources with different absolute HRV levels both score 50 on a day at their own mean.
  - baseline only uses `d-30 … d-1` (a value 31 days earlier is ignored).
- [ ] **Step 2: Run** `npx vitest run src/lib/biohub-score.test.ts` → FAIL (module missing).
- [ ] **Step 3: Implement** per the Global Constraints formula. `normalCdf` via Abramowitz–Stegun erf (7.1.26) or equivalent, |error| < 1e-4. Population or sample sd — use sample sd (n−1); tests must compute expectations the same way.
- [ ] **Step 4: Run** → PASS.
- [ ] **Step 5: Commit** `feat(dashboard): biohub Recovery v1 score`.

### Task 2: Segment timeline in source-merge

**Files:**
- Modify: `dashboard/src/lib/source-merge.ts`
- Test: `dashboard/src/lib/source-merge.test.ts` (update existing tests to the new API; keep their intent)

**Interfaces:**
- Consumes: nothing new.
- Produces:
  - `export function sourceRank(source: string, priority?: string[]): number` — `priority` defaults to `parsePriority(process.env.BIOHUB_SOURCE_PRIORITY)`.
  - `export function parsePriority(raw: string | undefined): string[]` — trim, drop empties, lower-case.
  - `export function sourceLabel(source: string): string` — all labels from Global Constraints.
  - `export function findSwitches(rows: { source: string; date: string; recovery_score: number | null; hrv_ms: number | null }[], priority?: string[]): SourceSwitch[]` (ascending).
  - `export function primaryByDate(rows: same, priority?: string[]): Map<string, string>` — date → primary source (dates before any coverage absent).
  - `mergeDaily<T>(rows: T[], switches: SourceSwitch[], priority?: string[]): (T & { primary_source: string })[]` — scores from `primaryByDate`, dates without a primary fall back to best-ranked row (as today); fill fields unchanged.
  - `summarizeDaily(daily, switches: SourceSwitch[], recoveryFallback?)` — averages from the last switch's date on; `avgRecovery` reads `recovery_score` (Task 3 decides which score is in that field).
  - Remove `findSwitch`; keep `switchLabel`, `SourceSwitch`, `applyWhoopRawEnrichment` unchanged.

- [ ] **Step 1: Write/adapt failing tests:**
  - rank: default order `whoop<oura<openstrap<garmin<fitbit<apple-health<libre<zzz`; `parsePriority(' garmin, ,WHOOP ')` → `['garmin','whoop']`; with that priority garmin ranks before whoop; `parsePriority('')` and `undefined` → `[]` → default (Review Focus 3).
  - labels for all 7 slugs; unknown → slug.
  - WHOOP→OpenStrap existing cases keep passing via `findSwitches(...)[0]` (switch date = day after WHOOP's last core date; sync lag < 3 days → `[]`).
  - A→B→C: oura days 1–10, whoop 9–20, garmin 19–30 (each stops) → switches `[{date: day11, from:'oura',to:'whoop'},{date: day21, from:'whoop',to:'garmin'}]`.
  - concurrent: whoop + apple-health both with HRV days 1–30, whoop missing days 10–11 → `[]`, primary whoop on 10–11 with null scores (Review Focus 2).
  - gap > 3 days in the only active better source while another continues → switch out and back (two markers).
  - fill-only sources: whoop core 1–30, libre/apple-health steps-only rows 1–40 → `[]` (Review Focus 4).
  - pre-history: oura 1–20, whoop 15–30 → one switch `oura → whoop` at day 21; days 1–14 scores from oura.
  - `summarizeDaily` with two switches averages only from the second switch's date.
- [ ] **Step 2: Run** `npx vitest run src/lib/source-merge.test.ts` → FAIL.
- [ ] **Step 3: Implement** interval building per spec §1 (merge core dates with gap ≤ 3; extend the last interval to the table's newest date if within 3 days of it), primary per date = best-ranked covering source else previous primary.
- [ ] **Step 4: Run** → PASS. Then `grep -rn findSwitch dashboard/src` must show only Task 3's call sites in `whoop.ts` (fixed there); typecheck may fail until Task 3 — note it in the report.
- [ ] **Step 5: Commit** `feat(dashboard): multi-switch source timeline for any adapter`.

### Task 3: Wire timeline + biohub score into WhoopData

**Files:**
- Modify: `dashboard/src/lib/whoop.ts`, `dashboard/src/lib/openstrap-fallback.ts`
- Create: `dashboard/src/lib/recovery-mode.ts`
- Test: `dashboard/src/lib/recovery-mode.test.ts`, update `dashboard/src/lib/openstrap-fallback.test.ts`

**Interfaces:**
- Consumes: Task 1 `biohubRecoveryBySource`, `BIOHUB_RECOVERY_VERSION`; Task 2 `findSwitches`, `mergeDaily`, `summarizeDaily`, `primaryByDate`.
- Produces:
  - `recovery-mode.ts`: `export type RecoveryMode = 'vendor' | 'biohub'`; `export function pickRecoveryMode(rows: {source;date;recovery_score}[], primary: Map<string,string>): RecoveryMode`; `export function attachBiohubRecovery<T extends {date: string; primary_source: string}>(daily: T[], scores: Map<string, Map<string, number>>): (T & { biohub_recovery: number | null })[]`; `export function shownRecovery(d: { recovery_score: number | null; biohub_recovery: number | null }, mode: RecoveryMode): number | null`.
  - `DailyRow.biohub_recovery: number | null`, `DailyRow.vendor_recovery: number | null` (copy of merged `recovery_score`).
  - `WhoopData.sourceSwitches: SourceSwitch[]` (replaces `sourceSwitch`), `WhoopData.recoveryMode: RecoveryMode`, `WhoopData.biohubRecoveryVersion: string`.
  - `recoveryFromDaily(daily: DailyRow[], mode: RecoveryMode)` — rows for every date whose `primary_source !== 'whoop'` with a shown score; WHOOP raw recovery rows filtered to WHOOP-primary dates before concatenation. OpenStrap workouts query by OpenStrap-primary dates (min date of those; skip if none).
  - `stats.avgRecovery` uses `shownRecovery(..., recoveryMode)` over the current segment.

- [ ] **Step 1: Failing tests** in `recovery-mode.test.ts`:
  - WHOOP segment with recovery + Garmin segment without → `'biohub'`.
  - WHOOP → Oura (both vendor-scored) → `'vendor'` (Review Focus 5).
  - single source with recovery → `'vendor'`; single source without (Garmin only) → `'biohub'`.
  - `attachBiohubRecovery` takes the score of the row's `primary_source` on that date, `null` when absent.
  - `shownRecovery` picks by mode.
  - `openstrap-fallback.test.ts`: `recoveryFromDaily` emits non-WHOOP-primary dates only, newest first, using the shown score.
- [ ] **Step 2: Run** both test files → FAIL.
- [ ] **Step 3: Implement**, then wire `whoop.ts`: `primaryByDate` → `findSwitches` → `mergeDaily` → keep `vendor_recovery` → `attachBiohubRecovery` → `pickRecoveryMode`; set `recovery_score` on daily rows is NOT overwritten (the page chooses via `shownRecovery`).
- [ ] **Step 4: Run** all dashboard tests `npx vitest run` → PASS; `npx tsc --noEmit` errors only in `app/health/page.tsx`/chart components (Task 4).
- [ ] **Step 5: Commit** `feat(dashboard): wire switch timeline and biohub Recovery into health data`.

### Task 4: Health page — markers, toggle, badge

**Files:**
- Modify: `dashboard/src/components/health/ColorBarChart.tsx`, `dashboard/src/components/health/BaselineLineChart.tsx`, `dashboard/src/app/health/page.tsx` (incl. dead `ScaledBarChart` prop types only as needed to compile)

**Interfaces:**
- Consumes: Task 3 `WhoopData.sourceSwitches`, `recoveryMode`, `biohubRecoveryVersion`, `shownRecovery`.
- Produces: chart prop `switchMarkers?: SourceSwitch[]` (replaces `switchMarker`), drawing a marker at each switch date present in the data.

- [ ] **Step 1:** Charts accept `switchMarkers` and render every marker (label `switchLabel(sw)`); label anchored left of the line when the marker is in the right 20 % of the chart (fixes the known right-edge clip).
- [ ] **Step 2:** Recovery card: toggle "Vendor / biohub" (client state, default `data.recoveryMode`; hide the toggle when no row has a vendor score); badge "biohub Recovery v1" when biohub is shown, `title` tooltip: "biohub's own score from your HRV, resting HR and sleep against your 30-day baseline on each device. Same method on every device. Not a WHOOP/Oura score, not medical advice." Recovery bar chart, Recovery Distribution, Daily Log recovery column and the overview avg use `shownRecovery(d, mode)`.
- [ ] **Step 3:** All `switchMarker={data.sourceSwitch}` call sites → `switchMarkers={data.sourceSwitches}`.
- [ ] **Step 4: Run** `npx tsc --noEmit` → 0 errors, `npx vitest run` → PASS, `npm run build` → OK.
- [ ] **Step 5: Commit** `feat(dashboard): every switch marker + vendor/biohub recovery toggle`.

### Task 5: Seed scenario `device-switch`

**Files:**
- Modify: `fixtures/seed.py`
- Test: `tests/test_device_switch_seed.py`

**Interfaces:**
- Produces: `python3 fixtures/seed.py --scenario device-switch` (mutually exclusive with `--source`; default behaviour unchanged).

- [ ] **Step 1: Failing test:** run seed into a tmp `OPENCLAW_BIOHUB_HOME`; assert `daily_metrics` has `whoop` 120 rows ending 55 days before today (garmin starts 59 days before today → 5-day overlap), `garmin` 60 rows ending today, garmin rows have `hrv_ms`, `resting_hr`, `sleep_hours`, `steps` non-null and `recovery_score` all NULL, no dates in the future.
- [ ] **Step 2: Run** `python -m pytest -q tests/test_device_switch_seed.py` → FAIL.
- [ ] **Step 3: Implement:** reuse `generate_whoop(conn, end_offset_days=55)` + `generate_health`; write garmin rows directly into `daily_metrics` with Garmin-like levels (HRV ≈ 8 ms lower than WHOOP's, RHR ≈ 2 bpm higher — shows per-device baselines matter). Deterministic RNG seed.
- [ ] **Step 4: Run** full `python -m pytest -q` → PASS.
- [ ] **Step 5: Commit** `feat(fixtures): device-switch demo scenario`.

### Task 6: Guide, README, release notes

**Files:**
- Create: `docs/guides/switching-devices.md`, `docs/screenshots/13-device-switch.png`
- Modify: `README.md`, `CHANGELOG.md`, `clawhub/biohub/CLAWSCAN.md`, `docs/guides/whoop-to-openstrap.md` (one link line)

- [ ] **Step 1:** Guide sections: (1) export the old device's history while it still syncs, (2) wear both ≥ 4 nights, (3) `biohub connect <new>`, (4) what the marker and "biohub Recovery v1" mean (formula in plain words), (5) `BIOHUB_SOURCE_PRIORITY` for concurrent devices, (6) what does not carry over (strain on devices without one, workouts except OpenStrap, Bio Age HR-zone markers).
- [ ] **Step 2:** README section "Switch devices without losing your history" with the screenshot and guide link.
- [ ] **Step 3:** Screenshot (controller runs this on the box): seed `--scenario device-switch`, `next dev`, Playwright 1440×1000 @2x on `/health?tab=overview`, 180d range, hide `nextjs-portal`; crop to the recovery card + trends.
- [ ] **Step 4:** CHANGELOG: `[Unreleased]` → `[0.7.0] — <release date>` containing the existing OpenStrap entries plus: Added any-device switch timeline, biohub Recovery v1, recovery toggle, switching guide, device-switch seed; Changed `BIOHUB_SOURCE_PRIORITY`, older sources now show a marker. Compare link `0.6.0...v0.7.0`. CLAWSCAN version/test counts.
- [ ] **Step 5:** Full test run (pytest + vitest + build) → green. Commit `docs: device switching guide, v0.7.0 release notes`.
