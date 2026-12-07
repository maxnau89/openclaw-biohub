// Single-switch-date merge of daily_metrics rows from several sources.
// Score fields come from exactly one source on each side of the switch date;
// non-score fields (steps, ...) fill field-by-field across sources.

export const SCORE_FIELDS: readonly string[] = [
  'recovery_score', 'hrv_ms', 'resting_hr', 'day_strain', 'sleep_performance',
  'sleep_hours', 'sleep_efficiency', 'rem_hours', 'deep_sleep_hours',
  'light_sleep_hours', 'spo2', 'skin_temp_c',
];

export const FILL_FIELDS: readonly string[] = ['steps', 'calories_burned', 'active_minutes'];

export interface SourceSwitch { date: string; from: string; to: string }

export function sourceLabel(source: string): string {
  if (source === 'whoop') return 'WHOOP';
  if (source === 'openstrap') return 'OpenStrap';
  return source;
}

export function switchLabel(sw: SourceSwitch): string {
  return `${sourceLabel(sw.from)} → ${sourceLabel(sw.to)}`;
}

export function sourceRank(source: string): number {
  if (source === 'whoop') return 0;
  if (source === 'openstrap') return 1;
  return 2;
}

function compareSources(a: string, b: string): number {
  return sourceRank(a) - sourceRank(b) || (a < b ? -1 : a > b ? 1 : 0);
}

function nextDay(date: string): string {
  const d = new Date(date + 'T00:00:00Z');
  d.setUTCDate(d.getUTCDate() + 1);
  return d.toISOString().slice(0, 10);
}

// A switch is only declared once the best-ranked source has been silent for
// this many days while another source kept scoring (sync lag is not a switch).
export const SWITCH_MIN_SILENT_DAYS = 3;

function daysBetween(a: string, b: string): number {
  return Math.round((Date.parse(b + 'T00:00:00Z') - Date.parse(a + 'T00:00:00Z')) / 86_400_000);
}

function lastDates(scored: { source: string; date: string }[]): Map<string, string> {
  const last = new Map<string, string>();
  for (const r of scored) if (r.date > (last.get(r.source) ?? '')) last.set(r.source, r.date);
  return last;
}

export function findSwitch(
  rows: { source: string; date: string; recovery_score: number | null }[],
): SourceSwitch | null {
  const scored = rows.filter(r => r.recovery_score != null);
  const sources = Array.from(new Set(scored.map(r => r.source))).sort(compareSources);
  if (sources.length === 0) return null;
  const from = sources[0];
  const last = lastDates(scored);
  const lastFrom = last.get(from)!;
  const to = sources
    .filter(s => s !== from && daysBetween(lastFrom, last.get(s)!) >= SWITCH_MIN_SILENT_DAYS)[0];
  if (!to) return null;
  return { date: nextDay(lastFrom), from, to };
}

export function mergeDaily<T extends { source: string; date: string }>(
  rows: T[],
  sw: SourceSwitch | null,
): (T & { primary_source: string })[] {
  const byDate = new Map<string, T[]>();
  for (const r of rows) {
    const list = byDate.get(r.date);
    if (list) list.push(r); else byDate.set(r.date, [r]);
  }
  // No switch: scores come from the best-ranked source with any scored
  // recovery anywhere; only if none has one, fall back per date.
  const isScored = (r: T) => (r as Record<string, unknown>).recovery_score != null;
  const scoredRows = rows.filter(isScored);
  const scoredSources = Array.from(new Set(scoredRows.map(r => r.source))).sort(compareSources);
  const globalScoring = scoredSources[0] ?? null;
  // Before the primary source's first scored day, history belongs to
  // whichever source scored then (e.g. Oura years before WHOOP).
  const primary = sw ? sw.from : globalScoring;
  const firstPrimary = primary
    ? scoredRows.filter(r => r.source === primary).reduce((m, r) => (m === '' || r.date < m ? r.date : m), '')
    : '';
  const out: (T & { primary_source: string })[] = [];
  for (const [date, list] of byDate) {
    const ranked = [...list].sort((a, b) => compareSources(a.source, b.source));
    const scoring = date < firstPrimary
      ? (ranked.find(isScored) ?? ranked[0]).source
      : sw ? (date < sw.date ? sw.from : sw.to) : (globalScoring ?? ranked[0].source);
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

// Averages cover only the current source (from the switch on); the date
// range covers every merged day.
export function summarizeDaily(
  daily: StatRow[],
  sw: SourceSwitch | null,
  recoveryFallback: { recovery_score: number | null }[] = [],
): DailyStats {
  const source = sw ? daily.filter(d => d.date >= sw.date) : daily;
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
