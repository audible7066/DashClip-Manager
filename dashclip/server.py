"""The local server (127.0.0.1 only): interface, API and clip streaming."""

import datetime
import json
import mimetypes
import os
import re
import secrets
import struct
import threading
import time
import traceback
from concurrent.futures import ThreadPoolExecutor
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import parse_qs, urlsplit

from . import __version__, copying, crypto, deleting, editing, extras, i18n, mp4, system, teslalogin, update
from .archive import Archive
from .i18n import t
from .join import Clip
from .library import Library

STATIC = os.path.join(os.path.dirname(os.path.abspath(__file__)), 'static')
SETTINGS = os.path.join(system.data_dir(), 'settings.json')
KEYS = os.path.join(system.data_dir(), 'keys.bin')
ARCHIVE_INDEX = os.path.join(system.data_dir(), 'archive.json')
MAX_RECENT = 8
# Browsers open at most 6 connections per address, and 6 cameras can take them all.
# Clips therefore use separate ports and do not block the rest of the interface.
MEDIA_PORTS = 2


class ApiError(Exception):
    def __init__(self, status, message):
        super().__init__(message)
        self.status = status


class Job:
    def __init__(self, kind, fn):
        self.kind = kind
        self.phase, self.done, self.total = '', 0, 0
        self.status = 'running'
        self.error = self.result = None
        self.stop = threading.Event()
        self.started = time.time()
        threading.Thread(target=self._run, args=(fn,), daemon=True).start()

    def progress(self, phase, done, total):
        self.phase, self.done, self.total = phase, done, total

    def _run(self, fn):
        try:
            self.result = fn(self)
            self.status = 'done'
        except InterruptedError:
            self.status = 'cancelled'
        except Exception as e:
            if not isinstance(e, (copying.CopyError, crypto.LockedError, editing.EditError, OSError)):
                traceback.print_exc()
            self.error = str(e) or type(e).__name__
            self.status = 'error'

    def as_dict(self):
        return {'id': self.started, 'kind': self.kind, 'phase': self.phase, 'done': self.done, 'total': self.total,
                'status': self.status, 'error': self.error, 'result': self.result,
                'seconds': round(time.time() - self.started, 1) if self.status == 'running' else None}


