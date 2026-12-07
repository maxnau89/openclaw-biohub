"""Tests for the OpenStrap Edge export adapter."""
from __future__ import annotations

import os
import sqlite3
import sys
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(REPO_ROOT / "pipeline"))
sys.path.insert(0, str(REPO_ROOT / "fixtures"))

import pytest  # noqa: E402

from adapters.openstrap.edge_queries import SETS, missing_objects  # noqa: E402
from adapters.openstrap.readers import (  # noqa: E402
    EdgeContractError, backup_timestamp, classify, read_csv, read_db,
)
from openstrap_export import make_edge_db, write_edge_csv  # noqa: E402

ADAPTER_DIR = REPO_ROOT / "pipeline" / "adapters" / "openstrap"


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


def test_read_csv_by_filename(tmp_path):
    p = write_edge_csv(tmp_path, "daily", [{"date": "2027-10-01", "readiness": "71", "hrv": "58.2"}])
    b = read_csv(p)
    assert b.set_name == "daily" and b.rows[0]["readiness"] == 71.0
    assert b.rows[0]["date"] == "2027-10-01"


def test_read_csv_by_header_when_renamed(tmp_path):
    p = write_edge_csv(tmp_path, "workouts", [{"date": "2027-10-01", "start_ts": "1790874000",
                                                "type": "run", "duration_min": "50"}])
    p = p.rename(tmp_path / "export.csv")
    b = read_csv(p)
    assert b.set_name == "workouts" and b.rows[0]["start_ts"] == "1790874000"


def test_empty_cells_are_none(tmp_path):
    p = write_edge_csv(tmp_path, "daily", [{"date": "2027-10-01", "readiness": "", "steps": ""}])
    row = read_csv(p).rows[0]
    assert row["readiness"] is None and row["steps"] is None


def test_read_db_and_gz_give_same_rows(tmp_path, monkeypatch):
    import tempfile
    scratch = tmp_path / "scratch"; scratch.mkdir()
    monkeypatch.setattr(tempfile, "tempdir", str(scratch))

    a = read_db(make_edge_db(tmp_path / "a.db", days=5))
    b = read_db(make_edge_db(tmp_path / "b.db.gz", days=5, gz=True))
    assert {x.set_name for x in a} == {"daily", "workouts", "sleep", "metrics"}
    assert [x.rows for x in a] == [x.rows for x in b]
    assert len(a[0].rows) == 5
    assert list(scratch.iterdir()) == []  # gz temp (mkstemp in scratch) cleaned up


def test_read_db_keeps_zone_json(tmp_path):
    w = next(x for x in read_db(make_edge_db(tmp_path / "a.db", days=3)) if x.set_name == "workouts")
    assert "zone_min_json" in w.rows[0]


def test_missing_view_raises_contract_error(tmp_path):
    p = make_edge_db(tmp_path / "a.db", days=1)
    c = sqlite3.connect(p); c.execute("DROP VIEW v_daily"); c.commit(); c.close()
    with pytest.raises(EdgeContractError, match="v_daily.*5ae1e2e"):
        read_db(p)


def test_encrypted_backup_classified(tmp_path):
    p = tmp_path / "openstrap-20271001-080000.db"
    p.write_bytes(os.urandom(256))
    assert classify(p) == "encrypted"


def test_classify_plain_kinds(tmp_path):
    assert classify(make_edge_db(tmp_path / "a.db", days=1)) == "db"
    assert classify(make_edge_db(tmp_path / "b.db.gz", days=1, gz=True)) == "db.gz"
    assert classify(tmp_path / "x.csv") == "csv"
    assert classify(tmp_path / "x.txt") == "unknown"


def test_backup_timestamp():
    assert backup_timestamp(Path("openstrap-20271001-080000-2.db.gz")) == "20271001-080000-2"
    assert backup_timestamp(Path("other.db")) is None


# ---- Task 3: ingest ----
from adapters.openstrap.ingest import apply_batch, ingest_folder  # noqa: E402
from adapters.openstrap.readers import ExportBatch  # noqa: E402


def _raw(tmp_path):
    return sqlite3.connect(tmp_path / "raw.db")


def _count(conn, table):
    return conn.execute(f"SELECT COUNT(*) FROM {table}").fetchone()[0]


def _daily_rows(days, readiness=None):
    return [{"date": f"2027-10-{d:02d}", "readiness": (readiness or {}).get(d, 50.0 + d)}
            for d in days]


