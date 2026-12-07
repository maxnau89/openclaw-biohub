"""Readers for OpenStrap Edge exports: CSV files and SQLite backups.

Timestamps stay strings here; parsing happens downstream.
"""
from __future__ import annotations

import csv
import gzip
import os
import re
import shutil
import sqlite3
import tempfile
import zlib
from dataclasses import dataclass
from pathlib import Path
from typing import Literal

from .edge_queries import EDGE_COMMIT, SETS, missing_objects

_SQLITE_MAGIC = b"SQLite format 3\x00"
_STRING_COLS = {"date", "type", "status", "stage", "key", "source", "algo_version"}
_BACKUP_RE = re.compile(r"^openstrap-(\d{8}-\d{6}(?:-\d+)?)\.db(?:\.gz)?$")


@dataclass
class ExportBatch:
    set_name: str
    rows: list[dict[str, object]]


class EncryptedBackup(Exception):
    pass


class EdgeContractError(Exception):
    pass


class CorruptBackup(Exception):
    """A gzip backup that cannot be decompressed (truncated / damaged)."""


# Errors gzip raises on a truncated or damaged stream. BadGzipFile covers
# bad magic and CRC/length mismatches. In classify a plain OSError while
# reading the header is also treated as corrupt; in read_db it is not
# (a full temp disk must stay a retried error, not a permanent skip).
_GZIP_ERRORS = (EOFError, zlib.error, gzip.BadGzipFile)


def _is_string_col(col: str) -> bool:
    return col in _STRING_COLS or col.endswith("_ts")


def classify(path: Path) -> Literal["csv", "db", "db.gz", "encrypted", "corrupt", "unknown"]:
    path = Path(path)
    name = path.name.lower()
    if name.endswith(".csv"):
        return "csv"
    if name.endswith(".db.gz"):
        try:
            with gzip.open(path, "rb") as f:
                head = f.read(16)
        except gzip.BadGzipFile:
            return "encrypted"      # not gzip at all
        except (*_GZIP_ERRORS, OSError):
            return "corrupt"
        return "db.gz" if head == _SQLITE_MAGIC else "encrypted"
    if name.endswith(".db"):
        with open(path, "rb") as f:
            head = f.read(16)
        return "db" if head == _SQLITE_MAGIC else "encrypted"
    return "unknown"


def backup_timestamp(path: Path) -> str | None:
    m = _BACKUP_RE.match(Path(path).name)
    return m.group(1) if m else None


def _coerce(col: str, value: str | None) -> object:
    if value is None or value == "":
        return None
    if _is_string_col(col):
        return value
    try:
        return float(value)
    except ValueError:
        return value


def read_csv(path: Path) -> ExportBatch:
    path = Path(path)
    with open(path, newline="", encoding="utf-8-sig") as f:
        reader = csv.DictReader(f)
        header = tuple(reader.fieldnames or ())
        rows = [{c: _coerce(c, v) for c, v in r.items() if c is not None}
                for r in reader]
    set_name = None
    m = re.match(r"^openstrap[-_](daily|workouts|sleep|metrics)(?=[-_.])", path.name)
    if m:
        set_name = m.group(1)
    else:
        for name, spec in SETS.items():
            if header == spec.columns:
                set_name = name
                break
    if set_name is None:
        raise EdgeContractError(
            f"Unrecognised CSV header in {path.name} (Edge {EDGE_COMMIT}): {header}"
        )
    return ExportBatch(set_name, rows)


def _normalise(col: str, value: object) -> object:
    if value is None:
        return None
    if _is_string_col(col):
        return str(value)
    return value


def read_db(path: Path) -> list[ExportBatch]:
    path = Path(path)
    tmp: str | None = None
    src = path
    try:
        if path.name.lower().endswith(".gz"):
            fd, tmp = tempfile.mkstemp(suffix=".db")
            try:
                with os.fdopen(fd, "wb") as out, gzip.open(path, "rb") as f_in:
                    shutil.copyfileobj(f_in, out)
            except _GZIP_ERRORS as e:
                raise CorruptBackup(str(e) or type(e).__name__) from e
            src = Path(tmp)
        conn = sqlite3.connect(Path(src).resolve().as_uri() + "?mode=ro", uri=True)
        try:
            batches = []
            for name, spec in SETS.items():
                missing = missing_objects(conn, spec)
                if missing:
                    raise EdgeContractError(
                        f"Edge export missing {', '.join(missing)} "
                        f"(expected Edge {EDGE_COMMIT})"
                    )
                sql = spec.sql
                if name == "workouts":
                    cols = {r[1] for r in conn.execute("PRAGMA table_info(v_sessions)")}
                    if "zone_min_json" in cols:
                        sql = re.sub(r"(\bsource)(\s+FROM v_sessions)",
                                     r"\1, zone_min_json\2", sql, count=1)
                cur = conn.execute(sql)
                names = [d[0] for d in cur.description]
                rows = [{c: _normalise(c, v) for c, v in zip(names, r)}
                        for r in cur.fetchall()]
                batches.append(ExportBatch(name, rows))
            return batches
        finally:
            conn.close()
    finally:
        if tmp:
            os.unlink(tmp)
