// Pure view helpers for the /experiments page.

export const VERDICT_STYLE: Record<string, { label: string; colour: string }> = {
  'likely helps': { label: 'wirkt wahrscheinlich', colour: 'text-emerald-400' },
  'likely harms': { label: 'schadet wahrscheinlich', colour: 'text-red-400' },
  'likely no effect': { label: 'kein nennenswerter Effekt', colour: 'text-sky-300' },
  unclear: { label: 'unklar', colour: 'text-amber-400' },
  'too little data': { label: 'zu wenig Daten', colour: 'text-white/40' },
};

export function verdictStyle(verdict: string): { label: string; colour: string } {
  return VERDICT_STYLE[verdict] ?? { label: verdict, colour: 'text-white/50' };
}

export interface BarOutcome { effect: number | null; ci90: [number, number] | null }

/**
 * Symmetric half-width of one outcome's axis (>0): max(|lo|, |hi|, |effect|)
 * x 1.1. Per outcome, because outcomes have different units (ms, bpm, h, %).
 */
export function scaleFor(o: BarOutcome): number {
  let m = 0;
  for (const v of [o.effect, ...(o.ci90 ?? [])]) {
    if (typeof v === 'number' && Number.isFinite(v)) m = Math.max(m, Math.abs(v));
  }
  return m > 0 ? m * 1.1 : 1;
}

/** Same rule as the CLI's `_pct`: ">99 %" / "<1 %" at the extremes. */
export function formatChance(p: number): string {
  if (p >= 0.995) return '>99 %';
  if (p < 0.005) return '<1 %';
  return `${Math.round(p * 100)} %`;
}

/** Effect, interval and chance are only shown with enough data. */
export function hasEnoughData(o: BarOutcome & { verdict: string; enough_data?: boolean }): boolean {
  return o.verdict !== 'too little data' && o.enough_data !== false
    && o.effect != null && o.ci90 != null;
}

export interface Bar { left: number; width: number; zero: number; pointLeft: number | null }

const clampPct = (x: number) => Math.max(0, Math.min(100, x));

/** Percent geometry on an axis [-scaleMax, +scaleMax]; zero is always 50. */
export function intervalBar(ci90: [number, number] | null, effect: number | null, scaleMax: number): Bar {
  const s = scaleMax > 0 ? scaleMax : 1;
  const pos = (v: number) => clampPct(50 + (v / s) * 50);
  const pointLeft = effect == null || !Number.isFinite(effect) ? null : pos(effect);
  if (!ci90) return { left: 50, width: 0, zero: 50, pointLeft };
  const a = pos(Math.min(ci90[0], ci90[1]));
  const b = pos(Math.max(ci90[0], ci90[1]));
  return { left: a, width: b - a, zero: 50, pointLeft };
}

export type EveningState = 'adherent' | 'not-adherent' | 'pending';

export function eveningState(
  e: { date: string; answered: boolean; adherent: boolean }, today: string,
): EveningState {
  if (e.date >= today) return 'pending';
  // same rule as biohub's adherence: yesterday's answer is due this morning
  const y = new Date(`${today}T00:00:00Z`);
  y.setUTCDate(y.getUTCDate() - 1);
  if (!e.answered && e.date === y.toISOString().slice(0, 10)) return 'pending';
  return e.adherent ? 'adherent' : 'not-adherent';
}
