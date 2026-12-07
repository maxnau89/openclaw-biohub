import Database from 'better-sqlite3';
import fs from 'fs';
import { WHOOP_DB, HEALTH_DB as MC_DB, OPENSTRAP_DB } from '@/lib/paths';
import { combineRecovery, workoutsFromOpenStrap, sleepFromOpenStrap, type OsWorkout, type OsSleepSeg, type OsDailyResp } from '@/lib/openstrap-fallback';
import { primaryByDate, switchesFromPrimary, mergeDaily, applyWhoopRawEnrichment, summarizeDaily, type SourceSwitch } from '@/lib/source-merge';
import { biohubRecoveryBySource, BIOHUB_RECOVERY_VERSION } from '@/lib/biohub-score';
import { attachBiohubRecovery, pickRecoveryMode, shownRecovery, type RecoveryMode } from '@/lib/recovery-mode';

// ─── Types ───────────────────────────────────────────────────────

export interface RecoveryRow {
  cycle_id: number;
  created_at: string;
  score_state: string;
  recovery_score: number | null;
  resting_heart_rate: number | null;
  hrv_rmssd_milli: number | null;
  spo2_percentage: number | null;
  skin_temp_celsius: number | null;
}

interface SleepRow {
  id: string;
  created_at: string;
  start_time?: string | null;
  end_time?: string | null;
  nap: number;
  sleep_performance_percentage: number | null;
  sleep_efficiency_percentage: number | null;
  sleep_consistency_percentage?: number | null;
  total_in_bed_time_milli: number | null;
  total_rem_sleep_time_milli: number | null;
  total_slow_wave_sleep_time_milli: number | null;
  total_light_sleep_time_milli: number | null;
  total_awake_time_milli: number | null;
  baseline_milli?: number | null;
  need_from_sleep_debt_milli?: number | null;
  need_from_recent_strain_milli?: number | null;
  need_from_recent_nap_milli?: number | null;
  respiratory_rate?: number | null;
  sleep_cycle_count?: number | null;
  disturbance_count?: number | null;
}

export interface WorkoutRow {
  id: string;
  created_at: string;
  start_time?: string | null;
  end_time?: string | null;
  sport_name: string;
  strain: number | null;
  average_heart_rate: number | null;
  max_heart_rate: number | null;
  kilojoule: number | null;
  distance_meter?: number | null;
  altitude_gain_meter?: number | null;
  zone_zero_milli?: number | null;
  zone_one_milli?: number | null;
  zone_two_milli?: number | null;
  zone_three_milli?: number | null;
  zone_four_milli?: number | null;
  zone_five_milli?: number | null;
}

export interface CycleRow {
  id: number;
  created_at: string;
  start_time: string | null;
  end_time: string | null;
  strain: number | null;
  kilojoule: number | null;
  average_heart_rate: number | null;
  max_heart_rate: number | null;
}

export interface DailyRow {
  date: string;
  primary_source?: string;
  recovery_score: number | null;
  vendor_recovery: number | null;
  biohub_recovery: number | null;
  hrv_ms: number | null;
  resting_hr: number | null;
  spo2: number | null;
  skin_temp_c: number | null;
  sleep_performance: number | null;
  sleep_hours: number | null;
  sleep_efficiency: number | null;
  rem_hours: number | null;
  deep_sleep_hours: number | null;
  light_sleep_hours: number | null;
  day_strain: number | null;
  calories_burned: number | null;
  // Enriched (joined from raw DB)
  awake_hours?: number | null;
  sleep_consistency?: number | null;
  respiratory_rate?: number | null;
  sleep_cycle_count?: number | null;
  disturbance_count?: number | null;
  sleep_baseline_hours?: number | null;
  sleep_debt_hours?: number | null;
  sleep_strain_need_hours?: number | null;
  bedtime?: string | null;
  waketime?: string | null;
}

export interface BloodPanel {
  id: number;
  panel_date: string;
  lab_name: string | null;
  notes: string | null;
  source_filename: string | null;
  created_at: number;
  markers: BloodMarker[];
}

export interface BloodMarker {
  id: number;
  panel_id: number;
  marker_name: string;
  value: number | null;
  unit: string | null;
  ref_low: number | null;
  ref_high: number | null;
  status: string;
}

