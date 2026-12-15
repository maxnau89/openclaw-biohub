"""Tests for biohub.experiments.report: ITT effect, Welch interval, verdicts,
adherence, carry-over, outcome source. All synthetic data is seeded."""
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

TODAY = date(2026, 12, 8)
SEED_NULL = 1
START = "2026-11-01"  # 28 evenings 11-01 .. 11-28, all in the past on TODAY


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


def _schedule(db, exp_id):
    conn = sqlite3.connect(db)
    rows = conn.execute("SELECT date, arm FROM experiment_schedule WHERE experiment_id=? "
                        "ORDER BY date", (exp_id,)).fetchall()
    conn.close()
    return rows


def _next(ds):
    return (date.fromisoformat(ds) + timedelta(days=1)).isoformat()


def _insert(db, rows):
    conn = sqlite3.connect(db)
    for r in rows:
        cols = ",".join(r)
        conn.execute(f"INSERT OR REPLACE INTO daily_metrics ({cols}) VALUES "
                     f"({','.join('?' * len(r))})", tuple(r.values()))
    conn.commit()
    conn.close()


def _experiment(db, item, days=28, seed=7, outcomes=None, start=START):
    e = experiments.start(item["id"], days=days, seed=seed, outcomes=outcomes,
                          start=start, db_path=db, today=TODAY, allow_past=True)
    return e, _schedule(db, e["id"])


def _fill(db, sched, fn, source="whoop", seed=0):
    """fn(rng, arm, prev_arm) -> dict of outcome values; written on D+1."""
    rng = random.Random(seed)
    prev = None
    rows = []
    for d, arm in sched:
        vals = fn(rng, arm, prev)
        rows.append({"source": source, "date": _next(d), **vals})
        prev = arm
    _insert(db, rows)


def _answer_all(db, item, sched, wrong=(), skip=()):
    for i, (d, arm) in enumerate(sched):
        if i in skip:
            continue
        done = 1 if arm == "on" else 0
        if i in wrong:
            done = 1 - done
        checkin.save_answers(d, [{"item_id": item["id"], "done": done}], "cli", False,
                             db_path=db)


def _outcome(rep, key):
    return next(o for o in rep["outcomes"] if o["key"] == key)


def _helps(rng, arm, prev):
    on = arm == "on"
    return {"hrv_ms": 60 + (6 if on else 0) + rng.gauss(0, 3),
            "resting_hr": round(55 - (3 if on else 0) + rng.gauss(0, 1)),
            "recovery_score": round(60 + rng.gauss(0, 8))}


# ─── core analysis ───────────────────────────────────────────────────────────


def test_known_effect_detected(db, item):
    e, sched = _experiment(db, item, outcomes=["hrv_ms", "resting_hr"])
    _fill(db, sched, _helps)
    _answer_all(db, item, sched)
    rep = experiments.report(e["id"], db_path=db, today=TODAY)
    assert rep["experiment"]["id"] == e["id"] and rep["source"] == "whoop"
    assert rep["evenings"] == {"on": 14, "off": 14, "with_outcome_on": 14,
                               "with_outcome_off": 14, "missing_outcome": 0}
    hrv = _outcome(rep, "hrv_ms")
    assert hrv["label"] == "HRV" and hrv["unit"] == "ms"
    assert hrv["verdict"] == "likely helps" and hrv["p_good"] >= 0.9
    assert hrv["effect"] == pytest.approx(hrv["mean_on"] - hrv["mean_off"])
    assert 3 < hrv["effect"] < 9
    lo, hi = hrv["ci90"]
    assert 0 < lo < hrv["effect"] < hi
    assert rep["enough_data"] is True and rep["overall_verdict"] == "likely helps"
    assert rep["adherence"] == 1.0 and rep["adherence_warning"] is False
    assert hrv["primary"] is True and _outcome(rep, "resting_hr")["primary"] is False
    assert rep["hint"] is None


