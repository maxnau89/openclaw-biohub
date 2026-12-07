// Segment-timeline merge of daily_metrics rows from several sources.
// Score fields come from exactly one source (the date's primary) per day;
// non-score fields (steps, ...) fill field-by-field across sources.

export const SCORE_FIELDS: readonly string[] = [
  'recovery_score', 'hrv_ms', 'resting_hr', 'day_strain', 'sleep_performance',
  'sleep_hours', 'sleep_efficiency', 'rem_hours', 'deep_sleep_hours',
  'light_sleep_hours', 'spo2', 'skin_temp_c',
];

export const FILL_FIELDS: readonly string[] = ['steps', 'calories_burned', 'active_minutes'];

export interface SourceSwitch { date: string; from: string; to: string }

const LABELS: Record<string, string> = {
  whoop: 'WHOOP', oura: 'Oura', openstrap: 'OpenStrap', garmin: 'Garmin',
  fitbit: 'Fitbit', 'apple-health': 'Apple Health', libre: 'Libre',
};

export function sourceLabel(source: string): string {
  return LABELS[source] ?? source;
}

export function switchLabel(sw: SourceSwitch): string {
  return `${sourceLabel(sw.from)} → ${sourceLabel(sw.to)}`;
}

const DEFAULT_ORDER: readonly string[] = [
  'whoop', 'oura', 'openstrap', 'garmin', 'fitbit', 'apple-health', 'libre',
];

export function parsePriority(raw: string | undefined): string[] {
  return (raw ?? '').split(',').map(s => s.trim().toLowerCase()).filter(Boolean);
}

// Server-side env override; client components fall back to the default rank.
function envPriority(): string[] {
  return typeof process !== 'undefined' ? parsePriority(process.env?.BIOHUB_SOURCE_PRIORITY) : [];
}

export function sourceRank(source: string, priority: string[] = envPriority()): number {
  const listed = priority.indexOf(source);
  if (listed >= 0) return listed;
  const def = DEFAULT_ORDER.indexOf(source);
  return priority.length + (def >= 0 ? def : DEFAULT_ORDER.length);
}

function compareSources(a: string, b: string, priority: string[]): number {
  return sourceRank(a, priority) - sourceRank(b, priority) || (a < b ? -1 : a > b ? 1 : 0);
}

// Gaps up to this many days inside a source's data are bridged, and a source
// whose data ends within this many days of the newest date is still active
// (sync lag / charging gaps are not a switch).
export const SWITCH_MIN_SILENT_DAYS = 3;

function daysBetween(a: string, b: string): number {
  return Math.round((Date.parse(b + 'T00:00:00Z') - Date.parse(a + 'T00:00:00Z')) / 86_400_000);
}

type CoreRow = { source: string; date: string; recovery_score: number | null; hrv_ms?: number | null };

interface Interval { from: string; to: string }

function buildIntervals(rows: CoreRow[]): Map<string, Interval[]> {
  const newest = rows.reduce((m, r) => (r.date > m ? r.date : m), '');
  const datesBySource = new Map<string, string[]>();
  for (const r of rows) {
    if (r.hrv_ms == null && r.recovery_score == null) continue;
    const list = datesBySource.get(r.source);
    if (list) list.push(r.date); else datesBySource.set(r.source, [r.date]);
  }
  const out = new Map<string, Interval[]>();
  for (const [source, dates] of datesBySource) {
    const sorted = Array.from(new Set(dates)).sort();
    const intervals: Interval[] = [];
    for (const d of sorted) {
      const last = intervals[intervals.length - 1];
      if (last && daysBetween(last.to, d) <= SWITCH_MIN_SILENT_DAYS) last.to = d;
      else intervals.push({ from: d, to: d });
    }
    const tail = intervals[intervals.length - 1];
    if (daysBetween(tail.to, newest) < SWITCH_MIN_SILENT_DAYS) tail.to = newest;
    out.set(source, intervals);
  }
  return out;
}

// A segment of primary B that sits between two segments of the SAME primary A
// (A -> B -> A) and spans fewer than this many days is absorbed into A: those
// dates keep A as primary (A's scores if it has a row, else null) and neither
// switch is emitted. Maintainer to confirm.
export const EXCURSION_MAX_DAYS = 7;

