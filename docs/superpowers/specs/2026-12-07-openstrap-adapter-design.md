# OpenStrap adapter + WHOOP→OpenStrap continuity — design

Date: 2026-12-07 · Status: draft for approval (builder check done)

## Intent

[OpenStrap Edge](https://github.com/OpenStrap/edge) (AGPL-3.0) is a free
phone app that reads a WHOOP band without a WHOOP membership and computes
its own readiness, strain, HRV, sleep stages and workouts on the device.
There's no cloud and no API.

The maintainer is leaving WHOOP and will keep wearing the band with
OpenStrap. Two goals follow:

1. **Maintainer:** when WHOOP data stops, biohub keeps going on OpenStrap
   data. Charts, Bio Age and the coach go on without a visible break
   ("nahtlos").
2. **Other users on the same path:** biohub becomes the easiest way to
   leave WHOOP. Get your WHOOP history out while you still can, switch to
   OpenStrap, and keep one continuous record.

### Hard constraint: the band may go silent

WHOOP firmware 50.43.x and later on 5.0/MG requires a WHOOP-signed
membership token before the band releases history
([OpenStrap/edge#673](https://github.com/OpenStrap/edge/issues/673)). No
workaround is known. 5.0/MG bands on current firmware are past that line,
so they can't be used for real-device testing. WHOOP 4.0 is unaffected.

**Consequence:** this adapter is built and tested against OpenStrap's
published code and synthetic fixtures only. It ships as `experimental`,
like every adapter that hasn't been checked on a real device.

## Goals

- G1. `openstrap` adapter: ingest OpenStrap Edge exports from a watch
  folder, in two formats:
  - **CSV exports** (`openstrap_<set>_<stamp>.csv`), the app's stable,
    user-facing format;
  - **plaintext SQLite backups** (`*.db`, `*.db.gz`) from Edge's
    auto-backup to a synced folder, which makes ingestion hands-off.
  Both go through one shared core: a DB backup is read with the *same
  SQL* Edge uses for its CSV export (see Approach). The column contract is
  the CSV header, never Edge's internal schema.
- G2. Roll up into `daily_metrics` with `source='openstrap'`, so all
  source-agnostic consumers work unchanged.
- G3. **Continuity in the dashboard:** the WHOOP-raw-bound views
  (recovery, sleep, workouts, strain/cycles in `dashboard/src/lib/whoop.ts`)
  fall back to non-WHOOP data for dates WHOOP doesn't cover. A visible
  **source-change marker** appears on time-series charts where the primary
  source switches, because OpenStrap's readiness/strain are a different
  algorithm from WHOOP's recovery/strain. Same names, different scales.
- G4. **Switching guide** `docs/guides/whoop-to-openstrap.md`:
  1. pull the full WHOOP history into biohub while the membership is active;
  2. the firmware warning and what it means for 4.0 vs 5.0/MG;
  3. set up Edge's auto-backup to a folder biohub watches;
  4. `biohub connect openstrap`;
  5. what changes in the charts at the switch.
  Linked from the README adapter table.
- G5. Fixtures: `fixtures/seed.py --source openstrap` generates a
  synthetic Edge export, both CSV files and a small `.db` containing the
  same four views, so demos, screenshots and CI cover the adapter.

## Non-goals (v1)

- Reading the WHOOP band over BLE ourselves (OpenStrap/research has a
  Python client). That duplicates Edge and doesn't solve the 50.43+ lock.
- Encrypted Edge backups (AES-256-GCM + PBKDF2, passphrase). They are
  detected and skipped with a clear message telling the user to choose
  "plaintext .db" or CSV. Support can come later.
- Recomputing biohub's own recovery/strain from raw HRV/RHR to "match"
  WHOOP's scale. We show provenance; we don't fake continuity of a score.
- Importing WHOOP's own in-app CSV export for users whose membership has
  already ended (valuable for G4; candidate follow-up).
- Porting `whoop_pattern_engine.py` and the Bio Age HR-zone/strength
  markers to non-WHOOP sources. Those markers report "missing" after the
  switch, which `physiological_age.py` already handles. The DB backup
  carries per-workout zones (`zone_min_json`), which are stored so this
  can follow; the CSV export lacks them.
- ECG, cycle log, medication, journal, nutrition from Edge (exportable,
  but biohub has its own stores; later).

## Anti-goals

- Silently splicing two different algorithms into one line as if they
  were one measurement.
- Coupling to Edge's internal schema (80+ tables, frequent migrations)
  beyond the four views its CSV export depends on.
- Anything that encourages users to try to bypass WHOOP's firmware
  entitlement check.

## Approaches considered

| | Approach | Trade-off |
|---|---|---|
| A | CSV import only | Stable contract, all scores, but a manual export each time. Too much friction for "make life easier". |
| B | Read Edge's SQLite backup directly | Hands-off via a synced folder, but the internal schema is large and moving. |
| C | Via Apple Health / Health Connect (existing adapter) | No new code, but Edge doesn't write readiness/strain there, so continuity breaks. Rejected. |
| **A+B (chosen)** | Accept both. Read the DB with Edge's own CSV-export SQL. | Hands-off *and* pinned to the CSV contract. The cost is a small, explicit dependency on four Edge views. |

The maintainer chose A+B on 2026-12-07.

## Design

### Edge export contract (from `lib/data/csv_export.dart`, Edge `main` @ 2026-12-07)

| Set | Columns | Source SQL in the Edge DB |
|---|---|---|
| daily | date, readiness, resting_hr, hrv, sdnn, resp_rate, stress, strain, active_calories, total_calories, sleep_min, deep_min, rem_min, light_min, nap_min, sleep_efficiency, steps, worn_min, source, algo_version | `v_daily d LEFT JOIN metric_series_version v ON v.date = d.date` |
| workouts | date, start_ts, end_ts, type, status, duration_min, strain, calories, max_hr, steps, hrr_bpm, source | `v_sessions` |
| sleep | date, start_ts, end_ts, stage | `v_hypnogram` |
| metrics | date, key, value | `v_metric` |

The adapter keeps a copy of these four queries in
`pipeline/adapters/openstrap/edge_queries.py`, with the Edge commit hash
they were copied from. A DB backup that lacks any of these views fails
loudly and names the missing view and the pinned commit. It never
silently ingests nothing. Files are told apart by name
(`openstrap_<set>_*.csv`) and, as a fallback, by header match.

### Raw store `openstrap_raw.db`

One table per set, mirroring the CSV columns 1:1:
- `os_daily`, keyed by `date`
- `os_workouts`, keyed by `start_ts`
- `os_sleep`, keyed by `(date, start_ts)`
- `os_metrics`, keyed by `(date, key)`

Plus `ingested_files(path, sha256, kind, ingested_at, rows)` so re-dropping
the same file is a no-op. A newer export overwrites older values for the
same key, because Edge re-derives days when its algorithms change; the
`algo_version` column records that.

**Every Edge export is a full snapshot** (CSV and DB alike). Ingesting a
set therefore *replaces* that set's rows in the date range the export
covers, rather than upserting. This way rows Edge dropped (a session
marked private, a re-derived day that came back empty) also disappear
from biohub. (Builder-check call.)

Auto-backups are plaintext `.db.gz` named
`openstrap-YYYYMMDD-HHMMSS[-n].db(.gz)`, and the four views are stored in
the file. `v_sessions` dates use SQLite `'localtime'`. The adapter derives
dates from `start_ts` in the user's configured time zone instead of
trusting the date column. The DB path also exposes per-workout HR zones
(`zone_min_json`); keep them in `os_workouts` so the Bio Age zone markers
can be ported later.

Edge's own `source` column is kept. It tells band-derived days apart from
vendor-snapshot days that Edge imported (e.g. from NOOP).

### Rollup to `daily_metrics` (`source='openstrap'`)

| daily_metrics | from Edge | note |
|---|---|---|
| recovery_score | readiness | scale to verify (expected 0–100) |
| hrv_ms | hrv | RMSSD, nightly |
| resting_hr | resting_hr | |
| sleep_hours | sleep_min / 60 | |
| deep/rem/light_sleep_hours | deep/rem/light_min / 60 | |
| sleep_efficiency | sleep_efficiency | normalise to biohub's convention (%) |
| day_strain | strain | **different scale from WHOOP's 0–21 — verify, do not rescale** |
| calories_burned | total_calories | |
| steps | steps | |
| spo2, skin_temp_c | `os_metrics` keys, if present | Edge marks these as low-confidence; include only if a key exists |
| notes | `algo=<algo_version>; src=<source>` | provenance |

Daily rows whose Edge `source` says they are an imported vendor snapshot
are skipped by default, so we don't double-count days WHOOP already
supplied.

### Dashboard continuity (`dashboard/src/lib/whoop.ts` and consumers)

- **One switch date** (the maintainer chose this on 2026-12-07; option 1
  of 3):
  - `switch_date` is the day after the last date with a scored WHOOP
    recovery.
  - Before `switch_date`, **score fields** come from WHOOP only:
    `recovery_score`, `hrv_ms`, `resting_hr`, `day_strain`, all sleep
    fields, `spo2`, `skin_temp_c`. A day WHOOP missed stays a gap.
  - From `switch_date` on, score fields come from the next source in
    priority order only (OpenStrap, for the switcher).
  - **Non-score fields** (`steps`, `calories_burned`, `active_minutes`)
    keep today's field-by-field fill from any source.
  - Rejected: day-by-day fallback (the marker flickers, two algorithms
    alternate in one line) and today's field-by-field fill for scores
    (WHOOP recovery next to OpenStrap strain on the same day).
  - Known behaviour change: existing WHOOP + Apple Health users no longer
    get score gaps filled from Apple Health.
  - With only one source, nothing changes and no marker appears.
- `recovery`, `sleep`, `cycles`, `workouts`: today these are read only
  from `whoop_raw.db`. From `switch_date` on, synthesise the same row
  shapes from `daily_metrics` (recovery/sleep/strain) and
  `openstrap_raw.db` (workouts, sleep start/end). Each synthesised row
  carries `source`.
- The marker sits at `switch_date`. Stat-card averages cover only the
  source that is current at `switch_date`.
- **Source-change marker:**
  - Time-series charts (recovery, HRV, RHR, strain, sleep) get a vertical
    reference line labelled "WHOOP → OpenStrap" at the first date the
    primary source changes.
  - Tooltips show the source of each point.
  - Stat cards that average across the boundary
    (`stats.avgRecovery`, `avgDayStrain`) are computed over the current
    primary source only.
- `profile` (name, height, max HR) keeps working from the last WHOOP
  snapshot in `whoop_raw.db`, which stays on disk after the membership
  ends. If there's no WHOOP snapshot, the profile is empty. A
  source-agnostic profile store is out of scope. (Builder-check call.)
- Source priority among non-WHOOP sources: `whoop > openstrap > others`.
  The marker label is built from the actual sources ("WHOOP → OpenStrap"
  is just the common case). (Builder-check call.)

### CLI and registry

- `OpenStrapAdapter(BiometricAdapter)`: slug `openstrap`, display name
  "OpenStrap Edge", `requires_oauth=False`, stability `experimental`.
- `configure_interactive()` asks for the watch folder, like `libre` does.
- `sync()` ingests new files and returns a `SyncResult` that counts
  skipped encrypted or duplicate files.
- Register it in `biohub/registry.py` and the README adapter table
  ("❌ fixtures only").

### Testing

- Unit tests for each set, for CSV and DB paths both, against fixtures:
  - parsing
  - idempotency (same file twice)
  - newer-export-overwrites
  - missing-view error
  - encrypted-backup skip
  - vendor-snapshot skip
  - rollup mapping
- Dashboard: a fixture with WHOOP history ending on date X (with one
  missing WHOOP day before X) and OpenStrap from X−7 (overlap).
  - Scores before X+1 are WHOOP only, and the missing day stays a gap.
  - From X+1 on, scores are OpenStrap only.
  - Steps still fill across sources.
  - The marker sits at X+1.
- CI runs as today (Python 3.11–3.13 + dashboard build).

## Left to the builder

- Exact readiness/strain/sleep_efficiency scales: verify in Edge source
  and document in the adapter. If strain isn't 0–21, label it, don't
  rescale.
- The `v_metric` key names for SpO₂ and skin temperature.
- How Edge's `source` values mark imported vendor snapshots (read Edge
  source).
- Marker styling within the existing chart components.
