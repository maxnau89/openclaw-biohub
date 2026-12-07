"""Ingest OpenStrap Edge exports into the raw store (snapshot replace)."""
from __future__ import annotations

import hashlib
import re
import sqlite3
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path
from zoneinfo import ZoneInfo

from .edge_queries import SETS
from .readers import (
    CorruptBackup, EdgeContractError, EncryptedBackup, ExportBatch, backup_timestamp,
    classify, read_csv, read_db,
)

_SCHEMA = Path(__file__).with_name("schema.sql")
_TABLES = {"daily": "os_daily", "workouts": "os_workouts",
           "sleep": "os_sleep", "metrics": "os_metrics"}
# Edge CSV names: openstrap_<set>_<epochMillis>.csv (csv_export.dart @ 5ae1e2e).
_CSV_RE = re.compile(r"^openstrap_([a-z_]+?)(?:_\d{4}-\d{2}-\d{2}_\d{4}-\d{2}-\d{2})?_(\d{10,13})\.csv$",
                     re.IGNORECASE)
# Edge sets we do not ingest (known, so skipped quietly).
_OTHER_EDGE_SETS = {"journal", "labs", "nutrition", "medication", "habits",
                    "strength", "breathing", "cycle", "heart_rate"}


@dataclass
class IngestReport:
    files_ingested: int = 0
    files_skipped: int = 0
    rows_written: int = 0
    rows_deleted: int = 0
    messages: list[str] = field(default_factory=list)


def parse_ts(value: object) -> datetime | None:
    """Aware UTC datetime from epoch seconds/ms or ISO-8601 (naive = UTC)."""
    if value is None or value == "":
        return None
    try:
        num = float(value)  # type: ignore[arg-type]
    except (TypeError, ValueError):
        num = None
    try:
        if num is not None:
            if abs(num) > 1e11:  # epoch milliseconds
                num /= 1000.0
            return datetime.fromtimestamp(num, tz=timezone.utc)
        s = str(value).strip()
        if s.endswith(("Z", "z")):
            s = s[:-1] + "+00:00"
        dt = datetime.fromisoformat(s)
    except (ValueError, OverflowError, OSError):
        return None
    return dt.replace(tzinfo=timezone.utc) if dt.tzinfo is None else dt


def _local_date(start_ts: object, tz: str) -> str | None:
    dt = parse_ts(start_ts)
    return dt.astimezone(ZoneInfo(tz)).date().isoformat() if dt else None


def apply_batch(conn: sqlite3.Connection, batch: ExportBatch, tz: str) -> tuple[int, int]:
    """Replace stored rows in the batch's date range; return (written, deleted).

    Does not commit. An empty batch changes nothing.
    """
    if not batch.rows:
        return 0, 0
    table = _TABLES[batch.set_name]
    table_cols = [r[1] for r in conn.execute(f"PRAGMA table_info({table})")]
    rows = []
    for r in batch.rows:
        r = dict(r)
        if batch.set_name == "workouts":
            r["local_date"] = _local_date(r.get("start_ts"), tz) or r.get("date")
        key_cols = {"daily": ("date",), "workouts": ("start_ts",),
                    "sleep": ("date", "start_ts"), "metrics": ("date", "key")}[batch.set_name]
        if any(r.get(k) is None for k in key_cols):
            continue
        rows.append(r)
    if batch.set_name == "workouts":
        dates = [r.get("date") or r["local_date"] for r in rows]
        date_expr = "COALESCE(date, local_date)"
    else:
        dates = [r["date"] for r in rows]
        date_expr = "date"
    dates = [d for d in dates if d]
    deleted = 0
    if dates:
        cur = conn.execute(
            f"DELETE FROM {table} WHERE {date_expr} BETWEEN ? AND ?",
            (min(dates), max(dates)))
        deleted = cur.rowcount
    cols = [c for c in table_cols if any(c in r for r in rows)]
    sql = (f"INSERT OR REPLACE INTO {table} ({', '.join(cols)}) "
           f"VALUES ({', '.join('?' * len(cols))})")
    conn.executemany(sql, [tuple(r.get(c) for c in cols) for r in rows])
    return len(rows), deleted


def _sha256(path: Path) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def _mtime_key(path: Path) -> tuple[int, int]:
    return (int(path.stat().st_mtime * 1000), 0)


