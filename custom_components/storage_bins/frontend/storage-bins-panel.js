// Bins: the page behind "Bins" in the Home Assistant sidebar. One file plus qr.js, no build step.
// Screens (the address bar follows them, so links and the phone's back button work):
//   /storage-bins            the list, with search
//   /storage-bins/<n>        one bin          (this is what a label's scan code opens)
//   /storage-bins/<n>/edit   change a bin     /storage-bins/new[?n=<n>]   add a bin
//   /storage-bins/labels     labels to print
//   /storage-bins/backup     save every bin and photo as one file, or put such a file back (administrators only)
// If the add-on has a photo AI set up, a new photo in the form is shown to it. It fills in an empty name and
// offers what it saw as things to tap; it never changes what someone typed.
// Everything people type is put on the page as plain text (textContent), never as HTML.
// Checked by storage_bins-tests/e2e_ui.mjs. After changing this file or qr.js: bump VERSION in __init__.py
// and the ?v= on the import below, then restart Home Assistant.
import { qrMatrix, qrSvgPath } from './qr.js?v=1';
import { pagesOf, pageBlob, paperOf } from './sheet.js?v=3';

const BASE = '/storage-bins';
const LINK = n => `homeassistant://navigate/storage-bins/${n}`;      // opens the Home Assistant phone app on that bin
const STICKERS_KEY = 'storage_bins.stickers';        // this device prints on sticker sheets: no cut lines
const PHOTO_MAX = 1600, THUMB_MAX = 320, MAX_LABELS = 300, MAX_PRINT_PAGES = 10;     // pages sent to the house printer in one go

const CSS = `
:host { display: block; height: 100vh; height: 100dvh; background: var(--primary-background-color, #fafafa); color: var(--primary-text-color, #212121); -webkit-text-size-adjust: 100%; }
* { box-sizing: border-box; }
button, input, textarea { font: inherit; color: inherit; }
button { cursor: pointer; }
button:disabled { opacity: .5; cursor: default; }
.wrap { display: flex; flex-direction: column; height: 100%; }
header { flex: none; display: flex; align-items: center; min-height: calc(var(--header-height, 56px) + var(--safe-area-inset-top, env(safe-area-inset-top, 0px)));
  padding: var(--safe-area-inset-top, env(safe-area-inset-top, 0px)) 8px 0 4px; background: var(--app-header-background-color, var(--primary-color, #03a9f4));
  color: var(--app-header-text-color, #fff); border-bottom: 1px solid var(--app-header-border-bottom-color, transparent); }
header h1 { flex: 1; margin: 0 8px; font-size: 20px; font-weight: 400; white-space: nowrap; overflow: hidden; text-overflow: ellipsis; }
header button { background: none; border: 0; width: 48px; height: 48px; border-radius: 50%; font-size: 30px; line-height: 1; }
main { flex: 1; overflow-x: hidden; overflow-y: auto; padding: 12px 12px calc(28px + var(--safe-area-inset-bottom, env(safe-area-inset-bottom, 0px))); }
.inner { max-width: 720px; margin: 0 auto; }
.inner.wide { max-width: 1120px; }
h2 { font-size: 15px; font-weight: 500; margin: 0 0 8px; color: var(--secondary-text-color, #727272); }
p { margin: 0 0 12px; line-height: 1.4; }
.meta, .hint { font-size: 13px; color: var(--secondary-text-color, #727272); }
.hint { margin-top: 6px; }
.primary { background: var(--primary-color, #03a9f4); color: var(--text-primary-color, #fff); border: 0; border-radius: 12px; font-size: 16px; font-weight: 500; padding: 12px 18px; white-space: nowrap; }
.plain { background: transparent; border: 1px solid var(--divider-color, #ccc); border-radius: 12px; font-size: 16px; padding: 11px 16px; }
.danger { color: var(--error-color, #db4437); }
.dangerbg { background: var(--error-color, #db4437); color: #fff; }
.link { background: none; border: 0; padding: 6px 2px; font-size: 15px; color: var(--primary-color, #03a9f4); }
.row { display: flex; flex-wrap: wrap; align-items: center; gap: 8px; margin-bottom: 12px; }
.tools { display: flex; gap: 8px; }
.under { display: flex; justify-content: space-between; align-items: center; margin: 4px 2px 8px; min-height: 32px; }
.links { display: flex; gap: 16px; }
input[type=text], input[type=search], input[type=number], textarea { width: 100%; min-width: 0; font-size: 16px; padding: 12px 14px; border-radius: 12px;
  border: 1px solid var(--divider-color, #ccc); background: var(--card-background-color, #fff); }
textarea { min-height: 160px; resize: vertical; line-height: 1.4; }
#search { flex: 1; }
#list { display: grid; grid-template-columns: repeat(auto-fill, minmax(min(100%, 330px), 1fr)); gap: 8px; }
.empty, .none { grid-column: 1 / -1; text-align: center; padding: 40px 12px; color: var(--secondary-text-color, #727272); }
.bin { display: flex; align-items: center; gap: 12px; width: 100%; min-width: 0; text-align: left; padding: 10px; border-radius: 14px;
  border: 1px solid var(--divider-color, #e0e0e0); background: var(--card-background-color, #fff); }
.num { flex: none; display: flex; align-items: center; justify-content: center; min-width: 56px; height: 56px; padding: 0 8px; border-radius: 12px;
  background: var(--primary-color, #03a9f4); color: var(--text-primary-color, #fff); font-size: 24px; font-weight: 700; font-variant-numeric: tabular-nums; }
.mid { flex: 1; min-width: 0; display: block; }
.name { display: block; font-size: 17px; font-weight: 500; overflow: hidden; text-overflow: ellipsis; white-space: nowrap; }
.place { display: block; font-size: 14px; color: var(--secondary-text-color, #727272); overflow: hidden; text-overflow: ellipsis; white-space: nowrap; }
.what, .hit { display: -webkit-box; -webkit-box-orient: vertical; -webkit-line-clamp: 2; overflow: hidden; overflow-wrap: anywhere; font-size: 14px; color: var(--secondary-text-color, #727272); }
.hit { color: var(--primary-text-color, #212121); font-weight: 500; }
img.thumb { flex: none; width: 56px; height: 56px; object-fit: cover; border-radius: 10px; background: var(--divider-color, #e0e0e0); }
.card { background: var(--card-background-color, #fff); border: 1px solid var(--divider-color, #e0e0e0); border-radius: 14px; padding: 14px; margin-bottom: 12px; }
#bin .top { display: flex; align-items: center; gap: 14px; margin: 4px 0 14px; }
#bin .num { min-width: 76px; height: 76px; font-size: 34px; border-radius: 16px; }
#bin .name { font-size: 22px; white-space: normal; overflow-wrap: anywhere; }
#bin .place { font-size: 16px; white-space: normal; }
.items { margin: 0; padding-left: 22px; }
.items li { padding: 3px 0; font-size: 16px; overflow-wrap: anywhere; }
.photos { display: grid; grid-template-columns: repeat(auto-fill, minmax(140px, 1fr)); gap: 8px; }
.photos img { display: block; width: 100%; aspect-ratio: 4 / 3; object-fit: cover; border-radius: 10px; background: var(--divider-color, #e0e0e0); cursor: zoom-in; }
.ask { flex-basis: 100%; font-weight: 500; }
#msg { color: var(--error-color, #db4437); font-weight: 500; min-height: 1.4em; margin: 10px 0; }
#msg.ok { color: var(--primary-text-color, #212121); }
label { display: block; font-size: 14px; color: var(--secondary-text-color, #727272); margin: 16px 0 6px; }
.chips { display: flex; flex-wrap: wrap; gap: 6px; margin-top: 8px; }
.chip { border: 1px solid var(--divider-color, #ccc); background: transparent; border-radius: 999px; padding: 7px 13px; font-size: 14px; }
.fphotos { display: flex; flex-wrap: wrap; gap: 12px; margin-bottom: 10px; }
.fphotos:empty { display: none; }
.fphoto, .adding { position: relative; width: 96px; height: 96px; }
.fphoto img { width: 100%; height: 100%; object-fit: cover; border-radius: 10px; background: var(--divider-color, #e0e0e0); }
.fphoto .rm { position: absolute; top: -8px; right: -8px; width: 30px; height: 30px; padding: 0; border: 0; border-radius: 50%; background: var(--error-color, #db4437); color: #fff; font-size: 20px; line-height: 1; }
.adding { display: flex; align-items: center; justify-content: center; border: 1px dashed var(--divider-color, #ccc); border-radius: 10px; font-size: 13px; color: var(--secondary-text-color, #727272); }
#ai:empty { display: none; }
.ainote { font-size: 14px; color: var(--secondary-text-color, #727272); margin: 8px 0 4px; }
.sugs { display: flex; flex-wrap: wrap; align-items: center; gap: 6px; margin: 4px 0; }
.sug, .sugname { border: 1px solid var(--primary-color, #03a9f4); color: var(--primary-color, #03a9f4); background: transparent; border-radius: 999px; padding: 7px 13px; font-size: 14px; }
.viewer { position: fixed; inset: 0; z-index: 20; display: flex; align-items: center; justify-content: center; background: rgba(0, 0, 0, .92); cursor: zoom-out; }
.viewer img { max-width: 100%; max-height: 100%; }
.picks { display: flex; flex-wrap: wrap; gap: 4px 14px; }
.pickrow { display: flex; align-items: center; gap: 6px; margin: 0; padding: 5px 0; font-size: 15px; color: inherit; max-width: 100%; }
.pickrow span { overflow: hidden; text-overflow: ellipsis; white-space: nowrap; }
.pickrow input { width: 20px; height: 20px; flex: none; }
.sheet { display: grid; grid-template-columns: repeat(auto-fill, minmax(min(100%, 300px), 1fr)); gap: 10px; }
.label { display: flex; align-items: center; justify-content: space-between; gap: 10px; min-width: 0; min-height: 132px; padding: 10px 12px; border: 1.5px dashed #888; border-radius: 6px; background: #fff; color: #000; }
.ltext { min-width: 0; }
.lnum { font-size: 60px; font-weight: 800; line-height: 1; }
.lname { font-size: 16px; font-weight: 700; margin-top: 6px; overflow-wrap: anywhere; }
.lplace { font-size: 12px; color: #444; overflow-wrap: anywhere; }
svg.qr { flex: none; width: 110px; height: 110px; }
.printframe { position: fixed; right: 0; bottom: 0; width: 0; height: 0; border: 0; }
`;

