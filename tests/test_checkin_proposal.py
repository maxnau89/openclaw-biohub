"""Tests for biohub.checkin.propose / confirm and the show/confirm CLI."""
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

TODAY = date(2026, 12, 8)  # Tuesday -> default date is Monday 2026-12-07


@pytest.fixture
def db(tmp_path):
    path = tmp_path / "health.db"
    sqlite3.connect(path).close()
    return path


def _answer(db, item_id, d, done, dose=None):
    """Write one historic answer directly (bypasses the day-level store)."""
    conn = sqlite3.connect(db)
    conn.execute("INSERT OR REPLACE INTO checkin_answers (date,item_id,done,dose) VALUES (?,?,?,?)",
                 (d.isoformat(), item_id, done, dose))
    conn.commit()
    conn.close()


def _item(p, label):
    return next(i for i in p["items"] if i["label"] == label)


def test_empty_db_all_off_unsure(db):
    checkin.add_item("behavior", label="Sauna", db_path=db)
    checkin.add_item("supplement", supplement="Magnesium", dose=400, unit="mg", db_path=db)
    p = checkin.propose(db_path=db, today=TODAY)
    assert p["date"] == "2026-12-07" and p["weekday"] == "Mo"
    assert p["already_answered"] is False and p["tonight"] == []
    for i in p["items"]:
        assert i["done"] == 0 and i["unsure"] is True and i["from_experiment"] is False
    assert _item(p, "Magnesium")["dose"] == 400


def test_no_items_is_fine(db):
    p = checkin.propose(db_path=db, today=TODAY)
    assert p["items"] == []


def test_weekday_majority_beats_recent_days(db):
    it = checkin.add_item("behavior", label="Sauna", db_path=db)
    mon = date(2026, 12, 7)
    for k in (1, 2, 3):  # three previous Mondays ON
        _answer(db, it["id"], mon - timedelta(days=7 * k), 1)
    for k in range(1, 7):  # but the last days (non-Mondays) OFF
        _answer(db, it["id"], mon - timedelta(days=k), 0)
    i = _item(checkin.propose(db_path=db, today=TODAY), "Sauna")
    assert i["done"] == 1 and i["confidence"] == 1.0 and i["unsure"] is False


def test_fallback_to_14_day_majority(db):
    it = checkin.add_item("behavior", label="Sauna", db_path=db)
    mon = date(2026, 12, 7)
    for k in (1, 2, 3):  # only 3 recent days (2 ON, 1 OFF); <3 same weekdays
        _answer(db, it["id"], mon - timedelta(days=k), 1 if k < 3 else 0)
    i = _item(checkin.propose(db_path=db, today=TODAY), "Sauna")
    assert i["done"] == 1 and i["confidence"] == pytest.approx(2 / 3)
    assert i["unsure"] is True  # < 0.7


def test_unsure_at_0_6_and_tie_resolves_off(db):
    it = checkin.add_item("behavior", label="Sauna", db_path=db)
    mon = date(2026, 12, 7)
    for k, v in enumerate([1, 1, 1, 0, 0], start=1):  # 3 of 5 ON
        _answer(db, it["id"], mon - timedelta(days=k), v)
    i = _item(checkin.propose(db_path=db, today=TODAY), "Sauna")
    assert i["done"] == 1 and i["confidence"] == pytest.approx(0.6) and i["unsure"]
    _answer(db, it["id"], mon - timedelta(days=6), 0)  # 3 vs 3 tie
    i = _item(checkin.propose(db_path=db, today=TODAY), "Sauna")
    assert i["done"] == 0 and i["confidence"] == 0.5 and i["unsure"]


def test_supplement_without_majority_uses_last_known(db):
    it = checkin.add_item("supplement", supplement="Kreatin", dose=5, unit="g", db_path=db)
    mon = date(2026, 12, 7)
    _answer(db, it["id"], mon - timedelta(days=20), 0)
    _answer(db, it["id"], mon - timedelta(days=30), 1)
    i = _item(checkin.propose(db_path=db, today=TODAY), "Kreatin")
    assert i["done"] == 0 and i["unsure"]  # last known = the 20-days-ago answer
    _answer(db, it["id"], mon - timedelta(days=19), 1)
    i = _item(checkin.propose(db_path=db, today=TODAY), "Kreatin")
    assert i["done"] == 1 and i["unsure"]


