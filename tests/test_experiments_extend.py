"""Tests for experiments.extend, provisional reports, the shared adherence
definition and the past-start guard."""
from __future__ import annotations

import json
import random
import sqlite3
import sys
from datetime import date, timedelta
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from biohub import checkin, experiments
from biohub.cli import main as cli_main

START = "2026-11-01"           # 28 evenings 11-01 .. 11-28
FINISHED_DAY = date(2026, 11, 29)  # morning after the last evening


@pytest.fixture
def db(tmp_path):
    path = tmp_path / "health.db"
    conn = sqlite3.connect(path)
    conn.executescript(checkin._core_ddl("daily_metrics"))
    conn.close()
    return path


@pytest.fixture
def item(db):
    return checkin.add_item("behavior", label="Magnesium", db_path=db)


def _sched(db, exp_id):
    conn = sqlite3.connect(db)
    rows = conn.execute("SELECT date, arm FROM experiment_schedule WHERE experiment_id=? "
                        "ORDER BY date", (exp_id,)).fetchall()
    conn.close()
    return rows


def _fill(db, sched, effect=1.0, seed=1):
    rng = random.Random(seed)
    conn = sqlite3.connect(db)
    for d, arm in sched:
        od = (date.fromisoformat(d) + timedelta(days=1)).isoformat()
        conn.execute("INSERT OR REPLACE INTO daily_metrics (source, date, hrv_ms) VALUES (?,?,?)",
                     ("whoop", od, 60 + (effect if arm == "on" else 0) + rng.gauss(0, 3)))
    conn.commit()
    conn.close()


def _start(db, item, **kw):
    kw.setdefault("start", START)
    kw.setdefault("today", FINISHED_DAY)
    return experiments.start(item["id"], seed=7, outcomes=["hrv_ms"], db_path=db,
                             allow_past=True, **kw)


# ─── extend ──────────────────────────────────────────────────────────────────


def test_extend_finished_appends_blocks_and_reopens(db, item):
    e = _start(db, item)
    assert experiments.status(db_path=db, today=FINISHED_DAY)[0]["status"] == "finished"
    x = experiments.extend(e["id"], seed=11, db_path=db, today=FINISHED_DAY)
    assert x["status"] == "running" and x["days"] == 56 and x["schedule_length"] == 56
    assert x["start_date"] == START and x["end_date"] == "2026-12-26"
    assert x["seed"] == 7
    assert x["extensions"] == [{"first_date": "2026-11-29", "days": 28, "seed": 11}]
    rows = _sched(db, e["id"])
    dates = [d for d, _ in rows]
    assert dates == [(date(2026, 11, 1) + timedelta(days=i)).isoformat() for i in range(56)]
    new = [a for _, a in rows[28:]]
    for i in range(0, 28, 2):
        assert sorted(new[i:i + 2]) == ["off", "on"]
    # reproducible from the recorded extension seed
    assert new == experiments._make_schedule(11, 28)
    # the check-in follows the new arms
    p = checkin.propose("2026-11-29", db_path=db, today=date(2026, 11, 30))
    assert p["items"][0]["from_experiment"] is True


def test_extend_report_covers_whole_schedule(db, item):
    e = _start(db, item)
    experiments.extend(e["id"], seed=11, db_path=db, today=FINISHED_DAY)
    _fill(db, _sched(db, e["id"]))
    later = date(2026, 12, 28)  # all 56 outcomes measured; auto-finished again
    rep = experiments.report(e["id"], db_path=db, today=later)
    assert rep["experiment"]["status"] == "finished" and rep["provisional"] is False
    assert rep["evenings"]["on"] == 28 and rep["evenings"]["off"] == 28
    o = rep["outcomes"][0]
    assert o["n_on"] + o["n_off"] == 56


def test_extend_running_and_custom_days(db, item):
    e = _start(db, item, today=date(2026, 11, 10))
    x = experiments.extend(e["id"], days=4, seed=3, db_path=db, today=date(2026, 11, 10))
    assert x["status"] == "running" and x["days"] == 32 and x["end_date"] == "2026-12-02"


@pytest.mark.parametrize("days", [0, 1, 3, -2, True])
def test_extend_bad_days(db, item, days):
    e = _start(db, item)
    with pytest.raises(ValueError, match="days"):
        experiments.extend(e["id"], days=days, db_path=db, today=FINISHED_DAY)