def test_same_file_twice_is_noop(tmp_path):
    watch = tmp_path / "w"; watch.mkdir()
    write_edge_csv(watch, "daily", _daily_rows(range(1, 6)))
    conn = _raw(tmp_path)
    r1 = ingest_folder(watch, conn, "Europe/Berlin")
    assert r1.files_ingested == 1 and _count(conn, "os_daily") == 5
    r2 = ingest_folder(watch, conn, "Europe/Berlin")
    assert r2.files_ingested == 0 and r2.files_skipped == 1
    assert _count(conn, "os_daily") == 5


def test_newer_snapshot_overwrites_and_drops(tmp_path):
    watch = tmp_path / "w"; watch.mkdir()
    conn = _raw(tmp_path)
    w1 = [{"date": "2027-10-02", "start_ts": "1790874000", "type": "run"},
          {"date": "2027-10-02", "start_ts": "1790880000", "type": "ride"}]
    write_edge_csv(watch, "daily", _daily_rows(range(1, 6)), stamp=1790841600000)
    write_edge_csv(watch, "workouts", w1, stamp=1790841600000)
    ingest_folder(watch, conn, "Europe/Berlin")
    write_edge_csv(watch, "daily", _daily_rows(range(1, 6), {3: 99.0}), stamp=1790928000000)
    write_edge_csv(watch, "workouts", w1[:1], stamp=1790928000000)
    r = ingest_folder(watch, conn, "Europe/Berlin")
    assert r.files_ingested == 2 and r.rows_deleted == 7
    assert conn.execute("SELECT readiness FROM os_daily WHERE date='2027-10-03'").fetchone()[0] == 99.0
    assert _count(conn, "os_daily") == 5
    assert [x[0] for x in conn.execute("SELECT start_ts FROM os_workouts")] == ["1790874000"]


def test_empty_export_keeps_existing_rows(tmp_path):
    watch = tmp_path / "w"; watch.mkdir()
    conn = _raw(tmp_path)
    write_edge_csv(watch, "daily", _daily_rows(range(1, 6)))
    ingest_folder(watch, conn, "Europe/Berlin")
    write_edge_csv(watch, "daily", [], stamp=1791500000000)
    r = ingest_folder(watch, conn, "Europe/Berlin")
    assert r.rows_deleted == 0 and _count(conn, "os_daily") == 5


def test_backups_applied_in_filename_timestamp_order(tmp_path):
    watch = tmp_path / "w"; watch.mkdir()
    conn = _raw(tmp_path)
    newer = make_edge_db(watch / "openstrap-20271002-080000.db", days=3)
    c = sqlite3.connect(newer)
    c.execute("UPDATE metric_series SET value=77 WHERE key='readiness' AND date='2027-10-02'")
    c.commit(); c.close()
    older = make_edge_db(watch / "openstrap-20271001-080000.db", days=3)
    os.utime(newer, (1_000_000, 1_000_000))  # older mtime than the older-named file
    r = ingest_folder(watch, conn, "Europe/Berlin")
    assert r.files_ingested == 2
    assert conn.execute("SELECT readiness FROM os_daily WHERE date='2027-10-02'").fetchone()[0] == 77.0


def test_workout_date_uses_configured_tz(tmp_path):
    # Berlin is still CEST (UTC+2) on 2027-10-30; DST ends 2027-10-31 03:00.
    conn = _raw(tmp_path)
    conn.executescript((ADAPTER_DIR / "schema.sql").read_text())
    rows = [{"start_ts": "1824931800", "type": "run"},   # 2027-10-30T21:30:00Z -> 23:30 local
            {"start_ts": "1824935400", "type": "run"},   # 2027-10-30T22:30:00Z -> 00:30 on 31st
            {"start_ts": "1824939000", "type": "run"},   # 2027-10-30T23:30:00Z -> 01:30 on 31st
            {"start_ts": "2027-10-30T21:30:00Z", "type": "run"},     # ISO
            {"start_ts": "1824931800000", "type": "run"}]            # epoch ms
    apply_batch(conn, ExportBatch("workouts", rows), "Europe/Berlin")
    got = dict(conn.execute("SELECT start_ts, local_date FROM os_workouts"))
    assert got == {"1824931800": "2027-10-30", "1824935400": "2027-10-31",
                   "1824939000": "2027-10-31", "2027-10-30T21:30:00Z": "2027-10-30",
                   "1824931800000": "2027-10-30"}
    conn.execute("DELETE FROM os_workouts")
    apply_batch(conn, ExportBatch("workouts", rows[:2]), "UTC")
    got = dict(conn.execute("SELECT start_ts, local_date FROM os_workouts"))
    assert set(got.values()) == {"2027-10-30"}


