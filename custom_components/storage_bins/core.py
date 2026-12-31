"""Bins: the rules for storage bins, with no Home Assistant in it (so it can be tested alone).

Data shape, as saved by Home Assistant:
    {"version": 1, "bins": {"12": {"number": 12, "name": ..., "location": ..., "contents": ...,
                                   "photos": ["<16 hex>.jpg", ...], "created": iso, "created_by": name,
                                   "updated": iso, "updated_by": name}}}
"""
import json
import os
import re
import struct
from urllib.parse import urlsplit
import zipfile
import zlib

PRODUCT = 'Bin There'               # what the add-on is called
EARLY_NAME = 'Home inventory'       # what its early version (settings in configuration.yaml) was called in the sidebar
SIDEBAR_NAME_MAX = 30
MAX_BINS = 500
MAX_NUMBER = 9999
MAX_PHOTOS_PER_BIN = 6
NAME_MAX = 60
LOCATION_MAX = 60
CONTENTS_MAX = 4000
ORPHAN_GRACE = 24 * 3600            # an uploaded photo that no bin uses is removed after a day
MAX_PHOTO_BYTES = 4 * 1024 * 1024
MAX_THUMB_BYTES = 300 * 1024        # a photo's small copy, for the list
# a backup: one zip file with the list of bins (bins.json), the same as a list for people (list.txt) and the photos
BACKUP_FORMAT = 'bin-there-backup'
BACKUP_VERSION = 1
BACKUP_LIST = 'bins.json'
BACKUP_TEXT = 'list.txt'
BACKUP_PHOTOS = 'photos/'
BACKUP_LIST_MAX = 8 * 1024 * 1024   # far more than the fullest list of bins needs
BACKUP_MAX_FILES = 2 + 2 * MAX_BINS * MAX_PHOTOS_PER_BIN
MAX_BACKUP_BYTES = 2 * 1024 ** 3    # the biggest backup file that is taken back
BAD_BACKUP = 'That file is not a backup of this add-on, or it is damaged. Nothing was changed.'
NEWER_BACKUP = 'That backup was made by a newer version of this add-on. Update the add-on first. Nothing was changed.'

# Optional: a picture-reading AI (Ollama) suggests a name and a list from a photo. It only suggests.
AI_MAX_ITEMS = 8
AI_ITEM_MAX = 40
AI_PROMPT = ("This is a photo of things kept in a box or bin at home. Answer with: name = what the things are, in 1 to 3 words, "
             "like 'Christmas lights' or 'Hand tools' (do not use the words bin, box, storage, collection or container); "
             "items = up to 6 different things you can clearly see inside, 1 to 3 words each. Leave out the container itself, "
             "the floor, walls, furniture and anything in the background. Do not guess things you cannot see.")
AI_SCHEMA = {'type': 'object', 'required': ['name', 'items'],
             'properties': {'name': {'type': 'string'}, 'items': {'type': 'array', 'items': {'type': 'string'}}}}
# Optional: "Print" on the labels screen sends the pages to the house printer (IPP), one JPEG page per job.
MAX_PRINT_PAGES = 30                # pages in PRINT_WINDOW seconds, everyone together
PRINT_WINDOW = 600
MAX_AI_ASKS = 60                    # questions to the photo AI in AI_WINDOW seconds, everyone together (an AI on the
AI_WINDOW = 600                     # internet costs money per question; sorting bins by hand stays far below this)
IPP_PRINT_JOB = 0x0002
IPP_VALIDATE_JOB = 0x0004           # the printer checks the settings and prints nothing
IPP_GET_PRINTER = 0x000B            # the printer says what it can take
_CONTAINER_WORDS = {'bin', 'box', 'storage bin', 'storage box', 'container', 'plastic bin', 'plastic box', 'cardboard box'}

_PHOTO_RE = re.compile(r'^[0-9a-f]{16}\.(jpg|png|webp)$')
_FILE_RE = re.compile(r'^([0-9a-f]{16})(_t)?\.(jpg|png|webp)$')
_CONTROL = re.compile(r'[\x00-\x08\x0b-\x1f\x7f]')


class BinError(Exception):
    """A request that breaks a rule. `code` is for the page, the message is for people."""

    def __init__(self, code, message):
        super().__init__(message)
        self.code = code


def new_data():
    return {'version': 1, 'bins': {}}


def clean_text(value, max_len, multiline=False):
    if not isinstance(value, str):
        return ''
    if not multiline:
        return ' '.join(_CONTROL.sub(' ', value).split())[:max_len].strip()
    lines = [_CONTROL.sub('', line).rstrip() for line in value.replace('\r\n', '\n').replace('\r', '\n').split('\n')]
    text = re.sub(r'\n{3,}', '\n\n', '\n'.join(lines)).strip()
    return text[:max_len].strip()


def valid_photo_id(pid):
    return isinstance(pid, str) and bool(_PHOTO_RE.match(pid))


def thumb_name(pid):
    return pid[:16] + '_t.jpg'


def sniff_image(data):
    """-> 'jpg', 'png' or 'webp' from the first bytes, else None."""
    if data[:3] == b'\xff\xd8\xff':
        return 'jpg'
    if data[:8] == b'\x89PNG\r\n\x1a\n':
        return 'png'
    if data[:4] == b'RIFF' and data[8:12] == b'WEBP':
        return 'webp'
    return None


