#!/usr/bin/env python3
"""
Blood Age — the PhenoAge clinical clock computed from parsed blood panels.

PhenoAge (Levine et al. 2018, Aging 10:573) turns nine routine blood tests
plus chronological age into a mortality-risk age:

    xb = -19.907 - 0.0336·albumin[g/L] + 0.0095·creatinine[µmol/L]
         + 0.1953·glucose[mmol/L] + 0.0954·ln(CRP[mg/dL])
         - 0.0120·lymphocytes[%] + 0.0268·MCV[fL] + 0.3306·RDW[%]
         + 0.00188·ALP[U/L] + 0.0554·WBC[10³/µL] + 0.0804·age

    PhenoAge = 141.50225 + ln(-0.00553·ln(1 - M)) / 0.090165,
    M = 1 - exp(-exp(xb)·(exp(120·0.0076927) - 1) / 0.0076927)

The closed form below is algebraically identical but avoids the underflow
of 1 - M for healthy inputs.

How to read it: a PhenoAge 3 years above chronological age means a predicted
death rate like that of someone 3 years older in NHANES III. The model was
fitted on US adults, its predictive power comes largely from age itself, and
it is not a separate measure of how fast the body ages. It is a directional
risk score, not a diagnosis.

Panels are scored one by one. A panel missing any of the nine markers is
reported with the missing names instead of being guessed. Optionally, the
most recent value of each marker within COMBINE_WINDOW_DAYS is pooled into
one "combined" estimate, flagged as such, because single-draw completeness
is rare when labs order different tests at different visits.

Reads health.db (blood_panels, blood_markers) and whoop_raw.db
(user_profile.date_of_birth). Usage:

    python3 blood_age.py            # prints JSON to stdout
    from blood_age import compute_blood_age
"""
from __future__ import annotations

import json
import math
import sqlite3
from datetime import date

from paths import HEALTH_DB, WHOOP_DB

# Pool the latest value of each marker within this many days of the newest
# draw for the "combined" estimate. Short enough that the inputs describe the
# same physiological state, long enough to bridge two lab visits.
COMBINE_WINDOW_DAYS = 90

# PhenoAge inputs: key → (biohub marker_name, coefficient, label).
PHENO_MARKERS = {
    "albumin":     ("Albumin",              -0.0336,  "Albumin (g/L)"),
    "creatinine":  ("Creatinine",            0.0095,  "Creatinine (µmol/L)"),
    "glucose":     ("Glucose",               0.1953,  "Glucose (mmol/L)"),
    "crp":         ("CRP (hs)",              0.0954,  "CRP (mg/dL, log)"),
    "lymphocytes": ("Lymphocytes",          -0.0120,  "Lymphocytes (%)"),
    "mcv":         ("MCV",                   0.0268,  "MCV (fL)"),
    "rdw":         ("RDW",                   0.3306,  "RDW (%)"),
    "alp":         ("Alkaline Phosphatase",  0.00188, "Alkaline phosphatase (U/L)"),
    "wbc":         ("WBC",                   0.0554,  "White blood cells (10³/µL)"),
}
AGE_COEF = 0.0804
INTERCEPT = -19.907
GAMMA = 0.0076927
CRP_FLOOR_MG_DL = 0.01  # ln(0) guard; values below detection are clamped

# Plausibility bounds in PhenoAge units. A converted value outside these is
# almost certainly a unit mix-up, so the panel is flagged instead of scored.
PLAUSIBLE = {
    "albumin": (20, 65), "creatinine": (20, 400), "glucose": (2, 30),
    "crp": (0, 30), "lymphocytes": (1, 90), "mcv": (50, 130), "rdw": (8, 30),
    "alp": (10, 1000), "wbc": (0.5, 50),
}


def _norm_unit(unit: str | None) -> str:
    return (unit or "").strip().lower().replace("μ", "µ").replace(" ", "")


def to_pheno_units(key: str, value: float, unit: str | None) -> float | None:
    """Convert a stored marker value to the unit PhenoAge expects.

    Returns None when the unit is unknown, so an unexpected lab format is
    reported as missing rather than silently mis-scaled.
    """
    u = _norm_unit(unit)
    if key == "albumin":
        return {"g/l": value, "g/dl": value * 10, "mg/dl": value / 100}.get(u)
    if key == "creatinine":
        return {"µmol/l": value, "umol/l": value, "mg/dl": value * 88.42}.get(u)
    if key == "glucose":
        return {"mmol/l": value, "mg/dl": value / 18.016}.get(u)
    if key == "crp":
        return {"mg/dl": value, "mg/l": value / 10}.get(u)
    if key in ("lymphocytes", "rdw"):
        return value if u == "%" else None
    if key == "mcv":
        return value if u in ("fl", "") else None
    if key == "alp":
        return value if u in ("u/l", "iu/l") else None
    if key == "wbc":
        if u in ("/nl", "tsd/µl", "10^3/µl", "g/l", "/µl×10³"):
            return value
        if u == "/µl":
            return value / 1000
        return None
    return None


