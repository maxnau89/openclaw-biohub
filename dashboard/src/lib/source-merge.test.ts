import { describe, it, expect } from 'vitest';
import { findSwitch, mergeDaily, sourceRank, applyWhoopRawEnrichment, summarizeDaily, SWITCH_MIN_SILENT_DAYS } from './source-merge';

type R = { source: string; date: string; recovery_score: number | null; hrv_ms?: number | null; steps?: number | null };

function range(source: string, from: string, to: string, score: number | null = 50): R[] {
  const out: R[] = [];
  for (let d = new Date(from + 'T00:00:00Z'); d <= new Date(to + 'T00:00:00Z'); d.setUTCDate(d.getUTCDate() + 1)) {
    out.push({ source, date: d.toISOString().slice(0, 10), recovery_score: score, hrv_ms: score });
  }
  return out;
}

const whoop = range('whoop', '2027-09-01', '2027-09-26', 80).filter(r => r.date !== '2027-09-10');
const strap = range('openstrap', '2027-09-20', '2027-10-26', 30);

describe('source-merge', () => {
  it('ranks whoop < openstrap < others, others alphabetical', () => {
    expect(sourceRank('whoop')).toBe(0);
    expect(sourceRank('openstrap')).toBe(1);
    expect(sourceRank('apple-health')).toBeGreaterThanOrEqual(2);
    expect(sourceRank('oura')).toBe(sourceRank('apple-health'));
  });

  it("switch is the day after WHOOP's last scored recovery", () => {
    expect(findSwitch([...whoop, ...strap])).toEqual({ date: '2027-09-27', from: 'whoop', to: 'openstrap' });
  });

  it('scores before the switch come only from WHOOP; a missing WHOOP day stays null', () => {
    const rows = [...whoop, ...strap, ...range('openstrap', '2027-09-10', '2027-09-10', 30)];
    const merged = mergeDaily(rows, findSwitch(rows));
    const d10 = merged.find(r => r.date === '2027-09-10')!;
    expect(d10.recovery_score).toBeNull();
    expect(merged.find(r => r.date === '2027-09-22')!.recovery_score).toBe(80);
  });

  it('scores from the switch on come only from OpenStrap', () => {
    const rows = [...whoop, ...strap];
    const merged = mergeDaily(rows, findSwitch(rows));
    expect(merged.find(r => r.date === '2027-09-27')!.recovery_score).toBe(30);
    expect(merged.find(r => r.date === '2027-10-26')!.primary_source).toBe('openstrap');
  });

  it('steps still fill across sources', () => {
    const rows: R[] = [...whoop, ...strap, { source: 'apple-health', date: '2027-09-10', recovery_score: null, steps: 8000 }];
    const merged = mergeDaily(rows, findSwitch(rows));
    const d10 = merged.find(r => r.date === '2027-09-10')!;
    expect(d10.steps).toBe(8000);
    expect(d10.recovery_score).toBeNull();
  });

  it('merge without second scoring source has no switch', () => {
    const rows: R[] = [...whoop, { source: 'apple-health', date: '2027-09-11', recovery_score: null, hrv_ms: 99, steps: 5 }];
    expect(findSwitch(rows)).toBeNull();
    const merged = mergeDaily(rows, null);
    expect(merged.find(r => r.date === '2027-09-11')!.hrv_ms).toBe(80);
  });

  it('primary_source is set per row and output is sorted date DESC', () => {
    const rows = [...whoop, ...strap];
    const merged = mergeDaily(rows, findSwitch(rows));
    expect(merged.find(r => r.date === '2027-09-01')!.primary_source).toBe('whoop');
    const dates = merged.map(r => r.date);
    expect(dates).toEqual([...dates].sort().reverse());
    expect(new Set(dates).size).toBe(dates.length);
  });

  it('no switch: a day only apple-health has gets null scores, primary whoop, steps filled', () => {
    const rows: R[] = [...whoop, { source: 'apple-health', date: '2027-09-10', recovery_score: null, hrv_ms: 99, steps: 8000 }];
    expect(findSwitch(rows)).toBeNull();
    const d = mergeDaily(rows, null).find(r => r.date === '2027-09-10')!;
    expect(d.hrv_ms).toBeNull();
    expect(d.recovery_score).toBeNull();
    expect(d.primary_source).toBe('whoop');
    expect(d.steps).toBe(8000);
  });

  it('no scored recovery anywhere: falls back to best-ranked source per date', () => {
    const rows: R[] = [
      { source: 'oura', date: '2027-09-01', recovery_score: null, hrv_ms: 40 },
      { source: 'apple-health', date: '2027-09-01', recovery_score: null, hrv_ms: 50 },
      { source: 'oura', date: '2027-09-02', recovery_score: null, hrv_ms: 41 },
    ];
    const m = mergeDaily(rows, null);
    expect(m.find(r => r.date === '2027-09-01')!.primary_source).toBe('apple-health');
    expect(m.find(r => r.date === '2027-09-01')!.hrv_ms).toBe(50);
    expect(m.find(r => r.date === '2027-09-02')!.primary_source).toBe('oura');
  });

  it('sync lag: no switch until WHOOP is silent >= SWITCH_MIN_SILENT_DAYS', () => {
    expect(SWITCH_MIN_SILENT_DAYS).toBe(3);
    const w = range('whoop', '2027-09-01', '2027-09-26', 80);
    expect(findSwitch([...w, ...range('openstrap', '2027-09-20', '2027-09-27', 30)])).toBeNull();
    expect(findSwitch([...w, ...range('openstrap', '2027-09-20', '2027-09-28', 30)])).toBeNull();
    expect(findSwitch([...w, ...range('openstrap', '2027-09-20', '2027-09-29', 30)]))
      .toEqual({ date: '2027-09-27', from: 'whoop', to: 'openstrap' });
  });

  it('pre-WHOOP history from another source keeps its scores', () => {
    const oura = range('oura', '2024-01-01', '2024-12-31', 60);
    const w = range('whoop', '2025-01-01', '2025-03-31', 80).filter(r => r.date !== '2025-02-10');
    const extra = range('oura', '2025-02-10', '2025-02-10', 60);
    const rows = [...oura, ...w, ...extra];
    const sw = findSwitch(rows);
    expect(sw).toBeNull();
    const m = mergeDaily(rows, sw);
    const old = m.find(r => r.date === '2024-06-01')!;
    expect(old.recovery_score).toBe(60);
    expect(old.primary_source).toBe('oura');
    const gap = m.find(r => r.date === '2025-02-10')!;
    expect(gap.recovery_score).toBeNull();
    expect(gap.primary_source).toBe('whoop');
    // same with a later switch to OpenStrap
    const rows2 = [...rows, ...range('openstrap', '2025-04-01', '2025-04-20', 30)];
    const sw2 = findSwitch(rows2);
    expect(sw2).toEqual({ date: '2025-04-01', from: 'whoop', to: 'openstrap' });
    const m2 = mergeDaily(rows2, sw2);
    expect(m2.find(r => r.date === '2024-06-01')!.primary_source).toBe('oura');
    expect(m2.find(r => r.date === '2025-02-10')!.recovery_score).toBeNull();
    expect(m2.find(r => r.date === '2025-04-05')!.recovery_score).toBe(30);
  });

  it('pre-WHOOP day without any scored source uses the best-ranked row', () => {
    const rows: R[] = [
      { source: 'oura', date: '2024-06-01', recovery_score: null, hrv_ms: 41 },
      { source: 'apple-health', date: '2024-06-01', recovery_score: null, hrv_ms: 50 },
      ...range('whoop', '2025-01-01', '2025-01-05', 80),
    ];
    const d = mergeDaily(rows, null).find(r => r.date === '2024-06-01')!;
    expect(d.primary_source).toBe('apple-health');
    expect(d.hrv_ms).toBe(50);
  });

  it('summarizeDaily: dateRange covers all days, averages only the current source', () => {
    const rows = [...whoop, ...strap];
    const sw = findSwitch(rows);
    const merged = mergeDaily(rows, sw).map(r => ({ ...r, resting_hr: null, sleep_performance: null, sleep_hours: null, day_strain: null }));
    const s = summarizeDaily(merged as never, sw);
    expect(s.dateRange).toEqual({ from: '2027-09-01', to: '2027-10-26' });
    expect(s.avgRecovery).toBe(30);
    expect(s.avgHRV).toBe(30);
  });

  it('WHOOP raw enrichment only touches whoop-primary rows', () => {
    const rows = [...whoop, ...strap].map(r => ({ ...r, day_strain: null as number | null }));
    const merged = mergeDaily(rows, findSwitch(rows));
    const cycles = new Map([['2027-09-05', { strain: 12 }], ['2027-10-01', { strain: 15 }]]);
    const sleeps = new Map([['2027-09-05', { total_awake_time_milli: 3600000 }], ['2027-10-01', { total_awake_time_milli: 3600000 }]]);
    applyWhoopRawEnrichment(merged, sleeps, cycles);
    const pre = merged.find(r => r.date === '2027-09-05')!;
    const post = merged.find(r => r.date === '2027-10-01')!;
    expect(pre.day_strain).toBe(12);
    expect(pre.awake_hours).toBe(1);
    expect(post.day_strain).toBeNull();
    expect(post.awake_hours).toBeUndefined();
  });
});
