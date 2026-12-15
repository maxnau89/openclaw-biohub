"""Daily check-in store: items, answers, supplement_log sync.

Public surface (all take an optional ``db_path`` for tests; default is
paths.HEALTH_DB, same as body_comp):
- ensure_schema(conn)
- add_item / list_items / disable_item
- save_answers / get_answers

A supplement answer with done=1 maintains exactly one supplement_log row with
source='checkin' per (supplement, date). Rows of other sources are never
touched.
"""
from __future__ import annotations

import math
import os
import re
import sqlite3
import sys
from datetime import date as date_cls, datetime, timedelta
from pathlib import Path
from typing import Any

_PIPELINE_DIR = Path(__file__).resolve().parent.parent / "pipeline"
if str(_PIPELINE_DIR) not in sys.path:
    sys.path.insert(0, str(_PIPELINE_DIR))
import paths  # noqa: E402

from biohub.checkin_channels import CHANNELS  # noqa: E402

_SCHEMA_SQL = Path(__file__).resolve().parent.parent / "db" / "schema.sql"

_CHECKIN_DDL = """
CREATE TABLE IF NOT EXISTS checkin_items (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    kind TEXT NOT NULL CHECK (kind IN ('supplement', 'behavior')),
    label TEXT NOT NULL,
    supplement_id INTEGER REFERENCES supplements(id) ON DELETE SET NULL,
    default_dose REAL,
    unit TEXT,
    active INTEGER NOT NULL DEFAULT 1,
    sort INTEGER NOT NULL DEFAULT 0,
    created_at TEXT NOT NULL DEFAULT (datetime('now'))
);
CREATE TABLE IF NOT EXISTS checkins (
    date TEXT PRIMARY KEY,
    answered_at TEXT NOT NULL,
    channel TEXT CHECK (channel IN ('button', 'miniapp', 'dashboard', 'cli')),
    edited INTEGER NOT NULL DEFAULT 0
);
CREATE TABLE IF NOT EXISTS checkin_answers (
    date TEXT NOT NULL,
    item_id INTEGER NOT NULL,
    done INTEGER NOT NULL,
    dose REAL,
    PRIMARY KEY (date, item_id)
);
CREATE TABLE IF NOT EXISTS experiments (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    name TEXT NOT NULL,
    item_id INTEGER NOT NULL,
    outcomes TEXT NOT NULL,
    start_date TEXT NOT NULL,
    days INTEGER NOT NULL,
    block_size INTEGER NOT NULL,
    seed INTEGER NOT NULL,
    status TEXT NOT NULL DEFAULT 'running'
        CHECK (status IN ('running', 'finished', 'stopped')),
    created_at TEXT NOT NULL DEFAULT (datetime('now'))
);
CREATE TABLE IF NOT EXISTS experiment_schedule (
    experiment_id INTEGER NOT NULL,
    date TEXT NOT NULL,
    arm TEXT NOT NULL CHECK (arm IN ('on', 'off')),
    PRIMARY KEY (experiment_id, date)
);
CREATE TABLE IF NOT EXISTS experiment_extensions (
    experiment_id INTEGER NOT NULL,
    first_date TEXT NOT NULL,
    days INTEGER NOT NULL,
    seed INTEGER NOT NULL,
    created_at TEXT NOT NULL DEFAULT (datetime('now')),
    PRIMARY KEY (experiment_id, first_date)
);
"""

# A check-in item is "live" when it is active and, for a supplement item, its
# supplement still exists. checkin_items.supplement_id is ON DELETE SET NULL
# (fresh tables), but SQLite only enforces that with PRAGMA foreign_keys=ON
# and older tables lack it, so a dangling id is treated the same as NULL: the
# item behaves like an inactive item without supplement_log sync. Unqualified
# column names: use it where checkin_items is the only table with
# active/kind/supplement_id.
ITEM_LIVE_SQL = ("active=1 AND (kind<>'supplement' OR supplement_id IN "
                 "(SELECT sx.id FROM supplements sx))")


