// The label sheet as pictures: one picture per page of Letter or A4 paper. The house printer gets them in the
// kind of file it takes (Home Assistant asks the printer, then passes the picture on or converts it); printing
// from the phone or computer uses the same pictures.
//
// The labels sit exactly where the usual sticker sheets with ten stickers have them (Letter: 2 x 4 inch, Avery
// 5163 / 8163; A4: 99.1 x 57 mm, Avery L7173; and the many look-alikes), so the same page works on plain paper
// (with cut lines) and on sticker sheets (without). Everything on a label keeps at least 6 mm from its edge: a
// printer may shrink the page a little to fit its margins, so a sticker sheet can sit up to about 4 mm off.
import { qrMatrix } from './qr.js?v=1';

export const PER_PAGE = 10;
export const DPI = 200;                   // dots per inch of a page, unless the printer wants it finer
const IN = 25.4;
// in millimetres: the paper, where the first label starts, a label, and the step to the next label
export const PAPERS = {
  letter: { w: 8.5 * IN, h: 11 * IN, left: IN * 5 / 32, top: IN / 2, labelW: 4 * IN, labelH: 2 * IN, pitchX: IN * (4 + 3 / 16), pitchY: 2 * IN,
    name: 'Letter', cssW: '8.5in', cssH: '11in', sticker: '2 × 4 inch' },
  a4: { w: 210, h: 297, left: 4.67, top: 6, labelW: 99.06, labelH: 57, pitchX: 101.6, pitchY: 57,
    name: 'A4', cssW: '210mm', cssH: '297mm', sticker: '99.1 × 57 mm' },
};
export const paperOf = name => PAPERS[name] || PAPERS.letter;
/** [across, down]: the whole page in dots (the same sum as on Home Assistant's side). */
export const pageDots = (paper, dpi = DPI) => { const p = paperOf(paper); return [Math.floor(p.w / IN * dpi + 0.5), Math.floor(p.h / IN * dpi + 0.5)]; };
const PAD_X = 7, PAD_Y = 6, QR = 34, GAP = 4;                                    // millimetres, inside a label
const NUM_MAX = 25, NAME_SIZES = [5, 4.6, 4.2, 3.8], PLACE_SIZE = 3.5, NAME_LINE = 1.2, PLACE_LINE = 1.25, NUM_GAP = 2.5, PLACE_GAP = 0.8;
const FONT = 'Arial, Helvetica, sans-serif';
// letter sizes in mm; MM = dots in a millimetre
const numFont = (mm, MM) => `800 ${mm * MM}px ${FONT}`, nameFont = (mm, MM) => `700 ${mm * MM}px ${FONT}`, placeFont = (mm, MM) => `${mm * MM}px ${FONT}`;

/** The labels split into pages of ten. */
export function pagesOf(list) {
  const pages = [];
  for (let i = 0; i < list.length; i += PER_PAGE) pages.push(list.slice(i, i + PER_PAGE));
  return pages;
}

const width = (g, text, MM) => g.measureText(text).width / MM;                  // in mm, in the font that is set

/** Text broken at spaces into lines no wider than `max` mm (a word that is too wide alone is broken inside). With
 *  `cut`, text that needs more than `most` lines ends in … on the last line; without it the answer is then null. */
function wrap(g, text, max, most, cut, MM) {
  const out = [];
  let rest = String(text || '').trim().replace(/\s+/g, ' ');
  while (rest) {
    if (out.length === most) {
      if (!cut) return null;
      let last = (out[most - 1] + ' ' + rest).replace(/[\s.,;:!?…]+$/, '');   // fill the last line as far as it goes
      while (last.length > 1 && width(g, last + '…', MM) > max) last = last.slice(0, -1).replace(/[\s.,;:]+$/, '');
      out[most - 1] = last + '…';
      break;
    }
    let n = rest.length;
    while (n > 1 && width(g, rest.slice(0, n), MM) > max) n--;
    if (n < rest.length) {
      const space = rest.lastIndexOf(' ', n);
      if (space > 0) n = space;
    }
    out.push(rest.slice(0, n).trim());
    rest = rest.slice(n).trim();
  }
  return out;
}

/** Where the words of one label go. Sizes in mm, measured from the label's top left corner. g: a canvas 2D context
 *  (for measuring letters). The name gets smaller letters before it is cut; the number takes the room that is left.
 *  paper: 'letter' or 'a4' (their labels differ a little in size); dpi: how fine the letters are measured. */
