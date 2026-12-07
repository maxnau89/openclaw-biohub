import { describe, it, expect } from 'vitest';
import { pickRecoveryMode, attachBiohubRecovery, shownRecovery } from './recovery-mode';

const r = (source: string, date: string, recovery_score: number | null) => ({ source, date, recovery_score });
const prim = (pairs: [string, string][]) => new Map(pairs);

describe('pickRecoveryMode', () => {
  it('biohub when a later segment (Garmin, >= 7 days) has no vendor recovery', () => {
    const garminDays = ['2027-01-03', '2027-01-04', '2027-01-05', '2027-01-06', '2027-01-07', '2027-01-08', '2027-01-09'];
    const rows = [r('whoop', '2027-01-01', 70), r('whoop', '2027-01-02', 60), ...garminDays.map(d => r('garmin', d, null))];
    const p = prim([['2027-01-01', 'whoop'], ['2027-01-02', 'whoop'], ...garminDays.map(d => [d, 'garmin'] as [string, string])]);
    expect(pickRecoveryMode(rows, p)).toBe('biohub');
    // the same Garmin tail one day shorter (6 days) is ignored
    expect(pickRecoveryMode(rows.slice(0, -1), new Map(Array.from(p).slice(0, -1)))).toBe('vendor');
  });
  it('vendor when WHOOP -> Oura are both vendor-scored', () => {
    const rows = [r('whoop', '2027-01-01', 70), r('oura', '2027-01-02', 80)];
    expect(pickRecoveryMode(rows, prim([['2027-01-01', 'whoop'], ['2027-01-02', 'oura']]))).toBe('vendor');
  });
  it('single source with recovery -> vendor, without -> biohub', () => {
    expect(pickRecoveryMode([r('whoop', '2027-01-01', 70)], prim([['2027-01-01', 'whoop']]))).toBe('vendor');
    expect(pickRecoveryMode([r('garmin', '2027-01-01', null)], prim([['2027-01-01', 'garmin']]))).toBe('biohub');
  });
  it('ignores recovery rows of non-primary sources on the segment dates', () => {
    const rows = [r('garmin', '2027-01-01', null), r('whoop', '2027-01-01', 55)];
    expect(pickRecoveryMode(rows, prim([['2027-01-01', 'garmin']]))).toBe('biohub');
  });
  it('a re-entered source forms a separate segment', () => {
    const rows = [r('whoop', '2027-01-01', 70), r('oura', '2027-01-02', null), r('whoop', '2027-01-03', 60)];
    const p = prim([['2027-01-01', 'whoop'], ['2027-01-02', 'oura'], ['2027-01-03', 'whoop']]);
    expect(pickRecoveryMode(rows, p)).toBe('biohub');
  });
  it('vendor for empty input', () => {
    expect(pickRecoveryMode([], new Map())).toBe('vendor');
  });
});

describe('attachBiohubRecovery', () => {
  it('takes the score of the primary source on that date, null when absent', () => {
    const scores = new Map([['garmin', new Map([['2027-01-03', 61]])], ['whoop', new Map([['2027-01-03', 99]])]]);
    const out = attachBiohubRecovery(
      [{ date: '2027-01-03', primary_source: 'garmin' }, { date: '2027-01-04', primary_source: 'garmin' }, { date: '2027-01-03', primary_source: 'oura' }],
      scores,
    );
    expect(out.map(d => d.biohub_recovery)).toEqual([61, null, null]);
  });
});

describe('shownRecovery', () => {
  it('picks by mode', () => {
    const d = { recovery_score: 70, biohub_recovery: 55 };
    expect(shownRecovery(d, 'vendor')).toBe(70);
    expect(shownRecovery(d, 'biohub')).toBe(55);
    expect(shownRecovery({ recovery_score: null, biohub_recovery: 55 }, 'vendor')).toBeNull();
  });
});

import { avgShownRecovery } from './recovery-mode';
describe('avgShownRecovery', () => {
  const daily = [
    { date: '2027-01-01', recovery_score: 90, biohub_recovery: 10 },
    { date: '2027-01-02', recovery_score: 50, biohub_recovery: 40 },
    { date: '2027-01-03', recovery_score: null, biohub_recovery: 60 },
  ];
  it('averages only from the last switch on, per mode', () => {
    expect(avgShownRecovery(daily, [{ date: '2027-01-02' }], 'vendor')).toBe(50);
    expect(avgShownRecovery(daily, [{ date: '2027-01-02' }], 'biohub')).toBe(50);
    expect(avgShownRecovery(daily, [], 'vendor')).toBe(70);
  });
  it('is null when nothing is scored', () => {
    expect(avgShownRecovery([{ date: 'x', recovery_score: null, biohub_recovery: null }], [], 'biohub')).toBeNull();
  });
});

import { primaryByDate, findSwitches } from './source-merge';
describe('pickRecoveryMode on the real timeline', () => {
  type Row = { source: string; date: string; recovery_score: number | null; hrv_ms: number | null };
  const range = (source: string, from: string, to: string, score: number | null): Row[] => {
    const out: Row[] = [];
    for (let d = new Date(from + 'T00:00:00Z'); d <= new Date(to + 'T00:00:00Z'); d.setUTCDate(d.getUTCDate() + 1)) {
      out.push({ source, date: d.toISOString().slice(0, 10), recovery_score: score, hrv_ms: 50 });
    }
    return out;
  };
  const mode = (rows: Row[]) => pickRecoveryMode(rows, primaryByDate(rows, []));

  it('Apple Health HRV pre-history (60 days) then WHOOP with recovery -> vendor', () => {
    const rows = [...range('apple-health', '2027-01-01', '2027-03-01', null), ...range('whoop', '2027-03-02', '2027-04-30', 70)];
    expect(findSwitches(rows, [])).toEqual([{ date: '2027-03-02', from: 'apple-health', to: 'whoop' }]);
    expect(mode(rows)).toBe('vendor');
  });

  it('stale WHOOP tail with Apple Health current for 4 days stays vendor', () => {
    const rows = [...range('whoop', '2027-03-01', '2027-03-30', 70), ...range('apple-health', '2027-03-01', '2027-04-03', null)];
    expect(findSwitches(rows, [])).toEqual([{ date: '2027-03-31', from: 'whoop', to: 'apple-health' }]);
    expect(mode(rows)).toBe('vendor');
  });

  it('WHOOP -> Garmin with Garmin >= 7 days -> biohub', () => {
    const rows = [...range('whoop', '2027-03-01', '2027-03-30', 70), ...range('garmin', '2027-03-31', '2027-04-06', null)];
    expect(findSwitches(rows, [])).toEqual([{ date: '2027-03-31', from: 'whoop', to: 'garmin' }]);
    expect(mode(rows)).toBe('biohub');
  });

  it('no vendor score anywhere (Garmin only) -> biohub', () => {
    expect(mode(range('garmin', '2027-03-01', '2027-03-02', null))).toBe('biohub');
  });
});
