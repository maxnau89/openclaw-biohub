"""Tests for biohub.training: set parsing, catalog matching, legacy sync, volume."""
from __future__ import annotations

import json
import sqlite3
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from biohub import training
from biohub.cli import main as cli_main


@pytest.fixture
def db(tmp_path):
    path = tmp_path / "health.db"
    sqlite3.connect(path).close()
    return path


def _log(db, rows):
    conn = sqlite3.connect(db)
    training.ensure_schema(conn)
    conn.executemany(
        "INSERT INTO training_log (date, exercise, sets, sets_basis, date_approx) "
        "VALUES (?,?,?,?,?)", rows)
    conn.commit()
    conn.close()


# ─── count_sets ──────────────────────────────────────────────────────────────


@pytest.mark.parametrize("rd, scheme, num_sets, expected", [
    ("10,10,10", "3x10", None, (3, "reps")),
    ("10/10,10", "3x10", 3, (3, "reps")),            # "/" separates sets too
    ("1,f/5,5,5", "5x5", 4, (5, "reps")),            # failed set counts
    ("x,x,9", "3x10", 1, (3, "reps")),               # x = done, reps not noted
    ("8,8,8,5+P", "3x10", 4, (4, "reps")),           # suffixes are fine
    ("12,12,12,10S", "4x12", None, (4, "reps")),
    ("12-15,12-15,12-15", None, None, (3, "reps")),  # range copied from the plan
    ("?", None, None, (0, "unknown")),
    ("", "3x15", None, (3, "scheme")),               # legacy rows without reps
    ("planned", "3x8-12", None, (3, "scheme")),
    (None, "1x1 + 3x3", None, (4, "scheme")),
    ("1RM-Test", "5x5", None, (1, "test")),
    ("", "", 3, (3, "num_sets")),
    ("", "topset+backoff", None, (0, "unknown")),
])
def test_count_sets(rd, scheme, num_sets, expected):
    assert training.count_sets(rd, scheme, num_sets) == expected


# ─── catalog + matching ──────────────────────────────────────────────────────


def test_catalog_is_pinned_and_complete():
    cat = training.load_catalog()
    assert cat["release"].startswith("v1.0.")
    assert len(cat["by_slug"]) == 697
    assert len(cat["muscles"]) == 16
    assert cat["muscles_de"]["Biceps"] == "Bizeps"


@pytest.mark.parametrize("name, slug", [
    ("Sumo Deadlift", "sumo-deadlift"),
    ("sumo deadlift", "sumo-deadlift"),
    ("Hanging Leg Raise", "hanging-leg-raise"),
    ("Reverse Pec Deck", "reverse-pec-deck"),
    ("DB Incline Curl", "dumbbell-incline-curl"),     # DB -> dumbbell
])
def test_auto_match(name, slug):
    assert training.match(name) == slug


def test_no_fuzzy_guessing():
    assert training.match("Lat Pullaround") is None
    assert training.match("Bench") is None


def test_search_finds_by_words():
    hits = [h["slug"] for h in training.search("single arm lat pulldown")]
    assert "single-arm-lat-pulldown" in hits


def test_mapping_validates_slug(db):
    with pytest.raises(ValueError):
        training.set_mapping("Bench", "no-such-exercise", db_path=db)


# ─── volume ──────────────────────────────────────────────────────────────────