def test_extend_refusals(db, item):
    e = _start(db, item)
    with pytest.raises(ValueError, match="no experiment"):
        experiments.extend(999, db_path=db, today=FINISHED_DAY)
    other = checkin.add_item("behavior", label="Sauna", db_path=db)
    s = experiments.start(other["id"], start="2026-11-29", db_path=db, today=FINISHED_DAY)
    experiments.stop(s["id"], db_path=db, today=date(2026, 11, 30))
    with pytest.raises(ValueError, match="stopped"):
        experiments.extend(s["id"], db_path=db, today=date(2026, 11, 30))
    checkin.disable_item(item["id"], db_path=db)
    with pytest.raises(ValueError, match="inactive"):
        experiments.extend(e["id"], db_path=db, today=FINISHED_DAY)


def test_extend_refused_when_item_has_another_running(db, item):
    e = _start(db, item)
    experiments.start(item["id"], start="2026-11-30", db_path=db, today=FINISHED_DAY)
    with pytest.raises(ValueError, match="already has running"):
        experiments.extend(e["id"], db_path=db, today=FINISHED_DAY)


def test_cli_extend(db, item, monkeypatch, capsys):
    monkeypatch.setattr("biohub.checkin.paths.HEALTH_DB", db)
    e = experiments.start(item["id"], days=8, seed=1, db_path=db)  # starts tomorrow
    assert cli_main(["experiment", "extend", str(e["id"]), "--days", "6"]) == 0
    out = json.loads(capsys.readouterr().out)
    assert out["days"] == 14 and out["schedule_length"] == 14 and len(out["extensions"]) == 1
    assert cli_main(["experiment", "extend", str(e["id"]), "--days", "5"]) == 1


# ─── provisional / hint ──────────────────────────────────────────────────────


def test_running_report_is_provisional_and_has_no_hint(db, item):
    e = _start(db, item, days=40, today=date(2026, 12, 8))  # runs to 12-10
    sched = _sched(db, e["id"])
    _fill(db, [s for s in sched if s[0] < "2026-12-07"], effect=1.0)
    rep = experiments.report(e["id"], db_path=db, today=date(2026, 12, 8))
    assert rep["experiment"]["status"] == "running" and rep["provisional"] is True
    assert rep["outcomes"][0]["verdict"] != "too little data"
    assert rep["hint"] is None and rep["extend_evenings"] is None
    lines = experiments.format_report(rep).splitlines()
    assert any(l.startswith("Gesamt (vorläufig): ") for l in lines)
    assert "→ vorläufig " in next(l for l in lines if l.startswith("HRV"))
    assert not any(l.startswith("Tipp:") for l in lines)


def test_finished_report_not_provisional(db, item):
    e = _start(db, item)
    _fill(db, _sched(db, e["id"]))
    rep = experiments.report(e["id"], db_path=db, today=date(2026, 12, 8))
    assert rep["provisional"] is False
    assert "vorläufig" not in experiments.format_report(rep)


# ─── adherence: one definition ───────────────────────────────────────────────


def test_status_and_report_adherence_agree(db, item):
    today = date(2026, 11, 20)
    e = _start(db, item, today=today)
    sched = _sched(db, e["id"])
    _fill(db, [s for s in sched if s[0] < "2026-11-19"])
    # answer past evenings correctly except 11-10 (old miss) and yesterday
    # 11-19 (answer still due this morning -> pending, not counted)
    for d, arm in sched:
        if d < "2026-11-19" and d != "2026-11-10":
            checkin.save_answers(d, [{"item_id": item["id"], "done": 1 if arm == "on" else 0}],
                                 "cli", False, db_path=db)
    st = experiments.status(db_path=db, today=today)[0]
    rep = experiments.report(e["id"], db_path=db, today=today)
    assert st["past_evenings"] == 18
    assert st["adherence"] == pytest.approx(17 / 18)
    assert rep["adherence"] == st["adherence"]
    # analysed evenings exclude the pending outcome; adherence does not
    assert rep["evenings"]["on"] + rep["evenings"]["off"] == 18


# ─── start guard ─────────────────────────────────────────────────────────────


def test_start_in_the_past_refused(db, item):
    with pytest.raises(ValueError, match="past"):
        experiments.start(item["id"], start="2026-12-07", db_path=db, today=date(2026, 12, 8))
    e = experiments.start(item["id"], start="2026-12-08", db_path=db, today=date(2026, 12, 8))
    assert e["start_date"] == "2026-12-08"  # tonight is fine


# ─── wording ─────────────────────────────────────────────────────────────────


