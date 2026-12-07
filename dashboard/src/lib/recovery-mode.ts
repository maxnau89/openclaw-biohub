// Which Recovery number the dashboard shows: the vendor's own (WHOOP, Oura, ...)
// or the biohub-computed score. Segments of the source timeline are judged from
// the first segment whose primary has a vendor recovery_score on; older
// pre-history (e.g. Apple Health HRV before WHOOP) does not count. A trailing
// segment shorter than TRAILING_MIN_DAYS is ignored (stale tail / new device
// still settling). Biohub is used as soon as a judged segment has no vendor
// Recovery, so the series stays comparable; with no vendor score anywhere
// (Garmin-only user) it is biohub. Maintainer to confirm.

export type RecoveryMode = 'vendor' | 'biohub';

export const TRAILING_MIN_DAYS = 7;

function spanDays(from: string, to: string): number {
  return Math.round((Date.parse(to + 'T00:00:00Z') - Date.parse(from + 'T00:00:00Z')) / 86_400_000) + 1;
}

export function pickRecoveryMode(
  rows: { source: string; date: string; recovery_score: number | null }[],
  primary: Map<string, string>,
): RecoveryMode {
  const scored = new Set<string>();
  for (const r of rows) {
    if (r.recovery_score != null) scored.add(r.source + '|' + r.date);
  }
  // Segment = maximal run of consecutive primary dates with the same source.
  const segs: { source: string; from: string; to: string; hasScore: boolean }[] = [];
  for (const date of Array.from(primary.keys()).sort()) {
    const source = primary.get(date)!;
    let seg = segs[segs.length - 1];
    if (!seg || seg.source !== source) {
      seg = { source, from: date, to: date, hasScore: false };
      segs.push(seg);
    }
    seg.to = date;
    if (scored.has(source + '|' + date)) seg.hasScore = true;
  }
  if (!segs.length) return 'vendor';
  const first = segs.findIndex(s => s.hasScore);
  if (first < 0) return 'biohub';
  const judged = segs.slice(first);
  const tail = judged[judged.length - 1];
  if (judged.length > 1 && spanDays(tail.from, tail.to) < TRAILING_MIN_DAYS) judged.pop();
  return judged.every(s => s.hasScore) ? 'vendor' : 'biohub';
}

export function attachBiohubRecovery<T extends { date: string; primary_source: string }>(
  daily: T[],
  scores: Map<string, Map<string, number>>,
): (T & { biohub_recovery: number | null })[] {
  return daily.map(d => ({ ...d, biohub_recovery: scores.get(d.primary_source)?.get(d.date) ?? null }));
}

export function shownRecovery(
  d: { recovery_score: number | null; biohub_recovery: number | null },
  mode: RecoveryMode,
): number | null {
  return mode === 'biohub' ? d.biohub_recovery : d.recovery_score;
}

// Average shown Recovery over the current segment (from the last switch on),
// rounded like summarizeDaily. Used when the page toggle differs from the
// server's recoveryMode.
export function avgShownRecovery(
  daily: { date: string; recovery_score: number | null; biohub_recovery: number | null }[],
  switches: { date: string }[],
  mode: RecoveryMode,
): number | null {
  const last = switches[switches.length - 1];
  const rows = last ? daily.filter(d => d.date >= last.date) : daily;
  const vs = rows.map(d => shownRecovery(d, mode)).filter((v): v is number => v != null);
  return vs.length ? Math.round(vs.reduce((s, v) => s + v, 0) / vs.length) : null;
}