def test_dose_carry_over_from_last_on_else_default(db):
    it = checkin.add_item("supplement", supplement="Magnesium", dose=400, unit="mg", db_path=db)
    mon = date(2026, 12, 7)
    _answer(db, it["id"], mon - timedelta(days=5), 1, 300)
    _answer(db, it["id"], mon - timedelta(days=2), 1, 200)
    _answer(db, it["id"], mon - timedelta(days=1), 0, 999)  # OFF dose ignored
    assert _item(checkin.propose(db_path=db, today=TODAY), "Magnesium")["dose"] == 200


def test_experiment_arm_wins(db, monkeypatch):
    it = checkin.add_item("behavior", label="Sauna", db_path=db)
    mon = date(2026, 12, 7)
    for k in range(1, 8):
        _answer(db, it["id"], mon - timedelta(days=k), 1)
    monkeypatch.setattr(experiments, "arm_for", lambda i, d, c: "off")
    monkeypatch.setattr(experiments, "tonight", lambda d, c: [
        {"experiment_id": 1, "item_id": it["id"], "label": "Sauna", "arm": "off",
         "day": 9, "days": 28}])
    p = checkin.propose(db_path=db, today=TODAY)
    i = _item(p, "Sauna")
    assert i["done"] == 0 and i["confidence"] == 1.0 and i["from_experiment"] is True
    assert p["tonight"][0]["arm"] == "off"


def test_already_answered_and_explicit_date(db):
    it = checkin.add_item("behavior", label="Sauna", db_path=db)
    checkin.save_answers("2026-12-05", [{"item_id": it["id"], "done": 1}], "cli", False, db_path=db)
    p = checkin.propose("2026-12-05", db_path=db, today=TODAY)
    assert p["already_answered"] is True and p["weekday"] == "Sa"
    assert checkin.propose(db_path=db, today=TODAY)["already_answered"] is False
    with pytest.raises(ValueError):
        checkin.propose("12/05", db_path=db, today=TODAY)


def test_miniapp_url_from_env(db, monkeypatch):
    monkeypatch.delenv("BIOHUB_PUBLIC_URL", raising=False)
    assert checkin.propose(db_path=db, today=TODAY)["miniapp_url"] is None
    monkeypatch.setenv("BIOHUB_PUBLIC_URL", "https://x.example/")
    assert checkin.propose(db_path=db, today=TODAY)["miniapp_url"] == \
        "https://x.example/checkin?date=2026-12-07"


def test_confirm_idempotent_and_saves_unedited(db):
    it = checkin.add_item("supplement", supplement="Magnesium", dose=400, unit="mg", db_path=db)
    r1 = checkin.confirm("2026-12-07", db_path=db, today=TODAY)
    r2 = checkin.confirm("2026-12-07", db_path=db, today=TODAY)
    assert r1["status"] == r2["status"] == "saved" and r1["answers"] == r2["answers"]
    got = checkin.get_answers("2026-12-07", db_path=db)
    assert got["edited"] == 0 and got["channel"] == "button"
    assert len(got["answers"]) == 1 and got["answers"][0]["item_id"] == it["id"]


def test_confirm_keeps_edit_unless_forced(db):
    it = checkin.add_item("behavior", label="Sauna", db_path=db)
    checkin.save_answers("2026-12-07", [{"item_id": it["id"], "done": 1}], "miniapp", True, db_path=db)
    r = checkin.confirm("2026-12-07", db_path=db, today=TODAY)
    assert r == {"status": "kept_edit", "date": "2026-12-07"}
    assert checkin.get_answers("2026-12-07", db_path=db)["answers"][0]["done"] == 1
    r = checkin.confirm("2026-12-07", force=True, db_path=db, today=TODAY)
    assert r["status"] == "saved"
    got = checkin.get_answers("2026-12-07", db_path=db)
    assert got["answers"][0]["done"] == 0 and got["edited"] == 0


