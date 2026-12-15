import { describe, expect, it } from 'vitest';
import { eveningState, formatChance, hasEnoughData, intervalBar, scaleFor, verdictStyle } from './experiment-view';

describe('intervalBar', () => {
  it('interval crossing zero', () => {
    const b = intervalBar([-5, 10], 2, 10);
    expect(b.zero).toBe(50);
    expect(b.left).toBeCloseTo(25);
    expect(b.width).toBeCloseTo(75);
    expect(b.pointLeft).toBeCloseTo(60);
  });
  it('all-positive interval sits right of zero', () => {
    const b = intervalBar([2, 4], 3, 4);
    expect(b.left).toBeGreaterThan(50);
    expect(b.left + b.width).toBeCloseTo(100);
  });
  it('null ci gives zero-width bar', () => {
    const b = intervalBar(null, null, 5);
    expect(b).toEqual({ left: 50, width: 0, zero: 50, pointLeft: null });
  });
  it('clamps beyond scale', () => {
    const b = intervalBar([-50, 50], 0, 10);
    expect(b.left).toBe(0);
    expect(b.width).toBe(100);
  });
});

describe('scaleFor', () => {
  it('covers the outcome\'s own largest abs with headroom', () => {
    expect(scaleFor({ effect: 1, ci90: [-3, 5] })).toBeCloseTo(5.5);
    expect(scaleFor({ effect: -2, ci90: [-1.5, -0.5] })).toBeCloseTo(2.2);
  });
  it('is per outcome: a large-unit outcome does not squash a small one', () => {
    const hrv = { effect: 6, ci90: [2, 10] as [number, number] };
    const deep = { effect: 0.2, ci90: [0.05, 0.35] as [number, number] };
    const bar = intervalBar(deep.ci90, deep.effect, scaleFor(deep));
    expect(bar.left + bar.width).toBeCloseTo(50 + 50 / 1.1);
    expect(scaleFor(hrv)).toBeCloseTo(11);
  });
  it('falls back to 1 with no data', () => {
    expect(scaleFor({ effect: null, ci90: null })).toBe(1);
  });
});

describe('formatChance', () => {
  it('matches the CLI at the extremes', () => {
    expect(formatChance(1)).toBe('>99 %');
    expect(formatChance(0.996)).toBe('>99 %');
    expect(formatChance(0.994)).toBe('99 %');
    expect(formatChance(0)).toBe('<1 %');
    expect(formatChance(0.004)).toBe('<1 %');
    expect(formatChance(0.42)).toBe('42 %');
  });
});

describe('hasEnoughData', () => {
  const base = { effect: 1, ci90: [0, 2] as [number, number], verdict: 'unclear', enough_data: true };
  it('true with a verdict and an interval', () => {
    expect(hasEnoughData(base)).toBe(true);
  });
  it('false for too little data, enough_data false, or missing numbers', () => {
    expect(hasEnoughData({ ...base, verdict: 'too little data' })).toBe(false);
    expect(hasEnoughData({ ...base, enough_data: false })).toBe(false);
    expect(hasEnoughData({ ...base, ci90: null })).toBe(false);
  });
});

describe('verdictStyle', () => {
  it('maps the five verdicts to German', () => {
    expect(verdictStyle('likely helps').label).toBe('wirkt wahrscheinlich');
    expect(verdictStyle('likely harms').label).toBe('schadet wahrscheinlich');
    expect(verdictStyle('likely no effect').label).toBe('kein nennenswerter Effekt');
    expect(verdictStyle('unclear').label).toBe('unklar');
    expect(verdictStyle('too little data').label).toBe('zu wenig Daten');
  });
  it('unknown verdict passes through', () => {
    expect(verdictStyle('x').label).toBe('x');
  });
});

describe('eveningState', () => {
  it('classifies', () => {
    expect(eveningState({ date: '2026-12-01', answered: true, adherent: true }, '2026-12-08')).toBe('adherent');
    expect(eveningState({ date: '2026-12-01', answered: false, adherent: false }, '2026-12-08')).toBe('not-adherent');
    expect(eveningState({ date: '2026-12-08', answered: false, adherent: false }, '2026-12-08')).toBe('pending');
  });
  it('yesterday unanswered is pending, answered counts, older unanswered is a miss', () => {
    expect(eveningState({ date: '2026-12-07', answered: false, adherent: false }, '2026-12-08')).toBe('pending');
    expect(eveningState({ date: '2026-12-07', answered: true, adherent: false }, '2026-12-08')).toBe('not-adherent');
    expect(eveningState({ date: '2026-12-06', answered: false, adherent: false }, '2026-12-08')).toBe('not-adherent');
    expect(eveningState({ date: '2026-11-30', answered: false, adherent: false }, '2026-12-01')).toBe('pending');
  });
});