// The page that goes to this device's print window: one picture per sheet of paper, at its real size, with no
// margins added (the pictures are whole pages; see sheet.js). paper: what sheet.js's paperOf gives.
const printCss = paper => `
@page { size: ${paper.cssW} ${paper.cssH}; margin: 0; }
html, body { margin: 0; padding: 0; }
img { display: block; width: ${paper.cssW}; height: ${paper.cssH}; break-after: page; page-break-after: always; }
img:last-child { break-after: auto; page-break-after: auto; }
`;

function h(tag, props, ...kids) {
  const el = document.createElement(tag);
  for (const [k, v] of Object.entries(props || {})) {
    if (v === null || v === undefined || v === false) continue;
    if (k === 'class') el.className = v;
    else if (k === 'text') el.textContent = v;
    else if (k === 'data') Object.assign(el.dataset, v);
    else if (k.startsWith('on')) el.addEventListener(k.slice(2), v);
    else if (k === 'value' || k === 'checked' || k === 'disabled') el[k] = v;
    else el.setAttribute(k, v === true ? '' : v);
  }
  for (const kid of kids.flat()) if (kid !== null && kid !== undefined && kid !== false && kid !== '') el.append(kid);
  return el;
}

/** Bins that match every word of the search (in the number, name, place or contents), with the lines that matched. */
function find(bins, query) {
  const words = query.toLowerCase().split(/\s+/).filter(Boolean);
  if (!words.length) return bins.map(bin => ({ bin, hits: [], exact: false }));
  const out = [];
  for (const bin of bins) {
    const hay = [String(bin.number), bin.name, bin.location, bin.contents].join('\n').toLowerCase();
    if (!words.every(w => hay.includes(w))) continue;
    const hits = bin.contents.split('\n').filter(line => words.some(w => line.toLowerCase().includes(w))).slice(0, 3);
    out.push({ bin, hits, exact: words.length === 1 && String(bin.number) === words[0] });
  }
  return out.sort((a, b) => (b.exact ? 1 : 0) - (a.exact ? 1 : 0));      // "12" puts bin 12 first
}

/** "13-30, 42" -> [13, 14, ... 30, 42] */
function parseNumbers(text, max) {
  const out = new Set();
  for (const part of String(text).replace(/\s*-\s*/g, '-').split(/[\s,;]+/)) {
    const m = /^(\d{1,4})(?:-(\d{1,4}))?$/.exec(part);
    if (!m) continue;
    let a = Number(m[1]), b = m[2] ? Number(m[2]) : a;
    if (a > b) [a, b] = [b, a];
    for (let n = Math.max(1, a); n <= Math.min(max, b) && out.size < MAX_LABELS; n++) out.add(n);
  }
  return [...out];
}

