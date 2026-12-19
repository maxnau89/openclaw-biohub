// Shapes + pure helpers for the Training tab (weekly sets per muscle).
// Data comes from `biohub training volume --json` via /api/training-volume.

export type VolumeMode = 'fractional' | 'direct';

export interface MuscleSets { direct: number; fractional: number }

export interface VolumeWeek {
  week_start: string;
  week: string;          // "2026-W51"
  partial: boolean;      // week still running
  sessions: number;
  sets: number;
  unmapped_sets: number;
  unknown_set_rows: number;
  muscles: Record<string, MuscleSets>;
}

export interface VolumeExercise {
  exercise: string;
  match: 'manual' | 'auto';
  slug: string;
  name: string;
  name_de: string | null;
  primary: string[];
  secondary: string[];
  sets: number;
}

export interface TrainingVolume {
  release: string;
  attribution: string;
  weights: { primary: number; secondary: number };
  range: { start: string; end: string };
  muscles: { name: string; name_de: string }[];
  weeks: VolumeWeek[];
  exercises: VolumeExercise[];
  unmapped: { exercise: string; sets: number }[];
  ignored: { exercise: string; sets: number }[];
  excluded_approx_rows: number;
}

/** Colour scale cap: this many weekly sets (or more) is full intensity. */
export const SCALE_MAX = 20;

const EMPTY = [255, 255, 255] as const;     // drawn at low opacity
const FULL = [249, 115, 22] as const;       // orange-500

function hex(c: readonly number[]): string {
  return '#' + c.map(v => Math.round(v).toString(16).padStart(2, '0')).join('');
}

/** Fill colour + opacity for a set count on the heatmap. 0 sets stays a faint
 *  outline so "not trained" is visibly different from "a little". */
export function heat(sets: number, max = SCALE_MAX): { fill: string; opacity: number } {
  if (!(sets > 0)) return { fill: hex(EMPTY), opacity: 0.06 };
  const t = Math.min(sets / max, 1);
  const c = EMPTY.map((e, i) => e + (FULL[i] - e) * (0.35 + 0.65 * t));
  return { fill: hex(c), opacity: 0.35 + 0.6 * t };
}

export function setsFor(week: VolumeWeek | undefined, muscle: string, mode: VolumeMode): number {
  return week?.muscles[muscle]?.[mode] ?? 0;
}

/** Default week to show: the latest complete week, else the latest week. */
export function defaultWeekIndex(weeks: VolumeWeek[]): number {
  for (let i = weeks.length - 1; i >= 0; i--) if (!weeks[i].partial) return i;
  return weeks.length - 1;
}

/** Mean over complete weeks that had at least one session (deload or
 *  holiday weeks with zero sessions would drag the mean to nonsense). */
export function averageSets(weeks: VolumeWeek[], muscle: string, mode: VolumeMode): number | null {
  const used = weeks.filter(w => !w.partial && w.sessions > 0);
  if (!used.length) return null;
  return used.reduce((s, w) => s + setsFor(w, muscle, mode), 0) / used.length;
}

export function fmtSets(n: number): string {
  if (n === 0) return '–';
  return Number.isInteger(n) ? String(n) : n.toFixed(1);
}