def blocked_set(names):
    return {n.strip().lower() for n in (names or []) if isinstance(n, str) and n.strip()}


def user_allowed(name, blocked):
    return bool(name) and name.strip().lower() not in blocked


def next_number(data):
    return max((b['number'] for b in data['bins'].values()), default=0) + 1


def _check_number(n):
    if isinstance(n, bool) or not isinstance(n, int) or not 1 <= n <= MAX_NUMBER:
        raise BinError('bad_number', 'The bin number must be a whole number from 1 to %d.' % MAX_NUMBER)
    return n


def _check_photos(photos, known):
    if photos is None:
        return []
    if not isinstance(photos, list):
        raise BinError('bad_photo', 'That photo list is not valid.')
    out = []
    for pid in photos:
        if not valid_photo_id(pid) or pid not in known:
            raise BinError('bad_photo', 'One of the photos was not found. Add it again.')
        if pid not in out:
            out.append(pid)
    if len(out) > MAX_PHOTOS_PER_BIN:
        raise BinError('too_many_photos', 'A bin can have up to %d photos.' % MAX_PHOTOS_PER_BIN)
    return out


def save_bin(data, payload, user_name, now, known_photos):
    """Add a bin, or change one when payload has original_number. Returns the saved bin."""
    bins = data['bins']
    original = payload.get('original_number')
    old = None
    if original is not None:
        old = bins.get(str(_check_number(original)))
        if old is None:
            raise BinError('not_found', 'That bin is no longer there.')
    number = payload.get('number')
    number = _check_number(number) if number is not None else (old['number'] if old else next_number(data))
    if number > MAX_NUMBER:
        raise BinError('bad_number', 'The bin number must be a whole number from 1 to %d.' % MAX_NUMBER)
    if str(number) in bins and (old is None or old['number'] != number):
        raise BinError('number_taken', 'Bin %d already exists. Pick another number.' % number)
    if old is None and len(bins) >= MAX_BINS:
        raise BinError('too_many_bins', 'The list is full (%d bins).' % MAX_BINS)
    name = clean_text(payload.get('name'), NAME_MAX)
    location = clean_text(payload.get('location'), LOCATION_MAX)
    contents = clean_text(payload.get('contents'), CONTENTS_MAX, multiline=True)
    photos = _check_photos(payload.get('photos'), known_photos)
    if not (name or contents or photos):
        raise BinError('empty', 'Give the bin a name, a list of what is inside, or a photo.')
    saved = {'number': number, 'name': name, 'location': location, 'contents': contents, 'photos': photos,
             'created': old['created'] if old else now, 'created_by': old['created_by'] if old else user_name,
             'updated': now, 'updated_by': user_name}
    if old is not None:
        del bins[str(old['number'])]
    bins[str(number)] = saved
    return saved


def delete_bin(data, number):
    removed = data['bins'].pop(str(_check_number(number)), None)
    if removed is None:
        raise BinError('not_found', 'That bin is no longer there.')
    return removed


def list_bins(data):
    return sorted(data['bins'].values(), key=lambda b: b['number'])


def locations(data):
    """Places already used, most used first, one spelling each."""
    seen = {}
    for b in list_bins(data):
        loc = b.get('location') or ''
        if loc:
            entry = seen.setdefault(loc.lower(), [loc, 0])
            entry[1] += 1
    return [name for name, _ in sorted(seen.values(), key=lambda e: (-e[1], e[0].lower()))]


def orphan_photos(data, files, now, list_loaded=True):
    """files: {file name: time last changed}. -> names of photo files no bin uses and that are older than a day.
    list_loaded False = no saved list was read at start (a new install, or Home Assistant set a damaged list file
    aside): nothing is removed then, so the photos are still there when the list is put back."""
    if not list_loaded:
        return []
    used = {pid[:16] for b in data['bins'].values() for pid in b.get('photos', [])}
    out = []
    for name, mtime in files.items():
        m = _FILE_RE.match(name)
        if m and m.group(1) not in used and now - mtime > ORPHAN_GRACE:
            out.append(name)
    return out


def list_text(data, title, made):
    """Every bin as a plain list that people can read and print."""
    bins = list_bins(data)
    lines = [title, '%s, saved on %s' % ('1 bin' if len(bins) == 1 else '%d bins' % len(bins), made[:10]), '']
    for b in bins:
        lines.append('Bin %d: %s' % (b['number'], b['name']) if b['name'] else 'Bin %d' % b['number'])
        if b['location']:
            lines.append('Where: ' + b['location'])
        lines.extend('- ' + line.strip() for line in b['contents'].split('\n') if line.strip())
        lines.append('')
    return '\n'.join(lines)


def write_backup(path, data, photo_dir, made, title):
    """Write every bin and photo into one zip file at `path`. -> {'bins': how many, 'photos': how many}
    A photo whose file is gone from the photo folder is left out of the file, and off its bin in the file."""
    bins, written = [], set()
    with zipfile.ZipFile(path, 'w', zipfile.ZIP_STORED) as z:          # pictures are squeezed already
        for b in list_bins(data):
            kept = []
            for pid in b.get('photos', []):
                if not valid_photo_id(pid):
                    continue
                if pid not in written:
                    try:
                        z.write(os.path.join(photo_dir, pid), BACKUP_PHOTOS + pid)
                    except OSError:
                        continue
                    written.add(pid)
                    try:
                        z.write(os.path.join(photo_dir, thumb_name(pid)), BACKUP_PHOTOS + thumb_name(pid))
                    except OSError:
                        pass                                           # the small copy is made again when it is missing
                kept.append(pid)
            bins.append({**b, 'photos': kept})
        document = {'format': BACKUP_FORMAT, 'version': BACKUP_VERSION, 'made': made, 'title': title, 'bins': bins}
        z.writestr(BACKUP_LIST, json.dumps(document, indent=1, ensure_ascii=False), zipfile.ZIP_DEFLATED)
        z.writestr(BACKUP_TEXT, list_text({'bins': {str(b['number']): b for b in bins}}, title, made), zipfile.ZIP_DEFLATED)
    return {'bins': len(bins), 'photos': len(written)}


