"""Tests for the PhenoAge blood clock and the RDW parser labels.

The reference ages were computed with the published Levine et al. (2018)
formula in its original form; the closed form in blood_age.py must match
them to 1e-6 years.
"""
from __future__ import annotations

import importlib
import sqlite3
import sys
from pathlib import Path

import pytest

REPO_ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(REPO_ROOT / "pipeline"))

from blood_age import phenoage, to_pheno_units  # noqa: E402
from parse_blood_panel import parse_text  # noqa: E402

HEALTHY_37 = dict(albumin=44.4, creatinine=100.8, glucose=5.83, crp=0.07,
                  lymphocytes=33.9, mcv=85, rdw=12.9, alp=85, wbc=5.52)
OLDER_68 = dict(albumin=38, creatinine=120, glucose=7.5, crp=1.2,
                lymphocytes=20, mcv=95, rdw=15.5, alp=110, wbc=9.1)


def test_phenoage_matches_published_formula():
    assert abs(phenoage(HEALTHY_37, 37) - 31.778495) < 1e-6
    assert abs(phenoage(OLDER_68, 68) - 87.529284) < 1e-6


def test_crp_below_detection_is_clamped_not_crashing():
    assert phenoage({**HEALTHY_37, "crp": 0.0}, 37) == phenoage({**HEALTHY_37, "crp": 0.01}, 37)


def test_unit_conversion_from_german_lab_units():
    assert to_pheno_units("albumin", 4440, "mg/dl") == 44.4
    assert abs(to_pheno_units("albumin", 4.44, "g/dl") - 44.4) < 1e-9
    assert abs(to_pheno_units("creatinine", 1.14, "mg/dl") - 100.80) < 0.01
    assert abs(to_pheno_units("glucose", 105, "mg/dl") - 5.83) < 0.01
    assert to_pheno_units("crp", 0.7, "mg/l") == pytest.approx(0.07)
    assert to_pheno_units("wbc", 5520, "/µl") == pytest.approx(5.52)
    assert to_pheno_units("wbc", 5.52, "/nl") == 5.52
    assert to_pheno_units("glucose", 5.8, "furlongs") is None


def test_rdw_labels_are_parsed():
    blob = ("MCHC 35.9g/dl  32.0-36.0 34.9 15.06.26 RDW-CV 12.9%  11.5-14.5 "
            "Thrombozyten 208/nl  140-360 263 15.06.26")
    m = {x["marker_name"]: x for x in parse_text(blob)}
    assert m["RDW"]["value"] == 12.9 and m["RDW"]["unit"] == "%"
    assert m["MCHC"]["value"] == 35.9 and m["Platelets"]["value"] == 208.0
    ery = parse_text("Erythrozytenverteilungsbreite 13.4%  11.6-14.4 Erythrozyten 5.5/pl  4.5-5.9")
    names = {x["marker_name"]: x["value"] for x in ery}
    assert names["RDW"] == 13.4 and names["RBC"] == 5.5


def _make_dbs(tmp_path: Path, panels: list[tuple[str, dict]]) -> None:
    h = sqlite3.connect(tmp_path / "health.db")
    h.executescript(
        "CREATE TABLE blood_panels (id INTEGER PRIMARY KEY, panel_date TEXT);"
        "CREATE TABLE blood_markers (id INTEGER PRIMARY KEY, panel_id INTEGER, "
        "marker_name TEXT, value REAL, unit TEXT);"
    )
    for i, (d, markers) in enumerate(panels, 1):
        h.execute("INSERT INTO blood_panels VALUES (?, ?)", (i, d))
        for name, (v, u) in markers.items():
            h.execute("INSERT INTO blood_markers (panel_id, marker_name, value, unit) "
                      "VALUES (?, ?, ?, ?)", (i, name, v, u))
    h.commit()
    h.close()
    w = sqlite3.connect(tmp_path / "whoop_raw.db")
    w.execute("CREATE TABLE user_profile (user_id INTEGER, date_of_birth TEXT)")
    w.execute("INSERT INTO user_profile VALUES (1, '1989-06-01')")
    w.commit()
    w.close()


def _load(monkeypatch, tmp_path):
    monkeypatch.setenv("HEALTH_DB_PATH", str(tmp_path / "health.db"))
    monkeypatch.setenv("WHOOP_DB_PATH", str(tmp_path / "whoop_raw.db"))
    import paths
    import blood_age
    importlib.reload(paths)
    return importlib.reload(blood_age)


FULL = {
    "Albumin": (4440, "mg/dl"), "Creatinine": (1.14, "mg/dl"), "Glucose": (105, "mg/dl"),
    "CRP (hs)": (0.7, "mg/l"), "Lymphocytes": (33.9, "%"), "MCV": (85.0, "fl"),
    "RDW": (12.9, "%"), "Alkaline Phosphatase": (85, "U/l"), "WBC": (5520, "/µl"),
}


def test_complete_panel_is_scored(monkeypatch, tmp_path):
    _make_dbs(tmp_path, [("2026-10-08", FULL)])
    out = _load(monkeypatch, tmp_path).compute_blood_age()
    assert out["latest"]["complete"] and out["latest"]["pheno_age"] is not None
    assert out["latest"]["chronological_age"] == 37.35


def test_incomplete_panel_reports_missing_instead_of_guessing(monkeypatch, tmp_path):
    partial = {k: v for k, v in FULL.items() if k != "RDW"}
    _make_dbs(tmp_path, [("2026-10-08", partial)])
    out = _load(monkeypatch, tmp_path).compute_blood_age()
    assert out["latest"] is None
    assert out["panels"][0]["missing"] == ["RDW (%)"]
    assert out["panels"][0]["pheno_age"] is None


def test_combined_pools_only_within_window(monkeypatch, tmp_path):
    first = {k: v for k, v in FULL.items() if k != "RDW"}
    _make_dbs(tmp_path, [
        ("2026-01-01", {"RDW": (13.0, "%")}),   # 280 days earlier: outside window
        ("2026-09-20", first),
        ("2026-10-08", {"RDW": (12.9, "%")}),
    ])
    out = _load(monkeypatch, tmp_path).compute_blood_age()
    comb = out["combined"]
    assert comb["complete"] and comb["drawn_on"]["rdw"] == "2026-10-08"
    assert comb["drawn_on"]["albumin"] == "2026-09-20"
    assert out["latest"] is None  # no single draw is complete
