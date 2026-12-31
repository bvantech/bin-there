"""Logic tests for the Bins add-on (no Home Assistant needed).
Run from this folder:  python3 -m unittest -v test_core
"""
import json
import os
import struct
import sys
import tempfile
import unittest
import zipfile

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), '..', 'custom_components', 'storage_bins'))
import core  # noqa: E402

NOW = '2026-12-26T10:00:00'
LATER = '2026-12-27T09:00:00'
P1, P2 = '0123456789abcdef.jpg', 'fedcba9876543210.png'
KNOWN = {P1, P2}


def save(data, user='Alex', now=NOW, known=KNOWN, **payload):
    return core.save_bin(data, payload, user, now, known)


class CleanTextTests(unittest.TestCase):
    def test_single_line_text_loses_control_characters_and_extra_spaces(self):
        self.assertEqual(core.clean_text('  Christmas \t lights\n\x00 box ', 60), 'Christmas lights box')

    def test_text_is_cut_at_the_limit(self):
        self.assertEqual(core.clean_text('x' * 100, 60), 'x' * 60)

    def test_multi_line_text_keeps_its_lines(self):
        self.assertEqual(core.clean_text('lights  \r\ntimer\r\n\r\n\r\n\r\nhooks\x07 ', 4000, multiline=True),
                         'lights\ntimer\n\nhooks')

    def test_something_that_is_not_text_becomes_empty(self):
        self.assertEqual(core.clean_text(None, 60), '')
        self.assertEqual(core.clean_text(12, 60), '')


class SaveTests(unittest.TestCase):
    def test_first_bin_gets_number_one_and_the_next_number_follows_the_highest(self):
        data = core.new_data()
        self.assertEqual(core.next_number(data), 1)
        self.assertEqual(save(data, name='Lights')['number'], 1)
        save(data, number=5, name='Tools')
        self.assertEqual(core.next_number(data), 6)

    def test_a_new_bin_keeps_cleaned_text_and_who_made_it(self):
        data = core.new_data()
        b = save(data, name='  Christmas  lights ', location='Basement,  back shelf', contents='lights\r\ntimer', photos=[P1])
        self.assertEqual(b, {'number': 1, 'name': 'Christmas lights', 'location': 'Basement, back shelf',
                             'contents': 'lights\ntimer', 'photos': [P1], 'created': NOW, 'created_by': 'Alex',
                             'updated': NOW, 'updated_by': 'Alex'})
        self.assertEqual(data['bins']['1'], b)

    def test_a_number_that_is_in_use_is_refused(self):
        data = core.new_data()
        save(data, number=7, name='A')
        with self.assertRaises(core.BinError) as e:
            save(data, number=7, name='B')
        self.assertEqual(e.exception.code, 'number_taken')

    def test_numbers_must_be_whole_and_between_1_and_9999(self):
        for bad in (0, -3, 10000, '7', 2.5, True):
            with self.assertRaises(core.BinError, msg=repr(bad)) as e:
                save(core.new_data(), number=bad, name='A')
            self.assertEqual(e.exception.code, 'bad_number')

    def test_a_bin_with_nothing_in_it_is_refused(self):
        with self.assertRaises(core.BinError) as e:
            save(core.new_data(), name='  ', contents='', photos=[])
        self.assertEqual(e.exception.code, 'empty')

    def test_a_photo_alone_is_enough(self):
        self.assertEqual(save(core.new_data(), photos=[P1])['photos'], [P1])

    def test_photos_must_be_ones_that_were_uploaded(self):
        for bad in (['../../secrets.yaml'], ['0123456789abcdef.gif'], ['aaaaaaaaaaaaaaaa.jpg'], 'x', [5]):
            with self.assertRaises(core.BinError, msg=repr(bad)) as e:
                save(core.new_data(), name='A', photos=bad)
            self.assertEqual(e.exception.code, 'bad_photo')

    def test_the_same_photo_twice_is_kept_once_and_six_is_the_most(self):
        self.assertEqual(save(core.new_data(), name='A', photos=[P1, P2, P1])['photos'], [P1, P2])
        many = ['%016x.jpg' % i for i in range(7)]
        with self.assertRaises(core.BinError) as e:
            save(core.new_data(), name='A', photos=many, known=set(many))
        self.assertEqual(e.exception.code, 'too_many_photos')

    def test_no_more_than_500_bins(self):
        data = core.new_data()
        for i in range(1, 501):
            data['bins'][str(i)] = {'number': i}
        with self.assertRaises(core.BinError) as e:
            save(data, name='one too many')
        self.assertEqual(e.exception.code, 'too_many_bins')


class EditTests(unittest.TestCase):
    def setUp(self):
        self.data = core.new_data()
        save(self.data, name='Lights', location='Basement', photos=[P1])
        save(self.data, name='Tools')

    def test_editing_keeps_who_made_it_and_records_who_changed_it(self):
        b = save(self.data, user='Mom', now=LATER, original_number=1, number=1, name='Christmas lights', location='Garage')
        self.assertEqual((b['name'], b['location'], b['photos']), ('Christmas lights', 'Garage', []))
        self.assertEqual((b['created'], b['created_by'], b['updated'], b['updated_by']), (NOW, 'Alex', LATER, 'Mom'))
        self.assertEqual(len(self.data['bins']), 2)

    def test_a_bin_can_be_given_a_new_free_number(self):
        save(self.data, original_number=1, number=40, name='Lights')
        self.assertEqual(sorted(self.data['bins']), ['2', '40'])
        self.assertEqual(self.data['bins']['40']['number'], 40)

    def test_a_bin_cannot_take_another_bins_number(self):
        with self.assertRaises(core.BinError) as e:
            save(self.data, original_number=1, number=2, name='Lights')
        self.assertEqual(e.exception.code, 'number_taken')
        self.assertEqual(self.data['bins']['1']['name'], 'Lights')

    def test_editing_a_bin_that_is_gone_is_refused(self):
        with self.assertRaises(core.BinError) as e:
            save(self.data, original_number=9, number=9, name='Ghost')
        self.assertEqual(e.exception.code, 'not_found')

    def test_deleting_returns_the_bin_so_its_photos_can_be_removed(self):
        self.assertEqual(core.delete_bin(self.data, 1)['photos'], [P1])
        self.assertEqual(sorted(self.data['bins']), ['2'])
        with self.assertRaises(core.BinError) as e:
            core.delete_bin(self.data, 1)
        self.assertEqual(e.exception.code, 'not_found')


class ListTests(unittest.TestCase):
    def test_bins_come_back_in_number_order(self):
        data = core.new_data()
        for n in (12, 3, 101):
            save(data, number=n, name='x')
        self.assertEqual([b['number'] for b in core.list_bins(data)], [3, 12, 101])

    def test_places_are_listed_most_used_first_without_repeats(self):
        data = core.new_data()
        for loc in ('Garage', 'Basement, back shelf', 'basement, back shelf', 'Attic', ''):
            save(data, name='x', location=loc)
        self.assertEqual(core.locations(data), ['Basement, back shelf', 'Attic', 'Garage'])