_ZIP_TROUBLE = (zipfile.BadZipFile, zlib.error, KeyError, ValueError, RuntimeError, NotImplementedError, EOFError, RecursionError)


def check_backup(path):
    """Look at a backup file and change nothing. -> {'bins': the bins as they would be saved, 'files': the file names
    to copy from the backup into the photo folder (each one looked at: a picture, not too big), 'photos': how many
    photos that is, 'missing_photos': photos a bin names that are not usable in the file (left off the bin),
    'skipped_bins': bins left with nothing in them, 'made': when the backup was made}.
    Raises BinError when the file is not a backup that can be put back. Only names this add-on gives its own photo
    files are ever used, so nothing in the file can point outside the photo folder."""
    try:
        with zipfile.ZipFile(path) as z:
            infos = z.infolist()
            if len(infos) > BACKUP_MAX_FILES:
                raise BinError('bad_backup', BAD_BACKUP)
            by_name = {i.filename: i for i in infos}
            info = by_name.get(BACKUP_LIST)
            if info is None or info.file_size > BACKUP_LIST_MAX:
                raise BinError('bad_backup', BAD_BACKUP)
            document = json.loads(z.read(info))

            def usable(name, kinds, most):
                i = by_name.get(BACKUP_PHOTOS + name)
                if i is None or i.is_dir() or i.flag_bits & 0x1 or i.file_size > most:
                    return False
                with z.open(i) as f:
                    return sniff_image(f.read(12)) in kinds

            return _backup_plan(document, usable)
    except OSError as err:
        if isinstance(err, FileNotFoundError):
            raise
        raise BinError('bad_backup', BAD_BACKUP) from err
    except _ZIP_TROUBLE as err:
        raise BinError('bad_backup', BAD_BACKUP) from err


def _backup_plan(document, usable):
    if not isinstance(document, dict) or document.get('format') != BACKUP_FORMAT:
        raise BinError('bad_backup', BAD_BACKUP)
    version, raw_bins = document.get('version'), document.get('bins')
    if isinstance(version, bool) or not isinstance(version, int) or version < 1:
        raise BinError('bad_backup', BAD_BACKUP)
    if version > BACKUP_VERSION:
        raise BinError('newer_backup', NEWER_BACKUP)
    if not isinstance(raw_bins, list) or len(raw_bins) > MAX_BINS:
        raise BinError('bad_backup', BAD_BACKUP)
    bins, files, numbers, missing, skipped = {}, [], set(), 0, 0
    for raw in raw_bins:
        if not isinstance(raw, dict):
            raise BinError('bad_backup', BAD_BACKUP)
        try:
            number = _check_number(raw.get('number'))
        except BinError:
            raise BinError('bad_backup', BAD_BACKUP) from None
        if number in numbers:
            raise BinError('bad_backup', BAD_BACKUP)
        numbers.add(number)
        kept = []
        for pid in (raw.get('photos') if isinstance(raw.get('photos'), list) else []):
            if pid in kept:
                continue
            if len(kept) >= MAX_PHOTOS_PER_BIN:
                break
            if valid_photo_id(pid) and usable(pid, (pid.rsplit('.', 1)[1],), MAX_PHOTO_BYTES):
                kept.append(pid)
            else:
                missing += 1
        name = clean_text(raw.get('name'), NAME_MAX)
        contents = clean_text(raw.get('contents'), CONTENTS_MAX, multiline=True)
        if not (name or contents or kept):
            skipped += 1
            continue
        for pid in kept:
            if pid not in files:
                files.append(pid)
                if usable(thumb_name(pid), ('jpg',), MAX_THUMB_BYTES):
                    files.append(thumb_name(pid))
        bins[str(number)] = {
            'number': number, 'name': name, 'location': clean_text(raw.get('location'), LOCATION_MAX), 'contents': contents, 'photos': kept,
            'created': clean_text(raw.get('created'), 40), 'created_by': clean_text(raw.get('created_by'), NAME_MAX),
            'updated': clean_text(raw.get('updated'), 40), 'updated_by': clean_text(raw.get('updated_by'), NAME_MAX)}
    return {'bins': bins, 'files': files, 'photos': sum(1 for f in files if valid_photo_id(f)), 'missing_photos': missing,
            'skipped_bins': skipped, 'made': clean_text(document.get('made'), 40)}


