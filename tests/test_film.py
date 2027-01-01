"""Films put together from several cameras, and the check for a new version."""

import base64
import io
import json
import os
import shutil
import struct
import subprocess
import unittest
import urllib.error
import urllib.request
from unittest import mock

from dashclip import copying, crypto, editing, h264, join, server, update
from dashclip.join import Clip, Film
from dashclip.library import Library

from . import fixtures, test_dashclip
from .test_dashclip import Case, quiet

DATA = os.path.join(os.path.dirname(os.path.abspath(__file__)), 'data')


def data(name):
    with open(os.path.join(DATA, name + '.mp4'), 'rb') as f:
        return f.read()


def clip(source):
    return Clip(io.BytesIO(data(source) if isinstance(source, str) else source))


def frames(c, first=0, last=None):
    last = len(c.track.sizes) if last is None else last
    return [(d, c.track.deltas[i] / c.track.scale, i in c.track.keys) for i, d in enumerate(c.read(first, last), first)]


def with_data(name, extra):
    """The film with extra data in front of every frame, as in the car's recordings."""
    out, source = io.BytesIO(), clip(name)
    film = Film(out)
    film.copied, film.width, film.height = source.avcc, source.width, source.height
    for sample, seconds, key in frames(source):
        film._add(extra + sample, seconds, key)
    film.finish()
    return out.getvalue()


def decoded(path):
    out = subprocess.run(['ffmpeg', '-v', 'error', '-i', path, '-fps_mode', 'passthrough', '-f', 'framemd5', '-'],
                         capture_output=True, text=True, check=True).stdout
    return [line.split()[-1] for line in out.splitlines() if not line.startswith('#')]


class JoinTest(Case):
    def test_copied_frames_are_unchanged(self):
        out, source = io.BytesIO(), clip('cavlc')
        film = Film(out)
        film.copy(source, 18, 36)
        film.copy(source, 0, 10)
        self.assertAlmostEqual(film.finish(), 28 / 36, 3)
        result = Clip(io.BytesIO(out.getvalue()))
        self.assertEqual([f[0] for f in frames(result)], [f[0] for f in frames(source, 18) + frames(source, 0, 10)])
        self.assertEqual((result.track.keys, result.avcc, result.width), ([0, 18], source.avcc, 64))
        self.assertAlmostEqual(result.duration, 28 / 36, 3)

    def test_other_formats_are_refused(self):
        film = Film(io.BytesIO())
        film.copy(clip('cavlc'), 0, 5)
        with self.assertRaises(ValueError):
            film.copy(clip('small'), 0, 5)
        with self.assertRaises(ValueError):
            film.copy(clip('cabac'), 0, 5)

    def test_encoded_parts_get_their_own_number(self):
        def number(sample):
            bits = h264.Bits(h264.unescape(sample[5:60]))
            bits.ue(), bits.ue()
            return bits.ue()
        for first, second in (('cavlc', 'cabac'), ('cabac', 'cavlc')):
            out, a, b = io.BytesIO(), clip(first), clip(second)
            film = Film(out)
            film.copy(a, 0, 18)
            film.encode(b.width, b.height, b.avcc, frames(b))
            film.copy(a, 18, 36)
            film.finish()
            result = Clip(io.BytesIO(out.getvalue()))
            samples = [f[0] for f in frames(result)]
            self.assertEqual([number(s) for s in samples], [0] * 18 + [1] * 36 + [0] * 18)
            self.assertEqual(samples[:18] + samples[54:], [f[0] for f in frames(a)])
            self.assertEqual((result.avcc[5] & 31, result.track.keys), (2, [0, 18, 36, 54]))
            if shutil.which('ffmpeg'):
                path = os.path.join(self.dir, first + '.mp4')
                with open(path, 'wb') as f:
                    f.write(out.getvalue())
                pictures = [decoded(os.path.join(DATA, n + '.mp4')) for n in (first, second)]
                self.assertEqual(decoded(path), pictures[0][:18] + pictures[1] + pictures[0][18:])

    def test_hidden_data_is_removed(self):
        sei = b'\0\0\0\5\6\5GPS'
        picture = b'\0\0\0\3\x65ab'
        self.assertEqual(join.without_data(sei + picture + sei, 4), picture)

        folder = 'SavedClips/2026-12-27_18-04-33/'
        self.put(folder + '2026-12-27_18-04-08-front.mp4', with_data('cavlc', sei))
        self.put(folder + 'event.json', b'{"est_lat": "50.0"}')
        self.put(folder + 'thumb.png', b'png')
        lib = Library(self.root).scan()
        for cuts, name, first in (((), '2026-12-27_18-04-08-front.mp4', 0), ([(0, 0.6, None)], '2026-12-27_18-04-08-front_fragment.mp4', 18)):
            files = lib.files_for([] if cuts else [0], cuts)
            result = copying.copy_files(files, self.dest, **quiet, strip=True)
            self.assertEqual(result['failed'], [])
            saved = os.path.join(self.dest, *folder.strip('/').split('/'))
            self.assertNotIn('event.json', os.listdir(saved))
            with open(os.path.join(saved, name), 'rb') as f:
                raw = f.read()
            self.assertNotIn(b'GPS', raw)
            self.assertEqual([x[0] for x in frames(clip(raw))], [x[0] for x in frames(clip('cavlc'), first)])
        # Without the option everything stays.
        other = os.path.join(self.dir, 'all')
        copying.copy_files(lib.files_for([0]), other, **quiet)
        self.assertIn('event.json', os.listdir(os.path.join(other, *folder.strip('/').split('/'))))

    def test_escaping(self):
        for raw in (b'\0\0\0', b'\0\0\0\0\1', b'\1\0\0\3\0\0\2', b'\0\0\4'):
            safe = h264.escape(raw)
            self.assertEqual(h264.unescape(safe), raw)
            self.assertNotRegex(safe, rb'\0\0[\0-\2]')

    def test_file_names(self):
        for text, name in (('', 'DashClip'), ('a: b/c.mp4', 'a b c'), ('CON', '_CON'), ('..', 'DashClip')):
            self.assertEqual(editing.file_name(text), name)


