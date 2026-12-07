# OpenStrap Adapter + WHOOP→OpenStrap Continuity Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Ingest OpenStrap Edge exports into biohub and keep the dashboard
continuous when the primary source switches from WHOOP to OpenStrap.

**Architecture:**
- A new watch-folder adapter, `pipeline/adapters/openstrap/`, reads Edge
  CSV exports and plaintext `.db`/`.db.gz` backups. Both go through one
  contract: Edge's own CSV-export SQL, pinned to an Edge commit.
- Rows land in `openstrap_raw.db` with full-snapshot replace semantics,
  then roll up into `daily_metrics` with `source='openstrap'`.
- The dashboard gets a pure merge module with one switch date: score
  fields come from a single source per side of the switch. Workouts and
  recovery fall back to OpenStrap after the switch, and bar charts get a
  switch marker.

**Tech Stack:**
- Python 3.11+, stdlib only (`sqlite3`, `csv`, `gzip`, `hashlib`,
  `zoneinfo`), tested with pytest.
- Next.js/TypeScript dashboard with `better-sqlite3`, tested with vitest.

**Spec:** `docs/superpowers/specs/2026-12-07-openstrap-adapter-design.md`

## Global Constraints

- Adapter slug `openstrap`, display name `OpenStrap Edge`, raw DB
  `openstrap_raw.db`, stability `experimental`, `requires_oauth = False`.
- Edge contract pinned to commit `5ae1e2e757856399921771079b980ea482772cec`
  (OpenStrap/edge `main`, 2026-12-07).
- No new Python dependencies.
- Python must keep passing on 3.11, 3.12 and 3.13 (CI), and the dashboard
  must keep passing `npm run build` and `npm test`.
- Source priority: `whoop > openstrap > others` (others in alphabetical
  order, for determinism).
- **Score fields**, single-source per side of the switch: `recovery_score`,
  `hrv_ms`, `resting_hr`, `day_strain`, `sleep_performance`, `sleep_hours`,
  `sleep_efficiency`, `rem_hours`, `deep_sleep_hours`, `light_sleep_hours`,
  `spo2`, `skin_temp_c`.
- **Non-score fields**, filled field by field from any source in priority
  order: `steps`, `calories_burned`, `active_minutes`.
- Never rescale Edge `strain` to WHOOP's 0–21. Label the scale instead.
- `skin_temp_z` is a z-score, not °C. Never write it to `skin_temp_c`.
- Encrypted Edge backups are skipped with the message: `encrypted OpenStrap
  backup skipped: <file> — export as plaintext .db or CSV`.
- A test fixture is never real biometric data.
- **Where tests run:** Run Python tests with pytest and dashboard tests
  with `npm test` / `npm run build` in `dashboard/`, or rely on CI.

## Review Focus

1. A header-only or empty export must not wipe stored data. The replace
   only applies to dates present in the export. Pinned in Task 3,
   `test_empty_export_keeps_existing_rows`.
2. Several backups in one folder are processed oldest to newest by the
   timestamp in the filename, so the newest snapshot wins regardless of
   directory order. Pinned in Task 3,
   `test_backups_applied_in_filename_timestamp_order`.
3. Empty CSV cells become `NULL`, never `0`. A 0 would show as a real
   reading and drag averages down. Pinned in Task 2,
   `test_empty_cells_are_none`.
4. A workout that starts at 23:30 local time near midnight or a DST change
   gets the user's local date, not UTC's or the machine's. Pinned in
   Task 3, `test_workout_date_uses_configured_tz`.
5. A WHOOP + Apple Health user with no OpenStrap data sees no marker and no
   change except that score gaps are no longer filled from Apple Health.
   Pinned in Task 6, `merge without second scoring source has no switch`.

---

### Task 1: Edge contract + raw schema

**Files:**
- Create: `pipeline/adapters/openstrap/__init__.py` (empty)
- Create: `pipeline/adapters/openstrap/edge_queries.py`
- Create: `pipeline/adapters/openstrap/schema.sql`
- Test: `tests/test_openstrap.py`

