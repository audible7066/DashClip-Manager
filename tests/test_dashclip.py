import ast
import io
import json
import os
import re
import shutil
import tempfile
import time
import unittest
import urllib.error
import urllib.request
from html.parser import HTMLParser
from unittest import mock

from dashclip import copying, crypto, deleting, extras, i18n, mp4, server, system
from dashclip.archive import Archive
from dashclip.cut import cut
from dashclip.library import Library, parse_clip_name

from . import fixtures

EVENT = {'timestamp': '2026-12-27T18:04:33', 'city': 'Kraków', 'street': 'Dietla', 'est_lat': '50.0', 'est_lon': '19.9',
         'reason': 'sentry_aware_object_detection'}
quiet = {'progress': lambda *a: None, 'cancelled': lambda: False}


class Case(unittest.TestCase):
    def setUp(self):
        self.dir = os.path.realpath(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, self.dir, True)
        self.root = os.path.join(self.dir, 'usb', 'TeslaCam')
        self.dest = os.path.join(self.dir, 'Copies Łódź')

    def put(self, rel, data=None):
        return fixtures.write(os.path.join(self.root, *rel.split('/')), fixtures.clip() if data is None else data)

    def sentry(self, change=lambda data: data, prefix=''):
        folder = prefix + 'SentryClips/2026-12-27_18-04-33/'
        for minute in ('18-03-08', '18-04-08'):
            for camera in ('front', 'back'):
                self.put('%s2026-12-27_%s-%s.mp4' % (folder, minute, camera), change(fixtures.clip()))
        self.put(folder + 'event.json', change(json.dumps(EVENT).encode()))
        self.put(folder + 'thumb.png', change(b'png'))
        return os.path.join(self.root, *folder.strip('/').split('/'))


class LibraryTest(Case):
    def test_names(self):
        self.assertEqual(parse_clip_name('2026-10-11_12-49-30-left_repeater.mp4')[1], 'left_repeater')
        self.assertEqual(parse_clip_name('2026-10-11_12-49-30-front_fragment.mp4')[1], 'front')
        self.assertIsNone(parse_clip_name('2026-13-11_12-49-30-front.mp4'))
        self.assertIsNone(parse_clip_name('movie.mp4'))

    def test_groups(self):
        self.sentry()
        # One drive split into day folders, and another after a break.
        self.put('RecentClips/2026-12-27/2026-12-27_23-59-30-front.mp4')
        self.put('RecentClips/2026-12-28/2026-12-28_00-00-30-front.mp4')
        self.put('RecentClips/2026-12-28/2026-12-28_08-00-00-front.mp4')
        self.put('RecentClips/movie.mp4')
        lib = Library(self.root).scan()
        self.assertEqual([(g['category'], len(g['minutes'])) for g in lib.groups], [('recent', 1), ('recent', 2), ('sentry', 2)])
        self.assertEqual((lib.groups[2]['city'], lib.groups[2]['event_time']), ('Kraków', EVENT['timestamp']))
        self.assertEqual(lib.ignored, 1)