/** A picture file -> a JPEG no bigger than `max` on its long side. */
async function shrink(file, max, quality) {
  let bmp;
  try { bmp = await createImageBitmap(file); } catch (e) { throw new Error('That picture could not be read.'); }
  const scale = Math.min(1, max / Math.max(bmp.width, bmp.height));
  const c = document.createElement('canvas');
  c.width = Math.max(1, Math.round(bmp.width * scale)); c.height = Math.max(1, Math.round(bmp.height * scale));
  const g = c.getContext('2d');
  g.fillStyle = '#fff'; g.fillRect(0, 0, c.width, c.height); g.drawImage(bmp, 0, 0, c.width, c.height);
  if (bmp.close) bmp.close();
  const blob = await new Promise(res => c.toBlob(res, 'image/jpeg', quality));
  if (!blob) throw new Error('That picture could not be read.');
  return blob;
}

function label(l) {
  const NS = 'http://www.w3.org/2000/svg', link = LINK(l.n), qr = qrMatrix(link), full = qr.size + 8;   // 4 white dots on each side
  const svg = document.createElementNS(NS, 'svg'), bg = document.createElementNS(NS, 'rect'), dots = document.createElementNS(NS, 'path');
  svg.setAttribute('class', 'qr'); svg.setAttribute('viewBox', `0 0 ${full} ${full}`); svg.setAttribute('shape-rendering', 'crispEdges');
  svg.setAttribute('role', 'img'); svg.setAttribute('aria-label', 'Scan code for bin ' + l.n);
  bg.setAttribute('width', full); bg.setAttribute('height', full); bg.setAttribute('fill', '#fff');
  dots.setAttribute('d', qrSvgPath(qr)); dots.setAttribute('transform', 'translate(4 4)'); dots.setAttribute('fill', '#000');
  svg.append(bg, dots);
  return h('div', { class: 'label', data: { number: l.n, link } },
    h('div', { class: 'ltext' }, h('div', { class: 'lnum', text: l.n }), h('div', { class: 'lname', text: l.name }), l.place && h('div', { class: 'lplace', text: l.place })),
    svg);
}

class StorageBinsPanel extends HTMLElement {
  constructor() {
    super();
    this.attachShadow({ mode: 'open' });
    this._data = null; this._error = null; this._view = null; this._key = null;
    this._query = ''; this._draft = null; this._labels = { off: new Set(), extra: '' };
    this._urls = new Map(); this._pushed = 0; this._started = false;
    this._onNav = () => this._applyRoute();
    this._onKey = e => { if (e.key === 'Escape' && this._viewer) this._closeViewer(); };
  }

  // ---- what Home Assistant hands the page ----
  set hass(v) {
    this._hass = v;
    if (this._menu && this._menu.localName === 'ha-menu-button') this._menu.hass = v;
    if (this.isConnected && !this._started) this._start();
  }
  get hass() { return this._hass; }
  set narrow(v) { this._narrow = v; if (this._menu && this._menu.localName === 'ha-menu-button') this._menu.narrow = v; }
  get narrow() { return this._narrow; }
  set route(v) { this._applyRoute(); }
  set panel(v) { if (v && v.title) this._title = v.title; }       // the name this house gave the page
  _name() { return (this._data && this._data.title) || this._title || 'Bin There'; }

  connectedCallback() {
    if (!this._main) {
      this._bar = h('header'); this._main = h('main'); this._wrap = h('div', { class: 'wrap' }, this._bar, this._main);
      this.shadowRoot.append(h('style', { text: CSS }), this._wrap);
    }
    window.addEventListener('popstate', this._onNav);
    window.addEventListener('location-changed', this._onNav);
    window.addEventListener('keydown', this._onKey);
    if (this._hass && !this._started) this._start();
  }

  disconnectedCallback() {
    window.removeEventListener('popstate', this._onNav);
    window.removeEventListener('location-changed', this._onNav);
    window.removeEventListener('keydown', this._onKey);
    this._started = false; this._key = null;
    if (this._unsub) { this._unsub.then(stop => stop && stop()).catch(() => {}); this._unsub = null; }
    for (const p of this._urls.values()) p.then(u => URL.revokeObjectURL(u)).catch(() => {});
    this._urls.clear();
    if (this._io) { this._io.disconnect(); this._io = null; }
  }

  _start() {
    this._started = true;
    this._load(true);
    try {      // told by Home Assistant when anyone changes a bin, so every open screen stays current
      this._unsub = this._hass.connection.subscribeMessage(() => this._load(false), { type: 'storage_bins/subscribe' });
      this._unsub.catch(() => {});
    } catch (e) { this._unsub = null; }
  }

  async _load(first) {
    try {
      this._data = await this._hass.callWS({ type: 'storage_bins/list' });
      this._error = null;
    } catch (e) {
      if (!first && this._data) return;                      // a failed refresh keeps what is on the screen
      this._error = { code: e && e.code, message: (e && e.message) || 'Home Assistant did not answer.' };
    }
    if (first || this._key === null) { this._key = null; this._applyRoute(); } else this._refresh();
  }

  // ---- moving between screens ----
  _go(path, replace) {
    if (replace) history.replaceState(history.state, '', BASE + path);
    else { history.pushState(null, '', BASE + path); this._pushed++; }
    window.dispatchEvent(new CustomEvent('location-changed', { detail: { replace: !!replace } }));
  }

  _parse() {
    const parts = location.pathname.slice(BASE.length).split('/').filter(Boolean);
    if (!parts.length) return { name: 'list' };
    if (parts[0] === 'labels') return { name: 'labels' };
    if (parts[0] === 'backup') return { name: 'backup' };
    if (parts[0] === 'new') { const n = Number(new URLSearchParams(location.search).get('n')); return { name: 'edit', number: null, preset: Number.isInteger(n) && n > 0 ? n : null }; }
    if (!/^\d{1,4}$/.test(parts[0])) return { name: 'list' };
    return { name: parts[1] === 'edit' ? 'edit' : 'bin', number: Number(parts[0]) };
  }

  _applyRoute() {
    if (!this._main || !location.pathname.startsWith(BASE)) return;
    if (!this._data && !this._error) { this._header(this._name(), false); this._main.replaceChildren(h('p', { class: 'meta', text: 'Loading…' })); return; }
    const key = location.pathname + location.search;
    if (key === this._key) return;
    this._key = key; this._view = this._parse();
    this._render();
  }

