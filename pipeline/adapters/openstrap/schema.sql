-- OpenStrap Edge export raw tables. Columns mirror ExportSpec.columns.
CREATE TABLE IF NOT EXISTS os_daily (
    date TEXT PRIMARY KEY,
    readiness REAL, resting_hr REAL, hrv REAL, sdnn REAL, resp_rate REAL,
    stress REAL, strain REAL, active_calories REAL, total_calories REAL,
    sleep_min REAL, deep_min REAL, rem_min REAL, light_min REAL, nap_min REAL,
    sleep_efficiency REAL, steps REAL, worn_min REAL,
    source TEXT, algo_version TEXT
);

CREATE TABLE IF NOT EXISTS os_workouts (
    start_ts TEXT PRIMARY KEY,
    date TEXT, end_ts TEXT, type TEXT, status TEXT,
    duration_min REAL, strain REAL, calories REAL, max_hr REAL, steps REAL,
    hrr_bpm REAL, source TEXT,
    local_date TEXT,
    zone_min_json TEXT
);

CREATE TABLE IF NOT EXISTS os_sleep (
    date TEXT NOT NULL,
    start_ts TEXT NOT NULL,
    end_ts TEXT,
    stage TEXT,
    PRIMARY KEY (date, start_ts)
);

CREATE TABLE IF NOT EXISTS os_metrics (
    date TEXT NOT NULL,
    key TEXT NOT NULL,
    value REAL,
    PRIMARY KEY (date, key)
);

CREATE TABLE IF NOT EXISTS ingested_files (
    sha256 TEXT PRIMARY KEY,
    path TEXT,
    kind TEXT,
    ingested_at TEXT,
    rows INTEGER,
    status TEXT,
    message TEXT
);
