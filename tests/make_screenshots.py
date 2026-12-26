"""Make the pictures for the readme: a throw-away Home Assistant with made-up bins, photographed in headless Firefox.

    <venv>/bin/python make_screenshots.py <output folder> [<photo folder>]
    <venv>/bin/python make_screenshots.py --keep [<photo folder>]     no pictures: leave it running to click around in
                                                                      (log in as family / test-pass-1; stop it with Ctrl+C)

<photo folder>: real photos to use, one .jpg per made-up bin, named like the bins below (lights.jpg, tools.jpg, cables.jpg,
camping.jpg, paint.jpg, winter.jpg). A bin without a photo there gets a simple drawn picture.
Nothing here touches a real Home Assistant.
"""
import asyncio
import io
import json
import math
import os
import sys

from PIL import Image, ImageDraw

import run_e2e as t

HERE = os.path.dirname(os.path.abspath(__file__))
BINS = [   # made-up, for the pictures only
    ('lights', 3, 'Christmas lights', 'Basement, back shelf', 'string lights (warm white)\nstring lights (colour)\noutdoor timer\nextension cord\ngutter clips'),
    ('tools', 7, 'Hand tools', 'Garage, shelf 2', 'hammer\nscrewdrivers\npliers\ntape measure\nduct tape\nutility knife'),
    ('cables', 12, 'Cables and chargers', 'Office closet', 'HDMI cables\nUSB-C chargers\npower strips\nEthernet cables\nold phone chargers'),
    ('camping', 15, 'Camping gear', 'Garage, top shelf', 'tent stakes\nheadlamps\ncamp stove\nfuel canisters\ntarp\nrope'),
    ('paint', 21, 'Paint supplies', 'Basement, under the stairs', "brushes\nrollers\npainter's tape\ndrop cloth\ntray liners"),
    ('winter', 24, 'Winter clothes', 'Hall closet, top', 'gloves\nscarves\nhats\nwool socks\nhand warmers'),
]
W, H = 1200, 900


def drawn(key):
    """A simple drawn stand-in for a photo of what is in the bin."""
    back = {'lights': (24, 60, 48), 'tools': (222, 226, 231), 'cables': (240, 236, 228), 'camping': (150, 200, 235),
            'paint': (236, 226, 210), 'winter': (214, 228, 240)}[key]
    img = Image.new('RGB', (W, H), back)
    d = ImageDraw.Draw(img)
    if key == 'lights':
        colours = [(255, 90, 80), (255, 200, 60), (90, 200, 255), (120, 230, 120), (255, 140, 220)]
        for row, base in enumerate((250, 470, 690)):
            points = [(x, base + 70 * math.sin(x / 150 + row)) for x in range(0, W + 1, 10)]
            d.line(points, fill=(15, 30, 25), width=10)
            for i, x in enumerate(range(70, W, 130)):
                y = base + 70 * math.sin(x / 150 + row)
                d.ellipse((x - 34, y + 6, x + 34, y + 96), fill=colours[(i + row) % len(colours)])
                d.rectangle((x - 14, y - 12, x + 14, y + 16), fill=(60, 60, 60))
    elif key == 'tools':
        d.rounded_rectangle((180, 320, 250, 800), 20, fill=(150, 100, 60))            # hammer
        d.rounded_rectangle((90, 200, 400, 330), 24, fill=(90, 95, 105))
        d.rounded_rectangle((520, 480, 620, 800), 40, fill=(200, 50, 45))             # screwdriver
        d.rectangle((558, 150, 582, 490), fill=(150, 155, 165))
        d.rounded_rectangle((760, 240, 830, 800), 30, fill=(130, 136, 148))           # wrench
        d.ellipse((715, 130, 875, 290), fill=(130, 136, 148)); d.rectangle((775, 110, 815, 210), fill=(222, 226, 231))
        d.rounded_rectangle((930, 560, 1130, 760), 40, fill=(245, 200, 40))           # tape measure
        d.ellipse((985, 615, 1075, 705), fill=(90, 95, 105))
    elif key == 'cables':
        for cx, cy, colour in ((320, 330, (30, 30, 30)), (820, 300, (240, 130, 40)), (600, 630, (120, 125, 135))):
            for r in range(90, 230, 34):
                d.ellipse((cx - r, cy - int(r * 0.75), cx + r, cy + int(r * 0.75)), outline=colour, width=16)
        d.rounded_rectangle((980, 640, 1120, 730), 14, fill=(250, 250, 250), outline=(120, 125, 135), width=6)
        d.rectangle((1120, 665, 1160, 680), fill=(150, 155, 165)); d.rectangle((1120, 692, 1160, 707), fill=(150, 155, 165))
    elif key == 'camping':
        d.rectangle((0, 620, W, H), fill=(95, 160, 90))
        d.ellipse((930, 90, 1090, 250), fill=(255, 215, 80))
        d.polygon([(250, 680), (600, 200), (950, 680)], fill=(240, 130, 50))
        d.polygon([(520, 680), (600, 380), (680, 680)], fill=(120, 60, 30))
        d.rounded_rectangle((1010, 560, 1080, 690), 14, fill=(60, 70, 80)); d.ellipse((1020, 585, 1070, 645), fill=(255, 235, 150))
    elif key == 'paint':
        for x, colour in ((150, (210, 60, 55)), (470, (60, 120, 200)), (790, (245, 200, 60))):
            d.rectangle((x, 380, x + 260, 760), fill=(170, 175, 185))
            d.ellipse((x, 720, x + 260, 800), fill=(170, 175, 185))
            d.ellipse((x, 340, x + 260, 420), fill=colour, outline=(120, 125, 135), width=8)
        d.rounded_rectangle((1080, 420, 1120, 760), 16, fill=(150, 100, 60)); d.rectangle((1060, 250, 1140, 430), fill=(60, 60, 60))
    else:
        for i in range(8):                                                             # scarf
            d.rectangle((120 + i * 70, 180, 190 + i * 70, 330), fill=(200, 50, 50) if i % 2 == 0 else (250, 250, 250))
        d.rectangle((120, 330, 260, 760), fill=(200, 50, 50))
        d.pieslice((470, 330, 830, 830), 180, 360, fill=(50, 100, 170))                # hat
        d.rounded_rectangle((455, 560, 845, 640), 30, fill=(250, 250, 250)); d.ellipse((605, 270, 695, 360), fill=(250, 250, 250))
        d.rounded_rectangle((920, 440, 1090, 760), 70, fill=(70, 150, 110)); d.ellipse((880, 520, 960, 640), fill=(70, 150, 110))
    out = io.BytesIO()
    img.save(out, 'JPEG', quality=85)
    return out.getvalue()