  _render() {
    const v = this._view;
    this._closeViewer(); this._main.scrollTop = 0;
    if (this._error) return this._renderError();
    if (v.name === 'bin') return this._renderBin(v.number);
    if (v.name === 'edit') return this._renderEdit(v);
    if (v.name === 'labels') return this._renderLabels();
    if (v.name === 'backup' && this._data.admin) return this._renderBackup();
    return this._renderList();
  }

  /** New data arrived while a screen is open: update it without throwing away what the person is doing. */
  _refresh() {
    const v = this._view;
    if (!v || this._error) return this._render();
    if (v.name === 'list') this._fillList();
    else if (v.name === 'labels') { this._fillPicks(); this._fillSheet(); }
    else if (v.name === 'bin') { const b = this._bin(v.number); if ((b ? JSON.stringify(b) : null) !== this._shown) this._renderBin(v.number); }
  }

  _bin(n) { return this._data.bins.find(b => b.number === n) || null; }

  _header(title, back) {
    let left;
    if (back) left = h('button', { id: 'back', 'aria-label': 'Back to all bins', text: '‹', onclick: () => this._go('') });
    else if (customElements.get('ha-menu-button')) { left = document.createElement('ha-menu-button'); left.id = 'menu'; left.hass = this._hass; left.narrow = this._narrow; }
    else left = h('button', { id: 'menu', 'aria-label': 'Menu', text: '☰', onclick: () => this.dispatchEvent(new CustomEvent('hass-toggle-menu', { bubbles: true, composed: true })) });
    this._menu = back ? null : left;
    this._bar.replaceChildren(left, h('h1', { id: 'title', text: title }));
  }

  /** Shows a message under the buttons. ok: it is news, not a problem (not shown in red). */
  _say(what, ok) {
    const el = this.shadowRoot.querySelector('#msg');
    if (el) el.classList.toggle('ok', !!ok);
    if (el) el.textContent = typeof what === 'string' ? what : (what && what.message) || 'Something went wrong. Try again.';
  }

  _renderError() {
    const e = this._error;
    this._header(this._name(), false);
    if (e.code === 'not_allowed') return this._main.replaceChildren(h('div', { class: 'inner', id: 'blocked' }, h('p', { text: e.message })));
    this._main.replaceChildren(h('div', { class: 'inner', id: 'loaderror' }, h('p', { text: 'The bins could not be loaded. ' + e.message }),
      h('button', { class: 'primary', text: 'Try again', onclick: () => this._load(true) })));
  }

  // ---- photos ----
  _photoUrl(id, thumb) {
    const key = (thumb ? 't:' : 'f:') + id;
    if (!this._urls.has(key)) {
      this._urls.set(key, this._hass.fetchWithAuth('/api/storage_bins/photo/' + encodeURIComponent(id) + (thumb ? '?thumb=1' : ''))
        .then(r => { if (!r.ok) throw new Error('photo ' + r.status); return r.blob(); })
        .then(blob => URL.createObjectURL(blob))
        .catch(e => { this._urls.delete(key); throw e; }));
    }
    return this._urls.get(key);
  }

  _img(id, thumb, cls, lazy) {
    const img = h('img', { class: cls, alt: '' });
    const load = () => this._photoUrl(id, thumb).then(u => { img.src = u; }).catch(() => {});
    if (lazy && 'IntersectionObserver' in window) {        // photos far down the list wait until they are scrolled near
      if (!this._io) this._io = new IntersectionObserver(seen => { for (const s of seen) if (s.isIntersecting) { this._io.unobserve(s.target); s.target._load(); } }, { root: this._main, rootMargin: '300px' });
      img._load = load; this._io.observe(img);
    } else load();
    return img;
  }

  _zoom(id) {
    this._closeViewer();
    this._viewer = h('div', { class: 'viewer', onclick: () => this._closeViewer() }, this._img(id, false, '', false));
    this._wrap.append(this._viewer);
  }
  _closeViewer() { if (this._viewer) { this._viewer.remove(); this._viewer = null; } }

  async _upload(blob, thumbFor) {
    const r = await this._hass.fetchWithAuth('/api/storage_bins/photo' + (thumbFor ? '?thumb_for=' + encodeURIComponent(thumbFor) : ''),
      { method: 'POST', body: blob, headers: { 'Content-Type': 'application/octet-stream' } });
    if (!r.ok) { const t = (await r.text().catch(() => '')).trim(); throw new Error(t && t.length < 120 && !t.startsWith('<') ? t : 'The photo could not be saved.'); }
    return (await r.json()).id;
  }

  // ---- the list ----
  _renderList() {
    this._header(this._name(), false);
    this._listBox = h('div', { id: 'list' }); this._count = h('span', { class: 'meta' });
    this._main.replaceChildren(h('div', { class: 'inner wide' },
      h('div', { class: 'tools' },
        h('input', { id: 'search', type: 'search', placeholder: 'Search bins and what is in them', 'aria-label': 'Search', autocomplete: 'off', value: this._query,
          oninput: e => { this._query = e.target.value; this._fillList(); } }),
        h('button', { id: 'add', class: 'primary', text: 'Add bin', onclick: () => this._go('/new') })),
      h('div', { class: 'under' }, this._count, h('span', { class: 'links' },
        this._data.admin && h('button', { id: 'backup', class: 'link', text: 'Backup', onclick: () => this._go('/backup') }),
        h('button', { id: 'labels', class: 'link', text: 'Print labels', onclick: () => this._go('/labels') }))),
      this._listBox));
    this._fillList();
  }

  _fillList() {
    const box = this._listBox, bins = this._data.bins;
    if (!box || !box.isConnected) return;
    this._count.textContent = bins.length === 1 ? '1 bin' : bins.length ? bins.length + ' bins' : '';
    if (!bins.length) return box.replaceChildren(h('p', { class: 'empty', text: 'No bins yet. Tap “Add bin” to start with bin ' + this._data.next_number + '.' }));
    const found = find(bins, this._query);
    if (!found.length) return box.replaceChildren(h('p', { class: 'none', text: 'Nothing found for “' + this._query.trim() + '”.' }));
    box.replaceChildren(...found.map(({ bin: b, hits }) => h('button', { class: 'bin', data: { number: b.number }, onclick: () => this._go('/' + b.number) },
      h('span', { class: 'num', text: b.number }),
      h('span', { class: 'mid' },
        h('span', { class: 'name', text: b.name || 'Bin ' + b.number }),
        b.location && h('span', { class: 'place', text: b.location }),
        hits.length ? h('span', { class: 'hit', text: hits.join(' · ') }) : b.contents && h('span', { class: 'what', text: b.contents.split('\n').filter(Boolean).join(', ') })),
      b.photos.length ? this._img(b.photos[0], true, 'thumb', true) : null)));
  }