# ─── CLI ─────────────────────────────────────────────────────────────────────


@pytest.fixture
def cli_db(db, monkeypatch):
    monkeypatch.setattr(checkin.paths, "HEALTH_DB", db)
    monkeypatch.delenv("BIOHUB_PUBLIC_URL", raising=False)
    return db


def test_cli_show_json_and_confirm(cli_db, capsys):
    checkin.add_item("behavior", label="Sauna", db_path=cli_db)
    assert cli_main(["checkin", "show", "--date", "2026-12-07", "--json"]) == 0
    out = json.loads(capsys.readouterr().out)
    assert out["date"] == "2026-12-07" and out["items"][0]["label"] == "Sauna"
    assert cli_main(["checkin", "confirm", "--date", "2026-12-07"]) == 0
    assert json.loads(capsys.readouterr().out)["status"] == "saved"


def test_cli_confirm_bad_channel_rejected(cli_db):
    with pytest.raises(SystemExit):
        cli_main(["checkin", "confirm", "--channel", "carrier-pigeon"])


def test_human_format_matches_spec_sketch(db, monkeypatch):
    mg = checkin.add_item("supplement", supplement="Magnesium", dose=400, unit="mg", db_path=db)
    checkin.add_item("behavior", label="Kein Koffein nach 14 Uhr", db_path=db)
    mon = date(2026, 12, 7)
    for k in range(1, 4):
        _answer(db, mg["id"], mon - timedelta(days=7 * k), 1, 400)
    monkeypatch.setattr(experiments, "tonight", lambda d, c: [
        {"experiment_id": 1, "item_id": mg["id"], "label": "Magnesium", "arm": "off",
         "day": 9, "days": 28}])
    p = checkin.propose(db_path=db, today=TODAY)
    assert checkin.format_proposal(p, today=TODAY) == (
        "Check-in für gestern (Mo)\n"
        "  Magnesium 400 mg ✓ · Kein Koffein nach 14 Uhr ✗ ?\n"
        "  Experiment Magnesium: heute Abend AUS (Tag 9/28)")
    p = checkin.propose("2026-12-03", db_path=db, today=TODAY)
    assert checkin.format_proposal(p, today=TODAY).startswith("Check-in für Do 2026-12-03\n")


# ─── hardening: window boundaries, thresholds, exclusions ────────────────────

MON = date(2026, 12, 7)


def test_weekday_window_boundary_56_in_63_out(db):
    it = checkin.add_item("behavior", label="Sauna", db_path=db)
    for k in (1, 2, 3):  # 3 ON weeks 1-3
        _answer(db, it["id"], MON - timedelta(days=7 * k), 1)
    for k in (9, 10, 11, 12, 13):  # 5 OFF in week 9+
        _answer(db, it["id"], MON - timedelta(days=7 * k), 0)
    i = _item(checkin.propose(db_path=db, today=TODAY), "Sauna")
    assert i["done"] == 1 and i["confidence"] == 1.0
    # 56 days back (week 8) counts as the 3rd answer ...
    it2 = checkin.add_item("behavior", label="Yoga", db_path=db)
    for k in (1, 2, 8):
        _answer(db, it2["id"], MON - timedelta(days=7 * k), 1)
    assert _item(checkin.propose(db_path=db, today=TODAY), "Yoga")["confidence"] == 1.0
    # ... while 63 days back (week 9) does not: only 2 answers -> no history
    it3 = checkin.add_item("behavior", label="Lesen", db_path=db)
    for k in (1, 2, 9):
        _answer(db, it3["id"], MON - timedelta(days=7 * k), 1)
    i = _item(checkin.propose(db_path=db, today=TODAY), "Lesen")
    assert i["done"] == 0 and i["confidence"] == 0.0


