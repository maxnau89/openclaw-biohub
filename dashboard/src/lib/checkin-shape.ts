// Shape check for POSTed answers; mirrors biohub.checkin.validate_answers.
export function answersShapeError(answers: unknown): string | null {
  if (!Array.isArray(answers)) return 'answers must be an array';
  for (const a of answers) {
    if (typeof a !== 'object' || a === null || Array.isArray(a)) return 'each answer must be an object';
    const { item_id, done, dose } = a as Record<string, unknown>;
    if (!Number.isInteger(item_id)) return 'item_id must be an integer';
    if (!(typeof done === 'boolean' || done === 0 || done === 1)) return 'done must be 0/1 or a boolean';
    if (dose !== undefined && dose !== null && !(typeof dose === 'number' && Number.isFinite(dose))) {
      return 'dose must be null or a finite number';
    }
  }
  return null;
}

export function isJsonObject(v: unknown): v is Record<string, unknown> {
  return typeof v === 'object' && v !== null && !Array.isArray(v);
}

/** Answer channel for a POSTed check-in: 'miniapp' only with Telegram initData. */
export function saveChannel(initData: string | null | undefined): 'miniapp' | 'dashboard' {
  return initData ? 'miniapp' : 'dashboard';
}