  // ---- one bin ----
  _renderBin(n) {
    const b = this._bin(n);
    this._shown = b ? JSON.stringify(b) : null;       // the whole bin, not its "changed" time: that only has whole seconds
    this._header('Bin ' + n, true);
    if (!b) {
      return this._main.replaceChildren(h('div', { class: 'inner', id: 'missing' }, h('p', { text: 'Bin ' + n + ' is not in the list yet.' }),
        h('button', { id: 'add-missing', class: 'primary', text: 'Add bin ' + n, onclick: () => this._go('/new?n=' + n) })));
    }
    const lines = b.contents.split('\n').filter(l => l.trim());
    const actions = h('div', { class: 'row' });
    const normal = () => actions.replaceChildren(
      h('button', { id: 'edit', class: 'primary', text: 'Edit', onclick: () => this._go('/' + b.number + '/edit') }),
      h('button', { id: 'delete', class: 'plain danger', text: 'Delete', onclick: () => ask() }));
    const ask = () => actions.replaceChildren(
      h('span', { class: 'ask', text: 'Delete bin ' + b.number + (b.photos.length ? ' and its photos' : '') + ' for good?' }),
      h('button', { id: 'delete-yes', class: 'primary dangerbg', text: 'Yes, delete', onclick: () => this._delete(b.number, actions) }),
      h('button', { id: 'delete-no', class: 'plain', text: 'No', onclick: normal }));
    normal();
    const when = new Date(b.updated);
    const changed = 'Last changed' + (b.updated_by ? ' by ' + b.updated_by : '') + (isNaN(when) ? '' : ' on ' + when.toLocaleDateString(undefined, { year: 'numeric', month: 'short', day: 'numeric' })) + '.';
    this._main.replaceChildren(h('div', { class: 'inner', id: 'bin', data: { number: b.number } },
      h('div', { class: 'top' }, h('span', { class: 'num', text: b.number }),
        h('div', { class: 'mid' }, h('div', { class: 'name', text: b.name || 'Bin ' + b.number }), b.location && h('div', { class: 'place', text: b.location }))),
      h('div', { class: 'card' }, h('h2', { text: 'What is inside' }),
        lines.length ? h('ul', { class: 'items' }, lines.map(l => h('li', { text: l }))) : h('p', { class: 'meta', text: 'Nothing written down yet.' })),
      b.photos.length ? h('div', { class: 'card' }, h('h2', { text: 'Photos' }), h('div', { class: 'photos' },
        b.photos.map(id => { const img = this._img(id, false, '', false); img.addEventListener('click', () => this._zoom(id)); return img; }))) : null,
      actions, h('p', { id: 'msg', role: 'alert' }), h('p', { class: 'meta', text: changed })));
  }

  async _delete(n, actions) {
    const buttons = [...actions.querySelectorAll('button')];
    buttons.forEach(b => { b.disabled = true; });
    try { await this._hass.callWS({ type: 'storage_bins/delete', number: n }); }
    catch (e) { if (!e || e.code !== 'not_found') { buttons.forEach(b => { b.disabled = false; }); return this._say(e); } }
    this._data.bins = this._data.bins.filter(b => b.number !== n);
    this._go('', true);
  }

  // ---- add / change a bin ----
  _draftFor(v, existing) {
    const key = existing ? String(existing.number) : 'new:' + (v.preset || '');
    const d = this._draft;
    if (d && d.key === key && d.base === (existing ? existing.updated : null)) return d;     // came back to a form that was left open
    this._draft = { key, base: existing ? existing.updated : null, original: existing ? existing.number : null,
      number: String(existing ? existing.number : v.preset || this._data.next_number), name: existing ? existing.name : '',
      location: existing ? existing.location : '', contents: existing ? existing.contents : '', photos: existing ? [...existing.photos] : [] };
    return this._draft;
  }

  _renderEdit(v) {
    const existing = v.number !== null ? this._bin(v.number) : null;
    if (v.number !== null && !existing) return this._renderBin(v.number);
    const d = this._draftFor(v, existing), lim = this._data.limits;
    this._header(existing ? 'Edit bin ' + existing.number : 'Add a bin', true);
    const place = h('input', { id: 'f-location', type: 'text', maxlength: lim.location, placeholder: 'Basement, back shelf', autocomplete: 'off', value: d.location, oninput: e => { d.location = e.target.value; } });
    const contents = h('textarea', { id: 'f-contents', maxlength: lim.contents, placeholder: 'One thing per line', oninput: e => { d.contents = e.target.value; this._fillAi(); } });
    contents.value = d.contents;
    const name = h('input', { id: 'f-name', type: 'text', maxlength: lim.name, placeholder: 'Christmas lights', autocomplete: 'off', value: d.name, oninput: e => { d.name = e.target.value; this._fillAi(); } });
    this._nameInput = name; this._contentsInput = contents; this._aiBox = h('div', { id: 'ai' });
    const file = h('input', { id: 'f-photo', type: 'file', accept: 'image/*', multiple: true, hidden: true,
      onchange: e => { const files = [...e.target.files]; e.target.value = ''; this._addPhotos(files); } });
    this._photoBox = h('div', { class: 'fphotos' });
    this._saveBtn = h('button', { id: 'save', class: 'primary', text: 'Save', onclick: () => this._save() });
    this._main.replaceChildren(h('div', { class: 'inner', id: 'form' },
      h('label', { for: 'f-number', text: 'Bin number (the number on its label)' }),
      h('input', { id: 'f-number', type: 'number', inputmode: 'numeric', min: 1, max: lim.number, value: d.number, oninput: e => { d.number = e.target.value; } }),
      h('label', { for: 'f-name', text: 'Name' }), name,
      h('label', { for: 'f-location', text: 'Where it is kept' }), place,
      h('div', { class: 'chips' }, this._data.locations.slice(0, 8).map(p => h('button', { type: 'button', class: 'chip', text: p, onclick: () => { d.location = p; place.value = p; } }))),
      h('label', { for: 'f-contents', text: 'What is inside' }), contents,
      h('div', { class: 'hint', text: 'One thing per line. Search looks through all of it.' }),
      h('label', { text: 'Photos' }), this._photoBox, file,
      h('button', { type: 'button', id: 'add-photo', class: 'plain', text: 'Add a photo', onclick: () => file.click() }),
      h('div', { class: 'hint', text: 'Up to ' + lim.photos + ' photos for each bin.' + (this._data.ai ? ' The home AI looks at each new photo and suggests a name and what it sees.' : '') }),
      this._aiBox,
      h('p', { id: 'msg', role: 'alert' }),
      h('div', { class: 'row' }, this._saveBtn, h('button', { id: 'cancel', class: 'plain', text: 'Cancel', onclick: () => this._cancel(existing) }))));
    this._fillPhotos(); this._fillAi();
    // a bin that has a photo and still no name: ask the AI now
    if (this._data.ai && !d.ai && !d.name.trim() && d.photos.length) this._suggest(d, d.photos[0]);
  }