def _core_ddl(table: str) -> str:
    """Pull a CREATE TABLE (+ its indexes) for a core table from db/schema.sql
    so a bare test DB gets the canonical definition, not a lookalike."""
    text = _SCHEMA_SQL.read_text()
    m = re.search(rf"CREATE TABLE {table} \(.*?\n\);", text, re.S)
    if not m:
        raise RuntimeError(f"{table} DDL not found in {_SCHEMA_SQL}")
    parts = [m.group(0)]
    parts += re.findall(rf"CREATE INDEX \w+ ON {table}\([^)]*\);", text)
    return "\n".join(parts)


def _has_table(conn: sqlite3.Connection, name: str) -> bool:
    return conn.execute(
        "SELECT 1 FROM sqlite_master WHERE type='table' AND name=?", (name,)
    ).fetchone() is not None


def ensure_schema(conn: sqlite3.Connection) -> None:
    for t in ("supplements", "supplement_log"):
        if not _has_table(conn, t):
            conn.executescript(_core_ddl(t))
    conn.executescript(_CHECKIN_DDL)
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


# ─── items ───────────────────────────────────────────────────────────────────


def add_item(kind: str, label: str | None = None, supplement: str | None = None,
             dose: float | None = None, unit: str | None = None,
             db_path=None) -> dict[str, Any]:
    if kind not in ("supplement", "behavior"):
        raise ValueError(f"kind must be 'supplement' or 'behavior', got {kind!r}")
    if kind == "supplement" and not supplement:
        raise ValueError("supplement items need a supplement name")
    if kind == "behavior" and not label:
        raise ValueError("behavior items need a label")
    conn = _connect(db_path)
    try:
        supplement_id = None
        if kind == "supplement":
            row = conn.execute(
                "SELECT id FROM supplements WHERE lower(name)=lower(?) ORDER BY id LIMIT 1",
                (supplement,),
            ).fetchone()
            if row:
                supplement_id = row["id"]
            else:
                supplement_id = conn.execute(
                    "INSERT INTO supplements (name, dose_mg, dose_unit) VALUES (?,?,?)",
                    (supplement, dose, unit or "mg"),
                ).lastrowid
            clash = conn.execute(
                "SELECT id FROM checkin_items WHERE supplement_id=? AND active=1",
                (supplement_id,),
            ).fetchone()
            if clash:
                raise ValueError(
                    f"supplement {supplement!r} already has active check-in item {clash['id']}"
                )
            label = label or supplement
        nxt = conn.execute("SELECT COALESCE(MAX(sort), 0) + 1 FROM checkin_items").fetchone()[0]
        item_id = conn.execute(
            "INSERT INTO checkin_items (kind, label, supplement_id, default_dose, unit, sort) "
            "VALUES (?,?,?,?,?,?)",
            (kind, label, supplement_id, dose, unit, nxt),
        ).lastrowid
        conn.commit()
        return dict(conn.execute("SELECT * FROM checkin_items WHERE id=?", (item_id,)).fetchone())
    finally:
        conn.close()


def list_items(active_only: bool = True, db_path=None) -> list[dict[str, Any]]:
    conn = _connect(db_path)
    try:
        q = "SELECT * FROM checkin_items"
        if active_only:
            q += " WHERE active=1"
        return [dict(r) for r in conn.execute(q + " ORDER BY sort, id")]
    finally:
        conn.close()


def disable_item(item_id: int, db_path=None) -> None:
    conn = _connect(db_path)
    try:
        cur = conn.execute("UPDATE checkin_items SET active=0 WHERE id=?", (item_id,))
        if cur.rowcount == 0:
            raise ValueError(f"no check-in item with id {item_id}")
        conn.commit()
    finally:
        conn.close()


# ─── answers ─────────────────────────────────────────────────────────────────


def _supplement_exists(conn: sqlite3.Connection, sid: int | None) -> bool:
    return sid is not None and conn.execute(
        "SELECT 1 FROM supplements WHERE id=?", (sid,)).fetchone() is not None


def _sync_supplement(conn: sqlite3.Connection, date: str, item: sqlite3.Row,
                     done: int, dose: float | None) -> None:
    """Maintain the single source='checkin' supplement_log row for this day.
    No-op when the item's supplement is gone (NULL or dangling id)."""
    sid = item["supplement_id"]
    if not _supplement_exists(conn, sid):
        return
    day_like = f"{date}T%"
    conn.execute(
        "DELETE FROM supplement_log WHERE supplement_id=? AND source='checkin' "
        "AND taken_at LIKE ?",
        (sid, day_like),
    )
    if done:
        conn.execute(
            "INSERT INTO supplement_log (supplement_id, taken_at, dose_mg, dose_unit, source) "
            "VALUES (?,?,?,?,'checkin')",
            (sid, f"{date}T21:00:00", dose, item["unit"] or "mg"),
        )