def test_encrypted_and_contract_errors_are_reported_not_fatal(tmp_path):
    watch = tmp_path / "w"; watch.mkdir()
    conn = _raw(tmp_path)
    (watch / "openstrap-20271001-080000.db").write_bytes(os.urandom(256))
    write_edge_csv(watch, "daily", _daily_rows(range(1, 3)))
    r = ingest_folder(watch, conn, "Europe/Berlin")
    assert r.files_ingested == 1
    assert any("encrypted OpenStrap backup skipped" in m for m in r.messages)
    assert conn.execute("SELECT status FROM ingested_files WHERE kind='encrypted'").fetchone()[0] == "skipped"


def test_real_format_csvs_applied_in_stamp_order_not_mtime(tmp_path):
    watch = tmp_path / "w"; watch.mkdir()
    conn = _raw(tmp_path)
    newer = write_edge_csv(watch, "daily", _daily_rows(range(1, 4), {2: 88.0}), stamp=1790928000000)
    older = write_edge_csv(watch, "daily", _daily_rows(range(1, 4), {2: 11.0}), stamp=1790841600000)
    os.utime(newer, (1_000_000, 1_000_000))   # newer stamp, oldest mtime
    os.utime(older, (2_000_000, 2_000_000))
    assert newer.name == "openstrap_daily_1790928000000.csv"
    ingest_folder(watch, conn, "Europe/Berlin")
    assert conn.execute("SELECT readiness FROM os_daily WHERE date='2027-10-02'").fetchone()[0] == 88.0


def test_non_ingested_edge_csvs_are_skipped_not_errors(tmp_path):
    watch = tmp_path / "w"; watch.mkdir()
    conn = _raw(tmp_path)
    (watch / "openstrap_heart_rate_2027-10-01_2027-10-07_1790841600000.csv").write_text("t,bpm\n1,60\n")
    (watch / "openstrap_journal_1790841600000.csv").write_text("date,note\n2027-10-01,x\n")
    (watch / "mystery.csv").write_text("a,b\n1,2\n")
    write_edge_csv(watch, "daily", _daily_rows(range(1, 3)))
    r1 = ingest_folder(watch, conn, "Europe/Berlin")
    assert r1.files_ingested == 1 and r1.files_skipped == 3
    assert conn.execute("SELECT COUNT(*) FROM ingested_files WHERE status='error'").fetchone()[0] == 0
    r2 = ingest_folder(watch, conn, "Europe/Berlin")
    assert r2.files_skipped == 4 and r2.messages == []