def test_lower_resting_hr_is_good_and_higher_is_harm(db, item):
    e, sched = _experiment(db, item, outcomes=["resting_hr"])
    _fill(db, sched, _helps)
    rhr = _outcome(experiments.report(e["id"], db_path=db, today=TODAY), "resting_hr")
    assert rhr["effect"] < 0 and rhr["p_good"] >= 0.9 and rhr["verdict"] == "likely helps"
    assert rhr["label"] == "Ruhepuls" and rhr["unit"] == "bpm"
    assert rhr["lower_is_better"] is True

    db2 = db.parent / "h2.db"
    sqlite3.connect(db2).executescript(checkin._core_ddl("daily_metrics"))
    it2 = checkin.add_item("behavior", label="Koffein", db_path=db2)
    e2, s2 = _experiment(db2, it2, outcomes=["resting_hr"])
    _fill(db2, s2, lambda r, a, p: {"resting_hr": round(55 + (3 if a == "on" else 0)
                                                        + r.gauss(0, 1)), "hrv_ms": 60})
    rhr2 = _outcome(experiments.report(e2["id"], db_path=db2, today=TODAY), "resting_hr")
    assert rhr2["p_good"] <= 0.1 and rhr2["verdict"] == "likely harms"


def test_no_effect_never_helps(db, item):
    # Under a true null the primary's "likely ..." verdicts fire ~5 % each
    # (P(good) >= 0.95 on the t scale = lower 90 % bound >= 0; see
    # test_null_false_helps_rate_primary). The fixed seed is a typical null draw.
    e, sched = _experiment(db, item, outcomes=["hrv_ms"])
    _fill(db, sched, lambda r, a, p: {"hrv_ms": 60 + r.gauss(0, 3)}, seed=SEED_NULL)
    hrv = _outcome(experiments.report(e["id"], db_path=db, today=TODAY), "hrv_ms")
    assert hrv["verdict"] in ("likely no effect", "unclear")
    assert 0.05 < hrv["p_good"] < 0.95


def test_likely_no_effect_with_longer_experiment(db, item):
    # +-0.5 SD band: the 90 % interval fits inside it from roughly 25-60
    # evenings per arm. 120 evenings, zero true effect.
    e, sched = _experiment(db, item, days=120, outcomes=["hrv_ms"], start="2026-08-01")
    _fill(db, sched, lambda r, a, p: {"hrv_ms": 60 + r.gauss(0, 3)}, seed=3)
    hrv = _outcome(experiments.report(e["id"], db_path=db, today=TODAY), "hrv_ms")
    assert hrv["verdict"] == "likely no effect"


def test_verdict_rules_directly():
    v = experiments._verdict
    # primary: 0.95 / 0.05
    assert v(p_good=0.95, ci90=[1, 5], sd_off=3, enough=True) == "likely helps"
    assert v(p_good=0.94, ci90=[0, 5], sd_off=3, enough=True) == "unclear"
    assert v(p_good=0.05, ci90=[-5, -1], sd_off=3, enough=True) == "likely harms"
    assert v(p_good=0.06, ci90=[-5, 0], sd_off=3, enough=True) == "unclear"
    # secondary: 0.99 / 0.01
    assert v(p_good=0.98, ci90=[1, 5], sd_off=3, enough=True, primary=False) == "unclear"
    assert v(p_good=0.99, ci90=[1, 5], sd_off=3, enough=True, primary=False) == "likely helps"
    assert v(p_good=0.02, ci90=[-5, -1], sd_off=3, enough=True, primary=False) == "unclear"
    assert v(p_good=0.01, ci90=[-5, -1], sd_off=3, enough=True, primary=False) == "likely harms"
    # no effect: whole interval within +-0.5 SD (= +-1.5 here)
    assert v(p_good=0.6, ci90=[-1.5, 1.4], sd_off=3, enough=True) == "likely no effect"
    assert v(p_good=0.6, ci90=[-1.6, 0.5], sd_off=3, enough=True) == "unclear"
    assert v(p_good=0.99, ci90=[1, 5], sd_off=3, enough=False) == "too little data"


def test_null_false_helps_rate_primary():
    # 1000 null 28-evening experiments (fixed seeds): the primary's false
    # "likely helps" rate must stay <= 7 % (nominal 5 %).
    arms = experiments._make_schedule(7, 28)
    hits = 0
    for s in range(1000):
        r = random.Random(s)
        on = [60 + r.gauss(0, 3) for a in arms if a == "on"]
        off = [60 + r.gauss(0, 3) for a in arms if a == "off"]
        res = experiments._analyse("hrv_ms", on, off, [], [], primary=True)
        hits += res["verdict"] == "likely helps"
    assert hits / 1000 <= 0.07