class CopyTest(Case):
    def copy(self, lib, **options):
        return copying.copy_files(lib.files_for(range(len(lib.clips))), self.dest, **quiet, **options)

    def test_copy_keeps_structure_and_never_overwrites(self):
        folder = self.sentry()
        lib = Library(self.root).scan()
        self.assertEqual(self.copy(lib)['copied'], 6)
        self.assertEqual(self.copy(lib)['skipped'], 6)
        target = os.path.join(self.dest, 'SentryClips', os.path.basename(folder))
        self.assertEqual(sorted(os.listdir(target)), sorted(os.listdir(folder)))
        name = '2026-12-27_18-04-08-front.mp4'
        fixtures.write(os.path.join(target, name), b'other')
        self.assertEqual(self.copy(lib)['copied'], 1)
        with open(os.path.join(target, name), 'rb') as f:
            self.assertEqual(f.read(), b'other')
        self.assertIn(name.replace('.mp4', '_2.mp4'), os.listdir(target))

    def test_cancel_leaves_no_partial_files(self):
        self.sentry()
        lib = Library(self.root).scan()
        with self.assertRaises(InterruptedError):
            copying.copy_files(lib.files_for([0]), self.dest, lambda *a: None, lambda: True)
        self.assertEqual([f for _, _, files in os.walk(self.dest) for f in files], [])

    def test_original_folder_is_refused(self):
        self.sentry()
        with self.assertRaises(copying.CopyError):
            copying.check_destination(os.path.join(self.root, 'x'), server._teslacam_dirs(self.root))

    def test_fragment(self):
        movie, _ = fixtures.movie(frames=2160)
        self.put('SavedClips/2026-12-27_10-00-00/2026-12-27_09-59-50-front.mp4', movie)
        self.put('SavedClips/2026-12-27_10-00-00/2026-12-27_10-00-50-front.mp4', movie)
        lib = Library(self.root).scan()
        files = lib.files_for([], [(0, 45.2, None), (1, 0, 12.0)])
        result = copying.copy_files(files, self.dest, **quiet)
        self.assertEqual((result['copied'], result['failed']), (2, []))
        copy = Library(self.dest).scan().groups[0]
        self.assertEqual([m['start'] for m in copy['minutes']], ['2026-12-27T10:00:35', '2026-12-27T10:00:50'])
        self.assertEqual(copying.copy_files(files, self.dest, **quiet)['skipped'], 2)
        self.assertEqual(len(os.listdir(os.path.join(self.dest, 'SavedClips', '2026-12-27_10-00-00'))), 2)

    def test_fragment_after_the_end_of_a_shorter_camera(self):
        self.put('SavedClips/2026-12-27_10-00-00/2026-12-27_09-59-50-front.mp4', fixtures.movie()[0])
        lib = Library(self.root).scan()
        result = copying.copy_files(lib.files_for([], [(0, 30, None)]), self.dest, **quiet)
        self.assertEqual((result['copied'], len(result['failed'])), (0, 1))
        self.assertEqual([f for _, _, files in os.walk(self.dest) for f in files], [])


class CutTest(unittest.TestCase):
    def frames(self, data):
        f = io.BytesIO(data)
        stbl, scale = mp4._video_stbl(f, len(data))
        return [(data[o:o + n], t / scale) for o, n, t in mp4._samples(f, stbl)]

    def test_frames_are_unchanged(self):
        movie, frames = fixtures.movie()        # 10 s, a keyframe every 0.5 s
        for start, end, first, last in ((0, None, 0, 360), (2, 5, 72, 180), (2.3, 5.25, 72, 189), (9.9, 60, 342, 360), (3, 3.001, 108, 109)):
            out = io.BytesIO()
            begin = cut(io.BytesIO(movie), out, start, end)
            result = self.frames(out.getvalue())
            self.assertEqual([d for d, _ in result], frames[first:last])
            self.assertEqual(result[0][1], 0)
            self.assertAlmostEqual(begin, first / 36)
            out.seek(0)
            self.assertAlmostEqual(mp4.duration(out), (last - first) / 36, 2)
            self.assertEqual(mp4.keyframe_times(out), [round(n / 36, 4) for n in range(0, last - first, 18)])
            self.assertEqual(mp4.frame_times(out), [round(n / 36, 4) for n in range(last - first)])
            self.assertIn(b'info', out.getvalue())

    def test_start_after_the_end(self):
        with self.assertRaises(ValueError):
            cut(io.BytesIO(fixtures.movie()[0]), io.BytesIO(), 11, None)


class DeleteTest(Case):
    def delete(self, lib, ids):
        return deleting.delete(lib, ids, True, **quiet)

    def test_event_files_go_with_the_last_clip(self):
        folder = self.sentry()
        kept = self.put('SavedClips/2026-12-01_10-00-00/2026-12-01_10-00-00-front.mp4')
        lib = Library(self.root).scan()
        ids = [c['id'] for m in lib.groups[0]['minutes'] for c in m['clips'].values()]
        self.assertEqual(self.delete(lib, ids[:3])['deleted'], 3)
        self.assertEqual(len(os.listdir(folder)), 3)
        self.assertEqual(self.delete(lib, ids[3:])['deleted'], 1)
        self.assertFalse(os.path.exists(folder))
        self.assertTrue(os.path.exists(kept))

    def test_other_files_in_the_folder_stay(self):
        folder = self.sentry()
        fixtures.write(os.path.join(folder, 'note.txt'), b'x')
        lib = Library(self.root).scan()
        self.delete(lib, range(len(lib.clips)))
        self.assertEqual(os.listdir(folder), ['note.txt'])

    def test_drive_with_teslacam_has_no_recycle_bin(self):
        with mock.patch.object(system, 'WINDOWS', False):
            self.assertTrue(deleting.is_permanent(self.root))

    @unittest.skipUnless(system.WINDOWS, 'Windows only')
    def test_recycle_bin(self):
        path = self.put('ąę/file.mp4')
        system.recycle(path)
        self.assertFalse(os.path.exists(path))