class PlanTest(unittest.TestCase):
    """Two minutes; front has a larger picture than back and left."""
    CLIPS = ['cavlc', 'small', 'small', 'cavlc', 'small']
    GROUP = {'minutes': [{'clips': {'front': {'id': 0}, 'back': {'id': 1}, 'left_repeater': {'id': 2}}},
                         {'clips': {'front': {'id': 3}, 'back': {'id': 4}}}]}

    def plan(self, *shots, **options):
        return editing.Plan(lambda i: io.BytesIO(data(self.CLIPS[i])), self.GROUP,
                            [dict(zip(('cam', 'a', 'b'), s)) for s in shots], **options)

    def test_same_format_is_copied(self):
        plan = self.plan(('back', 0, 0.5), ('left_repeater', 0.5, 1000), ('back', 0.5, 1000.25))
        self.assertEqual(plan.encoded, 0)
        self.assertEqual([[(p['clip'], p['first'], p['last']) for p in s] for s in plan.shots],
                         [[(1, 0, 18)], [(2, 18, 36)], [(1, 18, 36), (4, 0, 9)]])

    def test_only_smaller_pictures_are_encoded(self):
        plan = self.plan(('front', 0, 0.5), ('back', 0.25, 0.75))
        self.assertEqual([p['copy'] for p in plan.pieces()], [True, False])
        self.assertEqual((plan.width, plan.kept, round(plan.encoded, 2)), (64, ['front'], 0.5))
        # Encoding can start at any frame.
        self.assertEqual(plan.shots[1][0]['first'], 9)
        self.assertTrue(all(p['copy'] for p in self.plan(('front', 0, 0.5), ('back', 0, 0.5), separate=True).pieces()))
        self.assertFalse(any(p['copy'] for p in self.plan(('front', 0, 0.5), captions=True).pieces()))

    def test_nothing_is_shown_twice(self):
        # The second shot has to begin at the keyframe at 0.5 s, so the first one ends there.
        plan = self.plan(('back', 0, 0.75), ('left_repeater', 0.75, 1000))
        self.assertEqual([(p['first'], p['last']) for p in plan.pieces()], [(0, 18), (18, 36)])

    def test_wrong_shots(self):
        for shots in ([], [('front', 2, 1)], [('left_repeater', 0, 1001)], [('front', 5, 6)], [('front', 0, 3000)]):
            with self.assertRaises(editing.EditError):
                self.plan(*shots)


