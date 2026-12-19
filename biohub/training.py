"""Training log + weekly sets per muscle (MoveKit exercise catalog).

Public surface (all take an optional ``db_path`` for tests; default is
paths.HEALTH_DB):
- ensure_schema(conn)
- count_sets(reps_detail, scheme, num_sets) -> (sets, basis)
- load_catalog() / match(name) / search(query)
- set_mapping(exercise, slug) / clear_mapping(exercise) / list_mappings()
- unmapped(weeks)
- volume(weeks, end)
- sync_legacy(src_conn, dst_conn)  (used by scripts/migrate_from_openclaw_workspace.py)

Volume convention: a set counts 1.0 for each *primary* muscle of the
exercise and 0.5 for each *secondary* muscle ("fractional sets"); "direct"
counts primary muscles only. Exercises without a catalog match are never
silently dropped: they are reported as ``unmapped`` with their set count.
"""
from __future__ import annotations

import json
import re
import sqlite3
import sys
from datetime import date as date_cls, timedelta
from functools import lru_cache
from pathlib import Path
from typing import Any

_PIPELINE_DIR = Path(__file__).resolve().parent.parent / "pipeline"
if str(_PIPELINE_DIR) not in sys.path:
    sys.path.insert(0, str(_PIPELINE_DIR))
import paths  # noqa: E402

CATALOG_PATH = Path(__file__).resolve().parent / "catalog" / "movekit" / "catalog.json"
ATTRIBUTION = "Exercise-muscle data: MoveKit (movekit.com), CC BY 4.0"
PRIMARY_WEIGHT = 1.0
SECONDARY_WEIGHT = 0.5

_DDL = """
CREATE TABLE IF NOT EXISTS training_log (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    date TEXT NOT NULL,
    exercise TEXT NOT NULL,
    sets INTEGER NOT NULL,
    sets_basis TEXT NOT NULL,
    reps_detail TEXT,
    top_weight_kg REAL,
    date_approx INTEGER NOT NULL DEFAULT 0,
    source TEXT NOT NULL DEFAULT 'manual',
    source_id TEXT,
    UNIQUE (source, source_id)
);
CREATE INDEX IF NOT EXISTS idx_training_log_date ON training_log(date);
CREATE TABLE IF NOT EXISTS exercise_map (
    exercise TEXT PRIMARY KEY,
    slug TEXT,
    updated_at TEXT NOT NULL DEFAULT (datetime('now'))
);
"""


def ensure_schema(conn: sqlite3.Connection) -> None:
    conn.executescript(_DDL)
    conn.commit()


def _connect(db_path=None) -> sqlite3.Connection:
    path = Path(db_path) if db_path is not None else paths.HEALTH_DB
    if not path.exists():
        raise FileNotFoundError(
            f"No health.db at {path}. "
            "Set OPENCLAW_BIOHUB_HOME or run `fixtures/seed.py` first."
        )
    conn = sqlite3.connect(path)
    conn.row_factory = sqlite3.Row
    ensure_schema(conn)
    return conn


# ─── set counting ────────────────────────────────────────────────────────────

# One logged set: a rep count (or a planned range like "12-15"), "x" (done,
# reps not noted) or "f" (failed), optionally followed by a suffix such as
# "+P" (partials) or "S".
_SET_TOKEN = re.compile(r"^\s*(\d+(-\d+)?|[xf])(\s*\+\s*\w*|\s*[a-z]{1,2})?\s*$", re.I)
_SCHEME_SETS = re.compile(r"(\d+)\s*x", re.I)
_RM_TEST = re.compile(r"^\s*\d+\s*RM", re.I)


def count_sets(reps_detail: str | None, scheme: str | None = None,
               num_sets: int | None = None) -> tuple[int, str]:
    """Number of working sets in one logged exercise, and where it came from.

    Reps notation: sets separated by "," or "/" ("10/10,10" = 3 sets); "x" and
    "f" are sets too. Falls back to the scheme ("3x8-12" = 3, "1x1 + 3x3" = 4),
    then to an explicit set count. Returns (0, "unknown") if nothing parses.
    """
    rd = (reps_detail or "").strip()
    if rd:
        tokens = [t for t in re.split(r"[,/]", rd) if t.strip()]
        if tokens and all(_SET_TOKEN.match(t) for t in tokens):
            return len(tokens), "reps"
        if _RM_TEST.match(rd):
            return 1, "test"
    found = _SCHEME_SETS.findall(scheme or "")
    if found:
        return sum(int(n) for n in found), "scheme"
    if num_sets:
        return int(num_sets), "num_sets"
    return 0, "unknown"