class ArchiveTest(Case):
    def setUp(self):
        super().setUp()
        self.folder = os.path.join(self.dir, 'archive')
        os.makedirs(self.folder)
        self.archive = Archive(os.path.join(self.dir, 'data', 'archive.json'))
        self.archive.use(self.folder)

    def scan(self):
        self.archive.scan(lambda *a: None, lambda: False)

    def in_archive(self, name):
        return next(os.path.join(p, name) for p, _, files in os.walk(self.folder) if name in files)

    def verified(self, lib):
        return [i for i, c in enumerate(lib.clips) if self.archive.verify(c, lambda path: open(path, 'rb'))]

    def test_marks_after_archiving_and_after_reading_the_folder(self):
        self.sentry()
        lib = Library(self.root).scan()
        self.assertEqual(self.archive.matches(lib), [])
        copying.copy_files(lib.files_for([0, 1]), self.folder, **quiet, on_saved=self.archive.add)
        self.assertEqual(self.archive.matches(lib), [0, 1])
        self.scan()
        self.assertEqual(self.archive.matches(lib), [0, 1])
        again = Archive(self.archive.index)
        self.assertEqual((again.matches(lib), again.count(), again.size()), ([0, 1], 2, lib.clips[0]['size'] + lib.clips[1]['size']))
        self.assertEqual(self.verified(lib), [0, 1])

    def test_other_place_and_other_size(self):
        self.sentry()
        lib = Library(self.root).scan()
        names = [os.path.basename(c['path']) for c in lib.clips]
        with open(lib.clips[0]['path'], 'rb') as f:
            fixtures.write(os.path.join(self.folder, names[0]), f.read())
        fixtures.write(os.path.join(self.folder, names[1]), b'cut short')
        self.scan()
        self.assertEqual(self.archive.matches(lib), [0])

    def test_verify_looks_at_the_files(self):
        self.sentry()
        lib = Library(self.root).scan()
        copying.copy_files(lib.files_for(range(4)), self.folder, **quiet, on_saved=self.archive.add)
        paths = [self.in_archive(os.path.basename(c['path'])) for c in lib.clips]
        os.remove(paths[0])                                     # deleted without DashClip Manager
        fixtures.write(paths[1], bytes(lib.clips[1]['size']))   # same size, other content
        self.assertEqual(self.archive.matches(lib), [0, 1, 2, 3])
        self.assertEqual(self.verified(lib), [2, 3])

    def test_the_archive_is_not_its_own_copy(self):
        self.sentry()
        lib = Library(self.root).scan()
        copying.copy_files(lib.files_for(range(4)), self.folder, **quiet, on_saved=self.archive.add)
        own = Library(self.folder).scan()
        self.assertEqual((self.archive.matches(own), self.verified(own)), ([], []))
        around = Library(self.dir).scan()       # a folder that contains both the source and the archive
        marked = [around.clips[i]['path'] for i in self.archive.matches(around)]
        self.assertEqual(len(marked), 4)
        self.assertFalse([p for p in marked if copying.inside(p, self.folder)])

    @unittest.skipIf(system.WINDOWS, 'links need extra rights on Windows')
    def test_the_archive_through_another_path(self):
        self.sentry()
        lib = Library(self.root).scan()
        copying.copy_files(lib.files_for(range(4)), self.folder, **quiet, on_saved=self.archive.add)
        for path, _, files in list(os.walk(self.folder)):
            for name in files:
                target = os.path.join(self.dir, 'mapped', os.path.relpath(path, self.folder), name)
                os.makedirs(os.path.dirname(target), exist_ok=True)
                os.link(os.path.join(path, name), target)
        mapped = Library(os.path.join(self.dir, 'mapped')).scan()
        self.assertEqual((self.archive.matches(mapped), self.verified(mapped)), ([], []))

    def test_missing_archive_marks_nothing(self):
        self.sentry()
        lib = Library(self.root).scan()
        copying.copy_files(lib.files_for(range(4)), self.folder, **quiet, on_saved=self.archive.add)
        os.rename(self.folder, self.folder + '-away')
        self.assertEqual((self.archive.matches(lib), self.verified(lib)), ([], []))