class FilmServerTest(test_dashclip.ServerTest):
    # Only the tests below, not the inherited ones.
    def setUp(self):
        super().setUp()
        for camera, name in (('front', 'cavlc'), ('back', 'small'), ('left_repeater', 'small')):
            self.put('SavedClips/2026-12-27_18-04-33/2026-12-27_18-04-08-%s.mp4' % camera, data(name))
        self.assertEqual(self.call('/api/open', {'path': self.root})[0], 200)
        self.wait('scan')
        self.body = {'lib': 1, 'group': 0, 'dest': self.dest, 'name': 'Film'}

    def shots(self, *cams):
        return [{'cam': c, 'a': 0, 'b': 0.5} for c in cams]

    def saved(self):
        job = self.wait('work')
        self.assertEqual((job.status, job.error), ('done', None))
        self.assertFalse([n for n in os.listdir(self.dest) if n.endswith('.part')])
        return job.result['files']

    def test_film_copies(self):
        body = dict(self.body, shots=self.shots('back', 'left_repeater'))
        for name in ('Film.mp4', 'Film (2).mp4'):
            self.assertEqual(self.call('/api/edit_save', body)[0], 200)
            self.assertEqual(self.saved(), [name])
        with open(os.path.join(self.dest, 'Film.mp4'), 'rb') as f:
            self.assertEqual(len(Clip(f).track.sizes), 36)

    def test_encoding_only_when_asked(self):
        body = dict(self.body, shots=self.shots('front', 'back'))
        plan = json.loads(self.call('/api/edit_plan', body)[1])
        self.assertAlmostEqual(plan['encoded'], 0.5, 2)
        self.assertEqual(self.call('/api/edit_save', body)[0], 400)
        self.assertEqual(self.call('/api/edit_save', dict(body, separate=True))[0], 200)
        self.assertEqual(self.saved(), ['Film - 01 front.mp4', 'Film - 02 back.mp4'])

    def upload(self, head, *samples):
        head = json.dumps(head).encode()
        request = urllib.request.Request(self.base + '/film', data=struct.pack('>I', len(head)) + head + b''.join(samples),
                                         headers={'X-Key': self.app.key})
        try:
            with urllib.request.build_opener(urllib.request.ProxyHandler({})).open(request, timeout=10) as r:
                return r.status
        except urllib.error.HTTPError as e:
            with e:
                return e.code

    def test_frames_from_the_window(self):
        self.assertEqual(self.upload({'piece': 0, 'frames': []}), 409)
        self.app.windows = 1
        body = dict(self.body, shots=self.shots('front', 'back'), encode=True)
        self.assertEqual(self.call('/api/edit_save', body)[0], 200)
        source = clip('cabac')
        part = frames(source, 0, 18)
        self.assertEqual(self.upload({'piece': 1, 'config': base64.b64encode(source.avcc).decode(), 'last': True,
                                      'frames': [[len(d), s, k] for d, s, k in part]}, *[d for d, _, _ in part]), 200)
        self.assertEqual(self.saved(), ['Film.mp4'])

    def test_closed_window_ends_the_film(self):
        self.call('/api/edit_save', dict(self.body, shots=self.shots('front', 'back'), encode=True))
        job = self.wait('work')
        self.assertEqual(job.status, 'error')
        self.assertEqual(os.listdir(self.dest), [])
        self.assertEqual(self.upload({'piece': 1, 'frames': []}), 409)

    def test_frames_for_the_window(self):
        info = json.loads(self.call('/api/edit_clip?lib=1&clip=%d' % self.clip_id('front'))[1])
        self.assertEqual((info['width'], len(info['times']), info['keys']), (64, 36, [0, 18]))
        status, body = self.call('/frames/1/%d/18/20' % self.clip_id('front'))
        expected = [f[0] for f in frames(clip('cavlc'), 18, 20)]
        self.assertEqual((status, body), (200, b''.join(struct.pack('>I', len(d)) + d for d in expected)))
        self.assertEqual(self.call('/frames/1/0/0/5', key='x')[0], 403)

    def clip_id(self, camera):
        return self.app.library.groups[0]['minutes'][0]['clips'][camera]['id']

    def test_update_notice(self):
        with mock.patch.object(update, 'latest', return_value=('99.0', 'https://github.com/x', '2026-12-29T20:37:02Z')) as latest:
            def answer():
                r = json.loads(self.call('/api/update')[1])
                return r['newer'], r['ahead'], r['notice']
            self.assertEqual(answer(), (True, False, True))
            self.call('/api/update_settings', {'skip': '99.0'})
            self.assertEqual(answer(), (True, False, False))
            self.app.newest = ('99.1', '', '')
            self.assertEqual(answer(), (True, False, True))
            self.app.newest = (server.__version__, '', '')
            self.assertEqual(answer(), (False, False, False))
            self.app.newest = ('0.1', '', '')
            self.assertEqual(answer(), (False, True, False))
            self.call('/api/update_settings', {'check': False})
            self.app.newest = None
            self.assertEqual(json.loads(self.call('/api/update')[1]), {})
            self.assertEqual(latest.call_count, 1)
        self.call('/api/update_settings', {'check': True})
        with mock.patch.object(update, 'latest', side_effect=OSError):
            self.assertEqual(self.call('/api/update'), (200, b'{}'))