def phenoage(values: dict[str, float], age: float) -> float:
    """PhenoAge from PhenoAge-unit inputs (all nine keys required)."""
    xb = INTERCEPT + AGE_COEF * age
    for key, (_name, coef, _label) in PHENO_MARKERS.items():
        x = values[key]
        if key == "crp":
            x = math.log(max(x, CRP_FLOOR_MG_DL))
        xb += coef * x
    return 141.50225 + (math.log(0.00553) + xb
                        + math.log(math.expm1(120 * GAMMA) / GAMMA)) / 0.090165


def _age_on(dob: date, day: date) -> float:
    return round((day - dob).days / 365.25, 2)


def _date_of_birth() -> date | None:
    if not WHOOP_DB.exists():
        return None
    try:
        wc = sqlite3.connect(f"file:{WHOOP_DB}?mode=ro", uri=True)
    except sqlite3.Error:
        return None
    try:
        row = wc.execute(
            "SELECT date_of_birth FROM user_profile WHERE date_of_birth IS NOT NULL "
            "ORDER BY user_id LIMIT 1"
        ).fetchone()
    except sqlite3.Error:
        return None
    finally:
        wc.close()
    if not row or not row[0]:
        return None
    try:
        return date.fromisoformat(str(row[0])[:10])
    except ValueError:
        return None


def _score(values: dict[str, float], dob: date | None, day: date) -> dict:
    """Score one set of converted inputs; reports missing/implausible keys."""
    missing = [PHENO_MARKERS[k][2] for k in PHENO_MARKERS if k not in values]
    implausible = [
        PHENO_MARKERS[k][2] for k, v in values.items()
        if not (PLAUSIBLE[k][0] <= v <= PLAUSIBLE[k][1])
    ]
    out: dict = {
        "inputs": {k: round(v, 3) for k, v in values.items()},
        "missing": missing,
        "implausible": implausible,
        "complete": not missing and not implausible,
        "chronological_age": _age_on(dob, day) if dob else None,
        "pheno_age": None,
        "delta_years": None,
    }
    if out["complete"] and dob:
        pa = phenoage(values, out["chronological_age"])
        out["pheno_age"] = round(pa, 1)
        out["delta_years"] = round(pa - out["chronological_age"], 1)
    return out


def _load_panels(hconn: sqlite3.Connection) -> list[dict]:
    names = {v[0]: k for k, v in PHENO_MARKERS.items()}
    panels: dict[int, dict] = {}
    for pid, pdate in hconn.execute(
        "SELECT id, panel_date FROM blood_panels ORDER BY panel_date"
    ):
        panels[pid] = {"panel_date": pdate, "values": {}, "unconvertible": []}
    q = ("SELECT panel_id, marker_name, value, unit FROM blood_markers "
         f"WHERE marker_name IN ({','.join('?' * len(names))})")
    for pid, name, value, unit in hconn.execute(q, list(names)):
        if pid not in panels or value is None:
            continue
        key = names[name]
        conv = to_pheno_units(key, float(value), unit)
        if conv is None:
            panels[pid]["unconvertible"].append(f"{name} [{unit}]")
        else:
            panels[pid]["values"][key] = conv
    return list(panels.values())


def compute_blood_age() -> dict:
    dob = _date_of_birth()
    hconn = sqlite3.connect(f"file:{HEALTH_DB}?mode=ro", uri=True)
    try:
        try:
            panels = _load_panels(hconn)
        except sqlite3.Error:
            panels = []
    finally:
        hconn.close()

    scored = []
    for p in panels:
        day = date.fromisoformat(p["panel_date"][:10])
        s = _score(p["values"], dob, day)
        s["panel_date"] = p["panel_date"]
        s["unconvertible"] = p["unconvertible"]
        scored.append(s)

    combined = None
    if panels:
        newest = date.fromisoformat(panels[-1]["panel_date"][:10])
        pooled: dict[str, float] = {}
        drawn: dict[str, str] = {}
        for p in reversed(panels):  # newest first → first hit is the latest value
            day = date.fromisoformat(p["panel_date"][:10])
            if (newest - day).days > COMBINE_WINDOW_DAYS:
                break
            for k, v in p["values"].items():
                if k not in pooled:
                    pooled[k], drawn[k] = v, p["panel_date"]
        combined = _score(pooled, dob, newest)
        combined["window_days"] = COMBINE_WINDOW_DAYS
        combined["drawn_on"] = drawn

    latest_complete = next((s for s in reversed(scored) if s["pheno_age"] is not None), None)
    return {
        "model": "PhenoAge (Levine et al. 2018)",
        "needs_date_of_birth": dob is None,
        "latest": latest_complete,
        "combined": combined,
        "panels": scored,
        "caveats": [
            "Fitted on US adults (NHANES III). For people under 40 and for "
            "non-US lab methods, read it as a direction, not a number.",
            "Most of the predictive power comes from chronological age. The result "
            "is a mortality-risk score, not a separate measure of how fast you age.",
            "Not a diagnosis. Single values fluctuate; only trends across several "
            "panels are meaningful.",
        ],
    }


if __name__ == "__main__":
    print(json.dumps(compute_blood_age(), indent=2, ensure_ascii=False))