@unittest.skipUnless(extras.has_aes(), 'pycryptodome is missing')
class DecryptTest(Case):
    def setUp(self):
        super().setUp()
        self.keys_server = fixtures.KeyServer()
        self.addCleanup(self.keys_server.close)
        patch = mock.patch.object(crypto, 'SITE', self.keys_server.url)
        patch.start()
        self.addCleanup(patch.stop)
        self.keys = crypto.KeyStore()
        self.seed = 0

    def encrypt(self, data):
        self.seed += 1
        return fixtures.encrypt(data, seed=self.seed)

    def test_random_access(self):
        plain = fixtures.clip(filler=30001)
        path = self.put('a.mp4', self.encrypt(plain))
        self.keys.sign_in('Bearer good')
        self.keys.ensure([path])
        with self.keys.open(path) as f:
            self.assertEqual(f.read(), plain)
            for start, n in ((0, 1), (4095, 2), (4096, 4096), (12345, 9999), (len(plain) - 3, 50), (len(plain), 5)):
                f.seek(start)
                self.assertEqual(f.read(n), plain[start:start + n])
            self.assertEqual(mp4.duration(f), 60)

    def test_locked_without_sign_in_and_after_refusal(self):
        path = self.put('a.mp4', self.encrypt(b'x' * 100))
        with self.assertRaises(crypto.LockedError):
            self.keys.ensure([path])
        self.keys.sign_in('bad')
        with self.assertRaises(crypto.AuthError):
            self.keys.ensure([path])
        self.assertFalse(self.keys.signed_in)

    def test_copy_decrypted(self):
        self.sentry(self.encrypt, 'EncryptedClips/')
        self.keys.sign_in('good')
        lib = Library(self.root, self.keys.open).scan()
        self.assertTrue(all(c['encrypted'] for m in lib.groups[0]['minutes'] for c in m['clips'].values()))
        self.assertEqual(lib.groups[0]['city'], '')
        self.keys.ensure(lib.event_files())
        lib.refresh_events()
        self.assertEqual(lib.groups[0]['city'], 'Kraków')
        result = copying.copy_files(lib.files_for(range(4)), self.dest, **quiet, keys=self.keys, decrypt=True)
        self.assertEqual((result['copied'], result['failed']), (6, []))
        copy = Library(self.dest).scan()
        self.assertEqual((copy.groups[0]['city'], copy.groups[0]['category'], len(copy.clips)), ('Kraków', 'sentry', 4))
        self.assertFalse(any(c['encrypted'] for m in copy.groups[0]['minutes'] for c in m['clips'].values()))
        # Without decryption, exact copies are made in EncryptedClips.
        self.assertEqual(copying.copy_files(lib.files_for(range(4)), self.dest, **quiet)['copied'], 6)
        self.assertTrue(os.path.isdir(os.path.join(self.dest, 'EncryptedClips')))

    def test_event_files_that_only_the_car_can_read(self):
        folder = 'EncryptedClips/SavedClips/2026-12-29_09-43-11/'
        self.put(folder + '2026-12-29_09-42-59-front.mp4', self.encrypt(fixtures.clip()))
        for name in ('event.json', 'thumb.png'):
            self.put(folder + name, fixtures.encrypt(b'{}', seed=9, for_car_only=True))
        self.keys.sign_in('good')
        lib = Library(self.root, self.keys.open).scan()
        self.keys.ensure(lib.event_files())
        lib.refresh_events()
        self.assertEqual(self.keys_server.requests, [])
        self.assertEqual(lib.groups[0]['event_time'], '2026-12-29T09:43:11')
        result = copying.copy_files(lib.files_for([0]), self.dest, **quiet, keys=self.keys, decrypt=True)
        self.assertEqual((result['copied'], result['skipped'], result['failed']), (1, 0, []))
        # An exact copy still contains them.
        self.assertEqual(copying.copy_files(lib.files_for([0]), self.dest, **quiet)['copied'], 3)

    def test_saved_keys(self):
        first = self.put('a.mp4', self.encrypt(fixtures.clip()))
        second = self.put('b.mp4', self.encrypt(fixtures.clip()))
        file = os.path.join(self.dir, 'data', 'keys.bin')
        hide = lambda data: bytes(b ^ 255 for b in data)        # noqa: E731
        with mock.patch.multiple(system, WINDOWS=True, protect=hide, unprotect=hide):
            keys = crypto.KeyStore(file)
            keys.sign_in('good')
            keys.ensure([first])
            self.assertFalse(os.path.exists(file))
            keys = crypto.KeyStore(file)
            keys.remember(True)
            keys.sign_in('good')
            keys.ensure([first])
            with open(file, 'rb') as f:
                self.assertNotIn(b'good', hide(f.read()))
            again = crypto.KeyStore(file)
            again.remember(True)
            self.assertTrue(again.usable)
            with self.assertRaises(crypto.LockedError):
                again.ensure([first, second])
            self.assertEqual((again.has_key(first), again.has_key(second)), (True, False))
            again.open(first).close()
            again.remember(False)
            self.assertFalse(os.path.exists(file) or crypto.KeyStore(file).usable)

    @unittest.skipUnless(system.WINDOWS, 'Windows only')
    def test_windows_protection(self):
        hidden = system.protect(b'secret')
        self.assertNotIn(b'secret', hidden)
        self.assertEqual(system.unprotect(hidden), b'secret')

    def test_fragment_needs_decryption(self):
        movie, frames = fixtures.movie()
        self.put('EncryptedClips/RecentClips/2026-12-27_10-00-00-front.mp4', self.encrypt(movie))
        lib = Library(self.root).scan()
        files = lib.files_for([], [(0, 2, 5)])
        self.assertEqual(len(copying.copy_files(files, self.dest, **quiet)['failed']), 1)
        self.keys.sign_in('good')
        self.assertEqual(copying.copy_files(files, self.dest, **quiet, keys=self.keys, decrypt=True)['copied'], 1)
        with open(os.path.join(self.dest, 'RecentClips', '2026-12-27_10-00-02-front_fragment.mp4'), 'rb') as f:
            self.assertIn(b''.join(frames[72:180]), f.read())

    def test_decrypted_copy_counts_as_archived(self):
        self.sentry(self.encrypt, 'EncryptedClips/')
        self.keys.sign_in('good')
        lib = Library(self.root, self.keys.open).scan()
        archive = Archive(os.path.join(self.dir, 'archive.json'))
        archive.use(self.dest)
        copying.copy_files(lib.files_for([0, 1]), self.dest, **quiet, keys=self.keys, decrypt=True, on_saved=archive.add)
        self.assertEqual(archive.matches(lib), [0, 1])
        self.assertEqual([archive.verify(c, self.keys.open) for c in lib.clips], [True, True, False, False])

    def test_encryption_outside_encryptedclips_is_found(self):
        self.put('RecentClips/2026-12-27_10-00-00-front.mp4', self.encrypt(fixtures.clip()))
        lib = Library(self.root).scan()
        self.assertTrue(lib.groups[0]['minutes'][0]['clips']['front']['encrypted'])


