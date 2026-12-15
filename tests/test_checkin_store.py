"""Tests for biohub.checkin: items, answers, supplement_log sync."""
from __future__ import annotations

import json
import sqlite3
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from biohub import checkin
from biohub.cli import main as cli_main


@pytest.fixture
def db(tmp_path):
    """Bare health.db (no tables): ensure_schema must build everything."""
    path = tmp_path / "health.db"
    sqlite3.connect(path).close()
    return path


def _rows(db, sql, *a):
    conn = sqlite3.connect(db)
    conn.row_factory = sqlite3.Row
    try:
        return [dict(r) for r in conn.execute(sql, a)]
    finally:
        conn.close()


def test_supplement_item_creates_and_links_supplement(db):
    it = checkin.add_item("supplement", supplement="Magnesium", dose=400, unit="mg", db_path=db)
    assert it["label"] == "Magnesium" and it["default_dose"] == 400 and it["active"] == 1
    sup = _rows(db, "SELECT * FROM supplements")
    assert len(sup) == 1 and sup[0]["id"] == it["supplement_id"]
    # a new item for the same name (after disabling the first) reuses the supplement row
    checkin.disable_item(it["id"], db_path=db)
    checkin.add_item("supplement", supplement="magnesium", db_path=db)
    assert len(_rows(db, "SELECT * FROM supplements")) == 1


def test_bare_db_gets_canonical_core_schema(db):
    checkin.add_item("behavior", label="Sauna", db_path=db)
    cols = {r["name"] for r in _rows(db, "PRAGMA table_info(supplement_log)")}
    assert {"source", "intake_start", "amazon_order_id"} <= cols


def test_behavior_item_list_and_disable(db):
    a = checkin.add_item("behavior", label="Sauna", db_path=db)
    b = checkin.add_item("behavior", label="Walk", db_path=db)
    assert a["supplement_id"] is None
    assert [i["label"] for i in checkin.list_items(db_path=db)] == ["Sauna", "Walk"]
    checkin.disable_item(a["id"], db_path=db)
    assert [i["id"] for i in checkin.list_items(db_path=db)] == [b["id"]]
    assert len(checkin.list_items(active_only=False, db_path=db)) == 2


def test_save_answers_writes_checkin_and_answers(db):
    s = checkin.add_item("supplement", supplement="D3", dose=2000, unit="IU", db_path=db)
    b = checkin.add_item("behavior", label="Sauna", db_path=db)
    assert checkin.get_answers("2026-12-07", db_path=db) is None
    res = checkin.save_answers(
        "2026-12-07",
        [{"item_id": s["id"], "done": 1, "dose": 2000}, {"item_id": b["id"], "done": 0, "dose": None}],
        channel="button", edited=False, db_path=db,
    )
    assert res["channel"] == "button" and res["edited"] == 0
    assert res["answers"] == [
        {"item_id": s["id"], "done": 1, "dose": 2000.0},
        {"item_id": b["id"], "done": 0, "dose": None},
    ]
    assert checkin.get_answers("2026-12-07", db_path=db) == res


def test_supplement_done_creates_exactly_one_log_row_and_resave_updates(db):
    s = checkin.add_item("supplement", supplement="D3", dose=2000, unit="IU", db_path=db)
    for dose in (2000, 4000):  # re-save with a new dose
        checkin.save_answers("2026-12-07", [{"item_id": s["id"], "done": 1, "dose": dose}],
                             channel="miniapp", edited=True, db_path=db)
    log = _rows(db, "SELECT * FROM supplement_log")
    assert len(log) == 1
    assert log[0]["source"] == "checkin" and log[0]["taken_at"] == "2026-12-07T21:00:00"
    assert log[0]["dose_mg"] == 4000 and log[0]["dose_unit"] == "IU"
    assert log[0]["supplement_id"] == s["supplement_id"]