def unpack_photos(path, files, photo_dir):
    """Copy the pictures check_backup named out of the backup file into the photo folder. -> how many files."""
    done = 0
    try:
        with zipfile.ZipFile(path) as z:
            for name in files:
                m = _FILE_RE.match(name) if isinstance(name, str) else None
                if not m:
                    raise BinError('bad_backup', BAD_BACKUP)
                most = MAX_THUMB_BYTES if m.group(2) else MAX_PHOTO_BYTES
                with z.open(z.getinfo(BACKUP_PHOTOS + name)) as src:
                    picture = src.read(most + 1)
                if len(picture) > most:
                    raise BinError('bad_backup', BAD_BACKUP)
                with open(os.path.join(photo_dir, name), 'wb') as out:
                    out.write(picture)
                done += 1
    except _ZIP_TROUBLE as err:
        raise BinError('bad_backup', BAD_BACKUP) from err
    return done


def ai_request(model, image_b64):
    """The question for Ollama's /api/chat: one photo, answer as {"name": ..., "items": [...]}."""
    return {'model': model, 'stream': False, 'format': AI_SCHEMA, 'options': {'temperature': 0.2, 'num_predict': 220},
            'messages': [{'role': 'user', 'content': AI_PROMPT, 'images': [image_b64]}]}


def clean_suggestion(reply):
    """The model's answer (text, or already sorted into name and items) -> {'name': str, 'items': [str]}, tidied
    and cut to size. Nothing useful -> BinError."""
    bad = BinError('ai_bad_reply', 'The photo could not be read this time.')
    if isinstance(reply, dict):
        answer = reply
    elif isinstance(reply, str):
        start, end = reply.find('{'), reply.rfind('}')
        if start < 0 or end <= start:
            raise bad
        try:
            answer = json.loads(reply[start:end + 1])
        except ValueError:
            raise bad from None
        if not isinstance(answer, dict):
            raise bad
    else:
        raise bad
    edge = ' "\'.\u201c\u201d\u2018\u2019'
    name = clean_text(answer.get('name'), 4 * NAME_MAX).strip(edge)
    name = clean_text(name[:1].upper() + name[1:], NAME_MAX)
    items, seen = [], set()
    listed = answer.get('items')
    for item in listed if isinstance(listed, list) else []:
        text = clean_text(clean_text(item, 4 * AI_ITEM_MAX).strip(edge), AI_ITEM_MAX)
        key = text.lower()
        if not text or key in seen or key in _CONTAINER_WORDS:
            continue
        seen.add(key)
        items.append(text)
        if len(items) >= AI_MAX_ITEMS:
            break
    if not name and not items:
        raise bad
    return {'name': name, 'items': items}


def apply_auto_name(data, photo_id, name, now):
    """A name from the photo that arrived after the bin was saved: it goes on the bin that has this photo,
    only if that bin still has no name. The bin then counts as changed at `now` (open screens go by that),
    by the same person as before. -> the bin, or None when nothing changed."""
    name = clean_text(name, NAME_MAX)
    if not name:
        return None
    for b in data['bins'].values():
        if photo_id in b.get('photos', []) and not b.get('name'):
            b['name'] = name
            b['updated'] = now
            return b
    return None


def printer_address(host, port=631, base_path='/ipp/print', tls=False):
    """-> {'post': the web address the job is sent to, 'uri': the printer's own name for itself in the job}."""
    path = '/' + str(base_path or '/ipp/print').lstrip('/')
    port = int(port or 631)
    return {'post': '%s://%s:%d%s' % ('https' if tls else 'http', host, port, path),
            'uri': '%s://%s%s%s' % ('ipps' if tls else 'ipp', host, '' if port == 631 else ':%d' % port, path)}


def printer_address_from_url(url):
    """The same from a link in the settings: ipp://, ipps://, http:// or https://."""
    bad = BinError('bad_printer', 'The printer address in the settings is not valid.')
    try:
        parts = urlsplit(url if isinstance(url, str) else '')
        host, port = parts.hostname, parts.port
    except ValueError:
        raise bad from None
    # no user name or password in the address: the address is written to the log when the printer does not answer
    if parts.scheme not in ('ipp', 'ipps', 'http', 'https') or not host or parts.username is not None or parts.password is not None:
        raise bad
    return printer_address(host, port or 631, parts.path or '/ipp/print', parts.scheme in ('ipps', 'https'))


def _ipp_attr(tag, name, value):
    name = name.encode()
    return bytes([tag]) + struct.pack('>H', len(name)) + name + struct.pack('>H', len(value)) + value


def ipp_job_request(operation, printer_uri, user, job_name, document=b'', fmt='image/jpeg', paper='letter'):
    """One IPP request for a label page: one side, black ink only, on Letter or A4 paper. A picture or PDF is fitted
    to the page; a raster page already is the size of the paper.
    operation: IPP_PRINT_JOB (document = the page) or IPP_VALIDATE_JOB (no document, nothing is printed)."""
    def text(value, limit):
        return clean_text(value, limit).encode()[:255]

    return b''.join((
        struct.pack('>BBHI', 2, 0, operation, 1),
        b'\x01',                                                          # about the request
        _ipp_attr(0x47, 'attributes-charset', b'utf-8'),
        _ipp_attr(0x48, 'attributes-natural-language', b'en'),
        _ipp_attr(0x45, 'printer-uri', printer_uri.encode()),
        _ipp_attr(0x42, 'requesting-user-name', text(user, 60) or b'Home Assistant'),
        _ipp_attr(0x42, 'job-name', text(job_name, 120) or b'Labels'),
        _ipp_attr(0x49, 'document-format', fmt.encode()),
        b'\x02',                                                          # how to print it
        _ipp_attr(0x21, 'copies', struct.pack('>i', 1)),
        _ipp_attr(0x44, 'media', PAPERS[paper]['media'].encode()),
        _ipp_attr(0x44, 'sides', b'one-sided'),
        _ipp_attr(0x44, 'print-color-mode', b'monochrome'),
        b'' if fmt == FORMAT_PWG else _ipp_attr(0x44, 'print-scaling', b'fit'),
        b'\x03',
        document,
    ))


