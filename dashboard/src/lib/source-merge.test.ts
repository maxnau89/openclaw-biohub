import { describe, it, expect } from 'vitest';
import { findSwitches, mergeDaily, sourceRank, sourceLabel, parsePriority, primaryByDate, applyWhoopRawEnrichment, summarizeDaily, SWITCH_MIN_SILENT_DAYS, EXCURSION_MAX_DAYS, switchesFromPrimary } from './source-merge';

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
  it('default rank: whoop < oura < openstrap < garmin < fitbit < apple-health < libre < unknown', () => {
    const order = ['whoop', 'oura', 'openstrap', 'garmin', 'fitbit', 'apple-health', 'libre', 'zzz'];
    const ranks = order.map(s => sourceRank(s, []));
    expect(ranks).toEqual([...ranks].sort((x, y) => x - y));
    expect(new Set(ranks).size).toBe(order.length);
  });

  it('unknown sources rank alphabetically after the known ones', () => {
    const ds = [...range('aaa', '2027-01-01', '2027-01-10'), ...range('bbb', '2027-01-01', '2027-01-10')];
    expect(primaryByDate(ds, []).get('2027-01-05')).toBe('aaa');
    expect(primaryByDate([...ds, ...range('libre', '2027-01-01', '2027-01-10')], []).get('2027-01-05')).toBe('libre');
  });

  it('parsePriority trims, lower-cases and drops empties; empty/undefined mean default', () => {
    expect(parsePriority(' garmin, ,WHOOP ')).toEqual(['garmin', 'whoop']);
    expect(parsePriority('')).toEqual([]);
    expect(parsePriority(undefined)).toEqual([]);
  });

  it('a priority list ranks listed sources first, unlisted ones by default rank', () => {
    const p = parsePriority(' garmin, ,WHOOP ');
    expect(sourceRank('garmin', p)).toBeLessThan(sourceRank('whoop', p));
    expect(sourceRank('whoop', p)).toBeLessThan(sourceRank('oura', p));
    expect(sourceRank('oura', p)).toBeLessThan(sourceRank('fitbit', p));
    const rows = [...range('whoop', '2027-01-01', '2027-01-10'), ...range('garmin', '2027-01-01', '2027-01-10')];
    expect(primaryByDate(rows, p).get('2027-01-05')).toBe('garmin');
    expect(primaryByDate(rows, []).get('2027-01-05')).toBe('whoop');
  });

  it('labels for every adapter; unknown falls back to the slug', () => {
    expect(['whoop', 'oura', 'openstrap', 'garmin', 'fitbit', 'apple-health', 'libre'].map(sourceLabel))
      .toEqual(['WHOOP', 'Oura', 'OpenStrap', 'Garmin', 'Fitbit', 'Apple Health', 'Libre']);
    expect(sourceLabel('polar')).toBe('polar');
  });

  it("switch is the day after WHOOP's last scored recovery", () => {
    expect(findSwitches([...whoop, ...strap])[0]).toEqual({ date: '2027-09-27', from: 'whoop', to: 'openstrap' });
  });

  it('scores before the switch come only from WHOOP; a missing WHOOP day stays null', () => {
    const rows = [...whoop, ...strap, ...range('openstrap', '2027-09-10', '2027-09-10', 30)];
    const merged = mergeDaily(rows);
    const d10 = merged.find(r => r.date === '2027-09-10')!;
    expect(d10.recovery_score).toBeNull();
    expect(merged.find(r => r.date === '2027-09-22')!.recovery_score).toBe(80);
  });

  it('scores from the switch on come only from OpenStrap', () => {
    const rows = [...whoop, ...strap];
    const merged = mergeDaily(rows);
    expect(merged.find(r => r.date === '2027-09-27')!.recovery_score).toBe(30);
    expect(merged.find(r => r.date === '2027-10-26')!.primary_source).toBe('openstrap');
  });

  it('steps still fill across sources', () => {
    const rows: R[] = [...whoop, ...strap, { source: 'apple-health', date: '2027-09-10', recovery_score: null, steps: 8000 }];
    const merged = mergeDaily(rows);
    const d10 = merged.find(r => r.date === '2027-09-10')!;
    expect(d10.steps).toBe(8000);
    expect(d10.recovery_score).toBeNull();
  });

  it('merge without second scoring source has no switch', () => {
    const rows: R[] = [...whoop, { source: 'apple-health', date: '2027-09-11', recovery_score: null, hrv_ms: 99, steps: 5 }];
    expect(findSwitches(rows)).toEqual([]);
    const merged = mergeDaily(rows);
    expect(merged.find(r => r.date === '2027-09-11')!.hrv_ms).toBe(80);
  });

  it('primary_source is set per row and output is sorted date DESC', () => {
    const rows = [...whoop, ...strap];
    const merged = mergeDaily(rows);
    expect(merged.find(r => r.date === '2027-09-01')!.primary_source).toBe('whoop');
    const dates = merged.map(r => r.date);
    expect(dates).toEqual([...dates].sort().reverse());
    expect(new Set(dates).size).toBe(dates.length);
  });

  it('no switch: a day only apple-health has gets null scores, primary whoop, steps filled', () => {
    const rows: R[] = [...whoop, { source: 'apple-health', date: '2027-09-10', recovery_score: null, hrv_ms: 99, steps: 8000 }];
    expect(findSwitches(rows)).toEqual([]);
    const d = mergeDaily(rows).find(r => r.date === '2027-09-10')!;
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
    const m = mergeDaily(rows);
    expect(m.find(r => r.date === '2027-09-01')!.primary_source).toBe('oura');
    expect(m.find(r => r.date === '2027-09-01')!.hrv_ms).toBe(40);
    expect(m.find(r => r.date === '2027-09-02')!.primary_source).toBe('oura');
  });

  it('sync lag: no switch until WHOOP is silent >= SWITCH_MIN_SILENT_DAYS', () => {
    expect(SWITCH_MIN_SILENT_DAYS).toBe(3);
    const w = range('whoop', '2027-09-01', '2027-09-26', 80);
    expect(findSwitches([...w, ...range('openstrap', '2027-09-20', '2027-09-27', 30)])).toEqual([]);
    expect(findSwitches([...w, ...range('openstrap', '2027-09-20', '2027-09-28', 30)])).toEqual([]);
    expect(findSwitches([...w, ...range('openstrap', '2027-09-20', '2027-09-29', 30)]))
      .toEqual([{ date: '2027-09-27', from: 'whoop', to: 'openstrap' }]);
  });

  it('pre-WHOOP history from another source keeps its scores', () => {
    const oura = range('oura', '2024-01-01', '2024-12-31', 60);
    const w = range('whoop', '2025-01-01', '2025-03-31', 80).filter(r => r.date !== '2025-02-10');
    const extra = range('oura', '2025-02-10', '2025-02-10', 60);
    const rows = [...oura, ...w, ...extra];
    const sw = findSwitches(rows);
    expect(sw).toEqual([{ date: '2025-01-01', from: 'oura', to: 'whoop' }]);
    const m = mergeDaily(rows);
    const old = m.find(r => r.date === '2024-06-01')!;
    expect(old.recovery_score).toBe(60);
    expect(old.primary_source).toBe('oura');
    const gap = m.find(r => r.date === '2025-02-10')!;
    expect(gap.recovery_score).toBeNull();
    expect(gap.primary_source).toBe('whoop');
    // same with a later switch to OpenStrap
    const rows2 = [...rows, ...range('openstrap', '2025-04-01', '2025-04-20', 30)];
    const sw2 = findSwitches(rows2);
    expect(sw2).toEqual([
      { date: '2025-01-01', from: 'oura', to: 'whoop' },
      { date: '2025-04-01', from: 'whoop', to: 'openstrap' },
    ]);
    const m2 = mergeDaily(rows2);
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
    const d = mergeDaily(rows).find(r => r.date === '2024-06-01')!;
    expect(d.primary_source).toBe('oura');
    expect(d.hrv_ms).toBe(41);
  });

  it('A -> B -> C: several switches in ascending order', () => {
    const rows = [
      ...range('oura', '2027-03-01', '2027-03-10'),
      ...range('whoop', '2027-03-09', '2027-03-20'),
      ...range('garmin', '2027-03-19', '2027-03-30'),
    ];
    // WHOOP outranks Oura, so it takes over as soon as it has data (day 9).
    expect(findSwitches(rows)).toEqual([
      { date: '2027-03-09', from: 'oura', to: 'whoop' },
      { date: '2027-03-21', from: 'whoop', to: 'garmin' },
    ]);
  });

  it('concurrent devices: the better-ranked one stays primary, short gap keeps null scores', () => {
    const rows = [
      ...range('whoop', '2027-03-01', '2027-03-30', 80).filter(r => r.date !== '2027-03-10' && r.date !== '2027-03-11'),
      ...range('apple-health', '2027-03-01', '2027-03-30', 40),
    ];
    expect(findSwitches(rows)).toEqual([]);
    const m = mergeDaily(rows);
    for (const day of ['2027-03-10', '2027-03-11']) {
      const d = m.find(r => r.date === day)!;
      expect(d.primary_source).toBe('whoop');
      expect(d.recovery_score).toBeNull();
      expect(d.hrv_ms).toBeNull();
    }
    expect(m.find(r => r.date === '2027-03-12')!.recovery_score).toBe(80);
  });

  it('a gap > 3 days in the better source switches out and back', () => {
    const rows = [
      ...range('whoop', '2027-03-01', '2027-03-10', 80),
      ...range('whoop', '2027-03-20', '2027-03-30', 80),
      ...range('oura', '2027-03-01', '2027-03-30', 60),
    ];
    expect(findSwitches(rows)).toEqual([
      { date: '2027-03-11', from: 'whoop', to: 'oura' },
      { date: '2027-03-20', from: 'oura', to: 'whoop' },
    ]);
  });

  it('excursion: a WHOOP gap of 5 days with Apple Health continuing is absorbed (no switch)', () => {
    expect(EXCURSION_MAX_DAYS).toBe(7);
    const rows = [
      ...range('whoop', '2027-03-01', '2027-03-30', 80).filter(r => r.date < '2027-03-11' || r.date > '2027-03-15'),
      ...range('apple-health', '2027-03-01', '2027-03-30', 40),
    ];
    expect(findSwitches(rows)).toEqual([]);
    const m = mergeDaily(rows);
    const d = m.find(r => r.date === '2027-03-13')!;
    expect(d.primary_source).toBe('whoop');
    expect(d.recovery_score).toBeNull();
  });

  it('excursion: a WHOOP gap of 10 days with Apple Health continuing gives two switches', () => {
    const rows = [
      ...range('whoop', '2027-03-01', '2027-03-30', 80).filter(r => r.date < '2027-03-11' || r.date > '2027-03-20'),
      ...range('apple-health', '2027-03-01', '2027-03-30', 40),
    ];
    expect(findSwitches(rows)).toEqual([
      { date: '2027-03-11', from: 'whoop', to: 'apple-health' },
      { date: '2027-03-21', from: 'apple-health', to: 'whoop' },
    ]);
  });

  it('gap boundary: WHOOP missing 3 or 4 days with Apple Health continuing never switches', () => {
    const apple = range('apple-health', '2027-03-01', '2027-03-30', 40);
    const missing = (n: number) => range('whoop', '2027-03-01', '2027-03-30', 80)
      .filter(r => r.date < '2027-03-11' || r.date > `2027-03-${10 + n}`);
    // 2 missing days are bridged inside WHOOP's interval; from 3 missing days
    // the gap splits the interval and Apple Health's run is absorbed (< 7 days).
    for (const n of [2, 3, 4]) {
      const rows = [...missing(n), ...apple];
      expect(findSwitches(rows)).toEqual([]);
      expect(primaryByDate(rows).get('2027-03-12')).toBe('whoop');
    }
  });

  it('excursion absorption needs the same source on both sides', () => {
    const rows = [
      ...range('oura', '2027-03-01', '2027-03-10', 60),
      ...range('garmin', '2027-03-11', '2027-03-13', 40),
      ...range('whoop', '2027-03-14', '2027-03-30', 80),
    ];
    expect(findSwitches(rows).map(s => s.to)).toEqual(['garmin', 'whoop']);
  });

  it('findSwitches and mergeDaily accept a precomputed primary map', () => {
    const rows = [...whoop, ...strap];
    const p = primaryByDate(rows);
    expect(switchesFromPrimary(p)).toEqual(findSwitches(rows));
    expect(mergeDaily(rows, undefined, p)).toEqual(mergeDaily(rows));
  });

  it('fill-only sources (steps, no HRV/recovery) never form a segment', () => {
    const fill: R[] = range('libre', '2027-03-01', '2027-04-09').map(r => ({ source: r.source, date: r.date, recovery_score: null, steps: 100 }));
    const apple: R[] = range('apple-health', '2027-03-01', '2027-04-09').map(r => ({ source: r.source, date: r.date, recovery_score: null, steps: 200 }));
    const rows = [...range('whoop', '2027-03-01', '2027-03-30', 80), ...fill, ...apple];
    expect(findSwitches(rows)).toEqual([]);
    const m = mergeDaily(rows);
    expect(m.find(r => r.date === '2027-04-05')!.steps).toBe(200);
    expect(m.find(r => r.date === '2027-03-05')!.primary_source).toBe('whoop');
  });

  it('pre-history from another source keeps its scores until the better source starts', () => {
    const rows = [...range('oura', '2027-03-01', '2027-03-20', 60), ...range('whoop', '2027-03-15', '2027-03-30', 80)];
    const sw = findSwitches(rows);
    expect(sw).toEqual([{ date: '2027-03-15', from: 'oura', to: 'whoop' }]);
    const m = mergeDaily(rows);
    expect(m.find(r => r.date === '2027-03-14')!.recovery_score).toBe(60);
    expect(m.find(r => r.date === '2027-03-15')!.recovery_score).toBe(80);
  });

  it('summarizeDaily with two switches averages only from the second switch on', () => {
    const rows = [
      ...range('oura', '2027-03-01', '2027-03-10', 10),
      ...range('whoop', '2027-03-11', '2027-03-20', 50),
      ...range('garmin', '2027-03-21', '2027-03-30', 90),
    ];
    const sw = findSwitches(rows);
    expect(sw.map(s => s.date)).toEqual(['2027-03-11', '2027-03-21']);
    const merged = mergeDaily(rows).map(r => ({ ...r, resting_hr: null, sleep_performance: null, sleep_hours: null, day_strain: null }));
    const s = summarizeDaily(merged as never, sw);
    expect(s.avgRecovery).toBe(90);
    expect(s.dateRange).toEqual({ from: '2027-03-01', to: '2027-03-30' });
  });

  it('summarizeDaily: dateRange covers all days, averages only the current source', () => {
    const rows = [...whoop, ...strap];
    const sw = findSwitches(rows);
    const merged = mergeDaily(rows).map(r => ({ ...r, resting_hr: null, sleep_performance: null, sleep_hours: null, day_strain: null }));
    const s = summarizeDaily(merged as never, sw);
    expect(s.dateRange).toEqual({ from: '2027-09-01', to: '2027-10-26' });
    expect(s.avgRecovery).toBe(30);
    expect(s.avgHRV).toBe(30);
  });

  it('WHOOP raw enrichment only touches whoop-primary rows', () => {
    const rows = [...whoop, ...strap].map(r => ({ ...r, day_strain: null as number | null }));
    const merged = mergeDaily(rows);
    const cycles = new Map([['2027-09-05', { strain: 12 }], ['2027-10-01', { strain: 15 }]]);
    const sleeps = new Map([['2027-09-05', { total_awake_time_milli: 3600000 }], ['2027-10-01', { total_awake_time_milli: 3600000 }]]);
    applyWhoopRawEnrichment(merged, sleeps, cycles);
    const pre = merged.find(r => r.date === '2027-09-05')!;
    const post = merged.find(r => r.date === '2027-10-01')!;
    expect(pre.day_strain).toBe(12);
    expect((pre as { awake_hours?: number }).awake_hours).toBe(1);
    expect(post.day_strain).toBeNull();
    expect((post as { awake_hours?: number }).awake_hours).toBeUndefined();
  });
});

import { markerLabelOnLeft } from './source-merge';
describe('markerLabelOnLeft', () => {
  it('anchors left only in the right 20 % of the chart', () => {
    expect(markerLabelOnLeft(0, 11)).toBe(false);
    expect(markerLabelOnLeft(8, 11)).toBe(false); // exactly 80 %
    expect(markerLabelOnLeft(9, 11)).toBe(true);
    expect(markerLabelOnLeft(0, 1)).toBe(false);
  });
});
