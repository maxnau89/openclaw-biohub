import { describe, it, expect } from 'vitest';
import { recoveryFromDaily, workoutsFromOpenStrap, sleepFromOpenStrap } from './openstrap-fallback';
import type { DailyRow } from './whoop';

const d = (date: string, rec: number | null): DailyRow =>
  ({ date, recovery_score: rec, resting_hr: 50, hrv_ms: 70, spo2: 97, skin_temp_c: 33 } as DailyRow);

describe('openstrap-fallback', () => {
  it('recoveryFromDaily only emits dates on/after the switch, newest first', () => {
    const out = recoveryFromDaily(
      [d('2027-09-25', 80), d('2027-09-27', 40), d('2027-09-28', 45), d('2027-09-29', null)],
      { date: '2027-09-27', from: 'whoop', to: 'openstrap' },
    );
    expect(out.map(r => r.created_at)).toEqual(['2027-09-28T08:00:00Z', '2027-09-27T08:00:00Z']);
    expect(out[0]).toMatchObject({
      score_state: 'SCORED', recovery_score: 45, resting_heart_rate: 50,
      hrv_rmssd_milli: 70, spo2_percentage: 97, skin_temp_celsius: 33,
    });
    expect(out[0].cycle_id).toBeLessThan(0);
    expect(out[0].cycle_id).not.toBe(out[1].cycle_id);
  });

  const base = { start_ts: 1_800_000_000, end_ts: 1_800_003_600, type: 'Running', strain: 9.5, calories: 500, max_hr: 171 };

  it('workoutsFromOpenStrap converts calories to kJ and keeps strain unscaled', () => {
    const [w] = workoutsFromOpenStrap([base]);
    expect(w.id).toBe('os-1800000000');
    expect(w.sport_name).toBe('Running');
    expect(w.strain).toBe(9.5);
    expect(w.kilojoule).toBeCloseTo(2092, 5);
    expect(w.max_heart_rate).toBe(171);
    expect(w.average_heart_rate).toBeNull();
    expect(w.start_time).toBe('2027-01-15T08:00:00.000Z');
    expect(w.created_at).toBe(w.start_time);
  });

  it('workoutsFromOpenStrap maps zone_min_json minutes to *_milli', () => {
    // Edge: list of minutes in Z1..Z5
    const [a] = workoutsFromOpenStrap([{ ...base, zone_min_json: '[1,2,3,4,5]' }]);
    expect(a.zone_zero_milli).toBeUndefined();
    expect([a.zone_one_milli, a.zone_five_milli]).toEqual([60000, 300000]);
    // 6 elements = Z0..Z5; empty/invalid/null = no zones
    const [b] = workoutsFromOpenStrap([{ ...base, zone_min_json: '[1,2,3,4,5,6]' }]);
    expect([b.zone_zero_milli, b.zone_five_milli]).toEqual([60000, 360000]);
    for (const z of ['[]', 'nope', null]) {
      const [c] = workoutsFromOpenStrap([{ ...base, zone_min_json: z }]);
      expect(c.zone_one_milli).toBeUndefined();
    }
  });

  it('sleepFromOpenStrap fills bedtime/waketime and resp rate on openstrap rows only', () => {
    const rows = [
      { date: '2027-09-26', primary_source: 'whoop', bedtime: 'W', waketime: 'W', respiratory_rate: 15 },
      { date: '2027-09-27', primary_source: 'openstrap' },
      { date: '2027-09-28', primary_source: 'openstrap' },
    ] as DailyRow[];
    const t = 1_800_000_000;
    sleepFromOpenStrap(
      rows,
      [
        { date: '2027-09-26', start_ts: String(t - 86400), end_ts: String(t - 60000) },
        { date: '2027-09-27', start_ts: String(t + 3600), end_ts: String(t + 7200) },
        { date: '2027-09-27', start_ts: t, end_ts: t + 3600 },
        { date: '2027-09-27', start_ts: t + 7200, end_ts: t + 28800 },
      ],
      [{ date: '2027-09-26', resp_rate: 99 }, { date: '2027-09-27', resp_rate: 14.6 }],
    );
    expect(rows[0]).toMatchObject({ bedtime: 'W', waketime: 'W', respiratory_rate: 15 });
    expect(rows[1].bedtime).toBe(new Date(t * 1000).toISOString());
    expect(rows[1].waketime).toBe(new Date((t + 28800) * 1000).toISOString());
    expect(rows[1].respiratory_rate).toBe(14.6);
    expect(rows[2].bedtime ?? null).toBeNull();
    expect(rows[2].respiratory_rate ?? null).toBeNull();
  });
});