@pytest.mark.parametrize("n", [10, 14, 30])
def test_p_good_consistent_with_interval(n):
    # P(good) is on the t scale: "likely helps" (primary) iff the 90 %
    # interval excludes 0 on the good side, never while it includes 0.
    for s in range(400):
        r = random.Random(s)
        on = [60 + 1.5 + r.gauss(0, 3) for _ in range(n)]
        off = [60 + r.gauss(0, 3) for _ in range(n + s % 3)]
        for key in ("hrv_ms", "resting_hr"):
            o = experiments._analyse(key, on, off, [], [], primary=True)
            lo, hi = o["ci90"]
            good_lo = lo if key == "hrv_ms" else -hi
            if o["verdict"] == "likely helps":
                assert good_lo >= 0
            if o["verdict"] == "likely harms":
                assert (hi if key == "hrv_ms" else -lo) <= 0
            if good_lo > 1e-9:
                assert o["verdict"] == "likely helps"


def test_primary_and_no_fallback(db, item):
    # primary deep_sleep has no values at all; hrv (secondary) is strong
    e, sched = _experiment(db, item, outcomes=["deep_sleep_hours", "hrv_ms"])
    _fill(db, sched, _helps)
    rep = experiments.report(e["id"], db_path=db, today=TODAY)
    ds, hrv = _outcome(rep, "deep_sleep_hours"), _outcome(rep, "hrv_ms")
    assert ds["primary"] is True and hrv["primary"] is False
    assert hrv["verdict"] == "likely helps"
    assert rep["overall_verdict"] == "too little data" and rep["enough_data"] is False
    assert rep["hint"] is None


def test_hint_when_primary_unclear(db, item, monkeypatch, capsys):
    e, sched = _experiment(db, item, outcomes=["hrv_ms"])
    # small true effect: neither likely helps nor no effect at 14/arm
    _fill(db, sched, lambda r, a, p: {"hrv_ms": 60 + (1 if a == "on" else 0)
                                      + r.gauss(0, 3)}, seed=SEED_NULL)
    rep = experiments.report(e["id"], db_path=db, today=TODAY)
    assert rep["overall_verdict"] == "unclear"
    assert rep["hint"] == "extend by 28 evenings"
    assert rep["extend_evenings"] == 28
    assert _outcome(rep, "hrv_ms")["lower_is_better"] is False
    monkeypatch.setattr("biohub.checkin.paths.HEALTH_DB", db)
    assert cli_main(["experiment", "report", str(e["id"])]) == 0
    lines = capsys.readouterr().out.strip().splitlines()
    assert f"Tipp: um 28 Abende verlängern — `biohub experiment extend {e['id']}`" in lines
    assert "Gesamt: unklar" in lines
    assert "Chance auf Verbesserung" in next(l for l in lines if l.startswith("HRV"))
    assert lines[-1] == "Keine medizinische Beratung."


def test_too_little_data(db, item):
    e, sched = _experiment(db, item, days=16, outcomes=["hrv_ms"])
    _fill(db, sched, _helps)
    rep = experiments.report(e["id"], db_path=db, today=TODAY)
    assert rep["evenings"]["on"] == 8 and rep["evenings"]["off"] == 8
    assert rep["enough_data"] is False
    assert rep["overall_verdict"] == "too little data"
    assert _outcome(rep, "hrv_ms")["verdict"] == "too little data"


def test_running_experiment_only_counts_past_evenings(db, item):
    e, sched = _experiment(db, item, start="2026-11-28", outcomes=["hrv_ms"])
    # metrics only exist up to yesterday, as on a real running day
    _fill(db, [x for x in sched if _next(x[0]) < TODAY.isoformat()], _helps)
    rep = experiments.report(e["id"], db_path=db, today=TODAY)
    # evenings 11-28 .. 12-06 have an outcome date before today; 12-07's
    # outcome (12-08) is still pending and tonight (12-08) hasn't happened:
    # both left out entirely, not counted as missing.
    assert rep["evenings"]["on"] + rep["evenings"]["off"] == 9
    assert rep["evenings"]["missing_outcome"] == 0
    assert rep["enough_data"] is False