class App:
    def __init__(self):
        self.key = secrets.token_urlsafe(24)
        self.lock = threading.Lock()
        self.library = None
        self.library_id = 0
        self.scan = self.work = self.login = None      # work: copying, deleting, downloading an add-on
        self.keys = crypto.KeyStore(KEYS)
        self.telemetry = Telemetry()
        self.render = None          # film being encoded by the window
        self.newest = None          # (version, page, date) from GitHub
        self.archive = Archive(ARCHIVE_INDEX)
        self.media_ports = []
        self.windows = 0            # open windows (/api/events connections)
        self.last_window = None     # when the last one was closed
        self.settings = {}
        try:
            with open(SETTINGS, encoding='utf-8') as f:
                self.settings = json.load(f)
        except (OSError, ValueError):
            pass
        i18n.use(self.settings.get('lang') or i18n.system_language())
        self.keys.remember(self.settings.get('remember_keys', False))

    def save_settings(self, **values):
        with self.lock:
            self.settings.update(values)
            try:
                os.makedirs(os.path.dirname(SETTINGS), exist_ok=True)
                with open(SETTINGS, 'w', encoding='utf-8') as f:
                    json.dump(self.settings, f, ensure_ascii=False, indent=1)
            except OSError:
                pass

    def current(self, library_id):
        if self.library is None or int(library_id) != self.library_id:
            raise ApiError(404, t('This source is no longer open.'))
        return self.library

    def clip(self, library_id, clip_id):
        clips = self.current(library_id).clips
        if not 0 <= int(clip_id) < len(clips):
            raise ApiError(404, t('No such clip.'))
        return clips[int(clip_id)]

    def group(self, library_id, group_id):
        groups = self.current(library_id).groups
        if not 0 <= int(group_id) < len(groups):
            raise ApiError(404, t('No such recording.'))
        return groups[int(group_id)]

    # --- API ---------------------------------------------------------------

    def get_state(self, q):
        recent = [p for p in self.settings.get('recent', []) if os.path.isdir(p)]
        return {'media_ports': self.media_ports, 'dest': self.settings.get('dest', ''), 'recent': recent,
                'library_id': self.library_id if self.library else None, 'signed_in': self.keys.signed_in,
                'can_decrypt': self._can_decrypt(), 'can_remember': system.WINDOWS, 'remember': self.settings.get('remember_keys', True),
                'saved_keys': self.keys.saved,
                'version': __version__, 'check_updates': self.settings.get('check_updates', True),
                'aes': extras.has_aes(), 'lang': i18n.language()}

    def get_update(self, q):
        """The newest version on GitHub. Without a connection: nothing."""
        if not self.settings.get('check_updates', True):
            return {}
        try:
            self.newest = self.newest or update.latest()
        except (OSError, ValueError, AttributeError):
            return {}
        version, page, published = self.newest
        newer = update.newer(version)
        return {'version': version, 'page': page, 'published': published, 'newer': newer,
                'ahead': update.newer(__version__, version), 'notice': newer and version != self.settings.get('skip_version')}

    def post_update_settings(self, body):
        if 'check' in body:
            self.save_settings(check_updates=bool(body['check']))
        if 'skip' in body:
            self.save_settings(skip_version=str(body['skip'])[:40])
        return {}

    def get_drives(self, q):
        return system.list_drives()

    def get_library(self, q):
        if self.library is None:
            raise ApiError(404, t('Nothing is open.'))
        return dict(self.library.as_dict(), id=self.library_id)

    def get_free(self, q):
        path = q.get('path', '')
        return {'free': copying.free_space(path) if os.path.isabs(path) else None}

    def get_drive_space(self, q):
        """Space on the USB drive the recordings are read from; empty for a folder on the computer."""
        root = self.current(q['lib']).root
        for drive in system.list_drives():
            if drive['tesla'] and copying.inside(root, os.path.dirname(drive['path'])):
                return {'free': drive['free'], 'total': drive['total']}
        return {}

    def get_probe(self, q):
        """State and duration of every minute of a recording (from one camera)."""
        lib = self.current(q['lib'])
        group = self.group(q['lib'], q['group'])

        def one(minute):
            result = {'state': 'broken'}
            for clip in minute['clips'].values():
                result = self._state(lib.clips[clip['id']]['path'], True)
                if result['state'] in ('ok', 'encrypted'):
                    break
            return result
        with ThreadPoolExecutor(4) as pool:
            return list(pool.map(one, group['minutes']))

    def _state(self, path, waiting_is_ok=False):
        """waiting_is_ok: do not fetch a key just to find out how long a clip is."""
        try:
            if not waiting_is_ok and self._can_decrypt() and not self.keys.has_key(path):
                try:
                    self.keys.ensure([path])
                except crypto.LockedError:
                    pass
            if crypto.encrypted_size(path) is not None and not self.keys.has_key(path):
                return {'state': 'ok' if waiting_is_ok and self._can_decrypt() else 'encrypted'}
            with self.keys.open(path) as f:
                return {'state': 'ok', 'duration': round(mp4.duration(f), 3)}
        except OSError:
            return {'state': 'missing'}
        except (ValueError, struct.error, IndexError):
            return {'state': 'broken'}

    def _can_decrypt(self):
        return self.keys.usable and extras.has_aes()

    def get_clip_state(self, q):
        """Why the browser cannot play a clip."""
        path = self.clip(q['lib'], q['clip'])['path']
        result = self._state(path)
        if result['state'] == 'encrypted' and self._can_decrypt():
            try:
                self.keys.open(path).close()
            except crypto.LockedError as e:
                result['error'] = str(e)
        return result

    def open_clip(self, library_id, clip_id, ahead=2):
        """A clip ready to play. Fetches the keys for this minute and the next ones."""
        lib = self.current(library_id)
        clip = self.clip(library_id, clip_id)
        if self._can_decrypt() and not self.keys.has_key(clip['path']) and crypto.encrypted_size(clip['path']) is not None:
            group, minute = clip['at']
            near = lib.groups[group]['minutes'][minute:minute + 1 + ahead] if ahead else []
            paths = [clip['path']] + [lib.clips[c['id']]['path'] for m in near for c in m['clips'].values()]
            try:
                self.keys.ensure(paths)
            except crypto.LockedError:
                if not self.keys.has_key(clip['path']):
                    raise
        return self.keys.open(clip['path'])

    def get_keyframes(self, q):
        try:
            with self.open_clip(q['lib'], q['clip']) as f:
                return mp4.keyframe_times(f)
        except Exception:
            return []

    def get_frames(self, q):
        try:
            with self.open_clip(q['lib'], q['clip']) as f:
                return mp4.frame_times(f)
        except Exception:
            return []

    def get_telemetry(self, q):
        path = self.clip(q['lib'], q['clip'])['path']
        try:
            data = self.telemetry.get(path, lambda: self.open_clip(q['lib'], q['clip']))
        except Exception:
            data = None
        if data is None:
            raise ApiError(404, t('This clip has no driving data.'))
        return data

    def post_open(self, body):
        path = (body.get('path') or '').strip().strip('"')
        if not path or not os.path.isdir(path):
            raise ApiError(400, t('No such folder: %s') % (path or t('(empty path)')))
        path = os.path.abspath(path)
        if self.scan and self.scan.status == 'running':
            self.scan.stop.set()

        def run(job):
            lib = Library(path, self.keys.open).scan(job.progress, job.stop.is_set)
            self._unlock_events(lib, job.stop.is_set)
            if not lib.groups:
                raise OSError(t('There are no Tesla recordings in this folder: %s') % path)
            with self.lock:
                if job.stop.is_set():
                    raise InterruptedError
                self.library = lib
                self.library_id += 1
            recent = [p for p in self.settings.get('recent', []) if os.path.normcase(p) != os.path.normcase(path)]
            self.save_settings(recent=([path] + recent)[:MAX_RECENT])
            return {'library_id': self.library_id}
        self.scan = Job('scan', run)
        return self.scan.as_dict()

    def _unlock_events(self, lib, cancelled):
        """The car encrypts event descriptions and thumbnails just like clips."""
        files = lib.event_files()
        if files and self._can_decrypt():
            try:
                self.keys.ensure(files, cancelled)
            except crypto.LockedError:
                return
            lib.refresh_events()

    def _start_work(self, kind, fn):
        with self.lock:
            if self.work and self.work.status == 'running':
                raise ApiError(409, t('Wait until the previous operation has finished.'))
            self.work = Job(kind, fn)
        return self.work.as_dict()

    def _selected(self, body):
        lib = self.current(body['lib'])
        ids = {int(i) for i in body['clips']}
        if not ids or min(ids) < 0 or max(ids) >= len(lib.clips):
            raise ApiError(400, t('No clips selected.'))
        return lib, ids

    def post_language(self, body):
        i18n.use(str(body.get('lang')))
        self.save_settings(lang=i18n.language())
        return {}

    def post_forget(self, body):
        self.save_settings(recent=[p for p in self.settings.get('recent', []) if p != body.get('path')])
        return {}

    def post_pick(self, body):
        try:
            return {'path': system.pick_folder(str(body.get('title') or ''), str(body.get('initial') or ''))}
        except OSError as e:
            raise ApiError(500, str(e))

    def post_copy(self, body):
        cuts = [(int(i), float(a), None if b is None else float(b)) for i, a, b in body.get('cuts') or []]
        if any(not (0 <= a < (1000 if b is None else b)) for _, a, b in cuts):
            raise ApiError(400, t('Invalid selection.'))
        lib, _ = self._selected(dict(body, clips=body['clips'] + [c[0] for c in cuts]))
        ids = {int(i) for i in body['clips']}
        decrypt = bool(body.get('decrypt'))
        if decrypt and not self._can_decrypt():
            raise ApiError(400, t('Sign in to Tesla to decrypt the recordings.'))
        strip = bool(body.get('strip'))
        dest = (body.get('dest') or '').strip().strip('"')
        try:
            copying.check_destination(dest, _teslacam_dirs(lib.root))
        except copying.CopyError as e:
            raise ApiError(400, str(e))
        dest = os.path.abspath(dest)
        files = lib.files_for(ids, cuts)
        result = self._start_work('copy', lambda job: self._save_files(job, files, dest, decrypt, strip))
        self.save_settings(dest=dest)
        return result

    def _save_files(self, job, files, dest, decrypt, strip=False):
        try:
            return copying.copy_files(files, dest, job.progress, job.stop.is_set, self.keys, decrypt, self.archive.add, strip)
        finally:
            if self.archive.folder:
                self.archive.save()

    # --- films from several cameras --------------------------------------------

    def _plan(self, body, separate=False):
        lib = body['lib']
        group = self.group(lib, body['group'])
        try:
            return group, editing.Plan(lambda clip: self.open_clip(lib, clip, 0), group, body['shots'],
                                       bool(body.get('captions')) and not separate, separate)
        except (editing.EditError, crypto.LockedError) as e:
            raise ApiError(400, str(e))
        except OSError:
            raise ApiError(400, t('Cannot read the file. Is the USB drive connected?'))
        except (ValueError, struct.error, IndexError) as e:
            raise ApiError(400, t('This clip cannot be used: %s') % e)

    def post_edit_plan(self, body):
        return self._plan(body)[1].as_dict()

    def post_edit_save(self, body):
        separate = bool(body.get('separate'))
        group, plan = self._plan(body, separate)
        if plan.encoded and not body.get('encode'):
            raise ApiError(400, t('This film cannot be saved without encoding it again.'))
        dest = (body.get('dest') or '').strip().strip('"')
        try:
            copying.check_destination(dest, _teslacam_dirs(self.current(body['lib']).root))
        except copying.CopyError as e:
            raise ApiError(400, str(e))
        dest = os.path.abspath(dest)
        created = [datetime.datetime.fromisoformat(group['minutes'][s[0]['minute']]['start']).timestamp() + s[0]['start']
                   for s in plan.shots]
        render = editing.Render(lambda: self.windows > 0) if plan.encoded else None
        name = editing.file_name(str(body.get('name') or ''))
        job = self._start_work('edit', lambda job: editing.save(plan, dest, name, created, job.progress, job.stop.is_set, render, separate,
                                                                             bool(body.get('strip'))))
        self.render = render
        self.save_settings(dest=dest)
        return dict(plan.as_dict(), job=job['id'])

    def get_edit_clip(self, q):
        """What the browser needs to decode a clip."""
        with self.open_clip(q['lib'], q['clip'], 0) as f:
            clip = Clip(f)
            track = clip.track
            return {'width': clip.width, 'height': clip.height, 'config': clip.avcc.hex(), 'keys': track.keys,
                    'times': track.times, 'seconds': [d / track.scale for d in track.deltas]}

    def edit_frames(self, library_id, clip_id, first, last):
        """Frames as they are in the clip, each after its length."""
        with self.open_clip(library_id, clip_id, 0) as f:
            clip = Clip(f)
            last = min(last, first + 120, len(clip.track.sizes))
            return b''.join(struct.pack('>I', len(d)) + d for d in clip.read(max(0, first), last))

    # --- archive -------------------------------------------------------------

    def get_archive(self, q):
        """The archive and which clips of the open source are in it (according to the index)."""
        archive = self.archive
        lib = self.library
        return {'folder': archive.folder, 'available': archive.available(), 'updated': archive.updated, 'count': archive.count(),
                'size': archive.size(), 'free': copying.free_space(archive.folder) if archive.available() else None,
                'itself': bool(lib) and archive.covers(lib.root), 'clips': archive.matches(lib) if lib else []}

    def post_archive_folder(self, body):
        folder = (body.get('folder') or '').strip().strip('"')
        if not os.path.isabs(folder) or not os.path.isdir(folder):
            raise ApiError(400, t('No such folder: %s') % (folder or t('(empty path)')))
        folder = os.path.abspath(folder)
        for drive in system.list_drives():
            if drive['tesla'] and drive['removable'] and copying.inside(folder, os.path.dirname(drive['path'])):
                raise ApiError(400, t('This folder is on the USB drive from the car. Choose a folder on the computer.'))
        return self._start_work('index', lambda job: self._index(job, folder))

    def post_archive_refresh(self, body):
        if not self.archive.available():
            raise ApiError(400, t('The archive folder is not available.'))
        return self._start_work('index', lambda job: self._index(job, self.archive.folder))

    def _index(self, job, folder):
        self.archive.use(folder)
        self.archive.scan(job.progress, job.stop.is_set)
        return {'count': self.archive.count()}

    def post_archive_add(self, body):
        lib, ids = self._selected(body)
        decrypt = bool(body.get('decrypt'))
        if decrypt and not self._can_decrypt():
            raise ApiError(400, t('Sign in to Tesla to decrypt the recordings.'))
        folder = self.archive.folder
        if not self.archive.available():
            raise ApiError(400, t('The archive folder is not available.'))
        try:
            copying.check_destination(folder, _teslacam_dirs(lib.root))
        except copying.CopyError as e:
            raise ApiError(400, str(e))
        # A folder that contains the archive also lists what is already in it.
        ids = {i for i in ids if not copying.inside(lib.clips[i]['path'], folder)}
        if not ids:
            raise ApiError(400, t('These recordings are already in the archive.'))
        files = lib.files_for(ids)
        return self._start_work('archive', lambda job: self._save_files(job, files, folder, decrypt))

    def post_archive_check(self, body):
        """-> which of the clips really have another copy in the archive"""
        lib, ids = self._selected(body)
        if not self.archive.available() or self.archive.covers(lib.root):
            return {'clips': []}
        ids = sorted(ids)
        with ThreadPoolExecutor(4) as pool:
            found = list(pool.map(lambda i: self.archive.verify(lib.clips[i], self.keys.open), ids))
        return {'clips': [i for i, ok in zip(ids, found) if ok]}

    def get_delete_info(self, q):
        return {'permanent': deleting.is_permanent(self.current(q['lib']).root)}

    def post_delete(self, body):
        lib, ids = self._selected(body)
        permanent = deleting.is_permanent(lib.root)
        # The confirmation must have shown the same number of files and the same way of deleting.
        if body.get('confirmed') != len(ids) or body.get('permanent') is not permanent:
            raise ApiError(409, t('Please confirm deleting again.'))
        def run(job):
            result = deleting.delete(lib, ids, permanent, job.progress, job.stop.is_set, self.archive.forget)
            if self.archive.folder:
                self.archive.save()
            result['empty'] = result['deleted'] == len(lib.clips)
            if result['empty'] and self.library is lib:
                self.library = None
            return result
        return self._start_work('delete', run)

    def post_install(self, body):
        name = body['name']
        if name not in extras.PACKAGES:
            raise ApiError(400, t('Unknown add-on.'))
        return self._start_work('install', lambda job: extras.install(name, job.progress, job.stop.is_set))

    def _signed_in(self, job):
        if self.library:
            self._unlock_events(self.library, job.stop.is_set)
        return {}

    def post_login(self, body):
        if not extras.has_aes():
            raise ApiError(400, t('Download the decryption add-on first.'))
        if self.login and self.login.status == 'running':
            raise ApiError(409, t('The sign-in window is already open.'))
        sample = None
        if self.library:
            sample = next((self.library.clips[c['id']]['path'] for g in self.library.groups for m in g['minutes']
                           for c in m['clips'].values() if c['encrypted']), None)

        self._set_remember(body)

        def run(job):
            self.keys.sign_in(teslalogin.sign_in(sample, job.progress, job.stop.is_set))
            return self._signed_in(job)
        self.login = Job('login', run)
        return self.login.as_dict()

    def _set_remember(self, body):
        on = bool(body.get('remember')) and system.WINDOWS
        self.save_settings(remember_keys=on)
        self.keys.remember(on)

    def post_token(self, body):
        self._set_remember(body)
        try:
            self.keys.sign_in(str(body.get('token') or ''))
        except ValueError as e:
            raise ApiError(400, str(e))
        self.login = Job('login', self._signed_in)
        return {}

    def post_logout(self, body):
        self.keys.sign_out()
        self.keys.remember(False)
        self.telemetry.clear()
        teslalogin.forget()
        return {}

    def post_cancel(self, body):
        job = {'scan': self.scan, 'work': self.work, 'login': self.login}.get(body.get('job'))
        if job:
            job.stop.set()
        return {}

    def post_reveal(self, body):
        path = body.get('path') or ''
        if not os.path.isdir(path):
            raise ApiError(404, t('No such folder: %s') % path)
        system.open_folder(path)
        return {}

    def jobs(self):
        return {name: job.as_dict() if job else None
                for name, job in (('scan', self.scan), ('work', self.work), ('login', self.login))}

    def idle(self, seconds):
        """Whether the window has been closed for that long and nothing is running."""
        busy = any(job and job.status == 'running' for job in (self.work, self.login))
        return (self.windows == 0 and self.last_window is not None and not busy
                and time.monotonic() - self.last_window > seconds)