# ─── catalog + matching ──────────────────────────────────────────────────────

_ABBREV = {
    "db": "dumbbell", "bb": "barbell", "rdl": "romanian deadlift",
    "ohp": "overhead press", "dl": "deadlift",
}


def normalize(name: str) -> str:
    s = re.sub(r"[^0-9a-zäöüß]+", " ", name.lower()).strip()
    return " ".join(_ABBREV.get(w, w) for w in s.split())


@lru_cache(maxsize=1)
def load_catalog() -> dict[str, Any]:
    data = json.loads(CATALOG_PATH.read_text())
    by_slug = {e["slug"]: e for e in data["exercises"]}
    index: dict[str, str] = {}
    # Canonical names win over aliases when two exercises share a spelling.
    for e in data["exercises"]:
        for n in e["aliases"] + [e.get("name_de") or ""]:
            if n:
                index.setdefault(normalize(n), e["slug"])
    for e in data["exercises"]:
        index[normalize(e["name"])] = e["slug"]
    muscles = sorted({m for e in data["exercises"] for m in e["primary"] + e["secondary"]})
    return {
        "release": data["release"],
        "by_slug": by_slug,
        "index": index,
        "muscles": muscles,
        "muscles_de": data.get("muscles_de", {}),
    }


def match(name: str) -> str | None:
    """Exact match on normalised catalog name, German name or alias."""
    return load_catalog()["index"].get(normalize(name))


def search(query: str, limit: int = 15) -> list[dict]:
    q = normalize(query).split()
    out = []
    for e in load_catalog()["by_slug"].values():
        hay = normalize(" ".join([e["name"], e.get("name_de") or ""] + e["aliases"]))
        if all(w in hay for w in q):
            out.append(_exercise_view(e))
    out.sort(key=lambda x: (len(x["name"]), x["name"]))
    return out[:limit]


def _exercise_view(e: dict) -> dict:
    return {"slug": e["slug"], "name": e["name"], "name_de": e.get("name_de"),
            "primary": e["primary"], "secondary": e["secondary"],
            "equipment": e["equipment"]}


# ─── mappings ────────────────────────────────────────────────────────────────


def set_mapping(exercise: str, slug: str | None, db_path=None) -> dict:
    """Map a logged exercise name to a catalog slug. slug=None means
    "known, deliberately not counted" (e.g. mobility work)."""
    if slug is not None and slug not in load_catalog()["by_slug"]:
        raise ValueError(f"unknown MoveKit slug: {slug!r} (try `biohub training search`)")
    with _connect(db_path) as conn:
        conn.execute(
            "INSERT INTO exercise_map (exercise, slug, updated_at) VALUES (?,?,datetime('now')) "
            "ON CONFLICT(exercise) DO UPDATE SET slug=excluded.slug, updated_at=excluded.updated_at",
            (exercise, slug),
        )
    return {"exercise": exercise, "slug": slug, "action": "ignored" if slug is None else "mapped"}


def clear_mapping(exercise: str, db_path=None) -> dict:
    with _connect(db_path) as conn:
        n = conn.execute("DELETE FROM exercise_map WHERE exercise=?", (exercise,)).rowcount
    return {"exercise": exercise, "action": "cleared" if n else "not_found"}


def _manual_map(conn: sqlite3.Connection) -> dict[str, str | None]:
    return {r["exercise"]: r["slug"] for r in conn.execute("SELECT exercise, slug FROM exercise_map")}


def _resolve(name: str, manual: dict[str, str | None]) -> tuple[str | None, str]:
    """(slug, how): how is 'manual', 'ignored', 'auto' or 'unmapped'."""
    if name in manual:
        slug = manual[name]
        return (slug, "manual") if slug else (None, "ignored")
    slug = match(name)
    return (slug, "auto") if slug else (None, "unmapped")


