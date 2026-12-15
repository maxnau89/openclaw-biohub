"""Tests for biohub.experiments: blocked schedule, lifecycle, check-in arms."""
from __future__ import annotations

import json
import sqlite3
import sys
from datetime import date, timedelta
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from biohub import checkin, experiments
from biohub.cli import main as cli_main

TODAY = date(2026, 12, 8)


@pytest.fixture
def db(tmp_path):
    path = tmp_path / "health.db"
    sqlite3.connect(path).close()
    return path


@pytest.fixture
def item(db):
    return checkin.add_item("supplement", supplement="Magnesium", dose=400, unit="mg",
                            db_path=db)


def _sched(db, exp_id):
    conn = sqlite3.connect(db)
    rows = conn.execute(
        "SELECT date, arm FROM experiment_schedule WHERE experiment_id=? ORDER BY date",
        (exp_id,)).fetchall()
    conn.close()
    return rows


def test_start_defaults(db, item):
    e = experiments.start(item["id"], seed=1, db_path=db, today=TODAY)
    assert e["days"] == 28 and e["block_size"] == 2 and e["seed"] == 1
    assert e["start_date"] == "2026-12-09" and e["end_date"] == "2027-01-05"
    assert e["status"] == "running" and e["schedule_length"] == 28
    assert e["outcomes"] == ["hrv_ms", "resting_hr", "deep_sleep_hours",
                             "sleep_efficiency", "sleep_hours", "recovery_score"]
    rows = _sched(db, e["id"])
    assert len(rows) == 28
    assert rows[0][0] == "2026-12-09" and rows[-1][0] == "2027-01-05"


def test_each_block_of_two_has_one_on(db, item):
    for seed in range(20):
        conn = sqlite3.connect(db)
        conn.execute("DELETE FROM experiments")
        conn.commit(); conn.close()
        e = experiments.start(item["id"], days=12, seed=seed, db_path=db, today=TODAY)
        arms = [a for _, a in _sched(db, e["id"])]
        for i in range(0, 12, 2):
            assert sorted(arms[i:i + 2]) == ["off", "on"]


def test_same_seed_same_schedule_and_random_default_recorded(db):
    a = checkin.add_item("behavior", label="A", db_path=db)
    b = checkin.add_item("behavior", label="B", db_path=db)
    ea = experiments.start(a["id"], seed=42, db_path=db, today=TODAY)
    eb = experiments.start(b["id"], seed=42, db_path=db, today=TODAY)
    assert [x[1] for x in _sched(db, ea["id"])] == [x[1] for x in _sched(db, eb["id"])]
    c = checkin.add_item("behavior", label="C", db_path=db)
    ec = experiments.start(c["id"], db_path=db, today=TODAY)
    assert isinstance(ec["seed"], int)
    conn = sqlite3.connect(db)
    assert conn.execute("SELECT seed FROM experiments WHERE id=?", (ec["id"],)).fetchone()[0] == ec["seed"]


def test_second_running_refused_but_after_stop_allowed(db, item):
    e = experiments.start(item["id"], db_path=db, today=TODAY)
    with pytest.raises(ValueError, match="already"):
        experiments.start(item["id"], db_path=db, today=TODAY)
    experiments.stop(e["id"], db_path=db, today=TODAY)
    experiments.start(item["id"], db_path=db, today=TODAY)


@pytest.mark.parametrize("days", [7, 6, 9, 0, -2])
def test_bad_days_refused(db, item, days):
    with pytest.raises(ValueError, match="days"):
        experiments.start(item["id"], days=days, db_path=db, today=TODAY)


def test_unknown_item_refused(db):
    checkin.list_items(db_path=db)
    with pytest.raises(ValueError):
        experiments.start(99, db_path=db, today=TODAY)


def test_custom_outcomes_and_start(db, item):
    e = experiments.start(item["id"], days=8, outcomes=["hrv_ms", "sleep_hours"],
                          start="2026-12-20", db_path=db, today=TODAY)
    assert e["outcomes"] == ["hrv_ms", "sleep_hours"]
    assert e["start_date"] == "2026-12-20" and e["end_date"] == "2026-12-27"


def test_proposal_uses_arm_on_experiment_evening(db, item):
    e = experiments.start(item["id"], seed=3, start="2026-12-07", allow_past=True, db_path=db, today=TODAY)
    arms = dict(_sched(db, e["id"]))
    p = checkin.propose("2026-12-07", db_path=db, today=TODAY)
    i = p["items"][0]
    assert i["from_experiment"] is True and i["confidence"] == 1.0 and i["unsure"] is False
    assert i["done"] == (1 if arms["2026-12-07"] == "on" else 0)
    p2 = checkin.propose("2026-12-06", db_path=db, today=TODAY)  # before start
    assert p2["items"][0]["from_experiment"] is False


def test_tonight_lists_todays_arm_with_day_index(db, item):
    e = experiments.start(item["id"], seed=3, start="2026-12-07", allow_past=True, days=10,
                          db_path=db, today=TODAY)
    arms = dict(_sched(db, e["id"]))
    conn = checkin._connect(db)
    t = experiments.tonight("2026-12-08", conn)
    assert t == [{"experiment_id": e["id"], "item_id": item["id"], "label": "Magnesium",
                  "arm": arms["2026-12-08"], "day": 2, "days": 10}]
    assert experiments.tonight("2026-12-30", conn) == []
    assert experiments.arm_for(item["id"], "2026-12-30", conn) is None


