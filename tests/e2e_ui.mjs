// Page checks for the Bins add-on, in headless Firefox, against the throw-away Home Assistant that run_e2e.py starts.
//   node e2e_ui.mjs <tokens.json written by run_e2e.py> <folder for screenshots> <address of the stand-in photo AI>
// Uses the small Firefox driver from the dashboard tests (ff.mjs, next to this file).
import fs from 'node:fs';
import path from 'node:path';
import { firefox, sleep } from './ff.mjs';

const [tokFile, shotDir, aiUrl, printerUrl, houseName = 'Bin There'] = process.argv.slice(2);   // houseName: the name set for the sidebar
if (!tokFile || !shotDir || !aiUrl || !printerUrl) { console.log('usage: node e2e_ui.mjs <tokens.json> <screenshot folder> <stand-in AI address> <stand-in printer address>'); process.exit(2); }
// the stand-in photo AI started by run_e2e.py: 'ok' = it sees hand tools, 'down' = it gives an error,
// 'hold' = it keeps looking until it gets 'release'
const printerSet = told => fetch(printerUrl + '/mode', { method: 'POST', headers: { 'content-type': 'application/json' }, body: JSON.stringify(told) });
const printerMode = mode => printerSet({ mode });
// what the stand-in printer says it takes: like an HP inkjet (JPEG and more), or like a laser printer without JPEG
const HP_LIKE = { formats: ['application/vnd.hp-PCL', 'image/jpeg', 'image/urf', 'image/pwg-raster'], resolutions: [300, 600], types: ['sgray_8', 'srgb_8'] };
const LASER_LIKE = { formats: ['application/octet-stream', 'image/urf', 'image/pwg-raster'], resolutions: [300, 600], types: ['sgray_8', 'srgb_8'] };
const aiMode = mode => fetch(aiUrl + '/mode', { method: 'POST', headers: { 'content-type': 'application/json' }, body: JSON.stringify({ mode }) });
const { base, client, tokens } = JSON.parse(fs.readFileSync(tokFile, 'utf8'));
fs.mkdirSync(shotDir, { recursive: true });
let pass = 0, fail = 0;
const check = (name, ok, got) => { ok ? pass++ : fail++; console.log((ok ? 'PASS  ' : 'FAIL  ') + name + (ok ? '' : '   | got: ' + JSON.stringify(got === undefined ? null : got).slice(0, 300))); };

async function wsClient(token) {
  const ws = new WebSocket(base.replace('http', 'ws') + '/api/websocket');
  const waiting = new Map(); let id = 0;
  await new Promise((res, rej) => {
    ws.onerror = () => rej(new Error('websocket error'));
    ws.onmessage = ev => {
      const m = JSON.parse(ev.data);
      if (m.type === 'auth_required') ws.send(JSON.stringify({ type: 'auth', access_token: token }));
      else if (m.type === 'auth_ok') res();
      else if (m.id && waiting.has(m.id)) { waiting.get(m.id)(m); waiting.delete(m.id); }
    };
  });
  return {
    call: (type, extra = {}) => new Promise(res => { const i = ++id; waiting.set(i, res); ws.send(JSON.stringify({ id: i, type, ...extra })); }),
    close: () => ws.close(),
  };
}

function jpegSize(buf) {                       // width and height from a JPEG's frame header
  for (let i = 2; i + 9 < buf.length;) {
    if (buf[i] !== 0xFF) return null;
    const marker = buf[i + 1], len = buf.readUInt16BE(i + 2);
    if (marker >= 0xC0 && marker <= 0xCF && ![0xC4, 0xC8, 0xCC].includes(marker)) return { h: buf.readUInt16BE(i + 5), w: buf.readUInt16BE(i + 7) };
    i += 2 + len;
  }
  return null;
}

const preloadFor = name => {
  const t = { ...tokens[name], hassUrl: base, clientId: client, expires: Date.now() + tokens[name].expires_in * 1000 };
  return `() => {
    try { localStorage.setItem('hassTokens', ${JSON.stringify(JSON.stringify(t))}); } catch (e) {}
    window.__errs = [];
    // which commands Home Assistant answered with "unknown command" (to tell its own page's from this page's)
    window.__unknown = []; const sentTypes = {}; const wsSend = WebSocket.prototype.send;
    WebSocket.prototype.send = function (data) {
      try { const m = JSON.parse(data); for (const x of Array.isArray(m) ? m : [m]) if (x && x.id) sentTypes[x.id] = x.type; } catch (e) {}
      if (!this.__tapped) { this.__tapped = true; this.addEventListener('message', ev => {
        try { const m = JSON.parse(ev.data); for (const x of Array.isArray(m) ? m : [m]) if (x && x.type === 'result' && x.error && x.error.code === 'unknown_command') window.__unknown.push(String(sentTypes[x.id])); } catch (e) {} }); }
      return wsSend.call(this, data);
    };
    window.addEventListener('error', e => window.__errs.push({ m: String(e.message), f: String(e.filename || '') }));
    window.addEventListener('unhandledrejection', e => window.__errs.push({ m: 'rejection: ' + String(e.reason && (e.reason.message || e.reason.code) || e.reason), f: '' }));
    window.__deep = (sel, root) => { root = root || document; const hit = root.querySelector(sel); if (hit) return hit;
      for (const el of root.querySelectorAll('*')) { if (el.shadowRoot) { const r = window.__deep(sel, el.shadowRoot); if (r) return r; } } return null; };
    window.__p = () => window.__deep('storage-bins-panel');
    window.__q = sel => { const p = window.__p(); return p && p.shadowRoot ? p.shadowRoot.querySelector(sel) : null; };
    window.__qa = sel => { const p = window.__p(); return p && p.shadowRoot ? Array.from(p.shadowRoot.querySelectorAll(sel)) : []; };
    window.__txt = sel => { const el = window.__q(sel); return el ? el.textContent : null; };
    window.__type = (sel, v) => { const el = window.__q(sel); el.value = v; el.dispatchEvent(new Event('input', { bubbles: true })); return true; };
    window.__click = sel => { const el = window.__q(sel); if (!el) return false; el.click(); return true; };
    window.__fits = () => { const m = window.__q('main'); return document.documentElement.scrollWidth <= window.innerWidth + 1 && (!m || m.scrollWidth <= m.clientWidth + 1); };
  }`;
};
const ADD_PHOTO = `(async () => {
  const c = document.createElement('canvas'); c.width = 2400; c.height = 1800;
  const g = c.getContext('2d'); g.fillStyle = '#b5332e'; g.fillRect(0, 0, 2400, 1800); g.fillStyle = '#ffffff'; g.font = 'bold 420px sans-serif'; g.fillText('LIGHTS', 380, 1050);
  const blob = await new Promise(r => c.toBlob(r, 'image/jpeg', 0.92));
  const dt = new DataTransfer(); dt.items.add(new File([blob], 'photo.jpg', { type: 'image/jpeg' }));
  const inp = window.__q('#f-photo'); inp.files = dt.files; inp.dispatchEvent(new Event('change', { bubbles: true }));
  return true; })()`;

