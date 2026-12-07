"""Parser coverage for MVZ cardio/vitamin markers (ApoB, hsCRP, Homocysteine, …)."""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "pipeline"))

from parse_blood_panel import parse_text  # noqa: E402

# Text blob as pdfminer extracts it from an MVZ Düsseldorf report (2026-10).
MVZ_BLOB = (
    "LDL-Cholesterin+142mg/dl  <116+151 30.04.26 atherogener Index LDL/HDL 3.2   <4.0 3.4 30.04.26 "
    "Triglyceride 67mg/dl  <200 104 24.11.25 "
    "Apolipoprotein B 108mg/dl  66-144 113 30.04.26 "
    "CRP=C-reaktives Protein ultrasens. 0.7mg/l       Entsprechend den Empfehlungen der CDC/AHA "
    "Folsäure 16.3µg/l  3.1-17.5     "
    "Zink im Serum (ICP-MS) 80µg/dl  60-120 76 30.04.26Bitte geänderten Normbereich "
    "Homocystein+10.0µmol/l  <10    Werte zwischen 10 und 13 liegen im Graubereich"
)


def _by_name(text):
    return {m["marker_name"]: m for m in parse_text(text)}


def test_cardio_and_vitamin_markers_are_parsed():
    m = _by_name(MVZ_BLOB)
    assert m["ApoB"]["value"] == 108.0 and m["ApoB"]["status"] == "normal"
    assert m["Folate"]["value"] == 16.3 and m["Folate"]["unit"] == "µg/l"
    assert m["Zinc"]["value"] == 80.0 and (m["Zinc"]["ref_low"], m["Zinc"]["ref_high"]) == (60.0, 120.0)
    assert m["Homocysteine"]["value"] == 10.0 and m["Homocysteine"]["status"] == "high"
    assert m["LDL"]["status"] == "high"


def test_hscrp_without_reference_range():
    crp = _by_name(MVZ_BLOB)["CRP (hs)"]
    assert crp["value"] == 0.7 and crp["unit"] == "mg/l"
    assert crp["ref_low"] is None and crp["ref_high"] is None


def test_ref_range_still_required_for_ordinary_markers():
    # A bare number in prose must not become a marker.
    assert "Triglycerides" not in _by_name("Triglyceride 67mg/dl ohne Referenz")
