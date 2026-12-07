// Device-independent biohub Recovery v1: each day's HRV, resting HR and sleep
// are z-scored against the same source's own d-30..d-1 baseline.

export const BIOHUB_RECOVERY_VERSION = 'v1';
export const BIOHUB_WEIGHTS = { hrv: 0.5, rhr: 0.3, sleep: 0.2 };
export const BIOHUB_MIN_BASELINE = 4;
export const BIOHUB_WINDOW_DAYS = 30;

const SD_FLOOR = { hrv: 0.08, rhr: 1.5, sleep: 0.5 };
const Z_CLAMP = 3;

export interface ScoreInput {
  source: string;
  date: string;
  hrv_ms: number | null;
  resting_hr: number | null;
  sleep_hours: number | null;
}

// Standard normal CDF via Abramowitz-Stegun 7.1.26 erf (|error| < 1.5e-7).
export function normalCdf(z: number): number {
  const x = Math.abs(z) / Math.SQRT2;
  const t = 1 / (1 + 0.3275911 * x);
  const poly = ((((1.061405429 * t - 1.453152027) * t + 1.421413741) * t - 0.284496736) * t + 0.254829592) * t;
  const erf = 1 - poly * Math.exp(-x * x);
  return z >= 0 ? 0.5 * (1 + erf) : 0.5 * (1 - erf);
}

function dayNumber(date: string): number {
  return Math.floor(Date.parse(date + 'T00:00:00Z') / 86_400_000);
}

function meanSd(xs: number[]): { mean: number; sd: number } {
  const mean = xs.reduce((a, b) => a + b, 0) / xs.length;
  const sd = Math.sqrt(xs.reduce((a, b) => a + (b - mean) ** 2, 0) / (xs.length - 1));
  return { mean, sd };
}

const validHrv = (r: ScoreInput): r is ScoreInput & { hrv_ms: number } => r.hrv_ms != null && r.hrv_ms > 0;

function scoreDay(row: ScoreInput, window: ScoreInput[]): number | null {
  if (!validHrv(row) || row.resting_hr == null) return null;

  const hrvBase = window.filter(validHrv).map(r => Math.log(r.hrv_ms));
  const rhrBase = window.flatMap(r => (r.resting_hr != null ? [r.resting_hr] : []));
  if (hrvBase.length < BIOHUB_MIN_BASELINE || rhrBase.length < BIOHUB_MIN_BASELINE) return null;

  const h = meanSd(hrvBase);
  const r = meanSd(rhrBase);
  const zHrv = (Math.log(row.hrv_ms) - h.mean) / Math.max(h.sd, SD_FLOOR.hrv);
  const zRhr = (r.mean - row.resting_hr) / Math.max(r.sd, SD_FLOOR.rhr);

  let weighted = BIOHUB_WEIGHTS.hrv * zHrv + BIOHUB_WEIGHTS.rhr * zRhr;
  let weightSum = BIOHUB_WEIGHTS.hrv + BIOHUB_WEIGHTS.rhr;

  const sleepBase = window.flatMap(w => (w.sleep_hours != null ? [w.sleep_hours] : []));
  if (row.sleep_hours != null && sleepBase.length >= BIOHUB_MIN_BASELINE) {
    const s = meanSd(sleepBase);
    weighted += BIOHUB_WEIGHTS.sleep * ((row.sleep_hours - s.mean) / Math.max(s.sd, SD_FLOOR.sleep));
    weightSum += BIOHUB_WEIGHTS.sleep;
  }

  const z = Math.max(-Z_CLAMP, Math.min(Z_CLAMP, weighted / weightSum));
  return Math.round(100 * normalCdf(z));
}

// source -> date -> score; only dates that received a score are present.
// Per source, rows without any baseline field are dropped, day numbers are
// computed once, and the d-30..d-1 window is a two-pointer slice of the
// date-sorted rows.
export function biohubRecoveryBySource(rows: ScoreInput[]): Map<string, Map<string, number>> {
  const bySource = new Map<string, ScoreInput[]>();
  for (const row of rows) {
    if (row.hrv_ms == null && row.resting_hr == null && row.sleep_hours == null) continue;
    const list = bySource.get(row.source);
    if (list) list.push(row); else bySource.set(row.source, [row]);
  }

  const out = new Map<string, Map<string, number>>();
  for (const [source, list] of bySource) {
    const sorted = [...list].sort((a, b) => (a.date < b.date ? -1 : a.date > b.date ? 1 : 0));
    const days = sorted.map(r => dayNumber(r.date));
    const scores = new Map<string, number>();
    let lo = 0;
    let hi = 0;
    for (let i = 0; i < sorted.length; i++) {
      const d = days[i];
      while (lo < sorted.length && days[lo] < d - BIOHUB_WINDOW_DAYS) lo++;
      while (hi < sorted.length && days[hi] < d) hi++;
      const score = scoreDay(sorted[i], sorted.slice(lo, hi));
      if (score != null) scores.set(sorted[i].date, score);
    }
    out.set(source, scores);
  }
  return out;
}
