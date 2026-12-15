// Dashboard -> Python bridge. Always execFile (never a shell string).
import { execFile } from 'node:child_process';
import path from 'node:path';
import { PIPELINE_DIR } from '@/lib/paths';

// The `biohub` package lives at the repo root, next to `pipeline/`.
const REPO_ROOT = path.dirname(PIPELINE_DIR);

export function runBiohub(args: string[], stdin?: string): Promise<unknown> {
  return new Promise((resolve, reject) => {
    const child = execFile(
      'python3',
      ['-m', 'biohub', ...args],
      { cwd: REPO_ROOT, env: process.env, timeout: 20000, maxBuffer: 10 * 1024 * 1024 },
      (err, stdout, stderr) => {
        if (err) {
          const tail = String(stderr || err.message).trim().split('\n').slice(-3).join('\n');
          reject(new Error(tail.slice(-500)));
          return;
        }
        try {
          resolve(JSON.parse(stdout));
        } catch {
          reject(new Error('biohub returned non-JSON output'));
        }
      },
    );
    child.stdin?.on('error', () => {});
    if (stdin !== undefined) child.stdin?.end(stdin);
  });
}