class PhotoTests(unittest.TestCase):
    def test_recognises_real_pictures_by_their_first_bytes(self):
        self.assertEqual(core.sniff_image(b'\xff\xd8\xff\xe0' + b'0' * 20), 'jpg')
        self.assertEqual(core.sniff_image(b'\x89PNG\r\n\x1a\n' + b'0' * 20), 'png')
        self.assertEqual(core.sniff_image(b'RIFF\x10\x00\x00\x00WEBPVP8 ' + b'0' * 20), 'webp')
        self.assertIsNone(core.sniff_image(b'<svg onload=alert(1)>'))
        self.assertIsNone(core.sniff_image(b''))

    def test_photo_names_are_16_hex_digits_and_a_picture_ending(self):
        self.assertTrue(core.valid_photo_id(P1))
        for bad in ('0123456789abcdef_t.jpg', '../x.jpg', '0123456789ABCDEF.jpg', '0123456789abcdef.svg', None, 7):
            self.assertFalse(core.valid_photo_id(bad), bad)
        self.assertEqual(core.thumb_name(P2), 'fedcba9876543210_t.jpg')

    def test_only_old_unused_photo_files_are_cleared_out(self):
        data = core.new_data()
        save(data, name='A', photos=[P1])
        files = {P1: 0, '0123456789abcdef_t.jpg': 0, P2: 0, 'fedcba9876543210_t.jpg': 0,
                 '1111111111111111.jpg': 99_000, 'notes.txt': 0}
        self.assertEqual(sorted(core.orphan_photos(data, files, now=100_000)), ['fedcba9876543210.png', 'fedcba9876543210_t.jpg'])

    def test_no_photo_file_is_cleared_out_when_the_list_could_not_be_read(self):
        # Home Assistant sets a damaged list file aside and hands over nothing. The list then looks empty,
        # but its photos must stay so that the list can still be put back.
        files = {P1: 0, '0123456789abcdef_t.jpg': 0, P2: 0, 'fedcba9876543210_t.jpg': 0}
        self.assertEqual(core.orphan_photos(core.new_data(), files, now=100_000, list_loaded=False), [])


class UserTests(unittest.TestCase):
    def test_blocked_people_are_refused_whatever_the_capitals(self):
        blocked = core.blocked_set(['Sam', ' ROBIN '])
        self.assertTrue(core.user_allowed('Alex', blocked))
        self.assertFalse(core.user_allowed('sam', blocked))
        self.assertFalse(core.user_allowed('Robin', blocked))
        self.assertFalse(core.user_allowed(None, blocked))
        self.assertFalse(core.user_allowed('', blocked))


class TestPhotoSuggestions(unittest.TestCase):
    """The picture-reading AI only suggests. Its reply is tidied here before the page sees it."""

    def test_the_request_shows_the_model_one_photo_and_asks_for_a_name_and_a_list(self):
        body = core.ai_request('gemma3:4b', 'QUJD')
        self.assertEqual(body['model'], 'gemma3:4b')
        self.assertIs(body['stream'], False)
        self.assertEqual(len(body['messages']), 1)
        self.assertEqual(body['messages'][0]['images'], ['QUJD'])
        self.assertEqual(sorted(body['format']['properties']), ['items', 'name'])
        self.assertLessEqual(body['options']['num_predict'], 300)         # a runaway answer stops by itself

    def test_a_good_reply_becomes_a_name_and_a_list(self):
        got = core.clean_suggestion('{"name": "Hand tools", "items": ["Screwdriver", "Pliers", "Hammer"]}')
        self.assertEqual(got, {'name': 'Hand tools', 'items': ['Screwdriver', 'Pliers', 'Hammer']})

    def test_a_reply_is_tidied(self):
        # quotes and a full stop around the name; repeats in other capitals; empty and non-text entries;
        # the container itself; entries that are too long; too many entries
        raw = {'name': '  "christmas   lights." ',
               'items': ['String lights', 'string LIGHTS', '', 7, 'Storage bin', 'box', 'Timer', 'x' * 80] + ['thing %d' % i for i in range(20)]}
        got = core.clean_suggestion(json.dumps(raw))
        self.assertEqual(got['name'], 'Christmas lights')
        self.assertEqual(got['items'][:2], ['String lights', 'Timer'])
        self.assertEqual(len(got['items']), core.AI_MAX_ITEMS)
        self.assertTrue(all(0 < len(i) <= core.AI_ITEM_MAX for i in got['items']))

    def test_a_long_name_is_cut_to_the_name_limit(self):
        got = core.clean_suggestion(json.dumps({'name': 'n' * 200, 'items': ['Rope']}))
        self.assertEqual(len(got['name']), core.NAME_MAX)

    def test_words_around_the_answer_are_ignored(self):
        got = core.clean_suggestion('Sure! ```json\n{"name": "Yarn", "items": ["Red yarn"]}\n```')
        self.assertEqual(got, {'name': 'Yarn', 'items': ['Red yarn']})

    def test_a_list_without_a_name_is_still_useful(self):
        got = core.clean_suggestion('{"name": "", "items": ["Tent"]}')
        self.assertEqual(got, {'name': '', 'items': ['Tent']})

    def test_a_reply_with_nothing_useful_is_refused(self):
        for bad in ('', 'I cannot see the image.', '{"name": "", "items": []}', '[1, 2]', '{"name": 5, "items": "x"}', None, 12):
            with self.assertRaises(core.BinError, msg=repr(bad)) as caught:
                core.clean_suggestion(bad)
            self.assertEqual(caught.exception.code, 'ai_bad_reply')


class TestAutoName(unittest.TestCase):
    """A name from the photo that arrives after the bin was already saved."""

    def setUp(self):
        self.data = core.new_data()
        core.save_bin(self.data, {'number': 1, 'photos': [P1]}, 'Alex', NOW, KNOWN)
        core.save_bin(self.data, {'number': 2, 'name': 'Paint', 'photos': [P2]}, 'Alex', NOW, KNOWN)

    def test_it_goes_on_the_bin_with_that_photo_when_the_bin_has_no_name(self):
        got = core.apply_auto_name(self.data, P1, 'Hand tools', LATER)
        self.assertEqual(got['number'], 1)
        self.assertEqual(self.data['bins']['1']['name'], 'Hand tools')

    def test_a_name_someone_typed_is_never_replaced(self):
        self.assertIsNone(core.apply_auto_name(self.data, P2, 'Hand tools', LATER))
        self.assertEqual(self.data['bins']['2']['name'], 'Paint')

    def test_nothing_happens_when_no_bin_has_the_photo(self):
        self.assertIsNone(core.apply_auto_name(self.data, 'aaaaaaaaaaaaaaaa.jpg', 'Hand tools', LATER))

    def test_an_empty_name_changes_nothing(self):
        self.assertIsNone(core.apply_auto_name(self.data, P1, '   ', LATER))
        self.assertEqual(self.data['bins']['1']['name'], '')

    def test_the_name_is_cut_to_the_limit(self):
        core.apply_auto_name(self.data, P1, 'n' * 200, LATER)
        self.assertEqual(len(self.data['bins']['1']['name']), core.NAME_MAX)

    def test_the_bin_counts_as_changed_then_so_open_screens_show_the_name_but_the_person_stays(self):
        core.apply_auto_name(self.data, P1, 'Hand tools', LATER)
        b = self.data['bins']['1']
        self.assertEqual((b['updated'], b['updated_by']), (LATER, 'Alex'))

    def test_a_bin_that_was_left_alone_keeps_its_time(self):
        core.apply_auto_name(self.data, P2, 'Hand tools', LATER)
        self.assertEqual(self.data['bins']['2']['updated'], NOW)