def validate_answers(answers: Any) -> list[dict]:
    """Strict shape check for externally supplied answers (dashboard/Mini App)."""
    if not isinstance(answers, list):
        raise ValueError("answers must be a list")
    for a in answers:
        if not isinstance(a, dict):
            raise ValueError("each answer must be an object")
        iid = a.get("item_id")
        if not isinstance(iid, int) or isinstance(iid, bool):
            raise ValueError(f"item_id must be an integer, got {iid!r}")
        if not 1 <= iid <= 2**31:
            raise ValueError(f"item_id out of range (1..2**31), got {iid!r}")
        done = a.get("done")
        if not (isinstance(done, bool) or (isinstance(done, int) and done in (0, 1))):
            raise ValueError(f"done must be 0/1 or a boolean, got {done!r}")
        dose = a.get("dose")
        if dose is not None and (isinstance(dose, bool) or not isinstance(dose, (int, float))
                                 or not math.isfinite(dose)):
            raise ValueError(f"dose must be null or a finite number, got {dose!r}")
        if dose is not None and abs(dose) > 1e6:
            raise ValueError(f"dose out of range (|dose| <= 1e6), got {dose!r}")
    return answers


def save_answers(date: str, answers: list[dict], channel: str, edited: bool,
                 db_path=None) -> dict[str, Any]:
    try:
        if datetime.strptime(date, "%Y-%m-%d").strftime("%Y-%m-%d") != date:
            raise ValueError
    except (ValueError, TypeError):
        raise ValueError(f"date must be YYYY-MM-DD, got {date!r}") from None
    if channel not in CHANNELS:
        raise ValueError(f"channel must be one of {CHANNELS}, got {channel!r}")
    ids = [a["item_id"] for a in answers]
    if len(ids) != len(set(ids)):
        raise ValueError("duplicate item_id in answers")
    conn = _connect(db_path)
    try:
        with conn:
            old = [r["item_id"] for r in conn.execute(
                "SELECT item_id FROM checkin_answers WHERE date=?", (date,))]
            conn.execute("DELETE FROM checkin_answers WHERE date=?", (date,))
            new_ids = set()
            for a in answers:
                item = conn.execute(
                    "SELECT * FROM checkin_items WHERE id=?", (a["item_id"],)
                ).fetchone()
                if item is None:
                    raise ValueError(f"unknown check-in item {a['item_id']}")
                done = 1 if a.get("done") else 0
                dose = a.get("dose")
                conn.execute(
                    "INSERT INTO checkin_answers (date, item_id, done, dose) VALUES (?,?,?,?)",
                    (date, item["id"], done, dose),
                )
                new_ids.add(item["id"])
                if item["kind"] == "supplement" and item["supplement_id"] is not None:
                    _sync_supplement(conn, date, item, done, dose)
            # answers dropped by a replace: remove their synced log rows too
            for iid in set(old) - new_ids:
                item = conn.execute("SELECT * FROM checkin_items WHERE id=?", (iid,)).fetchone()
                if item and item["kind"] == "supplement" and item["supplement_id"] is not None:
                    _sync_supplement(conn, date, item, 0, None)
            conn.execute(
                "INSERT OR REPLACE INTO checkins (date, answered_at, channel, edited) "
                "VALUES (?,?,?,?)",
                (date, datetime.now().isoformat(timespec="seconds"), channel, 1 if edited else 0),
            )
        return get_answers(date, db_path=db_path)  # type: ignore[return-value]
    finally:
        conn.close()


def get_answers(date: str, db_path=None) -> dict[str, Any] | None:
    conn = _connect(db_path)
    try:
        c = conn.execute("SELECT * FROM checkins WHERE date=?", (date,)).fetchone()
        if c is None:
            return None
        rows = conn.execute(
            "SELECT item_id, done, dose FROM checkin_answers WHERE date=? ORDER BY item_id",
            (date,),
        ).fetchall()
        return {**dict(c), "answers": [dict(r) for r in rows]}
    finally:
        conn.close()


