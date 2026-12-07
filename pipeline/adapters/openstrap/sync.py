"""OpenStrap Edge adapter — WHOOP-band data processed locally by the Edge app.

File-based (watch folder), like Libre: the user points Edge's plaintext
backup / CSV export at a folder and biohub ingests it into
``openstrap_raw.db`` (see ``ingest.py``), then rolls daily values into
``daily_metrics`` with ``source='openstrap'``.

Scales and provenance, verified in OpenStrap/edge at the pinned commit
5ae1e2e757856399921771079b980ea482772cec (line numbers refer to that ref):

* ``readiness`` is 0-100: lib/compute/onehz_pipeline.dart:155 ("maps ... z to
  a 0-100 score"), written as the ``readiness`` scalar at :2098. Maps 1:1 to
  ``recovery_score`` (also 0-100 for WHOOP/Oura).
* ``strain`` is 0-21: onehz_pipeline.dart:1623 and :2101-2103 ("Headline 0-21
  strain"), lib/compute/strain_backfill.dart:1. Edge's own maths, NOT WHOOP's
  strain, so it is written to ``day_strain`` UNSCALED and only labelled
  (``notes``); never rescaled.
* ``efficiency`` is PERCENT (not 0-1): onehz_pipeline.dart:2181
  (``efficiency`` = ``100 * tst / observed``, :651), lib/import/whoop_import.dart
  :512 and lib/cloud/cloud_import.dart (0..1 input multiplied by 100 into
  ``effPct``). biohub's ``sleep_efficiency`` is percent, so it is copied as is.
* ``metric_series_version.source`` (lib/data/db.dart:5692-5716, export column
  lib/data/csv_export.dart:93): ``'band'`` = derived from the band's 1 Hz
  records (lib/compute/strain_backfill.dart:238). Imported vendor snapshots are
  stamped ``'whoop_export'`` (lib/import/whoop_import.dart:493) or ``'cloud_v2'``
  (lib/cloud/cloud_import.dart:252). Edge itself treats ``source IS NOT NULL
  AND source <> 'band'`` as "imported" (db.dart:12638). NULL means the column
  predates the day (schema v43, db.dart:5707-5712) — unknown, never guessed —
  so NULL/empty days are KEPT here, and every non-'band' value is skipped
  (another vendor's maths must not be presented as a band measurement).
* SpO2: the band derives none (onehz_pipeline.dart:1025-1030, ``'spo2': null``
  at :2157). The only ``v_metric`` key is ``spo2`` (percent), written by the
  WHOOP CSV import (whoop_import.dart:507), so ``spo2`` is filled from
  ``os_metrics.key='spo2'`` when present (in practice only unlabelled days).
* Skin temperature: Edge only exposes ``skin_temp_z`` (v_daily, db.dart:6573;
  a z-score in SDs, see db.dart:1808-1810). There is no °C key, so
  ``skin_temp_c`` is always NULL — a z-score must never land in a °C column.
"""
from __future__ import annotations

import json
import math
import sqlite3
import sys
from datetime import datetime
from pathlib import Path
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

sys.path.insert(0, str(Path(__file__).resolve().parent.parent.parent))
from adapters.base import BiometricAdapter, Stability, SyncResult
from paths import HEALTH_DB

from .ingest import ingest_folder

SOURCE = "openstrap"
DEFAULT_WATCH_DIR = "~/biohub-inbox/openstrap"
# Edge `metric_series_version.source` value for band-derived days.
BAND_SOURCE = "band"

_DEST_COLS = [
    "source", "date", "recovery_score", "hrv_ms", "resting_hr", "spo2",
    "skin_temp_c", "sleep_performance", "sleep_hours", "sleep_efficiency",
    "rem_hours", "deep_sleep_hours", "light_sleep_hours", "day_strain",
    "calories_burned", "steps", "active_minutes", "notes",
]