  _fillPhotos() {
    const d = this._draft;
    if (!d || !this._photoBox) return;
    this._photoBox.replaceChildren(...d.photos.map(id => h('div', { class: 'fphoto' }, this._img(id, true, '', false),
      h('button', { type: 'button', class: 'rm', 'aria-label': 'Remove this photo', text: '×', onclick: () => { d.photos = d.photos.filter(p => p !== id); this._fillPhotos(); } }))),
      ...(this._adding ? [h('div', { class: 'adding', text: 'Adding…' })] : []));
    if (this._saveBtn) this._saveBtn.disabled = !!this._adding || !!this._saving;
  }

  async _addPhotos(files) {
    const d = this._draft, max = this._data.limits.photos;
    if (!d || this._adding) return;
    this._say('');
    for (const f of files) {
      if (d.photos.length >= max) { this._say('A bin can have up to ' + max + ' photos.'); break; }
      this._adding = true; this._fillPhotos();
      try {
        const big = await shrink(f, PHOTO_MAX, 0.82);
        const id = await this._upload(big);
        await shrink(big, THUMB_MAX, 0.7).then(small => this._upload(small, id)).catch(() => {});   // the list still works without the small copy
        d.photos.push(id);
        if (this._data.ai) this._suggest(d, id);
      } catch (e) { this._say(e); }
    }
    this._adding = false; this._fillPhotos();
  }

  /** Ask the home AI what is in a photo that was just added. It only fills an empty name and offers things to tap. */
  async _suggest(d, id) {
    const ai = d.ai || (d.ai = { busy: 0, items: [], name: '', filled: false, note: '' });
    ai.busy++; ai.note = ''; this._fillAi();
    try {
      const got = await this._hass.callWS({ type: 'storage_bins/suggest', photo: id });
      if (got.name) {
        if (!d.name.trim()) { d.name = got.name; ai.filled = true; if (this._draft === d && this._nameInput) this._nameInput.value = got.name; }
        else if (got.name.toLowerCase() !== d.name.trim().toLowerCase()) ai.name = got.name;
      }
      for (const item of got.items || []) if (!ai.items.some(x => x.toLowerCase() === item.toLowerCase())) ai.items.push(item);
    } catch (e) {
      ai.note = 'The photo was added, but the AI could not look at it this time.';
    }
    ai.busy--;
    this._fillAi();
  }

  _fillAi() {
    const d = this._draft, box = this._aiBox;
    if (!box || !box.isConnected) return;
    const ai = d && d.ai;
    if (!ai) return box.replaceChildren();
    const have = new Set(d.contents.split('\n').map(l => l.trim().toLowerCase()).filter(Boolean));
    const left = ai.items.filter(i => !have.has(i.toLowerCase()));          // not yet in the list
    const add = items => { d.contents = (d.contents.trim() ? d.contents.replace(/\s+$/, '') + '\n' : '') + items.join('\n'); this._contentsInput.value = d.contents; this._fillAi(); };
    box.replaceChildren(...[
      ai.busy > 0 && h('div', { class: 'ainote', text: 'Looking at the photo. This takes about 20 seconds.'
        + (!d.name.trim() && !ai.filled ? ' You can save now: the name will be added by itself.' : '') }),
      ai.filled && h('div', { class: 'ainote', text: 'The name was filled in from the photo. Change it if it is wrong.' }),
      ai.name && ai.name.toLowerCase() !== d.name.trim().toLowerCase() && h('button', { type: 'button', id: 'use-name', class: 'sugname', text: 'Name it “' + ai.name + '”',
        onclick: () => { d.name = ai.name; this._nameInput.value = ai.name; ai.name = ''; this._fillAi(); } }),
      left.length > 0 && h('div', { class: 'ainote', text: 'Seen in the photo. Tap to add to the list:' }),
      left.length > 0 && h('div', { class: 'sugs' }, left.map(i => h('button', { type: 'button', class: 'sug', text: i, onclick: () => add([i]) })),
        left.length > 1 && h('button', { type: 'button', id: 'sug-all', class: 'link', text: 'Add all', onclick: () => add(left) })),
      ai.note && h('div', { class: 'ainote', text: ai.note }),
    ].filter(Boolean));
  }

  async _save() {
    const d = this._draft;
    if (!d || this._saving || this._adding) return;
    const num = String(d.number).trim();
    if (num && !/^\d+$/.test(num)) return this._say('The bin number has to be a whole number, like 12.');
    const bin = { name: d.name, location: d.location, contents: d.contents, photos: d.photos };
    if (num) bin.number = Number(num); else if (d.original !== null) bin.number = d.original;
    if (d.original !== null) bin.original_number = d.original;
    this._saving = true; this._saveBtn.disabled = true; this._say('');
    try {
      // no name yet, but a photo: the add-on puts the photo's name on the bin when the AI has looked at it
      // (not when the person took the AI's name out again)
      const auto_name = !!this._data.ai && !d.name.trim() && d.photos.length > 0 && !(d.ai && d.ai.filled);
      const saved = (await this._hass.callWS({ type: 'storage_bins/save', bin, auto_name })).bin;
      this._data.bins = this._data.bins.filter(b => b.number !== d.original && b.number !== saved.number).concat(saved).sort((a, b) => a.number - b.number);
      this._data.next_number = Math.max(this._data.next_number, saved.number + 1);
      this._draft = null; this._saving = false;
      this._go('/' + saved.number, true);
    } catch (e) {
      this._saving = false; this._saveBtn.disabled = false; this._say(e);
    }
  }

  _cancel(existing) {
    this._draft = null;
    if (this._pushed > 0) history.back(); else this._go(existing ? '/' + existing.number : '', true);
  }