# ─── pre-filled proposal ─────────────────────────────────────────────────────

_WEEKDAYS = ("Mo", "Di", "Mi", "Do", "Fr", "Sa", "So")
_MIN_ANSWERS = 3
_UNSURE_BELOW = 0.7


def _majority(values: list[int]) -> tuple[int, float]:
    """(done, share of the majority). A tie resolves to done=0 (builder call:
    when history is split, the conservative proposal is "not done"); the share
    is then 0.5, which is flagged unsure."""
    ones = sum(values)
    zeros = len(values) - ones
    done = 1 if ones > zeros else 0
    return done, max(ones, zeros) / len(values)


def _propose_item(conn: sqlite3.Connection, item: sqlite3.Row, d: date_cls) -> dict[str, Any]:
    from biohub import experiments

    iid = item["id"]
    ds = d.isoformat()
    answers = {r["date"]: r for r in conn.execute(
        "SELECT date, done, dose FROM checkin_answers WHERE item_id=? AND date<?",
        (iid, ds))}

    def vals(offsets) -> list[int]:
        out = []
        for k in offsets:
            a = answers.get((d - timedelta(days=k)).isoformat())
            if a is not None:
                out.append(a["done"])
        return out

    # most recent done=1 answer's dose, else the item default
    dose = item["default_dose"]
    for dt in sorted(answers, reverse=True):
        if answers[dt]["done"] and answers[dt]["dose"] is not None:
            dose = answers[dt]["dose"]
            break

    # Taken per a non-checkin supplement_log row (manual log, import, ...)
    log = None
    if item["kind"] == "supplement" and item["supplement_id"] is not None:
        log = conn.execute(
            "SELECT dose_mg FROM supplement_log WHERE supplement_id=? "
            "AND COALESCE(source, '') <> 'checkin' AND substr(taken_at, 1, 10)=? "
            "ORDER BY (dose_mg IS NULL), id DESC LIMIT 1",
            (item["supplement_id"], ds)).fetchone()

    arm = experiments.arm_for(iid, ds, conn)
    conflict = False
    if arm is not None:
        # the experiment arm wins; a log row saying "taken" on an OFF evening
        # is a visible contradiction (unsure) rather than a silent override
        done, confidence, from_exp = (1 if arm == "on" else 0), 1.0, True
        conflict = log is not None and arm == "off"
    elif log is not None:
        done, confidence, from_exp = 1, 1.0, False
    else:
        from_exp = False
        weekday = vals(range(7, 7 * 8 + 1, 7))
        recent = vals(range(1, 15))
        if len(weekday) >= _MIN_ANSWERS:
            done, confidence = _majority(weekday)
        elif len(recent) >= _MIN_ANSWERS:
            done, confidence = _majority(recent)
        else:
            confidence = 0.0  # no usable history -> always unsure
            done = 0
            if item["kind"] == "supplement" and answers:
                done = answers[max(answers)]["done"]  # last known answer
    if log is not None and done and log["dose_mg"] is not None:
        dose = log["dose_mg"]
    return {
        "item_id": iid, "kind": item["kind"], "label": item["label"],
        "done": done, "dose": dose, "unit": item["unit"],
        "confidence": confidence, "unsure": confidence < _UNSURE_BELOW or conflict,
        "from_experiment": from_exp, "from_log": log is not None,
    }


OPEN_DAYS = 7


def _open_dates(conn: sqlite3.Connection, today: date_cls, have_items: bool,
                exclude: str | None = None) -> list[str]:
    """Unanswered dates in the last ``OPEN_DAYS`` days (today and
    ``exclude`` -- the date the proposal itself is about -- excluded),
    oldest first; none before the check-in was in use (the earlier of the
    first live item's creation and the first stored answer)."""
    if not have_items:
        return []
    first = conn.execute(
        "SELECT MIN(d) FROM ("
        f"SELECT MIN(substr(created_at, 1, 10)) AS d FROM checkin_items WHERE {ITEM_LIVE_SQL} "
        "UNION ALL SELECT MIN(date) FROM checkin_answers)").fetchone()[0]
    answered = {r[0] for r in conn.execute(
        "SELECT date FROM checkins WHERE date >= ?",
        ((today - timedelta(days=OPEN_DAYS)).isoformat(),))}
    out = []
    for k in range(OPEN_DAYS, 0, -1):
        ds = (today - timedelta(days=k)).isoformat()
        if ds not in answered and ds != exclude and (first is None or ds >= first):
            out.append(ds)
    return out


