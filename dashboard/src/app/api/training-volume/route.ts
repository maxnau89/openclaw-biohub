import { NextRequest, NextResponse } from 'next/server';
import { runBiohub } from '@/lib/biohub-cli';

export const dynamic = 'force-dynamic';

// Read-only, like the other dashboard APIs. Weekly sets per muscle from
// `biohub training volume --json`.
export async function GET(req: NextRequest) {
  const raw = Number(req.nextUrl.searchParams.get('weeks') ?? 8);
  const weeks = Number.isInteger(raw) && raw >= 1 && raw <= 52 ? raw : 8;
  try {
    const data = await runBiohub(['training', 'volume', '--weeks', String(weeks), '--json']);
    return NextResponse.json(data);
  } catch (e) {
    console.error('training volume unavailable', e instanceof Error ? e.message : e);
    return NextResponse.json({ error: 'training volume unavailable' }, { status: 500 });
  }
}
