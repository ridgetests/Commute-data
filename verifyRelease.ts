// Proves raw records are saved, using a pretend GitHub. No key, no network.
import { createServer } from 'node:http';
import { gunzipSync } from 'node:zlib';
import { putRelease } from './src/release';

let bad = 0;
const ok = (l: string, c: boolean) => { console.log(`${c ? '✓' : '✗'} ${l}`); if (!c) bad++; };
type Asset = { id: number; name: string; size: number; state: string; body: Buffer };
let release: any = null; let assets: Asset[] = []; let mode = ''; let created = 0; let uploads = 0;
const srv = createServer((q, r) => {
  const parts: Buffer[] = [];
  q.on('data', (d) => parts.push(d));
  q.on('end', () => {
    const body = Buffer.concat(parts); const u = new URL(q.url!, 'http://x');
    const send = (s: number, j: unknown = {}) => { r.writeHead(s, { 'content-type': 'application/json' }); r.end(JSON.stringify(j)); };
    if (q.headers.authorization !== 'Bearer t') return send(401);
    if (u.pathname.includes('/releases/tags/')) return release ? send(200, release) : send(404);
    if (q.method === 'POST' && u.pathname === '/repos/o/r/releases') {
      created++; const j = JSON.parse(body.toString());
      release = { id: 7, tag_name: j.tag_name, upload_url: `http://localhost:${port}/up{?name,label}` };
      return send(201, release);
    }
    if (u.pathname === '/up') {
      uploads++;
      const name = u.searchParams.get('name')!;
      if (mode === 'down') return send(500);
      if (mode === 'flaky') { mode = ''; return send(502); }
      if (assets.some((a) => a.name === name)) return send(422);
      if (mode === 'half') { mode = ''; assets.push({ id: 9, name, size: 3, state: 'starter', body }); return send(502); }
      assets.push({ id: assets.length + 1, name, size: body.length, state: 'uploaded', body });
      if (mode === 'lost-reply') { mode = ''; return send(502); }
      return send(201);
    }
    if (q.method === 'DELETE') { const id = Number(u.pathname.split('/').pop()); assets = assets.filter((a) => a.id !== id); r.writeHead(204); return r.end(); }
    if (u.pathname.endsWith('/assets')) return send(200, assets);
    send(404);
  });
});
await new Promise<void>((r) => srv.listen(0, r));
const port = (srv.address() as any).port;
Object.assign(process.env, { GITHUB_API_URL: `http://localhost:${port}`, GITHUB_REPOSITORY: 'o/r', GITHUB_TOKEN: 't', RELEASE_RETRY_MS: '5' });
const rows = [{ a: 1 }, { a: 2 }]; const at = (m: number) => new Date(Date.UTC(2026, 11, 26, 10, m));
const read = (i: number) => gunzipSync(assets[i].body).toString().trim().split('\n').map((l) => JSON.parse(l));

let r = await putRelease('runtimes', rows, at(0));
ok('creates the month release and saves', r.ok && created === 1 && release.tag_name === 'raw-2026-12');
ok('records come back identical', JSON.stringify(read(0)) === JSON.stringify(rows));
r = await putRelease('platforms', rows, at(0));
ok('reuses the release', r.ok && created === 1 && assets.length === 2);
mode = 'flaky'; r = await putRelease('runtimes', rows, at(1));
ok('retries after a blip', r.ok && assets.length === 3);
mode = 'lost-reply'; r = await putRelease('runtimes', rows, at(2));
ok('saved but reply lost: no duplicate', r.ok && assets.length === 4);
mode = 'half'; r = await putRelease('runtimes', rows, at(3));
ok('half-finished upload is replaced', r.ok && assets.length === 5 && assets[4].state === 'uploaded');
mode = 'down'; uploads = 0; r = await putRelease('runtimes', rows, at(4));
ok('GitHub down: says NOT SAVED, does not crash', !r.ok && r.where.startsWith('NOT SAVED') && uploads === 3);
uploads = 0; r = await putRelease('runtimes', [], at(5));
ok('nothing to save = no upload', r.ok && uploads === 0);
delete process.env.GITHUB_TOKEN; r = await putRelease('runtimes', rows, at(6));
ok('no token: says discarded', !r.ok);
srv.close(); process.exitCode = bad ? 1 : 0;
