import { describe, it, expect } from 'vitest';
import { recoveryFromDaily, workoutsFromOpenStrap, sleepFromOpenStrap, combineRecovery } from './openstrap-fallback';
import type { RecoveryRow } from './whoop';
import type { DailyRow } from './whoop';

const d = (date: string, rec: number | null): DailyRow =>
  ({ date, recovery_score: rec, resting_hr: 50, hrv_ms: 70, spo2: 97, skin_temp_c: 33 } as DailyRow);

describe('openstrap-fallback', () => {
  it('recoveryFromDaily emits non-WHOOP-primary dates only, newest first, using the shown score', () => {
    const row = (date: string, src: string, rec: number | null, bio: number | null) =>
      ({ ...d(date, rec), primary_source: src, biohub_recovery: bio, vendor_recovery: rec } as DailyRow);
    const daily = [
      row('2027-09-25', 'whoop', 80, 70), row('2027-09-27', 'openstrap', 40, 66),
      row('2027-09-28', 'garmin', null, 61), row('2027-09-29', 'garmin', null, null),
    ];
    const vendor = recoveryFromDaily(daily, 'vendor');
    expect(vendor.map(r => r.created_at)).toEqual(['2027-09-27T08:00:00Z']);
    expect(vendor[0]).toMatchObject({
      score_state: 'SCORED', recovery_score: 40, resting_heart_rate: 50,
      hrv_rmssd_milli: 70, spo2_percentage: 97, skin_temp_celsius: 33,
    });
    const bio = recoveryFromDaily(daily, 'biohub');
    // biohub mode: WHOOP-primary dates included too, one scale throughout
    expect(bio.map(r => [r.created_at, r.recovery_score])).toEqual([
      ['2027-09-28T08:00:00Z', 61], ['2027-09-27T08:00:00Z', 66], ['2027-09-25T08:00:00Z', 70],
    ]);
    expect(bio[0].cycle_id).toBeLessThan(0);
    expect(bio[0].cycle_id).not.toBe(bio[1].cycle_id);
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

  describe('combineRecovery', () => {
    const row = (date: string, src: string, rec: number | null) =>
      ({ ...d(date, rec), primary_source: src, biohub_recovery: rec, vendor_recovery: rec } as DailyRow);
    const raw = (date: string, rec: number): RecoveryRow => ({
      cycle_id: Date.parse(date) / 1000, created_at: date + 'T07:12:00.000Z', score_state: 'SCORED',
      recovery_score: rec, resting_heart_rate: 50, hrv_rmssd_milli: 70, spo2_percentage: 97, skin_temp_celsius: 33,
    });

    it('vendor mode, Oura 2024 history -> WHOOP 2025: recovery[0] is the newest WHOOP row', () => {
      const daily = [
        row('2025-03-31', 'whoop', 81), row('2025-03-30', 'whoop', 79),
        row('2024-12-31', 'oura', 60), row('2024-06-01', 'oura', 62),
      ];
      const whoopRaw = [raw('2025-03-31', 81), raw('2025-03-30', 79)];
      const out = combineRecovery(daily, whoopRaw, 'vendor');
      expect(out[0].created_at).toBe('2025-03-31T07:12:00.000Z');
      expect(out.map(r => r.created_at.slice(0, 10))).toEqual(['2025-03-31', '2025-03-30', '2024-12-31', '2024-06-01']);
    });

    it('vendor mode, WHOOP -> OpenStrap: recovery[0] is the newest OpenStrap row', () => {
      const daily = [
        row('2027-10-02', 'openstrap', 40), row('2027-10-01', 'openstrap', 35),
        row('2027-09-30', 'whoop', 80),
      ];
      const whoopRaw = [raw('2027-09-30', 80), raw('2027-09-29', 77)];
      const out = combineRecovery(daily, whoopRaw, 'vendor');
      expect(out[0]).toMatchObject({ created_at: '2027-10-02T08:00:00Z', recovery_score: 40 });
      // WHOOP raw rows only for WHOOP-primary dates
      expect(out.map(r => r.created_at.slice(0, 10))).toEqual(['2027-10-02', '2027-10-01', '2027-09-30']);
    });

    it('WHOOP-only and biohub mode stay newest first', () => {
      const whoopRaw = [raw('2027-09-29', 77), raw('2027-09-30', 80)];
      const daily = [row('2027-09-30', 'whoop', 80), row('2027-09-29', 'whoop', 77)];
      expect(combineRecovery(daily, whoopRaw, 'vendor').map(r => r.recovery_score)).toEqual([80, 77]);
      expect(combineRecovery(daily, whoopRaw, 'biohub')[0].created_at).toBe('2027-09-30T08:00:00Z');
    });
  });
});