def test_volume_primary_secondary_and_unmapped(db):
    training.set_mapping("Bench", "barbell-bench-press", db_path=db)
    training.set_mapping("Stretching", None, db_path=db)
    _log(db, [
        ("2026-12-15", "Bench", 3, "reps", 0),            # Tue, week 51
        ("2026-12-15", "Hammer Curls", 3, "reps", 0),     # unmapped (no exact match)
        ("2026-12-16", "Stretching", 2, "reps", 0),       # ignored
        ("2026-12-14", "Bench", 99, "scheme", 1),         # approx date: excluded
        ("2026-12-08", "Sumo Deadlift", 4, "reps", 0),    # week 50, auto-matched
    ])
    v = training.volume(weeks=2, end="2026-12-19", db_path=db)
    assert [w["week"] for w in v["weeks"]] == ["2026-W50", "2026-W51"]
    w50, w51 = v["weeks"]

    bench = training.load_catalog()["by_slug"]["barbell-bench-press"]
    for m in bench["primary"]:
        assert w51["muscles"][m]["direct"] == 3
        assert w51["muscles"][m]["fractional"] == 3
    for m in set(bench["secondary"]) - set(bench["primary"]):
        assert w51["muscles"][m]["direct"] == 0
        assert w51["muscles"][m]["fractional"] == 1.5

    assert w51["sets"] == 6 and w51["unmapped_sets"] == 3 and w51["sessions"] == 2
    assert v["unmapped"] == [{"exercise": "Hammer Curls", "sets": 3}]
    assert v["ignored"] == [{"exercise": "Stretching", "sets": 2}]
    assert v["excluded_approx_rows"] == 1
    assert w50["muscles"]["Adductors"]["direct"] == 4     # sumo: adductors primary
    assert w51["partial"] is True and w50["partial"] is False   # 19.12. is a Saturday


def test_volume_marks_running_week_partial(db):
    _log(db, [])
    v = training.volume(weeks=1, end="2026-12-17", db_path=db)
    assert v["weeks"][0]["partial"] is True


def test_volume_rejects_silly_ranges(db):
    with pytest.raises(ValueError):
        training.volume(weeks=0, db_path=db)


# ─── legacy sync ─────────────────────────────────────────────────────────────


def _legacy(tmp_path, rows):
    p = tmp_path / "healthkit.db"
    c = sqlite3.connect(p)
    c.execute("CREATE TABLE training_exercises (id INTEGER PRIMARY KEY, date TEXT, "
              "exercise TEXT, scheme TEXT, reps_detail TEXT, type TEXT, notes TEXT, "
              "top_weight_kg REAL, num_sets INTEGER)")
    c.executemany("INSERT INTO training_exercises VALUES (?,?,?,?,?,?,?,?,?)", rows)
    c.commit()
    return c


def test_sync_legacy_upserts_flags_and_deletes(tmp_path, db):
    src = _legacy(tmp_path, [
        (1, "2026-12-15", "Bench", "3x3", "1,2,2", "actual", None, 125.0, None),
        (2, "2026-01-01", "Face Pull", "3x15", "", "actual",
         "Legacy Excel-Import (Block 1), exact date unknown", 70.0, None),
        (3, "2026-12-15", "Bench", "3x3", "planned", "plan", None, None, None),
        (4, None, "Template", "3x10", "", "actual", None, None, None),
    ])
    dst = sqlite3.connect(db)
    out = training.sync_legacy(src, dst)
    assert out == {"training_log": 2, "upserted": 2, "removed": 0}
    rows = dst.execute("SELECT source_id, sets, sets_basis, date_approx FROM training_log "
                       "ORDER BY source_id").fetchall()
    assert rows == [("1", 3, "reps", 0), ("2", 3, "scheme", 1)]

    # edit in the source propagates; deleted source rows disappear
    src.execute("UPDATE training_exercises SET reps_detail='1,2,2,2' WHERE id=1")
    src.execute("DELETE FROM training_exercises WHERE id=2")
    out = training.sync_legacy(src, dst)
    assert out["removed"] == 1
    assert dst.execute("SELECT sets FROM training_log").fetchall() == [(4,)]


# ─── CLI ─────────────────────────────────────────────────────────────────────


def test_cli_map_and_volume_json(db, monkeypatch, capsys):
    import paths
    monkeypatch.setattr(paths, "HEALTH_DB", db)
    _log(db, [("2026-12-15", "Lat Pullaround", 3, "reps", 0)])
    assert cli_main(["training", "unmapped"]) == 0
    assert json.loads(capsys.readouterr().out)[0]["exercise"] == "Lat Pullaround"
    assert cli_main(["training", "map", "Lat Pullaround", "single-arm-lat-pulldown"]) == 0
    capsys.readouterr()
    assert cli_main(["training", "volume", "--weeks", "1", "--end", "2026-12-19", "--json"]) == 0
    v = json.loads(capsys.readouterr().out)
    assert v["weeks"][0]["muscles"]["Back"]["direct"] == 3
    assert v["unmapped"] == []
    assert cli_main(["training", "map", "X"]) == 2