def list_mappings(db_path=None) -> list[dict]:
    """Every logged exercise name with its resolution and set count."""
    with _connect(db_path) as conn:
        manual = _manual_map(conn)
        rows = conn.execute(
            "SELECT exercise, SUM(sets) AS sets, MAX(date) AS last_date "
            "FROM training_log GROUP BY exercise ORDER BY last_date DESC"
        ).fetchall()
    out = []
    for r in rows:
        slug, how = _resolve(r["exercise"], manual)
        e = load_catalog()["by_slug"].get(slug) if slug else None
        out.append({"exercise": r["exercise"], "slug": slug, "match": how,
                    "name": e["name"] if e else None, "sets": r["sets"],
                    "last_date": r["last_date"]})
    return out


def unmapped(weeks: int | None = None, end: str | None = None, db_path=None) -> list[dict]:
    rows = list_mappings(db_path)
    if weeks:
        start, _ = _window(weeks, end)
        rows = [r for r in rows if r["last_date"] >= start.isoformat()]
    return [r for r in rows if r["match"] == "unmapped"]


# ─── volume ──────────────────────────────────────────────────────────────────


def _window(weeks: int, end: str | None) -> tuple[date_cls, date_cls]:
    end_d = date_cls.fromisoformat(end) if end else date_cls.today()
    last_monday = end_d - timedelta(days=end_d.weekday())
    start = last_monday - timedelta(weeks=weeks - 1)
    return start, last_monday + timedelta(days=6)


def volume(weeks: int = 8, end: str | None = None, db_path=None) -> dict:
    """Weekly sets per muscle for the `weeks` ISO weeks up to `end` (default today)."""
    if weeks < 1 or weeks > 104:
        raise ValueError("weeks must be between 1 and 104")
    cat = load_catalog()
    start, stop = _window(weeks, end)
    today = date_cls.fromisoformat(end) if end else date_cls.today()

    with _connect(db_path) as conn:
        manual = _manual_map(conn)
        rows = conn.execute(
            "SELECT date, exercise, sets, sets_basis FROM training_log "
            "WHERE date BETWEEN ? AND ? AND date_approx = 0 ORDER BY date",
            (start.isoformat(), stop.isoformat()),
        ).fetchall()
        approx = conn.execute(
            "SELECT COUNT(*) FROM training_log WHERE date BETWEEN ? AND ? AND date_approx = 1",
            (start.isoformat(), stop.isoformat()),
        ).fetchone()[0]

    week_list = []
    by_start: dict[str, dict] = {}
    for i in range(weeks):
        ws = start + timedelta(weeks=i)
        iso = ws.isocalendar()
        w = {
            "week_start": ws.isoformat(),
            "week": f"{iso[0]}-W{iso[1]:02d}",
            "partial": ws + timedelta(days=6) > today,
            "sessions": 0,
            "sets": 0,
            "unmapped_sets": 0,
            "unknown_set_rows": 0,
            "muscles": {m: {"direct": 0.0, "fractional": 0.0} for m in cat["muscles"]},
            "_dates": set(),
        }
        week_list.append(w)
        by_start[w["week_start"]] = w

    used: dict[str, dict] = {}
    unmapped_sets: dict[str, int] = {}
    ignored: dict[str, int] = {}
    for r in rows:
        d = date_cls.fromisoformat(r["date"])
        w = by_start[(d - timedelta(days=d.weekday())).isoformat()]
        w["_dates"].add(r["date"])
        if r["sets_basis"] == "unknown":
            w["unknown_set_rows"] += 1
        slug, how = _resolve(r["exercise"], manual)
        if how == "ignored":
            ignored[r["exercise"]] = ignored.get(r["exercise"], 0) + r["sets"]
            continue
        w["sets"] += r["sets"]
        if slug is None:
            w["unmapped_sets"] += r["sets"]
            unmapped_sets[r["exercise"]] = unmapped_sets.get(r["exercise"], 0) + r["sets"]
            continue
        e = cat["by_slug"][slug]
        for m in e["primary"]:
            w["muscles"][m]["direct"] += r["sets"]
            w["muscles"][m]["fractional"] += r["sets"] * PRIMARY_WEIGHT
        for m in e["secondary"]:
            if m in e["primary"]:
                continue
            w["muscles"][m]["fractional"] += r["sets"] * SECONDARY_WEIGHT
        u = used.setdefault(r["exercise"], {"exercise": r["exercise"], "match": how,
                                            **_exercise_view(e), "sets": 0})
        u["sets"] += r["sets"]

    for w in week_list:
        w["sessions"] = len(w.pop("_dates"))

    return {
        "release": cat["release"],
        "attribution": ATTRIBUTION,
        "weights": {"primary": PRIMARY_WEIGHT, "secondary": SECONDARY_WEIGHT},
        "range": {"start": start.isoformat(), "end": stop.isoformat()},
        "muscles": [{"name": m, "name_de": cat["muscles_de"].get(m, m)} for m in cat["muscles"]],
        "weeks": week_list,
        "exercises": sorted(used.values(), key=lambda x: -x["sets"]),
        "unmapped": [{"exercise": k, "sets": v} for k, v in
                     sorted(unmapped_sets.items(), key=lambda kv: -kv[1])],
        "ignored": [{"exercise": k, "sets": v} for k, v in sorted(ignored.items())],
        "excluded_approx_rows": approx,
    }