def test_arm_for_still_answers_last_evening_after_finish(db, item):
    e = experiments.start(item["id"], days=8, seed=1, start="2026-12-01", allow_past=True, db_path=db, today=TODAY)
    # last evening 2026-12-08 is TODAY; morning check-in is on 12-09
    nxt = TODAY + timedelta(days=1)
    p = checkin.propose("2026-12-08", db_path=db, today=nxt)
    assert p["items"][0]["from_experiment"] is True
    assert experiments.status(db_path=db, today=nxt)[0]["status"] == "finished"


def test_auto_finish_on_status(db, item):
    e = experiments.start(item["id"], days=8, start="2026-12-01", allow_past=True, db_path=db, today=TODAY)
    # last date 12-08; still running on 12-08
    assert experiments.status(db_path=db, today=TODAY)[0]["status"] == "running"
    s = experiments.status(db_path=db, today=date(2026, 12, 9))
    assert s[0]["status"] == "finished"
    conn = sqlite3.connect(db)
    assert conn.execute("SELECT status FROM experiments").fetchone()[0] == "finished"


def test_auto_finish_on_propose(db, item):
    experiments.start(item["id"], days=8, start="2026-12-01", allow_past=True, db_path=db, today=TODAY)
    checkin.propose(db_path=db, today=date(2026, 12, 10))
    conn = sqlite3.connect(db)
    assert conn.execute("SELECT status FROM experiments").fetchone()[0] == "finished"


def test_status_day_and_adherence(db, item):
    e = experiments.start(item["id"], days=10, seed=5, start="2026-12-05", allow_past=True, db_path=db, today=TODAY)
    arms = dict(_sched(db, e["id"]))
    # 12-05 adherent, 12-06 non-adherent, 12-07 unanswered
    d5 = 1 if arms["2026-12-05"] == "on" else 0
    d6 = 0 if arms["2026-12-06"] == "on" else 1
    checkin.save_answers("2026-12-05", [{"item_id": item["id"], "done": d5}], "cli", False, db_path=db)
    checkin.save_answers("2026-12-06", [{"item_id": item["id"], "done": d6}], "cli", False, db_path=db)
    s = experiments.status(db_path=db, today=TODAY)[0]
    assert s["id"] == e["id"] and s["item_label"] == "Magnesium" and s["name"]
    assert s["day"] == 4 and s["days"] == 10
    assert s["start_date"] == "2026-12-05" and s["end_date"] == "2026-12-14"
    # past evenings: 12-05, 06, 07 (today's evening is not past); 12-07 is
    # yesterday and unanswered -> pending (answer due this morning), not a miss
    assert s["past_evenings"] == 2
    assert s["adherence"] == pytest.approx(1 / 2)
    assert s["item_active"] is True
    sch = s["schedule"]
    assert [r["date"] for r in sch] == sorted(arms) and len(sch) == 10
    assert {r["date"]: r["arm"] for r in sch} == arms
    assert (sch[0]["answered"], sch[0]["adherent"]) == (True, True)
    assert (sch[1]["answered"], sch[1]["adherent"]) == (True, False)
    assert (sch[2]["answered"], sch[2]["adherent"]) == (False, False)


def test_disabled_item_mid_experiment(db, item):
    experiments.start(item["id"], seed=2, start="2026-12-07", allow_past=True, db_path=db, today=TODAY)
    checkin.disable_item(item["id"], db_path=db)
    assert experiments.status(db_path=db, today=TODAY)[0]["item_active"] is False
    p = checkin.propose("2026-12-07", db_path=db, today=TODAY)
    assert p["items"] == [] and p["tonight"] == []


def test_stop(db, item):
    e = experiments.start(item["id"], start="2026-12-05", allow_past=True, db_path=db, today=TODAY)
    r = experiments.stop(e["id"], db_path=db, today=TODAY)
    assert r["status"] == "stopped"
    assert experiments.status(db_path=db, today=TODAY)[0]["status"] == "stopped"
    conn = checkin._connect(db)
    assert experiments.tonight("2026-12-09", conn) == []
    with pytest.raises(ValueError):
        experiments.stop(e["id"], db_path=db, today=TODAY)
    with pytest.raises(ValueError):
        experiments.stop(999, db_path=db, today=TODAY)


def test_outcome_date_mapping():
    # WHOOP: recovery date(created_at) = morning after the evening
    assert experiments.outcome_date("2026-12-31", "whoop") == "2027-01-01"
    # Oura: daily_sleep.day = wake-up day
    assert experiments.outcome_date("2026-12-08", "oura") == "2026-12-09"
    # unknown source -> D+1
    assert experiments.outcome_date("2026-12-08", "mystery") == "2026-12-09"


def test_cli_experiment_flow(db, item, monkeypatch, capsys):
    monkeypatch.setattr("biohub.checkin.paths.HEALTH_DB", db)
    assert cli_main(["experiment", "start", "--item", str(item["id"]),
                     "--days", "8", "--outcomes", "hrv_ms,sleep_hours"]) == 0
    out = json.loads(capsys.readouterr().out)
    assert out["schedule_length"] == 8 and out["outcomes"] == ["hrv_ms", "sleep_hours"]
    assert cli_main(["experiment", "status"]) == 0
    st = json.loads(capsys.readouterr().out)
    assert st[0]["id"] == out["id"]
    assert cli_main(["experiment", "start", "--item", str(item["id"])]) == 1
    capsys.readouterr()
    assert cli_main(["experiment", "stop", str(out["id"])]) == 0
    assert json.loads(capsys.readouterr().out)["status"] == "stopped"