def test_pct_extremes_and_no_effect_wording():
    assert experiments._pct(0.999) == ">99 %"
    assert experiments._pct(0.001) == "<1 %"
    assert experiments._pct(0.5) == "50 %"
    assert experiments.VERDICT_DE["likely no effect"] == "kein nennenswerter Effekt"


def test_one_evening_old_with_yesterday_unanswered_does_not_warn(db, item):
    e = experiments.start(item["id"], start="2026-12-07", allow_past=True, db_path=db,
                          today=date(2026, 12, 8))
    rep = experiments.report(e["id"], db_path=db, today=date(2026, 12, 8))
    assert rep["adherence"] is None and rep["adherence_warning"] is False
    st = experiments.status(db_path=db, today=date(2026, 12, 8))[0]
    assert st["adherence"] is None and st["past_evenings"] == 0
    # once answered (wrongly) it counts
    arm = dict(_sched(db, e["id"]))["2026-12-07"]
    checkin.save_answers("2026-12-07", [{"item_id": item["id"], "done": 0 if arm == "on" else 1}],
                         "cli", False, db_path=db)
    rep = experiments.report(e["id"], db_path=db, today=date(2026, 12, 8))
    assert rep["adherence"] == 0 and rep["adherence_warning"] is True


# ─── extend with a gap ───────────────────────────────────────────────────────


def test_extend_days_after_finish_starts_today_with_gap(db, item):
    e = _start(db, item)  # evenings 11-01 .. 11-28
    sched_old = _sched(db, e["id"])
    for d, arm in sched_old:  # all answered correctly
        checkin.save_answers(d, [{"item_id": item["id"], "done": 1 if arm == "on" else 0}],
                             "cli", False, db_path=db)
    later = date(2026, 12, 3)  # 5 days after the morning it finished
    assert experiments.status(db_path=db, today=later)[0]["status"] == "finished"
    x = experiments.extend(e["id"], days=8, seed=5, db_path=db, today=later)
    assert x["status"] == "running" and x["days"] == 36
    assert x["extensions"] == [{"first_date": "2026-12-03", "days": 8, "seed": 5}]
    assert x["start_date"] == START and x["end_date"] == "2026-12-10"
    dates = [d for d, _ in _sched(db, e["id"])]
    assert dates[27] == "2026-11-28" and dates[28] == "2026-12-03" and len(dates) == 36
    assert not any("2026-11-29" <= d <= "2026-12-02" for d in dates)  # gap unscheduled
    # tonight follows the new block, day counts scheduled evenings only
    conn = checkin._connect(db)
    t = experiments.tonight("2026-12-03", conn)
    conn.close()
    assert t[0]["day"] == 29 and t[0]["days"] == 36
    # status: still running mid-extension, gap not a miss
    mid = date(2026, 12, 6)
    for d, arm in _sched(db, e["id"])[28:31]:  # 12-03..12-05 answered correctly
        checkin.save_answers(d, [{"item_id": item["id"], "done": 1 if arm == "on" else 0}],
                             "cli", False, db_path=db)
    st = experiments.status(db_path=db, today=mid)[0]
    assert st["status"] == "running" and st["day"] == 32
    assert st["past_evenings"] == 31 and st["adherence"] == 1.0
    # report after the end covers old + new evenings, gap not counted
    _fill(db, _sched(db, e["id"]))
    done = date(2026, 12, 12)
    rep = experiments.report(e["id"], db_path=db, today=done)
    assert rep["experiment"]["status"] == "finished"
    assert rep["evenings"]["on"] + rep["evenings"]["off"] == 36
    assert rep["outcomes"][0]["n_on"] + rep["outcomes"][0]["n_off"] == 36
    st = experiments.status(db_path=db, today=done)[0]
    assert st["day"] == 36 and st["past_evenings"] == 36  # 12-06..12-10 unanswered = misses
    assert st["adherence"] == pytest.approx(31 / 36) and rep["adherence"] == st["adherence"]


def test_start_refused_for_item_with_deleted_supplement(db):
    it = checkin.add_item("supplement", supplement="Magnesium", dose=400, unit="mg", db_path=db)
    conn = sqlite3.connect(db)
    conn.execute("DELETE FROM supplements WHERE id=?", (it["supplement_id"],))
    conn.commit()
    conn.close()
    with pytest.raises(ValueError, match="inactive"):
        experiments.start(it["id"], db_path=db, today=date(2026, 12, 8))
    off = checkin.add_item("behavior", label="Sauna", db_path=db)
    checkin.disable_item(off["id"], db_path=db)
    with pytest.raises(ValueError, match="inactive"):
        experiments.start(off["id"], db_path=db, today=date(2026, 12, 8))
