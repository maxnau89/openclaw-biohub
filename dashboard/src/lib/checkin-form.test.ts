import { describe, expect, it } from 'vitest';
import { formToAnswers, headerText, isInsideTelegram, proposalToForm, stepDose, type ProposalItem } from './checkin-form';

const item = (o: Partial<ProposalItem>): ProposalItem => ({
  item_id: 1, kind: 'supplement', label: 'Magnesium', done: 1, dose: 400, unit: 'mg',
  confidence: 0.9, unsure: false, from_experiment: false, ...o,
});

describe('proposalToForm / formToAnswers', () => {
  it('unchanged form yields the proposal values', () => {
    const items = [item({}), item({ item_id: 2, kind: 'behaviour', label: 'Sauna', done: 0, dose: null, unit: null, unsure: true })];
    const answers = formToAnswers(proposalToForm({ items }));
    expect(answers).toEqual([
      { item_id: 1, done: true, dose: 400 },
      { item_id: 2, done: false, dose: null },
    ]);
  });
  it('carries unsure and experiment flags', () => {
    const [r] = proposalToForm({ items: [item({ unsure: true, from_experiment: true })] });
    expect(r.unsure && r.from_experiment).toBe(true);
  });
});

describe('proposalToForm edge cases', () => {
  it('accepts boolean done and maps a NaN dose to null', () => {
    const f = proposalToForm({ items: [item({ done: true, dose: NaN }), item({ item_id: 2, done: false, dose: 5 })] });
    expect(f[0].done).toBe(true);
    expect(f[0].dose).toBeNull();
    expect(f[1].done).toBe(false);
    expect(formToAnswers(f)[0]).toEqual({ item_id: 1, done: true, dose: null });
  });
});

describe('stepDose', () => {
  it('mg steps by 50, g/other by 1', () => {
    expect(stepDose(400, 'mg', 1)).toBe(450);
    expect(stepDose(5, 'g', 1)).toBe(6);
    expect(stepDose(5, null, -1)).toBe(4);
    expect(stepDose(2, 'IE', 1)).toBe(3);
  });
  it('never below 0', () => {
    expect(stepDose(20, 'mg', -1)).toBe(0);
    expect(stepDose(0, 'g', -1)).toBe(0);
    expect(stepDose(null, 'mg', -1)).toBe(0);
  });
  it('null starts from 0 going up', () => {
    expect(stepDose(null, 'mg', 1)).toBe(50);
  });
});

describe('headerText', () => {
  it('yesterday', () => {
    expect(headerText('2026-12-07', '2026-12-08')).toBe('Check-in für gestern (Mo)');
  });
  it('other date', () => {
    expect(headerText('2026-12-05', '2026-12-08')).toBe('Check-in für Sa 2026-12-05');
  });
  it('month boundary', () => {
    expect(headerText('2026-11-30', '2026-12-01')).toBe('Check-in für gestern (Mo)');
  });
});

describe('isInsideTelegram', () => {
  it('only a non-empty initData string counts', () => {
    expect(isInsideTelegram({ initData: 'query_id=1&hash=x' })).toBe(true);
    expect(isInsideTelegram({ initData: '' })).toBe(false); // script loaded in a browser
    expect(isInsideTelegram({})).toBe(false);
    expect(isInsideTelegram({ initData: 42 })).toBe(false);
    expect(isInsideTelegram(undefined)).toBe(false);
    expect(isInsideTelegram(null)).toBe(false);
  });
});