  // ---- labels ----
  _renderLabels() {
    const st = this._labels, paper = paperOf(this._data.paper);
    this._header('Print labels', true);
    this._pickBox = h('div', { class: 'picks' }); this._sheet = h('div', { class: 'sheet' }); this._labelCount = h('span', { class: 'meta' });
    const all = on => { st.off = new Set(on ? [] : this._data.bins.map(b => b.number)); this._fillPicks(); this._fillSheet(); };
    this._main.replaceChildren(h('div', { class: 'inner wide', id: 'labels-view' },
      h('p', { text: 'Each label has the bin’s number and a scan code. Pointing a phone camera at the code opens that bin in the Home Assistant app.' }),
      h('div', { class: 'card' },
        h('div', { class: 'under' }, h('h2', { text: 'Bins to print' }),
          h('span', {}, h('button', { class: 'link', text: 'All', onclick: () => all(true) }), ' ', h('button', { class: 'link', text: 'None', onclick: () => all(false) }))),
        this._pickBox,
        h('label', { for: 'extra', text: 'Also print numbers that are not used yet' }),
        h('input', { id: 'extra', type: 'text', placeholder: 'For example 13-30', autocomplete: 'off', value: st.extra, oninput: e => { st.extra = e.target.value; this._fillSheet(); } }),
        h('div', { class: 'hint', text: 'Handy for putting labels on bins first and filling them in later.' })),
      h('div', { class: 'row' }, h('button', { id: 'print', class: 'primary', text: 'Print', onclick: () => (this._data.printer ? this._printHome() : this._print()) }), this._labelCount),
      h('p', { id: 'msg', role: 'alert' }),
      h('label', { class: 'pickrow' },
        h('input', { id: 'stickers', type: 'checkbox', checked: this._stickers(), onchange: e => this._setStickers(e.target.checked) }),
        h('span', { text: 'Sticker sheets (' + paper.sticker + ' labels, 10 on a sheet): print without cut lines' })),
      this._data.printer
        ? h('p', { class: 'hint' }, 'Prints on the ' + this._data.printer + ' at home, in black, on ' + paper.name + ' paper. On plain paper, cut along the dashed lines and tape a label on each bin. ',
            h('button', { id: 'print-here', class: 'link', text: 'Print from this device instead', onclick: () => this._print() }))
        : h('p', { class: 'hint', text: 'Prints from this phone or computer, on ' + paper.name + ' paper. In the print window choose “actual size” (100%), not “fit to page”. On plain paper, cut along the dashed lines and tape a label on each bin.' }),
      this._sheet));
    this._fillPicks(); this._fillSheet();
  }

  _fillPicks() {
    const st = this._labels;
    if (!this._pickBox || !this._pickBox.isConnected) return;
    this._pickBox.replaceChildren(...this._data.bins.map(b => h('label', { class: 'pickrow' },
      h('input', { type: 'checkbox', class: 'pick', data: { number: b.number }, checked: !st.off.has(b.number),
        onchange: e => { if (e.target.checked) st.off.delete(b.number); else st.off.add(b.number); this._fillSheet(); } }),
      h('span', { text: b.number + (b.name ? ' · ' + b.name : '') }))));
    if (!this._data.bins.length) this._pickBox.replaceChildren(h('p', { class: 'meta', text: 'No bins yet.' }));
  }

  _fillSheet() {
    const st = this._labels;
    if (!this._sheet || !this._sheet.isConnected) return;
    const used = new Set(this._data.bins.map(b => b.number));
    const list = this._data.bins.filter(b => !st.off.has(b.number)).map(b => ({ n: b.number, name: b.name, place: b.location }))
      .concat(parseNumbers(st.extra, this._data.limits.number).filter(n => !used.has(n)).map(n => ({ n, name: '', place: '' })))
      .sort((a, b) => a.n - b.n).slice(0, MAX_LABELS);
    this._sheet.replaceChildren(...list.map(label));
    this._labelList = list;
    const pages = pagesOf(list).length;
    this._labelCount.textContent = (list.length === 1 ? '1 label' : list.length + ' labels')
      + (pages ? ' · ' + (pages === 1 ? '1 page' : pages + ' pages') : '');
  }

  /** Whether this device prints on sticker sheets (kept on the device, so the tick stays). */
  _stickers() {
    try { return localStorage.getItem(STICKERS_KEY) === '1'; } catch (e) { return !!this._stickersNow; }
  }

  _setStickers(on) {
    this._stickersNow = !!on;
    try { if (on) localStorage.setItem(STICKERS_KEY, '1'); else localStorage.removeItem(STICKERS_KEY); } catch (e) { /* private mode: only until the page closes */ }
  }

  /** Prints on the house printer: each page of ten labels is drawn as a picture here and Home Assistant passes it on. */
  async _printHome() {
    const list = this._labelList || [];
    if (!list.length || this._printing) return;
    const pages = pagesOf(list), n = pages.length, stickers = this._stickers();
    if (n > MAX_PRINT_PAGES) return this._say('That is ' + n + ' pages. Print up to ' + MAX_PRINT_PAGES + ' pages (' + MAX_PRINT_PAGES * 10 + ' labels) at a time.');
    const button = () => this.shadowRoot.querySelector('#print');
    this._printing = true;
    if (button()) button().disabled = true;
    let sent = 0;
    try {
      // the printer is asked which kind of page it takes (and so, whether it is on) before anything is drawn
      this._say('Asking the printer…', true);
      const want = await this._hass.callWS({ type: 'storage_bins/print_info' });
      for (const page of pages) {
        this._say('Sending page ' + (sent + 1) + ' of ' + n + ' to the printer…', true);
        const picture = await pageBlob(page, LINK, want.picture, { cutLines: !stickers, paper: want.paper, dpi: want.dpi });
        const r = await this._hass.fetchWithAuth('/api/storage_bins/print?page=' + (sent + 1) + '&pages=' + n, { method: 'POST', body: picture });
        if (!r.ok) throw new Error((await r.text().catch(() => '')) || 'The printer did not take the page.');
        sent++;
      }
      this._say('Sent to the printer: ' + (n === 1 ? '1 page.' : n + ' pages.'), true);
    } catch (e) {
      this._say(((e && e.message) || 'The page could not be sent.') + (sent ? (sent === 1 ? ' Page 1 was' : ' Pages 1 to ' + sent + ' were') + ' already sent.' : ''));
    }
    this._printing = false;
    if (button()) button().disabled = false;
  }