class ServerTest(Case):
    def setUp(self):
        super().setUp()
        for name in ('SETTINGS', 'ARCHIVE_INDEX', 'KEYS'):
            patch = mock.patch.object(server, name, os.path.join(self.dir, name + '.json'))
            patch.start()
            self.addCleanup(patch.stop)
        self.app, self.url = server.start()
        self.base = self.url.split('/?')[0]

    def call(self, path, body=None, key=None):
        request = urllib.request.Request(self.base + path, data=None if body is None else json.dumps(body).encode(),
                                         headers={'X-Key': self.app.key if key is None else key})
        opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
        try:
            with opener.open(request, timeout=10) as r:
                return r.status, r.read()
        except urllib.error.HTTPError as e:
            with e:
                return e.code, e.read()

    def wait(self, name):
        for _ in range(100):
            job = getattr(self.app, name)
            if job.status != 'running':
                return job
            time.sleep(0.05)
        self.fail('the job did not finish')

    def test_key_is_required(self):
        self.assertEqual(self.call('/api/state', key='bad')[0], 403)
        self.assertEqual(self.call('/api/state')[0], 200)

    def test_archive(self):
        self.sentry()
        folder = os.path.join(self.dir, 'archive')
        os.makedirs(folder)
        self.call('/api/open', {'path': self.root})
        self.assertEqual(self.wait('scan').status, 'done')
        self.assertEqual(self.call('/api/archive_add', {'lib': 1, 'clips': [0]})[0], 400)
        self.assertEqual(self.call('/api/archive_folder', {'folder': folder})[0], 200)
        self.assertEqual(self.wait('work').result, {'count': 0})
        self.assertEqual(self.call('/api/archive_add', {'lib': 1, 'clips': [0, 2]})[0], 200)
        self.assertEqual(self.wait('work').result['copied'], 4)
        self.assertEqual(json.loads(self.call('/api/archive')[1])['clips'], [0, 2])
        self.assertEqual(json.loads(self.call('/api/archive_check', {'lib': 1, 'clips': [0, 1]})[1]), {'clips': [0]})
        # Deleting from the archive itself updates the index.
        self.call('/api/open', {'path': folder})
        self.assertEqual(self.wait('scan').status, 'done')
        self.assertTrue(json.loads(self.call('/api/archive')[1])['itself'])
        permanent = json.loads(self.call('/api/delete_info?lib=2')[1])['permanent']
        self.call('/api/delete', {'lib': 2, 'clips': [0], 'confirmed': 1, 'permanent': permanent})
        self.assertEqual(self.wait('work').result['deleted'], 1)
        self.assertEqual(json.loads(self.call('/api/archive')[1])['count'], 1)

    def test_archiving_from_a_folder_around_the_archive(self):
        self.sentry()
        folder = os.path.join(self.dir, 'archive')
        fixtures.write(os.path.join(folder, 'old', '2026-01-01_10-00-00-front.mp4'), fixtures.clip())
        self.call('/api/archive_folder', {'folder': folder})
        self.wait('work')
        self.call('/api/open', {'path': self.dir})
        self.assertEqual(self.wait('scan').status, 'done')
        clips = self.app.library.clips
        own = [i for i, c in enumerate(clips) if copying.inside(c['path'], folder)]
        self.assertEqual((len(clips), len(own)), (5, 1))
        self.assertEqual(self.call('/api/archive_add', {'lib': 1, 'clips': own})[0], 400)
        self.assertEqual(self.call('/api/archive_add', {'lib': 1, 'clips': list(range(5))})[0], 200)
        self.assertEqual(self.wait('work').result['copied'], 6)
        self.assertEqual(self.app.archive.count(), 5)

    def test_archive_on_the_usb_drive_is_refused(self):
        self.sentry()
        with mock.patch.object(system, 'list_drives', lambda: [{'path': self.root, 'tesla': True, 'removable': True}]):
            self.assertEqual(self.call('/api/archive_folder', {'folder': os.path.dirname(self.root)})[0], 400)

    def test_space_is_shown_only_for_the_usb_drive(self):
        self.sentry()
        copy = os.path.join(self.dir, 'copies')
        fixtures.write(os.path.join(copy, 'SavedClips', '2026-12-01_10-00-00', '2026-12-01_10-00-00-front.mp4'), fixtures.clip())
        drive = {'path': self.root, 'tesla': True, 'free': 5, 'total': 9}
        with mock.patch.object(system, 'list_drives', lambda: [drive]):
            for folder, expected in ((self.root, {'free': 5, 'total': 9}), (os.path.dirname(self.root), {'free': 5, 'total': 9}), (copy, {})):
                self.call('/api/open', {'path': folder})
                self.assertEqual(self.wait('scan').status, 'done')
                self.assertEqual(json.loads(self.call('/api/drive_space?lib=%d' % self.app.library_id)[1]), expected)

    def test_page_is_not_offered_for_translation(self):
        self.addCleanup(i18n.use, i18n.language())
        for lang in ('pl', 'en'):
            i18n.use(lang)
            page = self.call('/?k=' + self.app.key)[1].decode('utf-8')
            self.assertIn('<html lang="%s" translate="no"' % lang, page)
            self.assertIn('content="notranslate"', page)

    def test_open_play_delete(self):
        folder = self.sentry()
        self.call('/api/open', {'path': self.root})
        self.assertEqual(self.wait('scan').status, 'done')
        lib = json.loads(self.call('/api/library')[1])
        ids = [c['id'] for m in lib['groups'][0]['minutes'] for c in m['clips'].values()]
        self.assertEqual(self.call('/clip/%d/%d' % (lib['id'], ids[0]))[1][4:8], b'ftyp')
        permanent = json.loads(self.call('/api/delete_info?lib=%d' % lib['id'])[1])['permanent']
        # Nothing is deleted unless the same number of files was confirmed.
        self.assertEqual(self.call('/api/delete', {'lib': lib['id'], 'clips': ids, 'permanent': permanent})[0], 409)
        self.assertEqual(len(os.listdir(folder)), 6)
        self.assertEqual(self.call('/api/delete', {'lib': lib['id'], 'clips': ids, 'permanent': permanent, 'confirmed': 4})[0], 200)
        self.assertEqual(self.wait('work').result['deleted'], 4)
        self.assertFalse(os.path.exists(folder))