def test_missing_outcome_days_excluded_and_counted(db, item):
    e, sched = _experiment(db, item, outcomes=["hrv_ms", "resting_hr"])
    _fill(db, sched, _helps)
    conn = sqlite3.connect(db)
    gone = [_next(d) for d, _ in sched[:5]]
    conn.executemany("DELETE FROM daily_metrics WHERE date=?", [(g,) for g in gone])
    conn.execute("UPDATE daily_metrics SET hrv_ms=NULL WHERE date=?", (_next(sched[6][0]),))
    conn.commit(); conn.close()
    rep = experiments.report(e["id"], db_path=db, today=TODAY)
    ev = rep["evenings"]
    arms5 = [a for _, a in sched[:5]]
    assert ev["missing_outcome"] == 5
    assert ev["with_outcome_on"] == 14 - arms5.count("on")
    assert ev["with_outcome_off"] == 14 - arms5.count("off")
    hrv, rhr = _outcome(rep, "hrv_ms"), _outcome(rep, "resting_hr")
    assert hrv["n_on"] + hrv["n_off"] == 22
    assert rhr["n_on"] + rhr["n_off"] == 23


def test_itt_ignores_answers(db, item):
    e, sched = _experiment(db, item, outcomes=["hrv_ms"])
    _fill(db, sched, _helps)
    before = _outcome(experiments.report(e["id"], db_path=db, today=TODAY), "hrv_ms")
    _answer_all(db, item, sched, wrong=range(0, 28, 2))
    after = _outcome(experiments.report(e["id"], db_path=db, today=TODAY), "hrv_ms")
    assert before == after


def test_adherence_70_percent_warns(db, item):
    e, sched = _experiment(db, item, days=20, outcomes=["hrv_ms"])
    _answer_all(db, item, sched, wrong={0, 5, 9}, skip={2, 12, 17})  # 14/20 adherent
    rep = experiments.report(e["id"], db_path=db, today=TODAY)
    assert rep["adherence"] == pytest.approx(0.7)
    assert rep["adherence_warning"] is True


def test_carryover_flag(db, item):
    def carry(rng, arm, prev):
        bump = 5 if (arm == "off" and prev == "on") else 0
        return {"hrv_ms": 60 + (6 if arm == "on" else 0) + bump + rng.gauss(0, 0.5)}
    # 80 evenings: OFF-after-OFF only at block boundaries, needs a longer run
    e, sched = _experiment(db, item, days=80, outcomes=["hrv_ms"], start="2026-09-01")
    _fill(db, sched, carry)
    o = _outcome(experiments.report(e["id"], db_path=db, today=TODAY), "hrv_ms")
    assert min(o["carryover_n"]) >= 6
    assert o["carryover"] == "flagged" and o["carryover_flag"] is True

    db2 = db.parent / "h2.db"
    sqlite3.connect(db2).executescript(checkin._core_ddl("daily_metrics"))
    it2 = checkin.add_item("behavior", label="X", db_path=db2)
    e2, s2 = _experiment(db2, it2, days=80, outcomes=["hrv_ms"], start="2026-09-01")
    _fill(db2, s2, lambda r, a, p: {"hrv_ms": 60 + (6 if a == "on" else 0) + r.gauss(0, 0.5)})
    o2 = _outcome(experiments.report(e2["id"], db_path=db2, today=TODAY), "hrv_ms")
    assert o2["carryover"] == "ok" and o2["carryover_flag"] is False


def test_carryover_not_testable_with_small_groups(db, item):
    e, sched = _experiment(db, item, outcomes=["hrv_ms"])  # 28 evenings, seed 7
    _fill(db, sched, _helps)
    o = _outcome(experiments.report(e["id"], db_path=db, today=TODAY), "hrv_ms")
    assert min(o["carryover_n"]) < 6
    assert o["carryover"] == "not_testable" and o["carryover_flag"] is None