**Interfaces:**
- Produces:
  - `EDGE_COMMIT: str`
  - `SETS: dict[str, ExportSpec]`, keys `daily`, `workouts`, `sleep`,
    `metrics`
  - `@dataclass(frozen=True) ExportSpec(name: str, columns: tuple[str, ...],
    sql: str, required_objects: tuple[str, ...])`
  - `missing_objects(conn: sqlite3.Connection, spec: ExportSpec) -> list[str]`
  - Schema tables `os_daily`, `os_workouts`, `os_sleep`, `os_metrics` and
    `ingested_files`

- [ ] **Step 1: Write the failing tests**

```python
def test_daily_columns_match_edge_csv_header():
    assert SETS["daily"].columns == ("date","readiness","resting_hr","hrv","sdnn",
        "resp_rate","stress","strain","active_calories","total_calories","sleep_min",
        "deep_min","rem_min","light_min","nap_min","sleep_efficiency","steps",
        "worn_min","source","algo_version")
    assert SETS["workouts"].columns == ("date","start_ts","end_ts","type","status",
        "duration_min","strain","calories","max_hr","steps","hrr_bpm","source")
    assert SETS["sleep"].columns == ("date","start_ts","end_ts","stage")
    assert SETS["metrics"].columns == ("date","key","value")

def test_missing_objects_names_absent_views(tmp_path):
    conn = sqlite3.connect(tmp_path / "x.db")
    conn.execute("CREATE TABLE metric_series_version(date TEXT, source TEXT, algo_version TEXT)")
    assert missing_objects(conn, SETS["daily"]) == ["v_daily"]

def test_schema_applies_twice(tmp_path):
    conn = sqlite3.connect(tmp_path / "raw.db")
    ddl = (ADAPTER_DIR / "schema.sql").read_text()
    conn.executescript(ddl); conn.executescript(ddl)  # idempotent
    tables = {r[0] for r in conn.execute("SELECT name FROM sqlite_master WHERE type='table'")}
    assert {"os_daily","os_workouts","os_sleep","os_metrics","ingested_files"} <= tables
```

- [ ] **Step 2: Run them to confirm they fail**

Run: `python -m pytest tests/test_openstrap.py -v`
Expected: FAIL with `ModuleNotFoundError: adapters.openstrap`.

- [ ] **Step 3: Implement**

Copy the four SQL strings verbatim from Edge `lib/data/csv_export.dart` at
`EDGE_COMMIT` (sets `daily`, `workouts`, `sleep`, `metrics`).

`required_objects` per set:
- `daily`: `("v_daily", "metric_series_version")`
- `workouts`: `("v_sessions",)`
- `sleep`: `("v_hypnogram",)`
- `metrics`: `("v_metric",)`

`missing_objects` checks `sqlite_master` for name existence, accepting a
table or a view.

Schema: all `CREATE TABLE IF NOT EXISTS`, columns mirror `ExportSpec.columns`.
- `os_daily`: PK `date`.
- `os_workouts`: PK `start_ts`. It also has `local_date TEXT` and
  `zone_min_json TEXT` (NULL from CSV).
- `os_sleep`: PK `(date, start_ts)`.
- `os_metrics`: PK `(date, key)`.
- `ingested_files`: `sha256 TEXT PRIMARY KEY, path TEXT, kind TEXT,
  ingested_at TEXT, rows INTEGER, status TEXT, message TEXT`.

- [ ] **Step 4: Run the tests to confirm they pass**

Run: `python -m pytest tests/test_openstrap.py -v` → 3 passed.

- [ ] **Step 5: Commit** `feat(openstrap): Edge export contract + raw schema`

### Task 2: Export readers (CSV, .db, .db.gz, encrypted detection)