def propose(date: str | None = None, db_path=None,
            today: date_cls | None = None, use_stored: bool = True) -> dict[str, Any]:
    """Pre-filled check-in for ``date`` (default: yesterday, local).

    For an already answered date the stored answers are returned per item
    (confidence 1.0, ``from_answer`` true) unless ``use_stored`` is False
    (``confirm`` needs the pure proposal)."""
    from biohub import experiments

    today = today or date_cls.today()
    ds = date or (today - timedelta(days=1)).isoformat()
    try:
        d = datetime.strptime(ds, "%Y-%m-%d").date()
    except (ValueError, TypeError):
        raise ValueError(f"date must be YYYY-MM-DD, got {ds!r}") from None
    conn = _connect(db_path)
    try:
        items = conn.execute(
            f"SELECT * FROM checkin_items WHERE {ITEM_LIVE_SQL} ORDER BY sort, id").fetchall()
        proposed = [_propose_item(conn, it, d) for it in items]
        for pi in proposed:
            pi["from_answer"] = False
        if use_stored:
            stored = {r["item_id"]: r for r in conn.execute(
                "SELECT item_id, done, dose FROM checkin_answers WHERE date=?",
                (d.isoformat(),))}
            for pi in proposed:
                a = stored.get(pi["item_id"])
                if a is not None:
                    pi.update(done=a["done"], dose=a["dose"], confidence=1.0,
                              unsure=False, from_answer=True)
        tonight = experiments.tonight(today.isoformat(), conn)
        answered = conn.execute(
            "SELECT 1 FROM checkins WHERE date=?", (d.isoformat(),)).fetchone() is not None
        open_dates = _open_dates(conn, today, bool(items), exclude=d.isoformat())
    finally:
        conn.close()
    base = os.environ.get("BIOHUB_PUBLIC_URL", "").strip().rstrip("/")
    return {
        "date": d.isoformat(),
        "weekday": _WEEKDAYS[d.weekday()],
        "already_answered": answered,
        "items": proposed,
        "tonight": tonight,
        "open_dates": open_dates,
        "miniapp_url": f"{base}/checkin?date={d.isoformat()}" if base else None,
    }


def confirm(date: str | None = None, channel: str = "button", force: bool = False,
            db_path=None, today: date_cls | None = None) -> dict[str, Any]:
    """Store the proposal as the day's answers (edited=0). An already edited
    day is kept unless ``force``."""
    p = propose(date, db_path=db_path, today=today, use_stored=False)
    existing = get_answers(p["date"], db_path=db_path)
    if existing and existing["edited"] and not force:
        return {"status": "kept_edit", "date": p["date"]}
    saved = save_answers(
        p["date"],
        [{"item_id": i["item_id"], "done": i["done"], "dose": i["dose"]} for i in p["items"]],
        channel=channel, edited=False, db_path=db_path,
    )
    return {"status": "saved", "date": p["date"], "answers": saved["answers"]}


def format_proposal(p: dict[str, Any], today: date_cls | None = None) -> str:
    """Chat message (German), see the spec's sketch."""
    today = today or date_cls.today()
    d = datetime.strptime(p["date"], "%Y-%m-%d").date()
    if d == today - timedelta(days=1):
        head = f"Check-in für gestern ({p['weekday']})"
    else:
        head = f"Check-in für {p['weekday']} {p['date']}"
    parts = []
    for i in p["items"]:
        s = i["label"]
        if i["done"] and i["dose"] is not None:
            dose = f"{i['dose']:g}"
            s += f" {dose} {i['unit']}" if i["unit"] else f" {dose}"
        s += " ✓" if i["done"] else " ✗"
        if i["unsure"]:
            s += " ?"
        parts.append(s)
    lines = [head, "  " + " · ".join(parts)]
    for t in p["tonight"]:
        lines.append(
            f"  Experiment {t['label']}: heute Abend "
            f"{'AN' if t['arm'] == 'on' else 'AUS'} (Tag {t['day']}/{t['days']})")
    return "\n".join(lines)