_DAILY_METRICS_DDL = """
CREATE TABLE IF NOT EXISTS daily_metrics (
    source TEXT NOT NULL,
    date TEXT NOT NULL,
    recovery_score INTEGER,
    hrv_ms REAL,
    resting_hr INTEGER,
    spo2 REAL,
    skin_temp_c REAL,
    sleep_performance INTEGER,
    sleep_hours REAL,
    sleep_efficiency REAL,
    rem_hours REAL,
    deep_sleep_hours REAL,
    light_sleep_hours REAL,
    day_strain REAL,
    calories_burned INTEGER,
    steps INTEGER,
    active_minutes INTEGER,
    notes TEXT,
    created_at INTEGER DEFAULT (strftime('%s','now') * 1000),
    PRIMARY KEY (source, date)
);
"""


def _hours(minutes: float | None) -> float | None:
    return None if minutes is None else minutes / 60.0


def _int(value: float | None) -> int | None:
    """Round half up to int (daily_metrics declares these INTEGER)."""
    return None if value is None else int(math.floor(value + 0.5))


def _is_vendor_snapshot(source: object) -> bool:
    s = str(source).strip().lower() if source is not None else ""
    return bool(s) and s != BAND_SOURCE


def rollup_rows(conn_raw: sqlite3.Connection) -> list[dict]:
    """Project ``os_daily`` into ``daily_metrics``-shaped dicts.

    Imported vendor-snapshot days are skipped (see module docstring).
    """
    conn_raw.row_factory = sqlite3.Row
    try:
        spo2 = {r["date"]: r["value"] for r in conn_raw.execute(
            "SELECT date, value FROM os_metrics WHERE key = 'spo2' AND value IS NOT NULL")}
        out: list[dict] = []
        for r in conn_raw.execute("SELECT * FROM os_daily ORDER BY date"):
            if _is_vendor_snapshot(r["source"]):
                continue
            notes_parts = []
            if r["algo_version"] not in (None, ""):
                notes_parts.append(f"algo={r['algo_version']}")
            if r["source"] not in (None, ""):
                notes_parts.append(f"src={r['source']}")
            out.append({
                "source": SOURCE,
                "date": r["date"],
                "recovery_score": _int(r["readiness"]),
                "hrv_ms": r["hrv"],
                "resting_hr": _int(r["resting_hr"]),
                "spo2": spo2.get(r["date"]),
                "skin_temp_c": None,            # Edge has only skin_temp_z (z-score)
                "sleep_performance": None,
                "sleep_hours": _hours(r["sleep_min"]),
                "sleep_efficiency": r["sleep_efficiency"],   # percent
                "rem_hours": _hours(r["rem_min"]),
                "deep_sleep_hours": _hours(r["deep_min"]),
                "light_sleep_hours": _hours(r["light_min"]),
                "day_strain": r["strain"],      # Edge 0-21, never rescaled
                "calories_burned": r["total_calories"],
                "steps": r["steps"],
                "active_minutes": None,
                "notes": "; ".join(notes_parts) or None,
            })
        return out
    finally:
        conn_raw.row_factory = None


def _system_tz() -> str:
    name = getattr(datetime.now().astimezone().tzinfo, "key", None)
    if name:
        try:
            ZoneInfo(name)
            return name
        except ZoneInfoNotFoundError:
            pass
    return "UTC"