def test_resave_with_done_zero_removes_log_row(db):
    s = checkin.add_item("supplement", supplement="D3", dose=1, db_path=db)
    checkin.save_answers("2026-12-07", [{"item_id": s["id"], "done": 1, "dose": 1}],
                         channel="cli", edited=False, db_path=db)
    checkin.save_answers("2026-12-07", [{"item_id": s["id"], "done": 0, "dose": None}],
                         channel="cli", edited=True, db_path=db)
    assert _rows(db, "SELECT * FROM supplement_log") == []


def test_other_source_rows_untouched(db):
    s = checkin.add_item("supplement", supplement="D3", dose=1, db_path=db)
    conn = sqlite3.connect(db)
    conn.execute("INSERT INTO supplement_log (supplement_id, taken_at, dose_mg, source) "
                 "VALUES (?, '2026-12-07T08:00:00', 5, 'manual')", (s["supplement_id"],))
    conn.execute("INSERT INTO supplement_log (supplement_id, taken_at, dose_mg, source) "
                 "VALUES (?, '2026-12-07T09:00:00', 6, 'amazon')", (s["supplement_id"],))
    conn.commit(); conn.close()
    for done in (1, 0, 1, 0):
        checkin.save_answers("2026-12-07", [{"item_id": s["id"], "done": done, "dose": 1}],
                             channel="cli", edited=False, db_path=db)
    log = _rows(db, "SELECT source, dose_mg FROM supplement_log ORDER BY source")
    assert log == [{"source": "amazon", "dose_mg": 6.0}, {"source": "manual", "dose_mg": 5.0}]


def test_dropped_answer_on_replace_removes_its_log_row(db):
    s = checkin.add_item("supplement", supplement="D3", dose=1, db_path=db)
    b = checkin.add_item("behavior", label="Sauna", db_path=db)
    checkin.save_answers("2026-12-07", [{"item_id": s["id"], "done": 1, "dose": 1}],
                         channel="cli", edited=False, db_path=db)
    checkin.save_answers("2026-12-07", [{"item_id": b["id"], "done": 1, "dose": None}],
                         channel="cli", edited=True, db_path=db)
    assert _rows(db, "SELECT * FROM supplement_log") == []


def test_ensure_schema_twice_is_noop(db):
    conn = sqlite3.connect(db)
    checkin.ensure_schema(conn)
    before = conn.execute("SELECT name, sql FROM sqlite_master ORDER BY name").fetchall()
    checkin.ensure_schema(conn)
    assert conn.execute("SELECT name, sql FROM sqlite_master ORDER BY name").fetchall() == before
    names = {r[0] for r in before}
    assert {"checkin_items", "checkins", "checkin_answers", "experiments",
            "experiment_schedule", "supplements", "supplement_log"} <= names
    conn.close()


def test_cli_roundtrip(db, monkeypatch, capsys):
    import paths
    monkeypatch.setattr(paths, "HEALTH_DB", db)
    assert cli_main(["checkin", "items", "add", "supplement", "--supplement", "D3",
                     "--dose", "2000", "--unit", "IU"]) == 0
    item = json.loads(capsys.readouterr().out)
    assert cli_main(["checkin", "set", "--date", "2026-12-07", "--item", str(item["id"]),
                     "--done", "1", "--dose", "2000"]) == 0
    out = json.loads(capsys.readouterr().out)
    assert out["channel"] == "cli" and out["answers"][0]["done"] == 1
    assert len(_rows(db, "SELECT * FROM supplement_log WHERE source='checkin'")) == 1
    assert cli_main(["checkin", "items", "list"]) == 0
    assert json.loads(capsys.readouterr().out)[0]["label"] == "D3"
    assert cli_main(["checkin", "items", "disable", str(item["id"])]) == 0
    capsys.readouterr()
    assert cli_main(["checkin", "items", "list"]) == 0
    assert json.loads(capsys.readouterr().out) == []