  /** Prints from this device: the same page pictures that go to the house printer, each one a whole sheet of paper,
   *  in an empty hidden page of their own. That page is what the device's print window gets. */
  async _print() {
    const list = this._labelList || [];
    if (!list.length || this._printing) return;
    const pages = pagesOf(list), n = pages.length, stickers = this._stickers();
    if (n > MAX_PRINT_PAGES) return this._say('That is ' + n + ' pages. Print up to ' + MAX_PRINT_PAGES + ' pages (' + MAX_PRINT_PAGES * 10 + ' labels) at a time.');
    this._printing = true;
    try {
      this._say(n === 1 ? 'Getting the page ready…' : 'Getting ' + n + ' pages ready…', true);
      const urls = [];
      for (const page of pages) urls.push(URL.createObjectURL(await pageBlob(page, LINK, 'image/png', { cutLines: !stickers, paper: this._data.paper })));
      this._dropPrintFrame();
      const frame = this._frame = h('iframe', { class: 'printframe', title: 'Labels to print', 'aria-hidden': 'true' });
      this._frameUrls = urls;                      // kept until the next print: the print window may still be reading them
      await new Promise(loaded => {
        frame.addEventListener('load', loaded, { once: true });
        frame.srcdoc = '<!doctype html><html><head><meta charset="utf-8"></head><body></body></html>';
        this.shadowRoot.append(frame);
      });
      const doc = frame.contentDocument;
      doc.title = 'Bin labels';
      const style = doc.createElement('style'); style.textContent = printCss(paperOf(this._data.paper));
      doc.head.append(style);
      const pictures = urls.map(url => { const img = doc.createElement('img'); img.alt = ''; img.src = url; return img; });
      doc.body.append(...pictures);
      await Promise.all(pictures.map(img => img.decode().catch(() => {})));
      this._say('', true);
      this._printFrame(frame);
    } catch (e) {
      this._say((e && e.message) || 'The labels could not be made ready for printing.');
    }
    this._printing = false;
  }

  _dropPrintFrame() {
    if (this._frame) this._frame.remove();
    for (const url of this._frameUrls || []) URL.revokeObjectURL(url);
    this._frame = null; this._frameUrls = [];
  }

  _printFrame(frame) { frame.contentWindow.focus(); frame.contentWindow.print(); }

  // ---- backup (administrators only; Home Assistant checks that again) ----
  _renderBackup() {
    this._header('Backup', true);
    const count = n => (n === 1 ? '1 bin' : n + ' bins');
    const actions = h('div', { class: 'row' });
    const file = h('input', { id: 'restore-file', type: 'file', accept: '.zip,application/zip', hidden: true,
      onchange: e => { const f = e.target.files[0]; e.target.value = ''; if (f) ask(f); } });
    const normal = () => actions.replaceChildren(h('button', { id: 'restore', class: 'plain', text: 'Choose a backup file', onclick: () => file.click() }));
    const ask = f => {
      this._say('');
      actions.replaceChildren(
        h('span', { class: 'ask', text: 'Replace ' + (this._data.bins.length ? 'the ' + count(this._data.bins.length) + ' that ' + (this._data.bins.length === 1 ? 'is' : 'are') + ' here now' : 'the list here')
          + ' with what is in “' + f.name + '”? This cannot be undone.' }),
        h('button', { id: 'restore-yes', class: 'primary dangerbg', text: 'Yes, replace', onclick: () => this._restore(f, actions, normal) }),
        h('button', { id: 'restore-no', class: 'plain', text: 'No', onclick: normal }));
    };
    normal();
    this._main.replaceChildren(h('div', { class: 'inner', id: 'backup-view' },
      h('div', { class: 'card' }, h('h2', { text: 'Save a backup' }),
        h('p', { text: 'One file with every bin and every photo. Inside it is also a plain list of all bins (list.txt) that you can open and print. Keep the file somewhere other than this Home Assistant.' }),
        h('div', { class: 'row' }, h('button', { id: 'backup-save', class: 'primary', text: 'Download backup', onclick: () => this._downloadBackup() }))),
      h('div', { class: 'card' }, h('h2', { text: 'Put a backup back' }),
        h('p', { text: 'Every bin and photo that is here now is replaced by the ones in the file. Use it after moving to a new Home Assistant, or to undo a mistake.' }),
        file, actions),
      h('p', { id: 'msg', role: 'alert' })));
  }

  /** The browser fetches the file itself (so a big backup does not have to fit in this page's memory), through an
   *  address Home Assistant signs for this login and that works for a short time only. */
  async _downloadBackup() {
    this._say('Getting the backup ready…', true);
    try {
      const signed = await this._hass.callWS({ type: 'auth/sign_path', path: '/api/storage_bins/backup' });
      const a = h('a', { href: signed.path, download: '' });
      a.style.display = 'none';
      this.shadowRoot.append(a); a.click(); a.remove();
      this._say('The download has started. Look in this device’s downloads for bin-there-backup.', true);
    } catch (e) {
      this._say('The backup could not be started. Try again.');
    }
  }

  async _restore(file, actions, normal) {
    if (this._restoring) return;
    this._restoring = true;
    actions.querySelectorAll('button').forEach(b => { b.disabled = true; });
    this._say('Sending the file and putting the bins back. Keep this page open…', true);
    try {
      const r = await this._hass.fetchWithAuth('/api/storage_bins/restore', { method: 'POST', body: file, headers: { 'Content-Type': 'application/zip' } });
      if (!r.ok) {
        const t = (await r.text().catch(() => '')).trim();
        throw new Error(t && t.length < 200 && !t.startsWith('<') ? t : 'The backup could not be put back. Nothing was changed.');
      }
      const got = await r.json();
      this._draft = null;                       // a form that was left open belongs to the old list
      await this._load(false);
      normal();
      const n = (k, one, many) => (k === 1 ? '1 ' + one : k + ' ' + many);
      this._say(n(got.bins, 'bin', 'bins') + ' and ' + n(got.photos, 'photo', 'photos') + ' are back.'
        + (got.missing_photos ? ' ' + n(got.missing_photos, 'photo was', 'photos were') + ' not in the file.' : '')
        + (got.skipped_bins ? ' ' + n(got.skipped_bins, 'empty bin was', 'empty bins were') + ' left out.' : ''), true);
    } catch (e) {
      normal(); this._say(e);
    }
    this._restoring = false;
  }
}

if (!customElements.get('storage-bins-panel')) customElements.define('storage-bins-panel', StorageBinsPanel);
