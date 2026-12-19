#!/usr/bin/env python3
"""Regenerate biohub/catalog/movekit/catalog.json from a pinned MoveKit release.

MoveKit's open exercise database (CC BY 4.0, https://movekit.com) maps 697
exercises to 16 muscles. biohub vendors a trimmed copy (names, aliases,
primary/secondary muscles, equipment, German names) so training volume works
offline and never depends on a live CDN. Media URLs are deliberately dropped:
the data licence grants no rights to MoveKit videos or posters.

Usage:
    python3 scripts/update_movekit_catalog.py --tag v1.0.20261210

Prints the SHA-256 of both downloaded source files; note them in the commit.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import urllib.request
from pathlib import Path

OUT = Path(__file__).resolve().parent.parent / "biohub" / "catalog" / "movekit" / "catalog.json"
BASE = "https://cdn.jsdelivr.net/gh/movekit-dev/exercise-database@{tag}/data/{path}"


def fetch(tag: str, path: str) -> tuple[dict, str]:
    url = BASE.format(tag=tag, path=path)
    req = urllib.request.Request(url, headers={"User-Agent": "openclaw-biohub-catalog-update"})
    with urllib.request.urlopen(req, timeout=60) as r:
        raw = r.read()
    return json.loads(raw), hashlib.sha256(raw).hexdigest()


def build(exercises: dict, de: dict, tag: str) -> dict:
    de_ex = de.get("exercises", {})
    out = []
    for e in exercises["exercises"]:
        loc = de_ex.get(e["slug"], {})
        out.append({
            "slug": e["slug"],
            "name": e["name"],
            "name_de": loc.get("name"),
            "aliases": sorted(set(e.get("aliases") or []) | set(loc.get("aliases") or [])),
            "primary": e.get("primaryMuscles") or [],
            "secondary": e.get("secondaryMuscles") or [],
            "equipment": e.get("equipment") or [],
        })
    out.sort(key=lambda x: x["slug"])
    return {
        "source": "MoveKit exercise database, https://movekit.com",
        "release": tag,
        "license": "CC BY 4.0 (data only; no rights to MoveKit media)",
        "muscles_de": de.get("muscles", {}),
        "exercises": out,
    }


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--tag", required=True, help="exercise-database release tag")
    args = ap.parse_args()
    exercises, h1 = fetch(args.tag, "exercises.json")
    de, h2 = fetch(args.tag, "i18n/de.json")
    data = build(exercises, de, args.tag)
    OUT.parent.mkdir(parents=True, exist_ok=True)
    OUT.write_text(json.dumps(data, ensure_ascii=False, indent=0, sort_keys=False) + "\n")
    print(f"exercises.json sha256 {h1}")
    print(f"i18n/de.json   sha256 {h2}")
    print(f"wrote {len(data['exercises'])} exercises to {OUT}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
