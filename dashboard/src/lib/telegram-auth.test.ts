import { createHmac } from 'node:crypto';
import { describe, expect, it } from 'vitest';
import { authorizeRequest, verifyInitData } from './telegram-auth';

const TOKEN = '123456:TEST-token';
const NOW = 1_800_000_000_000; // ms

function build(
  fields: Record<string, string>,
  token = TOKEN,
): string {
  const dcs = Object.keys(fields)
    .sort()
    .map((k) => `${k}=${fields[k]}`)
    .join('\n');
  const secret = createHmac('sha256', 'WebAppData').update(token).digest();
  const hash = createHmac('sha256', secret).update(dcs).digest('hex');
  return new URLSearchParams({ ...fields, hash }).toString();
}

const user = (id: number) => JSON.stringify({ id, first_name: 'Max' });
const fresh = () => String(Math.floor(NOW / 1000) - 60);

describe('verifyInitData', () => {
  it('accepts valid initData of an allowlisted user', () => {
    const d = build({ auth_date: fresh(), query_id: 'AAH', user: user(42) });
    expect(verifyInitData(d, TOKEN, ['7', ' 42 '], NOW)).toEqual({ ok: true, userId: '42' });
  });

  it('rejects a tampered hash', () => {
    const d = build({ auth_date: fresh(), user: user(42) });
    const bad = d.replace(/hash=[0-9a-f]/, (m) => m.slice(0, -1) + (m.endsWith('0') ? '1' : '0'));
    expect(verifyInitData(bad, TOKEN, ['42'], NOW).ok).toBe(false);
  });

  it('rejects tampered payload', () => {
    const d = build({ auth_date: fresh(), user: user(42) });
    const bad = d.replace(encodeURIComponent(user(42)), encodeURIComponent(user(43)));
    expect(verifyInitData(bad, TOKEN, ['43'], NOW).ok).toBe(false);
  });

  it('rejects a hash made with another bot token', () => {
    const d = build({ auth_date: fresh(), user: user(42) }, 'other:token');
    expect(verifyInitData(d, TOKEN, ['42'], NOW).ok).toBe(false);
  });

  it('rejects a user not on the allowlist', () => {
    const d = build({ auth_date: fresh(), user: user(99) });
    const r = verifyInitData(d, TOKEN, ['42'], NOW);
    expect(r.ok).toBe(false);
  });

  it('rejects an empty allowlist', () => {
    const d = build({ auth_date: fresh(), user: user(42) });
    expect(verifyInitData(d, TOKEN, [], NOW).ok).toBe(false);
  });

  it('rejects auth_date older than 24 h', () => {
    const old = String(Math.floor(NOW / 1000) - 25 * 3600);
    const d = build({ auth_date: old, user: user(42) });
    expect(verifyInitData(d, TOKEN, ['42'], NOW).ok).toBe(false);
  });

  it('rejects missing hash', () => {
    const p = new URLSearchParams({ auth_date: fresh(), user: user(42) });
    expect(verifyInitData(p.toString(), TOKEN, ['42'], NOW).ok).toBe(false);
  });

  it('rejects missing/invalid user and auth_date', () => {
    expect(verifyInitData(build({ auth_date: fresh() }), TOKEN, ['42'], NOW).ok).toBe(false);
    expect(verifyInitData(build({ auth_date: fresh(), user: 'x' }), TOKEN, ['42'], NOW).ok).toBe(false);
    expect(verifyInitData(build({ user: user(42) }), TOKEN, ['42'], NOW).ok).toBe(false);
  });
});

describe('verifyInitData future auth_date', () => {
  it('rejects auth_date more than 300 s in the future', () => {
    const d = build({ auth_date: String(Math.floor(NOW / 1000) + 400), user: user(42) });
    expect(verifyInitData(d, TOKEN, ['42'], NOW).ok).toBe(false);
  });
  it('tolerates small clock skew', () => {
    const d = build({ auth_date: String(Math.floor(NOW / 1000) + 100), user: user(42) });
    expect(verifyInitData(d, TOKEN, ['42'], NOW).ok).toBe(true);
  });
});

describe('authorizeRequest', () => {
  const good = () => build({ auth_date: fresh(), user: user(42) });
  const env = { TELEGRAM_BOT_TOKEN: TOKEN, BIOHUB_TELEGRAM_USER_IDS: '42' };

  it('is open without a bot token and without initData', () => {
    expect(authorizeRequest(null, {}, NOW).ok).toBe(true);
  });
  it('rejects initData when no token is configured', () => {
    expect(authorizeRequest(good(), {}, NOW).ok).toBe(false);
  });
  it('requires initData when the token is set', () => {
    expect(authorizeRequest(null, env, NOW)).toEqual({ ok: false, status: 401 });
    expect(authorizeRequest('', env, NOW).ok).toBe(false);
  });
  it('accepts valid initData and rejects invalid when token is set', () => {
    expect(authorizeRequest(good(), env, NOW).ok).toBe(true);
    expect(authorizeRequest(good(), { ...env, BIOHUB_TELEGRAM_USER_IDS: '7' }, NOW).ok).toBe(false);
    expect(authorizeRequest('hash=00', env, NOW).ok).toBe(false);
  });
  it('allows missing initData only with the explicit opt-out, still verifying present initData', () => {
    const open = { ...env, BIOHUB_CHECKIN_ALLOW_UNAUTHENTICATED: '1' };
    expect(authorizeRequest(null, open, NOW).ok).toBe(true);
    expect(authorizeRequest('hash=00', open, NOW).ok).toBe(false);
    expect(authorizeRequest(good(), open, NOW).ok).toBe(true);
  });
  it('opt-out must be exactly "1"', () => {
    expect(authorizeRequest(null, { ...env, BIOHUB_CHECKIN_ALLOW_UNAUTHENTICATED: 'true' }, NOW).ok).toBe(false);
  });
});