def test_recent_window_boundary_14_in_15_out(db):
    a = checkin.add_item("behavior", label="A", db_path=db)
    b = checkin.add_item("behavior", label="B", db_path=db)
    for k in (1, 2, 14):  # day 14 included -> 3 answers, all ON
        _answer(db, a["id"], MON - timedelta(days=k), 1)
    for k in (1, 2, 15):  # day 15 excluded -> 2 answers, no majority
        _answer(db, b["id"], MON - timedelta(days=k), 1)
    p = checkin.propose(db_path=db, today=TODAY)
    assert _item(p, "A")["done"] == 1 and _item(p, "A")["confidence"] == 1.0
    assert _item(p, "B")["done"] == 0 and _item(p, "B")["confidence"] == 0.0


def test_exactly_0_7_is_not_unsure(db):
    it = checkin.add_item("behavior", label="Sauna", db_path=db)
    for k in range(1, 11):  # 7 ON, 3 OFF (only day 7 is a same weekday)
        _answer(db, it["id"], MON - timedelta(days=k), 1 if k <= 7 else 0)
    i = _item(checkin.propose("2026-12-07", db_path=db, today=TODAY), "Sauna")
    assert i["done"] == 1 and i["confidence"] == pytest.approx(0.7)
    assert i["unsure"] is False


def test_answer_on_target_date_excluded(db):
    it = checkin.add_item("behavior", label="Sauna", db_path=db)
    _answer(db, it["id"], MON, 1)
    for k in (1, 2):
        _answer(db, it["id"], MON - timedelta(days=k), 1)
    # 2 prior answers + the target-day one: if counted it would be 3 -> ON
    i = _item(checkin.propose("2026-12-07", db_path=db, today=TODAY, use_stored=False), "Sauna")
    assert i["done"] == 0 and i["confidence"] == 0.0


def test_behavior_with_one_or_two_answers_is_off(db):
    it = checkin.add_item("behavior", label="Sauna", db_path=db)
    _answer(db, it["id"], MON - timedelta(days=1), 1)
    assert _item(checkin.propose(db_path=db, today=TODAY), "Sauna")["done"] == 0
    _answer(db, it["id"], MON - timedelta(days=2), 1)
    i = _item(checkin.propose(db_path=db, today=TODAY), "Sauna")
    assert i["done"] == 0 and i["unsure"]


def test_tonight_receives_today(db, monkeypatch):
    seen = []
    monkeypatch.setattr(experiments, "tonight", lambda d, c: seen.append(d) or [])
    checkin.propose(db_path=db, today=TODAY)
    checkin.propose("2026-12-01", db_path=db, today=TODAY)
    assert seen == ["2026-12-08", "2026-12-08"]


def test_cli_show_human_german_header(cli_db, capsys):
    checkin.add_item("behavior", label="Sauna", db_path=cli_db)
    assert cli_main(["checkin", "show", "--date", "2026-12-03"]) == 0
    out = capsys.readouterr().out
    assert out.startswith("Check-in für Do 2026-12-03\n")
    assert "Sauna ✗ ?" in out


def test_cli_does_not_import_checkin_at_parser_build(monkeypatch):
    import biohub
    # monkeypatch restores both the sys.modules entry and the package
    # attribute afterwards, so later tests keep the same module object.
    monkeypatch.delitem(sys.modules, "biohub.checkin", raising=False)
    monkeypatch.delattr(biohub, "checkin", raising=False)
    from biohub.cli import build_parser
    build_parser()
    assert "biohub.checkin" not in sys.modules


def test_answered_date_returns_stored_answers(db):
    a = checkin.add_item("supplement", supplement="Magnesium", dose=400, unit="mg", db_path=db)
    b = checkin.add_item("behavior", label="Sauna", db_path=db)
    checkin.save_answers("2026-12-05", [{"item_id": a["id"], "done": 1, "dose": 250}],
                         "cli", True, db_path=db)
    p = checkin.propose("2026-12-05", db_path=db, today=TODAY)
    mg, sauna = _item(p, "Magnesium"), _item(p, "Sauna")
    assert (mg["done"], mg["dose"], mg["confidence"], mg["unsure"], mg["from_answer"]) == (1, 250, 1.0, False, True)
    assert sauna["from_answer"] is False  # item without stored answer -> computed
    assert checkin.propose(db_path=db, today=TODAY)["items"][0]["from_answer"] is False


