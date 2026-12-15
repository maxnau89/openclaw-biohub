import { describe, expect, it } from 'vitest';
import { mapSettledLimited, selectExperiments } from './experiments-select';

describe('selectExperiments', () => {
  it('keeps running + the 5 most recent finished, drops stopped', () => {
    const all = [
      ...Array.from({ length: 8 }, (_, i) => ({ id: i + 1, status: 'finished' })),
      { id: 9, status: 'stopped' }, { id: 10, status: 'running' }, { id: 11, status: 'finished' },
    ];
    expect(selectExperiments(all).map((e) => e.id)).toEqual([5, 6, 7, 8, 10, 11]);
  });
  it('empty in, empty out', () => {
    expect(selectExperiments([])).toEqual([]);
  });
});

describe('mapSettledLimited', () => {
  it('never runs more than the limit at once and keeps order + failures', async () => {
    let inFlight = 0;
    let peak = 0;
    const res = await mapSettledLimited([1, 2, 3, 4, 5], 2, async (x) => {
      inFlight++;
      peak = Math.max(peak, inFlight);
      await new Promise((r) => setTimeout(r, 5));
      inFlight--;
      if (x === 3) throw new Error('boom');
      return x * 10;
    });
    expect(peak).toBe(2);
    expect(res.map((r) => (r.status === 'fulfilled' ? r.value : 'err'))).toEqual([10, 20, 'err', 40, 50]);
  });
  it('handles an empty list', async () => {
    expect(await mapSettledLimited([], 2, async (x: number) => x)).toEqual([]);
  });
});
