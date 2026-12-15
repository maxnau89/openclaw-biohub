import { NextRequest, NextResponse } from 'next/server';
import { runBiohub } from '@/lib/biohub-cli';
import { authorizeRequest } from '@/lib/telegram-auth';
import { answersShapeError, isJsonObject, saveChannel } from '@/lib/checkin-shape';

export const dynamic = 'force-dynamic';

const DATE_RE = /^\d{4}-\d{2}-\d{2}$/;

function validDate(d: unknown): d is string {
  if (typeof d !== 'string' || !DATE_RE.test(d)) return false;
  const t = new Date(`${d}T00:00:00Z`);
  return !Number.isNaN(t.getTime()) && t.toISOString().slice(0, 10) === d;
}

/** Generic message to the client; the CLI's stderr only goes to the server log. */
function failure(e: unknown, message: string) {
  console.error(message, e instanceof Error ? e.message : e);
  return NextResponse.json({ error: message }, { status: 500 });
}

// ─── GET: pre-filled proposal ──────────────────────────────────────────────
export async function GET(req: NextRequest) {
  if (!authorizeRequest(req.headers.get('x-telegram-init-data')).ok) {
    return NextResponse.json({ error: 'unauthorized' }, { status: 401 });
  }
  const date = req.nextUrl.searchParams.get('date');
  if (date !== null && !validDate(date)) {
    return NextResponse.json({ error: 'date must be YYYY-MM-DD' }, { status: 400 });
  }
  try {
    const args = ['checkin', 'show', '--json'];
    if (date) args.push('--date', date);
    return NextResponse.json(await runBiohub(args));
  } catch (e) {
    return failure(e, 'check-in unavailable');
  }
}

// ─── POST: save answers (Mini App) ─────────────────────────────────────────
export async function POST(req: NextRequest) {
  let parsed: unknown;
  try {
    parsed = await req.json();
  } catch {
    return NextResponse.json({ error: 'invalid JSON body' }, { status: 400 });
  }
  if (!isJsonObject(parsed)) {
    return NextResponse.json({ error: 'body must be a JSON object' }, { status: 400 });
  }
  const body = parsed as { date?: unknown; answers?: unknown; initData?: unknown };

  const initData =
    (typeof body.initData === 'string' && body.initData) ||
    req.headers.get('x-telegram-init-data') ||
    '';
  if (!authorizeRequest(initData).ok) {
    return NextResponse.json({ error: 'unauthorized' }, { status: 401 });
  }

  if (!validDate(body.date)) {
    return NextResponse.json({ error: 'date must be YYYY-MM-DD' }, { status: 400 });
  }
  const shapeError = answersShapeError(body.answers);
  if (shapeError) {
    return NextResponse.json({ error: shapeError }, { status: 400 });
  }

  // 'miniapp' only for a real Telegram launch; a browser save (allowed via
  // BIOHUB_CHECKIN_ALLOW_UNAUTHENTICATED or with no bot token) is 'dashboard'.
  const channel = saveChannel(initData);
  try {
    const result = await runBiohub(
      ['checkin', 'save', '--date', body.date, '--channel', channel, '--json-stdin'],
      JSON.stringify({ answers: body.answers }),
    );
    return NextResponse.json(result);
  } catch (e) {
    return failure(e, 'saving check-in failed');
  }
}
