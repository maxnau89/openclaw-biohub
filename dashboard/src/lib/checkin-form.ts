// Pure helpers for the /checkin Mini App page.

export interface ProposalItem {
  item_id: number;
  kind: string;
  label: string;
  done: number | boolean;
  dose: number | null;
  unit: string | null;
  confidence: number;
  unsure: boolean;
  from_experiment: boolean;
  from_answer?: boolean;
}

export interface TonightHint {
  experiment_id: number;
  item_id: number;
  label: string;
  arm: string;
  day: number;
  days: number;
}

export interface Proposal {
  date: string;
  weekday: string;
  already_answered: boolean;
  items: ProposalItem[];
  tonight: TonightHint[];
  miniapp_url: string | null;
}

export interface FormRow {
  item_id: number;
  label: string;
  unit: string | null;
  done: boolean;
  dose: number | null;
  unsure: boolean;
  from_experiment: boolean;
}

export interface AnswerPayload {
  item_id: number;
  done: boolean;
  dose: number | null;
}

export function proposalToForm(proposal: Pick<Proposal, 'items'>): FormRow[] {
  return proposal.items.map((i) => ({
    item_id: i.item_id,
    label: i.label,
    unit: i.unit ?? null,
    done: i.done === true || i.done === 1,
    dose: typeof i.dose === 'number' && Number.isFinite(i.dose) ? i.dose : null,
    unsure: !!i.unsure,
    from_experiment: !!i.from_experiment,
  }));
}

export function formToAnswers(form: FormRow[]): AnswerPayload[] {
  return form.map((r) => ({ item_id: r.item_id, done: r.done, dose: r.dose }));
}

export function doseStep(unit: string | null): number {
  return unit && unit.trim().toLowerCase() === 'mg' ? 50 : 1;
}

/** Step the dose up/down; never below 0. A missing dose starts at 0. */
export function stepDose(dose: number | null, unit: string | null, dir: 1 | -1): number {
  const next = (dose ?? 0) + dir * doseStep(unit);
  // avoid float drift (e.g. 0.1 steps) and negatives
  return Math.max(0, Math.round(next * 1000) / 1000);
}

const WEEKDAYS = ['So', 'Mo', 'Di', 'Mi', 'Do', 'Fr', 'Sa'];

function isoDay(d: Date): string {
  return d.toISOString().slice(0, 10);
}

/** `today` is a YYYY-MM-DD string (the caller's local date). */
export function headerText(date: string, today: string): string {
  const d = new Date(`${date}T00:00:00Z`);
  const wd = WEEKDAYS[d.getUTCDay()];
  const t = new Date(`${today}T00:00:00Z`);
  t.setUTCDate(t.getUTCDate() - 1);
  if (isoDay(t) === date) return `Check-in für gestern (${wd})`;
  return `Check-in für ${wd} ${date}`;
}

/**
 * Inside Telegram iff `WebApp.initData` is a non-empty string. The
 * telegram-web-app.js script also defines `window.Telegram.WebApp` in a
 * normal browser (with empty initData), so its mere presence means nothing.
 */
export function isInsideTelegram(wa: { initData?: unknown } | null | undefined): boolean {
  return typeof wa?.initData === 'string' && wa.initData.length > 0;
}