export function layoutLabel(g, l, paper = 'letter', dpi = DPI) {
  const P = paperOf(paper), MM = dpi / IN, TEXT_W = P.labelW - 2 * PAD_X - QR - GAP;
  g.font = placeFont(PLACE_SIZE, MM);
  const place = { size: PLACE_SIZE, lines: wrap(g, l.place, TEXT_W, 2, true, MM) };
  let name = { size: NAME_SIZES[0], lines: [] };
  const text = String(l.name || '').trim();
  if (text) {
    const small = NAME_SIZES[NAME_SIZES.length - 1];
    name = null;
    for (const size of NAME_SIZES) {
      g.font = nameFont(size, MM);
      const lines = wrap(g, text, TEXT_W, 2, false, MM);
      if (lines) { name = { size, lines }; break; }
    }
    if (!name) { g.font = nameFont(small, MM); name = { size: small, lines: wrap(g, text, TEXT_W, 3, true, MM) }; }
  }
  const nameH = name.lines.length * name.size * NAME_LINE, placeH = place.lines.length * PLACE_SIZE * PLACE_LINE;
  const below = (name.lines.length ? NUM_GAP + nameH : 0) + (place.lines.length ? (name.lines.length ? PLACE_GAP : NUM_GAP) + placeH : 0);
  // the number: as tall as the room allows (its digits are about 0.72 of the letter size), and no wider than the text column
  const digits = String(l.n);
  g.font = numFont(NUM_MAX, MM);
  const m = g.measureText(digits);
  const rise = m.actualBoundingBoxAscent > 0 ? m.actualBoundingBoxAscent / (NUM_MAX * MM) : 0.72;
  const size = Math.min(NUM_MAX, (P.labelH - 2 * PAD_Y - below) / rise, NUM_MAX * TEXT_W / (m.width / MM));
  const numH = size * rise, block = numH + below, top = (P.labelH - block) / 2;
  let widest = (m.width / MM) * size / NUM_MAX;
  g.font = nameFont(name.size, MM);
  for (const line of name.lines) widest = Math.max(widest, width(g, line, MM));
  g.font = placeFont(PLACE_SIZE, MM);
  for (const line of place.lines) widest = Math.max(widest, width(g, line, MM));
  const nameTop = top + numH + (name.lines.length ? NUM_GAP : 0);
  const placeTop = nameTop + nameH + (place.lines.length ? (name.lines.length ? PLACE_GAP : NUM_GAP) : 0);
  return { box: { w: P.labelW, h: P.labelH, padX: PAD_X, padY: PAD_Y, textW: TEXT_W }, top, bottom: top + block, widest,
    num: { size, text: digits, base: top + numH }, name: { ...name, top: nameTop }, place: { ...place, top: placeTop } };
}

function drawLabel(g, l, x, y, linkOf, cutLines, first, paper, dpi) {
  const P = paperOf(paper), MM = dpi / IN, LABEL_W = P.labelW, LABEL_H = P.labelH;
  const mm = v => v * MM;
  if (cutLines) {                                    // left, right and bottom; the top only in the first row
    g.save();
    g.strokeStyle = '#888'; g.lineWidth = mm(0.4); g.setLineDash([mm(2), mm(1.5)]);
    g.beginPath();
    g.moveTo(mm(x), mm(y)); g.lineTo(mm(x), mm(y + LABEL_H)); g.lineTo(mm(x + LABEL_W), mm(y + LABEL_H)); g.lineTo(mm(x + LABEL_W), mm(y));
    if (first) g.lineTo(mm(x), mm(y));
    g.stroke();
    g.restore();
  }
  // scan code: whole dots only, so the edges stay sharp
  const qr = qrMatrix(linkOf(l.n)), n = qr.size + 8, cell = Math.max(1, Math.floor(mm(QR) / n)), size = cell * n;
  const qx = Math.round(mm(x + LABEL_W - PAD_X - QR) + (mm(QR) - size) / 2), qy = Math.round(mm(y + (LABEL_H - QR) / 2) + (mm(QR) - size) / 2);
  g.fillStyle = '#000';
  for (let r = 0; r < qr.size; r++) for (let c = 0; c < qr.size; c++) if (qr.modules[r][c]) g.fillRect(qx + (c + 4) * cell, qy + (r + 4) * cell, cell, cell);
  // number, name, place: one block, centred top to bottom, left of the code
  const lay = layoutLabel(g, l, paper, dpi), tx = mm(x + PAD_X);
  g.textAlign = 'left'; g.fillStyle = '#000';
  g.textBaseline = 'alphabetic'; g.font = numFont(lay.num.size, MM);
  g.fillText(lay.num.text, tx, mm(y + lay.num.base));
  g.textBaseline = 'top'; g.font = nameFont(lay.name.size, MM);
  lay.name.lines.forEach((line, i) => g.fillText(line, tx, mm(y + lay.name.top + i * lay.name.size * NAME_LINE + lay.name.size * 0.1)));
  g.fillStyle = '#333'; g.font = placeFont(lay.place.size, MM);
  lay.place.lines.forEach((line, i) => g.fillText(line, tx, mm(y + lay.place.top + i * lay.place.size * PLACE_LINE + lay.place.size * 0.12)));
}

/** One page of up to ten labels ({n, name, place}) drawn on a new canvas. linkOf(n) is what the scan code opens.
 *  cutLines: dashed lines to cut along (plain paper); leave them off for sticker sheets.
 *  paper: 'letter' or 'a4'. dpi: dots per inch (200 unless the printer wants a finer page). */
export function drawPage(labels, linkOf, { cutLines = true, paper = 'letter', dpi = DPI } = {}) {
  const P = paperOf(paper), [W, H] = pageDots(paper, dpi);
  const canvas = document.createElement('canvas');
  canvas.width = W; canvas.height = H;
  const g = canvas.getContext('2d');
  g.fillStyle = '#fff'; g.fillRect(0, 0, W, H);
  labels.slice(0, PER_PAGE).forEach((l, i) => drawLabel(g, l, P.left + (i % 2) * P.pitchX, P.top + Math.floor(i / 2) * P.pitchY, linkOf, cutLines, i < 2, paper, dpi));
  return canvas;
}

/** The page as a picture file: type 'image/jpeg' or 'image/png'; options as for drawPage. */
export function pageBlob(labels, linkOf, type, options) {
  return new Promise((resolve, reject) => drawPage(labels, linkOf, options).toBlob(
    blob => (blob ? resolve(blob) : reject(new Error('The label page could not be made.'))), type, type === 'image/jpeg' ? 0.92 : undefined));
}
