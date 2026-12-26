// The browser half of make_screenshots.py: opens the made-up bins on the throw-away Home Assistant and saves pictures.
import fs from 'node:fs';
import path from 'node:path';
import { firefox, sleep } from './ff.mjs';

const [tokFile, outDir] = process.argv.slice(2);
const { base, client, tokens } = JSON.parse(fs.readFileSync(tokFile, 'utf8'));
const t = { ...tokens.Family, hassUrl: base, clientId: client, expires: Date.now() + tokens.Family.expires_in * 1000 };
const preload = `() => {
  try { localStorage.setItem('hassTokens', ${JSON.stringify(JSON.stringify(t))}); } catch (e) {}
  window.__deep = (sel, root) => { root = root || document; const hit = root.querySelector(sel); if (hit) return hit;
    for (const el of root.querySelectorAll('*')) { if (el.shadowRoot) { const r = window.__deep(sel, el.shadowRoot); if (r) return r; } } return null; };
  window.__q = sel => { const p = window.__deep('storage-bins-panel'); return p && p.shadowRoot ? p.shadowRoot.querySelector(sel) : null; };
  window.__txt = sel => { const el = window.__q(sel); return el ? el.textContent : null; };
  window.__type = (sel, v) => { const el = window.__q(sel); el.value = v; el.dispatchEvent(new Event('input', { bubbles: true })); return true; };
  window.__loaded = () => { const p = window.__deep('storage-bins-panel'); return !!p && Array.from(p.shadowRoot.querySelectorAll('img')).every(i => i.complete && i.naturalWidth > 0); };
}`;
const ff = await firefox();
let ok = true;
const step = async (name, ready) => { if (!await ff.until(ready, 60000, 400)) { ok = false; console.log('not ready:', name); } await ff.until('window.__loaded()', 15000, 300); await sleep(800); await ff.shot(path.join(outDir, name + '.png')); console.log('saved', name); };
try {
  await ff.preload(preload);
  await ff.viewport(412, 860);                                    // a phone
  await ff.go(base + '/storage-bins');
  await step('list', `!!(window.__q && window.__q('#list'))`);
  await ff.ev(`window.__type('#search', 'tape')`);
  await sleep(700);
  await step('search', `!!window.__q('#list')`);
  await ff.go(base + '/storage-bins/7');
  await step('bin', `window.__txt && window.__txt('#title') === 'Bin 7'`);
  await ff.viewport(1000, 760);                                   // a tablet
  await ff.go(base + '/storage-bins/labels');
  await step('labels', `!!(window.__q && window.__q('#labels-view'))`);
} finally { await ff.close(); }
process.exit(ok ? 0 : 1);