def format_volume(v: dict, last: int = 4) -> str:
    weeks = v["weeks"][-last:]
    head = "Muskel".ljust(16) + "".join(w["week"][-3:].rjust(8) for w in weeks)
    lines = [f"Sätze pro Muskel und Woche (primär 1, sekundär 0,5) · {v['release']}", head]
    for m in v["muscles"]:
        vals = [w["muscles"][m["name"]]["fractional"] for w in weeks]
        if not any(vals):
            continue
        lines.append(m["name_de"][:16].ljust(16) + "".join(f"{x:8.1f}" for x in vals))
    lines.append("Einheiten".ljust(16) + "".join(f"{w['sessions']:8d}" for w in weeks))
    if any(w["partial"] for w in weeks):
        lines.append("(letzte Woche läuft noch)")
    if v["unmapped"]:
        lines.append("Ohne Zuordnung (nicht gezählt): " + ", ".join(
            f"{u['exercise']} ({u['sets']})" for u in v["unmapped"]))
    if v["excluded_approx_rows"]:
        lines.append(f"{v['excluded_approx_rows']} Einträge ohne genaues Datum ausgelassen")
    lines.append(ATTRIBUTION)
    return "\n".join(lines)


# ─── legacy import ───────────────────────────────────────────────────────────

LEGACY_SOURCE = "openclaw-workspace"


def sync_legacy(src: sqlite3.Connection, dst: sqlite3.Connection,
                src_schema: str = "main") -> dict:
    """Mirror `training_exercises` (type='actual', dated) from the legacy
    OpenClaw healthkit.db into training_log. Upserts by legacy id and removes
    rows that disappeared from the source, so edits there propagate.
    Rows whose notes say the exact date is unknown (bulk backfills) are kept
    but flagged date_approx=1 and left out of weekly volume."""
    ensure_schema(dst)
    rows = src.execute(
        f"SELECT id, date, exercise, scheme, reps_detail, num_sets, top_weight_kg, notes "
        f"FROM {src_schema}.training_exercises "
        "WHERE type='actual' AND date IS NOT NULL AND date <> ''"
    ).fetchall()
    seen = []
    for rid, d, ex, scheme, rd, ns, top, notes in rows:
        sets, basis = count_sets(rd, scheme, ns)
        approx = 1 if notes and "exact date unknown" in notes.lower() else 0
        dst.execute(
            "INSERT INTO training_log (date, exercise, sets, sets_basis, reps_detail, "
            "top_weight_kg, date_approx, source, source_id) VALUES (?,?,?,?,?,?,?,?,?) "
            "ON CONFLICT(source, source_id) DO UPDATE SET date=excluded.date, "
            "exercise=excluded.exercise, sets=excluded.sets, sets_basis=excluded.sets_basis, "
            "reps_detail=excluded.reps_detail, top_weight_kg=excluded.top_weight_kg, "
            "date_approx=excluded.date_approx",
            (d, ex.strip(), sets, basis, rd, top, approx, LEGACY_SOURCE, str(rid)),
        )
        seen.append(str(rid))
    dst.execute("CREATE TEMP TABLE IF NOT EXISTS _seen (id TEXT PRIMARY KEY)")
    dst.execute("DELETE FROM _seen")
    dst.executemany("INSERT OR IGNORE INTO _seen VALUES (?)", [(s,) for s in seen])
    removed = dst.execute(
        "DELETE FROM training_log WHERE source=? AND source_id NOT IN (SELECT id FROM _seen)",
        (LEGACY_SOURCE,),
    ).rowcount
    dst.commit()
    total = dst.execute("SELECT COUNT(*) FROM training_log").fetchone()[0]
    return {"training_log": total, "upserted": len(seen), "removed": removed}