def test_confirm_semantics_unchanged_with_stored_answers(db):
    a = checkin.add_item("supplement", supplement="Magnesium", dose=400, unit="mg", db_path=db)
    checkin.save_answers("2026-12-05", [{"item_id": a["id"], "done": 0, "dose": 100}],
                         "miniapp", True, db_path=db)
    assert checkin.confirm("2026-12-05", db_path=db, today=TODAY)["status"] == "kept_edit"
    # force resets to the pure proposal, not to the stored edit
    r = checkin.confirm("2026-12-05", force=True, db_path=db, today=TODAY)
    assert r["status"] == "saved"
    got = checkin.get_answers("2026-12-05", db_path=db)
    assert got["edited"] in (0, False)
    # idempotent on a non-edited answered day
    before = checkin.get_answers("2026-12-05", db_path=db)["answers"]
    checkin.confirm("2026-12-05", db_path=db, today=TODAY)
    assert checkin.get_answers("2026-12-05", db_path=db)["answers"] == before


# ─── supplement_log rows from other sources ──────────────────────────────────


def _log(db, sid, taken_at, dose=None, source="manual"):
    conn = sqlite3.connect(db)
    conn.execute("INSERT INTO supplement_log (supplement_id, taken_at, dose_mg, source) "
                 "VALUES (?,?,?,?)", (sid, taken_at, dose, source))
    conn.commit()
    conn.close()


def test_non_checkin_log_row_proposes_done_with_its_dose(db):
    it = checkin.add_item("supplement", supplement="Magnesium", dose=400, unit="mg", db_path=db)
    _log(db, it["supplement_id"], "2026-12-07T08:30:00", dose=300)
    i = _item(checkin.propose(db_path=db, today=TODAY), "Magnesium")
    assert i["done"] == 1 and i["dose"] == 300 and i["from_log"] is True
    assert i["unsure"] is False and i["from_experiment"] is False


def test_log_row_without_dose_keeps_proposed_dose_and_checkin_rows_ignored(db):
    it = checkin.add_item("supplement", supplement="Magnesium", dose=400, unit="mg", db_path=db)
    _log(db, it["supplement_id"], "2026-12-06T21:00:00", dose=250, source="checkin")
    i = _item(checkin.propose(db_path=db, today=TODAY), "Magnesium")
    assert i["from_log"] is False and i["done"] == 0  # own checkin rows don't count
    _log(db, it["supplement_id"], "2026-12-07 22:00:00", dose=None, source=None)
    i = _item(checkin.propose(db_path=db, today=TODAY), "Magnesium")
    assert i["done"] == 1 and i["dose"] == 400 and i["from_log"] is True


def test_log_row_on_off_evening_is_unsure_but_arm_wins(db):
    it = checkin.add_item("supplement", supplement="Magnesium", dose=400, unit="mg", db_path=db)
    e = experiments.start(it["id"], days=8, seed=1, start="2026-12-01", allow_past=True,
                          db_path=db, today=TODAY)
    conn = sqlite3.connect(db)
    arms = dict(conn.execute("SELECT date, arm FROM experiment_schedule WHERE experiment_id=?",
                             (e["id"],)))
    conn.close()
    off = next(d for d, a in sorted(arms.items()) if a == "off")
    on = next(d for d, a in sorted(arms.items()) if a == "on")
    _log(db, it["supplement_id"], f"{off}T20:00:00", dose=300)
    _log(db, it["supplement_id"], f"{on}T20:00:00", dose=350)
    i = checkin.propose(off, db_path=db, today=TODAY)["items"][0]
    assert i["done"] == 0 and i["from_experiment"] is True
    assert i["from_log"] is True and i["unsure"] is True
    j = checkin.propose(on, db_path=db, today=TODAY)["items"][0]
    assert j["done"] == 1 and j["dose"] == 350 and j["unsure"] is False


# ─── open dates ──────────────────────────────────────────────────────────────


def _created(db, item_id, day):
    conn = sqlite3.connect(db)
    conn.execute("UPDATE checkin_items SET created_at=? WHERE id=?", (f"{day} 07:00:00", item_id))
    conn.commit()
    conn.close()