class OpenStrapAdapter(BiometricAdapter):
    slug = "openstrap"
    display_name = "OpenStrap Edge"
    raw_db_name = "openstrap_raw.db"
    stability: Stability = "experimental"
    requires_oauth = False

    def setup_instructions(self) -> str:
        return (
            "## OpenStrap Edge\n\n"
            "OpenStrap Edge is an open-source app that reads a WHOOP band "
            "directly over Bluetooth and computes recovery, strain and sleep "
            "on your phone. biohub ingests Edge's data export from a folder.\n\n"
            "**Warning:** WHOOP 5.0 / MG bands on firmware >= 50.43 may not be "
            "readable by Edge; check Edge's compatibility notes first.\n\n"
            "1. In Edge open **Settings -> Data** and choose a backup folder "
            "(iCloud Drive / Google Drive) with **plaintext** backups, or "
            "export the CSVs.\n"
            "2. Point biohub at that folder (`biohub connect openstrap`).\n"
            "3. `biohub sync openstrap` ingests new files; every export is a "
            "full snapshot that replaces the previous one.\n\n"
            "Encrypted backups are not supported — export as plaintext .db "
            "or CSV."
        )

    def configure_interactive(self) -> None:
        watch_dir = input(
            f"Folder with Edge backups/CSV exports [{DEFAULT_WATCH_DIR}]: "
        ).strip() or DEFAULT_WATCH_DIR
        watch = Path(watch_dir).expanduser()
        default_tz = _system_tz()
        while True:
            tz = input(f"IANA time zone of your band [{default_tz}]: ").strip() or default_tz
            try:
                ZoneInfo(tz)
                break
            except (ZoneInfoNotFoundError, ValueError):
                print(f"  '{tz}' is not a valid IANA time zone (e.g. Europe/Berlin).")
        watch.mkdir(parents=True, exist_ok=True)
        self.secrets_path.parent.mkdir(parents=True, exist_ok=True)
        self.secrets_path.write_text(json.dumps({"watch_dir": str(watch), "tz": tz}))
        self.secrets_path.chmod(0o600)
        print(f"OpenStrap watch folder set to {watch} (time zone {tz})")

    def _config(self) -> tuple[Path, str]:
        if not self.secrets_path.exists():
            raise FileNotFoundError(
                f"No OpenStrap config at {self.secrets_path}. Run `biohub connect openstrap`."
            )
        cfg = json.loads(self.secrets_path.read_text())
        return Path(cfg["watch_dir"]).expanduser(), cfg.get("tz") or "UTC"

    def sync(self, since: str | None = None, limit: int | None = None) -> SyncResult:
        watch, tz = self._config()
        if not watch.is_dir():
            return SyncResult(error=f"watch dir {watch} not found")
        self.raw_db_path.parent.mkdir(parents=True, exist_ok=True)
        conn = sqlite3.connect(self.raw_db_path)
        try:
            rep = ingest_folder(watch, conn, tz)
        finally:
            conn.close()
        error = None
        if rep.files_ingested == 0 and rep.messages:
            error = "; ".join(rep.messages)
        return SyncResult(rows_inserted=rep.rows_written,
                          rows_skipped=rep.files_skipped, error=error)

    def rollup_to_health_db(self) -> int:
        if not self.raw_db_path.exists():
            return 0
        raw = sqlite3.connect(self.raw_db_path)
        try:
            rows = rollup_rows(raw)
        finally:
            raw.close()
        HEALTH_DB.parent.mkdir(parents=True, exist_ok=True)
        dst = sqlite3.connect(HEALTH_DB)
        try:
            dst.executescript(_DAILY_METRICS_DDL)
            keep = {r["date"] for r in rows}
            stale = [d for (d,) in dst.execute(
                "SELECT date FROM daily_metrics WHERE source = ?", (SOURCE,))
                if d not in keep]
            dst.executemany("DELETE FROM daily_metrics WHERE source = ? AND date = ?",
                            [(SOURCE, d) for d in stale])
            cols = ",".join(_DEST_COLS)
            marks = ",".join("?" for _ in _DEST_COLS)
            for r in rows:
                dst.execute(
                    f"INSERT OR REPLACE INTO daily_metrics ({cols}) VALUES ({marks})",
                    [r[c] for c in _DEST_COLS])
            dst.commit()
            return len(rows)
        finally:
            dst.close()


def main() -> int:
    adapter = OpenStrapAdapter()
    result = adapter.sync()
    print(result)
    if not result.error:
        print(f"  Rolled up {adapter.rollup_to_health_db()} rows to daily_metrics (source=openstrap)")
    return 0 if not result.error else 1


if __name__ == "__main__":
    raise SystemExit(main())
