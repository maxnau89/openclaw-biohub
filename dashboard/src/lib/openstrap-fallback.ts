// After a switch away from WHOOP the WHOOP-raw-bound arrays (recovery,
// workouts) would go stale. These helpers continue them from the daily timeline
// and OpenStrap data.
import type { DailyRow, RecoveryRow, WorkoutRow } from '@/lib/whoop';
import { shownRecovery, type RecoveryMode } from './recovery-mode';

export interface OsWorkout {
  start_ts: number; // epoch seconds
  end_ts: number | null;
  type: string | null;
  strain: number | null; // Edge's own 0-21 scale, passed through unscaled
  calories: number | null;
  max_hr: number | null;
  zone_min_json?: string | null;
}

function dayIndex(date: string): number {
  return Math.floor(new Date(date + 'T00:00:00Z').getTime() / 86_400_000);
}

// Rows for every date that has a shown score, newest first. In vendor mode
// WHOOP-primary dates are skipped (they come from the raw WHOOP recovery
// table); in biohub mode all dates are emitted so the series is one scale.
export function recoveryFromDaily(daily: DailyRow[], mode: RecoveryMode): RecoveryRow[] {
  return daily
    .filter(d => (mode === 'biohub' || d.primary_source !== 'whoop') && shownRecovery(d, mode) != null)
    .sort((a, b) => (a.date < b.date ? 1 : a.date > b.date ? -1 : 0))
    .map(d => ({
      cycle_id: -dayIndex(d.date),
      created_at: d.date + 'T08:00:00Z',
      score_state: 'SCORED',
      recovery_score: shownRecovery(d, mode),
      resting_heart_rate: d.resting_hr,
      hrv_rmssd_milli: d.hrv_ms,
      spo2_percentage: d.spo2,
      skin_temp_celsius: d.skin_temp_c,
    }));
}

// The page's recovery array, newest first (recovery[0] is the hero "latest").
// Biohub mode: entirely from the daily timeline (one scale). Vendor mode with
// any non-WHOOP primary date: timeline rows for those dates plus WHOOP raw rows
// for WHOOP-primary dates (date = created_at's UTC date). Otherwise WHOOP raw.
export function combineRecovery(daily: DailyRow[], whoopRaw: RecoveryRow[], mode: RecoveryMode): RecoveryRow[] {
  let out: RecoveryRow[];
  if (mode === 'biohub') {
    out = recoveryFromDaily(daily, mode);
  } else if (daily.some(d => d.primary_source !== 'whoop')) {
    const whoopDates = new Set(daily.filter(d => d.primary_source === 'whoop').map(d => d.date));
    out = [
      ...recoveryFromDaily(daily, mode),
      ...whoopRaw.filter(r => whoopDates.has(r.created_at.slice(0, 10))),
    ];
  } else {
    out = [...whoopRaw];
  }
  const t = (r: RecoveryRow) => Date.parse(r.created_at) || 0;
  return out.sort((a, b) => t(b) - t(a));
}

const ZONE_KEYS = [
  'zone_zero_milli', 'zone_one_milli', 'zone_two_milli',
  'zone_three_milli', 'zone_four_milli', 'zone_five_milli',
] as const;

// Edge emits zone_min_json as a JSON list of minutes in Z1..Z5 (5 elements),
// or [] when there is no HR. A 6-element list is read as Z0..Z5 and an object
// keyed 0..5 is accepted defensively.
function parseZones(raw: string | null | undefined): Partial<Record<(typeof ZONE_KEYS)[number], number>> {
  if (!raw) return {};
  let v: unknown;
  try { v = JSON.parse(raw); } catch { return {}; }
  const out: Partial<Record<(typeof ZONE_KEYS)[number], number>> = {};
  const set = (zone: number, minutes: unknown) => {
    if (zone < 0 || zone > 5 || typeof minutes !== 'number' || !Number.isFinite(minutes)) return;
    out[ZONE_KEYS[zone]] = Math.round(minutes * 60000);
  };
  if (Array.isArray(v)) {
    if (v.length === 0) return {};
    const offset = v.length === 5 ? 1 : 0;
    v.forEach((m, i) => set(i + offset, m));
  } else if (v && typeof v === 'object') {
    for (const [k, m] of Object.entries(v as Record<string, unknown>)) set(Number(k), m);
  }
  return out;
}

const iso = (sec: number) => new Date(sec * 1000).toISOString();

export function workoutsFromOpenStrap(rows: OsWorkout[]): WorkoutRow[] {
  return rows.map(r => ({
    id: 'os-' + r.start_ts,
    created_at: iso(r.start_ts),
    start_time: iso(r.start_ts),
    end_time: r.end_ts != null ? iso(r.end_ts) : null,
    sport_name: r.type ?? 'Workout',
    strain: r.strain,
    average_heart_rate: null,
    max_heart_rate: r.max_hr,
    kilojoule: r.calories != null ? r.calories * 4.184 : null,
    ...parseZones(r.zone_min_json),
  }));
}

export interface OsSleepSeg { date: string; start_ts: number | string | null; end_ts: number | string | null }
export interface OsDailyResp { date: string; resp_rate: number | null }

// Continue bedtime/waketime (min start / max end of the night's segments,
// epoch seconds -> ISO like WHOOP's start_time/end_time) and respiratory
// rate on rows scored by OpenStrap.
export function sleepFromOpenStrap(daily: DailyRow[], sleep: OsSleepSeg[], resp: OsDailyResp[]): void {
  const nights = new Map<string, { start: number | null; end: number | null }>();
  const num = (v: number | string | null) => {
    if (v == null || v === '') return null;
    const n = Number(v);
    return Number.isFinite(n) ? n : null;
  };
  for (const s of sleep) {
    const n = nights.get(s.date) ?? { start: null, end: null };
    const a = num(s.start_ts), b = num(s.end_ts);
    if (a != null && (n.start == null || a < n.start)) n.start = a;
    if (b != null && (n.end == null || b > n.end)) n.end = b;
    nights.set(s.date, n);
  }
  const rr = new Map(resp.map(r => [r.date, r.resp_rate]));
  for (const d of daily) {
    if (d.primary_source !== 'openstrap') continue;
    const n = nights.get(d.date);
    if (n) {
      d.bedtime = n.start != null ? iso(n.start) : null;
      d.waketime = n.end != null ? iso(n.end) : null;
    }
    const r = rr.get(d.date);
    if (r != null) d.respiratory_rate = r;
  }
}