def ipp_printer_request(printer_uri):
    """The question "what can you take?" (file types, raster resolutions and kinds, paper sizes). Prints nothing."""
    return b''.join((
        struct.pack('>BBHI', 2, 0, IPP_GET_PRINTER, 1),
        b'\x01',
        _ipp_attr(0x47, 'attributes-charset', b'utf-8'),
        _ipp_attr(0x48, 'attributes-natural-language', b'en'),
        _ipp_attr(0x45, 'printer-uri', printer_uri.encode()),
        *(_ipp_attr(0x44, '' if i else 'requested-attributes', name.encode()) for i, name in enumerate(PRINTER_ASKS)),
        b'\x03',
    ))


def _ipp_values(data):
    """A printer's answer -> (status code, [(name, value tag, value bytes), ...]); a value that belongs to the name
    before it carries that name."""
    bad = BinError('printer_bad_reply', 'The printer gave an answer that makes no sense.')
    if not isinstance(data, (bytes, bytearray)) or len(data) < 9 or data[0] not in (1, 2):
        raise bad
    status, i, last, out = struct.unpack('>H', data[2:4])[0], 8, None, []
    try:
        while True:
            tag = data[i]
            i += 1
            if tag == 0x03:
                break
            if tag < 0x10:                                                # a new group of attributes
                continue
            n = struct.unpack('>H', data[i:i + 2])[0]
            name = bytes(data[i + 2:i + 2 + n]).decode('utf-8', 'replace')
            i += 2 + n
            n = struct.unpack('>H', data[i:i + 2])[0]
            value = bytes(data[i + 2:i + 2 + n])
            if len(value) != n:
                raise bad
            i += 2 + n
            last = name or last
            out.append((last, tag, value))
    except (IndexError, struct.error):
        raise bad from None
    return status, out


def ipp_result(data):
    """The printer's answer -> {'ok': it took the job, 'status': its status code, 'job_id': number or None}."""
    status, values = _ipp_values(data)
    job_id = None
    for name, tag, value in values:
        if name == 'job-id' and tag == 0x21 and len(value) == 4:
            job_id = struct.unpack('>i', value)[0]
    return {'ok': status < 0x0100, 'status': status, 'job_id': job_id}


def ipp_attributes(data):
    """The printer's answer to ipp_printer_request -> (status code, {name: [values]}). Words stay words, numbers
    become numbers, and a resolution becomes its dots per inch (only when it is the same across and down)."""
    status, values = _ipp_values(data)
    out = {}
    for name, tag, value in values:
        if name is None:
            continue
        if tag in (0x21, 0x23) and len(value) == 4:
            item = struct.unpack('>i', value)[0]
        elif tag == 0x32 and len(value) == 9:
            across, down, unit = struct.unpack('>iib', value)
            if across != down or unit not in (3, 4):
                continue
            item = across if unit == 3 else int(across * 2.54 + 0.5)       # 4 = dots per centimetre
        elif tag == 0x22 and len(value) == 1:
            item = bool(value[0])
        else:
            item = value.decode('utf-8', 'replace')
        out.setdefault(name, []).append(item)
    return status, out


def _take_slot(times, now, most, window):
    times[:] = [t for t in times if now - t < window]
    if len(times) >= most:
        return False
    times.append(now)
    return True


def take_print_slot(times, now):
    """times: when pages were sent lately (changed here). -> True, and `now` is noted, if one more page may go."""
    return _take_slot(times, now, MAX_PRINT_PAGES, PRINT_WINDOW)


def take_ai_slot(times, now):
    """The same for questions to the photo AI."""
    return _take_slot(times, now, MAX_AI_ASKS, AI_WINDOW)


# ---- paper, and the kind of file each printer gets ----

PAPERS = {
    'letter': {'media': 'na_letter_8.5x11in', 'mm': (215.9, 279.4), 'points': (612, 792), 'pdf_box': '612 792', 'name': 'Letter'},
    'a4': {'media': 'iso_a4_210x297mm', 'mm': (210.0, 297.0), 'points': (595, 842), 'pdf_box': '595.28 841.89', 'name': 'A4'},
}
# the countries where Letter is the usual paper (Unicode CLDR, paperSize "US-Letter"); everywhere else it is A4
LETTER_COUNTRIES = frozenset('BZ CA CL CO CR GT MX NI PA PH PR SV US VE'.split())
FORMAT_JPEG, FORMAT_PWG, FORMAT_PDF = 'image/jpeg', 'image/pwg-raster', 'application/pdf'
PRINTER_ASKS = ('document-format-supported', 'pwg-raster-document-resolution-supported', 'pwg-raster-document-type-supported', 'media-supported')
DRAW_DPI = 200                      # a JPEG page (also the one inside a PDF) is drawn at this many dots per inch
RASTER_DRAW_MAX = 360               # a raster page is drawn at no more than this; finer printers get each dot enlarged


def default_paper(country):
    return 'letter' if isinstance(country, str) and country.upper() in LETTER_COUNTRIES else 'a4'


