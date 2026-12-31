"""End-to-end test of the Bins add-on on a throw-away Home Assistant on this computer (never the real one).

    <venv>/bin/python run_e2e.py            API checks, then the page checks in headless Firefox (e2e_ui.mjs)
    <venv>/bin/python run_e2e.py --api      API checks only
    <venv>/bin/python run_e2e.py --keep     leave the test Home Assistant running at the end (prints its address)
    <venv>/bin/python run_e2e.py --real-ai <Ollama address> <model> <photo.jpg>
                                            only this: one real photo through the add-on to a real Ollama, timed
    <venv>/bin/python run_e2e.py --lost-list
                                            only this: a start with a saved list that cannot be read (photos must stay)

Needs a Python environment with the same Home Assistant version as the house:
    python3 -m venv venv && venv/bin/pip install homeassistant==<version> zxing-cpp pillow qrcode
(zxing-cpp + pillow read the labels' scan codes back; qrcode is the reference for test_qr.mjs.)
It starts Home Assistant on port 8129 with an empty settings folder, makes three people (Alex = admin,
Family = normal user, Sam = blocked in the add-on's settings) and removes the folder afterwards.
It does that four times. Three use the storage_bins: lines in configuration.yaml that older versions needed (they are
taken over into Home Assistant's settings screens): no photo AI, photo AI + the printer Home Assistant knows, a typed
printer address. The fourth has no such lines: the add-on is added, changed and removed on the settings screens.
A fifth start finds a damaged list file and old photos: Home Assistant sets the file aside, and the photos must stay.
The photo AI in the tests is a stand-in on port 8131 that always "sees" hand tools; nothing is sent to the NAS.
The printer is a stand-in on port 8632 that keeps the pages it is sent; nothing goes to the real printer.
"""
import asyncio
import base64
import json
import os
import shutil
import struct
import subprocess
import sys
import tempfile
import time

import aiohttp
from aiohttp import web

HERE = os.path.dirname(os.path.abspath(__file__))
SRC = os.path.abspath(os.path.join(HERE, '..', 'custom_components', 'storage_bins'))
PORT = 8129
BASE = 'http://127.0.0.1:%d' % PORT
CLIENT = BASE + '/'