export interface Supplement {
  id: number;
  name: string;
  active_ingredient: string | null;
  brand: string | null;
  dose_mg: number | null;
  dose_unit: string;
  form: string | null;
  amazon_asin: string | null;
  default_lag_hours: number;
  notes: string | null;
  created_at: number;
  last_taken_at?: string | null;
  total_logs?: number;
}

export interface SupplementLog {
  id: number;
  supplement_id: number;
  taken_at: string;
  dose_mg: number | null;
  dose_unit: string | null;
  notes: string | null;
  source: string;
  intake_start: string | null;
  intake_end: string | null;
  duration_days: number | null;
  is_period: number;
  amazon_order_id: string | null;
  created_at: number;
  supplement_name?: string;
}

export interface SupplementCorrelation {
  name: string;
  lag_hours: number;
  correlation_recovery: number;
  correlation_hrv: number | null;
  strength: string;
  direction: string;
  avg_recovery_with: number;
  avg_recovery_without: number;
  recovery_delta: number;
  data_points: number;
  total_days: number;
  ci_low: number | null;
  ci_high: number | null;
  significant: boolean;
  adjusted: boolean;  // true = partial correlation (sleep+strain controlled)
}

export interface SupplementsData {
  supplements: Supplement[];
  recent_logs: (SupplementLog & { supplement_name: string })[];
}

export interface WhoopData {
  profile: { first_name: string; last_name: string; email: string; height_meter: number; weight_kilogram: number; max_heart_rate: number } | null;
  recovery: RecoveryRow[];
  sleep: SleepRow[];
  workouts: WorkoutRow[];
  cycles: CycleRow[];
  daily: DailyRow[];
  sourceSwitches: SourceSwitch[];
  recoveryMode: RecoveryMode;
  biohubRecoveryVersion: string;
  bloodPanels: BloodPanel[];
  stats: {
    avgRecovery: number | null;
    avgHRV: number | null;
    avgRestingHR: number | null;
    avgSleepPerformance: number | null;
    avgSleepHours: number | null;
    avgDayStrain: number | null;
    totalWorkouts: number;
    totalDays: number;
    dateRange: { from: string; to: string } | null;
  };
}

function openDb(path: string, readonly = true): Database.Database | null {
  if (!fs.existsSync(path)) return null;
  try {
    return new Database(path, { readonly });
  } catch (e) {
    console.error(`[whoop] Failed to open ${path}:`, e);
    return null;
  }
}