for inherited in dir(test_dashclip.ServerTest):
    if inherited.startswith('test_'):
        setattr(FilmServerTest, inherited, None)


class UpdateTest(unittest.TestCase):
    def test_versions(self):
        for version, than, result in (('1.10.0', '1.9.0', True), ('v1.9.1', '1.9.0', True), ('1.9.0', '1.9.0', False), ('1.9', '1.9.0', False),
                                      ('1.8.9', '1.9.0', False), ('2.0', '1.9.9', True), ('nightly', '1.9.0', False), (None, '1.9.0', False)):
            self.assertIs(update.newer(version, than), result, version)

    def test_answer_from_github(self):
        for answer, result in ((b'{"tag_name": "v1.9.1", "published_at": "2026-12-29T20:37:02Z", "html_url": "https://example.com"}', '1.9.1'), (b'{}', None), (b'[]', None)):
            with mock.patch('urllib.request.urlopen', return_value=io.BytesIO(answer)):
                if result:
                    version, page, published = update.latest()
                    self.assertEqual(published[:10], '2026-12-29')
                    self.assertEqual(version, result)
                    self.assertTrue(page.startswith('https://github.com/audible7066/DashClip-Manager/releases/'))
                else:
                    with self.assertRaises((ValueError, AttributeError)):
                        update.latest()


class EncryptedFilmTest(Case):
    def test_encrypted_clips(self):
        try:
            crypto.extras.load_aes()
        except ImportError:
            self.skipTest('pycryptodome is not installed')
        path = self.put('a.mp4', fixtures.encrypt(data('small')))
        group = {'minutes': [{'clips': {'back': {'id': 0}}}]}
        shots = [{'cam': 'back', 'a': 0.5, 'b': 1000}]
        keys = crypto.KeyStore()
        with self.assertRaises(crypto.LockedError):
            editing.Plan(lambda i: keys.open(path), group, shots)
        keys._keys[path] = fixtures.KEY
        plan = editing.Plan(lambda i: keys.open(path), group, shots)
        result = editing.save(plan, self.dest, 'x', [0], lambda *a: None, lambda: False)
        with open(os.path.join(self.dest, result['files'][0]), 'rb') as f:
            self.assertEqual([x[0] for x in frames(Clip(f))], [x[0] for x in frames(clip('small'), 18)])
