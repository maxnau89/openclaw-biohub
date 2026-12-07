"""Synthetic OpenStrap Edge export builders (no real user data).

Timestamp format, verified at Edge ``EDGE_COMMIT`` (5ae1e2e):
  * ``v_sessions.start_ts`` / ``end_ts`` come from ``sessions`` INTEGER
    columns: epoch SECONDS (UTC); ``date`` is the device-LOCAL day.
  * ``v_hypnogram.start_ts`` / ``end_ts`` come from the day_result JSON
    ``series.hypnogram`` segments ``{start, end, stage}``: epoch SECONDS.
So CSVs carry plain integer epoch seconds in ``*_ts`` cells.
"""
from __future__ import annotations

import csv
import gzip
import random
import sqlite3
from datetime import date, datetime, timedelta, timezone
from pathlib import Path

START_DAY = date(2027, 10, 1)

# Copied verbatim from Edge lib/data/db.dart @ 5ae1e2e (~line 6555).
V_DAILY_SQL = """
      CREATE VIEW IF NOT EXISTS v_daily AS
      SELECT date,
        MAX(CASE WHEN key='rhr' THEN value END)            AS resting_hr,
        MAX(CASE WHEN key='rmssd' THEN value END)          AS hrv,
        MAX(CASE WHEN key='sdnn' THEN value END)           AS sdnn,
        MAX(CASE WHEN key='readiness' THEN value END)      AS readiness,
        MAX(CASE WHEN key='strain' THEN value END)         AS strain,
        MAX(CASE WHEN key='resp_rate' THEN value END)      AS resp_rate,
        MAX(CASE WHEN key='stress' THEN value END)         AS stress,
        MAX(CASE WHEN key='efficiency' THEN value END)     AS sleep_efficiency,
        MAX(CASE WHEN key='tst_min' THEN value END)        AS sleep_min,
        MAX(CASE WHEN key='deep_min' THEN value END)       AS deep_min,
        MAX(CASE WHEN key='rem_min' THEN value END)        AS rem_min,
        MAX(CASE WHEN key='light_min' THEN value END)      AS light_min,
        MAX(CASE WHEN key='nap_min' THEN value END)        AS nap_min,
        MAX(CASE WHEN key='steps' THEN value END)          AS steps,
        MAX(CASE WHEN key='calories' THEN value END)       AS active_calories,
        MAX(CASE WHEN key='calories_total' THEN value END) AS total_calories,
        MAX(CASE WHEN key='skin_temp_z' THEN value END)    AS skin_temp_z,
        MAX(CASE WHEN key='lf_hf' THEN value END)          AS lf_hf,
        MAX(CASE WHEN key='hrv_cv' THEN value END)         AS hrv_cv,
        MAX(CASE WHEN key='dip_pct' THEN value END)        AS dip_pct,
        MAX(CASE WHEN key='odi_per_hour' THEN value END)   AS odi_per_hour,
        MAX(CASE WHEN key='worn_min' THEN value END)       AS worn_min,
        MAX(CASE WHEN key='hrr_bpm' THEN value END)        AS hrr_bpm,
        MAX(CASE WHEN key='brv_cv' THEN value END)         AS brv_cv,
        MAX(CASE WHEN key='irregular_rhythm_flag' THEN value END) AS irregular_flag
      FROM metric_series GROUP BY date
    """

_CSV_COLUMNS = {
    "daily": ("date", "readiness", "resting_hr", "hrv", "sdnn", "resp_rate",
              "stress", "strain", "active_calories", "total_calories",
              "sleep_min", "deep_min", "rem_min", "light_min", "nap_min",
              "sleep_efficiency", "steps", "worn_min", "source", "algo_version"),
    "workouts": ("date", "start_ts", "end_ts", "type", "status", "duration_min",
                 "strain", "calories", "max_hr", "steps", "hrr_bpm", "source"),
    "sleep": ("date", "start_ts", "end_ts", "stage"),
    "metrics": ("date", "key", "value"),
}


def _epoch(d: date, hour: int, minute: int = 0) -> int:
    return int(datetime(d.year, d.month, d.day, hour, minute,
                        tzinfo=timezone.utc).timestamp())