def _teslacam_dirs(root):
    """The original TeslaCam folder, which must not be copied into."""
    dirs = []
    path = root
    while True:
        if os.path.basename(path).lower() == 'teslacam':
            dirs.append(path)
        parent = os.path.dirname(path)
        if parent == path:
            break
        path = parent
    if os.path.isdir(os.path.join(root, 'TeslaCam')):
        dirs.append(os.path.join(root, 'TeslaCam'))
    return dirs


class Telemetry:
    """Driving data of recently watched clips."""

    def __init__(self, limit=16):
        self.limit, self.items = limit, {}

    def get(self, path, opener):
        key = path, os.path.getmtime(path)
        if key not in self.items:
            with opener() as f:
                data = mp4.read_telemetry(f)
            while len(self.items) >= self.limit:
                self.items.pop(next(iter(self.items)), None)
            self.items[key] = data if any(v is not None for v in data['version']) else None
        return self.items.get(key)

    def clear(self):
        self.items.clear()


class Handler(BaseHTTPRequestHandler):
    protocol_version = 'HTTP/1.1'
    app = None

    def log_message(self, *args):
        pass

    def _allowed(self, query):
        # Other web pages must not be able to control the program, hence the random key.
        host = (self.headers.get('Host') or '').rsplit(':', 1)[0]
        key = self.headers.get('X-Key') or query.get('k') or ''
        return host == '127.0.0.1' and secrets.compare_digest(key.encode(), self.app.key.encode())

    def _json(self, data, status=200):
        self._send(json.dumps(data, ensure_ascii=False, separators=(',', ':')).encode('utf-8'), 'application/json', status)

    def _send(self, body, mime, status=200):
        self.send_response(status)
        self.send_header('Content-Type', mime + '; charset=utf-8')
        self.send_header('Content-Length', str(len(body)))
        self.send_header('Cache-Control', 'no-store')
        self.end_headers()
        self.wfile.write(body)

    def _handle(self, method):
        url = urlsplit(self.path)
        query = {k: v[-1] for k, v in parse_qs(url.query).items()}
        path = url.path
        body = {}
        if method == 'post':
            raw = self.rfile.read(int(self.headers.get('Content-Length') or 0))
        try:
            if method == 'get' and path in ('/app.js', '/editor.js', '/style.css', '/pl.json'):
                return self._file(os.path.join(STATIC, path[1:]))
            if not self._allowed(query):
                raise ApiError(403, t('Access denied.'))
            if method == 'post' and path == '/film':
                if not self.app.render or not self.app.render.receive(raw):
                    raise ApiError(409, t('Saving the film has been stopped.'))
                return self._json({})
            if method == 'post':
                body = json.loads(raw or b'{}')
            if method == 'get' and path == '/':
                # The right language from the first moment, or the browser offers to translate the page.
                with open(os.path.join(STATIC, 'index.html'), encoding='utf-8') as f:
                    page = f.read().replace('<html lang="en"', '<html lang="%s"' % i18n.language(), 1)
                return self._send(page.encode('utf-8'), 'text/html')
            if method == 'get' and path == '/api/events':
                return self._events()
            m = re.fullmatch(r'/frames/(\d+)/(\d+)/(\d+)/(\d+)', path)
            if m and method == 'get':
                return self._send(self.app.edit_frames(m.group(1), m.group(2), int(m.group(3)), int(m.group(4))), 'application/octet-stream')
            m = re.fullmatch(r'/(clip|thumb)/(\d+)/(\d+)', path)
            if m and method == 'get':
                if m.group(1) == 'clip':
                    return self._file(m.group(0), 'video/mp4', lambda _: self.app.open_clip(m.group(2), m.group(3), 0 if query.get('one') else 2))
                for extra in self.app.group(m.group(2), m.group(3))['extras']:
                    if extra['name'].lower() == 'thumb.png':
                        return self._file(extra['path'], 'image/png', self.app.keys.open)
                raise ApiError(404, t('No thumbnail.'))
            action = getattr(self.app, '%s_%s' % (method, path[5:]), None) if path.startswith('/api/') else None
            if action is None:
                raise ApiError(404, t('Not found.'))
            self._json(action(query if method == 'get' else body))
        except ApiError as e:
            self._json({'error': str(e)}, e.status)
        except crypto.LockedError as e:
            self._json({'error': str(e)}, 423)
        except (KeyError, ValueError, TypeError, struct.error):
            self._json({'error': t('Invalid request.')}, 400)

    def _guard(self, method):
        try:
            self._handle(method)
        except (ConnectionError, TimeoutError):
            self.close_connection = True       # the browser drops the download on every seek
        except OSError:
            self.close_connection = True       # the USB drive was removed during playback

    def do_GET(self):
        self._guard('get')

    def do_POST(self):
        self._guard('post')

    def _file(self, path, mime=None, opener=lambda path: open(path, 'rb')):
        mime = mime or (mimetypes.guess_type(path)[0] or 'application/octet-stream')
        if path.endswith('.js'):
            mime = 'text/javascript'            # the Windows registry may say text/plain here
        elif path.endswith('.css'):
            mime = 'text/css'
        try:
            f = opener(path)
        except OSError:
            raise ApiError(404, t('Cannot read the file.'))
        except (crypto.LockedError, ValueError) as e:
            raise ApiError(423, str(e))
        with f:
            size = f.seek(0, os.SEEK_END)
            start, end = 0, size - 1
            m = re.fullmatch(r'bytes=(\d*)-(\d*)', self.headers.get('Range') or '')
            partial = bool(m and (m.group(1) or m.group(2)))
            if partial:
                if m.group(1):
                    start = int(m.group(1))
                    end = min(int(m.group(2)), end) if m.group(2) else end
                else:
                    start = max(0, size - int(m.group(2)))
                if start > end:
                    self.send_response(416)
                    self.send_header('Content-Range', 'bytes */%d' % size)
                    self.send_header('Content-Length', '0')
                    self.end_headers()
                    return
            self.send_response(206 if partial else 200)
            self.send_header('Content-Type', mime + ('; charset=utf-8' if mime.startswith('text/') else ''))
            self.send_header('Content-Length', str(end - start + 1))
            self.send_header('Accept-Ranges', 'bytes')
            self.send_header('Cache-Control', 'no-cache' if mime.startswith('text/') else 'private, max-age=600')
            if partial:
                self.send_header('Content-Range', 'bytes %d-%d/%d' % (start, end, size))
            self.end_headers()
            f.seek(start)
            left = end - start + 1
            while left > 0:
                data = f.read(min(1 << 18, left))
                if not data:
                    self.close_connection = True
                    break
                self.wfile.write(data)
                left -= len(data)

    def _events(self):
        """Live progress. An open connection also means that the window is open."""
        app = self.app
        self.close_connection = True
        with app.lock:
            app.windows += 1
        try:
            self.send_response(200)
            self.send_header('Content-Type', 'text/event-stream; charset=utf-8')
            self.send_header('Cache-Control', 'no-store')
            self.send_header('Connection', 'close')
            self.end_headers()
            last, sent = None, 0
            while True:
                data = json.dumps(app.jobs(), ensure_ascii=False)
                now = time.monotonic()
                if data != last or now - sent > 2:
                    self.wfile.write(('data: %s\n\n' % data).encode('utf-8') if data != last else b': ok\n\n')
                    self.wfile.flush()
                    last, sent = data, now
                time.sleep(0.25)
        finally:
            with app.lock:
                app.windows -= 1
                app.last_window = time.monotonic()


class Server(ThreadingHTTPServer):
    daemon_threads = True
    allow_reuse_address = False
    request_queue_size = 64

    def handle_error(self, request, client_address):
        pass


def start(port=0):
    """-> (App, address of the window)"""
    app = App()
    handler = type('AppHandler', (Handler,), {'app': app})
    servers = [Server(('127.0.0.1', port if i == 0 else 0), handler) for i in range(1 + MEDIA_PORTS)]
    app.media_ports = [s.server_address[1] for s in servers[1:]]
    for s in servers:
        threading.Thread(target=s.serve_forever, daemon=True).start()
    return app, 'http://127.0.0.1:%d/?k=%s' % (servers[0].server_address[1], app.key)