def parse_ipp(data):
    """A small IPP reader of this test's own (not the add-on's code): -> version, operation or status, request id,
    {group tag: {name: [(value tag, bytes), ...]}}, and the document that follows the attributes."""
    version, code, request_id = (data[0], data[1]), struct.unpack('>H', data[2:4])[0], struct.unpack('>I', data[4:8])[0]
    i, groups, group, last = 8, {}, None, None
    while True:
        tag = data[i]
        i += 1
        if tag == 0x03:
            break
        if tag < 0x10:
            group = groups.setdefault(tag, {})
            continue
        n = struct.unpack('>H', data[i:i + 2])[0]
        name = data[i + 2:i + 2 + n].decode()
        i += 2 + n
        n = struct.unpack('>H', data[i:i + 2])[0]
        value = data[i + 2:i + 2 + n]
        i += 2 + n
        last = name or last
        group.setdefault(last, []).append((tag, value))
    return version, code, request_id, groups, data[i:]


class TestPrinting(unittest.TestCase):
    """Label pages go to the house printer as IPP print jobs, one JPEG page per job."""

    def test_the_printer_address_from_home_assistants_own_printer_entry(self):
        self.assertEqual(core.printer_address('192.168.1.60', 631, '/ipp/print', False),
                         {'post': 'http://192.168.1.60:631/ipp/print', 'uri': 'ipp://192.168.1.60/ipp/print'})
        self.assertEqual(core.printer_address('printer.local', 443, 'ipp/print', True),
                         {'post': 'https://printer.local:443/ipp/print', 'uri': 'ipps://printer.local:443/ipp/print'})

    def test_the_printer_address_from_a_link_in_the_settings(self):
        self.assertEqual(core.printer_address_from_url('ipp://127.0.0.1:8632/ipp/print'),
                         {'post': 'http://127.0.0.1:8632/ipp/print', 'uri': 'ipp://127.0.0.1:8632/ipp/print'})
        self.assertEqual(core.printer_address_from_url('ipp://192.168.1.60/ipp/print')['post'], 'http://192.168.1.60:631/ipp/print')
        self.assertEqual(core.printer_address_from_url('ipps://192.168.1.60/ipp/print')['post'], 'https://192.168.1.60:631/ipp/print')
        for bad in ('', 'ftp://x/y', 'ipp:///ipp/print', 'not a link', None, 'ipp://[::1/ipp/print', 'ipp://printer:port/ipp/print'):
            with self.assertRaises(core.BinError, msg=repr(bad)) as caught:
                core.printer_address_from_url(bad)
            self.assertEqual(caught.exception.code, 'bad_printer')

    def test_a_print_job_says_who_what_and_how_and_carries_the_page(self):
        page = b'\xff\xd8\xff' + b'page'
        req = core.ipp_job_request(core.IPP_PRINT_JOB, 'ipp://192.168.1.60/ipp/print', 'Family', 'Home inventory labels, page 2 of 3', page)
        version, operation, request_id, groups, document = parse_ipp(req)
        self.assertEqual((version, operation), ((2, 0), 0x0002))
        self.assertGreater(request_id, 0)
        op = groups[0x01]
        self.assertEqual(list(op)[:2], ['attributes-charset', 'attributes-natural-language'])       # the standard wants these two first
        self.assertEqual(op['attributes-charset'], [(0x47, b'utf-8')])
        self.assertEqual(op['attributes-natural-language'], [(0x48, b'en')])
        self.assertEqual(op['printer-uri'], [(0x45, b'ipp://192.168.1.60/ipp/print')])
        self.assertEqual(op['requesting-user-name'], [(0x42, b'Family')])
        self.assertEqual(op['job-name'], [(0x42, b'Home inventory labels, page 2 of 3')])
        self.assertEqual(op['document-format'], [(0x49, b'image/jpeg')])
        job = groups[0x02]
        self.assertEqual(job['copies'], [(0x21, struct.pack('>i', 1))])
        self.assertEqual(job['media'], [(0x44, b'na_letter_8.5x11in')])
        self.assertEqual(job['sides'], [(0x44, b'one-sided')])
        self.assertEqual(job['print-color-mode'], [(0x44, b'monochrome')])                           # black ink only
        self.assertEqual(job['print-scaling'], [(0x44, b'fit')])
        self.assertEqual(document, page)

    def test_a_check_without_printing_has_the_same_settings_and_no_page(self):
        req = core.ipp_job_request(core.IPP_VALIDATE_JOB, 'ipp://192.168.1.60/ipp/print', 'Family', 'x')
        version, operation, _, groups, document = parse_ipp(req)
        self.assertEqual((operation, document), (0x0004, b''))
        self.assertEqual(groups[0x02]['print-color-mode'], [(0x44, b'monochrome')])

    def test_odd_names_are_sent_as_plain_text_and_cut(self):
        req = core.ipp_job_request(core.IPP_PRINT_JOB, 'ipp://p/ipp/print', 'Zoë\n\x00' + 'x' * 300, 'j', b'\xff\xd8\xff')
        name = parse_ipp(req)[3][0x01]['requesting-user-name'][0][1].decode()
        self.assertTrue(name.startswith('Zoë x'))
        self.assertLessEqual(len(name.encode()), 255)

    def answer(self, status, job_id=None):
        def attr(tag, name, value):
            return bytes([tag]) + struct.pack('>H', len(name)) + name.encode() + struct.pack('>H', len(value)) + value
        body = struct.pack('>BBHI', 2, 0, status, 7) + b'\x01' + attr(0x47, 'attributes-charset', b'utf-8') + attr(0x48, 'attributes-natural-language', b'en')
        if job_id is not None:
            body += b'\x02' + attr(0x45, 'job-uri', b'ipp://p/jobs/%d' % job_id) + attr(0x21, 'job-id', struct.pack('>i', job_id)) + attr(0x23, 'job-state', struct.pack('>i', 3))
        return body + b'\x03'

    def test_the_printers_answer_says_whether_it_took_the_page(self):
        self.assertEqual(core.ipp_result(self.answer(0x0000, 42)), {'ok': True, 'status': 0x0000, 'job_id': 42})
        self.assertEqual(core.ipp_result(self.answer(0x0001, 43)), {'ok': True, 'status': 0x0001, 'job_id': 43})   # took it, changed a setting
        self.assertEqual(core.ipp_result(self.answer(0x0506)), {'ok': False, 'status': 0x0506, 'job_id': None})   # not taking jobs
        self.assertEqual(core.ipp_result(self.answer(0x040a)), {'ok': False, 'status': 0x040a, 'job_id': None})   # does not print this kind of file

    def test_an_answer_that_is_not_from_a_printer_is_refused(self):
        for bad in (b'', b'<html>busy</html>', b'\x02\x00\x00', self.answer(0, 5)[:-6], None):
            with self.assertRaises(core.BinError, msg=repr(bad)) as caught:
                core.ipp_result(bad)
            self.assertEqual(caught.exception.code, 'printer_bad_reply')

    def test_only_so_many_pages_in_a_short_time(self):
        times = []
        for i in range(core.MAX_PRINT_PAGES):
            self.assertTrue(core.take_print_slot(times, 1000.0 + i))
        self.assertFalse(core.take_print_slot(times, 1100.0))
        self.assertEqual(len(times), core.MAX_PRINT_PAGES)                       # a refused page is not counted
        self.assertTrue(core.take_print_slot(times, 1000.0 + core.PRINT_WINDOW + 1))   # the oldest page is long enough ago