def test_source_is_most_core_rows_in_window(db, item):
    e, sched = _experiment(db, item, outcomes=["hrv_ms"])
    _fill(db, sched[:20], _helps, source="whoop")
    _fill(db, sched, lambda r, a, p: {"hrv_ms": 70 + r.gauss(0, 3)}, source="oura")
    # many whoop rows outside the window and sleep-only rows don't count
    _insert(db, [{"source": "whoop", "date": f"2026-10-{d:02d}", "hrv_ms": 50}
                 for d in range(1, 31)])
    _insert(db, [{"source": "garmin", "date": _next(d), "sleep_hours": 7} for d, _ in sched])
    rep = experiments.report(e["id"], db_path=db, today=TODAY)
    assert rep["source"] == "oura"
    assert 65 < _outcome(rep, "hrv_ms")["mean_off"] < 75


def test_no_metrics_at_all(db, item):
    e, _ = _experiment(db, item)
    rep = experiments.report(e["id"], db_path=db, today=TODAY)
    assert rep["source"] is None and rep["enough_data"] is False
    assert rep["evenings"]["missing_outcome"] == 28
    assert rep["overall_verdict"] == "too little data"


def test_default_is_latest_and_unknown_id(db, item):
    e1, s1 = _experiment(db, item, days=8)
    experiments.stop(e1["id"], db_path=db, today=date(2026, 11, 5))
    other = checkin.add_item("behavior", label="Y", db_path=db)
    e2, _ = _experiment(db, other)
    assert experiments.report(db_path=db, today=TODAY)["experiment"]["id"] == e2["id"]
    with pytest.raises(ValueError):
        experiments.report(999, db_path=db, today=TODAY)


def test_no_experiments(db):
    with pytest.raises(ValueError, match="no experiment"):
        experiments.report(db_path=db, today=TODAY)


# ─── stats helpers ───────────────────────────────────────────────────────────


@pytest.mark.parametrize("df,t", [(2, 2.9200), (3, 2.3534), (5, 2.0150), (9, 1.8331),
                                  (10, 1.8125), (20, 1.7247), (30, 1.6973),
                                  (120, 1.6577)])
def test_t95_accuracy(df, t):
    assert experiments._t95(df) == pytest.approx(t, rel=3e-3)


def test_t95_df1_exact():
    assert experiments._t95(1) == pytest.approx(6.3138, rel=1e-4)


# ─── start() outcome validation (parked from Task 3) ────────────────────────


def test_start_rejects_unknown_outcome(db, item):
    with pytest.raises(ValueError, match="foo"):
        experiments.start(item["id"], outcomes=["hrv_ms", "foo"], db_path=db, today=TODAY)
    with pytest.raises(ValueError):
        experiments.start(item["id"], outcomes=["notes"], db_path=db, today=TODAY)


def test_start_validates_without_daily_metrics_table(tmp_path):
    bare = tmp_path / "bare.db"
    sqlite3.connect(bare).close()
    it = checkin.add_item("behavior", label="Z", db_path=bare)
    with pytest.raises(ValueError):
        experiments.start(it["id"], outcomes=["bogus"], db_path=bare, today=TODAY)
    experiments.start(it["id"], outcomes=["spo2"], db_path=bare, today=TODAY)


# ─── CLI ─────────────────────────────────────────────────────────────────────


def test_cli_report_json_and_human(db, item, monkeypatch, capsys):
    monkeypatch.setattr("biohub.checkin.paths.HEALTH_DB", db)
    e, sched = _experiment(db, item, outcomes=["hrv_ms", "resting_hr"])
    _fill(db, sched, _helps)
    assert cli_main(["experiment", "report", str(e["id"]), "--json"]) == 0
    out = json.loads(capsys.readouterr().out)
    assert _outcome(out, "hrv_ms")["verdict"] == "likely helps"
    assert cli_main(["experiment", "report"]) == 0
    lines = capsys.readouterr().out.strip().splitlines()
    hrv_line = next(l for l in lines if l.startswith("HRV"))
    assert " ms (90 %: " in hrv_line and " bis " in hrv_line
    assert "wirkt wahrscheinlich" in hrv_line
    assert hrv_line.startswith("HRV (Haupt-Messwert):")
    assert "Gesamt: wirkt wahrscheinlich" in lines
    assert any(l.startswith("Ruhepuls:") for l in lines)
    assert lines[-1] == "Keine medizinische Beratung."
    assert cli_main(["experiment", "report", "999"]) == 1
