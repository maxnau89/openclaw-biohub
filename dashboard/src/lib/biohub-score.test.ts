import { describe, it, expect } from 'vitest';
import {
  BIOHUB_RECOVERY_VERSION, BIOHUB_WEIGHTS, BIOHUB_MIN_BASELINE, BIOHUB_WINDOW_DAYS,
  normalCdf, biohubRecoveryBySource, type ScoreInput,
} from './biohub-score';

function day(base: string, offset: number): string {
  const d = new Date(base + 'T00:00:00Z');
  d.setUTCDate(d.getUTCDate() + offset);
  return d.toISOString().slice(0, 10);
}

function series(source: string, n: number, hrv: number, rhr: number | null, sleep: number | null, start = '2027-01-01'): ScoreInput[] {
  return Array.from({ length: n }, (_, i) => ({ source, date: day(start, i), hrv_ms: hrv, resting_hr: rhr, sleep_hours: sleep }));
}

const scoreOf = (rows: ScoreInput[], source: string, date: string) => biohubRecoveryBySource(rows).get(source)?.get(date);

describe('biohub-score', () => {
  it('exports version and constants', () => {
    expect(BIOHUB_RECOVERY_VERSION).toBe('v1');
    expect(BIOHUB_WEIGHTS).toEqual({ hrv: 0.5, rhr: 0.3, sleep: 0.2 });
    expect(BIOHUB_MIN_BASELINE).toBe(4);
    expect(BIOHUB_WINDOW_DAYS).toBe(30);
  });

  it('normalCdf matches known values', () => {
    expect(normalCdf(0)).toBeCloseTo(0.5, 4);
    expect(normalCdf(1)).toBeCloseTo(0.8413, 4);
    expect(normalCdf(-1.96)).toBeCloseTo(0.025, 4);
  });

  it('is calibrating until 4 baseline days exist', () => {
    const rows = series('s', 5, 60, 50, 7);
    const m = biohubRecoveryBySource(rows).get('s')!;
    for (let i = 0; i < 4; i++) expect(m.get(day('2027-01-01', i))).toBeUndefined();
    expect(m.get(day('2027-01-01', 4))).toBe(50);
  });

  it('scores 50 on a day at the baseline means', () => {
    expect(scoreOf(series('s', 10, 60, 50, 7), 's', '2027-01-10')).toBe(50);
  });

  it('scores HRV above baseline with RHR and sleep at mean (sd floor used)', () => {
    const rows = series('s', 8, 60, 50, 7);
    const hrv = 60 * Math.exp(0.04); // ln +0.04 over baseline; baseline sd 0 -> floor 0.08
    rows.push({ source: 's', date: '2027-01-09', hrv_ms: hrv, resting_hr: 50, sleep_hours: 7 });
    const zHrv = 0.04 / 0.08; // 0.5
    const z = 0.5 * zHrv; // 0.25, weights sum 1, other z = 0; not clamped
    expect(scoreOf(rows, 's', '2027-01-09')).toBe(Math.round(100 * normalCdf(z)));
    expect(scoreOf(rows, 's', '2027-01-09')).toBe(60);
  });

  it('uses sample sd (n-1) above the floor', () => {
    const base = [50, 70, 50, 70]; // ln values; sample sd well above 0.08
    const rows: ScoreInput[] = base.map((h, i) => ({ source: 's', date: day('2027-01-01', i), hrv_ms: h, resting_hr: 50, sleep_hours: 7 }));
    rows.push({ source: 's', date: '2027-01-05', hrv_ms: 70, resting_hr: 50, sleep_hours: 7 });
    const ln = base.map(Math.log);
    const mean = ln.reduce((a, b) => a + b, 0) / 4;
    const sd = Math.sqrt(ln.reduce((a, b) => a + (b - mean) ** 2, 0) / 3);
    const zHrv = (Math.log(70) - mean) / Math.max(sd, 0.08);
    expect(scoreOf(rows, 's', '2027-01-05')).toBe(Math.round(100 * normalCdf(0.5 * zHrv)));
  });

  it('renormalises weights when today has no sleep', () => {
    const rows = series('s', 8, 60, 50, 7);
    rows.push({ source: 's', date: '2027-01-09', hrv_ms: 60 * Math.exp(0.16), resting_hr: 47, sleep_hours: null });
    const zH = 0.16 / 0.08;
    const zR = (50 - 47) / 1.5;
    const z = (0.5 * zH + 0.3 * zR) / 0.8;
    expect(scoreOf(rows, 's', '2027-01-09')).toBe(Math.round(100 * normalCdf(z)));
  });

  it('drops the sleep term with fewer than 4 sleep baseline points', () => {
    const rows = series('s', 8, 60, 50, null);
    rows.push({ source: 's', date: '2027-01-09', hrv_ms: 60, resting_hr: 50, sleep_hours: 9 });
    expect(scoreOf(rows, 's', '2027-01-09')).toBe(50);
  });

  it('gives no score when RHR is null, and never NaN', () => {
    const rows = series('s', 8, 60, 50, 7);
    rows.push({ source: 's', date: '2027-01-09', hrv_ms: 60, resting_hr: null, sleep_hours: 7 });
    rows.push({ source: 's', date: '2027-01-10', hrv_ms: 0, resting_hr: 50, sleep_hours: 7 });
    const m = biohubRecoveryBySource(rows).get('s')!;
    expect(m.has('2027-01-09')).toBe(false);
    expect(m.has('2027-01-10')).toBe(false);
    for (const v of m.values()) expect(Number.isNaN(v)).toBe(false);
  });

  it('clamps extreme values into 0..100', () => {
    const hi = series('s', 8, 60, 50, 7);
    hi.push({ source: 's', date: '2027-01-09', hrv_ms: 6000, resting_hr: 20, sleep_hours: 14 });
    expect(scoreOf(hi, 's', '2027-01-09')).toBe(Math.round(100 * normalCdf(3)));
    const lo = series('s', 8, 60, 50, 7);
    lo.push({ source: 's', date: '2027-01-09', hrv_ms: 0.6, resting_hr: 120, sleep_hours: 0 });
    const v = scoreOf(lo, 's', '2027-01-09')!;
    expect(v).toBe(Math.round(100 * normalCdf(-3)));
    expect(v).toBeGreaterThanOrEqual(0);
  });

  it('baselines are per source', () => {
    const rows = [...series('a', 8, 40, 50, 7), ...series('b', 8, 120, 50, 7)];
    expect(scoreOf(rows, 'a', '2027-01-08')).toBe(50);
    expect(scoreOf(rows, 'b', '2027-01-08')).toBe(50);
  });

  it('baseline only uses d-30..d-1', () => {
    // 4 old points exactly 31 days before target, nothing in the window -> calibrating
    const old = series('s', 4, 60, 50, 7, '2027-01-01'); // Jan 1-4
    const target: ScoreInput = { source: 's', date: '2027-02-04', hrv_ms: 60, resting_hr: 50, sleep_hours: 7 }; // d-31 for Jan 4
    expect(scoreOf([...old, target], 's', '2027-02-04')).toBeUndefined();
    // d-30 is inside the window: Jan 5..8 -> Feb 4 is d-30 of Jan 5
    const inWin = series('s', 4, 60, 50, 7, '2027-01-05');
    expect(scoreOf([...inWin, target], 's', '2027-02-04')).toBe(50);
  });

  it('sliding window matches a brute-force d-30..d-1 baseline (gaps, steps-only rows, two sources)', () => {
    const rows: ScoreInput[] = [];
    for (let i = 0; i < 120; i++) {
      if (i % 7 === 3) continue; // gaps
      const date = day('2027-01-01', i);
      rows.push({ source: 'a', date, hrv_ms: 50 + ((i * 37) % 23), resting_hr: 48 + ((i * 11) % 7), sleep_hours: i % 5 ? 6 + ((i * 13) % 30) / 10 : null });
      if (i % 3 === 0) rows.push({ source: 'b', date, hrv_ms: 80 + ((i * 7) % 19), resting_hr: 55 + (i % 4), sleep_hours: 7 });
      rows.push({ source: 'a', date, hrv_ms: null, resting_hr: null, sleep_hours: null }); // steps-only
    }
    const got = biohubRecoveryBySource(rows);
    // brute force: score each day with the earlier O(n^2) window definition
    const dn = (s: string) => Math.floor(Date.parse(s + 'T00:00:00Z') / 86_400_000);
    for (const src of ['a', 'b']) {
      const list = rows.filter(r => r.source === src && (r.hrv_ms != null || r.resting_hr != null || r.sleep_hours != null));
      for (const target of list) {
        const window = list.filter(w => { const diff = dn(target.date) - dn(w.date); return diff >= 1 && diff <= 30; });
        const one = biohubRecoveryBySource([...window, target]).get(src)?.get(target.date);
        expect(got.get(src)?.get(target.date)).toBe(one);
      }
    }
    expect(got.get('a')!.size).toBeGreaterThan(50);
  });
});
