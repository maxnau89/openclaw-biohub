"""Contract with the OpenStrap Edge app's CSV export.

The SQL strings and column lists are copied verbatim from Edge
``lib/data/csv_export.dart`` (``kCsvExportSets``) at ``EDGE_COMMIT``. The
adapter runs them against an Edge SQLite database; the column tuples are the
CSV headers Edge writes.
"""
from __future__ import annotations

import sqlite3
from dataclasses import dataclass

EDGE_COMMIT = "5ae1e2e757856399921771079b980ea482772cec"


@dataclass(frozen=True)
class ExportSpec:
    name: str
    columns: tuple[str, ...]
    sql: str
    required_objects: tuple[str, ...]


SETS: dict[str, ExportSpec] = {
    "daily": ExportSpec(
        name="daily",
        columns=(
            "date", "readiness", "resting_hr", "hrv", "sdnn", "resp_rate",
            "stress", "strain", "active_calories", "total_calories",
            "sleep_min", "deep_min", "rem_min", "light_min", "nap_min",
            "sleep_efficiency", "steps", "worn_min", "source", "algo_version",
        ),
        sql="""
      SELECT d.date, d.readiness, d.resting_hr, d.hrv, d.sdnn, d.resp_rate,
             d.stress, d.strain, d.active_calories, d.total_calories,
             d.sleep_min, d.deep_min, d.rem_min, d.light_min, d.nap_min,
             d.sleep_efficiency, d.steps, d.worn_min,
             v.source, v.algo_version
      FROM v_daily d
      LEFT JOIN metric_series_version v ON v.date = d.date
      ORDER BY d.date ASC
    """,
        required_objects=("v_daily", "metric_series_version"),
    ),
    "workouts": ExportSpec(
        name="workouts",
        columns=(
            "date", "start_ts", "end_ts", "type", "status", "duration_min",
            "strain", "calories", "max_hr", "steps", "hrr_bpm", "source",
        ),
        sql="""
      SELECT date, start_ts, end_ts, type, status, duration_min, strain,
             calories, max_hr, steps, hrr_bpm, source
      FROM v_sessions ORDER BY start_ts ASC
    """,
        required_objects=("v_sessions",),
    ),
    "sleep": ExportSpec(
        name="sleep",
        columns=("date", "start_ts", "end_ts", "stage"),
        sql=(
            "SELECT date, start_ts, end_ts, stage FROM v_hypnogram "
            "ORDER BY date ASC, start_ts ASC"
        ),
        required_objects=("v_hypnogram",),
    ),
    "metrics": ExportSpec(
        name="metrics",
        columns=("date", "key", "value"),
        sql="SELECT date, key, value FROM v_metric ORDER BY date ASC, key ASC",
        required_objects=("v_metric",),
    ),
}


def missing_objects(conn: sqlite3.Connection, spec: ExportSpec) -> list[str]:
    """Names from ``spec.required_objects`` absent as a table or view."""
    present = {
        r[0]
        for r in conn.execute(
            "SELECT name FROM sqlite_master WHERE type IN ('table', 'view')"
        )
    }
    return [o for o in spec.required_objects if o not in present]
