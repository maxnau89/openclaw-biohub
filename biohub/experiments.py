"""N-of-1 experiments: blocked randomisation, lifecycle, check-in hooks.

Design (spec §Experiment design): block size 2 -- each consecutive pair of
evenings has exactly one ON and one OFF, order random (seeded, the seed is
stored). Schedule rows live in ``experiment_schedule(experiment_id, date,
arm)``; ``arm_for(item, D)`` is the arm of *evening* D. The morning check-in
for D therefore pre-fills done = that arm, and ``tonight(today)`` announces
today's arm.
"""
from __future__ import annotations

import json
import math
import random
import sqlite3
from datetime import date as date_cls, datetime, timedelta
from typing import Any

BLOCK_SIZE = 2
DEFAULT_DAYS = 28
MIN_DAYS = 8
EXTEND_EVENINGS_DEFAULT = 28
DEFAULT_OUTCOMES = ["hrv_ms", "resting_hr", "deep_sleep_hours",
                    "sleep_efficiency", "sleep_hours", "recovery_score"]


def _parse(ds: str, what: str = "date") -> date_cls:
    try:
        return datetime.strptime(ds, "%Y-%m-%d").date()
    except (ValueError, TypeError):
        raise ValueError(f"{what} must be YYYY-MM-DD, got {ds!r}") from None


def _end_date(start_date: str, days: int) -> str:
    return (_parse(start_date) + timedelta(days=days - 1)).isoformat()


# Last evening of an experiment = MAX(schedule date). After an extension the
# schedule can have a gap, so start + days - 1 is not the end; the planned
# end is only the fallback for an experiment without schedule rows.
_LAST_DATE_SQL = ("COALESCE((SELECT MAX(sx.date) FROM experiment_schedule sx "
                  "WHERE sx.experiment_id = experiments.id), "
                  "date(experiments.start_date, '+' || (experiments.days - 1) || ' days'))")


def _last_date(conn: sqlite3.Connection, row: sqlite3.Row) -> str:
    last = conn.execute("SELECT MAX(date) FROM experiment_schedule WHERE experiment_id=?",
                        (row["id"],)).fetchone()[0]
    return last or _end_date(row["start_date"], row["days"])


def _finish_due(conn: sqlite3.Connection, today: str) -> None:
    """running -> finished once ``today`` is past the last schedule date."""
    conn.execute(
        "UPDATE experiments SET status='finished' WHERE status='running' "
        f"AND {_LAST_DATE_SQL} < ?", (today,))
    conn.commit()  # always: a DML statement opens a txn even when it matches 0 rows


def outcome_date(evening_date: str, source: str) -> str:
    """``daily_metrics.date`` that holds the night following ``evening_date``.

    Evidence from the adapters' rollups (pipeline/adapters/*/sync.py):
    - whoop: keyed by ``date(r.created_at)`` of the recovery, which is scored
      on waking -> the morning after -> D+1.
    - oura: keyed by ``daily_sleep.day``; Oura's ``day`` is the wake-up day
      (the day the sleep period ends) -> D+1 (from the Oura API docs; not
      pinned by a fixture).
    - fitbit: ``s.date`` = ``dateOfSleep``, Fitbit's wake-up date -> D+1
      (from the Fitbit API docs).
    - garmin: ``s.date`` = sleep DTO ``calendarDate``, Garmin's wake-up
      date -> D+1 (from the Garmin docs).
    - apple_health keys sleep by ``substr(sleep_start,1,10)`` (bedtime day,
      so D for a pre-midnight bedtime, D+1 after midnight): ambiguous, so it
      falls into the default.
    Unknown sources default to D+1.
    """
    return (_parse(evening_date, "evening_date") + timedelta(days=1)).isoformat()


def _connect(db_path=None) -> sqlite3.Connection:
    from biohub import checkin
    return checkin._connect(db_path)


_NON_OUTCOME_COLS = {"source", "date", "notes", "created_at"}


def _metric_columns(conn: sqlite3.Connection) -> set[str]:
    """Numeric ``daily_metrics`` columns usable as outcomes. Taken from the
    live table if it exists, else from the canonical DDL in db/schema.sql
    (a fresh DB without any synced data)."""
    from biohub import checkin
    if checkin._has_table(conn, "daily_metrics"):
        cols = {r[1] for r in conn.execute("PRAGMA table_info(daily_metrics)")}
    else:
        mem = sqlite3.connect(":memory:")
        mem.executescript(checkin._core_ddl("daily_metrics"))
        cols = {r[1] for r in mem.execute("PRAGMA table_info(daily_metrics)")}
        mem.close()
    return cols - _NON_OUTCOME_COLS