def page_picture(kind, width, height):
    """A stand-in label page of that size: white with a black block, a grey bar and a row of single dots.
    -> (the picture file, its grey dots). Pillow is one of Home Assistant's own parts, so it is always there."""
    import io
    from PIL import Image, ImageDraw
    im = Image.new('L', (width, height), 255)
    draw = ImageDraw.Draw(im)
    draw.rectangle((width // 10, height // 10, width // 2, height // 5), fill=0)
    draw.rectangle((width // 3, height // 2, width - 40, height // 2 + 30), fill=120)
    for x in range(0, 200, 2):
        draw.point((width // 2 + x, height // 3), fill=0)
    out = io.BytesIO()
    im.save(out, kind, **({'quality': 85} if kind == 'JPEG' else {}))
    return out.getvalue(), im.tobytes()


JPEG = page_picture('JPEG', 1700, 2200)[0]             # a Letter page at 200 dots per inch
HP_LIKE = {'formats': ['application/vnd.hp-PCL', 'image/jpeg', 'image/urf', 'image/pwg-raster'], 'resolutions': [300, 600],
           'types': ['sgray_8', 'srgb_8'], 'media': ['na_letter_8.5x11in', 'iso_a4_210x297mm']}
AI_PORT = 8131
PRINTER_PORT = 8632
AI_REPLY = '{"name": "hand tools", "items": ["Screwdriver", "Pliers", "storage bin", "<b>Hammer</b>"]}'
results = []


def check(name, ok, got=None):
    ok = bool(ok)                 # a check may hand in any value (a name, a list): what counts is whether it is there
    results.append(ok)
    print(('PASS  ' if ok else 'FAIL  ') + name + ('' if ok else '   | got: %r' % (got,)))


class WS:
    def __init__(self, session, token):
        self.session, self.token, self.n, self.events = session, token, 0, []

    async def open(self):
        self.ws = await self.session.ws_connect(BASE + '/api/websocket')
        await self.ws.receive_json()
        await self.ws.send_json({'type': 'auth', 'access_token': self.token})
        assert (await self.ws.receive_json())['type'] == 'auth_ok'
        return self

    async def call(self, type_, _wait=20, **kw):
        self.n += 1
        await self.ws.send_json({'id': self.n, 'type': type_, **kw})
        while True:
            m = await asyncio.wait_for(self.ws.receive_json(), _wait)
            if m.get('type') == 'event':
                self.events.append(m)
            elif m.get('id') == self.n:
                return m

    async def wait_event(self, seconds=5):
        end = time.time() + seconds
        while not self.events and time.time() < end:
            try:
                m = await asyncio.wait_for(self.ws.receive_json(), max(0.05, end - time.time()))
            except asyncio.TimeoutError:
                break
            if m.get('type') == 'event':
                self.events.append(m)
        return self.events.pop(0) if self.events else None


async def token_for_code(session, code):
    async with session.post(BASE + '/auth/token', data={'client_id': CLIENT, 'grant_type': 'authorization_code', 'code': code}) as r:
        return await r.json()


async def login(session, username, password):
    async with session.post(BASE + '/auth/login_flow', json={'client_id': CLIENT, 'handler': ['homeassistant', None], 'redirect_uri': CLIENT}) as r:
        flow = await r.json()
    async with session.post(BASE + '/auth/login_flow/' + flow['flow_id'], json={'client_id': CLIENT, 'username': username, 'password': password}) as r:
        done = await r.json()
    return await token_for_code(session, done['result'])


async def prepare(session):
    """Finish the first-run screens and make the three people. -> {name: token dict}"""
    async with session.post(BASE + '/api/onboarding/users', json={'client_id': CLIENT, 'name': 'Alex', 'username': 'alex', 'password': 'test-pass-1', 'language': 'en'}) as r:
        code = (await r.json())['auth_code']
    tokens = {'Alex': await token_for_code(session, code)}
    head = {'Authorization': 'Bearer ' + tokens['Alex']['access_token']}
    # the web server answers before every add-on is loaded (more so on a first start, when Home Assistant still
    # fetches packages): wait until Home Assistant itself says it is running
    end = time.time() + 240
    while time.time() < end:
        async with session.get(BASE + '/api/config', headers=head) as r:
            if r.status == 200 and (await r.json()).get('state') == 'RUNNING':
                break
        await asyncio.sleep(0.5)
    for step, body in (('core_config', None), ('analytics', None), ('integration', {'client_id': CLIENT, 'redirect_uri': CLIENT})):
        async with session.post(BASE + '/api/onboarding/' + step, json=body, headers=head) as r:
            await r.read()
    admin = await WS(session, tokens['Alex']['access_token']).open()
    # newer Home Assistants try new network settings (the http: lines of this test house) for five minutes and then
    # go back and restart unless an admin confirms them; older ones do not know this command, which is fine
    await admin.call('http/config/promote')
    for name in ('Family', 'Sam'):
        user = (await admin.call('config/auth/create', name=name, group_ids=['system-users'], local_only=False))['result']['user']
        await admin.call('config/auth_provider/homeassistant/create', user_id=user['id'], username=name.lower(), password='test-pass-1')
        tokens[name] = await login(session, name.lower(), 'test-pass-1')
    await admin.ws.close()
    return tokens


async def api_checks(session, tokens, config_dir, fake, printer):
    tok = {n: t['access_token'] for n, t in tokens.items()}
    head = lambda n: {'Authorization': 'Bearer ' + tok[n]}  # noqa: E731
    alex = await WS(session, tok['Alex']).open()
    fam = await WS(session, tok['Family']).open()
    sam = await WS(session, tok['Sam']).open()

    r = await alex.call('storage_bins/list')
    check('the admin gets an empty list to start with', r.get('success') and r['result']['bins'] == [] and r['result']['next_number'] == 1, r)
    check('the list says who is asking', r.get('success') and r['result'].get('user') == 'Alex', r)

    # photos
    async with session.post(BASE + '/api/storage_bins/photo', data=JPEG, headers=head('Family')) as resp:
        up = await resp.json() if resp.status == 200 else {'status': resp.status}
    pid = up.get('id', '')
    check('a normal family user can upload a photo', len(pid) == 20 and pid.endswith('.jpg'), up)
    async with session.post(BASE + '/api/storage_bins/photo?thumb_for=' + pid, data=JPEG, headers=head('Family')) as resp:
        check('a small copy of the photo can be added', resp.status == 200, resp.status)
    async with session.post(BASE + '/api/storage_bins/photo', data=b'<svg onload=alert(1)>', headers=head('Family')) as resp:
        check('a file that is not a picture is refused', resp.status == 415, resp.status)
    async with session.post(BASE + '/api/storage_bins/photo', data=b'\xff\xd8\xff' + b'0' * (4 * 1024 * 1024 + 10), headers=head('Family')) as resp:
        check('a picture over 4 MB is refused', resp.status == 413, resp.status)
    async with session.post(BASE + '/api/storage_bins/photo', data=JPEG) as resp:
        check('uploading without a login is refused', resp.status == 401, resp.status)
    async with session.get(BASE + '/api/storage_bins/photo/' + pid, headers=head('Alex')) as resp:
        body = await resp.read()
        check('the photo comes back for a logged-in user', resp.status == 200 and body == JPEG and resp.headers.get('Content-Type') == 'image/jpeg', (resp.status, len(body)))
        check('the photo is not allowed to be read as a web page', resp.headers.get('X-Content-Type-Options') == 'nosniff', dict(resp.headers))
    async with session.get(BASE + '/api/storage_bins/photo/' + pid + '?thumb=1', headers=head('Alex')) as resp:
        check('the small copy comes back', resp.status == 200 and (await resp.read()) == JPEG, resp.status)
    async with session.get(BASE + '/api/storage_bins/photo/' + pid) as resp:
        check('the photo is refused without a login', resp.status == 401, resp.status)
    async with session.get(BASE + '/api/storage_bins/photo/..%2f..%2fsecrets.yaml', headers=head('Alex')) as resp:
        check('a photo name that tries to leave the folder is refused', resp.status in (400, 404), resp.status)

    # saving
    await alex.call('storage_bins/subscribe')
    r = await fam.call('storage_bins/save', bin={'name': 'Christmas lights', 'location': 'Basement, back shelf', 'contents': 'lights\ntimer', 'photos': [pid]})
    b = r.get('result', {}).get('bin', {})
    check('a normal family user can add a bin', r.get('success') and b.get('number') == 1 and b.get('created_by') == 'Family' and b.get('photos') == [pid], r)
    ev = await alex.wait_event()
    check('other open screens are told that something changed', bool(ev) and ev['event'].get('changed') is True, ev)
    r = await alex.call('storage_bins/save', bin={'number': 1, 'name': 'Tools'})
    check('a number that is in use is refused with a clear reason', not r.get('success') and r['error']['code'] == 'number_taken' and 'Bin 1' in r['error']['message'], r)
    r = await alex.call('storage_bins/save', bin={'number': 12, 'name': '<img src=x onerror=alert(1)>', 'location': 'Garage'})
    check('odd text is stored as plain text', r.get('success') and r['result']['bin']['name'] == '<img src=x onerror=alert(1)>', r)
    r = await alex.call('storage_bins/save', bin={'original_number': 12, 'number': 12, 'name': 'Tools', 'location': 'Garage'})
    check('a bin can be edited', r.get('success') and r['result']['bin']['name'] == 'Tools' and r['result']['bin']['updated_by'] == 'Alex', r)
    r = await alex.call('storage_bins/save', bin={'name': 'x', 'photos': ['aaaaaaaaaaaaaaaa.jpg']})
    check('a photo that was never uploaded is refused', not r.get('success') and r['error']['code'] == 'bad_photo', r)
    r = await fam.call('storage_bins/list')
    res = r.get('result', {})
    check('the list shows both bins in order, the places and the next number',
          [x['number'] for x in res.get('bins', [])] == [1, 12] and res.get('locations') == ['Basement, back shelf', 'Garage'] and res.get('next_number') == 13, r)

    # photo suggestions (the AI here is the stand-in)
    check('the list says photo suggestions are switched on', res.get('ai') is True, res.get('ai'))
    r = await fam.call('storage_bins/suggest', photo=pid)
    check('a photo gets a suggested name and list, tidied', r.get('success') and r['result'] == {'name': 'Hand tools', 'items': ['Screwdriver', 'Pliers', '<b>Hammer</b>']}, r)
    asked = fake['asked'][-1] if fake['asked'] else {}
    check('the AI was sent that photo, and the model named in the settings',
          asked.get('model') == 'test-vision' and (asked.get('messages') or [{}])[0].get('images') == [base64.b64encode(JPEG).decode()], asked.get('model'))
    r = await fam.call('storage_bins/suggest', photo='aaaaaaaaaaaaaaaa.jpg')
    check('asking about a photo that is not there gives a clear reason', not r.get('success') and r['error']['code'] == 'bad_photo', r)
    r = await fam.call('storage_bins/suggest', photo='../secrets.yaml')
    check('a photo name that tries to leave the folder is refused here too', not r.get('success') and r['error']['code'] == 'bad_photo', r)
    fake['mode'] = 'garbage'
    r = await fam.call('storage_bins/suggest', photo=pid)
    check('an answer that makes no sense is refused with a plain message', not r.get('success') and r['error']['code'] == 'ai_bad_reply', r)
    fake['mode'] = 'flood'
    r = await fam.call('storage_bins/suggest', photo=pid)
    check('an answer from the AI that is megabytes long is not taken in', not r.get('success') and r['error']['code'] == 'ai_failed', r)
    fake['mode'] = 'down'
    r = await fam.call('storage_bins/suggest', photo=pid)
    check('when the AI is not there the page gets a plain message', not r.get('success') and r['error']['code'] == 'ai_failed', r)
    fake['mode'] = 'slow'
    t0 = time.time()
    r = await fam.call('storage_bins/suggest', photo=pid)
    check('an AI that takes too long is given up on', not r.get('success') and r['error']['code'] == 'ai_failed' and time.time() - t0 < 7, (r, round(time.time() - t0, 1)))
    fake['mode'] = 'ok'

    # a name that arrives after the bin was saved (someone taps Save while the AI is still looking at the photo)
    async def new_photo():
        async with session.post(BASE + '/api/storage_bins/photo', data=JPEG, headers=head('Family')) as resp:
            return (await resp.json()).get('id', '')

    async def name_of(number, seconds=0):              # the bin's name now, or once it has one (waits up to `seconds`)
        end = time.time() + seconds
        while True:
            now = (await alex.call('storage_bins/list')).get('result', {}).get('bins', [])
            name = next((x['name'] for x in now if x['number'] == number), None)
            if name or time.time() >= end:
                return name
            await asyncio.sleep(0.3)

    async def asked_more_than(n, seconds=3):           # wait until the stand-in AI has received a new question
        end = time.time() + seconds
        while len(fake['asked']) <= n and time.time() < end:
            await asyncio.sleep(0.1)
        return len(fake['asked']) > n

    fam2 = await WS(session, tok['Family']).open()
    fake['mode'] = 'hold'
    fake['gate'].clear()                               # the AI is "still looking" until the gate is opened
    pid2, before = await new_photo(), len(fake['asked'])
    form_asks = asyncio.create_task(fam2.call('storage_bins/suggest', photo=pid2))     # what the form does when a photo is added
    await asked_more_than(before)
    r = await fam.call('storage_bins/save', bin={'number': 20, 'photos': [pid2]}, auto_name=True)
    check('a bin can be saved while the AI is still looking at its photo', bool(r.get('success')) and await name_of(20) == '', r)
    fake['gate'].set()
    check('and it gets its name by itself when the answer comes', await name_of(20, 6) == 'Hand tools', await name_of(20))
    await form_asks
    check('the AI was asked once about that photo, not twice', len(fake['asked']) - before == 1, len(fake['asked']) - before)
    fake['gate'].clear()
    pid3, before = await new_photo(), len(fake['asked'])
    await fam.call('storage_bins/save', bin={'number': 21, 'photos': [pid3]}, auto_name=True)
    asked = await asked_more_than(before)
    await fam.call('storage_bins/save', bin={'original_number': 21, 'number': 21, 'name': 'Mine', 'photos': [pid3]})
    fake['gate'].set()
    await asyncio.sleep(1.5)
    check('a name typed before the answer came is kept', asked and await name_of(21) == 'Mine', (asked, await name_of(21)))
    fake['mode'] = 'ok'
    pid4 = await new_photo()
    await fam.call('storage_bins/save', bin={'number': 22, 'photos': [pid4]})
    await asyncio.sleep(1)
    check('a bin saved without a name on purpose is left without one', await name_of(22) == '', await name_of(22))
    fake['mode'] = 'down'
    pid5 = await new_photo()
    r = await fam.call('storage_bins/save', bin={'number': 23, 'photos': [pid5]}, auto_name=True)
    await asyncio.sleep(1)
    check('when the AI is not there the bin is still saved, just without a name', bool(r.get('success')) and await name_of(23) == '', r)
    fake['mode'] = 'ok'
    for number in (20, 21, 22, 23):
        await fam.call('storage_bins/delete', number=number)
    await fam2.ws.close()

    # printing labels on the house printer (the printer here is a stand-in that keeps what it is sent)
    check('the list names the printer Home Assistant already knows, without the code at the end of its name', res.get('printer') == 'Test printer', res.get('printer'))

    async def send_page(who, data, query='?page=2&pages=3'):
        async with session.post(BASE + '/api/storage_bins/print' + query, data=data, headers=head(who) if who else {}) as resp:
            return resp.status, await resp.text()

    n = len(printer['jobs'])
    status, text = await send_page('Family', JPEG)
    job = printer['jobs'][-1] if len(printer['jobs']) > n else {}
    check('a label page is passed on to the printer as a print job', status == 200 and job.get('operation') == 2 and job.get('document') == JPEG, (status, text, job.get('operation')))
    check('the printer is told who printed, that it is a JPEG picture and which page it is',
          job.get('requesting-user-name') == 'Family' and job.get('document-format') == 'image/jpeg' and 'page 2 of 3' in job.get('job-name', '')
          and job.get('printer-uri') == 'ipp://127.0.0.1:%d/ipp/print' % PRINTER_PORT, {k: v for k, v in job.items() if k != 'document'})
    check('and to use Letter paper, one side, black ink only, fitted to the page',
          (job.get('media'), job.get('sides'), job.get('print-color-mode'), job.get('print-scaling'), job.get('copies')) == ('na_letter_8.5x11in', 'one-sided', 'monochrome', 'fit', 1),
          {k: v for k, v in job.items() if k != 'document'})
    n = len(printer['jobs'])
    status, _ = await send_page('Family', b'\x89PNG\r\n\x1a\n' + b'0' * 50)
    check('only a JPEG page is passed on', status == 415 and len(printer['jobs']) == n, status)
    status, _ = await send_page('Family', b'\xff\xd8\xff' + b'0' * (4 * 1024 * 1024 + 10))
    check('a page over 4 MB is refused', status == 413 and len(printer['jobs']) == n, status)
    status, _ = await send_page(None, JPEG)
    check('printing without a login is refused', status == 401 and len(printer['jobs']) == n, status)
    status, _ = await send_page('Sam', JPEG)
    check('a blocked person cannot print', status == 403 and len(printer['jobs']) == n, status)
    printer['mode'] = 'refuse'
    status, text = await send_page('Family', JPEG)
    check('when the printer refuses the page, the person is told so', status == 502 and 'printer' in text.lower(), (status, text))
    printer['mode'] = 'down'
    status, text = await send_page('Family', JPEG)
    check('when the printer does not answer properly, the person is told so', status == 502 and 'printer' in text.lower(), (status, text))
    printer['mode'] = 'ok'
    printer['flood'] = True
    status, text = await send_page('Family', JPEG)
    check('an answer from the printer that is megabytes long is not taken as an answer', status == 502 and 'printer' in text.lower(), (status, text))
    printer['flood'] = False

    # which kind of file the printer gets depends on what the printer says it takes
    from test_core import read_pwg

    async def print_info(who=fam):
        r = await who.call('storage_bins/print_info')
        return r.get('result') if r.get('success') else r.get('error')

    async def send_and_get(data):
        n = len(printer['jobs'])
        status, text = await send_page('Family', data, '?page=1&pages=1')
        return status, text, (printer['jobs'][-1] if len(printer['jobs']) > n else {})

    got = await print_info()
    check('for a printer that takes JPEG the page is told to draw a Letter page at 200 dots per inch and send a JPEG',
          got == {'picture': 'image/jpeg', 'dpi': 200, 'width': 1700, 'height': 2200, 'paper': 'letter'}, got)
    got = await print_info(sam)
    check('a blocked person is not told about the printer', (got or {}).get('code') == 'not_allowed', got)
    asked = printer['asked']
    await send_and_get(JPEG)
    await send_and_get(JPEG)
    check('the printer is not asked again for every page', printer['asked'] == asked, (asked, printer['asked']))
    status, text, job = await send_and_get(page_picture('JPEG', 1654, 2339)[0])
    check('a picture that is not the size of the paper is refused', status == 400 and not job, (status, text))

    printer.update(formats=['application/octet-stream', 'image/urf', 'image/pwg-raster'], resolutions=[300, 600])
    got = await print_info()
    check('for a printer without JPEG that takes PWG raster the page is told to draw at 300 dots per inch and send a PNG',
          got == {'picture': 'image/png', 'dpi': 300, 'width': 2550, 'height': 3300, 'paper': 'letter'}, got)
    png, dots = page_picture('PNG', 2550, 3300)
    status, text, job = await send_and_get(png)
    try:
        head_, rows = read_pwg(job.get('document') or b'')
    except (AssertionError, IndexError, struct.error) as err:
        head_, rows = {'error': repr(err)}, []
    check('that printer gets the page as PWG raster, with the same paper and settings but no fitting',
          status == 200 and job.get('document-format') == 'image/pwg-raster' and job.get('media') == 'na_letter_8.5x11in'
          and job.get('print-color-mode') == 'monochrome' and 'print-scaling' not in job, (status, text, {k: v for k, v in job.items() if k != 'document'}))
    check('the raster page is a Letter page at 300 dots per inch in grey', (head_.get('class'), head_.get('dpi'), head_.get('width'), head_.get('height'),
          head_.get('space'), head_.get('size_name'), head_.get('pages')) == ('PwgRaster', (300, 300), 2550, 3300, 18, 'na_letter_8.5x11in', 1), head_)
    check('and has every dot of the picture', b''.join(rows) == dots, (len(rows), len(job.get('document') or b'')))
    status, text, job = await send_and_get(JPEG)
    check('a JPEG is not passed on to that printer', status == 415 and not job, (status, text))

    printer.update(resolutions=[600], types=['srgb_8'])
    got = await print_info()
    status, text, job = await send_and_get(png)
    try:
        head_, rows = read_pwg(job.get('document') or b'')
    except (AssertionError, IndexError, struct.error) as err:
        head_, rows = {'error': repr(err)}, []
    doubled = bytes(v for v in dots[1200 * 2550:1201 * 2550] for _ in range(6))      # line 1200 of the picture: each dot twice, as colour
    check('a printer that only takes 600 dots per inch in colour gets the same drawing with every dot doubled',
          (got or {}).get('dpi') == 300 and status == 200 and (head_.get('dpi'), head_.get('width'), head_.get('height'), head_.get('space'), head_.get('bits_pixel'))
          == ((600, 600), 5100, 6600, 19, 24) and rows[2400] == doubled and rows[2401] == doubled, (got, status, text, head_))

    printer.update(formats=['application/pdf', 'application/postscript'])
    got = await print_info()
    status, text, job = await send_and_get(JPEG)
    document = job.get('document') or b''
    check('a printer that only takes PDF gets the JPEG inside a one-page Letter PDF',
          (got or {}).get('picture') == 'image/jpeg' and status == 200 and job.get('document-format') == 'application/pdf' and document.startswith(b'%PDF-')
          and JPEG in document and b'/MediaBox [0 0 612 792]' in document and job.get('print-scaling') == 'fit', (got, status, text, document[:20]))

    printer.update(formats=['application/postscript'])
    got = await print_info()
    status, text, job = await send_and_get(JPEG)
    check('for a printer that takes none of the three, the person is told to print from the device',
          (got or {}).get('code') == 'printer_no_format' and status == 502 and 'from this device' in text and not job, (got, status, text))
    printer.update(HP_LIKE)
    got = await print_info()
    status, text, job = await send_and_get(JPEG)
    check('when the printer is asked again and takes JPEG, pages go out as JPEG again',
          (got or {}).get('picture') == 'image/jpeg' and status == 200 and job.get('document-format') == 'image/jpeg' and job.get('document') == JPEG, (got, status, text))

    # the blocked person
    r = await sam.call('storage_bins/list')
    check('a blocked person cannot read the list', not r.get('success') and r['error']['code'] == 'not_allowed', r)
    r = await sam.call('storage_bins/save', bin={'name': 'x'})
    check('a blocked person cannot add a bin', not r.get('success') and r['error']['code'] == 'not_allowed', r)
    r = await sam.call('storage_bins/delete', number=1)
    check('a blocked person cannot delete a bin', not r.get('success') and r['error']['code'] == 'not_allowed', r)
    r = await sam.call('storage_bins/suggest', photo=pid)
    check('a blocked person cannot ask the photo AI', not r.get('success') and r['error']['code'] == 'not_allowed', r)
    r = await sam.call('storage_bins/subscribe')
    check('a blocked person cannot listen for changes', not r.get('success') and r['error']['code'] == 'not_allowed', r)
    async with session.get(BASE + '/api/storage_bins/photo/' + pid, headers=head('Sam')) as resp:
        check('a blocked person cannot see a photo', resp.status == 403, resp.status)
    async with session.post(BASE + '/api/storage_bins/photo', data=JPEG, headers=head('Sam')) as resp:
        check('a blocked person cannot upload a photo', resp.status == 403, resp.status)

    # on disk, then delete
    photo_dir = os.path.join(config_dir, 'storage_bins_photos')
    await asyncio.sleep(2.5)
    saved = json.load(open(os.path.join(config_dir, '.storage', 'storage_bins')))['data']
    check('the bins are saved in Home Assistant\'s own storage', sorted(saved['bins']) == ['1', '12'], saved)
    check('the photo and its small copy are files in the photo folder', sorted(os.listdir(photo_dir)) == [pid[:16] + '.jpg', pid[:16] + '_t.jpg'], os.listdir(photo_dir))
    r = await fam.call('storage_bins/delete', number=1)
    check('a normal family user can delete a bin', r.get('success'), r)
    check('deleting a bin removes its photo files', os.listdir(photo_dir) == [], os.listdir(photo_dir))
    r = await fam.call('storage_bins/delete', number=1)
    check('deleting a bin that is gone gives a clear reason', not r.get('success') and r['error']['code'] == 'not_found', r)

    # the add-on's own icon (folder brand/), as Home Assistant shows it under Settings > Devices & services
    r = await alex.call('brands/access_token')
    with open(os.path.join(SRC, 'brand', 'icon.png'), 'rb') as f:
        icon = f.read()
    async with session.get(BASE + '/api/brands/integration/storage_bins/icon.png?token=' + ((r.get('result') or {}).get('token') or 'x')) as resp:
        check('Home Assistant serves the add-on\'s own icon', resp.status == 200 and await resp.read() == icon, (r.get('success'), resp.status))
    # the page itself
    async with session.get(BASE + '/api/panels' if False else BASE + '/storage_bins_static/storage-bins-panel.js') as resp:
        text = await resp.text()
        check('the page file is served', resp.status == 200 and 'storage-bins-panel' in text, resp.status)
    await backup_checks(session, head, alex, fam)
    panels = (await alex.call('get_panels')).get('result', {})
    p = panels.get('storage-bins', {})
    # (this test house has the early version's settings lines, and the early version was called "Home inventory")
    check('a house that used the early version keeps "Home inventory" in the sidebar, for everyone, not only admins',
          p.get('title') == 'Home inventory' and p.get('require_admin') is False, p)
    r = await fam.call('storage_bins/list')
    check('and the page is told that name', r.get('success') and r['result'].get('title') == 'Home inventory', (r.get('result') or {}).get('title'))
    for w in (alex, fam, sam):
        await w.ws.close()


async def backup_checks(session, head, alex, fam):
    """One file with every bin and photo, and putting it back. Only an administrator may do either."""
    import io
    import zipfile

    address, back = BASE + '/api/storage_bins/backup', BASE + '/api/storage_bins/restore'

    async def bins_now():
        return (await fam.call('storage_bins/list'))['result']['bins']

    async def photo(pid):
        async with session.get(BASE + '/api/storage_bins/photo/' + pid, headers=head('Alex')) as resp:
            return resp.status, await resp.read()

    async with session.post(BASE + '/api/storage_bins/photo', data=JPEG, headers=head('Alex')) as resp:
        pid = (await resp.json())['id']
    r = await alex.call('storage_bins/save', bin={'number': 4000, 'name': 'Backup test', 'location': 'Attic', 'contents': 'rope\ntape', 'photos': [pid]})
    check('(a bin with a photo for the backup checks was added)', r.get('success'), r)
    before = await bins_now()
    used = sorted({p for b in before for p in b['photos']})
    r, r2 = await alex.call('storage_bins/list'), await fam.call('storage_bins/list')
    check('the list tells the page who is an administrator', r['result'].get('admin') is True and r2['result'].get('admin') is False, (r['result'].get('admin'), r2['result'].get('admin')))

    # saving a backup
    for who, want in (('Family', 403), ('Sam', 403), (None, 401)):
        async with session.get(address, headers=head(who) if who else {}) as resp:
            check('a backup is refused for %s' % (who or 'someone without a login'), resp.status == want, resp.status)
    async with session.get(address, headers=head('Alex')) as resp:
        blob = await resp.read()
        check('an administrator gets one zip file with a dated name',
              resp.status == 200 and resp.headers.get('Content-Type') == 'application/zip' and blob[:2] == b'PK'
              and 'attachment; filename="bin-there-backup-20' in resp.headers.get('Content-Disposition', ''), (resp.status, dict(resp.headers)))
    z = zipfile.ZipFile(io.BytesIO(blob))
    doc = json.loads(z.read('bins.json'))
    check('the file holds every bin as it is', doc.get('format') == 'bin-there-backup' and doc.get('bins') == before, doc.get('bins'))
    check('and every photo, byte for byte', used and all([z.read('photos/' + p) == (await photo(p))[1] for p in used]), z.namelist())
    text = z.read('list.txt').decode()
    check('and a list that people can read and print', 'Bin 4000: Backup test' in text and 'Where: Attic' in text and '- rope' in text, text[-200:])
    r = await alex.call('auth/sign_path', path='/api/storage_bins/backup')
    async with session.get(BASE + ((r.get('result') or {}).get('path') or '/none')) as resp:
        check('the download works through an address Home Assistant signed for the administrator (how the page does it)',
              resp.status == 200 and (await resp.read())[:2] == b'PK', resp.status)
    r = await fam.call('auth/sign_path', path='/api/storage_bins/backup')
    async with session.get(BASE + ((r.get('result') or {}).get('path') or '/none')) as resp:
        check('an address signed for a normal user is refused', resp.status == 403, resp.status)
    leftovers = [n for n in os.listdir(tempfile.gettempdir()) if n.startswith('bin_there_')]
    check('no work file is left behind after a download', not leftovers, leftovers)

    # putting a backup back
    for who, want in (('Family', 403), ('Sam', 403), (None, 401)):
        async with session.post(back, data=blob, headers=head(who) if who else {}) as resp:
            check('putting a backup back is refused for %s' % (who or 'someone without a login'), resp.status == want, resp.status)
    async with session.post(back, data=b'this is not a backup', headers=head('Alex')) as resp:
        said = await resp.text()
        check('a file that is not a backup is refused in plain words', resp.status == 400 and 'Nothing was changed' in said, (resp.status, said))
    check('and the bins are untouched by all of that', await bins_now() == before, None)

    # the house changes after the backup: a bin goes, another one comes with a new photo
    async with session.post(BASE + '/api/storage_bins/photo', data=JPEG + b'later', headers=head('Alex')) as resp:
        later = (await resp.json())['id']
    await alex.call('storage_bins/delete', number=4000)
    await alex.call('storage_bins/save', bin={'number': 4001, 'name': 'Added after the backup', 'photos': [later]})
    check('(the photo of the deleted bin is gone, the new one is there)', (await photo(pid))[0] == 404 and (await photo(later))[0] == 200, None)
    alex.events.clear()
    async with session.post(back, data=blob, headers=head('Alex')) as resp:
        body = await resp.json() if resp.status == 200 else await resp.text()
        check('an administrator can put the backup back', resp.status == 200 and body == {'bins': len(before), 'photos': len(used), 'missing_photos': 0, 'skipped_bins': 0}, (resp.status, body))
    check('the bins are again as they were when the backup was made', await bins_now() == before, None)
    check('the photos are back, byte for byte', all([(await photo(p)) == (200, z.read('photos/' + p)) for p in used]), None)
    check('the photo of a bin that the backup replaced is removed', (await photo(later))[0] == 404, None)
    ev = await alex.wait_event()
    check('open screens are told that the list changed', bool(ev) and ev['event'].get('changed') is True, ev)

    # a backup with a photo file that is not a picture: the bin comes back without it, and it is counted
    out = io.BytesIO()
    with zipfile.ZipFile(out, 'w') as made:
        made.writestr('bins.json', json.dumps({'format': 'bin-there-backup', 'version': 1, 'made': 'x', 'bins': [
            {'number': 5, 'name': 'Paint', 'photos': ['00000000000000aa.jpg', '../secrets.yaml']}, {'number': 6, 'photos': ['00000000000000bb.jpg']}]}))
        made.writestr('photos/00000000000000aa.jpg', '<svg onload=alert(1)>')
        made.writestr('../secrets.yaml', 'x: 1')
    async with session.post(back, data=out.getvalue(), headers=head('Alex')) as resp:
        body = await resp.json() if resp.status == 200 else await resp.text()
        check('a backup with a bad photo comes back without that photo and says so',
              resp.status == 200 and body == {'bins': 1, 'photos': 0, 'missing_photos': 3, 'skipped_bins': 1}, (resp.status, body))
    now = await bins_now()
    check('and nothing from the file lands outside the photo folder', [b['number'] for b in now] == [5] and now[0]['photos'] == [] and (await photo('00000000000000aa.jpg'))[0] == 404, now)
    async with session.post(back, data=blob, headers=head('Alex')) as resp:
        check('(the good backup is put back again for the checks that follow)', resp.status == 200 and await bins_now() == before, resp.status)
    alex.events.clear()
    leftovers = [n for n in os.listdir(tempfile.gettempdir()) if n.startswith('bin_there_')]
    check('no work file is left behind after putting backups back', not leftovers, leftovers)


async def off_checks(session, tokens):
    fam = await WS(session, tokens['Family']['access_token']).open()
    r = await fam.call('storage_bins/list')
    check('without AI settings the list says photo suggestions are off', r.get('success') and r['result'].get('ai') is False, r)
    check('printing switched on but no printer known to Home Assistant: the list names no printer', r.get('success') and r['result'].get('printer', 'missing') is None, r)
    async with session.post(BASE + '/api/storage_bins/print?page=1&pages=1', data=JPEG, headers={'Authorization': 'Bearer ' + tokens['Family']['access_token']}) as resp:
        check('and a page sent anyway is refused with "not set up"', resp.status == 503, resp.status)
    r = await fam.call('storage_bins/suggest', photo='aaaaaaaaaaaaaaaa.jpg')
    check('and asking for one gives a plain "not switched on"', not r.get('success') and r['error']['code'] == 'ai_off', r)
    await fam.ws.close()
    alex = await WS(session, tokens['Alex']['access_token']).open()
    entries = (await alex.call('config_entries/get', domain='storage_bins')).get('result') or []
    check("the old settings lines were taken over into Home Assistant's settings screens",
          len(entries) == 1 and entries[0].get('source') == 'import' and entries[0].get('state') == 'loaded', entries)
    issues = ((await alex.call('repairs/list_issues')).get('result') or {}).get('issues', [])
    check('and a notice says that the lines can be removed', [i.get('issue_id') for i in issues if i.get('domain') == 'storage_bins'] == ['yaml_settings'], issues)
    await alex.ws.close()


async def start_fake_ai():
    """A stand-in for Ollama on this computer. state['mode'] (or POST /mode {"mode": ...}) sets how it answers:
    ok = sees hand tools, garbage = text that is not an answer, flood = an answer that is megabytes long,
    down = error, slow = answers after 8 seconds,
    hold = keeps "looking" until state['gate'] is set (or POST /mode {"mode": "release"}), at most 4.5 seconds."""
    state = {'mode': 'ok', 'asked': [], 'gate': asyncio.Event()}

    async def chat(request):
        body = await request.json()
        state['asked'].append(body)
        if state['mode'] == 'down':
            return web.Response(status=500, text='no')
        if state['mode'] == 'slow':
            await asyncio.sleep(8)
        if state['mode'] == 'hold':
            try:
                await asyncio.wait_for(state['gate'].wait(), 4.5)
            except asyncio.TimeoutError:
                pass
        content = 'I cannot see the image.' if state['mode'] == 'garbage' else AI_REPLY
        if state['mode'] == 'flood':                   # a proper answer with megabytes of filler around it
            content += ' ' * 3_000_000
        return web.json_response({'model': body.get('model'), 'message': {'role': 'assistant', 'content': content}, 'done': True})

    async def mode(request):
        want = (await request.json())['mode']
        if want == 'release':
            state['gate'].set()
        else:
            state['mode'] = want
            if want == 'hold':
                state['gate'].clear()
        return web.json_response({'mode': state['mode']})

    app = web.Application(client_max_size=20 * 1024 * 1024)
    async def tags(request):
        if state['mode'] == 'down':
            return web.Response(status=500, text='no')
        return web.json_response({'models': [{'name': 'test-vision', 'model': 'test-vision'}]})

    app.router.add_post('/api/chat', chat)
    app.router.add_get('/api/tags', tags)
    app.router.add_post('/mode', mode)
    runner = web.AppRunner(app)
    await runner.setup()
    await web.TCPSite(runner, '127.0.0.1', AI_PORT).start()
    return state, runner


async def url_checks(session, tokens, printer):
    fam = await WS(session, tokens['Family']['access_token']).open()
    r = await fam.call('storage_bins/list')
    check('with a printer address in the settings, the list shows the name from the settings', r.get('success') and r['result'].get('printer') == 'Url printer', r)
    await fam.ws.close()
    n = len(printer['jobs'])
    async with session.post(BASE + '/api/storage_bins/print?page=1&pages=1', data=JPEG, headers={'Authorization': 'Bearer ' + tokens['Family']['access_token']}) as resp:
        status = resp.status
    job = printer['jobs'][-1] if len(printer['jobs']) > n else {}
    check('and a page goes to that address', status == 200 and job.get('printer-uri') == 'ipp://127.0.0.1:%d/ipp/print' % PRINTER_PORT and job.get('document') == JPEG, (status, job.get('printer-uri')))
    alex = await WS(session, tokens['Alex']['access_token']).open()
    entries = (await alex.call('config_entries/get', domain='storage_bins')).get('result') or []
    await alex.ws.close()
    admin = tokens['Alex']['access_token']
    status, form = await flow_post(session, admin, OPTIONS, {'handler': entries[0]['entry_id'] if entries else 'x'})
    check('the settings screen shows the taken-over choices', (shown(form, 'blocked_users'), shown(form, 'ai'), shown(form, 'printer')) == (['Sam'], 'off', 'custom'), (status, form))
    status, form = await flow_post(session, admin, OPTIONS + '/' + form.get('flow_id', 'x'), {'blocked_users': ['Sam'], 'ai': 'off', 'printer': 'custom'})
    check('and the taken-over printer address and name',
          (form.get('step_id'), shown(form, 'printer_url'), shown(form, 'printer_name')) == ('printer', 'ipp://127.0.0.1:%d/ipp/print' % PRINTER_PORT, 'Url printer'), (status, form))


async def start_fake_printer():
    """A stand-in for the printer on this computer: it keeps every job it is sent in state['jobs'] (the settings as
    plain values plus 'operation' and 'document'). state['mode']: ok = takes the page, refuse = says it is not
    taking jobs, down = answers with an error page. state['flood']: its answers are megabytes too long."""
    from test_core import parse_ipp, printer_answer
    state = {'mode': 'ok', 'jobs': [], 'asked': 0, **HP_LIKE}

    def attr(tag, name, value):
        return bytes([tag]) + struct.pack('>H', len(name)) + name.encode() + struct.pack('>H', len(value)) + value

    async def ipp(request):
        data = await request.read()
        if state['mode'] == 'down':
            return web.Response(status=500, text='<html>printer trouble</html>')
        _, operation, request_id, groups, document = parse_ipp(data)
        if operation == 0x000B:                                # "what can you take?"
            state['asked'] += 1
            return web.Response(body=printer_answer(request_id, 0, state['formats'], state['resolutions'], state['types'], state['media']),
                                content_type='application/ipp')
        job = {'operation': operation, 'document': document}
        for group in groups.values():
            for name, values in group.items():
                tag, value = values[0]
                job[name] = struct.unpack('>i', value)[0] if tag in (0x21, 0x23) else value.decode()
        ok = state['mode'] == 'ok'
        if ok:
            state['jobs'].append(job)
        body = struct.pack('>BBHI', 2, 0, 0x0000 if ok else 0x0506, request_id) + b'\x01' + attr(0x47, 'attributes-charset', b'utf-8') + attr(0x48, 'attributes-natural-language', b'en')
        if ok:
            body += b'\x02' + attr(0x21, 'job-id', struct.pack('>i', len(state['jobs'])))
        # 'flood': a proper answer followed by megabytes that do not belong there
        return web.Response(body=body + b'\x03' + (b'\x00' * 3_000_000 if state.get('flood') else b''), content_type='application/ipp')

    app = web.Application(client_max_size=20 * 1024 * 1024)
    async def mode(request):                                   # the page checks switch it with this
        told = await request.json()
        state['mode'] = told.get('mode', state['mode'])
        for key in ('formats', 'resolutions', 'types', 'media'):
            if key in told:
                state[key] = told[key]
        return web.json_response({'mode': state['mode']})

    app.router.add_post('/ipp/print', ipp)
    app.router.add_post('/mode', mode)
    runner = web.AppRunner(app)
    await runner.setup()
    await web.TCPSite(runner, '127.0.0.1', PRINTER_PORT).start()
    return state, runner


FLOW, OPTIONS = '/api/config/config_entries/flow', '/api/config/config_entries/options/flow'


async def flow_post(session, token, path, body):
    """One step on a settings screen. -> (status, what Home Assistant shows next)"""
    async with session.post(BASE + path, json=body, headers={'Authorization': 'Bearer ' + token}) as r:
        try:
            return r.status, await r.json()
        except Exception:
            return r.status, {}


def field(form, name):
    return next((f for f in form.get('data_schema') or [] if f.get('name') == name), {})


def shown(form, name):
    """What a box on a settings screen shows to start with."""
    f = field(form, name)
    return f.get('default', (f.get('description') or {}).get('suggested_value'))


def choices(form, name):
    options = ((field(form, name).get('selector') or {}).get('select') or {}).get('options', [])
    return {(o['value'] if isinstance(o, dict) else o): (o.get('label') if isinstance(o, dict) else o) for o in options}


def boxes(form):
    return [f.get('name') for f in form.get('data_schema') or []]


async def change_settings(session, token, admin, **changes):
    """Go through the settings screens once, leaving every answer as it is except `changes`. -> the last screen"""
    entry = ((await admin.call('config_entries/get', domain='storage_bins')).get('result') or [{}])[0]
    status, form = await flow_post(session, token, OPTIONS, {'handler': entry.get('entry_id', 'x')})
    for _ in range(5):
        if form.get('type') != 'form':
            break
        body = {}
        for f in form.get('data_schema') or []:
            suggested = (f.get('description') or {}).get('suggested_value')
            if f['name'] in changes:
                body[f['name']] = changes[f['name']]
            elif 'default' in f:
                body[f['name']] = f['default']
            elif suggested is not None:
                body[f['name']] = suggested
        status, form = await flow_post(session, token, OPTIONS + '/' + form['flow_id'], body)
    return form


async def screen_checks(session, tokens, config_dir, printer):
    """No settings-file lines at all: the add-on is added, changed, removed and added again on Home Assistant's
    settings screens, without a restart."""
    tok = {n: t['access_token'] for n, t in tokens.items()}
    head = lambda n: {'Authorization': 'Bearer ' + tok[n]}  # noqa: E731
    alex = await WS(session, tok['Alex']).open()
    fam = await WS(session, tok['Family']).open()
    sam = await WS(session, tok['Sam']).open()
    printer_id = 'entry:01JTESTPRINTER00000000000000'
    printer_url = 'ipp://127.0.0.1:%d/ipp/print' % PRINTER_PORT
    ai_url = 'http://127.0.0.1:%d' % AI_PORT

    async def print_page(who='Family'):
        n = len(printer['jobs'])
        async with session.post(BASE + '/api/storage_bins/print?page=1&pages=1', data=JPEG, headers=head(who)) as resp:
            return resp.status, (printer['jobs'][-1] if len(printer['jobs']) > n else {})

    panels = (await alex.call('get_panels')).get('result') or {}
    r = await fam.call('storage_bins/list')
    check('before it is added there is no sidebar entry and no list', 'storage-bins' not in panels and not r.get('success'), (sorted(panels), r))

    status, _ = await flow_post(session, tok['Family'], FLOW, {'handler': 'storage_bins'})
    check('a normal family user cannot add it', status in (401, 403), status)

    status, form = await flow_post(session, tok['Alex'], FLOW, {'handler': 'storage_bins'})
    check('the admin gets the first settings screen', status == 200 and form.get('type') == 'form' and form.get('step_id') == 'user', (status, form))
    check('it asks who may not use it, about names from photos, about the house printer, about the paper and for the name in the sidebar',
          boxes(form) == ['blocked_users', 'ai', 'printer', 'paper', 'sidebar_name'] and shown(form, 'sidebar_name') == 'Bin There', (boxes(form), shown(form, 'sidebar_name')))
    check('the paper starts as the usual one of the country Home Assistant is set to (Letter in the US)', shown(form, 'paper') == 'letter' and set(choices(form, 'paper')) == {'letter', 'a4'}, (shown(form, 'paper'), choices(form, 'paper')))
    check('the people of this Home Assistant can be picked', {'Alex', 'Family', 'Sam'} <= set(choices(form, 'blocked_users')), choices(form, 'blocked_users'))
    check('the printer Home Assistant knows is on the list, next to "none" and "another printer"',
          choices(form, 'printer').get(printer_id) == 'Test printer' and {'none', 'custom'} <= set(choices(form, 'printer')), choices(form, 'printer'))
    check('to start with, names from photos and the house printer are off', (shown(form, 'ai'), shown(form, 'printer')) == ('off', 'none'), (shown(form, 'ai'), shown(form, 'printer')))
    flow = FLOW + '/' + form.get('flow_id', 'x')

    status, form = await flow_post(session, tok['Alex'], flow, {'blocked_users': ['Sam'], 'ai': 'ollama', 'printer': printer_id})
    check('with names from photos switched on, the next screen asks for the Ollama server', form.get('step_id') == 'ai' and boxes(form) == ['ai_url', 'ai_model', 'ai_timeout'], (status, form))
    status, form = await flow_post(session, tok['Alex'], flow, {'ai_url': 'http://127.0.0.1:9', 'ai_model': 'test-vision', 'ai_timeout': 5})
    check('a server that does not answer is refused with a plain message', form.get('step_id') == 'ai' and form.get('errors') == {'ai_url': 'cannot_connect'}, (status, form.get('errors')))
    check('and what was typed is still in the boxes', (shown(form, 'ai_url'), shown(form, 'ai_model'), shown(form, 'ai_timeout')) == ('http://127.0.0.1:9', 'test-vision', 5),
          (shown(form, 'ai_url'), shown(form, 'ai_model'), shown(form, 'ai_timeout')))
    status, form = await flow_post(session, tok['Alex'], flow, {'ai_url': 'not a link', 'ai_model': 'test-vision', 'ai_timeout': 5})
    check('an address that is not a web address is refused', form.get('errors') == {'ai_url': 'bad_address'}, (status, form.get('errors')))
    status, form = await flow_post(session, tok['Alex'], flow, {'ai_url': ai_url, 'ai_model': 'no-such-model', 'ai_timeout': 5})
    check('a model the server does not have is refused', form.get('errors') == {'ai_model': 'model_not_found'}, (status, form.get('errors')))
    status, done = await flow_post(session, tok['Alex'], flow, {'ai_url': ai_url + '/', 'ai_model': 'test-vision', 'ai_timeout': 5})
    check('with a server and a model that are there, it is added', done.get('type') == 'create_entry' and done.get('title') == 'Bin There', (status, done))

    panels = (await alex.call('get_panels')).get('result') or {}
    panel = panels.get('storage-bins') or {}
    check('the sidebar entry is there now, for everyone, under the add-on\'s own name', panel.get('title') == 'Bin There' and panel.get('require_admin') is False, panel)
    r = await fam.call('storage_bins/list')
    check('the family user gets the list: names from photos on, the printer named', r.get('success') and r['result'].get('ai') is True and r['result'].get('printer') == 'Test printer', r)
    r = await sam.call('storage_bins/list')
    check('the person picked as "may not use it" is refused', not r.get('success') and r['error']['code'] == 'not_allowed', r)
    status, job = await print_page()
    check('a label page goes to the picked printer', status == 200 and job.get('printer-uri') == printer_url, (status, job.get('printer-uri')))
    async with session.post(BASE + '/api/storage_bins/photo', data=JPEG, headers=head('Family')) as resp:
        pid = (await resp.json()).get('id', '') if resp.status == 200 else ''
    r = await fam.call('storage_bins/suggest', photo=pid)
    check('and a photo gets a name from the server that was typed in', r.get('success') and r['result'].get('name') == 'Hand tools', r)

    status, again = await flow_post(session, tok['Alex'], FLOW, {'handler': 'storage_bins'})
    check('it cannot be added a second time', again.get('type') == 'abort' and again.get('reason') == 'single_instance_allowed', (status, again))

    r = await fam.call('storage_bins/save', bin={'number': 7, 'name': 'Paint', 'location': 'Garage', 'photos': [pid]})
    check('a bin is saved', r.get('success'), r)
    await fam.call('storage_bins/subscribe')
    fam.events.clear()

    entries = (await alex.call('config_entries/get', domain='storage_bins')).get('result') or []
    entry = entries[0] if entries else {}
    check('Home Assistant lists it as added by hand, running, with a settings button',
          len(entries) == 1 and entry.get('source') == 'user' and entry.get('state') == 'loaded' and entry.get('supports_options') is True, entries)
    status, form = await flow_post(session, tok['Alex'], OPTIONS, {'handler': entry.get('entry_id', 'x')})
    check('the settings button opens the first screen with what was picked',
          form.get('step_id') == 'init' and (shown(form, 'blocked_users'), shown(form, 'ai'), shown(form, 'printer')) == (['Sam'], 'ollama', printer_id), (status, form))
    opt = OPTIONS + '/' + form.get('flow_id', 'x')
    status, form = await flow_post(session, tok['Alex'], opt, {'blocked_users': [], 'ai': 'ollama', 'printer': 'custom'})
    check('the photo screen shows the server, model and waiting time that were saved',
          form.get('step_id') == 'ai' and (shown(form, 'ai_url'), shown(form, 'ai_model'), shown(form, 'ai_timeout')) == (ai_url, 'test-vision', 5), (status, form))
    status, form = await flow_post(session, tok['Alex'], opt, {'ai_url': ai_url, 'ai_model': 'test-vision', 'ai_timeout': 5})
    check('with "another printer" picked, the next screen asks for its address and a name', form.get('step_id') == 'printer' and boxes(form) == ['printer_url', 'printer_name'], (status, form))
    status, form = await flow_post(session, tok['Alex'], opt, {'printer_url': 'ftp://x/y', 'printer_name': 'Shed printer'})
    check('an address that is not a printer address is refused', form.get('step_id') == 'printer' and form.get('errors') == {'printer_url': 'bad_printer'}, (status, form.get('errors')))
    status, done = await flow_post(session, tok['Alex'], opt, {'printer_url': printer_url, 'printer_name': 'Shed printer'})
    check('with a printer address the changes are saved', done.get('type') == 'create_entry', (status, done))

    r = {}
    for _ in range(40):                                        # the add-on starts again by itself, which takes a moment
        r = await sam.call('storage_bins/list')
        if r.get('success'):
            break
        await asyncio.sleep(0.25)
    check('without a restart the changes count: the person who was shut out gets the list now', r.get('success'), r)
    got = r.get('result') or {}
    check('the printer has its new name and names from photos are still on', got.get('printer') == 'Shed printer' and got.get('ai') is True, got)
    check('the bin saved before the change is still there, with its photo', [(b['number'], b['photos']) for b in got.get('bins', [])] == [(7, [pid])], got.get('bins'))
    event = await fam.wait_event(5)
    check('a page that was open is told to ask again', bool(event) and (event.get('event') or {}).get('changed') is True, event)
    check('the list says which paper the labels are for', got.get('paper') == 'letter', got.get('paper'))
    status, job = await print_page('Sam')
    check('and a label page goes to the address that was typed in', status == 200 and job.get('printer-uri') == printer_url and job.get('requesting-user-name') == 'Sam', (status, job.get('printer-uri')))

    # the name in the sidebar: every house can call it what it likes
    await change_settings(session, tok['Alex'], alex, sidebar_name='  Our bins ')
    for _ in range(40):
        r = await fam.call('storage_bins/list')
        if r.get('success') and r['result'].get('title') == 'Our bins':
            break
        await asyncio.sleep(0.25)
    panel = ((await alex.call('get_panels')).get('result') or {}).get('storage-bins') or {}
    check('a name typed on the settings screen is the name in the sidebar and on the page',
          panel.get('title') == 'Our bins' and r.get('success') and r['result'].get('title') == 'Our bins', (panel.get('title'), (r.get('result') or {}).get('title')))
    status, job = await print_page('Family')
    check('and the printer\'s list of jobs shows it too', status == 200 and job.get('job-name', '').startswith('Our bins labels'), (status, job.get('job-name')))
    entry = ((await alex.call('config_entries/get', domain='storage_bins')).get('result') or [{}])[0]
    check('the entry under Settings keeps the add-on\'s own name', entry.get('title') == 'Bin There', entry.get('title'))
    await change_settings(session, tok['Alex'], alex, sidebar_name='')
    for _ in range(40):
        r = await fam.call('storage_bins/list')
        if r.get('success') and r['result'].get('title') == 'Bin There':
            break
        await asyncio.sleep(0.25)
    check('with the box left empty it is "Bin There" again', r.get('success') and r['result'].get('title') == 'Bin There', (r.get('result') or {}).get('title'))

    # the paper: changed to A4 on the settings screen
    status, form = await flow_post(session, tok['Alex'], OPTIONS, {'handler': entry.get('entry_id', 'x')})
    check('the settings screen shows the paper in use', shown(form, 'paper') == 'letter', (status, shown(form, 'paper')))
    opt = OPTIONS + '/' + form.get('flow_id', 'x')
    status, form = await flow_post(session, tok['Alex'], opt, {'blocked_users': [], 'ai': 'off', 'printer': 'custom', 'paper': 'a4'})
    status, done = await flow_post(session, tok['Alex'], opt, {'printer_url': printer_url, 'printer_name': 'Shed printer'})
    for _ in range(40):
        r = await fam.call('storage_bins/list')
        if r.get('success') and r['result'].get('paper') == 'a4':
            break
        await asyncio.sleep(0.25)
    check('with A4 picked, the list says A4', done.get('type') == 'create_entry' and r.get('success') and r['result'].get('paper') == 'a4', (done, r.get('result', {}).get('paper')))
    r = await fam.call('storage_bins/print_info')
    check('the page is told to draw an A4 page', r.get('result') == {'picture': 'image/jpeg', 'dpi': 200, 'width': 1654, 'height': 2339, 'paper': 'a4'}, r)
    n = len(printer['jobs'])
    async with session.post(BASE + '/api/storage_bins/print?page=1&pages=1', data=page_picture('JPEG', 1654, 2339)[0], headers=head('Family')) as resp:
        status = resp.status
    job = printer['jobs'][-1] if len(printer['jobs']) > n else {}
    check('an A4 page goes to the printer as A4', status == 200 and job.get('media') == 'iso_a4_210x297mm', (status, job.get('media')))
    status, job = await print_page()
    check('and a Letter page is refused now', status == 400 and not job, status)
    printer['media'] = ['na_letter_8.5x11in', 'na_legal_8.5x14in']
    r = await fam.call('storage_bins/print_info')
    check('a printer that does not list A4 paper is named as such', not r.get('success') and r['error']['code'] == 'printer_no_paper' and 'A4' in r['error']['message'], r)
    printer.update(HP_LIKE)

    async with session.delete(BASE + '/api/config/config_entries/entry/' + entry.get('entry_id', 'x'), headers=head('Alex')) as resp:
        status = resp.status
    panels = (await alex.call('get_panels')).get('result') or {}
    r = await fam.call('storage_bins/list')
    check('when it is removed, the sidebar entry goes and the list says it is not set up',
          status == 200 and 'storage-bins' not in panels and not r.get('success') and r['error']['code'] == 'not_loaded', (status, 'storage-bins' in panels, r))
    status, _ = await print_page()
    async with session.get(BASE + '/api/storage_bins/photo/' + pid, headers=head('Family')) as resp:
        check('photos and printing answer "not set up" too', (status, resp.status) == (503, 503), (status, resp.status))

    status, form = await flow_post(session, tok['Alex'], FLOW, {'handler': 'storage_bins'})
    status, done = await flow_post(session, tok['Alex'], FLOW + '/' + form.get('flow_id', 'x'), {'ai': 'off', 'printer': 'none'})
    check('added again with everything off, it needs no more screens', done.get('type') == 'create_entry', (status, done))
    r = await fam.call('storage_bins/list')
    got = r.get('result') or {}
    check('the bins were kept; names from photos and the house printer are off',
          r.get('success') and [b['number'] for b in got.get('bins', [])] == [7] and got.get('ai') is False and got.get('printer') is None, r)
    async with session.get(BASE + '/api/storage_bins/photo/' + pid, headers=head('Family')) as resp:
        check('and so was the photo', resp.status == 200 and await resp.read() == JPEG, resp.status)
    # names from photos through an AI that is set up in Home Assistant itself (here: two stand-ins, one of which cannot see pictures)
    import hashlib

    def seen_by_ai():
        try:
            with open(os.path.join(config_dir, 'fake_vision_seen.jsonl')) as f:
                return [json.loads(line) for line in f if line.strip()]
        except OSError:
            return []

    def ai_mode(mode):
        with open(os.path.join(config_dir, 'fake_vision_mode.txt'), 'w') as f:
            f.write(mode)

    async def new_photo():
        async with session.post(BASE + '/api/storage_bins/photo', data=JPEG, headers=head('Family')) as resp:
            return (await resp.json()).get('id', '') if resp.status == 200 else ''

    entries = (await alex.call('config_entries/get', domain='storage_bins')).get('result') or []
    status, form = await flow_post(session, tok['Alex'], OPTIONS, {'handler': entries[0]['entry_id'] if entries else 'x'})
    check('the choices for names from photos include an AI that is set up in Home Assistant', set(choices(form, 'ai')) == {'off', 'ai_task', 'ollama'}, choices(form, 'ai'))
    opt = OPTIONS + '/' + form.get('flow_id', 'x')
    status, form = await flow_post(session, tok['Alex'], opt, {'blocked_users': ['Sam'], 'ai': 'ai_task', 'printer': 'none'})
    check('the next screen lists the AI that can look at pictures, and not the one that cannot',
          form.get('step_id') == 'ai_task' and boxes(form) == ['ai_entity', 'ai_timeout'] and choices(form, 'ai_entity') == {'ai_task.test_vision': 'Test vision'}, (status, form))
    status, done = await flow_post(session, tok['Alex'], opt, {'ai_entity': 'ai_task.test_vision', 'ai_timeout': 20})
    for _ in range(40):
        r = await fam.call('storage_bins/list')
        if r.get('success') and r['result'].get('ai') is True:
            break
        await asyncio.sleep(0.25)
    check('picking it switches names from photos on', done.get('type') == 'create_entry' and r.get('success') and r['result'].get('ai') is True, (done, r))
    before = len(seen_by_ai())
    photo = await new_photo()
    r = await fam.call('storage_bins/suggest', _wait=30, photo=photo)
    check('a photo gets its name and its list of things from that AI', r.get('success') and r['result'] == {'name': 'Hand tools', 'items': ['hammer', 'pliers']}, r)
    asked = seen_by_ai()[before:]
    one = asked[0] if asked else {}
    check('the AI was asked once, with the photo itself, the question and the two things to fill in',
          len(asked) == 1 and len(one.get('attachments', [])) == 1 and one['attachments'][0]['mime'] == 'image/jpeg'
          and one['attachments'][0]['sha'] == hashlib.sha256(JPEG).hexdigest() and 'photo' in one.get('instructions', '') and one.get('fields') == ['items', 'name'], asked)
    ai_mode('text')
    r = await fam.call('storage_bins/suggest', _wait=30, photo=await new_photo())
    check('an AI that answers inside a sentence is still understood', r.get('success') and r['result'] == {'name': 'Garden things', 'items': ['rake']}, r)
    ai_mode('down')
    r = await fam.call('storage_bins/suggest', _wait=30, photo=await new_photo())
    check('when that AI gives an error, the person is told the photo helper did not answer', not r.get('success') and r['error']['code'] == 'ai_failed', r)
    ai_mode('ok')
    r = await sam.call('storage_bins/suggest', _wait=30, photo=photo)
    check('a blocked person cannot ask it', not r.get('success') and r['error']['code'] == 'not_allowed', r)
    # the photos are handed to the AI through Home Assistant's media system; that must not open them up to others
    r = await fam.call('media_source/resolve_media', media_content_id='media-source://storage_bins/' + photo)
    link = (r.get('result') or {}).get('url', '')
    async with session.get(BASE + link if link.startswith('/') else BASE + '/none') as resp:
        check('through the media system a family user gets the photo', r.get('success') and resp.status == 200 and await resp.read() == JPEG, (r, resp.status))
    r = await sam.call('media_source/resolve_media', media_content_id='media-source://storage_bins/' + photo)
    link = (r.get('result') or {}).get('url', '')
    async with session.get(BASE + link if link.startswith('/') else BASE + '/none') as resp:
        check('and a blocked person does not', resp.status in (403, 404), (r, resp.status))
    r = await fam.call('media_source/resolve_media', media_content_id='media-source://storage_bins/0123456789abcdef.jpg')
    check('a photo that does not exist is not handed out', not r.get('success'), r)
    r = await fam.call('media_source/resolve_media', media_content_id='media-source://storage_bins/../.storage/auth')
    check('nor is any other file', not r.get('success'), r)
    r = await fam.call('media_source/browse_media', media_content_id='media-source://storage_bins')
    check('the photos are not listed in the media browser', not r.get('success') or not (r.get('result') or {}).get('children'), r)
    # an AI on the internet costs money per question, so there is a limit for everyone together (last AI check of this run:
    # after it the AI is not asked again for ten minutes)
    answers = [await fam.call('storage_bins/suggest', _wait=30, photo=photo) for _ in range(70)]
    good = sum(1 for a in answers if a.get('success'))
    refused = [a for a in answers if not a.get('success')]
    check('after many questions in ten minutes the AI is not asked again, and the person is told to wait',
          0 < good <= 60 and refused and all(a['error']['code'] == 'ai_busy' for a in refused) and len(seen_by_ai()) <= 60,
          (good, len(refused), refused[:1], len(seen_by_ai())))
    issues = ((await alex.call('repairs/list_issues')).get('result') or {}).get('issues', [])
    check('there is no notice about old settings lines, as there are none', not [i for i in issues if i.get('domain') == 'storage_bins'], issues)
    for ws in (alex, fam, sam):
        await ws.ws.close()
    log = open(os.path.join(config_dir, 'run.log')).read()
    bad = [line for line in log.splitlines() if 'storage_bins' in line and ('ERROR' in line or 'Traceback' in line or 'blocking call' in line)]
    check('Home Assistant logged no errors about the add-on', not bad, bad[:3])
    # (wanted warning: the add-on saying once that the stand-in AI did not answer)
    notes = [line for line in log.splitlines() if 'storage_bins' in line and 'WARNING' in line and 'not been tested by Home Assistant' not in line
             and 'components.http.ban' not in line and 'photo AI' not in line]
    check('and no warnings about it, other than the usual "custom add-on" one', not notes, notes[:3])


def start_ha(config_dir, python, ai=None, printer=None, ipp_entry=False, yaml=True, fake_vision=False, seed=None):
    """ai: None, or (address, model, seconds to wait) for the add-on's photo-AI settings.
    printer: None, 'ha' (printing on, on the printer Home Assistant knows), or (address, name) for its printer settings.
    ipp_entry: Home Assistant knows the stand-in printer, the way its own IPP integration would hold it.
    yaml: False = no storage_bins: lines in configuration.yaml at all (the add-on is then added on the settings screens).
    fake_vision: Home Assistant has two stand-in AIs of its own (tests/fake_vision), the way an AI integration offers them.
    seed: None, or a function(config_dir) that puts files in the settings folder before Home Assistant starts."""
    os.makedirs(os.path.join(config_dir, 'custom_components'))
    os.symlink(SRC, os.path.join(config_dir, 'custom_components', 'storage_bins'))
    with open(os.path.join(config_dir, 'configuration.yaml'), 'w') as f:
        f.write('homeassistant:\n  name: Test house\n  country: US\n  internal_url: "%s"\nhttp:\n  server_host: 127.0.0.1\n  server_port: %d\nfrontend:\n' % (BASE, PORT))
        if yaml:
            f.write('storage_bins:\n  blocked_users:\n    - Sam\n')
        if ai:
            f.write('  ai:\n    url: "%s"\n    model: "%s"\n    timeout: %d\n' % ai)
        if printer == 'ha':
            f.write('  printer:\n')
        elif printer:
            f.write('  printer:\n    url: "%s"\n    name: "%s"\n' % printer)
    stamp, entries = '2026-01-01T00:00:00+00:00', []
    if fake_vision:
        os.symlink(os.path.join(HERE, 'fake_vision'), os.path.join(config_dir, 'custom_components', 'fake_vision'))
        entries.append({'created_at': stamp, 'modified_at': stamp, 'domain': 'fake_vision', 'entry_id': '01JTESTVISION000000000000000', 'title': 'Fake vision',
                        'data': {}, 'options': {}, 'discovery_keys': {}, 'subentries': [], 'disabled_by': None, 'source': 'user', 'unique_id': 'fake-vision',
                        'pref_disable_new_entities': False, 'pref_disable_polling': False, 'version': 1, 'minor_version': 1})
    if ipp_entry:
        # switched off ("disabled"), so that this test Home Assistant does not try to talk to the printer itself
        entry = {'created_at': stamp, 'modified_at': stamp, 'domain': 'ipp', 'entry_id': '01JTESTPRINTER00000000000000', 'title': 'Test printer [ABC123]',
                 'data': {'host': '127.0.0.1', 'port': PRINTER_PORT, 'base_path': '/ipp/print', 'ssl': False, 'verify_ssl': False, 'uuid': None},
                 'options': {}, 'discovery_keys': {}, 'subentries': [], 'disabled_by': 'user', 'source': 'user', 'unique_id': 'test-printer',
                 'pref_disable_new_entities': False, 'pref_disable_polling': False, 'version': 1, 'minor_version': 1}
        entries.append(entry)
    if entries:
        os.makedirs(os.path.join(config_dir, '.storage'))
        with open(os.path.join(config_dir, '.storage', 'core.config_entries'), 'w') as f:
            json.dump({'version': 1, 'minor_version': 5, 'key': 'core.config_entries', 'data': {'entries': entries}}, f)
    if seed:
        seed(config_dir)
    log = open(os.path.join(config_dir, 'run.log'), 'w')
    return subprocess.Popen([python, '-m', 'homeassistant', '-c', config_dir], stdout=log, stderr=subprocess.STDOUT)


async def wait_up(session, proc, seconds=240):
    end = time.time() + seconds
    while time.time() < end:
        if proc.poll() is not None:
            return False
        try:
            async with session.get(BASE + '/manifest.json', timeout=aiohttp.ClientTimeout(total=3)) as r:
                if r.status == 200:
                    return True
        except Exception:
            pass
        await asyncio.sleep(1)
    return False


async def run_ha(ai, work, printer=None, ipp_entry=False, yaml=True, fake_vision=False, seed=None):
    """Start a throw-away Home Assistant, make the three people, run work(session, tokens, config_dir, proc), stop it.
    work returns True to leave it running (--keep)."""
    config_dir = tempfile.mkdtemp(prefix='ha-bins-test-', dir=os.environ.get('BINS_TMP'))
    proc = start_ha(config_dir, sys.executable, ai, printer, ipp_entry, yaml, fake_vision, seed)
    before, keep = len(results), False
    try:
        async with aiohttp.ClientSession() as session:
            if not await wait_up(session, proc):
                print('Home Assistant did not start. Last lines of its log:')
                print(''.join(open(os.path.join(config_dir, 'run.log')).readlines()[-25:]))
                results.append(False)
                return
            tokens = await prepare(session)
            keep = bool(await work(session, tokens, config_dir, proc))
    except Exception as err:                                   # a crash in the test itself is a failure, not a pass
        check('this part of the test ran to the end', False, repr(err)[:300])
    finally:
        if not keep:
            proc.terminate()
            try:
                proc.wait(30)
            except subprocess.TimeoutExpired:
                proc.kill()
            if all(results[before:]):
                shutil.rmtree(config_dir, ignore_errors=True)
            else:
                print('settings folder kept for a look:', config_dir)


async def full_work(session, tokens, config_dir, proc, fake, printer):
    await api_checks(session, tokens, config_dir, fake, printer)
    log = open(os.path.join(config_dir, 'run.log')).read()
    bad = [line for line in log.splitlines() if 'storage_bins' in line and ('ERROR' in line or 'Traceback' in line or 'blocking call' in line)]
    check('Home Assistant logged no errors about the add-on', not bad, bad[:3])
    # (wanted warnings: Home Assistant refusing this test's own no-login and bad-name requests, and the add-on
    #  saying once that the stand-in AI did not answer, and that the stand-in printer did not take a page)
    notes = [line for line in log.splitlines() if 'storage_bins' in line and 'WARNING' in line and 'not been tested by Home Assistant' not in line
             and 'components.http.ban' not in line and 'components.http.security_filter' not in line and 'photo AI' not in line and 'label page' not in line]
    check('and no warnings about it, other than the usual "custom add-on" one', not notes, notes[:3])
    if '--api' not in sys.argv:
        with open(os.path.join(config_dir, 'tokens.json'), 'w') as f:
            json.dump({'base': BASE, 'client': CLIENT, 'tokens': tokens}, f)
        shots = os.environ.get('BINS_SHOTS', os.path.join(config_dir, 'shots'))
        admin = await WS(session, tokens['Alex']['access_token']).open()
        done = await change_settings(session, tokens['Alex']['access_token'], admin, sidebar_name='Our bins')
        for _ in range(40):
            r = await admin.call('storage_bins/list')
            if r.get('success') and r['result'].get('title') == 'Our bins':
                break
            await asyncio.sleep(0.25)
        check('the name in the sidebar can be changed while everything else stays as it was',
              done.get('type') == 'create_entry' and r.get('success') and r['result'].get('title') == 'Our bins' and r['result'].get('ai') is True
              and r['result'].get('printer'), (done.get('type'), r.get('result') and {k: r['result'].get(k) for k in ('title', 'ai', 'printer')}))
        await admin.ws.close()
        ui_start = len(printer['jobs'])
        # not subprocess.run: the stand-in AI lives in this program and has to keep answering while the page checks run
        ui = await asyncio.create_subprocess_exec('node', os.path.join(HERE, 'e2e_ui.mjs'), os.path.join(config_dir, 'tokens.json'), shots, 'http://127.0.0.1:%d' % AI_PORT, 'http://127.0.0.1:%d' % PRINTER_PORT, 'Our bins')
        check('the page checks all passed (see the lines above)', await ui.wait() == 0, ui.returncode)
        shot = os.path.join(shots, 'tablet-labels.png')
        want = {'homeassistant://navigate/storage-bins/1', 'homeassistant://navigate/storage-bins/12'}
        try:
            import zxingcpp
            from PIL import Image
            read = {r.text for r in zxingcpp.read_barcodes(Image.open(shot))}
            check('a QR reader reads both labels off the screenshot of the labels screen', want <= read, sorted(read))
        except ImportError:
            print('SKIP  reading the labels off the screenshot (needs: pip install zxing-cpp pillow)')
        # what the page sent to the (stand-in) printer: "Print" with twelve labels on plain paper (two pages), then
        # "Print" with five labels for sticker sheets (one page)
        ui_jobs = printer['jobs'][ui_start:]
        names = [j.get('job-name', '') for j in ui_jobs]
        check('the page sent the label pages to the printer, in order, in the name of the person who tapped Print',
              len(ui_jobs) == 4 and 'page 1 of 2' in names[0] and 'page 2 of 2' in names[1] and 'page 1 of 1' in names[2] and 'page 1 of 1' in names[3]
              and all(j.get('requesting-user-name') == 'Family' for j in ui_jobs), names)
        try:
            import io
            import zxingcpp
            from PIL import Image
            pages = []
            for n, j in enumerate(ui_jobs[:3], 1):
                with open(os.path.join(shots, 'printed-page-%d.jpg' % n), 'wb') as f:
                    f.write(j['document'])
                pages.append(Image.open(io.BytesIO(j['document'])).convert('L'))
            check('each page is a Letter-shaped picture at 200 dots per inch', len(pages) == 3 and all(im.size == (1700, 2200) for im in pages), [im.size for im in pages])
            link = 'homeassistant://navigate/storage-bins/%d'
            want = [sorted(link % n for n in [12] + list(range(20, 29))), sorted(link % n for n in (29, 30)), sorted(link % n for n in (12, 20, 21, 22, 30))]
            codes = [sorted(r.text for r in zxingcpp.read_barcodes(im)) for im in pages]
            check('a QR reader reads every label on those pages: ten, two and five', codes == want, codes)

            # the fourth page went to a printer that takes no JPEG: a PWG raster page, drawn finer (300 dots per inch)
            from test_core import read_pwg
            raster = ui_jobs[3] if len(ui_jobs) > 3 else {}
            try:
                head_, rows = read_pwg(raster.get('document') or b'')
                fine = Image.frombytes('L', (head_['width'], head_['height']), b''.join(rows))
                fine.save(os.path.join(shots, 'printed-page-4-raster.png'))
                got = (raster.get('document-format'), head_['dpi'], fine.size, sorted(r.text for r in zxingcpp.read_barcodes(fine)))
            except (AssertionError, IndexError, KeyError, struct.error, ValueError) as err:
                got = repr(err)
            check('the page for the printer without JPEG arrived as a PWG raster Letter page at 300 dots per inch, and a QR reader reads its five labels',
                  got == ('image/pwg-raster', (300, 300), (2550, 3300), want[2]), got if isinstance(got, str) else got[:3] + (len(got[3]),))
            # the A4 page the page checks drew (ten labels, numbers 40 to 49)
            try:
                a4 = Image.open(os.path.join(shots, 'a4-page.png')).convert('L')
                got = (a4.size, sorted(r.text for r in zxingcpp.read_barcodes(a4)))
            except OSError as err:
                got = (repr(err), [])
            check('a QR reader reads all ten labels on the A4 page', got == ((1654, 2339), sorted(link % n for n in range(40, 50))), (got[0], len(got[1])))

            def ink(im, x0, y0, x1, y1):                      # how many dots in that part of the page are not white
                return sum(1 for v in im.crop((x0, y0, x1, y1)).tobytes() if v < 190)

            # 2 x 4 inch sticker sheets, 10 on a Letter sheet (Avery 5163 / 8163), in dots at 200 per inch:
            # labels 800 x 400, the first one 31.25 from the left and 100 from the top, the second column 837.5 further right
            lines = {'top of row 1': (60, 97, 800, 104), 'bottom of row 5': (60, 2097, 800, 2104), 'left of column 1': (28, 150, 35, 450),
                     'right of column 1': (828, 150, 835, 450), 'left of column 2': (865, 150, 872, 450), 'right of column 2': (1665, 150, 1672, 450)}
            if len(pages) == 3:
                found = {name: ink(pages[0], *box) for name, box in lines.items()}
                check('on plain paper the cut lines are where the 2 x 4 inch sticker sheets have their cuts', all(v > 100 for v in found.values()), found)
                found = {name: ink(pages[2], *box) for name, box in lines.items() if 'row 5' not in name}
                check('the page for sticker sheets has no cut lines', all(v == 0 for v in found.values()), found)
                check('and nothing is printed in the outer 6 mm of a sticker (room for a sheet that sits a little off)',
                      ink(pages[2], 31, 100, 831, 147) + ink(pages[2], 31, 453, 831, 500) + ink(pages[2], 31, 100, 78, 500) + ink(pages[2], 784, 100, 831, 500) == 0
                      and ink(pages[2], 78, 147, 784, 453) > 5000, None)
        except ImportError:
            print('SKIP  reading the printed pages (needs: pip install zxing-cpp pillow)')
    # last, because it uses up the allowance: only so many pages in ten minutes
    # (as a page does when Print is tapped, the printer is asked first; the page checks left it as a printer without JPEG)
    asker = await WS(session, tokens['Family']['access_token']).open()
    await asker.call('storage_bins/print_info')
    await asker.ws.close()
    statuses = []
    for _ in range(40):
        async with session.post(BASE + '/api/storage_bins/print?page=1&pages=1', data=JPEG, headers={'Authorization': 'Bearer ' + tokens['Family']['access_token']}) as resp:
            statuses.append(resp.status)
        if statuses[-1] != 200:
            break
    check('after 30 pages in ten minutes, more pages are refused for a while', statuses[-1] == 429 and 1 <= len(statuses) <= 31, statuses[-3:])
    if '--keep' in sys.argv:
        print('\nTest Home Assistant left running at %s  (login alex / test-pass-1). Stop it with: kill %d' % (BASE, proc.pid))
        return True


OLD_PHOTOS = ('0123456789abcdef.jpg', '0123456789abcdef_t.jpg')


def damaged_list(config_dir):
    """Before the start: a saved list that is cut off in the middle, and a three-day-old photo that belonged to it."""
    os.makedirs(os.path.join(config_dir, '.storage'), exist_ok=True)
    with open(os.path.join(config_dir, '.storage', 'storage_bins'), 'w') as f:
        f.write('{"version": 1, "minor_version": 1, "key": "storage_bins", "data": {"version": 1, "bins": {"1": {"na')
    photos = os.path.join(config_dir, 'storage_bins_photos')
    os.makedirs(photos)
    old = time.time() - 3 * 24 * 3600
    for name in OLD_PHOTOS:
        with open(os.path.join(photos, name), 'wb') as f:
            f.write(JPEG)
        os.utime(os.path.join(photos, name), (old, old))


async def lost_list_checks(session, tokens, config_dir):
    """Home Assistant could not read the saved list: the add-on starts empty and must not clear out the photos."""
    storage = os.listdir(os.path.join(config_dir, '.storage'))
    check('Home Assistant set the damaged list file aside', any(n.startswith('storage_bins.corrupt') for n in storage), storage)
    fam = await WS(session, tokens['Family']['access_token']).open()
    r = await fam.call('storage_bins/list')
    check('the add-on still starts, with an empty list', r.get('success') and r['result']['bins'] == [], r)
    await fam.ws.close()
    left = sorted(os.listdir(os.path.join(config_dir, 'storage_bins_photos')))
    check('the photos of the lost list are still there, so the list can be put back', left == sorted(OLD_PHOTOS), left)


async def real_ai(url, model, photo):
    """One real photo through the add-on to a real Ollama."""
    async def work(session, tokens, config_dir, proc):
        head = {'Authorization': 'Bearer ' + tokens['Family']['access_token']}
        async with session.post(BASE + '/api/storage_bins/photo', data=open(photo, 'rb').read(), headers=head) as resp:
            pid = (await resp.json())['id']
        fam = await WS(session, tokens['Family']['access_token']).open()
        t0 = time.time()
        r = await fam.call('storage_bins/suggest', _wait=200, photo=pid)
        secs = time.time() - t0
        check('the real AI (%s) answered through the add-on in %.0f seconds' % (model, secs), bool(r.get('success')), r)
        if r.get('success'):
            print('      name: %s\n      saw:  %s' % (r['result']['name'], ', '.join(r['result']['items'])))
        await fam.ws.close()
    await run_ha((url, model, 180), work)


async def main():
    if '--real-ai' in sys.argv:
        i = sys.argv.index('--real-ai')
        await real_ai(*sys.argv[i + 1:i + 4])
    elif '--lost-list' in sys.argv:
        await run_ha(None, lambda session, tokens, config_dir, proc: lost_list_checks(session, tokens, config_dir), seed=damaged_list)
    else:
        fake, runner = await start_fake_ai()
        printer, printer_runner = await start_fake_printer()
        try:
            await run_ha(None, lambda session, tokens, config_dir, proc: off_checks(session, tokens), 'ha')
            await run_ha(('http://127.0.0.1:%d' % AI_PORT, 'test-vision', 5), lambda *a: full_work(*a, fake, printer), 'ha', True)
            await run_ha(None, lambda session, tokens, config_dir, proc: url_checks(session, tokens, printer),
                         ('ipp://127.0.0.1:%d/ipp/print' % PRINTER_PORT, 'Url printer'))
            await run_ha(None, lambda session, tokens, config_dir, proc: screen_checks(session, tokens, config_dir, printer), None, True, False, True)
            await run_ha(None, lambda session, tokens, config_dir, proc: lost_list_checks(session, tokens, config_dir), seed=damaged_list)
        finally:
            await runner.cleanup()
            await printer_runner.cleanup()
    print('\n%d passed, %d failed' % (sum(results), len(results) - sum(results)))
    return 0 if results and all(results) else 1


if __name__ == '__main__':
    sys.exit(asyncio.run(main()))