class TestSettings(unittest.TestCase):
    """The settings are made on Home Assistant's settings screens. Older versions read them from configuration.yaml."""

    def test_with_nothing_set_everything_extra_is_off(self):
        off = {'blocked_users': [], 'ai': 'off', 'printer': 'none'}
        self.assertEqual(core.default_options(), off)
        early = {**off, 'sidebar_name': 'Home inventory'}       # what the early version was called in the sidebar
        self.assertEqual(core.options_from_yaml({}, None), early)
        self.assertEqual(core.options_from_yaml(None, 'ABC'), early)

    def test_the_name_in_the_sidebar(self):
        self.assertEqual(core.PRODUCT, 'Bin There')
        self.assertEqual(core.sidebar_name(core.default_options()), 'Bin There')
        self.assertEqual(core.sidebar_name(core.clean_options({'sidebar_name': '  Our   bins '})), 'Our bins')
        self.assertEqual(len(core.sidebar_name(core.clean_options({'sidebar_name': 'x' * 80}))), core.SIDEBAR_NAME_MAX)
        for empty in ('', '   ', None, 5):
            self.assertNotIn('sidebar_name', core.clean_options({'sidebar_name': empty}), repr(empty))
            self.assertEqual(core.sidebar_name({'sidebar_name': empty}), 'Bin There', repr(empty))

    def test_a_house_that_used_the_early_version_keeps_its_name_in_the_sidebar(self):
        self.assertEqual(core.sidebar_name(core.options_from_yaml({'blocked_users': ['Sam']}, None)), 'Home inventory')

    def test_the_old_file_settings_carry_over(self):
        conf = {'blocked_users': ['Sam', ' Robin '], 'ai': {'url': 'http://10.0.0.5:11434/', 'model': 'gemma3:4b', 'timeout': 45},
                'printer': {'url': 'ipp://10.0.0.9/ipp/print', 'name': 'Shed printer'}}
        self.assertEqual(core.options_from_yaml(conf, 'ABC'), {
            'blocked_users': ['Sam', 'Robin'], 'ai': 'ollama', 'ai_url': 'http://10.0.0.5:11434', 'ai_model': 'gemma3:4b', 'ai_timeout': 45,
            'printer': 'custom', 'printer_url': 'ipp://10.0.0.9/ipp/print', 'printer_name': 'Shed printer', 'sidebar_name': 'Home inventory'})

    def test_an_old_printer_line_without_an_address_picks_the_printer_home_assistant_knows(self):
        self.assertEqual(core.options_from_yaml({'printer': None}, 'ABC')['printer'], 'entry:ABC')
        self.assertEqual(core.options_from_yaml({'printer': {}}, 'ABC')['printer'], 'entry:ABC')
        named = core.options_from_yaml({'printer': {'name': 'HP printer'}}, 'ABC')
        self.assertEqual((named['printer'], named['printer_name']), ('entry:ABC', 'HP printer'))
        self.assertEqual(core.options_from_yaml({'printer': None}, None)['printer'], 'none')

    def test_what_a_screen_hands_over_is_tidied_and_parts_that_are_off_keep_no_settings(self):
        raw = {'blocked_users': [' Sam ', 'sam', '', 'Robin', 7], 'ai': 'off', 'ai_url': 'http://x', 'ai_model': 'm',
               'printer': 'none', 'printer_url': 'ipp://x/ipp/print', 'printer_name': 'Old'}
        self.assertEqual(core.clean_options(raw), {'blocked_users': ['Sam', 'Robin'], 'ai': 'off', 'printer': 'none'})
        on = core.clean_options({'ai': 'ollama', 'ai_url': ' http://x:11434/ ', 'ai_model': ' llava ', 'ai_timeout': 9999.0,
                                 'printer': 'custom', 'printer_url': ' ipp://x/ipp/print ', 'printer_name': '  Shed  '})
        self.assertEqual(on, {'blocked_users': [], 'ai': 'ollama', 'ai_url': 'http://x:11434', 'ai_model': 'llava', 'ai_timeout': 600,
                              'printer': 'custom', 'printer_url': 'ipp://x/ipp/print', 'printer_name': 'Shed'})
        self.assertEqual(core.clean_options({'ai': 'ollama', 'ai_url': 'http://x', 'ai_model': 'm', 'ai_timeout': 1})['ai_timeout'], 3)
        self.assertEqual(core.clean_options({'ai': 'ollama', 'ai_url': 'http://x', 'ai_model': 'm'})['ai_timeout'], 90)
        self.assertEqual(core.clean_options({'printer': 'entry:ABC', 'printer_url': 'ipp://x'}), {'blocked_users': [], 'ai': 'off', 'printer': 'entry:ABC'})
        for odd in ({'ai': 'something'}, {'printer': 'entry:'}, {'printer': 'custom'}, {'printer': 5}, {'ai': 'ollama'}, {'ai': 'ollama', 'ai_url': 'http://x'}):
            self.assertEqual(core.clean_options(odd), core.default_options(), odd)

    def test_photo_settings_are_there_only_when_switched_on(self):
        self.assertIsNone(core.ai_settings(core.default_options()))
        self.assertEqual(core.ai_settings({'ai': 'ollama', 'ai_url': 'http://x:11434', 'ai_model': 'llava', 'ai_timeout': 45}),
                         {'kind': 'ollama', 'url': 'http://x:11434', 'model': 'llava', 'timeout': 45})

    def test_photo_settings_for_an_ai_that_is_set_up_in_home_assistant(self):
        on = core.clean_options({'ai': 'ai_task', 'ai_entity': ' ai_task.test_vision ', 'ai_timeout': 30, 'ai_url': 'http://x', 'ai_model': 'm'})
        self.assertEqual(on, {'blocked_users': [], 'ai': 'ai_task', 'ai_entity': 'ai_task.test_vision', 'ai_timeout': 30, 'printer': 'none'})
        self.assertEqual(core.ai_settings(on), {'kind': 'ai_task', 'entity': 'ai_task.test_vision', 'timeout': 30})
        for bad in ({'ai': 'ai_task'}, {'ai': 'ai_task', 'ai_entity': 'light.kitchen'}, {'ai': 'ai_task', 'ai_entity': 'ai_task.'}, {'ai': 'ai_task', 'ai_entity': 5}):
            self.assertEqual(core.clean_options(bad)['ai'], 'off', bad)
            self.assertIsNone(core.ai_settings(bad), bad)

    def test_which_ais_in_home_assistant_can_look_at_a_picture(self):
        for yes in (3, 7):                              # makes data (1) and takes attachments (2)
            self.assertTrue(core.ai_task_fits(yes), yes)
        for no in (0, 1, 2, 4, 5, None, 'x'):
            self.assertFalse(core.ai_task_fits(no), no)

    def test_an_answer_that_comes_already_sorted_into_name_and_items(self):
        self.assertEqual(core.clean_suggestion({'name': 'hand tools', 'items': ['Hammer', 'box', 'pliers']}), {'name': 'Hand tools', 'items': ['Hammer', 'pliers']})
        for bad in ({'name': '', 'items': []}, ['x'], 5):
            with self.assertRaises(core.BinError, msg=repr(bad)):
                core.clean_suggestion(bad)

    def test_which_printer_the_settings_name(self):
        self.assertEqual(core.printer_choice(core.default_options()), ('none', None))
        self.assertEqual(core.printer_choice({'printer': 'entry:ABC'}), ('entry', 'ABC'))
        self.assertEqual(core.printer_choice({'printer': 'custom', 'printer_url': 'ipp://x/ipp/print'}), ('custom', 'ipp://x/ipp/print'))
        self.assertEqual(core.printer_choice({'printer': 'custom'}), ('none', None))

    def test_the_photo_model_is_looked_up_in_the_servers_list(self):
        names = ['llava:latest', 'gemma3:4b', None]
        self.assertTrue(core.ai_model_listed('gemma3:4b', names))
        self.assertTrue(core.ai_model_listed('llava', names))
        self.assertTrue(core.ai_model_listed(' llava:latest ', names))
        for missing in ('gemma3', 'gemma3:12b', '', None):
            self.assertFalse(core.ai_model_listed(missing, names), missing)

    def test_a_printers_name_is_shown_without_the_code_home_assistant_adds(self):
        self.assertEqual(core.printer_title('Example Printer 100 series [ABC123]'), 'Example Printer 100 series')
        self.assertEqual(core.printer_title('Shed printer'), 'Shed printer')
        self.assertEqual(core.printer_title(' [ABC123]'), '')
        self.assertEqual(core.printer_title(None), '')

    def test_a_photo_server_address_has_to_be_a_web_address(self):
        for good in ('http://10.0.0.5:11434', 'https://ollama.example/'):
            self.assertTrue(core.valid_http_url(good), good)
        for bad in ('', None, 'ftp://x', '10.0.0.5:11434', 'http://', 'javascript:alert(1)'):
            self.assertFalse(core.valid_http_url(bad), bad)

    def test_the_photo_ai_is_asked_only_so_many_times_in_ten_minutes(self):
        # an AI on the internet costs money per question: a page or script that keeps asking must run into a wall
        times = []
        for i in range(core.MAX_AI_ASKS):
            self.assertTrue(core.take_ai_slot(times, 1000.0 + i))
        self.assertFalse(core.take_ai_slot(times, 1100.0))
        self.assertTrue(core.take_ai_slot(times, 1000.0 + core.AI_WINDOW + 1))       # the oldest question is long enough ago

    def test_an_address_with_a_password_in_it_is_refused_so_it_cannot_end_up_in_the_log(self):
        for bad in ('http://me:secret@10.0.0.5:11434', 'https://me@ollama.example/'):
            self.assertFalse(core.valid_http_url(bad), bad)
        for bad in ('ipp://me:secret@192.168.1.60/ipp/print', 'http://me@192.168.1.60:631/ipp/print'):
            with self.assertRaises(core.BinError, msg=bad) as caught:
                core.printer_address_from_url(bad)
            self.assertEqual(caught.exception.code, 'bad_printer')


