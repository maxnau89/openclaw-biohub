"""Acceptance tests for `fixtures/seed.py --scenario device-switch`."""
import os
import shutil
import sqlite3
import subprocess
import sys
import tempfile
from datetime import date, datetime, timedelta, timezone
from pathlib import Path

import pytest

REPO_ROOT = Path(__file__).resolve().parent.parent
SEED_SCRIPT = REPO_ROOT / "fixtures" / "seed.py"


def _run(home: Path, *extra: str) -> subprocess.CompletedProcess:
    env = {**os.environ, "OPENCLAW_BIOHUB_HOME": str(home)}
    return subprocess.run([sys.executable, str(SEED_SCRIPT), *extra],
                          env=env, capture_output=True, text=True)


@pytest.fixture
def seeded_db():
    home = Path(tempfile.mkdtemp(prefix="biohub-devswitch-"))
    res = _run(home, "--scenario", "device-switch")
    assert res.returncode == 0, res.stderr
    conn = sqlite3.connect(home / "data" / "health.db")
    yield conn
    conn.close()
    shutil.rmtree(home, ignore_errors=True)


def _dates(conn, source):
    return [r[0] for r in conn.execute(
        "SELECT date FROM daily_metrics WHERE source=? ORDER BY date", (source,))]


def test_whoop_120_rows_ending_55_days_ago(seeded_db):
    today = datetime.now(timezone.utc).date()
    d = _dates(seeded_db, "whoop")
    assert len(d) == 120
    assert d[-1] == (today - timedelta(days=55)).isoformat()


def test_garmin_60_rows_ending_today_with_overlap(seeded_db):
    today = datetime.now(timezone.utc).date()
    g = _dates(seeded_db, "garmin")
    w = _dates(seeded_db, "whoop")
    assert len(g) == 60
    assert g[-1] == today.isoformat()
    assert g[0] == (today - timedelta(days=59)).isoformat()
    assert len(set(g) & set(w)) == 5


def test_garmin_fields(seeded_db):
    rows = seeded_db.execute(
        "SELECT hrv_ms, resting_hr, sleep_hours, steps, recovery_score "
        "FROM daily_metrics WHERE source='garmin'").fetchall()
    assert len(rows) == 60
    for hrv, rhr, sleep, steps, rec in rows:
        assert hrv is not None and rhr is not None
        assert sleep is not None and steps is not None
        assert rec is None


def test_garmin_baseline_offsets(seeded_db):
    avg = lambda s, c: seeded_db.execute(
        f"SELECT AVG({c}) FROM daily_metrics WHERE source=?", (s,)).fetchone()[0]
    assert 5 < avg("whoop", "hrv_ms") - avg("garmin", "hrv_ms") < 11
    assert 0.5 < avg("garmin", "resting_hr") - avg("whoop", "resting_hr") < 4


def test_no_future_dates(seeded_db):
    today = datetime.now(timezone.utc).date().isoformat()
    n = seeded_db.execute(
        "SELECT COUNT(*) FROM daily_metrics WHERE date > ?", (today,)).fetchone()[0]
    assert n == 0


def test_scenario_excludes_explicit_source():
    home = Path(tempfile.mkdtemp(prefix="biohub-devswitch-"))
    try:
        res = _run(home, "--scenario", "device-switch", "--source", "oura")
        assert res.returncode != 0
    finally:
        shutil.rmtree(home, ignore_errors=True)