export function getWhoopData(): WhoopData {
  const empty: WhoopData = {
    profile: null, recovery: [], sleep: [], workouts: [], cycles: [], daily: [], sourceSwitches: [], recoveryMode: 'vendor', biohubRecoveryVersion: BIOHUB_RECOVERY_VERSION, bloodPanels: [],
    stats: { avgRecovery: null, avgHRV: null, avgRestingHR: null, avgSleepPerformance: null, avgSleepHours: null, avgDayStrain: null, totalWorkouts: 0, totalDays: 0, dateRange: null },
  };

  // ─── Raw Whoop API DB (recovery, sleep, workouts, cycles) ───
  const whoopDb = openDb(WHOOP_DB);
  let recovery: RecoveryRow[] = [];
  let sleep: SleepRow[] = [];
  let workouts: WorkoutRow[] = [];
  let cycles: CycleRow[] = [];
  let profile: WhoopData['profile'] = null;

  // Maps for enriching DailyRow
  const sleepByDate = new Map<string, SleepRow>();
  const cyclesByDate = new Map<string, CycleRow>();

  if (whoopDb) {
    try {
      const p = whoopDb.prepare('SELECT * FROM user_profile LIMIT 1').get() as any;
      const b = whoopDb.prepare('SELECT * FROM body_measurements LIMIT 1').get() as any;
      if (p && b) {
        profile = { first_name: p.first_name, last_name: p.last_name, email: p.email, height_meter: b.height_meter, weight_kilogram: b.weight_kilogram, max_heart_rate: b.max_heart_rate };
      }

      // Pull more recovery columns
      recovery = whoopDb.prepare(`
        SELECT cycle_id, created_at, score_state, recovery_score, resting_heart_rate, hrv_rmssd_milli, spo2_percentage, skin_temp_celsius
        FROM recovery_data WHERE score_state = 'SCORED' ORDER BY created_at DESC LIMIT 180
      `).all() as RecoveryRow[];

      // Detect column names
      const sleepCols = (whoopDb.prepare("PRAGMA table_info(sleep_data)").all() as any[]).map(c => c.name);
      const sleepFields: string[] = ['id', 'created_at', 'nap', 'score_state'];
      const sleepOptional = [
        'start_time', 'end_time',
        'sleep_performance_percentage', 'sleep_efficiency_percentage', 'sleep_consistency_percentage',
        'total_in_bed_time_milli', 'total_rem_sleep_time_milli', 'total_slow_wave_sleep_time_milli',
        'total_light_sleep_time_milli', 'total_awake_time_milli',
        'baseline_milli', 'need_from_sleep_debt_milli', 'need_from_recent_strain_milli', 'need_from_recent_nap_milli',
        'respiratory_rate', 'sleep_cycle_count', 'disturbance_count',
      ];
      sleepOptional.forEach(c => { if (sleepCols.includes(c)) sleepFields.push(c); });
      sleep = whoopDb.prepare(
        `SELECT ${sleepFields.join(', ')} FROM sleep_data WHERE score_state = 'SCORED' AND nap = 0 ORDER BY created_at DESC LIMIT 180`
      ).all() as SleepRow[];

      const workoutCols = (whoopDb.prepare("PRAGMA table_info(workout_data)").all() as any[]).map(c => c.name);
      const wFields: string[] = ['id', 'created_at', 'sport_name', 'score_state'];
      const wOptional = [
        'start_time', 'end_time',
        'strain', 'average_heart_rate', 'max_heart_rate', 'kilojoule', 'distance_meter', 'altitude_gain_meter',
        'zone_zero_milli', 'zone_one_milli', 'zone_two_milli', 'zone_three_milli', 'zone_four_milli', 'zone_five_milli',
      ];
      wOptional.forEach(c => { if (workoutCols.includes(c)) wFields.push(c); });
      workouts = whoopDb.prepare(`SELECT ${wFields.join(', ')} FROM workout_data ORDER BY created_at DESC LIMIT 180`).all() as WorkoutRow[];

      // Cycles (day strain comes from here)
      cycles = whoopDb.prepare(`
        SELECT id, created_at, start_time, end_time, strain, kilojoule, average_heart_rate, max_heart_rate
        FROM cycles_data WHERE score_state = 'SCORED' ORDER BY created_at DESC LIMIT 180
      `).all() as CycleRow[];

      // Build date-keyed maps for daily enrichment.
      // Sleep is keyed by end_time's date (when user woke up = which calendar day).
      for (const s of sleep) {
        const dateKey = (s.end_time ?? s.created_at ?? '').slice(0, 10);
        if (dateKey && !sleepByDate.has(dateKey)) sleepByDate.set(dateKey, s);
      }
      // Cycles keyed by start_time's date (= the actual day)
      for (const c of cycles) {
        const dateKey = (c.start_time ?? c.created_at ?? '').slice(0, 10);
        if (dateKey && !cyclesByDate.has(dateKey)) cyclesByDate.set(dateKey, c);
      }

      whoopDb.close();
    } catch (e) {
      console.error('[whoop] Error reading whoop DB:', e);
      try { whoopDb.close(); } catch {}
    }
  }

  // ─── Mission Control DB (daily aggregates, blood panels) ───
  let daily: DailyRow[] = [];
  let sourceSwitches: SourceSwitch[] = [];
  let recoveryMode: RecoveryMode = 'vendor';
  let primary = new Map<string, string>();
  let bloodPanels: BloodPanel[] = [];
  const mcDb = openDb(MC_DB);

  if (mcDb) {
    try {
      const tables = (mcDb.prepare("SELECT name FROM sqlite_master WHERE type='table'").all() as any[]).map(t => t.name);

      if (tables.includes('daily_metrics')) {
        // daily_metrics is source-agnostic and can hold several rows per date.
        // Scores come from one source per date (see source-merge.ts);
        // steps/calories/active minutes fill across sources.
        const rows = mcDb.prepare('SELECT * FROM daily_metrics').all() as (DailyRow & { source: string })[];
        primary = primaryByDate(rows);
        sourceSwitches = switchesFromPrimary(primary);
        recoveryMode = pickRecoveryMode(rows, primary);
        const scores = biohubRecoveryBySource(rows);
        const merged = mergeDaily(rows, undefined, primary).map(d => ({ ...d, vendor_recovery: d.recovery_score }));
        daily = attachBiohubRecovery(merged, scores) as DailyRow[];
      }

      if (tables.includes('blood_panels')) {
        const panels = mcDb.prepare('SELECT id, panel_date, lab_name, notes, source_filename, created_at FROM blood_panels ORDER BY panel_date DESC').all() as any[];
        const hasMarkers = tables.includes('blood_markers');
        bloodPanels = panels.map(p => ({
          ...p,
          markers: hasMarkers ? mcDb.prepare('SELECT * FROM blood_markers WHERE panel_id = ? ORDER BY marker_name').all(p.id) as BloodMarker[] : [],
        }));
      }

      mcDb.close();
    } catch (e) {
      console.error('[whoop] Error reading MC DB:', e);
      try { mcDb.close(); } catch {}
    }
  }

  // ─── Enrich daily rows with raw-DB fields ───────
  applyWhoopRawEnrichment(daily, sleepByDate, cyclesByDate);

  // ─── Continue WHOOP-raw-bound data from OpenStrap (skipped if no raw DB) ───
  const osDb = openDb(OPENSTRAP_DB);
  if (osDb) {
    // Bedtime/waketime + respiratory rate on OpenStrap-scored rows.
    try {
      const osSleep = osDb.prepare('SELECT date, start_ts, end_ts FROM os_sleep').all() as OsSleepSeg[];
      const osResp = osDb.prepare('SELECT date, resp_rate FROM os_daily').all() as OsDailyResp[];
      sleepFromOpenStrap(daily, osSleep, osResp);
    } catch (e) {
      console.error('[whoop] Error reading OpenStrap sleep:', e);
    }
  }
  // Vendor mode: WHOOP raw recovery only covers WHOOP-primary dates (date =
  // created_at's UTC date, like the sleep/cycle maps); other dates come from the
  // daily timeline. Biohub mode: the whole array comes from the daily timeline
  // so it never mixes WHOOP's scale with the biohub one. Sorted newest first.
  recovery = combineRecovery(daily, recovery, recoveryMode);
  const osDates = new Set(daily.filter(d => d.primary_source === 'openstrap').map(d => d.date));
  if (osDb && osDates.size) {
    try {
      const minOs = Array.from(osDates).sort()[0];
      const osRows = (osDb.prepare(
        `SELECT local_date, start_ts, end_ts, type, strain, calories, max_hr, zone_min_json
         FROM os_workouts WHERE local_date >= ? ORDER BY start_ts DESC`
      ).all(minOs) as (OsWorkout & { local_date: string })[]).filter(w => osDates.has(w.local_date));
      workouts = [...workoutsFromOpenStrap(osRows), ...workouts];
    } catch (e) {
      console.error('[whoop] Error reading OpenStrap workouts:', e);
    }
  }
  if (osDb) { try { osDb.close(); } catch {} }

  // ─── Compute stats from daily data (larger dataset) ───
  // Averages: current source only; dateRange: all merged days.
  const { avgRecovery, avgHRV, avgRestingHR, avgSleepPerformance, avgSleepHours, avgDayStrain, dateRange } =
    summarizeDaily(
      daily.map(d => ({ ...d, recovery_score: shownRecovery({ recovery_score: d.recovery_score, biohub_recovery: d.biohub_recovery }, recoveryMode) })),
      sourceSwitches,
      recoveryMode === 'biohub' ? [] : recovery,
    );

  return {
    profile,
    recovery,
    sleep,
    workouts,
    cycles,
    daily,
    sourceSwitches,
    recoveryMode,
    biohubRecoveryVersion: BIOHUB_RECOVERY_VERSION,
    bloodPanels,
    stats: {
      avgRecovery,
      avgHRV,
      avgRestingHR,
      avgSleepPerformance,
      avgSleepHours,
      avgDayStrain,
      totalWorkouts: workouts.length,
      totalDays: daily.length,
      dateRange,
    },
  };
}