def printer_answer(request_id=1, status=0, formats=(), resolutions=(), types=(), media=()):
    """What a printer answers when asked what it can take (this test's own writer, also used by the stand-in printer)."""
    def attr(tag, name, value):
        return bytes([tag]) + struct.pack('>H', len(name)) + name.encode() + struct.pack('>H', len(value)) + value

    def many(tag, name, values):
        return b''.join(attr(tag, name if i == 0 else '', v) for i, v in enumerate(values))

    body = struct.pack('>BBHI', 2, 0, status, request_id) + b'\x01' + attr(0x47, 'attributes-charset', b'utf-8') + attr(0x48, 'attributes-natural-language', b'en')
    body += b'\x04' + many(0x49, 'document-format-supported', [f.encode() for f in formats])
    body += many(0x32, 'pwg-raster-document-resolution-supported', [struct.pack('>iib', r, r, 3) for r in resolutions])
    body += many(0x44, 'pwg-raster-document-type-supported', [t.encode() for t in types])
    body += many(0x44, 'media-supported', [m.encode() for m in media])
    return body + b'\x03'


def read_pwg(data):
    """A small PWG raster reader of this test's own: -> (what the page header says, the page's lines as bytes)."""
    assert data[:4] == b'RaS2', data[:4]
    h = data[4:1800]

    def s(off):
        return h[off:off + 64].split(b'\0')[0].decode()

    def u(off):
        return struct.unpack('>I', h[off:off + 4])[0]

    head = {'class': s(0), 'dpi': (u(276), u(280)), 'points': (u(352), u(356)), 'width': u(372), 'height': u(376), 'bits_color': u(384),
            'bits_pixel': u(388), 'line_bytes': u(392), 'order': u(396), 'space': u(400), 'colors': u(420), 'pages': u(452),
            'cross': u(456), 'feed': u(460), 'box': (u(464), u(468), u(472), u(476)), 'size_name': s(1732)}
    unit = head['bits_pixel'] // 8
    rows, i = [], 1800
    while len(rows) < head['height']:
        repeat = data[i] + 1
        i += 1
        row = bytearray()
        while len(row) < head['line_bytes']:
            c = data[i]
            i += 1
            assert c != 128, 'count 128 is not used'
            n = c + 1 if c < 128 else 257 - c
            row += data[i:i + unit] * n if c < 128 else data[i:i + n * unit]
            i += unit if c < 128 else n * unit
        assert len(row) == head['line_bytes'], (len(row), head['line_bytes'])
        rows += [bytes(row)] * repeat
    assert len(rows) == head['height'] and i == len(data), (len(rows), i, len(data))
    return head, rows


JPEG_HEAD = (b'\xff\xd8\xff\xe0' + struct.pack('>H', 16) + b'JFIF\x00' + b'\x00' * 9
             + b'\xff\xc0' + struct.pack('>HBHHB', 17, 8, 2200, 1700, 3) + b'\x00' * 9 + b'\xff\xd9')
PNG_HEAD = b'\x89PNG\r\n\x1a\n' + struct.pack('>I', 13) + b'IHDR' + struct.pack('>IIBBBBB', 2550, 3300, 8, 0, 0, 0, 0) + b'\x00' * 4


