import { gzipSync } from 'node:zlib';
import type { SinkResult } from './sink';

// THE RAW ARCHIVE, KEPT AS GITHUB RELEASE FILES.
//
// Raw train movements were being thrown away at the end of every run, because
// the only place to put them (R2) was never set up. Release files are free, have
// no total size limit, and sit OUTSIDE git history, so they do not bloat the repo.
// Limits: 1,000 files per release, 2 GiB per file. One release a month keeps us
// far below both.
//
// PUBLIC: anyone can download these. TfL open data only. NEVER send Darwin (rail)
// data here: it has a one-year retention limit and its own terms.
//
// FAILS SAFE: never throws. Losing raw records is a shame, losing the model that
// is saved next to them would be a bug. But it does shout.

const API = () => process.env.GITHUB_API_URL ?? 'https://api.github.com';
const RETRY_MS = () => Number(process.env.RELEASE_RETRY_MS ?? 5000);

export const releaseConfigured = (): boolean =>
  Boolean(process.env.GITHUB_TOKEN && process.env.GITHUB_REPOSITORY);

const call = (url: string, init: RequestInit = {}) => fetch(url, {
  ...init,
  signal: AbortSignal.timeout(120_000),
  headers: {
    authorization: `Bearer ${process.env.GITHUB_TOKEN}`,
    accept: 'application/vnd.github+json',
    ...(init.headers as Record<string, string> | undefined),
  },
});

async function monthRelease(month: string): Promise<{ id: number; upload: string }> {
  const base = `${API()}/repos/${process.env.GITHUB_REPOSITORY}/releases`;
  const tag = `raw-${month}`;
  let res = await call(`${base}/tags/${tag}`);
  if (res.status === 404) {
    res = await call(base, {
      method: 'POST',
      body: JSON.stringify({
        tag_name: tag,
        name: `Raw TfL records ${month}`,
        body: 'Raw train movements and platforms, one pair of files per collector run. '
          + 'Gzipped, one JSON record per line. Powered by TfL Open Data.',
        prerelease: true,
        make_latest: 'false',
      }),
    });
  }
  if (!res.ok) throw new Error(`release ${tag}: HTTP ${res.status}`);
  const r = await res.json() as { id: number; upload_url: string };
  return { id: r.id, upload: r.upload_url.replace(/\{.*$/, '') };
}

// kind: 'runtimes' | 'platforms' | 'arrivals'. at: when the run finished.
export async function putRelease(kind: string, rows: unknown[], at: Date): Promise<SinkResult> {
  if (!rows.length) return { ok: true, bytes: 0, where: 'nothing to write' };
  const body = gzipSync(Buffer.from(rows.map((r) => JSON.stringify(r)).join('\n') + '\n', 'utf8'));
  if (!releaseConfigured()) {
    return { ok: false, bytes: body.length, where: 'no GitHub token, raw discarded' };
  }
  const iso = at.toISOString();
  const name = `${kind}-${iso.slice(0, 16).replace(':', '')}Z.jsonl.gz`;
  let why = '';
  for (let i = 0; i < 3; i++) {
    if (i) await new Promise((r) => setTimeout(r, RETRY_MS() * i));
    try {
      const rel = await monthRelease(iso.slice(0, 7));
      const res = await call(`${rel.upload}?name=${encodeURIComponent(name)}`, {
        method: 'POST', body, headers: { 'content-type': 'application/gzip' },
      });
      if (res.ok) return { ok: true, bytes: body.length, where: `release raw-${iso.slice(0, 7)}/${name}` };
      why = `upload HTTP ${res.status}`;
      // Already there: an earlier try landed but its reply was lost. Only trust it
      // if the size matches; a half-finished upload is removed and sent again.
      if (res.status === 422) {
        const base = `${API()}/repos/${process.env.GITHUB_REPOSITORY}/releases`;
        for (let page = 1; page <= 10; page++) {
          const list = await call(`${base}/${rel.id}/assets?per_page=100&page=${page}`);
          if (!list.ok) break;
          const found = await list.json() as { id: number; name: string; size: number; state: string }[];
          const a = found.find((x) => x.name === name);
          if (a?.state === 'uploaded' && a.size === body.length) {
            return { ok: true, bytes: body.length, where: `release raw-${iso.slice(0, 7)}/${name}` };
          }
          if (a) await call(`${base}/assets/${a.id}`, { method: 'DELETE' });
          if (a || found.length < 100) break;
        }
      }
    } catch (e) { why = (e as Error).message; }
  }
  return { ok: false, bytes: body.length, where: `NOT SAVED: ${why}` };
}