def _backup_key(path: Path) -> tuple[int, int]:
    """Sort key (epoch ms, suffix) from ``YYYYMMDD-HHMMSS[-n]``."""
    stamp = backup_timestamp(path)
    if stamp is None:
        return _mtime_key(path)
    parts = stamp.split("-")
    dt = datetime.strptime(parts[0] + parts[1], "%Y%m%d%H%M%S").replace(tzinfo=timezone.utc)
    return (int(dt.timestamp() * 1000), int(parts[2]) if len(parts) > 2 else 0)


def _csv_key(path: Path) -> tuple[int, int]:
    """Sort key from the epoch stamp (seconds or ms); mtime as fallback."""
    m = _CSV_RE.match(path.name)
    if not m:
        return _mtime_key(path)
    n = int(m.group(2))
    return (n * 1000 if len(m.group(2)) <= 10 else n, 0)


def _csv_set(path: Path) -> str | None:
    m = _CSV_RE.match(path.name)
    return m.group(1).lower() if m else None


def _ordered_files(watch: Path) -> list[tuple[Path, str]]:
    backups, csvs = [], []
    for p in sorted(watch.iterdir()):
        if not p.is_file():
            continue
        kind = classify(p)
        if kind == "unknown":
            continue
        if kind == "csv":
            csvs.append((_csv_key(p), p, kind))
        else:
            backups.append((_backup_key(p), p, kind))
    backups.sort(key=lambda t: (t[0], t[1].name))
    csvs.sort(key=lambda t: (t[0], t[1].name))
    return [(p, kind) for _, p, kind in backups + csvs]


def _record(conn, sha, path, kind, rows, status, message):
    conn.execute(
        "INSERT OR REPLACE INTO ingested_files "
        "(sha256, path, kind, ingested_at, rows, status, message) VALUES (?,?,?,?,?,?,?)",
        (sha, str(path), kind, datetime.now(timezone.utc).isoformat(), rows, status, message))
    conn.commit()


def _skip_corrupt(conn, sha, path, kind, report: IngestReport) -> None:
    # A truncated/damaged backup never heals: skip it for good so newer
    # backups in the folder are still ingested.
    msg = f"corrupt OpenStrap backup skipped: {path.name}"
    _record(conn, sha, path, kind, 0, "skipped", msg)
    report.files_skipped += 1
    report.messages.append(msg)


def ingest_folder(watch: Path, conn: sqlite3.Connection, tz: str) -> IngestReport:
    watch = Path(watch)
    conn.executescript(_SCHEMA.read_text())
    report = IngestReport()
    for path, kind in _ordered_files(watch):
        sha = _sha256(path)
        prev = conn.execute("SELECT status FROM ingested_files WHERE sha256=?", (sha,)).fetchone()
        if prev and prev[0] in ("ok", "skipped"):
            report.files_skipped += 1
            continue
        if kind == "encrypted":
            msg = (f"encrypted OpenStrap backup skipped: {path.name} — "
                   "export as plaintext .db or CSV")
            _record(conn, sha, path, kind, 0, "skipped", msg)
            report.files_skipped += 1
            report.messages.append(msg)
            continue
        if kind == "corrupt":
            _skip_corrupt(conn, sha, path, kind, report)
            continue
        if kind == "csv" and _csv_set(path) in _OTHER_EDGE_SETS:
            msg = f"{path.name}: Edge set '{_csv_set(path)}' is not ingested"
            _record(conn, sha, path, kind, 0, "skipped", msg)
            report.files_skipped += 1
            report.messages.append(msg)
            continue
        try:
            batches = [read_csv(path)] if kind == "csv" else read_db(path)
            written = deleted = 0
            for b in batches:
                w, d = apply_batch(conn, b, tz)
                written += w
                deleted += d
        except CorruptBackup:
            conn.rollback()
            _skip_corrupt(conn, sha, path, kind, report)
            continue
        except (EdgeContractError, EncryptedBackup, sqlite3.DatabaseError, OSError) as e:
            conn.rollback()
            msg = f"{path.name}: {e}"
            # An unrecognised CSV is not ours: skip for good. Broken backups
            # stay errors (retried).
            status = "skipped" if kind == "csv" and isinstance(e, EdgeContractError) else "error"
            _record(conn, sha, path, kind, 0, status, msg)
            report.files_skipped += 1
            report.messages.append(msg)
            continue
        _record(conn, sha, path, kind, written, "ok", None)
        report.files_ingested += 1
        report.rows_written += written
        report.rows_deleted += deleted
    return report