class TestPaperAndFileTypes(unittest.TestCase):
    """Letter or A4 paper, and the three kinds of file a printer may want: a JPEG picture, PWG raster or PDF."""

    def test_the_paper_a_country_uses(self):
        for country in ('US', 'CA', 'MX', 'PH', 'CL', 'CO', 'us'):
            self.assertEqual(core.default_paper(country), 'letter', country)
        for country in ('GB', 'DE', 'AU', 'JP', '', None):
            self.assertEqual(core.default_paper(country), 'a4', country)

    def test_the_paper_setting_is_kept_and_anything_else_is_not(self):
        self.assertEqual(core.clean_options({'paper': 'a4'})['paper'], 'a4')
        self.assertEqual(core.clean_options({'paper': 'letter'})['paper'], 'letter')
        self.assertNotIn('paper', core.clean_options({'paper': 'legal'}))
        self.assertNotIn('paper', core.clean_options({}))
        self.assertEqual(core.paper_of({'paper': 'a4'}, 'US'), 'a4')
        self.assertEqual(core.paper_of({}, 'US'), 'letter')
        self.assertEqual(core.paper_of({}, 'DE'), 'a4')

    def test_a_page_in_dots(self):
        self.assertEqual(core.page_dots('letter', 200), (1700, 2200))
        self.assertEqual(core.page_dots('letter', 300), (2550, 3300))
        self.assertEqual(core.page_dots('a4', 200), (1654, 2339))
        self.assertEqual(core.page_dots('a4', 300), (2480, 3508))

    def test_asking_the_printer_what_it_takes(self):
        version, operation, request_id, groups, rest = parse_ipp(core.ipp_printer_request('ipp://192.168.1.60/ipp/print'))
        self.assertEqual((version, operation, rest), ((2, 0), 0x000B, b''))
        op = groups[0x01]
        self.assertEqual(list(op)[:3], ['attributes-charset', 'attributes-natural-language', 'printer-uri'])
        self.assertEqual(op['printer-uri'], [(0x45, b'ipp://192.168.1.60/ipp/print')])
        self.assertEqual([v for _, v in op['requested-attributes']], [b'document-format-supported', b'pwg-raster-document-resolution-supported',
                                                                     b'pwg-raster-document-type-supported', b'media-supported'])

    def test_reading_what_the_printer_says_it_takes(self):
        answer = printer_answer(formats=['application/vnd.hp-PCL', 'image/jpeg', 'image/pwg-raster'], resolutions=[300, 600],
                                types=['sgray_8', 'srgb_8'], media=['na_letter_8.5x11in', 'iso_a4_210x297mm'])
        status, attrs = core.ipp_attributes(answer)
        self.assertEqual(status, 0)
        self.assertEqual(attrs['document-format-supported'], ['application/vnd.hp-PCL', 'image/jpeg', 'image/pwg-raster'])
        self.assertEqual(attrs['pwg-raster-document-resolution-supported'], [300, 600])
        self.assertEqual(attrs['pwg-raster-document-type-supported'], ['sgray_8', 'srgb_8'])
        self.assertEqual(attrs['media-supported'], ['na_letter_8.5x11in', 'iso_a4_210x297mm'])
        self.assertEqual(core.ipp_attributes(printer_answer(status=0x0506))[0], 0x0506)
        for bad in (b'', b'<html>printer trouble</html>', answer[:40], None):
            with self.assertRaises(core.BinError, msg=repr(bad)):
                core.ipp_attributes(bad)

    def plan(self, formats, resolutions=(), types=(), media=(), paper='letter'):
        p = core.print_plan({'document-format-supported': list(formats), 'pwg-raster-document-resolution-supported': list(resolutions),
                             'pwg-raster-document-type-supported': list(types), 'media-supported': list(media)}, paper)
        return p['format'], p['picture'], p['dpi'], p['scale'], p['colors']

    def test_a_printer_that_takes_jpeg_gets_jpeg_as_before(self):
        hp = ['application/vnd.hp-PCL', 'image/jpeg', 'image/urf', 'image/pwg-raster', 'application/PCLm', 'application/octet-stream']
        self.assertEqual(self.plan(hp, [300, 600], ['sgray_8', 'srgb_8']), ('image/jpeg', 'jpg', 200, 1, 3))
        self.assertEqual(self.plan([]), ('image/jpeg', 'jpg', 200, 1, 3), 'a printer that does not say gets JPEG, as before')
        self.assertEqual(core.print_plan({}, 'a4')['format'], 'image/jpeg')

    def test_a_printer_without_jpeg_gets_pwg_raster_at_a_resolution_it_lists(self):
        laser = ['application/octet-stream', 'image/urf', 'image/pwg-raster']
        self.assertEqual(self.plan(laser, [300, 600], ['sgray_8', 'srgb_8']), ('image/pwg-raster', 'png', 300, 1, 1))
        self.assertEqual(self.plan(laser, [600], ['sgray_8']), ('image/pwg-raster', 'png', 300, 2, 1), 'drawn at 300 and doubled')
        self.assertEqual(self.plan(laser, [360, 720], ['sgray_8']), ('image/pwg-raster', 'png', 360, 1, 1))
        self.assertEqual(self.plan(laser, [1200], ['sgray_8']), ('image/pwg-raster', 'png', 300, 4, 1))
        self.assertEqual(self.plan(laser, [600, 300], ['srgb_8']), ('image/pwg-raster', 'png', 300, 1, 3), 'colour-only printers get grey as colour')
        self.assertEqual(self.plan(laser, [300], []), ('image/pwg-raster', 'png', 300, 1, 1), 'a printer that does not list its kinds gets grey')
        self.assertEqual(core.print_plan({'document-format-supported': laser, 'pwg-raster-document-resolution-supported': [600]}, 'letter')['out_dpi'], 600)

    def test_a_printer_with_only_pdf_gets_the_jpeg_inside_a_pdf(self):
        self.assertEqual(self.plan(['application/pdf', 'application/postscript']), ('application/pdf', 'jpg', 200, 1, 3))
        self.assertEqual(self.plan(['application/pdf', 'image/pwg-raster'], [300], ['black_1']), ('application/pdf', 'jpg', 200, 1, 3),
                         'raster only in black-or-white dots is not used')
        self.assertEqual(self.plan(['application/pdf', 'image/pwg-raster'], [], ['sgray_8']), ('application/pdf', 'jpg', 200, 1, 3),
                         'raster without a listed resolution is not used')

    def test_a_printer_that_takes_none_of_the_three_is_named_as_such(self):
        for formats, resolutions, types in ((['application/postscript', 'application/vnd.hp-PCL'], [], []), (['image/pwg-raster'], [300], ['black_1'])):
            with self.assertRaises(core.BinError) as caught:
                self.plan(formats, resolutions, types)
            self.assertEqual(caught.exception.code, 'printer_no_format')

    def test_a_printer_that_does_not_list_the_paper_is_named_as_such(self):
        with self.assertRaises(core.BinError) as caught:
            self.plan(['image/jpeg'], media=['na_letter_8.5x11in', 'na_legal_8.5x14in'], paper='a4')
        self.assertEqual(caught.exception.code, 'printer_no_paper')
        self.assertEqual(self.plan(['image/jpeg'], media=['na_letter_8.5x11in', 'iso_a4_210x297mm'], paper='a4')[0], 'image/jpeg')
        self.assertEqual(self.plan(['image/jpeg'], media=[], paper='a4')[0], 'image/jpeg', 'no list: the page is tried')

    def test_a_print_job_names_its_file_type_and_paper(self):
        uri = 'ipp://192.168.1.60/ipp/print'
        groups = parse_ipp(core.ipp_job_request(core.IPP_PRINT_JOB, uri, 'Family', 'x', b'%PDF-', 'application/pdf', 'a4'))[3]
        self.assertEqual(groups[0x01]['document-format'], [(0x49, b'application/pdf')])
        self.assertEqual(groups[0x02]['media'], [(0x44, b'iso_a4_210x297mm')])
        self.assertEqual(groups[0x02]['print-scaling'], [(0x44, b'fit')])
        groups = parse_ipp(core.ipp_job_request(core.IPP_PRINT_JOB, uri, 'Family', 'x', b'RaS2', 'image/pwg-raster', 'letter'))[3]
        self.assertEqual(groups[0x01]['document-format'], [(0x49, b'image/pwg-raster')])
        self.assertEqual(groups[0x02]['media'], [(0x44, b'na_letter_8.5x11in')])
        self.assertNotIn('print-scaling', groups[0x02], 'a raster page is already the size of the paper')
        self.assertEqual(groups[0x02]['print-color-mode'], [(0x44, b'monochrome')])

    def test_the_size_of_a_picture(self):
        self.assertEqual(core.picture_info(JPEG_HEAD), {'kind': 'jpg', 'width': 1700, 'height': 2200, 'colors': 3})
        self.assertEqual(core.picture_info(PNG_HEAD), {'kind': 'png', 'width': 2550, 'height': 3300})
        for bad in (b'', b'\xff\xd8\xff\xe0\x00\x10JFIF\x00' + b'\x00' * 200 + b'\xff\xd9', b'\x89PNG\r\n\x1a\n' + b'\x00' * 8, b'GIF89a', None):
            self.assertIsNone(core.picture_info(bad), repr(bad)[:30])

    def test_a_jpeg_page_inside_a_one_page_pdf(self):
        for paper, box, colors, space in (('letter', b'/MediaBox [0 0 612 792]', 3, b'/DeviceRGB'), ('a4', b'/MediaBox [0 0 595.28 841.89]', 1, b'/DeviceGray')):
            pdf = core.jpeg_pdf(JPEG_HEAD, 1700, 2200, colors, paper)
            self.assertTrue(pdf.startswith(b'%PDF-1.') and pdf.rstrip().endswith(b'%%EOF'), pdf[:10])
            self.assertEqual(pdf.count(b'/Type /Page\n') + pdf.count(b'/Type /Page '), 1, 'exactly one page')
            for part in (box, b'/Filter /DCTDecode', b'/Width 1700', b'/Height 2200', b'/BitsPerComponent 8', b'/ColorSpace ' + space,
                         b'/Length %d' % len(JPEG_HEAD), b'stream\n' + JPEG_HEAD + b'\nendstream'):
                self.assertIn(part, pdf, part[:40])
            start = int(pdf[pdf.rindex(b'startxref') + 9:pdf.rindex(b'%%EOF')].strip())
            self.assertTrue(pdf[start:].startswith(b'xref\n0 6\n'), pdf[start:start + 12])
            table = pdf[start + 9:start + 9 + 6 * 20]
            self.assertEqual(table[:20], b'0000000000 65535 f \n')
            for n in range(1, 6):                                   # every object is where the table says it is
                offset = int(table[n * 20:n * 20 + 10])
                self.assertTrue(pdf[offset:].startswith(b'%d 0 obj' % n), (n, pdf[offset:offset + 12]))

    def test_a_page_as_pwg_raster_reads_back_dot_for_dot(self):
        w = 300
        lines = [b'\xff' * w] * 3 + [b'\xff' * 10 + b'\x00' * 150 + b'\xff' * 140] + [bytes((i * 7) % 256 for i in range(w))] * 2
        lines += [b'\x00\xff' * 5 + b'\x80' * 290, b'\xff' * 299 + b'\x00'] + [b'\xff' * w] * 600
        h = len(lines)
        head, rows = read_pwg(core.pwg_raster(b''.join(lines), w, h, 300, 'letter'))
        self.assertEqual(rows, lines)
        self.assertEqual((head['class'], head['dpi'], head['points'], head['size_name']), ('PwgRaster', (300, 300), (612, 792), 'na_letter_8.5x11in'))
        self.assertEqual((head['width'], head['height'], head['bits_color'], head['bits_pixel'], head['line_bytes']), (w, h, 8, 8, w))
        self.assertEqual((head['order'], head['space'], head['colors'], head['pages'], head['cross'], head['feed']), (0, 18, 1, 1, 1, 1))
        self.assertEqual(head['box'], (0, 0, w, h))

    def test_a_raster_page_doubled_for_a_printer_that_only_takes_fine_dots(self):
        w, lines = 5, [bytes([255, 0, 0, 90, 255]), bytes([255] * 5), bytes([1, 2, 3, 4, 5])]
        head, rows = read_pwg(core.pwg_raster(b''.join(lines), w, 3, 600, 'a4', scale=2))
        self.assertEqual((head['dpi'], head['width'], head['height'], head['points'], head['size_name']), ((600, 600), 10, 6, (595, 842), 'iso_a4_210x297mm'))
        self.assertEqual(rows, [bytes(v for v in line for _ in range(2)) for line in lines for _ in range(2)])

    def test_a_raster_page_in_colour_dots_for_a_printer_that_wants_those(self):
        w, lines = 4, [bytes([255, 0, 0, 90]), bytes([7, 7, 7, 7])]
        head, rows = read_pwg(core.pwg_raster(b''.join(lines), w, 2, 300, 'letter', colors=3))
        self.assertEqual((head['bits_pixel'], head['line_bytes'], head['space'], head['colors']), (24, 12, 19, 3))
        self.assertEqual(rows, [bytes(v for v in line for _ in range(3)) for line in lines])

    def test_a_picture_that_is_not_the_stated_size_is_not_made_into_a_page(self):
        with self.assertRaises(core.BinError):
            core.pwg_raster(b'\xff' * 10, 4, 3, 300, 'letter')


