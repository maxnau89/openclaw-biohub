"""Acceptance tests for `fixtures/seed.py --scenario checkin`."""
import os
import shutil
import sqlite3
import subprocess
import sys
import tempfile
from pathlib import Path

import pytest

REPO_ROOT = Path(__file__).resolve().parent.parent
SEED_SCRIPT = REPO_ROOT / "fixtures" / "seed.py"
sys.path.insert(0, str(REPO_ROOT))


def _run(home: Path, *extra: str) -> subprocess.CompletedProcess:
    env = {**os.environ, "OPENCLAW_BIOHUB_HOME": str(home)}
    return subprocess.run([sys.executable, str(SEED_SCRIPT), *extra],
                          env=env, capture_output=True, text=True)


@pytest.fixture
def seeded():
    home = Path(tempfile.mkdtemp(prefix="biohub-checkin-"))
    res = _run(home, "--scenario", "checkin")
    assert res.returncode == 0, res.stderr
    db = home / "data" / "health.db"
    conn = sqlite3.connect(db)
    yield db, conn
    conn.close()
    shutil.rmtree(home, ignore_errors=True)


def test_tables_populated(seeded):
    _, conn = seeded
    items = conn.execute("SELECT label, kind FROM checkin_items ORDER BY id").fetchall()
    assert items == [("Magnesium", "supplement"), ("Kreatin", "supplement"),
                     ("Kein Koffein nach 14 Uhr", "behavior")]
    assert conn.execute("SELECT COUNT(*) FROM checkins").fetchone()[0] == 42
    assert conn.execute("SELECT COUNT(*) FROM checkin_answers").fetchone()[0] == 42 * 3
    assert conn.execute("SELECT COUNT(*) FROM experiment_schedule").fetchone()[0] == 28
    assert conn.execute(
        "SELECT COUNT(*) FROM supplement_log WHERE source='checkin'").fetchone()[0] > 40


def test_yesterday_left_open_and_weekday_pattern(seeded):
    db, conn = seeded
    from biohub import checkin
    p = checkin.propose(db_path=db)
    assert p["already_answered"] is False
    assert len(p["items"]) == 3
    # caffeine cut-off: mostly weekdays
    from datetime import date
    rows = conn.execute(
        "SELECT date, done FROM checkin_answers WHERE item_id=3").fetchall()
    wk = [d for ds, d in rows if date.fromisoformat(ds).weekday() < 5]
    we = [d for ds, d in rows if date.fromisoformat(ds).weekday() >= 5]
    assert sum(wk) / len(wk) > 0.7 and sum(we) / len(we) < 0.5


def test_experiment_finished_with_positive_primary_effect(seeded):
    db, _ = seeded
    from biohub import experiments
    rep = experiments.report(db_path=db)
    assert rep["experiment"]["status"] == "finished"
    assert rep["source"] == "whoop"
    assert rep["enough_data"] is True
    primary = rep["outcomes"][0]
    assert primary["key"] == "deep_sleep_hours" and primary["primary"] is True
    assert primary["effect"] > 0
    assert primary["verdict"] == "likely helps"
    hrv = next(o for o in rep["outcomes"] if o["key"] == "hrv_ms")
    assert hrv["effect"] > 0


def test_schedule_balanced(seeded):
    _, conn = seeded
    arms = [a for (a,) in conn.execute("SELECT arm FROM experiment_schedule ORDER BY date")]
    assert arms.count("on") == 14 and arms.count("off") == 14


def test_exclusive_with_source():
    home = Path(tempfile.mkdtemp(prefix="biohub-checkin-x-"))
    try:
        res = _run(home, "--scenario", "checkin", "--source", "oura")
        assert res.returncode != 0
    finally:
        shutil.rmtree(home, ignore_errors=True)