**Files:**
- Create: `pipeline/adapters/openstrap/readers.py`
- Test: `tests/test_openstrap.py`
- Create: `tests/fixtures_openstrap.py`. It holds the test helpers
  `make_edge_db(path, days: int, gz: bool = False)` and
  `write_edge_csv(dir, set_name, rows)`. `make_edge_db` builds
  `metric_series(date,key,value)`, `metric_series_version`, the real
  `v_daily` view copied from Edge `lib/data/db.dart` at `EDGE_COMMIT`
  (`CREATE VIEW IF NOT EXISTS v_daily AS …`, ~line 6555), and plain tables
  named `v_sessions` (with `zone_min_json`), `v_hypnogram` and `v_metric`.

**Interfaces:**
- Consumes: `SETS`, `missing_objects` (Task 1)
- Produces:
  - `@dataclass ExportBatch(set_name: str, rows: list[dict[str, object]])`
  - `class EncryptedBackup(Exception)`
  - `class EdgeContractError(Exception)`, whose message names the missing
    objects and `EDGE_COMMIT`
  - `classify(path: Path) -> Literal["csv","db","db.gz","encrypted","unknown"]`
  - `read_csv(path: Path) -> ExportBatch`
  - `read_db(path: Path) -> list[ExportBatch]`
  - `backup_timestamp(path: Path) -> str | None`, parsed from
    `openstrap-YYYYMMDD-HHMMSS[-n].db(.gz)`

- [ ] **Step 1: Write the failing tests**

```python
def test_read_csv_by_filename(tmp_path):
    p = write_edge_csv(tmp_path, "daily", [{"date":"2027-10-01","readiness":"71","hrv":"58.2"}])
    b = read_csv(p); assert b.set_name == "daily"; assert b.rows[0]["readiness"] == 71.0

def test_read_csv_by_header_when_renamed(tmp_path):
    p = write_edge_csv(tmp_path, "workouts", [...]); p = p.rename(tmp_path / "export.csv")
    assert read_csv(p).set_name == "workouts"

def test_empty_cells_are_none(tmp_path):
    p = write_edge_csv(tmp_path, "daily", [{"date":"2027-10-01","readiness":"","steps":""}])
    row = read_csv(p).rows[0]; assert row["readiness"] is None and row["steps"] is None

def test_read_db_and_gz_give_same_rows(tmp_path):
    a = read_db(make_edge_db(tmp_path / "a.db", days=5))
    b = read_db(make_edge_db(tmp_path / "b.db.gz", days=5, gz=True))
    assert {x.set_name for x in a} == {"daily","workouts","sleep","metrics"}
    assert [x.rows for x in a] == [x.rows for x in b]

def test_read_db_keeps_zone_json(tmp_path):
    w = next(x for x in read_db(make_edge_db(tmp_path / "a.db", days=3)) if x.set_name == "workouts")
    assert "zone_min_json" in w.rows[0]

def test_missing_view_raises_contract_error(tmp_path):
    p = make_edge_db(tmp_path / "a.db", days=1); sqlite3.connect(p).execute("DROP VIEW v_daily")
    with pytest.raises(EdgeContractError, match="v_daily.*5ae1e2e"): read_db(p)

def test_encrypted_backup_classified(tmp_path):
    p = tmp_path / "openstrap-20271001-080000.db"; p.write_bytes(os.urandom(256))
    assert classify(p) == "encrypted"

def test_backup_timestamp():
    assert backup_timestamp(Path("openstrap-20271001-080000-2.db.gz")) == "20271001-080000-2"
```

- [ ] **Step 2: Run them to confirm they fail**

Run: `python -m pytest tests/test_openstrap.py -k "read_ or classif or backup_timestamp or empty_cells" -v`
→ FAIL (import error).

- [ ] **Step 3: Implement**

- `classify`:
  - `.csv` → `"csv"`
  - `.db` or `.db.gz` whose (decompressed) first 16 bytes are
    `b"SQLite format 3\x00"` → `"db"` / `"db.gz"`
  - any other `.db` / `.db.gz` → `"encrypted"`
  - everything else → `"unknown"`
- `read_db`: decompress `.gz` into a `tempfile` first. Open read-only
  (`file:…?mode=ro`, `uri=True`). For each set, raise `EdgeContractError`
  if `missing_objects` is non-empty, otherwise run `spec.sql`. For
  workouts, also select `zone_min_json` when `v_sessions` has that
  column.
