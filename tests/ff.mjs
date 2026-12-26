// Minimal headless-Firefox driver over WebDriver BiDi (no dependencies; Node 22+ global WebSocket).
import { spawn } from 'node:child_process';
import http from 'node:http';
import fs from 'node:fs';
import path from 'node:path';
import os from 'node:os';

const MIME = { '.html': 'text/html; charset=utf-8', '.js': 'text/javascript', '.json': 'application/json', '.png': 'image/png', '.css': 'text/css', '.xml': 'application/xml', '.txt': 'text/plain', '.svg': 'image/svg+xml', '.mp3': 'audio/mpeg' };
export function serve(root) {
  const hits = [], block = new Set();     // hits: every path that was asked for; block: paths to answer with 404
  return new Promise(res => {
    const srv = http.createServer((q, r) => {
      let p = decodeURIComponent(q.url.split('?')[0]); if (p === '/') p = '/index.html';
      hits.push(p);
      const f = path.join(root, path.normalize(p));
      if (block.has(p) || !f.startsWith(root) || !fs.existsSync(f) || fs.statSync(f).isDirectory()) { r.writeHead(404); r.end('nf'); return; }
      // Like the real host (checked on the live site 2026-12-25), a Range header is ignored: always the whole file.
      r.writeHead(200, { 'content-type': MIME[path.extname(f)] || 'application/octet-stream', 'cache-control': 'no-store' });
      fs.createReadStream(f).pipe(r);
    });
    srv.listen(0, '127.0.0.1', () => res({ srv, origin: 'http://127.0.0.1:' + srv.address().port, hits, block }));
  });
}
export async function firefox(prefs = {}) {
  const prof = fs.mkdtempSync(path.join(os.tmpdir(), 'ffrecap-'));
  const all = { 'browser.shell.checkDefaultBrowser': false, 'datareporting.policy.dataSubmissionEnabled': false, 'toolkit.telemetry.reportingpolicy.firstRun': false,
    'browser.aboutwelcome.enabled': false, 'app.update.enabled': false, 'dom.serviceWorkers.enabled': false, 'media.volume_scale': '0.0', ...prefs };
  fs.writeFileSync(path.join(prof, 'user.js'), Object.entries(all).map(([k, v]) => `user_pref(${JSON.stringify(k)}, ${JSON.stringify(v)});`).join('\n'));
  const proc = spawn('firefox', ['-headless', '--remote-debugging-port', '0', '-profile', prof, '-no-remote'], { stdio: ['ignore', 'ignore', 'pipe'], detached: true });
  const wsUrl = await new Promise((res, rej) => {
    let buf = ''; const t = setTimeout(() => rej(new Error('firefox did not start: ' + buf.slice(-300))), 30000);
    proc.stderr.on('data', d => { buf += d; const m = buf.match(/WebDriver BiDi listening on (ws:\/\/\S+)/); if (m) { clearTimeout(t); res(m[1]); } });
  });
  const ws = new WebSocket(wsUrl + '/session');
  await new Promise((res, rej) => { ws.onopen = res; ws.onerror = e => rej(new Error('ws error')); });
  let id = 0; const wait = new Map();
  ws.onmessage = ev => { const m = JSON.parse(ev.data); if (m.id && wait.has(m.id)) { const { res, rej } = wait.get(m.id); wait.delete(m.id); m.type === 'error' ? rej(new Error(wait.m + ' ' + m.error + ': ' + m.message)) : res(m.result); } };
  const cmd = (method, params = {}) => new Promise((res, rej) => { const i = ++id; wait.m = method; wait.set(i, { res, rej }); ws.send(JSON.stringify({ id: i, method, params })); });
  await cmd('session.new', { capabilities: {} });
  const ctx = (await cmd('browsingContext.create', { type: 'tab' })).context;
  let preload = null;
  const api = {
    cmd, ctx,
    async preload(fnSrc) { if (preload) await cmd('script.removePreloadScript', { script: preload }); preload = fnSrc ? (await cmd('script.addPreloadScript', { functionDeclaration: fnSrc })).script : null; },
    viewport: (width, height) => cmd('browsingContext.setViewport', { context: ctx, viewport: { width, height } }),
    go: url => cmd('browsingContext.navigate', { context: ctx, url, wait: 'complete' }),
    // A real (trusted) mouse click at viewport x,y. Unlike element.click() it counts as the person's own action,
    // which is what browsers require before they let a page start sound.
    async click(x, y) {
      await cmd('input.performActions', { context: ctx, actions: [{ type: 'pointer', id: 'mouse', parameters: { pointerType: 'mouse' },
        actions: [{ type: 'pointerMove', x: Math.round(x), y: Math.round(y) }, { type: 'pointerDown', button: 0 }, { type: 'pause', duration: 40 }, { type: 'pointerUp', button: 0 }] }] });
      await cmd('input.releaseActions', { context: ctx });
    },
    async ev(expr) {
      const r = await cmd('script.evaluate', { expression: `(async()=>JSON.stringify(await (${expr})))()`, target: { context: ctx }, awaitPromise: true, resultOwnership: 'none' });
      if (r.type === 'exception') throw new Error('page exception: ' + (r.exceptionDetails && r.exceptionDetails.text));
      return r.result.type === 'string' ? JSON.parse(r.result.value) : undefined;
    },
    async shot(file) { const r = await cmd('browsingContext.captureScreenshot', { context: ctx }); fs.writeFileSync(file, Buffer.from(r.data, 'base64')); },
    async until(expr, ms = 8000, step = 200) { const t0 = Date.now(); for (;;) { if (await api.ev(expr)) return true; if (Date.now() - t0 > ms) return false; await sleep(step); } },
    async close() { try { ws.close(); } catch (e) {} try { process.kill(-proc.pid, 'SIGKILL'); } catch (e) {} await sleep(300); try { fs.rmSync(prof, { recursive: true, force: true }); } catch (e) {} },
  };
  return api;
}
export const sleep = ms => new Promise(r => setTimeout(r, ms));
