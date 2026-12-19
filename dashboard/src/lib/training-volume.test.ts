import { describe, it, expect } from 'vitest';
import { heat, setsFor, defaultWeekIndex, averageSets, fmtSets, type VolumeWeek } from './training-volume';

const week = (week: string, partial: boolean, sessions: number, chest: number): VolumeWeek => ({
  week_start: '2026-12-14', week, partial, sessions, sets: chest, unmapped_sets: 0, unknown_set_rows: 0,
  muscles: { Chest: { direct: chest, fractional: chest + 0.5 } },
});

describe('heat', () => {
  it('keeps zero faint and distinct from a little volume', () => {
    expect(heat(0).opacity).toBeLessThan(0.1);
    expect(heat(1).opacity).toBeGreaterThan(heat(0).opacity * 4);
  });
  it('is monotonic and caps at the scale max', () => {
    expect(heat(10).opacity).toBeGreaterThan(heat(5).opacity);
    expect(heat(20)).toEqual(heat(40));
    expect(heat(20).fill).toBe('#f97316');
  });
  it('treats NaN/negative as zero', () => {
    expect(heat(Number.NaN)).toEqual(heat(0));
    expect(heat(-3)).toEqual(heat(0));
  });
});

describe('week helpers', () => {
  const weeks = [week('2026-W49', false, 3, 6), week('2026-W50', false, 0, 0), week('2026-W51', true, 1, 2)];
  it('defaults to the latest complete week', () => {
    expect(defaultWeekIndex(weeks)).toBe(1);
    expect(defaultWeekIndex([week('2026-W51', true, 1, 2)])).toBe(0);
  });
  it('averages complete weeks with sessions only', () => {
    expect(averageSets(weeks, 'Chest', 'direct')).toBe(6);
    expect(averageSets([weeks[2]], 'Chest', 'direct')).toBeNull();
  });
  it('reads sets per mode, missing muscle = 0', () => {
    expect(setsFor(weeks[0], 'Chest', 'fractional')).toBe(6.5);
    expect(setsFor(weeks[0], 'Calves', 'direct')).toBe(0);
    expect(setsFor(undefined, 'Chest', 'direct')).toBe(0);
  });
  it('formats sets', () => {
    expect(fmtSets(0)).toBe('–');
    expect(fmtSets(6)).toBe('6');
    expect(fmtSets(7.5)).toBe('7.5');
  });
});