def test_status_default_and_checks(db):
    checkin.add_item("behavior", label="x", db_path=db)
    conn = sqlite3.connect(db)
    conn.execute("INSERT INTO experiments (name,item_id,outcomes,start_date,days,block_size,seed)"
                 " VALUES ('e',1,'[]','2026-12-08',14,2,1)")
    assert conn.execute("SELECT status FROM experiments").fetchone()[0] == "running"
    with pytest.raises(sqlite3.IntegrityError):
        conn.execute("UPDATE experiments SET status='active'")
    conn.execute("INSERT INTO experiment_schedule VALUES (1,'2026-12-08','on')")
    with pytest.raises(sqlite3.IntegrityError):
        conn.execute("INSERT INTO experiment_schedule VALUES (1,'2026-12-09','maybe')")
    with pytest.raises(sqlite3.IntegrityError):
        conn.execute("INSERT INTO checkins (date, answered_at, channel) VALUES ('d','t','telegram')")
    conn.close()


def test_invalid_channel_raises(db):
    b = checkin.add_item("behavior", label="x", db_path=db)
    with pytest.raises(ValueError, match="channel"):
        checkin.save_answers("2026-12-07", [{"item_id": b["id"], "done": 1}],
                             channel="telegram", edited=False, db_path=db)


def test_duplicate_item_and_bad_date_raise(db):
    b = checkin.add_item("behavior", label="x", db_path=db)
    with pytest.raises(ValueError, match="duplicate"):
        checkin.save_answers("2026-12-07", [{"item_id": b["id"], "done": 1},
                                            {"item_id": b["id"], "done": 0}],
                             channel="cli", edited=False, db_path=db)
    for bad in ("2026-13-01", "07.12.2026", "2026-12-7x", "2026-12-7"):
        with pytest.raises(ValueError, match="YYYY-MM-DD"):
            checkin.save_answers(bad, [], channel="cli", edited=False, db_path=db)
    assert checkin.get_answers("2026-12-07", db_path=db) is None


def test_second_active_item_for_same_supplement_refused(db):
    a = checkin.add_item("supplement", supplement="D3", db_path=db)
    with pytest.raises(ValueError, match="already"):
        checkin.add_item("supplement", supplement="d3", label="D3 b", db_path=db)
    checkin.disable_item(a["id"], db_path=db)
    checkin.add_item("supplement", supplement="D3", db_path=db)  # ok once disabled


def test_cli_set_dose_fallbacks_and_clean_errors(db, monkeypatch, capsys):
    import paths
    monkeypatch.setattr(paths, "HEALTH_DB", db)
    it = checkin.add_item("supplement", supplement="D3", dose=2000, unit="IU", db_path=db)
    iid = str(it["id"])
    assert cli_main(["checkin", "set", "--date", "2026-12-07", "--item", iid, "--done", "1"]) == 0
    assert json.loads(capsys.readouterr().out)["answers"][0]["dose"] == 2000
    assert cli_main(["checkin", "set", "--date", "2026-12-07", "--item", iid,
                     "--done", "1", "--dose", "3000"]) == 0
    capsys.readouterr()
    assert cli_main(["checkin", "set", "--date", "2026-12-07", "--item", iid, "--done", "1"]) == 0
    assert json.loads(capsys.readouterr().out)["answers"][0]["dose"] == 3000
    assert cli_main(["checkin", "set", "--date", "nope", "--item", iid, "--done", "1"]) == 1
    cap = capsys.readouterr()
    assert "YYYY-MM-DD" in cap.err and "Traceback" not in cap.err
    assert cli_main(["checkin", "items", "add", "supplement", "--supplement", "D3"]) == 1
    assert "already" in capsys.readouterr().err


def test_cli_set_none_existing_dose_falls_back_to_default(db, monkeypatch, capsys):
    import paths
    monkeypatch.setattr(paths, "HEALTH_DB", db)
    it = checkin.add_item("supplement", supplement="D3", dose=2000, unit="IU", db_path=db)
    checkin.save_answers("2026-12-07", [{"item_id": it["id"], "done": 0, "dose": None}],
                         channel="cli", edited=False, db_path=db)
    assert cli_main(["checkin", "set", "--date", "2026-12-07", "--item", str(it["id"]),
                     "--done", "1"]) == 0
    assert json.loads(capsys.readouterr().out)["answers"][0]["dose"] == 2000


