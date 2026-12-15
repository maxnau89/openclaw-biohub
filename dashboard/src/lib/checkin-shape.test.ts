import { describe, expect, it } from 'vitest';
import { answersShapeError, isJsonObject, saveChannel } from './checkin-shape';

describe('answersShapeError', () => {
  it('accepts valid answers', () => {
    expect(answersShapeError([{ item_id: 1, done: 1, dose: 2.5 }, { item_id: 2, done: true, dose: null }, { item_id: 3, done: 0 }])).toBeNull();
    expect(answersShapeError([])).toBeNull();
  });
  it.each([
    ['not array', {}],
    ['null entry', [null]],
    ['string id', [{ item_id: '1', done: 1 }]],
    ['float id', [{ item_id: 1.5, done: 1 }]],
    ['missing id', [{ done: 1 }]],
    ['done 2', [{ item_id: 1, done: 2 }]],
    ['done string', [{ item_id: 1, done: 'yes' }]],
    ['dose string', [{ item_id: 1, done: 1, dose: '5' }]],
    ['dose NaN', [{ item_id: 1, done: 1, dose: NaN }]],
    ['dose Infinity', [{ item_id: 1, done: 1, dose: Infinity }]],
  ])('rejects %s', (_n, v) => {
    expect(answersShapeError(v)).not.toBeNull();
  });
});

describe('isJsonObject', () => {
  it('accepts only non-null, non-array objects', () => {
    expect(isJsonObject({})).toBe(true);
    for (const v of [null, [], 'x', 1, true, undefined]) expect(isJsonObject(v)).toBe(false);
  });
});

describe('saveChannel', () => {
  it('miniapp with initData, else dashboard', () => {
    expect(saveChannel('query_id=1&hash=x')).toBe('miniapp');
    expect(saveChannel('')).toBe('dashboard');
    expect(saveChannel(null)).toBe('dashboard');
    expect(saveChannel(undefined)).toBe('dashboard');
  });
});