class LanguageTest(unittest.TestCase):
    """Every text has a Polish translation with the same placeholders, and none is left over."""

    CODE = os.path.dirname(i18n.__file__)
    SAME = {'DashClip Manager', 'English', 'Polski', 'km/h', 'P', 'Token', 'Sentry'}

    def read(self, *path):
        with open(os.path.join(self.CODE, *path), encoding='utf-8') as f:
            return f.read()

    def used(self):
        texts = set()
        string = r"""('(?:[^'\\\n]|\\.)*'|"(?:[^"\\\n]|\\.)*")"""
        for name in os.listdir(self.CODE):
            if name.endswith('.py'):
                texts.update(ast.literal_eval(m) for m in re.findall(r'\bt\(' + string, self.read(name)))
        script = self.read('static', 'app.js') + self.read('static', 'editor.js')
        for call in re.findall(r'\btr\((?:[\w.]+ \? )?' + string + r'(?: : ' + string + ')?', script):
            texts.update(ast.literal_eval(m) for m in call if m)
        for table in ('CAMS', 'TABS', 'REASONS', 'WORK'):
            body = re.search(r'const %s = \{(.*?)\};' % table, script, re.S).group(1)
            texts.update(ast.literal_eval(m) for m in re.findall(r'\w+: ' + string, body))

        class Page(HTMLParser):
            def handle_starttag(self, tag, attrs):
                texts.update(v for k, v in attrs if k in ('title', 'placeholder', 'aria-label'))

            def handle_data(self, data):
                texts.add(data.strip())
        Page().feed(self.read('static', 'index.html'))
        return {x for x in texts if re.search('[A-Za-z]', x) or x == '0.5×'}

    def test_polish_is_complete(self):
        polish = json.loads(self.read('static', 'pl.json'))
        used = self.used()
        self.assertEqual(sorted(used - set(polish) - self.SAME), [])
        self.assertEqual(sorted(set(polish) - used), [])
        for en, pl in polish.items():
            marks = r'\{\w+\}|%[sd]|%\.\df'
            self.assertEqual(sorted(re.findall(marks, en)), sorted(re.findall(marks, pl)), en)

    def test_messages_follow_the_language(self):
        self.addCleanup(i18n.use, i18n.language())
        for lang, start in (('pl', 'Podaj'), ('en', 'Enter'), ('xx', 'Enter')):
            i18n.use(lang)
            with self.assertRaises(copying.CopyError) as caught:
                copying.check_destination('', [])
            self.assertTrue(str(caught.exception).startswith(start))

    def test_data_from_the_old_name_is_kept(self):
        with tempfile.TemporaryDirectory() as base, mock.patch.object(system, 'data_dir', lambda: os.path.join(base, 'DashClip Manager')):
            fixtures.write(os.path.join(base, 'DashTrim', 'settings.json'), b'{}')
            fixtures.write(os.path.join(base, 'DashTrim', 'addons', 'x'), b'')
            system.migrate()
            self.assertEqual(sorted(os.listdir(system.data_dir())), ['addons', 'settings.json'])
            self.assertFalse(os.path.exists(os.path.join(base, 'DashTrim')))


if __name__ == '__main__':
    unittest.main()