- `read_csv`: `utf-8-sig`. Coerce numbers with `float()`. Empty cells
  become `None`. `date`, `*_ts`, `type`, `status`, `stage`, `key`,
  `source` and `algo_version` stay as strings.

- [ ] **Step 4: Run the tests to confirm they pass**

Run: `python -m pytest tests/test_openstrap.py -v` → all pass.

- [ ] **Step 5: Commit** `feat(openstrap): CSV + SQLite backup readers pinned to Edge export SQL`

### Task 3: Ingest into raw store (snapshot replace, dedup, timezone dates)

**Files:**
- Create: `pipeline/adapters/openstrap/ingest.py`
- Test: `tests/test_openstrap.py`

**Interfaces:**
- Consumes: `ExportBatch`, `read_csv`, `read_db`, `classify`,
  `backup_timestamp`, `EncryptedBackup`, `EdgeContractError` (Task 2)
- Produces:
  - `@dataclass IngestReport(files_ingested: int, files_skipped: int,
    rows_written: int, rows_deleted: int, messages: list[str])`
  - `ingest_folder(watch: Path, conn: sqlite3.Connection, tz: str) -> IngestReport`
  - `apply_batch(conn, batch: ExportBatch, tz: str) -> tuple[int, int]`,
    returning (written, deleted)

- [ ] **Step 1: Write the failing tests**

```python
def test_same_file_twice_is_noop(tmp_path): ...
    # second ingest_folder → files_ingested == 0, files_skipped == 1, row count unchanged

def test_newer_snapshot_overwrites_and_drops(tmp_path): ...
    # snapshot 1: days 01–05; snapshot 2 (newer filename ts): days 01–05, day 03 readiness changed,
    # one workout on 02 removed → os_daily day 03 has new value; the removed workout is gone

def test_empty_export_keeps_existing_rows(tmp_path): ...
    # ingest data, then a header-only daily CSV → os_daily row count unchanged, rows_deleted == 0

def test_backups_applied_in_filename_timestamp_order(tmp_path): ...
    # write newer backup first (older mtime), older backup second → final values == newer backup

def test_workout_date_uses_configured_tz(tmp_path): ...
    # workout start_ts "2027-10-30T22:30:00Z" with tz="Europe/Berlin" → local_date "2027-10-30";
    # start_ts "2027-10-30T23:30:00Z" → "2027-10-31" (CET after DST end 2027-10-31 03:00)

def test_encrypted_and_contract_errors_are_reported_not_fatal(tmp_path): ...
    # folder with one encrypted .db + one valid CSV → files_ingested == 1, messages contain
    # "encrypted OpenStrap backup skipped" ; ingested_files has status 'skipped' for it
```

- [ ] **Step 2: Run them to confirm they fail**

Run: `python -m pytest tests/test_openstrap.py -k "noop or snapshot or empty_export or order or tz or encrypted_and" -v`
→ FAIL.

- [ ] **Step 3: Implement**

- **Order:** process files in this order:
  1. backups sorted by `backup_timestamp`;
  2. then CSVs sorted by the `<stamp>` in `openstrap_<set>_<stamp>.csv`,
     falling back to mtime.
- **Dedup:** dedup by file `sha256` via `ingested_files`.
- **Snapshot replace** (in `apply_batch`): delete stored rows whose date
  lies in `[min(date), max(date)]` of the batch, then insert the batch
  rows. Skip the step entirely when the batch has no rows.
- **Workouts:** `local_date` comes from `start_ts` parsed as an aware
  datetime (naive means UTC), converted with `zoneinfo.ZoneInfo(tz)`.

- [ ] **Step 4: Run the tests to confirm they pass**

Run: `python -m pytest tests/test_openstrap.py -v` → all pass.

- [ ] **Step 5: Commit** `feat(openstrap): snapshot-replace ingest with sha256 dedup and tz-aware workout dates`