interface Run { source: string; dates: string[] }

function toRuns(primary: [string, string][]): Run[] {
  const runs: Run[] = [];
  for (const [date, source] of primary) {
    const last = runs[runs.length - 1];
    if (last && last.source === source) last.dates.push(date);
    else runs.push({ source, dates: [date] });
  }
  return runs;
}

function absorbExcursions(runs: Run[]): Run[] {
  let changed = true;
  while (changed) {
    changed = false;
    for (let i = 1; i + 1 < runs.length; i++) {
      const prev = runs[i - 1], cur = runs[i], next = runs[i + 1];
      if (prev.source !== next.source) continue;
      if (daysBetween(cur.dates[0], next.dates[0]) >= EXCURSION_MAX_DAYS) continue;
      prev.dates.push(...cur.dates, ...next.dates);
      runs.splice(i, 2);
      changed = true;
      break;
    }
  }
  return runs;
}

// date -> primary source. Dates before any source's first coverage are absent.
export function primaryByDate(rows: CoreRow[], priority: string[] = envPriority()): Map<string, string> {
  const intervals = buildIntervals(rows);
  const ranked = Array.from(intervals.keys()).sort((a, b) => compareSources(a, b, priority));
  const dates = Array.from(new Set(rows.map(r => r.date))).sort();
  const raw: [string, string][] = [];
  let prev: string | null = null;
  for (const d of dates) {
    const covering = ranked.find(s => intervals.get(s)!.some(i => i.from <= d && d <= i.to));
    const primary: string | null = covering ?? prev;
    if (primary) { raw.push([d, primary]); prev = primary; }
  }
  const out = new Map<string, string>();
  for (const run of absorbExcursions(toRuns(raw))) {
    for (const d of run.dates) out.set(d, run.source);
  }
  return out;
}

// Switches from a precomputed primaryByDate map (ascending).
export function switchesFromPrimary(primary: Map<string, string>): SourceSwitch[] {
  const switches: SourceSwitch[] = [];
  let prev: string | null = null;
  for (const [date, source] of Array.from(primary).sort((a, b) => (a[0] < b[0] ? -1 : 1))) {
    if (prev && source !== prev) switches.push({ date, from: prev, to: source });
    prev = source;
  }
  return switches;
}

export function findSwitches(rows: CoreRow[], priority: string[] = envPriority()): SourceSwitch[] {
  return switchesFromPrimary(primaryByDate(rows, priority));
}

export function mergeDaily<T extends { source: string; date: string }>(
  rows: T[],
  priority: string[] = envPriority(),
  primaryMap?: Map<string, string>,
): (T & { primary_source: string })[] {
  const byDate = new Map<string, T[]>();
  for (const r of rows) {
    const list = byDate.get(r.date);
    if (list) list.push(r); else byDate.set(r.date, [r]);
  }
  const primary = primaryMap ?? primaryByDate(rows as unknown as CoreRow[], priority);
  const out: (T & { primary_source: string })[] = [];
  for (const [date, list] of byDate) {
    const ranked = [...list].sort((a, b) => compareSources(a.source, b.source, priority));
    const scoring = primary.get(date) ?? ranked[0].source;
    const scoringRow = ranked.find(r => r.source === scoring);
    const merged: Record<string, unknown> = { ...(scoringRow ?? ranked[0]) };
    for (const f of SCORE_FIELDS) merged[f] = scoringRow ? (scoringRow as Record<string, unknown>)[f] ?? null : null;
    const fillOrder = scoringRow ? [scoringRow, ...ranked.filter(r => r !== scoringRow)] : ranked;
    for (const f of FILL_FIELDS) {
      merged[f] = null;
      for (const r of fillOrder) {
        const v = (r as Record<string, unknown>)[f];
        if (v != null) { merged[f] = v; break; }
      }
    }
    merged.source = scoring;
    merged.primary_source = scoring;
    out.push(merged as T & { primary_source: string });
  }
  return out.sort((a, b) => (a.date < b.date ? 1 : a.date > b.date ? -1 : 0));
}