JPG_BYTES = b'\xff\xd8\xff\xe0' + b'j' * 60
PNG_BYTES = b'\x89PNG\r\n\x1a\n' + b'p' * 40
MADE = '2026-12-31T09:00:00'


class BackupTests(unittest.TestCase):
    """One file with every bin and photo (a zip), and putting such a file back."""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.photos = os.path.join(self.tmp.name, 'photos')
        os.mkdir(self.photos)
        self.put(P1, JPG_BYTES)
        self.put(core.thumb_name(P1), JPG_BYTES[:30])
        self.put(P2, PNG_BYTES)
        self.data = core.new_data()
        save(self.data, name='Christmas lights', location='Basement, back shelf', contents='lights\ntimer', photos=[P1, P2])
        save(self.data, number=7, name='Tools', now=LATER, user='Sam')
        self.file = os.path.join(self.tmp.name, 'backup.zip')

    def put(self, name, content, folder=None):
        with open(os.path.join(folder or self.photos, name), 'wb') as f:
            f.write(content)

    def make_zip(self, document, entries=None):
        """A backup file made by hand: `document` goes in as the list (or is left out when None)."""
        path = os.path.join(self.tmp.name, 'hand.zip')
        with zipfile.ZipFile(path, 'w') as z:
            if document is not None:
                z.writestr('bins.json', document if isinstance(document, (str, bytes)) else json.dumps(document))
            for name, content in (entries or {}).items():
                z.writestr(name, content)
        return path

    def doc(self, bins, **more):
        return {'format': 'bin-there-backup', 'version': 1, 'made': MADE, 'bins': bins, **more}

    def code_of(self, path):
        with self.assertRaises(core.BinError) as caught:
            core.check_backup(path)
        return caught.exception.code

    def test_a_backup_file_holds_the_bins_the_photos_and_a_list_for_people(self):
        counts = core.write_backup(self.file, self.data, self.photos, MADE, 'Our bins')
        self.assertEqual(counts, {'bins': 2, 'photos': 2})
        with zipfile.ZipFile(self.file) as z:
            self.assertEqual(sorted(z.namelist()), sorted(['bins.json', 'list.txt', 'photos/' + P1, 'photos/' + core.thumb_name(P1), 'photos/' + P2]))
            self.assertEqual(z.read('photos/' + P1), JPG_BYTES)
            document = json.loads(z.read('bins.json'))
        self.assertEqual((document['format'], document['version'], document['made']), ('bin-there-backup', 1, MADE))
        self.assertEqual([b['number'] for b in document['bins']], [1, 7])

    def test_putting_a_backup_back_gives_the_same_bins(self):
        core.write_backup(self.file, self.data, self.photos, MADE, 'Our bins')
        plan = core.check_backup(self.file)
        self.assertEqual(plan['bins'], self.data['bins'])
        self.assertEqual(sorted(plan['files']), sorted([P1, core.thumb_name(P1), P2]))
        self.assertEqual((plan['photos'], plan['missing_photos'], plan['skipped_bins'], plan['made']), (2, 0, 0, MADE))

    def test_unpacking_copies_the_photos_into_the_photo_folder(self):
        core.write_backup(self.file, self.data, self.photos, MADE, 'Our bins')
        plan = core.check_backup(self.file)
        other = os.path.join(self.tmp.name, 'other house')
        os.mkdir(other)
        self.assertEqual(core.unpack_photos(self.file, plan['files'], other), 3)
        self.assertEqual(sorted(os.listdir(other)), sorted([P1, core.thumb_name(P1), P2]))
        with open(os.path.join(other, P2), 'rb') as f:
            self.assertEqual(f.read(), PNG_BYTES)

    def test_the_list_for_people_reads_like_a_list(self):
        self.assertEqual(core.list_text(self.data, 'Our bins', MADE), '\n'.join([
            'Our bins', '2 bins, saved on 2026-12-31', '',
            'Bin 1: Christmas lights', 'Where: Basement, back shelf', '- lights', '- timer', '',
            'Bin 7: Tools', '']))

    def test_a_photo_that_is_gone_from_the_folder_is_left_out_of_the_backup(self):
        os.remove(os.path.join(self.photos, P2))
        counts = core.write_backup(self.file, self.data, self.photos, MADE, 'Our bins')
        self.assertEqual(counts, {'bins': 2, 'photos': 1})
        with zipfile.ZipFile(self.file) as z:
            self.assertEqual(json.loads(z.read('bins.json'))['bins'][0]['photos'], [P1])
        self.assertEqual(self.data['bins']['1']['photos'], [P1, P2])          # the list in use is not touched

    def test_a_file_that_is_not_a_backup_is_refused(self):
        junk = os.path.join(self.tmp.name, 'junk.zip')
        with open(junk, 'wb') as f:
            f.write(b'this is not a zip file at all')
        self.assertEqual(self.code_of(junk), 'bad_backup')
        self.assertEqual(self.code_of(self.make_zip(None, {'readme.txt': 'hello'})), 'bad_backup')
        self.assertEqual(self.code_of(self.make_zip({'format': 'something else', 'version': 1, 'bins': []})), 'bad_backup')
        self.assertEqual(self.code_of(self.make_zip('{not json')), 'bad_backup')
        self.assertEqual(self.code_of(self.make_zip(self.doc('not a list'))), 'bad_backup')

    def test_a_backup_from_a_newer_version_says_so(self):
        self.assertEqual(self.code_of(self.make_zip(self.doc([], version=2))), 'newer_backup')

    def test_a_photo_that_is_not_in_the_file_is_left_off_and_counted(self):
        bins = [{'number': 3, 'name': 'Paint', 'photos': [P1, P2]}]
        plan = core.check_backup(self.make_zip(self.doc(bins), {'photos/' + P1: JPG_BYTES}))
        self.assertEqual(plan['bins']['3']['photos'], [P1])
        self.assertEqual((plan['files'], plan['photos'], plan['missing_photos']), ([P1], 1, 1))

    def test_a_bin_left_with_nothing_is_skipped_and_counted(self):
        bins = [{'number': 3, 'name': '', 'photos': [P2]}, {'number': 4, 'contents': 'rope'}]
        plan = core.check_backup(self.make_zip(self.doc(bins)))
        self.assertEqual((sorted(plan['bins']), plan['skipped_bins'], plan['missing_photos']), (['4'], 1, 1))

    def test_a_photo_file_that_is_not_a_picture_or_is_too_big_is_left_off(self):
        bins = [{'number': 3, 'name': 'Paint', 'photos': [P1, P2]}]
        entries = {'photos/' + P1: b'<svg onload=alert(1)>', 'photos/' + P2: PNG_BYTES + b'0' * core.MAX_PHOTO_BYTES,
                   'photos/' + core.thumb_name(P2): b'not a jpeg'}
        plan = core.check_backup(self.make_zip(self.doc(bins), entries))
        self.assertEqual((plan['files'], plan['missing_photos'], sorted(plan['bins'])), ([], 2, ['3']))

    def test_a_picture_under_the_wrong_kind_of_name_is_left_off(self):
        plan = core.check_backup(self.make_zip(self.doc([{'number': 3, 'name': 'Paint', 'photos': [P1]}]), {'photos/' + P1: PNG_BYTES}))
        self.assertEqual((plan['files'], plan['missing_photos']), ([], 1))

    def test_names_that_try_to_leave_the_folder_are_never_used(self):
        bins = [{'number': 3, 'name': 'Paint', 'photos': ['../evil.jpg', 'photos/../../x.jpg', P1]}]
        entries = {'../evil.jpg': JPG_BYTES, 'photos/../../x.jpg': JPG_BYTES, 'photos/' + P1: JPG_BYTES, '/etc/passwd': 'x'}
        path = self.make_zip(self.doc(bins), entries)
        plan = core.check_backup(path)
        self.assertEqual((plan['files'], plan['bins']['3']['photos']), ([P1], [P1]))
        out = os.path.join(self.tmp.name, 'out')
        os.mkdir(out)
        with self.assertRaises(core.BinError):
            core.unpack_photos(path, ['../evil.jpg'], out)
        self.assertEqual(os.listdir(out), [])
        self.assertEqual(sorted(os.listdir(self.tmp.name)), sorted(['photos', 'hand.zip', 'out']))

    def test_text_in_a_backup_is_tidied_like_typed_text(self):
        bins = [{'number': 3, 'name': '  Paint \x00 cans ' + 'x' * 100, 'location': 5, 'contents': 'red\r\n\r\n\r\n\r\nblue',
                 'created': LATER, 'created_by': 'Sam' * 100, 'updated': ['odd'], 'extra': 'ignored'}]
        b = core.check_backup(self.make_zip(self.doc(bins)))['bins']['3']
        self.assertEqual(b['name'], ('Paint cans ' + 'x' * 100)[:core.NAME_MAX].strip())
        self.assertEqual((b['location'], b['contents'], b['photos']), ('', 'red\n\nblue', []))
        self.assertEqual((b['created'], len(b['created_by']), b['updated'], b['updated_by']), (LATER, core.NAME_MAX, '', ''))
        self.assertEqual(sorted(b), sorted(['number', 'name', 'location', 'contents', 'photos', 'created', 'created_by', 'updated', 'updated_by']))

    def test_a_list_that_cannot_be_right_is_refused(self):
        self.assertEqual(self.code_of(self.make_zip(self.doc([{'number': 3, 'name': 'a'}, {'number': 3, 'name': 'b'}]))), 'bad_backup')
        self.assertEqual(self.code_of(self.make_zip(self.doc([{'number': 0, 'name': 'a'}]))), 'bad_backup')
        self.assertEqual(self.code_of(self.make_zip(self.doc([{'number': '3', 'name': 'a'}]))), 'bad_backup')
        self.assertEqual(self.code_of(self.make_zip(self.doc(['a bin']))), 'bad_backup')
        too_many = [{'number': n, 'name': 'x'} for n in range(1, core.MAX_BINS + 2)]
        self.assertEqual(self.code_of(self.make_zip(self.doc(too_many))), 'bad_backup')

    def test_a_bin_takes_no_more_photos_than_the_limit(self):
        ids = ['%016x.jpg' % n for n in range(core.MAX_PHOTOS_PER_BIN + 2)]
        plan = core.check_backup(self.make_zip(self.doc([{'number': 3, 'photos': ids + ids[:1]}]), {'photos/' + i: JPG_BYTES for i in ids}))
        self.assertEqual(plan['bins']['3']['photos'], ids[:core.MAX_PHOTOS_PER_BIN])
        self.assertEqual((len(plan['files']), plan['missing_photos']), (core.MAX_PHOTOS_PER_BIN, 0))

    def test_a_zip_stuffed_with_files_or_with_a_huge_list_is_refused(self):
        stuffed = self.make_zip(self.doc([]), {'photos/%05d' % n: b'' for n in range(core.BACKUP_MAX_FILES)})
        self.assertEqual(self.code_of(stuffed), 'bad_backup')
        huge = self.make_zip(json.dumps(self.doc([])) + ' ' * core.BACKUP_LIST_MAX)
        self.assertEqual(self.code_of(huge), 'bad_backup')


if __name__ == '__main__':
    unittest.main()