### Task 4: Adapter class, rollup, registry, CLI

**Files:**
- Create: `pipeline/adapters/openstrap/sync.py`
- Modify: `biohub/registry.py` (import + add `OpenStrapAdapter` after
  `LibreAdapter`)
- Modify: `pipeline/paths.py` (add
  `OPENSTRAP_DB = Path(os.environ.get("OPENSTRAP_DB_PATH", BIOHUB_HOME / "data" / "openstrap_raw.db"))`)
- Test: `tests/test_openstrap.py`, `tests/test_adapters.py` (if it
  enumerates adapters)

**Interfaces:**
- Consumes: `ingest_folder` (Task 3), `BiometricAdapter`, `SyncResult`
  (`pipeline/adapters/base.py`)
- Produces:
  - `OpenStrapAdapter(BiometricAdapter)`
  - `rollup_rows(conn_raw: sqlite3.Connection) -> list[dict]`, rows shaped
    as `daily_metrics`
  - Secrets JSON `{"watch_dir": str, "tz": str}` at
    `secrets/openstrap.json`

- [ ] **Step 1: Verify Edge scales (research step, no code)**

In Edge at `EDGE_COMMIT`, find the value ranges of the metric keys
`readiness`, `strain`, `efficiency`. Also find the `metric_series_version.source`
values that mark imported vendor snapshots (vs band-derived) and the
`v_metric` keys for SpO₂. Write the findings as a module docstring in
`sync.py`, citing file:line.

If any question can't be answered from source, stop and report. Don't
guess.

- [ ] **Step 2: Write the failing tests** (use the scales found in Step 1)

```python
def test_rollup_maps_fields(tmp_path): ...
    # os_daily row readiness=71, hrv=58.2, resting_hr=52, sleep_min=450, deep_min=90, rem_min=100,
    # light_min=260, strain=<edge value>, total_calories=2600, steps=9000, algo_version="3.2", source="band"
    # → recovery_score=71, hrv_ms=58.2, resting_hr=52, sleep_hours=7.5, deep_sleep_hours=1.5,
    #   rem_hours≈1.667, light_sleep_hours≈4.333, day_strain=<edge value, unscaled>,
    #   calories_burned=2600, steps=9000, notes="algo=3.2; src=band", skin_temp_c is None

def test_rollup_skips_vendor_snapshot_days(tmp_path): ...  # source value per Step 1 → no row

def test_sync_then_rollup_writes_daily_metrics(tmp_path, monkeypatch): ...
    # OPENCLAW_BIOHUB_HOME=tmp; secrets {"watch_dir": ..., "tz": "Europe/Berlin"}; seed folder with
    # make_edge_db; adapter.sync(); adapter.rollup_to_health_db() → health.db daily_metrics has
    # rows with source='openstrap'

def test_registry_lists_openstrap():
    assert "openstrap" in ADAPTERS and ADAPTERS["openstrap"].stability == "experimental"
```

- [ ] **Step 3: Run them to confirm they fail**

Run: `python -m pytest tests/test_openstrap.py tests/test_adapters.py -v`
→ new tests FAIL.

- [ ] **Step 4: Implement**

- **`setup_instructions()`** (markdown) covers:
  - what Edge is;
  - the firmware warning for WHOOP 5.0/MG on ≥ 50.43;
  - in Edge, Settings → Data, choose a backup folder (iCloud/Drive) and
    plaintext backups, or export CSV;
  - point biohub at that folder;
  - encrypted backups are not supported.
- **`configure_interactive()`:** prompts for the watch dir (default
  `~/biohub-inbox/openstrap`) and the IANA time zone (default: the system
  zone from `datetime.now().astimezone().tzinfo`, falling back to
  `"UTC"` if no IANA name). Validate the zone with `ZoneInfo`. Writes
  secrets with mode 0600.
- **`sync()`** maps the `IngestReport` to `SyncResult`:
  - `rows_inserted = rows_written`
  - `rows_skipped = files_skipped`
  - `error = "; ".join(messages)` when no file ingested and messages
    exist