// Home Assistant's own pages report a few errors in this bare test setup (it has no history database, for example).
// Those are measured on one of its own pages first, so only errors that come with this page count.
// Its "Unknown command." error can come late, after that measuring: it is left out only when the commands that
// Home Assistant did not know were all its own (none of them a storage_bins/ command).
const baseline = async f => { await f.go(base + '/profile'); await sleep(6000); return new Set((await f.ev('window.__errs')).map(e => e.m)); };
const own = (errs, known, unknown) => errs.filter(e => e.f.includes('/storage_bins_static/') || (!known.has(e.m)
  && !(e.m === 'rejection: Unknown command.' && unknown.length > 0 && unknown.every(t => !t.startsWith('storage_bins')))));

const ff = await firefox();
let admin;
try {
  admin = await wsClient(tokens.Alex.access_token);
  for (const b of (await admin.call('storage_bins/list')).result.bins) await admin.call('storage_bins/delete', { number: b.number });

  // ---- phone width, family login ----
  await ff.viewport(412, 900);
  await ff.preload(preloadFor('Family'));
  const known = await baseline(ff);
  await ff.go(base + '/storage-bins');
  check('the Bins page opens for a family login', await ff.until(`!!(window.__q && (window.__q('#list') || window.__q('.empty')))`, 90000, 400), await ff.ev('document.title'));
  check('the page carries the name this house gave it in the settings', await ff.ev(`window.__txt('#title') === ${JSON.stringify(houseName)}`), await ff.ev(`window.__txt('#title')`));
  check('and so does the browser tab', (await ff.ev('document.title')).startsWith(houseName), await ff.ev('document.title'));
  check('with no bins it says how to start', await ff.until(`(window.__txt('.empty') || '').includes('Add bin')`), await ff.ev(`window.__txt('.empty')`));
  check('the sidebar button is there on a phone', await ff.ev(`!!window.__q('#menu')`), null);
  await ff.shot(path.join(shotDir, 'phone-empty.png'));

  // add a bin with a photo
  await ff.ev(`window.__click('#add')`);
  check('"Add bin" opens the form with the next free number filled in', await ff.until(`!!window.__q('#form') && window.__q('#f-number').value === '1'`), await ff.ev(`(window.__q('#f-number') || {}).value`));
  check('the address bar follows the screen', await ff.ev(`location.pathname`) === '/storage-bins/new', await ff.ev(`location.pathname`));
  await ff.ev(`window.__type('#f-name', 'Christmas lights') && window.__type('#f-location', 'Basement, back shelf') && window.__type('#f-contents', 'outdoor lights\\ntimer\\nextension cord')`);
  await ff.ev(ADD_PHOTO);
  check('a photo can be added to the form', await ff.until(`window.__qa('.fphoto').length === 1`, 20000), await ff.ev(`[window.__qa('.fphoto').length, window.__txt('#msg')]`));
  check('the photo helper offers what it saw, and leaves a name that was typed alone',
    await ff.until(`window.__qa('.sug').length === 3`, 15000) && await ff.ev(`window.__q('#f-name').value === 'Christmas lights' && !!window.__q('#use-name')`),
    await ff.ev(`[window.__qa('.sug').map(c => c.textContent), window.__q('#f-name').value, window.__txt('#ai')]`));
  await ff.shot(path.join(shotDir, 'phone-form.png'));
  await ff.ev(`window.__click('#save')`);
  check('saving shows the new bin', await ff.until(`!!window.__q('#bin') && window.__txt('#bin .name') === 'Christmas lights'`, 10000), await ff.ev(`[location.pathname, window.__txt('#msg')]`));
  check('the bin screen lists each thing on its own line', (await ff.ev(`window.__qa('#bin .items li').map(l => l.textContent)`)).join('|') === 'outdoor lights|timer|extension cord', await ff.ev(`window.__qa('#bin .items li').map(l => l.textContent)`));
  check('the bin screen shows its photo', await ff.until(`window.__qa('#bin .photos img').length === 1 && window.__qa('#bin .photos img')[0].naturalWidth > 0`, 10000), await ff.ev(`window.__qa('#bin .photos img').length`));
  await ff.shot(path.join(shotDir, 'phone-bin.png'));
  const saved = (await admin.call('storage_bins/list')).result.bins.find(b => b.number === 1);
  check('it was saved under the family login', !!saved && saved.created_by === 'Family' && saved.photos.length === 1, saved);
  if (saved && saved.photos.length) {
    const head = { Authorization: 'Bearer ' + tokens.Alex.access_token };
    const big = jpegSize(Buffer.from(await (await fetch(base + '/api/storage_bins/photo/' + saved.photos[0], { headers: head })).arrayBuffer()));
    const small = jpegSize(Buffer.from(await (await fetch(base + '/api/storage_bins/photo/' + saved.photos[0] + '?thumb=1', { headers: head })).arrayBuffer()));
    check('the photo was made smaller before it was sent (1600 wide)', !!big && big.w === 1600 && big.h === 1200, big);
    check('a small copy was sent for the list (320 wide)', !!small && small.w === 320 && small.h === 240, small);
  }

  // list + search
  await ff.ev(`window.__click('#back')`);
  check('back goes to the list, which shows the bin with its small photo',
    await ff.until(`window.__qa('.bin').length === 1 && !!window.__q('.bin img.thumb') && window.__q('.bin img.thumb').naturalWidth > 0`, 10000), await ff.ev(`window.__qa('.bin').length`));
  await admin.call('storage_bins/save', { bin: { number: 12, name: 'Camping', location: 'Garage', contents: 'tent\nsleeping bags\nlantern' } });
  check('a bin added by someone else shows up by itself', await ff.until(`window.__qa('.bin').length === 2`, 8000), await ff.ev(`window.__qa('.bin').length`));
  check('and the photos in the list are shown again after such an update', await ff.until(`!!window.__q('.bin img.thumb') && window.__q('.bin img.thumb').naturalWidth > 0`, 10000), await ff.ev(`window.__qa('.bin img.thumb').map(i => i.naturalWidth)`));
  await ff.ev(`window.__type('#search', 'lantern')`);
  check('search finds a bin by something inside it', await ff.until(`window.__qa('.bin').length === 1 && window.__qa('.bin')[0].dataset.number === '12'`), await ff.ev(`window.__qa('.bin').map(b => b.dataset.number)`));
  check('search shows the line that matched', (await ff.ev(`window.__txt('.bin .hit')`) || '').includes('lantern'), await ff.ev(`window.__txt('.bin .hit')`));
  await ff.shot(path.join(shotDir, 'phone-search.png'));
  await ff.ev(`window.__type('#search', 'BASEMENT')`);
  check('search finds a bin by its place, capitals or not', await ff.until(`window.__qa('.bin').length === 1 && window.__qa('.bin')[0].dataset.number === '1'`), await ff.ev(`window.__qa('.bin').map(b => b.dataset.number)`));
  await ff.ev(`window.__type('#search', '12')`);
  check('search finds a bin by its number', await ff.until(`window.__qa('.bin').length === 1 && window.__qa('.bin')[0].dataset.number === '12'`), await ff.ev(`window.__qa('.bin').map(b => b.dataset.number)`));
  await ff.ev(`window.__type('#search', 'zebra')`);
  check('search says so when nothing matches', await ff.until(`window.__qa('.bin').length === 0 && !!window.__q('.none')`), await ff.ev(`window.__qa('.bin').length`));
  await ff.ev(`window.__type('#search', '')`);
  check('the list fits the phone screen (no sideways scrolling)', await ff.ev(`window.__fits()`), await ff.ev(`[document.documentElement.scrollWidth, innerWidth]`));
  await ff.shot(path.join(shotDir, 'phone-list.png'));

  // odd text stays text
  await admin.call('storage_bins/save', { bin: { number: 13, name: '<img src=x onerror="window.__xss=1">', location: '<b>shelf</b>', contents: '<script>window.__xss=2</script>\n<img src=x onerror="window.__xss=3">' } });
  await ff.until(`window.__qa('.bin').length === 3`, 8000);
  await ff.ev(`window.__qa('.bin').find(b => b.dataset.number === '13').click()`);
  await ff.until(`!!window.__q('#bin')`); await sleep(500);
  check('odd text is shown as plain text and runs nothing', await ff.ev(`window.__xss === undefined && window.__txt('#bin .name') === '<img src=x onerror="window.__xss=1">' && window.__qa('#bin img').length === 0`), await ff.ev(`[window.__xss, window.__txt('#bin .name')]`));

  // edit
  await ff.ev(`window.__click('#edit')`);
  await ff.until(`!!window.__q('#form')`);
  await ff.ev(`window.__type('#f-number', '12')`); await ff.ev(`window.__click('#save')`);
  check('a number that is taken gives a clear message and keeps the form', await ff.until(`(window.__txt('#msg') || '').includes('Bin 12')`) && await ff.ev(`!!window.__q('#form')`), await ff.ev(`window.__txt('#msg')`));
  await ff.ev(`window.__type('#f-number', '14') && window.__type('#f-name', 'Paint')`);
  check('tapping a place suggestion fills the place in', await ff.ev(`(() => { const c = window.__qa('.chip').find(x => x.textContent === 'Garage'); if (!c) return false; c.click(); return window.__q('#f-location').value === 'Garage'; })()`), await ff.ev(`window.__qa('.chip').map(c => c.textContent)`));
  await ff.ev(`window.__click('#save')`);
  check('a bin can be renamed and renumbered', await ff.until(`!!window.__q('#bin') && window.__q('#bin').dataset.number === '14' && window.__txt('#bin .name') === 'Paint' && location.pathname === '/storage-bins/14'`), await ff.ev(`[location.pathname, window.__txt('#msg')]`));

  // delete, two steps
  await ff.ev(`window.__click('#delete')`);
  check('delete asks first', await ff.until(`!!window.__q('#delete-yes')`) && (await admin.call('storage_bins/list')).result.bins.some(b => b.number === 14), null);
  await ff.ev(`window.__click('#delete-yes')`);
  check('after "yes" the bin is gone and the list is back', await ff.until(`!window.__q('#bin') && window.__qa('.bin').length === 2`, 8000) && !(await admin.call('storage_bins/list')).result.bins.some(b => b.number === 14), await ff.ev(`location.pathname`));

  // leaving the form
  await ff.ev(`window.__click('#add')`); await ff.until(`!!window.__q('#form')`);
  await ff.ev(`window.__type('#f-name', 'Half typed')`); await ff.ev(`history.back()`);
  await ff.until(`!window.__q('#form') && !!window.__q('#list')`); await ff.ev(`window.__click('#add')`); await ff.until(`!!window.__q('#form')`);
  check('going back by accident keeps what was typed in the form', await ff.ev(`window.__q('#f-name').value`) === 'Half typed', await ff.ev(`window.__q('#f-name').value`));
  await ff.ev(`window.__click('#cancel')`);
  check('"Cancel" goes back to the list', await ff.until(`!window.__q('#form') && !!window.__q('#list') && location.pathname === '/storage-bins'`), await ff.ev(`location.pathname`));
  await ff.ev(`window.__click('#add')`); await ff.until(`!!window.__q('#form')`);
  check('and throws the unsaved text away', await ff.ev(`window.__q('#f-name').value`) === '', await ff.ev(`window.__q('#f-name').value`));
  await ff.ev(`window.__click('#cancel')`); await ff.until(`!window.__q('#form')`);

  // photo suggestions (the AI in this test is a stand-in that always "sees" hand tools)
  await ff.ev(`window.__click('#add')`); await ff.until(`!!window.__q('#form')`);
  await ff.ev(ADD_PHOTO);
  check('an empty name is filled in from the photo, and the page says so', await ff.until(`window.__q('#f-name').value === 'Hand tools' && (window.__txt('#ai') || '').includes('from the photo')`, 15000),
    await ff.ev(`[window.__q('#f-name').value, window.__txt('#ai')]`));
  check('what it saw is offered as plain text', await ff.ev(`JSON.stringify(window.__qa('.sug').map(c => c.textContent)) === JSON.stringify(['Screwdriver', 'Pliers', '<b>Hammer</b>']) && !window.__q('#form b')`),
    await ff.ev(`window.__qa('.sug').map(c => c.textContent)`));
  await ff.ev(`window.__qa('.sug')[0].click()`);
  check('tapping a suggestion adds it to the list', await ff.ev(`window.__q('#f-contents').value === 'Screwdriver' && window.__qa('.sug').length === 2`), await ff.ev(`[window.__q('#f-contents').value, window.__qa('.sug').length]`));
  await ff.ev(`window.__type('#f-contents', 'Screwdriver\\nWrench')`); await ff.ev(`window.__click('#sug-all')`);
  check('"Add all" puts the rest under what was typed', await ff.ev(`window.__q('#f-contents').value === 'Screwdriver\\nWrench\\nPliers\\n<b>Hammer</b>' && window.__qa('.sug').length === 0`), await ff.ev(`window.__q('#f-contents').value`));
  await aiMode('down');
  await ff.ev(ADD_PHOTO);
  check('when the photo helper does not answer, the photo is still added and a short note says so',
    await ff.until(`window.__qa('.fphoto').length === 2 && (window.__txt('#ai') || '').includes('could not')`, 15000) && await ff.ev(`!window.__q('#save').disabled`),
    await ff.ev(`[window.__qa('.fphoto').length, window.__txt('#ai')]`));
  await aiMode('ok');
  await ff.ev(`window.__click('#cancel')`); await ff.until(`!window.__q('#form')`);

  // saving before the AI has answered
  await aiMode('hold');
  await ff.ev(`window.__click('#add')`); await ff.until(`!!window.__q('#form')`);
  await ff.ev(`window.__type('#f-number', '30')`);
  await ff.ev(ADD_PHOTO);
  check('while the AI is looking, the form says the name will be added by itself', await ff.until(`window.__qa('.fphoto').length === 1 && (window.__txt('#ai') || '').includes('by itself')`, 20000), await ff.ev(`window.__txt('#ai')`));
  await ff.ev(`window.__click('#save')`);
  check('a bin can be saved while the AI is still looking at its photo', await ff.until(`!!window.__q('#bin') && window.__q('#bin').dataset.number === '30' && window.__txt('#bin .name') === 'Bin 30'`, 10000), await ff.ev(`[location.pathname, window.__txt('#bin .name'), window.__txt('#msg')]`));
  await aiMode('release');
  check('and the name shows up by itself when the AI answers', await ff.until(`window.__txt('#bin .name') === 'Hand tools'`, 10000),
    [await ff.ev(`window.__txt('#bin .name')`), 'in Home Assistant: ' + JSON.stringify(((await admin.call('storage_bins/list')).result.bins.find(b => b.number === 30) || {}).name)]);
  // a bin that has a photo and no name: opening its form asks the AI
  await aiMode('ok');
  const bin30 = ((await admin.call('storage_bins/list')).result.bins.find(b => b.number === 30) || { photos: [] });
  await admin.call('storage_bins/save', { bin: { original_number: 30, number: 30, name: '', photos: bin30.photos } });
  await ff.until(`window.__txt('#bin .name') === 'Bin 30'`, 8000);
  await ff.ev(`window.__click('#edit')`);
  check('opening the form of a bin with a photo and no name fills the name in from the photo', await ff.until(`!!window.__q('#form') && window.__q('#f-name').value === 'Hand tools'`, 15000), await ff.ev(`[(window.__q('#f-name') || {}).value, window.__txt('#ai')]`));
  await ff.ev(`window.__type('#f-name', '')`); await ff.ev(`window.__click('#save')`);
  await ff.until(`!!window.__q('#bin')`, 10000); await sleep(1500);
  check('a name the person took out on purpose is not put back', await ff.ev(`window.__txt('#bin .name') === 'Bin 30'`) && ((await admin.call('storage_bins/list')).result.bins.find(b => b.number === 30) || {}).name === '', await ff.ev(`window.__txt('#bin .name')`));
  await admin.call('storage_bins/delete', { number: 30 });

  // links straight to a bin (what a label's code opens)
  await ff.go(base + '/storage-bins/12');
  check('a link to a bin opens that bin', await ff.until(`!!window.__q('#bin') && window.__txt('#bin .name') === 'Camping'`, 60000, 400), await ff.ev(`location.pathname`));
  await ff.go(base + '/storage-bins/77');
  check('a link to a number that is not in the list offers to add it', await ff.until(`!!window.__q('#missing') && !!window.__q('#add-missing')`, 60000, 400), await ff.ev(`location.pathname`));
  await ff.ev(`window.__click('#add-missing')`);
  check('and the form opens with that number', await ff.until(`!!window.__q('#form') && window.__q('#f-number').value === '77'`), await ff.ev(`(window.__q('#f-number') || {}).value`));

  // labels
  await ff.go(base + '/storage-bins/labels');
  check('the labels screen shows one label per bin', await ff.until(`window.__qa('.label').length === 2`, 60000, 400), await ff.ev(`window.__qa('.label').length`));
  check('each label has its number, its name and a scan code that opens the bin in the Home Assistant app',
    await ff.ev(`(() => { const l = window.__qa('.label').find(x => x.dataset.number === '12'); return !!l && l.dataset.link === 'homeassistant://navigate/storage-bins/12' && l.querySelector('.lnum').textContent === '12' && l.querySelector('.lname').textContent === 'Camping' && (l.querySelector('svg.qr path').getAttribute('d') || '').length > 500; })()`),
    await ff.ev(`window.__qa('.label').map(l => [l.dataset.number, l.dataset.link])`));
  await ff.ev(`window.__type('#extra', '20-22, 30')`);
  check('labels for numbers not used yet can be added', await ff.until(`window.__qa('.label').length === 6`), await ff.ev(`window.__qa('.label').map(l => l.dataset.number)`));
  await ff.ev(`(() => { const p = window.__qa('.pick').find(x => x.dataset.number === '1'); p.checked = false; p.dispatchEvent(new Event('change', { bubbles: true })); return true; })()`);
  check('a bin can be left off the sheet', await ff.until(`window.__qa('.label').length === 5 && !window.__qa('.label').some(l => l.dataset.number === '1')`), await ff.ev(`window.__qa('.label').map(l => l.dataset.number)`));
  // "Print from this device": the same page pictures that go to the house printer, one picture per sheet of paper
  const stubPrint = `(() => { window.__printedPages = null; window.__p()._printFrame = f => { const d = f.contentDocument, imgs = Array.from(d.querySelectorAll('img'));
    window.__printedOther = d.body.children.length - imgs.length; window.__printedSrc = imgs.map(i => i.src);
    window.__printedCss = Array.from(d.querySelectorAll('style')).map(x => x.textContent).join(' ');
    window.__printedPages = imgs.map(i => [i.naturalWidth, i.naturalHeight]); }; return true; })()`;
  // how many dots of the first printed picture differ from the drawing for the house printer; and the ink where the
  // left cut line of the first column is (28-35 dots from the left, at 200 dots per inch)
  const printedVsDrawing = `(async () => { const m = await import('/storage_bins_static/sheet.js?v=3');
    const want = m.drawPage(m.pagesOf(window.__p()._labelList)[0], n => 'homeassistant://navigate/storage-bins/' + n, { cutLines: true });
    const img = new Image(); img.src = window.__printedSrc[0]; await img.decode();
    const c = document.createElement('canvas'); c.width = img.naturalWidth; c.height = img.naturalHeight; const g = c.getContext('2d'); g.drawImage(img, 0, 0);
    const a = g.getImageData(0, 0, c.width, c.height).data, b = want.getContext('2d').getImageData(0, 0, want.width, want.height).data;
    let differ = 0; for (let i = 0; i < a.length; i += 4) if (Math.abs(a[i] - b[i]) > 8) differ++;
    const line = g.getImageData(28, 150, 7, 300).data; let ink = 0; for (let i = 0; i < line.length; i += 4) if (line[i] < 190) ink++;
    return { differ: a.length === b.length ? differ : -1, cutLineInk: ink }; })()`;
  await ff.ev(stubPrint);
  await ff.ev(`window.__click('#print-here')`);
  check('"Print from this device" sends one picture per sheet of paper, and nothing else, to that device\'s print window',
    await ff.until(`Array.isArray(window.__printedPages) && window.__printedPages.length === 1`, 15000) && await ff.ev(`window.__printedOther === 0`), await ff.ev(`[window.__printedPages, window.__printedOther]`));
  check('the picture is a whole Letter page at 200 dots per inch, printed at its real size with no margins added',
    await ff.ev(`JSON.stringify(window.__printedPages) === '[[1700,2200]]' && /@page\\s*\\{[^}]*size:\\s*8\\.5in 11in[^}]*margin:\\s*0/.test(window.__printedCss || '') && /img\\s*\\{[^}]*width:\\s*8\\.5in[^}]*height:\\s*11in/.test(window.__printedCss || '')`),
    await ff.ev(`[window.__printedPages, window.__printedCss]`));
  let onPaper = await ff.ev(printedVsDrawing).catch(e => String(e));
  check('it is the same drawing that goes to the house printer (long names fit, nothing is cut off), with cut lines', onPaper && onPaper.differ === 0 && onPaper.cutLineInk > 100, onPaper);
  // the house printer (in this test a stand-in that keeps the pages; run_e2e.py looks at them afterwards)
  check('the labels screen says which printer "Print" uses', await ff.ev(`(window.__txt('#labels-view') || '').includes('Test printer')`), await ff.ev(`(window.__txt('#labels-view') || '').slice(0, 300)`));
  await ff.ev(`window.__type('#extra', '20-30')`);
  check('with twelve labels it says there are two pages', await ff.until(`window.__qa('.label').length === 12 && (window.__txt('#labels-view') || '').includes('2 pages')`), await ff.ev(`window.__qa('.label').length`));
  await ff.ev(stubPrint);
  await ff.ev(`window.__click('#print-here')`);
  check('twelve labels printed from this device make two sheets', await ff.until(`Array.isArray(window.__printedPages) && window.__printedPages.length === 2`, 15000), await ff.ev(`window.__printedPages`));
  await ff.ev(`window.__click('#print')`);
  check('"Print" sends the pages to the house printer and says so', await ff.until(`(window.__txt('#msg') || '').includes('Sent to the printer: 2 pages')`, 30000), await ff.ev(`window.__txt('#msg')`));
  const red = `getComputedStyle(window.__q('#msg')).color === (() => { const p = document.createElement('p'); p.style.color = 'var(--error-color, #db4437)'; window.__p().shadowRoot.appendChild(p); const c = getComputedStyle(p).color; p.remove(); return c; })()`;
  check('that note is not shown in the red of an error', !(await ff.ev(red)), await ff.ev(`getComputedStyle(window.__q('#msg')).color`));
  await ff.ev(`window.__type('#extra', '20-22, 30')`); await ff.until(`window.__qa('.label').length === 5`);
  await printerMode('refuse');
  await ff.ev(`window.__click('#print')`);
  check('when the printer does not take the page, the screen says to look at the printer, in red', await ff.until(`(window.__txt('#msg') || '').includes('Look at the printer')`, 30000) && await ff.ev(red), await ff.ev(`[window.__txt('#msg'), getComputedStyle(window.__q('#msg')).color]`));
  check('and the Print button can be used again', await ff.ev(`window.__q('#print').disabled === false`), await ff.ev(`window.__q('#print').disabled`));
  await printerMode('down');
  await ff.ev(`window.__click('#print')`);
  check('when the printer is off, the screen says so before any page is sent', await ff.until(`(window.__txt('#msg') || '').includes('did not answer')`, 30000) && await ff.ev(red)
    && await ff.ev(`window.__q('#print').disabled === false`), await ff.ev(`[window.__txt('#msg'), window.__q('#print').disabled]`));
  await printerMode('ok');
  // the drawing that goes to the house printer, with the long names from Alex's first real page (sizes in mm)
  const lay = await ff.ev(`(async () => { const m = await import('/storage_bins_static/sheet.js?v=3'); const g = document.createElement('canvas').getContext('2d');
    const place = "Charlie's storage in kitchen counter.";
    return [{ n: 1, name: 'Power cables and power bricks. (Charlie)', place }, { n: 3, name: 'Computer components (Charlies)', place },
      { n: 9999, name: 'W'.repeat(60), place: 'M'.repeat(60) }, { n: 12, name: 'Camping', place: 'Garage' }].map(l => m.layoutLabel(g, l)); })()`).catch(e => null);
  const inside = l => l.top >= l.box.padY - 0.01 && l.bottom <= l.box.h - l.box.padY + 0.01 && l.widest <= l.box.textW + 0.01;
  check('on the printed label a long name and a two-line place stay inside the label, off the cut line', !!lay && lay.every(inside), lay && lay.map(l => [l.top, l.bottom, l.widest, l.box]));
  check('long names are printed whole, in smaller letters, not cut off', !!lay && lay[0].name.lines.join(' ') === 'Power cables and power bricks. (Charlie)'
    && lay[1].name.lines.join(' ') === 'Computer components (Charlies)' && lay[0].name.size >= 3.5 && lay[1].name.size >= 3.5, lay && lay.slice(0, 2).map(l => l.name));
  check('the bin number stays big next to them', !!lay && lay[0].num.size >= 15 && lay[1].num.size >= 15 && lay[3].num.size >= 24, lay && lay.map(l => l.num.size));
  check('a name too long for any letter size ends in … and still stays inside', !!lay && lay[2].name.lines.length <= 3 && lay[2].name.lines.at(-1).endsWith('…') && inside(lay[2]), lay && lay[2].name);
  // sticker sheets: the same page without cut lines (run_e2e.py looks at the page the stand-in printer got)
  check('there is a tick box for sticker sheets, not ticked at first', await ff.ev(`!!window.__q('#stickers') && window.__q('#stickers').checked === false`), await ff.ev(`!!window.__q('#stickers')`));
  await ff.ev(`(() => { const c = window.__q('#stickers'); if (!c) return false; c.checked = true; c.dispatchEvent(new Event('change', { bubbles: true })); return true; })()`);
  await ff.ev(`window.__click('#print')`);
  check('a page for sticker sheets is sent to the house printer', await ff.until(`!!window.__q('#stickers') && window.__q('#stickers').checked && (window.__txt('#msg') || '').includes('Sent to the printer: 1 page')`, 30000), await ff.ev(`window.__txt('#msg')`));
  // a printer that does not take JPEG pictures (many laser printers): the page draws finer and Home Assistant makes a raster page
  await printerSet(LASER_LIKE);
  await ff.ev(`window.__click('#print')`);
  check('a page is sent to a printer that takes no JPEG pictures', await ff.until(`(window.__txt('#msg') || '').includes('Sent to the printer: 1 page')`, 40000), await ff.ev(`window.__txt('#msg')`));
  await printerSet(HP_LIKE);
  // A4 paper: the page for the sticker sheets with ten 99.1 x 57 mm stickers
  const a4 = await ff.ev(`(async () => { const m = await import('/storage_bins_static/sheet.js?v=3'); const g = document.createElement('canvas').getContext('2d');
    const labels = Array.from({ length: 10 }, (_, i) => ({ n: 40 + i, name: i ? 'Bin ' + i : 'Power cables and power bricks. (Charlie)', place: "Charlie's storage in kitchen counter." }));
    const c = m.drawPage(labels, n => 'homeassistant://navigate/storage-bins/' + n, { paper: 'a4' });
    const ink = (x0, y0, x1, y1) => { const d = c.getContext('2d').getImageData(x0, y0, x1 - x0, y1 - y0).data; let n = 0; for (let i = 0; i < d.length; i += 4) if (d[i] < 190) n++; return n; };
    const lay = labels.slice(0, 2).map(l => m.layoutLabel(g, l, 'a4'));
    const fine = m.drawPage(labels, n => 'x' + n, { paper: 'letter', dpi: 300 });
    return { size: [c.width, c.height], fine: [fine.width, fine.height], dots: [m.pageDots('a4'), m.pageDots('a4', 300), m.pageDots('letter', 360)], lay,
      lines: { top: ink(60, 44, 700, 51), left: ink(33, 150, 41, 450), right: ink(1613, 150, 1621, 450), bottom: ink(60, 2288, 700, 2295) },
      png: c.toDataURL('image/png') }; })()`).catch(e => ({ error: String(e) }));
  check('an A4 page is drawn 1654 x 2339 dots, and a finer Letter page 2550 x 3300', !!a4.size && String(a4.size) === '1654,2339' && String(a4.fine) === '2550,3300'
    && JSON.stringify(a4.dots) === '[[1654,2339],[2480,3508],[3060,3960]]', [a4.size, a4.fine, a4.dots, a4.error]);
  check('on A4 the cut lines are where the 99.1 x 57 mm sticker sheets have their cuts', !!a4.lines && Object.values(a4.lines).every(v => v > 100), a4.lines);
  check('on the smaller A4 label the words still stay inside, off the cut line', !!a4.lay && a4.lay.every(l => Math.abs(l.box.w - 99.06) < 0.01 && l.box.h === 57 && inside(l))
    && a4.lay[0].name.lines.join(' ') === 'Power cables and power bricks. (Charlie)', a4.lay && a4.lay.map(l => [l.top, l.bottom, l.widest, l.box, l.name.lines]));
  if (a4.png) fs.writeFileSync(path.join(shotDir, 'a4-page.png'), Buffer.from(a4.png.split(',')[1], 'base64'));     // run_e2e.py reads its scan codes
  // without a house printer the same screen prints from the device, and sticker sheets work there too
  await ff.ev(`(() => { const p = window.__p(); p._data.printer = null; p._renderLabels(); return true; })()`);
  check('without a house printer the sticker-sheet tick box is still there, and there is no "instead" link',
    await ff.ev(`!!window.__q('#stickers') && window.__q('#stickers').checked === true && !window.__q('#print-here')`), await ff.ev(`[!!window.__q('#stickers'), !!window.__q('#print-here')]`));
  await ff.ev(stubPrint);
  await ff.ev(`window.__click('#print')`);
  check('and "Print" prints from this device', await ff.until(`Array.isArray(window.__printedPages) && window.__printedPages.length === 1`, 15000), await ff.ev(`window.__printedPages`));
  onPaper = await ff.ev(printedVsDrawing).catch(e => String(e));
  check('with the sticker tick set, the page printed from the device has no cut lines', onPaper && onPaper.cutLineInk === 0 && onPaper.differ > 100, onPaper);
  check('the screen names the paper and its sticker size (Letter, 2 x 4 inch)', await ff.ev(`(window.__txt('#labels-view') || '').includes('2 × 4 inch') && (window.__txt('#labels-view') || '').includes('Letter')`), await ff.ev(`(window.__txt('#labels-view') || '').slice(-420)`));
  // the same with A4 picked in the settings
  await ff.ev(`(() => { const p = window.__p(); p._data.paper = 'a4'; p._renderLabels(); return true; })()`);
  check('with A4 in the settings the screen names A4 and the 99.1 x 57 mm stickers', await ff.ev(`(window.__txt('#labels-view') || '').includes('99.1 × 57 mm') && (window.__txt('#labels-view') || '').includes('A4') && !(window.__txt('#labels-view') || '').includes('Letter')`), await ff.ev(`(window.__txt('#labels-view') || '').slice(-420)`));
  await ff.ev(stubPrint);
  await ff.ev(`window.__click('#print')`);
  check('and the page printed from the device is an A4 page at its real size',
    await ff.until(`Array.isArray(window.__printedPages) && window.__printedPages.length === 1`, 15000) && await ff.ev(`JSON.stringify(window.__printedPages) === '[[1654,2339]]' && /@page\\s*\\{[^}]*size:\\s*210mm 297mm[^}]*margin:\\s*0/.test(window.__printedCss || '') && /img\\s*\\{[^}]*width:\\s*210mm[^}]*height:\\s*297mm/.test(window.__printedCss || '')`),
    await ff.ev(`[window.__printedPages, window.__printedCss]`));
  await ff.ev(`(() => { const p = window.__p(); p._data.paper = 'letter'; p._renderLabels(); return true; })()`);
  await ff.shot(path.join(shotDir, 'phone-labels.png'));
  let unknown = await ff.ev(`window.__unknown`);
  let errs = own(await ff.ev(`window.__errs`), known, unknown);
  check('the page caused no errors (family login)', errs.length === 0, [errs, 'unknown commands: ' + unknown.join(', ')]);

  // ---- tablet width ----
  await ff.viewport(1224, 800);
  await ff.go(base + '/storage-bins');
  await ff.until(`window.__qa('.bin').length === 2`, 60000, 400);
  check('the list fits a wall tablet screen', await ff.ev(`window.__fits()`), await ff.ev(`[document.documentElement.scrollWidth, innerWidth]`));
  check('a family login has no Backup link, only "Print labels"', await ff.ev(`!window.__q('#backup') && !!window.__q('#labels')`), await ff.ev(`window.__txt('.under')`));
  await ff.shot(path.join(shotDir, 'tablet-list.png'));
  await ff.go(base + '/storage-bins/backup');
  check('and the backup address shows a family login the list, not the backup screen',
    await ff.until(`window.__qa('.bin').length === 2`, 60000, 400) && await ff.ev(`!window.__q('#backup-view')`), await ff.ev(`window.__txt('main')`));
  await ff.go(base + '/storage-bins/labels');
  await ff.until(`window.__qa('.label').length === 2`, 60000, 400);
  check('the sticker-sheet tick is remembered on this device', await ff.ev(`!!window.__q('#stickers') && window.__q('#stickers').checked === true`), await ff.ev(`window.__q('#stickers') && window.__q('#stickers').checked`));
  await ff.ev(`(() => { const c = window.__q('#stickers'); if (!c) return false; c.checked = false; c.dispatchEvent(new Event('change', { bubbles: true })); return true; })()`);
  await ff.shot(path.join(shotDir, 'tablet-labels.png'));

  // ---- photo: look closer, then take it off the bin ----
  await ff.viewport(412, 900);
  await ff.go(base + '/storage-bins/1');
  await ff.until(`window.__qa('#bin .photos img').length === 1 && window.__qa('#bin .photos img')[0].naturalWidth > 0`, 60000, 400);
  await ff.ev(`window.__qa('#bin .photos img')[0].click()`);
  check('tapping a photo shows it big', await ff.until(`!!window.__q('.viewer img') && window.__q('.viewer img').naturalWidth === 1600`, 8000), await ff.ev(`!!window.__q('.viewer')`));
  await ff.ev(`window.__click('.viewer')`);
  check('tapping it again closes it', await ff.ev(`!window.__q('.viewer')`), null);
  const photoId = (await admin.call('storage_bins/list')).result.bins.find(b => b.number === 1).photos[0];
  await ff.ev(`window.__click('#edit')`); await ff.until(`window.__qa('.fphoto').length === 1`);
  await ff.ev(`window.__click('.fphoto .rm')`); await ff.ev(`window.__click('#save')`);
  check('a photo can be taken off a bin', await ff.until(`!!window.__q('#bin') && window.__qa('#bin .photos img').length === 0`, 8000)
    && (await admin.call('storage_bins/list')).result.bins.find(b => b.number === 1).photos.length === 0, await ff.ev(`window.__txt('#msg')`));
  const gone = await fetch(base + '/api/storage_bins/photo/' + photoId, { headers: { Authorization: 'Bearer ' + tokens.Alex.access_token } });
  check('and its file is removed from Home Assistant', gone.status === 404, gone.status);

  // ---- a blocked login ----
  await ff.viewport(412, 900);
  await ff.preload(preloadFor('Sam'));
  const knownBlocked = await baseline(ff);
  await ff.go(base + '/storage-bins');
  check('a blocked login sees a plain message and no bins', await ff.until(`!!window.__q('#blocked')`, 60000, 400) && await ff.ev(`window.__qa('.bin').length === 0 && !window.__q('#add')`), await ff.ev(`window.__txt('main')`));
  unknown = await ff.ev(`window.__unknown`);
  errs = own(await ff.ev(`window.__errs`), knownBlocked, unknown);
  check('the page caused no errors (blocked login)', errs.length === 0, [errs, 'unknown commands: ' + unknown.join(', ')]);
  await ff.shot(path.join(shotDir, 'phone-blocked.png'));

  // ---- backup: an administrator saves everything as one file and puts it back ----
  const headA = { Authorization: 'Bearer ' + tokens.Alex.access_token };
  const picture = Buffer.concat([Buffer.from([0xff, 0xd8, 0xff, 0xe0]), Buffer.alloc(3000, 7)]);        // enough of a JPEG for the add-on to keep
  const picId = (await (await fetch(base + '/api/storage_bins/photo', { method: 'POST', headers: headA, body: picture })).json()).id;
  const twelve = (await admin.call('storage_bins/list')).result.bins.find(b => b.number === 12);
  await admin.call('storage_bins/save', { bin: { ...twelve, original_number: 12, photos: [picId] } });
  const atBackup = (await admin.call('storage_bins/list')).result.bins;
  await ff.preload(preloadFor('Alex'));
  const knownAdmin = await baseline(ff);
  await ff.go(base + '/storage-bins');
  check('an administrator sees a Backup link on the list', await ff.until(`!!(window.__q && window.__q('#backup'))`, 60000, 400), await ff.ev(`window.__txt && window.__txt('.under')`));
  await ff.ev(`window.__click('#backup')`);
  check('it opens the backup screen, and the address bar follows', await ff.until(`!!window.__q('#backup-view')`) && await ff.ev(`location.pathname`) === '/storage-bins/backup', await ff.ev(`location.pathname`));
  check('the backup screen fits a phone', await ff.ev(`window.__fits()`), await ff.ev(`[document.documentElement.scrollWidth, innerWidth]`));
  await ff.shot(path.join(shotDir, 'phone-backup.png'));
  // the page starts the download by clicking a link to an address Home Assistant signed; the click is caught here
  await ff.ev(`(() => { window.__links = []; const real = HTMLAnchorElement.prototype.click;
    HTMLAnchorElement.prototype.click = function () { if (this.hasAttribute('download')) { window.__links.push(this.getAttribute('href')); return; } return real.call(this); }; return true; })()`);
  await ff.ev(`window.__click('#backup-save')`);
  check('"Download backup" starts a download from a signed address',
    await ff.until(`window.__links.length === 1 && window.__links[0].startsWith('/api/storage_bins/backup?authSig=')`, 8000), await ff.ev(`[window.__links, window.__txt('#msg')]`));
  check('and says where to look', await ff.ev(`(window.__txt('#msg') || '').includes('download has started')`), await ff.ev(`window.__txt('#msg')`));
  const dl = await fetch(base + (await ff.ev(`window.__links[0]`)));          // no login header: the signature is the login
  const zip = Buffer.from(await dl.arrayBuffer());
  check('that address gives a zip file with the list, the readable list and the photo',
    dl.status === 200 && zip.subarray(0, 2).toString() === 'PK' && /attachment; filename="bin-there-backup-\d{4}-\d\d-\d\d\.zip"/.test(dl.headers.get('content-disposition') || '')
    && zip.includes('bins.json') && zip.includes('list.txt') && zip.includes('photos/' + picId), [dl.status, dl.headers.get('content-disposition'), zip.length]);
  // the page keeps a copy of the file for the next steps (as if it had been picked from the downloads folder)
  await ff.ev(`(async () => { const s = await window.__p()._hass.callWS({ type: 'auth/sign_path', path: '/api/storage_bins/backup' });
    window.__zip = await (await fetch(s.path)).blob(); return window.__zip.size; })()`);
  const pick = (what, name) => ff.ev(`(() => { const dt = new DataTransfer(); dt.items.add(new File([${what}], ${JSON.stringify(name)}, { type: 'application/zip' }));
    const inp = window.__q('#restore-file'); inp.files = dt.files; inp.dispatchEvent(new Event('change', { bubbles: true })); return true; })()`);
  // the house changes after the backup: bin 1 goes, bin 30 comes
  await admin.call('storage_bins/delete', { number: 1 });
  await admin.call('storage_bins/save', { bin: { number: 30, name: 'Added after the backup' } });
  await ff.until(`window.__p()._data.bins.some(b => b.number === 30)`, 8000);
  await pick('window.__zip', 'my backup.zip');
  check('choosing a file asks first, and says what will be replaced',
    await ff.until(`(window.__txt('.ask') || '').includes('Replace the 2 bins that are here now') && window.__txt('.ask').includes('my backup.zip') && window.__txt('.ask').includes('cannot be undone')`),
    await ff.ev(`window.__txt('.ask')`));
  await ff.shot(path.join(shotDir, 'phone-backup-ask.png'));
  await ff.ev(`window.__click('#restore-no')`);
  check('"No" changes nothing', await ff.until(`!!window.__q('#restore') && !window.__q('.ask')`)
    && (await admin.call('storage_bins/list')).result.bins.map(b => b.number).join() === '12,30', null);
  await pick(`'hello, I am not a backup'`, 'holiday.zip');
  await ff.until(`!!window.__q('#restore-yes')`); await ff.ev(`window.__click('#restore-yes')`);
  check('a file that is not a backup is refused in plain words and changes nothing',
    await ff.until(`(window.__txt('#msg') || '').includes('Nothing was changed') && !!window.__q('#restore')`, 15000)
    && (await admin.call('storage_bins/list')).result.bins.map(b => b.number).join() === '12,30', await ff.ev(`window.__txt('#msg')`));
  await pick('window.__zip', 'my backup.zip');
  await ff.until(`!!window.__q('#restore-yes')`); await ff.ev(`window.__click('#restore-yes')`);
  check('"Yes, replace" puts the backup back and says what came back',
    await ff.until(`(window.__txt('#msg') || '') === '2 bins and 1 photo are back.'`, 20000), await ff.ev(`window.__txt('#msg')`));
  const after = (await admin.call('storage_bins/list')).result.bins;
  check('the bins are as they were when the backup was made', JSON.stringify(after) === JSON.stringify(atBackup), after.map(b => b.number));
  const back = await fetch(base + '/api/storage_bins/photo/' + picId, { headers: headA });
  check('and the photo is there again', back.status === 200 && Buffer.from(await back.arrayBuffer()).equals(picture), back.status);
  await ff.ev(`window.__click('#back')`);
  check('the list shows them without a reload', await ff.until(`window.__qa('.bin').map(b => b.dataset.number).join() === '1,12'`, 8000), await ff.ev(`window.__qa('.bin').map(b => b.dataset.number)`));
  unknown = await ff.ev(`window.__unknown`);
  errs = own(await ff.ev(`window.__errs`), knownAdmin, unknown);
  check('the page caused no errors (administrator login)', errs.length === 0, [errs, 'unknown commands: ' + unknown.join(', ')]);
} catch (e) {
  check('the page checks ran to the end', false, String(e && e.stack || e).slice(0, 600));
} finally {
  await ff.close();
  if (admin) admin.close();
}

// ---- dark look, for a screenshot ----
try {
  const dark = await firefox({ 'ui.systemUsesDarkTheme': 1 });
  try {
    await dark.viewport(412, 900);
    await dark.preload(preloadFor('Family'));
    await dark.go(base + '/storage-bins');
    await dark.until(`window.__qa && window.__qa('.bin').length === 2`, 60000, 400);
    await dark.shot(path.join(shotDir, 'phone-list-dark.png'));
    await dark.go(base + '/storage-bins/12');
    await dark.until(`!!window.__q('#bin')`, 60000, 400);
    await dark.shot(path.join(shotDir, 'phone-bin-dark.png'));
  } finally { await dark.close(); }
} catch (e) { console.log('note: dark screenshots skipped: ' + String(e).slice(0, 200)); }

console.log(`\npage checks: ${pass} passed, ${fail} failed   (screenshots in ${shotDir})`);
process.exit(fail ? 1 : 0);
