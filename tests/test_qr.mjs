// Checks the label QR code maker (frontend/qr.js) against a reference library (python-qrcode) and a real QR reader (zxing-cpp).
// (Not segno as the reference: it adds one extra empty byte after short text, so its dots differ from the standard's.)
//   node test_qr.mjs <python of the test environment>
// The python needs:  pip install qrcode zxing-cpp pillow
import { spawnSync } from 'node:child_process';
import { qrMatrix, qrSvgPath } from '../custom_components/storage_bins/frontend/qr.js';

const py = process.argv[2];
if (!py) { console.log('usage: node test_qr.mjs <python with qrcode + zxing-cpp + pillow>'); process.exit(2); }
const texts = ['7', 'homeassistant://navigate/storage-bins/1', 'homeassistant://navigate/storage-bins/9999',
  'Bin 12: Christmas lights, timer, hooks, extension cord - basement back shelf, left side, second row from the top.',
  'x'.repeat(150), 'caf\u00e9 \u2603'];
let pass = 0, fail = 0;
const check = (name, ok, got) => { ok ? pass++ : fail++; console.log((ok ? 'PASS  ' : 'FAIL  ') + name + (ok ? '' : '   | got: ' + JSON.stringify(got).slice(0, 200))); };

// 1. Same dots as the reference library, for every one of the 8 mask patterns.
const ref = spawnSync(py, ['-c', `
import json, sys, qrcode
from qrcode import constants, util
out = []
for t in json.load(sys.stdin):
    row = []
    for m in range(8):
        q = qrcode.QRCode(version=None, error_correction=constants.ERROR_CORRECT_M, mask_pattern=m, border=0)
        q.add_data(util.QRData(t.encode('utf-8'), mode=util.MODE_8BIT_BYTE))
        q.make(fit=True)
        row.append({'version': q.version, 'rows': [''.join('1' if v else '0' for v in r) for r in q.modules]})
    out.append(row)
print(json.dumps(out))`], { input: JSON.stringify(texts), encoding: 'utf8', maxBuffer: 1 << 26 });
if (ref.status !== 0) { console.log('reference library failed:', ref.stderr.slice(-400)); process.exit(1); }
const want = JSON.parse(ref.stdout);
texts.forEach((t, i) => {
  let same = true, firstBad = null;
  for (let m = 0; m < 8; m++) {
    const got = qrMatrix(t, m), rows = got.modules.map(r => r.map(v => (v ? 1 : 0)).join(''));
    if (got.version !== want[i][m].version || rows.join('|') !== want[i][m].rows.join('|')) { same = false; firstBad = firstBad || { mask: m, version: got.version, wantVersion: want[i][m].version }; }
  }
  check(`same dots as the reference for all 8 patterns: ${JSON.stringify(t.slice(0, 44))}${t.length > 44 ? '…' : ''}`, same, firstBad);
});

// 2. The pattern it picks by itself is one of the 8, and a real reader reads the drawn code back.
const drawn = texts.map(t => { const q = qrMatrix(t); return { text: t, mask: q.mask, size: q.size, path: qrSvgPath(q), rows: q.modules.map(r => r.map(v => (v ? 1 : 0)).join('')) }; });
check('it picks one of the 8 patterns by itself', drawn.every(d => Number.isInteger(d.mask) && d.mask >= 0 && d.mask <= 7), drawn.map(d => d.mask));
check('the drawing has one square per dark dot', drawn.every(d => (d.path.match(/M/g) || []).length === d.rows.join('').split('1').length - 1), null);
const read = spawnSync(py, ['-c', `
import json, sys, zxingcpp
from PIL import Image
out = []
for d in json.load(sys.stdin):
    n, s, q = d['size'], 6, 4
    img = Image.new('L', ((n + 2 * q) * s, (n + 2 * q) * s), 255)
    px = img.load()
    for y, row in enumerate(d['rows']):
        for x, v in enumerate(row):
            if v == '1':
                for dy in range(s):
                    for dx in range(s):
                        px[(x + q) * s + dx, (y + q) * s + dy] = 0
    r = zxingcpp.read_barcodes(img)
    out.append(r[0].text if r else None)
print(json.dumps(out))`], { input: JSON.stringify(drawn), encoding: 'utf8', maxBuffer: 1 << 26 });
if (read.status !== 0) { console.log('QR reader failed:', read.stderr.slice(-400)); process.exit(1); }
const got = JSON.parse(read.stdout);
texts.forEach((t, i) => check(`a QR reader reads it back: ${JSON.stringify(t.slice(0, 44))}${t.length > 44 ? '…' : ''}`, got[i] === t, got[i]));

// 3. Too much text is refused instead of making a broken code.
let threw = false; try { qrMatrix('y'.repeat(400)); } catch (e) { threw = true; }
check('text that is too long is refused', threw, null);

console.log(`\n${pass} passed, ${fail} failed`);
process.exit(fail ? 1 : 0);