- **`rollup_to_health_db()`:** `INSERT OR REPLACE` into `daily_metrics`
  with `source='openstrap'`. Deletes `openstrap` rows for dates no longer
  present in `os_daily`. Returns the count upserted.

- [ ] **Step 5: Run the tests to confirm they pass**

Run: `python -m pytest -q` → full suite green (177 + new).

- [ ] **Step 6: Commit** `feat(openstrap): adapter, daily_metrics rollup, registry`

### Task 5: Demo fixtures

**Files:**
- Modify: `fixtures/seed.py`:
  - add `openstrap` to `--source` choices;
  - add `generate_openstrap(data_dir: Path, hconn) -> int`;
  - include it in `all`.
- Test: `tests/test_seed.py`

**Interfaces:**
- Consumes: `make_edge_db` logic. Move the builder from
  `tests/fixtures_openstrap.py` to `fixtures/openstrap_export.py` and
  import it from both places, so tests and seed share one builder.
- Produces: `--source all` seeds a WHOOP history plus an OpenStrap export
  that overlaps WHOOP's last 7 days and continues 30 days past it.
  - The export is written as `data/../biohub-inbox/openstrap/openstrap-<stamp>.db.gz`.
  - Its `secrets/openstrap.json` points there with `tz="UTC"`.
  - The seed then calls `OpenStrapAdapter().sync()` and
    `rollup_to_health_db()`.

- [ ] **Step 1: Write the failing test**

```python
def test_seed_openstrap_continues_after_whoop(tmp_path, monkeypatch):
    # run seed main(["--source","all"]) with OPENCLAW_BIOHUB_HOME=tmp
    # → max(date) of source='openstrap' > max(date) of source='whoop';
    #   overlap of exactly 7 dates between the two sources
```

- [ ] **Step 2: Run it to confirm it fails**

Run: `python -m pytest tests/test_seed.py -v` → the new test FAILs.

- [ ] **Step 3: Implement** as described in Interfaces.

- [ ] **Step 4: Run the suite to confirm it passes**

Run: `python -m pytest -q` → green.

- [ ] **Step 5: Commit** `feat(fixtures): seed an OpenStrap export continuing past WHOOP`

### Task 6: Dashboard source merge with one switch date

**Files:**
- Create: `dashboard/src/lib/source-merge.ts`
- Create: `dashboard/src/lib/source-merge.test.ts`
- Modify: `dashboard/src/lib/whoop.ts`:
  - replace the field-by-field merge (~lines 300–320) with `mergeDaily`;
  - add `primary_source` to `DailyRow`;
  - add `sourceSwitch` to `WhoopData`;
  - compute stats over rows with `date >= switch.date` when a switch
    exists.
- Modify: `dashboard/src/lib/paths.ts` (add `OPENSTRAP_DB`, same
  env-override pattern as the other DBs)

**Interfaces:**
- Produces (TypeScript):
  - `export const SCORE_FIELDS: readonly string[]`, the exact list from
    Global Constraints
  - `export const FILL_FIELDS: readonly string[]` =
    `['steps','calories_burned','active_minutes']`
  - `export function sourceRank(source: string): number`
    (`whoop`=0, `openstrap`=1, others=2, alphabetical among others)
  - `export interface SourceSwitch { date: string; from: string; to: string }`
  - `export function findSwitch(rows: { source: string; date: string; recovery_score: number | null }[]): SourceSwitch | null`
  - `export function mergeDaily<T extends { source: string; date: string }>(rows: T[], sw: SourceSwitch | null): (T & { primary_source: string })[]`,
    one row per date, sorted by date descending
  - `WhoopData.sourceSwitch: SourceSwitch | null`

**Algorithm (`findSwitch`):**
1. `from` is the best-ranked source that has any non-null
   `recovery_score`.
2. If no other source has scored rows after `from`'s last scored date,
   return `null`.
3. Otherwise `date` is the day after `from`'s last scored date, and `to`
   is the best-ranked source with scored rows on or after `date`.