def _make_schedule(seed: int, days: int) -> list[str]:
    rng = random.Random(seed)
    arms: list[str] = []
    for _ in range(days // BLOCK_SIZE):
        block = ["on", "off"]
        rng.shuffle(block)
        arms += block
    return arms


def _describe(conn: sqlite3.Connection, row: sqlite3.Row) -> dict[str, Any]:
    from biohub import checkin
    item = conn.execute(
        f"SELECT label, ({checkin.ITEM_LIVE_SQL}) AS live FROM checkin_items WHERE id=?",
        (row["item_id"],)).fetchone()
    extensions = [dict(r) for r in conn.execute(
        "SELECT first_date, days, seed FROM experiment_extensions "
        "WHERE experiment_id=? ORDER BY first_date", (row["id"],))]
    return {
        "id": row["id"], "name": row["name"], "item_id": row["item_id"],
        "item_label": item["label"] if item else None,
        "item_active": bool(item["live"]) if item else False,
        "outcomes": json.loads(row["outcomes"]), "start_date": row["start_date"],
        "end_date": _last_date(conn, row), "days": row["days"],
        "block_size": row["block_size"], "seed": row["seed"], "status": row["status"],
        "extensions": extensions,
    }


def _adherence(conn: sqlite3.Connection, row: sqlite3.Row,
               ts: str) -> tuple[int, int]:
    """(adherent, counted) over the schedule evenings before ``ts``.

    The single adherence definition used by both ``status`` and ``report``:
    every scheduled evening before today counts (gap days between an
    experiment and its extension are not scheduled, so never count);
    yesterday's evening counts only once answered (its answer is due in
    this morning's check-in); an older unanswered evening counts as not
    adherent. Independent of whether the outcome has been measured yet."""
    yesterday = (_parse(ts) - timedelta(days=1)).isoformat()
    rows = conn.execute(
        "SELECT s.arm, a.done FROM experiment_schedule s "
        "LEFT JOIN checkin_answers a ON a.date = s.date AND a.item_id = ? "
        "WHERE s.experiment_id = ? AND s.date < ? "
        "AND NOT (s.date = ? AND a.done IS NULL)",
        (row["item_id"], row["id"], ts, yesterday)).fetchall()
    hits = sum(1 for r in rows
               if r["done"] is not None and r["done"] == (1 if r["arm"] == "on" else 0))
    return hits, len(rows)


def start(item_id: int, days: int = DEFAULT_DAYS, outcomes: list[str] | None = None,
          start: str | None = None, seed: int | None = None, db_path=None,
          today: date_cls | None = None, allow_past: bool = False) -> dict[str, Any]:
    """Start an experiment. ``start`` before ``today`` is refused: those
    evenings already happened, so they can't be randomised. ``allow_past``
    (internal; demo seed and tests) lifts that."""
    if not isinstance(days, int) or days < MIN_DAYS or days % BLOCK_SIZE:
        raise ValueError(f"days must be an even number >= {MIN_DAYS}, got {days!r}")
    today = today or date_cls.today()
    start_d = _parse(start, "start") if start else today + timedelta(days=1)
    if start_d < today and not allow_past:
        raise ValueError(f"start {start_d.isoformat()} is in the past; evenings that "
                         "already happened can't be randomised")
    start_date = start_d.isoformat()
    outcomes = list(outcomes) if outcomes else list(DEFAULT_OUTCOMES)
    seed = random.SystemRandom().randrange(2 ** 31) if seed is None else int(seed)
    conn = _connect(db_path)
    try:
        valid = _metric_columns(conn)
        unknown = [o for o in outcomes if o not in valid]
        if unknown:
            raise ValueError(f"unknown outcome(s) {unknown}; daily_metrics columns: "
                             f"{sorted(valid)}")
        from biohub import checkin
        item = conn.execute(
            f"SELECT *, ({checkin.ITEM_LIVE_SQL}) AS live FROM checkin_items WHERE id=?",
            (item_id,)).fetchone()
        if item is None:
            raise ValueError(f"no check-in item with id {item_id}")
        if not item["live"]:
            raise ValueError(f"check-in item {item_id} is inactive (disabled or its "
                             "supplement was deleted)")
        _finish_due(conn, today.isoformat())
        running = conn.execute(
            "SELECT id FROM experiments WHERE item_id=? AND status='running'",
            (item_id,)).fetchone()
        if running:
            raise ValueError(
                f"item {item_id} already has running experiment {running['id']}")
        with conn:
            exp_id = conn.execute(
                "INSERT INTO experiments (name, item_id, outcomes, start_date, days, "
                "block_size, seed) VALUES (?,?,?,?,?,?,?)",
                (f"{item['label']} N-of-1", item_id, json.dumps(outcomes), start_date,
                 days, BLOCK_SIZE, seed)).lastrowid
            d0 = _parse(start_date)
            conn.executemany(
                "INSERT INTO experiment_schedule (experiment_id, date, arm) VALUES (?,?,?)",
                [(exp_id, (d0 + timedelta(days=i)).isoformat(), arm)
                 for i, arm in enumerate(_make_schedule(seed, days))])
        row = conn.execute("SELECT * FROM experiments WHERE id=?", (exp_id,)).fetchone()
        out = _describe(conn, row)
        out["schedule_length"] = conn.execute(
            "SELECT COUNT(*) FROM experiment_schedule WHERE experiment_id=?",
            (exp_id,)).fetchone()[0]
        return out
    finally:
        conn.close()


def status(db_path=None, today: date_cls | None = None) -> list[dict[str, Any]]:
    today = today or date_cls.today()
    ts = today.isoformat()
    conn = _connect(db_path)
    try:
        _finish_due(conn, ts)
        out = []
        for row in conn.execute("SELECT * FROM experiments ORDER BY id").fetchall():
            d = _describe(conn, row)
            # scheduled evenings up to and including today (a gap doesn't count)
            d["day"] = conn.execute(
                "SELECT COUNT(*) FROM experiment_schedule WHERE experiment_id=? AND date<=?",
                (row["id"], ts)).fetchone()[0]
            hits, n_past = _adherence(conn, row, ts)
            d["past_evenings"] = n_past
            d["adherent_evenings"] = hits
            d["adherence"] = hits / n_past if n_past else None
            d["schedule"] = [
                {"date": r["date"], "arm": r["arm"], "answered": r["done"] is not None,
                 "adherent": r["done"] is not None and r["done"] == (1 if r["arm"] == "on" else 0)}
                for r in conn.execute(
                    "SELECT s.date, s.arm, a.done FROM experiment_schedule s "
                    "LEFT JOIN checkin_answers a ON a.date = s.date AND a.item_id = ? "
                    "WHERE s.experiment_id = ? ORDER BY s.date",
                    (row["item_id"], row["id"])).fetchall()]
            out.append(d)
        return out
    finally:
        conn.close()


def stop(experiment_id: int, db_path=None, today: date_cls | None = None) -> dict[str, Any]:
    """Stop a running experiment; schedule rows from today on are dropped
    (those evenings never happen), past rows stay for the analysis."""
    today = today or date_cls.today()
    conn = _connect(db_path)
    try:
        _finish_due(conn, today.isoformat())
        row = conn.execute("SELECT * FROM experiments WHERE id=?", (experiment_id,)).fetchone()
        if row is None:
            raise ValueError(f"no experiment with id {experiment_id}")
        if row["status"] != "running":
            raise ValueError(f"experiment {experiment_id} is {row['status']}, not running")
        with conn:
            conn.execute("UPDATE experiments SET status='stopped' WHERE id=?", (experiment_id,))
            conn.execute("DELETE FROM experiment_schedule WHERE experiment_id=? AND date>=?",
                         (experiment_id, today.isoformat()))
        return _describe(conn, conn.execute(
            "SELECT * FROM experiments WHERE id=?", (experiment_id,)).fetchone())
    finally:
        conn.close()


def extend(experiment_id: int, days: int = EXTEND_EVENINGS_DEFAULT, seed: int | None = None,
           db_path=None, today: date_cls | None = None,
           allow_past: bool = False) -> dict[str, Any]:
    """Append ``days`` evenings as new blocks of two with their own seed,
    starting at max(today, last schedule date + 1): right after the last
    evening if that is still ahead, else tonight. The days in between (a
    finished experiment extended later) are a gap: not scheduled, so not in
    the analysis and not in adherence.

    Storage: the schedule rows go into ``experiment_schedule`` like the
    original ones; ``experiments.days`` = number of scheduled evenings
    (grows by ``days``); ``end_date`` = MAX(schedule date); every extension
    is recorded in ``experiment_extensions(experiment_id, first_date, days,
    seed)``, so the full schedule is reproducible from ``experiments.seed``
    plus the extension seeds. Status goes back to 'running'; the report
    then analyses the whole schedule.

    Refused for 'stopped' experiments, for an inactive item and when another
    experiment on the same item is running. ``allow_past`` (tests) starts
    right after the last evening even if that is in the past.
    """
    if (not isinstance(days, int) or isinstance(days, bool) or days < BLOCK_SIZE
            or days % BLOCK_SIZE):
        raise ValueError(f"days must be an even number >= {BLOCK_SIZE}, got {days!r}")
    today = today or date_cls.today()
    seed = random.SystemRandom().randrange(2 ** 31) if seed is None else int(seed)
    from biohub import checkin
    conn = _connect(db_path)
    try:
        _finish_due(conn, today.isoformat())
        row = conn.execute("SELECT * FROM experiments WHERE id=?", (experiment_id,)).fetchone()
        if row is None:
            raise ValueError(f"no experiment with id {experiment_id}")
        if row["status"] == "stopped":
            raise ValueError(f"experiment {experiment_id} was stopped; start a new one instead")
        live = conn.execute(
            f"SELECT 1 FROM checkin_items WHERE id=? AND {checkin.ITEM_LIVE_SQL}",
            (row["item_id"],)).fetchone()
        if live is None:
            raise ValueError(f"check-in item {row['item_id']} is inactive")
        other = conn.execute(
            "SELECT id FROM experiments WHERE item_id=? AND status='running' AND id<>?",
            (row["item_id"], experiment_id)).fetchone()
        if other:
            raise ValueError(f"item {row['item_id']} already has running experiment {other['id']}")
        first = _parse(_last_date(conn, row)) + timedelta(days=1)
        if first < today and not allow_past:
            first = today
        with conn:
            conn.executemany(
                "INSERT INTO experiment_schedule (experiment_id, date, arm) VALUES (?,?,?)",
                [(experiment_id, (first + timedelta(days=i)).isoformat(), arm)
                 for i, arm in enumerate(_make_schedule(seed, days))])
            conn.execute(
                "INSERT INTO experiment_extensions (experiment_id, first_date, days, seed) "
                "VALUES (?,?,?,?)", (experiment_id, first.isoformat(), days, seed))
            conn.execute("UPDATE experiments SET days = days + ?, status='running' WHERE id=?",
                         (days, experiment_id))
        out = _describe(conn, conn.execute(
            "SELECT * FROM experiments WHERE id=?", (experiment_id,)).fetchone())
        out["schedule_length"] = conn.execute(
            "SELECT COUNT(*) FROM experiment_schedule WHERE experiment_id=?",
            (experiment_id,)).fetchone()[0]
        return out
    finally:
        conn.close()


def arm_for(item_id: int, date: str, conn: sqlite3.Connection) -> str | None:
    """'on' / 'off' if an experiment schedules ``item_id`` on evening ``date``.

    Deliberately status-agnostic: the morning check-in for the last evening
    runs after the experiment auto-finished; a stopped experiment has its
    future rows deleted.
    """
    r = conn.execute(
        "SELECT s.arm FROM experiment_schedule s JOIN experiments e ON e.id = s.experiment_id "
        "WHERE e.item_id=? AND s.date=? ORDER BY e.id DESC LIMIT 1", (item_id, date)).fetchone()
    return r[0] if r else None


def tonight(date: str, conn: sqlite3.Connection) -> list[dict]:
    """Instructions for ``date``'s evening: [{experiment_id, item_id, label,
    arm, day, days}] for running experiments with an active item."""
    from biohub import checkin
    _finish_due(conn, date)
    out = []
    rows = conn.execute(
        "SELECT e.id, e.item_id, e.days, "
        "(SELECT COUNT(*) FROM experiment_schedule sc WHERE sc.experiment_id = e.id "
        "AND sc.date <= s.date), i.label, s.arm "
        "FROM experiments e JOIN experiment_schedule s ON s.experiment_id = e.id "
        "JOIN checkin_items i ON i.id = e.item_id "
        f"WHERE e.status='running' AND {checkin.ITEM_LIVE_SQL} AND s.date=? ORDER BY e.id",
        (date,))
    for r in rows:
        out.append({
            "experiment_id": r[0], "item_id": r[1], "label": r[4], "arm": r[5],
            "day": r[3], "days": r[2]})
    return out


# ─── analysis / report ──────────────────────────────────────────────────────

# label, unit, lower_is_better
OUTCOME_META: dict[str, tuple[str, str, bool]] = {
    "hrv_ms": ("HRV", "ms", False),
    "resting_hr": ("Ruhepuls", "bpm", True),
    "deep_sleep_hours": ("Tiefschlaf", "h", False),
    "sleep_efficiency": ("Schlafeffizienz", "%", False),
    "sleep_hours": ("Schlaf", "h", False),
    "recovery_score": ("Recovery", "%", False),
}
MIN_PER_ARM = 10
# Controller-approved builder calls (2026-12-08): the primary outcome (first
# in the list) uses 0.95/0.05, every other outcome 0.99/0.01, so six outcomes
# don't routinely produce a spurious "likely".
P_LIKELY_PRIMARY = 0.95
P_LIKELY_SECONDARY = 0.99
NO_EFFECT_SD = 0.5
CARRYOVER_MIN_N = 6
EXTEND_EVENINGS = EXTEND_EVENINGS_DEFAULT
ADHERENCE_WARN = 0.8
CORE_COLS = ("hrv_ms", "recovery_score")

_Z95 = 1.6448536269514722
_T95_DF1 = math.tan(0.45 * math.pi)  # exact 95th percentile of t with 1 df


def _t95_cf(df: float) -> float:
    z = _Z95
    return (z + (z ** 3 + z) / (4 * df)
            + (5 * z ** 5 + 16 * z ** 3 + 3 * z) / (96 * df ** 2)
            + (3 * z ** 7 + 19 * z ** 5 + 17 * z ** 3 - 15 * z) / (384 * df ** 3)
            + (79 * z ** 9 + 776 * z ** 7 + 1482 * z ** 5 - 1920 * z ** 3 - 945 * z)
            / (92160 * df ** 4))


def _t95(df: float) -> float:
    """95th percentile of Student's t (two-sided 90 % interval), stdlib only.

    Cornish-Fisher expansion around the normal quantile (terms to 1/df^4).
    Checked against table values: rel. error 0.28 % at df=2, <= 0.05 % at
    df=3 and <= 0.01 % for df >= 4 (incl. df 30/120, so no 1.645 fallback is
    needed). Below df=2 the expansion degrades (-4.9 % at df=1), so df <= 1
    uses the exact value tan(0.45*pi) and 1 < df < 2 interpolates linearly.
    Verdicts need >= 10 evenings per arm (Welch df >= 9), where the error is
    negligible.
    """
    if df <= 1:
        return _T95_DF1
    if df < 2:
        return _T95_DF1 + (df - 1) * (_t95_cf(2.0) - _T95_DF1)
    return _t95_cf(df)


def _phi(x: float) -> float:
    return 0.5 * (1 + math.erf(x / math.sqrt(2)))


def _verdict(p_good: float | None, ci90: list[float] | None, sd_off: float | None,
             enough: bool, primary: bool = True) -> str:
    if not enough or p_good is None:
        return "too little data"
    p_likely = P_LIKELY_PRIMARY if primary else P_LIKELY_SECONDARY
    if p_good >= p_likely:
        return "likely helps"
    if p_good <= 1 - p_likely:
        return "likely harms"
    if ci90 is not None and sd_off is not None:
        band = NO_EFFECT_SD * sd_off
        if -band <= ci90[0] and ci90[1] <= band:
            return "likely no effect"
    return "unclear"


def _mean(xs: list[float]) -> float | None:
    return sum(xs) / len(xs) if xs else None


def _var(xs: list[float]) -> float | None:
    if len(xs) < 2:
        return None
    m = sum(xs) / len(xs)
    return sum((x - m) ** 2 for x in xs) / (len(xs) - 1)


def _analyse(key: str, on: list[float], off: list[float],
             off_after_on: list[float], off_after_off: list[float],
             primary: bool = True) -> dict[str, Any]:
    label, unit, lower_better = OUTCOME_META.get(key, (key, "", False))
    mean_on, mean_off = _mean(on), _mean(off)
    effect = (mean_on - mean_off) if on and off else None
    ci90 = p_good = None
    var_on, var_off = _var(on), _var(off)
    sd_off = math.sqrt(var_off) if var_off is not None else None
    if var_on is not None and var_off is not None:
        a, b = var_on / len(on), var_off / len(off)
        se = math.sqrt(a + b)
        if se > 0:
            denom = ((a * a / (len(on) - 1) if a else 0.0)
                     + (b * b / (len(off) - 1) if b else 0.0))
            df = (a + b) ** 2 / denom
            half = _t95(df) * se
            ci90 = [effect - half, effect + half]
            # t scale (controller ruling): z = (effect/SE) * z95 / t95(df), so
            # P(good) >= 0.95 exactly when the 90 % interval excludes 0 on the
            # good side -- the probability can't contradict the interval.
            z = (effect / se) * _Z95 / _t95(df)
            p_good = _phi(-z if lower_better else z)
        else:  # no variance at all: the effect is what it is
            ci90 = [effect, effect]
            good = -effect if lower_better else effect
            p_good = 1.0 if good > 0 else 0.0 if good < 0 else 0.5
    enough = len(on) >= MIN_PER_ARM and len(off) >= MIN_PER_ARM
    carry_flag = None
    carry = "not_testable"
    if (effect is not None and len(off_after_on) >= CARRYOVER_MIN_N
            and len(off_after_off) >= CARRYOVER_MIN_N):
        carry_flag = abs(_mean(off_after_on) - _mean(off_after_off)) > 0.5 * abs(effect)
        carry = "flagged" if carry_flag else "ok"
    return {
        "key": key, "label": label, "unit": unit, "lower_is_better": lower_better,
        "primary": primary,
        "n_on": len(on), "n_off": len(off),
        "mean_on": mean_on, "mean_off": mean_off, "effect": effect, "ci90": ci90,
        "p_good": p_good, "sd_off": sd_off, "enough_data": enough,
        "verdict": _verdict(p_good, ci90, sd_off, enough, primary),
        "carryover": carry, "carryover_flag": carry_flag,
        "carryover_n": [len(off_after_on), len(off_after_off)],
    }


def report(experiment_id: int | None = None, db_path=None,
           today: date_cls | None = None) -> dict[str, Any]:
    """Intention-to-treat effect report for one experiment (latest if None).

    - Evenings analysed: schedule evenings whose outcome date (see below) is
      before ``today``, grouped by the *scheduled* arm regardless of the
      answer (ITT). Evenings whose outcome is still pending (outcome_date >=
      today, e.g. yesterday's and tonight's in a running experiment) are left
      out entirely -- not counted as missing, not in adherence.
    - Outcome of evening D: ``daily_metrics`` row of the chosen source at
      ``outcome_date(D, source)``. Source = the source with the most core rows
      (hrv_ms or recovery_score not null) on those dates; ties -> name order.
      Known limitation: apple_health keys sleep by bedtime date, so a
      post-midnight bedtime lands on D+1 but a pre-midnight one on D; we do
      not window around that, such nights show up as ``missing_outcome``.
    - ``evenings.with_outcome_*``: evenings whose source row has at least one
      of the experiment's outcomes; ``missing_outcome`` = the rest. Per
      outcome, evenings with a NULL value are excluded (``n_on``/``n_off``).
    - Per outcome: mean ON - mean OFF, 90 % Welch interval, P(good direction)
      = Phi(z) with z = (effect/SE) * 1.645 / t95(df) (normal approx. on the
      t scale, flat prior; lower is better for resting_hr). Verdict needs >= 10 evenings with a value per arm, else
      "too little data"; rules in ``_verdict``. Primary outcome = first in
      the experiment's list (``primary: true``): likely helps/harms at
      P(good) >= 0.95 / <= 0.05; all others 0.99 / 0.01. "likely no effect":
      whole 90 % interval within +-0.5 SD of the OFF values.
    - Carry-over: OFF evenings after an ON evening vs after an OFF evening
      (scheduled arms); only tested when both groups have >= 6 evenings
      (``carryover``: "flagged" if the difference > 0.5 * |effect|, else
      "ok"; ``carryover_flag`` the matching bool). Otherwise ``carryover`` =
      "not_testable" and ``carryover_flag`` None. ``carryover_n`` = sizes.
    - Adherence: the same definition as ``status`` (see ``_adherence``):
      share of the scheduled evenings before ``today`` whose answer ``done``
      matches the arm; yesterday's only once answered, older unanswered =
      non-adherent; warning below 80 %. It does not depend on
      whether the outcome is measured yet, so it can cover one or two more
      evenings than ``evenings``.
    - ``overall_verdict`` = the primary's verdict ("too little data" if the
      primary lacks data, no fallback to secondaries); ``enough_data`` = the
      primary has enough data. ``provisional`` = the experiment is still
      running (verdicts can change). ``hint`` = "extend by 28 evenings" and
      ``extend_evenings`` = 28 only when the experiment is finished and the
      primary is "unclear", else None (see ``extend``).
    """
    today = today or date_cls.today()
    ts = today.isoformat()
    conn = _connect(db_path)
    try:
        _finish_due(conn, ts)
        if experiment_id is None:
            row = conn.execute("SELECT * FROM experiments ORDER BY id DESC LIMIT 1").fetchone()
            if row is None:
                raise ValueError("no experiment yet")
        else:
            row = conn.execute("SELECT * FROM experiments WHERE id=?",
                               (experiment_id,)).fetchone()
            if row is None:
                raise ValueError(f"no experiment with id {experiment_id}")
        exp = _describe(conn, row)
        outcomes = exp["outcomes"]
        sched = conn.execute(
            "SELECT s.date, s.arm, a.done FROM experiment_schedule s "
            "LEFT JOIN checkin_answers a ON a.date = s.date AND a.item_id = ? "
            "WHERE s.experiment_id = ? AND s.date < ? ORDER BY s.date",
            (row["item_id"], row["id"], ts)).fetchall()

        from biohub import checkin
        have_dm = checkin._has_table(conn, "daily_metrics")
        cols = _metric_columns(conn) if have_dm else set()
        outcomes_q = [o for o in outcomes if o in cols]

        # source: most core rows on the outcome dates (source-specific mapping)
        source = None
        if have_dm and sched:
            counts: dict[str, int] = {}
            for (src,) in conn.execute("SELECT DISTINCT source FROM daily_metrics"):
                dates = [d for d in (outcome_date(r["date"], src) for r in sched) if d < ts]
                if not dates:
                    continue
                ph = ",".join("?" * len(dates))
                n = conn.execute(
                    f"SELECT COUNT(*) FROM daily_metrics WHERE source=? AND date IN ({ph}) "
                    f"AND ({' OR '.join(c + ' IS NOT NULL' for c in CORE_COLS)})",
                    (src, *dates)).fetchone()[0]
                if n:
                    counts[src] = n
            if counts:
                source = sorted(counts.items(), key=lambda kv: (-kv[1], kv[0]))[0][0]
        # pending outcomes (not measured yet) are left out entirely
        sched = [r for r in sched if outcome_date(r["date"], source or "") < ts]

        values: dict[str, dict[str, Any]] = {}
        if source is not None and outcomes_q:
            for r in sched:
                od = outcome_date(r["date"], source)
                v = conn.execute(
                    f"SELECT {','.join(outcomes_q)} FROM daily_metrics "
                    "WHERE source=? AND date=?", (source, od)).fetchone()
                if v is not None:
                    values[r["date"]] = dict(v)

        ev = {"on": 0, "off": 0, "with_outcome_on": 0, "with_outcome_off": 0,
              "missing_outcome": 0}
        for r in sched:
            ev[r["arm"]] += 1
            v = values.get(r["date"])
            if v is not None and any(x is not None for x in v.values()):
                ev["with_outcome_" + r["arm"]] += 1
            else:
                ev["missing_outcome"] += 1
        hits, n_past = _adherence(conn, row, ts)
        adherence = hits / n_past if n_past else None

        results = []
        for key in outcomes:
            on, off, off_after_on, off_after_off = [], [], [], []
            prev_arm = prev_date = None
            for r in sched:
                x = values.get(r["date"], {}).get(key)
                # carry-over needs the previous *calendar* evening; after a
                # gap (extension started later) there is none
                if prev_date is not None and _parse(r["date"]) - _parse(prev_date) != timedelta(days=1):
                    prev_arm = None
                prev_date = r["date"]
                if x is not None:
                    (on if r["arm"] == "on" else off).append(float(x))
                    if r["arm"] == "off" and prev_arm == "on":
                        off_after_on.append(float(x))
                    elif r["arm"] == "off" and prev_arm == "off":
                        off_after_off.append(float(x))
                prev_arm = r["arm"]
            results.append(_analyse(key, on, off, off_after_on, off_after_off,
                                    primary=not results))

        primary = results[0] if results else None
        overall = primary["verdict"] if primary else "too little data"
        suggest = overall == "unclear" and exp["status"] == "finished"
        return {
            "experiment": exp, "source": source, "evenings": ev,
            "adherence": adherence,
            "adherence_warning": adherence is not None and adherence < ADHERENCE_WARN,
            "outcomes": results,
            "overall_verdict": overall,
            "enough_data": bool(primary and primary["enough_data"]),
            "provisional": exp["status"] == "running",
            "hint": f"extend by {EXTEND_EVENINGS} evenings" if suggest else None,
            "extend_evenings": EXTEND_EVENINGS if suggest else None,
        }
    finally:
        conn.close()


VERDICT_DE = {
    "likely helps": "wirkt wahrscheinlich",
    "likely harms": "schadet wahrscheinlich",
    "likely no effect": "kein nennenswerter Effekt",
    "unclear": "unklar",
    "too little data": "zu wenig Daten",
}


STATUS_DE = {"running": "läuft", "finished": "beendet", "stopped": "abgebrochen"}


def _num(x: float) -> str:
    return f"{x:+.1f}"


def _pct(p: float) -> str:
    if p >= 0.995:
        return ">99 %"
    if p < 0.005:
        return "<1 %"
    return f"{p * 100:.0f} %"


def format_report(rep: dict[str, Any]) -> str:
    """German plain-words summary, one line per outcome."""
    e, ev = rep["experiment"], rep["evenings"]
    state = STATUS_DE.get(e["status"], e["status"])
    prov = " (vorläufig)" if rep.get("provisional") else ""
    lines = [f"{e['name']} ({e['start_date']} bis {e['end_date']}, {state})",
             f"Quelle: {rep['source'] or 'keine Messwerte'} · Abende AN {ev['on']} / "
             f"AUS {ev['off']} · ohne Messwert {ev['missing_outcome']}"]
    if rep["adherence"] is not None:
        lines.append(f"Eingehalten: {rep['adherence'] * 100:.0f} %"
                     + (" — Achtung: unter 80 %, Ergebnis unsicher"
                        if rep["adherence_warning"] else ""))
    for o in rep["outcomes"]:
        unit = f" {o['unit']}" if o["unit"] else ""
        name = f"{o['label']} (Haupt-Messwert)" if o.get("primary") else o["label"]
        if o["verdict"] == "too little data" or o["ci90"] is None:
            lines.append(f"{name}: zu wenig Daten (AN {o['n_on']}, AUS {o['n_off']} "
                         f"Abende mit Messwert, nötig je {MIN_PER_ARM})")
            continue
        lo, hi = o["ci90"]
        v = o["verdict"]
        if v == "likely helps":
            tail = f"{VERDICT_DE[v]} ({_pct(o['p_good'])})"
        elif v == "likely harms":
            tail = f"{VERDICT_DE[v]} ({_pct(1 - o['p_good'])})"
        else:
            tail = f"{VERDICT_DE[v]} (Chance auf Verbesserung {_pct(o['p_good'])})"
        line = (f"{name}: {_num(o['effect'])}{unit} (90 %: {_num(lo)} bis "
                f"{_num(hi)}) →{' vorläufig' if prov else ''} {tail}")
        if o["carryover"] == "flagged":
            line += " · Achtung: möglicher Übertrag auf den Folgeabend"
        lines.append(line)
    lines.append(f"Gesamt{prov}: "
                 f"{VERDICT_DE.get(rep['overall_verdict'], rep['overall_verdict'])}")
    if rep.get("hint"):
        n = rep.get("extend_evenings") or EXTEND_EVENINGS
        lines.append(f"Tipp: um {n} Abende verlängern — `biohub experiment extend {e['id']}`")
    lines.append("Keine medizinische Beratung.")
    return "\n".join(lines)
