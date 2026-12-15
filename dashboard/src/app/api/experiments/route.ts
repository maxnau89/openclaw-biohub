import { NextRequest, NextResponse } from 'next/server';
import { runBiohub } from '@/lib/biohub-cli';
import { mapSettledLimited, selectExperiments } from '@/lib/experiments-select';

export const dynamic = 'force-dynamic';

// Each report is a Python process: at most two at a time.
const CONCURRENCY = 2;

export async function GET(_req: NextRequest) {
  // Read-only dashboard route, like the other dashboard APIs: no Telegram
  // gate here (the page is opened in a normal browser). Only the write
  // endpoint /api/checkin is gated by Telegram initData.
  try {
    const all = (await runBiohub(['experiment', 'status'])) as { id: number; status: string }[];
    const status = selectExperiments(all);
    const settled = await mapSettledLimited(status, CONCURRENCY,
      (e) => runBiohub(['experiment', 'report', String(e.id), '--json']));
    const reports = settled.map((r, i) => {
      if (r.status === 'fulfilled') return r.value;
      console.error('experiment report failed', status[i].id, r.reason instanceof Error ? r.reason.message : r.reason);
      return { id: status[i].id, error: 'report unavailable' };
    });
    return NextResponse.json({ status, reports });
  } catch (e) {
    console.error('experiments unavailable', e instanceof Error ? e.message : e);
    return NextResponse.json({ error: 'experiments unavailable' }, { status: 500 });
  }
}