**Algorithm (`mergeDaily`):**
- For each date, the scoring source is `sw.from` for dates before
  `sw.date` and `sw.to` from `sw.date` on. With no switch, it is the
  best-ranked source that has a row on that date.
- Score fields come only from the scoring source's row; they are null if
  that source has no row that day.
- Fill fields come from the scoring source first, then any other source
  in rank order.
- `primary_source` is the scoring source.

- [ ] **Step 1: Write the failing tests** (vitest)

```ts
it('switch is the day after WHOOP's last scored recovery', ...)
  // whoop scored 2027-09-01..2027-09-26, openstrap 2027-09-20..2027-10-26
  // → { date: '2027-09-27', from: 'whoop', to: 'openstrap' }
it('scores before the switch come only from WHOOP; a missing WHOOP day stays null', ...)
  // whoop lacks 2027-09-10, openstrap has it → merged 2027-09-10 recovery_score === null
it('scores from the switch on come only from OpenStrap', ...)
it('steps still fill across sources', ...)
  // 2027-09-10 whoop row absent, apple-health steps 8000 → steps === 8000
it('merge without second scoring source has no switch', ...)
  // whoop + apple-health (no recovery) → findSwitch null; recovery never taken from apple-health
it('primary_source is set per row', ...)
```

- [ ] **Step 2: Run them to confirm they fail**

Run: `cd dashboard && npx vitest run src/lib/source-merge.test.ts` → FAIL.

- [ ] **Step 3: Implement** `source-merge.ts`, then wire it into
  `whoop.ts`. The `daily_metrics` query becomes
  `SELECT * FROM daily_metrics`; ordering now lives in `mergeDaily`.

- [ ] **Step 4: Run the tests and build to confirm they pass**

Run: `cd dashboard && npm test && npm run build` → all tests pass and the
build succeeds.

- [ ] **Step 5: Commit** `feat(dashboard): single switch-date source merge for daily metrics`

### Task 7: Dashboard fallbacks after the switch (recovery header, workouts)

**Files:**
- Create: `dashboard/src/lib/openstrap-fallback.ts`
- Create: `dashboard/src/lib/openstrap-fallback.test.ts`
- Modify: `dashboard/src/lib/whoop.ts`. After the merge, when
  `sourceSwitch` exists:
  - prepend `recoveryFromDaily(...)` to `recovery` for dates
    `>= sw.date`;
  - prepend `workoutsFromOpenStrap(...)` (read `OPENSTRAP_DB`'s
    `os_workouts` where `local_date >= sw.date`) to `workouts`.

**Interfaces:**
- Consumes: `SourceSwitch`, `mergeDaily` output (Task 6)
- Produces:
  - `export function recoveryFromDaily(daily: DailyRow[], sw: SourceSwitch): RecoveryRow[]`
    - `cycle_id` = negative day index
    - `created_at` = `date + 'T08:00:00Z'`
    - `score_state` = `'SCORED'`
    - `recovery_score`, `resting_heart_rate`, `hrv_rmssd_milli`
      (= `hrv_ms`), `spo2_percentage` and `skin_temp_celsius` copied
      through
    - newest first
  - `export function workoutsFromOpenStrap(rows: OsWorkout[]): WorkoutRow[]`
    - `id` = `'os-' + start_ts`
    - `sport_name` = `type`
    - `strain` passed through unscaled
    - `kilojoule` = `calories * 4.184`
    - `max_heart_rate` = `max_hr`
    - `average_heart_rate` = `null`
    - zones from `zone_min_json` minutes × 60000 into `zone_zero_milli`
      … `zone_five_milli` when present
  - Export `RecoveryRow` and `WorkoutRow` from `whoop.ts` (today they are
    module-private `interface`s).

- [ ] **Step 1: Write the failing tests**

```ts
it('recoveryFromDaily only emits dates on/after the switch, newest first', ...)
it('workoutsFromOpenStrap converts calories to kJ and keeps strain unscaled', ...)
it('workoutsFromOpenStrap maps zone_min_json minutes to *_milli', ...)
```