def test_cli_save_json_stdin(db, monkeypatch, capsys):
    import io
    import paths
    monkeypatch.setattr(paths, "HEALTH_DB", db)
    it = checkin.add_item("supplement", supplement="D3", dose=2000, unit="IU", db_path=db)
    payload = {"answers": [{"item_id": it["id"], "done": 1, "dose": 2500}]}
    monkeypatch.setattr(sys, "stdin", io.StringIO(json.dumps(payload)))
    assert cli_main(["checkin", "save", "--date", "2026-12-07", "--channel", "miniapp",
                     "--json-stdin"]) == 0
    out = json.loads(capsys.readouterr().out)
    assert out["channel"] == "miniapp" and out["answers"][0]["dose"] == 2500
    assert len(_rows(db, "SELECT * FROM supplement_log WHERE source='checkin'")) == 1
    # invalid date -> exit 1, JSON error on stderr
    monkeypatch.setattr(sys, "stdin", io.StringIO(json.dumps(payload)))
    assert cli_main(["checkin", "save", "--date", "nope", "--channel", "miniapp",
                     "--json-stdin"]) == 1
    err = json.loads(capsys.readouterr().err)
    assert "date" in err["error"]
    # malformed stdin -> exit 1
    monkeypatch.setattr(sys, "stdin", io.StringIO("{not json"))
    assert cli_main(["checkin", "save", "--date", "2026-12-07", "--channel", "miniapp",
                     "--json-stdin"]) == 1
    assert "error" in json.loads(capsys.readouterr().err)


@pytest.mark.parametrize("bad", [
    {"item_id": True, "done": 1, "dose": None},
    {"item_id": "1", "done": 1, "dose": None},
    {"item_id": 1, "done": 2, "dose": None},
    {"item_id": 1, "done": "yes", "dose": None},
    {"item_id": 1, "done": 1, "dose": "5"},
    {"item_id": 1, "done": 1, "dose": float("nan")},
    {"item_id": 1, "done": 1, "dose": float("inf")},
    {"item_id": 1, "done": 1, "dose": True},
    {"item_id": 0, "done": 1},
    {"item_id": 2**31 + 1, "done": 1},
    {"item_id": 10**30, "done": 1},
    {"item_id": 1, "done": 1, "dose": 1e6 + 1},
    {"item_id": 1, "done": 1, "dose": -2e6},
    {"item_id": 1, "done": 1, "dose": 10**400},
    {"done": 1},
])
def test_cli_save_rejects_bad_payload(db, monkeypatch, capsys, bad):
    import io
    import paths
    monkeypatch.setattr(paths, "HEALTH_DB", db)
    checkin.add_item("supplement", supplement="D3", dose=2000, unit="IU", db_path=db)
    monkeypatch.setattr(sys, "stdin", io.StringIO(json.dumps({"answers": [bad]})))
    assert cli_main(["checkin", "save", "--date", "2026-12-07", "--channel", "miniapp",
                     "--json-stdin"]) == 1
    assert "error" in json.loads(capsys.readouterr().err)
    assert _rows(db, "SELECT * FROM checkin_answers") == []


def test_cli_save_accepts_bool_done_and_null_dose(db, monkeypatch, capsys):
    import io
    import paths
    monkeypatch.setattr(paths, "HEALTH_DB", db)
    it = checkin.add_item("behavior", label="x", db_path=db)
    monkeypatch.setattr(sys, "stdin", io.StringIO(json.dumps(
        {"answers": [{"item_id": it["id"], "done": True, "dose": None}]})))
    assert cli_main(["checkin", "save", "--date", "2026-12-07", "--channel", "miniapp",
                     "--json-stdin"]) == 0
