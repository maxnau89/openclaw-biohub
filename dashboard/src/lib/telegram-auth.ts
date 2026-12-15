// Telegram Mini App initData verification
// https://core.telegram.org/bots/webapps#validating-data-received-via-the-mini-app
import { createHmac, timingSafeEqual } from 'node:crypto';

export type InitDataResult = { ok: true; userId: string } | { ok: false; reason: string };

const MAX_AGE_S = 24 * 3600;
const MAX_FUTURE_S = 300;

export function verifyInitData(
  initData: string,
  botToken: string,
  allowedIds: string[],
  now: number = Date.now(),
): InitDataResult {
  if (!initData || !botToken) return { ok: false, reason: 'missing initData or bot token' };
  const params = new URLSearchParams(initData);
  const hash = params.get('hash');
  if (!hash) return { ok: false, reason: 'missing hash' };

  const dataCheckString = [...params.entries()]
    .filter(([k]) => k !== 'hash')
    .sort(([a], [b]) => (a < b ? -1 : a > b ? 1 : 0))
    .map(([k, v]) => `${k}=${v}`)
    .join('\n');
  const secret = createHmac('sha256', 'WebAppData').update(botToken).digest();
  const expected = createHmac('sha256', secret).update(dataCheckString).digest();

  const given = Buffer.from(hash, 'hex');
  if (given.length !== expected.length || !timingSafeEqual(given, expected)) {
    return { ok: false, reason: 'bad signature' };
  }

  const authDate = Number(params.get('auth_date'));
  if (!Number.isFinite(authDate) || authDate <= 0) return { ok: false, reason: 'missing auth_date' };
  if (now / 1000 - authDate > MAX_AGE_S) return { ok: false, reason: 'initData expired' };
  if (authDate - now / 1000 > MAX_FUTURE_S) return { ok: false, reason: 'auth_date in the future' };

  let userId: string;
  try {
    const u = JSON.parse(params.get('user') ?? '');
    if (u?.id === undefined || u?.id === null) throw new Error('no id');
    userId = String(u.id);
  } catch {
    return { ok: false, reason: 'missing user' };
  }

  const allow = allowedIds.map((s) => s.trim()).filter(Boolean);
  if (!allow.includes(userId)) return { ok: false, reason: 'user not allowed' };
  return { ok: true, userId };
}

/**
 * Request gate for the check-in/experiments routes (fail closed).
 * - no TELEGRAM_BOT_TOKEN: open (unchanged behaviour)
 * - initData present: must verify (token required, else 401)
 * - token set, no initData: 401 unless BIOHUB_CHECKIN_ALLOW_UNAUTHENTICATED=1
 */
export function authorizeRequest(
  initData: string | null | undefined,
  env: Record<string, string | undefined> = process.env,
  now: number = Date.now(),
): { ok: true } | { ok: false; status: 401 } {
  const token = env.TELEGRAM_BOT_TOKEN;
  if (initData) {
    if (!token) return { ok: false, status: 401 };
    const ids = (env.BIOHUB_TELEGRAM_USER_IDS || '').split(',');
    return verifyInitData(initData, token, ids, now).ok ? { ok: true } : { ok: false, status: 401 };
  }
  if (!token) return { ok: true };
  return env.BIOHUB_CHECKIN_ALLOW_UNAUTHENTICATED === '1' ? { ok: true } : { ok: false, status: 401 };
}