def make_edge_db(path, days: int, gz: bool = False,
                 start: date | None = None) -> Path:
    """Build a synthetic Edge SQLite DB (optionally gzipped at ``path``).

    ``start`` is the first day (default ``START_DAY``).
    """
    first_day = start or START_DAY
    path = Path(path)
    rng = random.Random(42)
    raw = path.with_suffix("") if gz else path
    if raw.exists():
        raw.unlink()
    conn = sqlite3.connect(raw)
    conn.executescript("""
        CREATE TABLE metric_series (
            date TEXT NOT NULL, key TEXT NOT NULL, value REAL,
            PRIMARY KEY (date, key));
        CREATE TABLE metric_series_version (
            date TEXT PRIMARY KEY, algo_version INTEGER NOT NULL, source TEXT);
        CREATE TABLE v_sessions (
            id TEXT, start_ts INTEGER, end_ts INTEGER, date TEXT, type TEXT,
            status TEXT, calories REAL, strain REAL, max_hr INTEGER,
            duration_min INTEGER, steps INTEGER, hrr_bpm REAL, source TEXT,
            zone_min_json TEXT);
        CREATE TABLE v_hypnogram (
            date TEXT, start_ts INTEGER, end_ts INTEGER, stage TEXT);
        CREATE TABLE v_metric (date TEXT, key TEXT, value REAL);
    """)
    conn.execute(V_DAILY_SQL)
    for i in range(days):
        d = first_day + timedelta(days=i)
        ds = d.isoformat()
        vals = {
            "rhr": 52 + rng.random() * 6, "rmssd": 55 + rng.random() * 20,
            "sdnn": 60 + rng.random() * 20, "readiness": 55 + rng.random() * 40,
            "strain": 4 + rng.random() * 10, "resp_rate": 14 + rng.random() * 3,
            "stress": 20 + rng.random() * 40, "efficiency": 85 + rng.random() * 10,
            "tst_min": 400 + rng.random() * 80, "deep_min": 60 + rng.random() * 40,
            "rem_min": 80 + rng.random() * 40, "light_min": 220 + rng.random() * 60,
            "steps": float(int(5000 + rng.random() * 8000)),
            "calories": 400 + rng.random() * 300,
            "calories_total": 2200 + rng.random() * 400,
            "worn_min": 1300 + rng.random() * 100,
        }
        vals = {k: round(v, 2) for k, v in vals.items()}
        for k, v in vals.items():
            conn.execute("INSERT INTO metric_series VALUES (?,?,?)", (ds, k, v))
            conn.execute("INSERT INTO v_metric VALUES (?,?,?)", (ds, k, v))
        conn.execute("INSERT INTO metric_series_version VALUES (?,?,?)",
                     (ds, 3, "band"))
        if i % 2 == 0:
            s = _epoch(d, 17)
            conn.execute(
                "INSERT INTO v_sessions VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
                (f"s{i}", s, s + 3000, ds, "run", "confirmed", 350.0, 9.5, 168,
                 50, 6200, 24.0, "manual", '{"z1":5,"z2":20,"z3":15,"z4":10}'))
        t = _epoch(d, 23)
        for stage, mins in (("light", 90), ("deep", 60), ("rem", 40), ("wake", 5)):
            conn.execute("INSERT INTO v_hypnogram VALUES (?,?,?,?)",
                         (ds, t, t + mins * 60, stage))
            t += mins * 60
    conn.commit()
    conn.close()
    if gz:
        with open(raw, "rb") as f_in, gzip.open(path, "wb") as f_out:
            f_out.write(f_in.read())
        raw.unlink()
    return path


def write_edge_csv(dir, set_name: str, rows: list[dict],
                   stamp: int = 1790841600000) -> Path:
    """Write an Edge-style CSV (full header; missing cells empty).

    Filename is Edge's real ``openstrap_<set>_<epochMillis>.csv``
    (csv_export.dart @ 5ae1e2e).
    """
    cols = _CSV_COLUMNS[set_name]
    path = Path(dir) / f"openstrap_{set_name}_{stamp}.csv"
    with open(path, "w", newline="", encoding="utf-8-sig") as f:
        w = csv.writer(f)
        w.writerow(cols)
        for r in rows:
            w.writerow([r.get(c, "") for c in cols])
    return path