export interface DailyStats {
  avgRecovery: number | null;
  avgHRV: number | null;
  avgRestingHR: number | null;
  avgSleepPerformance: number | null;
  avgSleepHours: number | null;
  avgDayStrain: number | null;
  dateRange: { from: string; to: string } | null;
}

type StatRow = {
  date: string;
  recovery_score: number | null; hrv_ms: number | null; resting_hr: number | null;
  sleep_performance: number | null; sleep_hours: number | null; day_strain: number | null;
};

// Averages cover only the current segment (from the last switch on); the date
// range covers every merged day.
export function summarizeDaily(
  daily: StatRow[],
  switches: SourceSwitch[],
  recoveryFallback: { recovery_score: number | null }[] = [],
): DailyStats {
  const last = switches[switches.length - 1];
  const source = last ? daily.filter(d => d.date >= last.date) : daily;
  const avg = (vals: number[], digits = 0) => {
    if (!vals.length) return null;
    const f = 10 ** digits;
    return Math.round(vals.reduce((s, v) => s + v, 0) / vals.length * f) / f;
  };
  const pick = (k: keyof StatRow, keep: (v: number) => boolean = () => true) =>
    source.map(d => d[k] as number | null).filter((v): v is number => v != null && keep(v));
  const fallback = recoveryFallback.map(r => r.recovery_score).filter((v): v is number => v != null);
  const dates = daily.map(d => d.date).sort();
  return {
    avgRecovery: avg(pick('recovery_score')) ?? avg(fallback),
    avgHRV: avg(pick('hrv_ms'), 1),
    avgRestingHR: avg(pick('resting_hr')),
    avgSleepPerformance: avg(pick('sleep_performance')),
    avgSleepHours: avg(pick('sleep_hours'), 1),
    avgDayStrain: avg(pick('day_strain', v => v > 0), 1),
    dateRange: dates.length ? { from: dates[0], to: dates[dates.length - 1] } : null,
  };
}

// WHOOP raw-DB enrichment (sleep detail, cycle strain). Only applied to rows
// whose scoring source is WHOOP, so post-switch rows never take WHOOP scores.
export interface WhoopSleepRaw {
  total_awake_time_milli?: number | null;
  sleep_consistency_percentage?: number | null;
  respiratory_rate?: number | null;
  sleep_cycle_count?: number | null;
  disturbance_count?: number | null;
  baseline_milli?: number | null;
  need_from_sleep_debt_milli?: number | null;
  need_from_recent_strain_milli?: number | null;
  start_time?: string | null;
  end_time?: string | null;
}

export interface WhoopEnrichable {
  date: string;
  primary_source?: string;
  day_strain: number | null;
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

export function applyWhoopRawEnrichment(
  daily: WhoopEnrichable[],
  sleepByDate: Map<string, WhoopSleepRaw>,
  cyclesByDate: Map<string, { strain: number | null }>,
): void {
  const h = (ms: number | null | undefined) => (ms != null ? ms / 3600000 : null);
  for (const d of daily) {
    if (d.primary_source !== 'whoop') continue;
    const s = sleepByDate.get(d.date);
    if (s) {
      d.awake_hours = h(s.total_awake_time_milli);
      d.sleep_consistency = s.sleep_consistency_percentage ?? null;
      d.respiratory_rate = s.respiratory_rate ?? null;
      d.sleep_cycle_count = s.sleep_cycle_count ?? null;
      d.disturbance_count = s.disturbance_count ?? null;
      d.sleep_baseline_hours = h(s.baseline_milli);
      d.sleep_debt_hours = h(s.need_from_sleep_debt_milli);
      d.sleep_strain_need_hours = h(s.need_from_recent_strain_milli);
      d.bedtime = s.start_time ?? null;
      d.waketime = s.end_time ?? null;
    }
    const c = cyclesByDate.get(d.date);
    if (c && c.strain != null && (d.day_strain == null || d.day_strain < 0.1)) {
      d.day_strain = c.strain;
    }
  }
}

// Chart marker labels: anchor to the left of the line when the marker sits in
// the right 20 % of the chart (otherwise the label clips at the right edge).
export function markerLabelOnLeft(index: number, count: number): boolean {
  return count > 1 && index / (count - 1) > 0.8;
}