def test_open_dates_last_7_days_oldest_first(db):
    it = checkin.add_item("behavior", label="Sauna", db_path=db)
    _created(db, it["id"], "2026-11-01")
    for d in ("2026-12-02", "2026-12-04", "2026-12-07"):
        checkin.save_answers(d, [{"item_id": it["id"], "done": 1}], "cli", False, db_path=db)
    p = checkin.propose(db_path=db, today=TODAY)
    assert p["open_dates"] == ["2026-12-01", "2026-12-03", "2026-12-05", "2026-12-06"]


def test_open_dates_not_before_first_use_and_empty_without_items(db):
    assert checkin.propose(db_path=db, today=TODAY)["open_dates"] == []
    it = checkin.add_item("behavior", label="Sauna", db_path=db)
    _created(db, it["id"], "2026-12-06")
    # 12-07 is the proposal's own (default) date -> not repeated in open_dates
    assert checkin.propose(db_path=db, today=TODAY)["open_dates"] == ["2026-12-06"]
    _answer(db, it["id"], date(2026, 12, 4), 1)  # history older than the item
    assert checkin.propose(db_path=db, today=TODAY)["open_dates"][0] == "2026-12-04"


def test_cli_show_json_has_open_dates(cli_db, capsys):
    checkin.add_item("behavior", label="Sauna", db_path=cli_db)
    assert cli_main(["checkin", "show", "--json"]) == 0
    assert isinstance(json.loads(capsys.readouterr().out)["open_dates"], list)


# ─── deleted supplement ──────────────────────────────────────────────────────


def test_deleted_supplement_sets_null_with_fk_on(db):
    it = checkin.add_item("supplement", supplement="Magnesium", dose=400, unit="mg", db_path=db)
    conn = sqlite3.connect(db)
    conn.execute("PRAGMA foreign_keys=ON")
    conn.execute("DELETE FROM supplements WHERE id=?", (it["supplement_id"],))
    conn.commit()
    assert conn.execute("SELECT supplement_id FROM checkin_items WHERE id=?",
                        (it["id"],)).fetchone()[0] is None
    conn.close()
    assert checkin.propose(db_path=db, today=TODAY)["items"] == []


def test_dangling_supplement_item_is_inactive_and_does_not_crash(db):
    it = checkin.add_item("supplement", supplement="Magnesium", dose=400, unit="mg", db_path=db)
    other = checkin.add_item("behavior", label="Sauna", db_path=db)
    e = experiments.start(it["id"], days=8, seed=1, start="2026-12-07", allow_past=True,
                          db_path=db, today=TODAY)
    conn = sqlite3.connect(db)  # foreign keys off: the id dangles
    conn.execute("DELETE FROM supplements WHERE id=?", (it["supplement_id"],))
    conn.commit()
    conn.close()
    p = checkin.propose(db_path=db, today=TODAY)
    assert [i["label"] for i in p["items"]] == ["Sauna"] and p["tonight"] == []
    checkin.save_answers("2026-12-07", [{"item_id": it["id"], "done": 1, "dose": 400},
                                        {"item_id": other["id"], "done": 1}],
                         "cli", True, db_path=db)
    conn = sqlite3.connect(db)
    assert conn.execute("SELECT COUNT(*) FROM supplement_log").fetchone()[0] == 0
    conn.close()
    st = experiments.status(db_path=db, today=TODAY)[0]
    assert st["id"] == e["id"] and st["item_active"] is False
    experiments.report(e["id"], db_path=db, today=TODAY)


def test_open_dates_exclude_the_proposal_date(db):
    it = checkin.add_item("behavior", label="Sauna", db_path=db)
    _created(db, it["id"], "2026-11-01")
    week = [(TODAY - timedelta(days=k)).isoformat() for k in range(7, 0, -1)]
    assert checkin.propose(db_path=db, today=TODAY)["open_dates"] == week[:-1]
    p = checkin.propose("2026-12-03", db_path=db, today=TODAY)
    assert "2026-12-03" not in p["open_dates"] and "2026-12-07" in p["open_dates"]
