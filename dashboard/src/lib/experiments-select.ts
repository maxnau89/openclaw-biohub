// Server-side helpers for /api/experiments (kept pure for tests).

export const RECENT_FINISHED = 5;

/** Running experiments + the `recent` most recent finished ones (by id), in input order. */
export function selectExperiments<T extends { id: number; status: string }>(all: T[], recent = RECENT_FINISHED): T[] {
  const finished = all.filter((e) => e.status === 'finished').sort((a, b) => a.id - b.id);
  const keep = new Set([
    ...all.filter((e) => e.status === 'running').map((e) => e.id),
    ...(recent > 0 ? finished.slice(-recent) : []).map((e) => e.id),
  ]);
  return all.filter((e) => keep.has(e.id));
}

/** Like Promise.allSettled(xs.map(fn)) but with at most `limit` calls in flight. */
export async function mapSettledLimited<T, R>(
  xs: T[], limit: number, fn: (x: T) => Promise<R>,
): Promise<PromiseSettledResult<R>[]> {
  const out: PromiseSettledResult<R>[] = new Array(xs.length);
  let next = 0;
  const worker = async () => {
    while (next < xs.length) {
      const i = next++;
      try {
        out[i] = { status: 'fulfilled', value: await fn(xs[i]) };
      } catch (reason) {
        out[i] = { status: 'rejected', reason };
      }
    }
  };
  await Promise.all(Array.from({ length: Math.max(1, Math.min(limit, xs.length)) }, worker));
  return out;
}