- [ ] **Step 2: Run them to confirm they fail**

Run: `cd dashboard && npx vitest run src/lib/openstrap-fallback.test.ts` → FAIL.

- [ ] **Step 3: Implement and wire into `whoop.ts`.** If
  `OPENSTRAP_DB` is absent, skip silently.

- [ ] **Step 4: Run the tests and build to confirm they pass**

Run: `cd dashboard && npm test && npm run build` → all tests pass and the
build succeeds.

- [ ] **Step 5: Commit** `feat(dashboard): recovery + workout fallback from OpenStrap after the switch`

### Task 8: Switch marker in charts + source in tooltips

**Files:**
- Modify: `dashboard/src/app/health/page.tsx`:
  - `ScaledBarChart` (~line 110) gets an optional
    `switchMarker?: SourceSwitch | null` prop;
  - the tooltip shows `primary_source` when present;
  - pass `data.sourceSwitch` from the Trends, Sleep and Strain tabs and
    the Overview, wherever `ScaledBarChart` is rendered with `daily`
    data.

**Interfaces:**
- Consumes: `WhoopData.sourceSwitch`, `DailyRow.primary_source` (Task 6)

- [ ] **Step 1: Implement the marker**

Render it in the bar whose `date === switchMarker.date` as an absolutely
positioned 1px vertical line, full height, `bg-amber-400/70`. Put a label
`{from} → {to}` at `text-[8px] text-amber-300/80` above it, with source
names displayed as `WHOOP`, `OpenStrap`, otherwise as stored. Render
nothing when the switch date is outside the visible slice.

The tooltip text becomes `{value}{unit} · {date} · {source}` when
`primary_source` exists.

- [ ] **Step 2: Build and visually check against the seed**

Run: `cd dashboard && npm run build` → the build succeeds. Then run
`fixtures/seed.py --source all` against a temp home plus `next dev`, and
check that `/api/whoop` returns a non-null `sourceSwitch` and that the
Trends tab renders the marker.

Report the API value only. A screenshot is optional and only if the
maintainer asks.

- [ ] **Step 3: Commit** `feat(dashboard): WHOOP→OpenStrap switch marker and per-point source`

### Task 9: Switching guide, README, CHANGELOG

**Files:**
- Create: `docs/guides/whoop-to-openstrap.md`
- Modify: `README.md`:
  - add `openstrap` to the adapter table as `experimental` / `❌ fixtures
    only` (Auth: "File watch (no API)");
  - link the guide.
- Modify: `CHANGELOG.md`, the `## [Unreleased]` section.

- [ ] **Step 1: Write the guide.** Sections, in this order:
  1. Before your WHOOP membership ends: run `biohub sync whoop` with full
     history, and check the date range in the dashboard.
  2. Firmware warning: WHOOP 5.0/MG on ≥ 50.43 requires a WHOOP-signed
     membership token. OpenStrap may not be able to read the band after
     the membership ends. 4.0 is unaffected. Link
     OpenStrap/edge#673. No bypass advice.
  3. Set up OpenStrap Edge's auto-backup to a synced folder (plaintext),
     or export CSV.
  4. Run `biohub connect openstrap` (watch folder + time zone), then
     `biohub sync openstrap`.
  5. What changes at the switch: one marker; scores come from one source
     per side; OpenStrap readiness/strain are a different algorithm
     from WHOOP recovery/strain, so compare trends, not absolute levels.
  6. Limits: encrypted backups not supported; Bio Age zone/strength
     markers go "missing" after the switch (for now).

- [ ] **Step 2: Add the CHANGELOG entries.** Added: OpenStrap adapter,
  switch-date merge, guide. Changed: score fields no longer fill across
  sources (behaviour change for multi-source users).

- [ ] **Step 3: Run the full verification**

Run: `python -m pytest -q && (cd dashboard && npm test && npm run build)`
→ everything is green.

- [ ] **Step 4: Commit** `docs: WHOOP→OpenStrap switching guide, adapter table, changelog`