def paper_of(options, country):
    """The paper in the settings, or the usual one of the country Home Assistant is set to."""
    paper = options.get('paper') if isinstance(options, dict) else None
    return paper if paper in PAPERS else default_paper(country)


def page_dots(paper, dpi):
    """(across, down): the whole page in dots. The page draws its picture in exactly this size."""
    return tuple(int(mm / 25.4 * dpi + 0.5) for mm in PAPERS[paper]['mm'])


def print_plan(attrs, paper):
    """What the printer says it takes (ipp_attributes) -> how a label page goes to it:
    {'format': the file type for the printer, 'picture': 'jpg' or 'png' (what the page sends to Home Assistant),
     'dpi': the dots per inch the page draws at, 'scale': how much each dot is enlarged for the printer,
     'colors': 1 grey or 3 colour values per dot, 'out_dpi': the dots per inch the printer gets}.
    JPEG first (most home printers take it), then PWG raster (every "driverless" printer), then a PDF around the JPEG."""
    listed = [m for m in attrs.get('media-supported') or [] if isinstance(m, str)]
    if listed and PAPERS[paper]['media'] not in listed:
        raise BinError('printer_no_paper', 'The printer does not list %s paper. Pick the other paper size in the settings of this add-on, '
                                           'or print from this device.' % PAPERS[paper]['name'])
    formats = {f.lower() for f in attrs.get('document-format-supported') or [] if isinstance(f, str)}
    jpeg = {'format': FORMAT_JPEG, 'picture': 'jpg', 'dpi': DRAW_DPI, 'scale': 1, 'colors': 3, 'out_dpi': DRAW_DPI}
    if not formats or FORMAT_JPEG in formats:
        return jpeg
    if FORMAT_PWG in formats:
        kinds = [k for k in attrs.get('pwg-raster-document-type-supported') or [] if isinstance(k, str)]
        colors = 1 if not kinds or 'sgray_8' in kinds else 3 if 'srgb_8' in kinds else 0
        fine = sorted(r for r in attrs.get('pwg-raster-document-resolution-supported') or [] if isinstance(r, int) and r >= 100)
        if colors and fine:
            out = next((r for r in fine if r >= DRAW_DPI), fine[-1])
            scale = next(k for k in range(1, out + 1) if out % k == 0 and out // k <= RASTER_DRAW_MAX)
            return {'format': FORMAT_PWG, 'picture': 'png', 'dpi': out // scale, 'scale': scale, 'colors': colors, 'out_dpi': out}
    if FORMAT_PDF in formats:
        return {**jpeg, 'format': FORMAT_PDF}
    raise BinError('printer_no_format', 'This printer cannot take label pages from Home Assistant. Print from this device.')


def picture_info(data):
    """-> {'kind': 'jpg', 'width', 'height', 'colors'} or {'kind': 'png', 'width', 'height'} from a picture's own
    header, or None when it is neither or its header cannot be read."""
    if not isinstance(data, (bytes, bytearray)):
        return None
    kind = sniff_image(data)
    if kind == 'png':
        if len(data) < 24 or bytes(data[12:16]) != b'IHDR':
            return None
        width, height = struct.unpack('>II', data[16:24])
        return {'kind': 'png', 'width': width, 'height': height} if width and height else None
    if kind != 'jpg':
        return None
    i = 2
    while i + 4 <= len(data):
        if data[i] != 0xFF:
            return None
        marker = data[i + 1]
        if marker == 0xFF:                                                # padding
            i += 1
            continue
        if marker in (0x01, 0xD8) or 0xD0 <= marker <= 0xD7:              # parts without a length
            i += 2
            continue
        if marker in (0xD9, 0xDA):                                        # the picture data starts before any size was given
            return None
        n = struct.unpack('>H', data[i + 2:i + 4])[0]
        if 0xC0 <= marker <= 0xCF and marker not in (0xC4, 0xC8, 0xCC):   # the part with the size
            if n < 8 or i + 10 > len(data):
                return None
            height, width = struct.unpack('>HH', data[i + 5:i + 9])
            colors = data[i + 9]
            return {'kind': 'jpg', 'width': width, 'height': height, 'colors': colors} if width and height and colors in (1, 3) else None
        if n < 2:
            return None
        i += 2 + n
    return None


def jpeg_pdf(jpeg, width, height, colors, paper):
    """A one-page PDF of the paper's size with the JPEG picture (width x height dots, 1 grey or 3 colour values)
    filling the page. The JPEG goes in as it is."""
    box = PAPERS[paper]['pdf_box']
    draw = ('q %s 0 0 %s 0 0 cm /Im0 Do Q' % tuple(box.split())).encode()
    objects = [
        b'<< /Type /Catalog /Pages 2 0 R >>',
        b'<< /Type /Pages /Kids [3 0 R] /Count 1 >>',
        ('<< /Type /Page /Parent 2 0 R /MediaBox [0 0 %s] /Resources << /XObject << /Im0 5 0 R >> >> /Contents 4 0 R >>' % box).encode(),
        b'<< /Length %d >>\nstream\n' % len(draw) + draw + b'\nendstream',
        ('<< /Type /XObject /Subtype /Image /Width %d /Height %d /ColorSpace %s /BitsPerComponent 8 /Filter /DCTDecode /Length %d >>\nstream\n'
         % (width, height, '/DeviceGray' if colors == 1 else '/DeviceRGB', len(jpeg))).encode() + bytes(jpeg) + b'\nendstream',
    ]
    out, offsets = bytearray(b'%PDF-1.4\n%\xe2\xe3\xcf\xd3\n'), []
    for n, body in enumerate(objects, 1):
        offsets.append(len(out))
        out += b'%d 0 obj\n' % n + body + b'\nendobj\n'
    start = len(out)
    out += b'xref\n0 %d\n0000000000 65535 f \n' % (len(objects) + 1)
    out += b''.join(b'%010d 00000 n \n' % offset for offset in offsets)
    out += b'trailer\n<< /Size %d /Root 1 0 R >>\nstartxref\n%d\n%%%%EOF\n' % (len(objects) + 1, start)
    return bytes(out)


_RUN = re.compile(rb'(.)\1*', re.S)


def _pwg_line(row, scale, colors):
    """One line of grey dots as PWG raster runs: each dot `scale` wide and `colors` values long.
    A run byte n below 128 = the dot that follows, n + 1 times; above 128 = 257 - n different dots follow."""
    out, single = bytearray(), bytearray()

    def flush():
        for i in range(0, len(single), 128):
            part = single[i:i + 128]
            out.append(0 if len(part) == 1 else 257 - len(part))
            out.extend(part if colors == 1 else b''.join(bytes([v]) * colors for v in part))
        single.clear()

    for run in _RUN.finditer(row):
        n = (run.end() - run.start()) * scale
        if n == 1:
            single.append(row[run.start()])
            continue
        flush()
        dot = bytes([row[run.start()]]) * colors
        while n > 0:
            step = min(n, 128)
            out.append(step - 1)
            out.extend(dot)
            n -= step
    flush()
    return bytes(out)


def pwg_raster(gray, width, height, dpi, paper, scale=1, colors=1):
    """One page as a PWG raster file (the kind every "driverless" printer takes; PWG 5102.4).
    gray: width x height grey dots, one byte each, top line first. The printer gets them `scale` times as wide and
    as high, at `dpi` dots per inch, as grey (colors=1) or as colour dots that are grey (colors=3)."""
    if (not isinstance(gray, (bytes, bytearray)) or width < 1 or height < 1 or len(gray) != width * height
            or scale < 1 or colors not in (1, 3) or paper not in PAPERS):
        raise BinError('bad_page', 'That page is not the right size.')
    across, down = width * scale, height * scale
    head = bytearray(1796)

    def words(at, text):
        head[at:at + len(text)] = text.encode()

    def numbers(at, *values):
        head[at:at + 4 * len(values)] = struct.pack('>%dI' % len(values), *values)

    words(0, 'PwgRaster')
    numbers(276, dpi, dpi)                                               # dots per inch, across and down
    numbers(340, 1)                                                      # one copy
    numbers(352, *PAPERS[paper]['points'])                               # the paper, in 1/72 inch
    numbers(372, across, down)
    numbers(384, 8, 8 * colors, across * colors, 0, 18 if colors == 1 else 19)   # bits, bytes in a line, dot by dot, sGray or sRGB
    numbers(420, colors)
    numbers(452, 1, 1, 1, 0, 0, across, down, 0xFFFFFF)                  # one page, not mirrored, the whole page is picture, white paper
    words(1732, PAPERS[paper]['media'])
    out = [b'RaS2', bytes(head)]
    gray = bytes(gray)

    def lines(row, times):                                               # the same line `times` times (256 at most per go)
        line = _pwg_line(row, scale, colors)
        while times > 0:
            step = min(times, 256)
            out.append(bytes([step - 1]) + line)
            times -= step

    before, same = None, 0
    for y in range(height):
        row = gray[y * width:(y + 1) * width]
        if row == before:
            same += 1
            continue
        if before is not None:
            lines(before, same * scale)
        before, same = row, 1
    lines(before, same * scale)
    return b''.join(out)


# ---- settings (made on Home Assistant's settings screens; older versions read them from configuration.yaml) ----

AI_OFF, AI_OLLAMA, AI_TASK = 'off', 'ollama', 'ai_task'      # ai_task = an AI that is set up in Home Assistant itself
PRINTER_NONE, PRINTER_CUSTOM, PRINTER_ENTRY = 'none', 'custom', 'entry:'     # 'entry:<id>' = a printer Home Assistant knows
AI_TIMEOUT_DEFAULT, AI_TIMEOUT_MIN, AI_TIMEOUT_MAX = 90, 3, 600
PRINTER_NAME_MAX = 60


def default_options():
    return {'blocked_users': [], 'ai': AI_OFF, 'printer': PRINTER_NONE}


def clean_options(raw):
    """What a settings screen (or an older settings file) hands over, as the settings that are kept.
    A part that is switched off keeps none of its settings; a part that is switched on but not filled in counts as off."""
    raw = raw if isinstance(raw, dict) else {}
    out = default_options()
    seen = set()
    for name in raw.get('blocked_users') or []:
        if isinstance(name, str) and name.strip() and name.strip().lower() not in seen:
            seen.add(name.strip().lower())
            out['blocked_users'].append(name.strip())

    def text(key):
        return raw[key].strip() if isinstance(raw.get(key), str) else ''

    try:
        seconds = min(AI_TIMEOUT_MAX, max(AI_TIMEOUT_MIN, int(float(raw.get('ai_timeout')))))
    except (TypeError, ValueError):
        seconds = AI_TIMEOUT_DEFAULT
    if raw.get('ai') == AI_OLLAMA and text('ai_url') and text('ai_model'):
        out.update(ai=AI_OLLAMA, ai_url=text('ai_url').rstrip('/'), ai_model=text('ai_model'), ai_timeout=seconds)
    elif raw.get('ai') == AI_TASK and _ai_entity(text('ai_entity')):
        out.update(ai=AI_TASK, ai_entity=text('ai_entity'), ai_timeout=seconds)
    choice = raw.get('printer') if isinstance(raw.get('printer'), str) else PRINTER_NONE
    name = clean_text(text('printer_name'), PRINTER_NAME_MAX)
    if choice == PRINTER_CUSTOM and text('printer_url'):
        out.update(printer=PRINTER_CUSTOM, printer_url=text('printer_url'))
    elif choice.startswith(PRINTER_ENTRY) and len(choice) > len(PRINTER_ENTRY):
        out['printer'] = choice
    if out['printer'] != PRINTER_NONE and name:
        out['printer_name'] = name
    if raw.get('paper') in PAPERS:
        out['paper'] = raw['paper']
    if clean_text(raw.get('sidebar_name'), SIDEBAR_NAME_MAX):
        out['sidebar_name'] = clean_text(raw['sidebar_name'], SIDEBAR_NAME_MAX)
    return out


def sidebar_name(options):
    """What the page is called in the sidebar, on the page itself and in the printer's list of jobs."""
    return clean_text(options.get('sidebar_name'), SIDEBAR_NAME_MAX) or PRODUCT


def options_from_yaml(conf, first_printer_id):
    """The settings of an older version (the storage_bins: lines in configuration.yaml) as the settings kept now.
    first_printer_id: the printer Home Assistant's own IPP integration knows, if any; a printer: line without an
    address meant "that one"."""
    conf = conf if isinstance(conf, dict) else {}
    raw = {'blocked_users': conf.get('blocked_users'), 'sidebar_name': EARLY_NAME}     # the family keeps the name they know
    ai = conf.get('ai')
    if isinstance(ai, dict):
        raw.update(ai=AI_OLLAMA, ai_url=ai.get('url'), ai_model=ai.get('model'), ai_timeout=ai.get('timeout', AI_TIMEOUT_DEFAULT))
    if 'printer' in conf:
        printer = conf['printer'] if isinstance(conf['printer'], dict) else {}
        raw['printer_name'] = printer.get('name')
        if printer.get('url'):
            raw.update(printer=PRINTER_CUSTOM, printer_url=printer['url'])
        elif first_printer_id:
            raw['printer'] = PRINTER_ENTRY + first_printer_id
    return clean_options(raw)


def _ai_entity(value):
    return isinstance(value, str) and value.startswith('ai_task.') and len(value) > len('ai_task.')


def ai_settings(options):
    """How photos get their names: {'kind': 'ollama', 'url', 'model', 'timeout'} for an Ollama server,
    {'kind': 'ai_task', 'entity', 'timeout'} for an AI that is set up in Home Assistant, or None when switched off."""
    try:
        timeout = int(options.get('ai_timeout') or AI_TIMEOUT_DEFAULT)
    except (TypeError, ValueError):
        timeout = AI_TIMEOUT_DEFAULT
    if options.get('ai') == AI_OLLAMA and options.get('ai_url') and options.get('ai_model'):
        return {'kind': AI_OLLAMA, 'url': options['ai_url'], 'model': options['ai_model'], 'timeout': timeout}
    if options.get('ai') == AI_TASK and _ai_entity(options.get('ai_entity')):
        return {'kind': AI_TASK, 'entity': options['ai_entity'], 'timeout': timeout}
    return None


def ai_task_fits(features):
    """Whether an AI in Home Assistant can name a photo: it has to make data (1) and take attachments (2)."""
    return isinstance(features, int) and not isinstance(features, bool) and features & 3 == 3


def printer_choice(options):
    """('none', None), ('entry', the id of a printer Home Assistant knows) or ('custom', a printer address)."""
    choice = options.get('printer')
    if choice == PRINTER_CUSTOM and options.get('printer_url'):
        return 'custom', options['printer_url']
    if isinstance(choice, str) and choice.startswith(PRINTER_ENTRY) and len(choice) > len(PRINTER_ENTRY):
        return 'entry', choice[len(PRINTER_ENTRY):]
    return 'none', None


def ai_model_listed(model, names):
    """Is the model the settings name on the server's list? 'llava' also means 'llava:latest'."""
    wanted = model.strip() if isinstance(model, str) else ''
    listed = {n for n in names or [] if isinstance(n, str)}
    return bool(wanted) and (wanted in listed or (':' not in wanted and wanted + ':latest' in listed))


def valid_http_url(url):
    try:
        parts = urlsplit(url if isinstance(url, str) else '')
        parts.port                                     # a port that is not a number raises here
        # no user name or password in the address: the address is written to the log when the server does not answer
        return parts.scheme in ('http', 'https') and bool(parts.hostname) and parts.username is None and parts.password is None
    except ValueError:
        return False


def printer_title(title):
    """A printer's name as Home Assistant's IPP integration holds it, without the code it adds at the end."""
    return re.sub(r'\s*\[[0-9A-Fa-f]+\]$', '', title if isinstance(title, str) else '').strip()