def _truncated_gz(path):
    """A half-written .db.gz (app killed mid-backup)."""
    full = make_edge_db(path.with_name("full-" + path.name), days=40, gz=True)
    data = full.read_bytes()
    full.unlink()
    path.write_bytes(data[: len(data) // 2])
    return path


def test_corrupt_gz_is_skipped_and_newer_backup_still_ingested(tmp_path):
    watch = tmp_path / "w"; watch.mkdir()
    conn = _raw(tmp_path)
    _truncated_gz(watch / "openstrap-20271001-080000.db.gz")
    make_edge_db(watch / "openstrap-20271002-080000.db.gz", days=3, gz=True)
    r = ingest_folder(watch, conn, "UTC")
    assert r.files_ingested == 1
    assert any(m == "corrupt OpenStrap backup skipped: openstrap-20271001-080000.db.gz"
               for m in r.messages)
    assert _count(conn, "os_daily") == 3
    st = conn.execute("SELECT status FROM ingested_files WHERE path LIKE '%20271001%'").fetchone()[0]
    assert st == "skipped"
    r2 = ingest_folder(watch, conn, "UTC")   # not retried
    assert r2.files_skipped == 2 and r2.messages == []


def test_classify_flags_corrupt_deflate_stream(tmp_path):
    import gzip
    p = tmp_path / "openstrap-20271001-080000.db.gz"
    good = gzip.compress(b"SQLite format 3\x00" + b"x" * 64)
    p.write_bytes(good[:10] + b"\xff" * (len(good) - 10))   # valid header, garbage body
    assert classify(p) == "corrupt"


def test_read_db_removes_temp_file_when_read_fails(tmp_path, monkeypatch):
    import tempfile
    from adapters.openstrap.readers import CorruptBackup
    scratch = tmp_path / "scratch"; scratch.mkdir()
    monkeypatch.setattr(tempfile, "tempdir", str(scratch))
    with pytest.raises(CorruptBackup):
        read_db(_truncated_gz(tmp_path / "t.db.gz"))
    assert list(scratch.iterdir()) == []
    p = make_edge_db(tmp_path / "a.db", days=1)
    c = sqlite3.connect(p); c.execute("DROP VIEW v_daily"); c.commit(); c.close()
    gz = tmp_path / "a.db.gz"
    import gzip
    gz.write_bytes(gzip.compress(p.read_bytes()))
    with pytest.raises(EdgeContractError):
        read_db(gz)
    assert list(scratch.iterdir()) == []


def test_read_db_handles_special_chars_in_path(tmp_path):
    d = tmp_path / "Backups #2 100%"; d.mkdir()
    batches = read_db(make_edge_db(d / "a.db", days=2))
    assert len(batches[0].rows) == 2


# ── Task 4: adapter, rollup, registry ───────────────────────────────────────
def _seed_daily(conn, **kw):
    conn.executescript((ADAPTER_DIR / "schema.sql").read_text())
    row = dict(date="2027-10-01", readiness=71, hrv=58.2, resting_hr=52, sleep_min=450,
               deep_min=90, rem_min=100, light_min=260, strain=12.3, total_calories=2600,
               steps=9000, sleep_efficiency=91.5, algo_version="3.2", source="band")
    row.update(kw)
    cols = ",".join(row)
    conn.execute(f"INSERT INTO os_daily ({cols}) VALUES ({','.join('?' * len(row))})",
                 list(row.values()))
    conn.commit()


def test_rollup_maps_fields(tmp_path):
    from adapters.openstrap.sync import rollup_rows
    conn = _raw(tmp_path)
    _seed_daily(conn)
    (r,) = rollup_rows(conn)
    assert r["source"] == "openstrap" and r["date"] == "2027-10-01"
    assert r["recovery_score"] == 71 and r["hrv_ms"] == 58.2 and r["resting_hr"] == 52
    assert r["sleep_hours"] == 7.5 and r["deep_sleep_hours"] == 1.5
    assert r["rem_hours"] == pytest.approx(1.6667, abs=1e-3)
    assert r["light_sleep_hours"] == pytest.approx(4.3333, abs=1e-3)
    assert r["day_strain"] == 12.3           # Edge 0-21, never rescaled
    assert r["sleep_efficiency"] == 91.5     # percent, same as other adapters
    assert r["calories_burned"] == 2600 and r["steps"] == 9000
    assert r["notes"] == "algo=3.2; src=band"
    assert r["skin_temp_c"] is None and r["spo2"] is None and r["sleep_performance"] is None


def test_rollup_rounds_recovery_and_rhr_to_integers(tmp_path):
    from adapters.openstrap.sync import rollup_rows
    conn = _raw(tmp_path)
    _seed_daily(conn, readiness=84.5, resting_hr=55.23)
    (r,) = rollup_rows(conn)
    assert r["recovery_score"] == 85 and isinstance(r["recovery_score"], int)
    assert r["resting_hr"] == 55 and isinstance(r["resting_hr"], int)
    _seed_daily(conn, date="2027-10-02", readiness=None, resting_hr=None)
    assert rollup_rows(conn)[1]["recovery_score"] is None


def test_rollup_skips_vendor_snapshot_days(tmp_path):
    from adapters.openstrap.sync import rollup_rows
    conn = _raw(tmp_path)
    _seed_daily(conn, date="2027-10-01", source="band")
    _seed_daily(conn, date="2027-10-02", source="whoop_export")
    _seed_daily(conn, date="2027-10-03", source="cloud_v2")
    _seed_daily(conn, date="2027-10-04", source=None)   # pre-v43 day: unknown, kept
    assert [r["date"] for r in rollup_rows(conn)] == ["2027-10-01", "2027-10-04"]


def test_rollup_never_writes_skin_temp_z_to_celsius(tmp_path):
    from adapters.openstrap.sync import rollup_rows
    conn = _raw(tmp_path)
    _seed_daily(conn)
    conn.execute("INSERT INTO os_metrics VALUES ('2027-10-01','skin_temp_z',1.4)")
    conn.execute("INSERT INTO os_metrics VALUES ('2027-10-01','spo2',96.0)")
    (r,) = rollup_rows(conn)
    assert r["skin_temp_c"] is None and r["spo2"] == 96.0


def _health_home(tmp_path, monkeypatch):
    import importlib
    monkeypatch.setenv("OPENCLAW_BIOHUB_HOME", str(tmp_path))
    (tmp_path / "data").mkdir(parents=True, exist_ok=True)
    import paths as paths_mod
    importlib.reload(paths_mod)
    import adapters.base as base_mod
    importlib.reload(base_mod)
    import adapters.openstrap.sync as mod
    importlib.reload(mod)
    schema = (REPO_ROOT / "db" / "schema.sql").read_text().split("-- DB 2:", 1)[0]
    h = sqlite3.connect(tmp_path / "data" / "health.db")
    h.executescript(schema)
    h.close()
    return mod


def test_sync_then_rollup_writes_daily_metrics(tmp_path, monkeypatch):
    import json
    mod = _health_home(tmp_path, monkeypatch)
    watch = tmp_path / "inbox"; watch.mkdir()
    make_edge_db(watch / "openstrap-20271001-080000.db", days=5)
    (tmp_path / "secrets").mkdir()
    (tmp_path / "secrets" / "openstrap.json").write_text(
        json.dumps({"watch_dir": str(watch), "tz": "Europe/Berlin"}))
    a = mod.OpenStrapAdapter()
    res = a.sync()
    assert res.error is None and res.rows_inserted > 0
    assert a.rollup_to_health_db() == 5
    with sqlite3.connect(tmp_path / "data" / "health.db") as c:
        rows = c.execute("SELECT source, day_strain FROM daily_metrics").fetchall()
    assert len(rows) == 5 and {r[0] for r in rows} == {"openstrap"}
    assert all(0 <= r[1] <= 21 for r in rows)


def test_rollup_deletes_days_no_longer_in_raw(tmp_path, monkeypatch):
    mod = _health_home(tmp_path, monkeypatch)
    a = mod.OpenStrapAdapter()
    a.raw_db_path.parent.mkdir(parents=True, exist_ok=True)
    raw = sqlite3.connect(a.raw_db_path)
    _seed_daily(raw, date="2027-10-01")
    _seed_daily(raw, date="2027-10-02")
    assert a.rollup_to_health_db() == 2
    raw.execute("DELETE FROM os_daily WHERE date='2027-10-02'"); raw.commit()
    assert a.rollup_to_health_db() == 1
    with sqlite3.connect(tmp_path / "data" / "health.db") as c:
        assert [r[0] for r in c.execute("SELECT date FROM daily_metrics")] == ["2027-10-01"]


def test_sync_reports_encrypted_backup_as_error(tmp_path, monkeypatch):
    import json
    mod = _health_home(tmp_path, monkeypatch)
    watch = tmp_path / "inbox"; watch.mkdir()
    (watch / "openstrap-20271001-080000.db").write_bytes(os.urandom(256))
    (tmp_path / "secrets").mkdir()
    (tmp_path / "secrets" / "openstrap.json").write_text(
        json.dumps({"watch_dir": str(watch), "tz": "UTC"}))
    res = mod.OpenStrapAdapter().sync()
    assert res.rows_inserted == 0 and "encrypted OpenStrap backup skipped" in res.error


def test_configure_interactive_writes_secrets_0600(tmp_path, monkeypatch):
    import json
    mod = _health_home(tmp_path, monkeypatch)
    answers = iter([str(tmp_path / "in"), "Europe/Berlin"])
    monkeypatch.setattr("builtins.input", lambda *_: next(answers))
    a = mod.OpenStrapAdapter()
    a.configure_interactive()
    assert json.loads(a.secrets_path.read_text()) == {
        "watch_dir": str(tmp_path / "in"), "tz": "Europe/Berlin"}
    assert a.secrets_path.stat().st_mode & 0o777 == 0o600
    answers = iter([str(tmp_path / "in"), "Not/AZone", "UTC"])
    a.configure_interactive()
    assert json.loads(a.secrets_path.read_text())["tz"] == "UTC"


def test_setup_instructions_cover_key_points():
    from adapters.openstrap.sync import OpenStrapAdapter
    t = OpenStrapAdapter().setup_instructions()
    for needle in ("50.43", "plaintext", "Settings", "ncrypted"):
        assert needle in t


def test_registry_lists_openstrap():
    from biohub.registry import ADAPTERS
    a = ADAPTERS["openstrap"]
    assert a.stability == "experimental" and a.requires_oauth is False
    assert a.display_name == "OpenStrap Edge" and a.raw_db_name == "openstrap_raw.db"