async def work(session, tokens, config_dir, proc, out_dir, photo_dir):
    tok = {n: v['access_token'] for n, v in tokens.items()}
    status, form = await t.flow_post(session, tok['Alex'], t.FLOW, {'handler': 'storage_bins'})
    status, done = await t.flow_post(session, tok['Alex'], t.FLOW + '/' + form['flow_id'], {'blocked_users': [], 'ai': 'off', 'printer': 'none', 'paper': 'letter'})
    assert done.get('type') == 'create_entry', done
    fam = await t.WS(session, tok['Family']).open()
    for key, number, name, place, contents in BINS:
        real = os.path.join(photo_dir, key + '.jpg') if photo_dir else ''
        data = open(real, 'rb').read() if real and os.path.isfile(real) else drawn(key)
        async with session.post(t.BASE + '/api/storage_bins/photo', data=data, headers={'Authorization': 'Bearer ' + tok['Family']}) as resp:
            photo = (await resp.json())['id']
        r = await fam.call('storage_bins/save', bin={'number': number, 'name': name, 'location': place, 'contents': contents, 'photos': [photo]})
        assert r.get('success'), r
    await fam.ws.close()
    if out_dir is None:                                 # --keep
        admin = await t.WS(session, tok['Alex']).open()
        state = (await admin.call('http/config')).get('result') or {}
        await admin.ws.close()
        print('network settings confirmed, no restart timer' if not state.get('revert_at') else 'restart timer still set: %s' % state.get('revert_at'), flush=True)
        print('running at %s/storage-bins - log in as family / test-pass-1' % t.BASE, flush=True)
        code = await asyncio.to_thread(proc.wait)       # until Home Assistant is stopped
        import time
        print('%s Home Assistant stopped (exit code %s). Its last lines:' % (time.strftime('%H:%M:%S'), code))
        print(''.join(open(os.path.join(config_dir, 'run.log')).readlines()[-15:]), flush=True)
        return False
    with open(os.path.join(config_dir, 'tokens.json'), 'w') as f:
        json.dump({'base': t.BASE, 'client': t.CLIENT, 'tokens': tokens}, f)
    shots = await asyncio.create_subprocess_exec('node', os.path.join(HERE, 'make_screenshots.mjs'), os.path.join(config_dir, 'tokens.json'), out_dir)
    assert await shots.wait() == 0, 'the screenshots were not made'


if __name__ == '__main__':
    if len(sys.argv) < 2:
        sys.exit(__doc__)
    photos = os.path.abspath(sys.argv[2]) if len(sys.argv) > 2 else None
    out = None if sys.argv[1] == '--keep' else os.path.abspath(sys.argv[1])
    if out:
        os.makedirs(out, exist_ok=True)
    asyncio.run(t.run_ha(None, lambda session, tokens, config_dir, proc: work(session, tokens, config_dir, proc, out, photos), None, False, False))
    if out:
        print('pictures in', out)
