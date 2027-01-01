"""Films put together from shots of different cameras.

A shot is part of a recording from one camera. It can span several minutes, so it consists of pieces of clips.
Pieces are copied unchanged if possible. The others are decoded and encoded by the browser window, which sends
the finished frames back (Render)."""

import base64
import json
import os
import queue
import re
import struct
import time

from . import copying
from .i18n import t
from .join import Clip, Film

MINUTE = 1000       # positions in a recording are minute * 1000 + second, as in static/app.js
SAME = 0.02         # seconds
QUIET = 120         # give up if the window sends nothing for so long
MAC_EPOCH = 2082844800


class EditError(Exception):
    pass


def expand(group, shots):
    """-> for every shot a list of pieces: clip id, start and end in seconds (end None = to the end of the clip)"""
    out = []
    for shot in shots:
        cam, a, b = str(shot['cam']), float(shot['a']), float(shot['b'])
        if not 0 <= a < b <= len(group['minutes']) * MINUTE:
            raise EditError(t('Invalid selection.'))
        pieces = []
        for i in range(int(a // MINUTE), len(group['minutes'])):
            if i * MINUTE >= b:
                break
            clip = group['minutes'][i]['clips'].get(cam)
            if not clip:
                raise EditError(t('One of the shots has no recording from its camera.'))
            end = b - i * MINUTE
            pieces.append({'clip': clip['id'], 'cam': cam, 'minute': i, 'start': max(0.0, a - i * MINUTE),
                           'end': None if end >= MINUTE else end})
        out.append(pieces)
    return out


class Plan:
    def __init__(self, open_clip, group, shots, captions=False, separate=False):
        """open_clip(clip id) -> file"""
        self.open_clip = open_clip
        self.shots = expand(group, shots)
        info = {}
        for piece in self.pieces():
            if piece['clip'] not in info:
                with open_clip(piece['clip']) as f:
                    clip = Clip(f)
                    clip.f = None
                    info[piece['clip']] = clip
        # The end of a selection can lie past the end of a shorter clip.
        self.shots = [[p for p in pieces if p['start'] < info[p['clip']].duration - 0.01] for pieces in self.shots]
        if not self.shots or not all(self.shots):
            raise EditError(t('One of the shots is empty.'))
        self.base = None if separate else self._choose_format(info)
        for pieces in self.shots:
            base = info[pieces[0]['clip']].format if separate else self.base
            for p in pieces:
                p['copy'] = not captions and info[p['clip']].format == base
        self._find_frames(info, separate)
        self.width, self.height = (0, 0) if separate else self.base[:2]
        self.seconds = sum(p['seconds'] for p in self.pieces())
        self.encoded = sum(p['seconds'] for p in self.pieces() if not p['copy'])
        self.kept = sorted({p['cam'] for p in self.pieces() if p['copy']})
        self.size = sum(p['size'] for p in self.pieces())

    def pieces(self):
        return [p for pieces in self.shots for p in pieces]

    def _choose_format(self, info):
        """The largest picture; among equal ones the format of the longest part of the film."""
        lengths = {}
        for p in self.pieces():
            clip = info[p['clip']]
            seconds = (clip.duration if p['end'] is None else min(p['end'], clip.duration)) - p['start']
            lengths[clip.format] = lengths.get(clip.format, 0) + seconds
        return max(lengths, key=lambda f: (f[0] * f[1], lengths[f]))

    def _find_frames(self, info, separate):
        """Copied pieces have to begin with a keyframe, up to half a second early. If the previous shot ends exactly
        where this one was to begin, it ends earlier by the same time, so nothing is shown twice."""
        before = None
        for pieces in self.shots:
            p = pieces[0]
            clip = info[p['clip']]
            wanted = p['start']
            if p['copy'] and p['start']:
                p['first'] = clip.key_before(p['start'])
                p['start'] = clip.track.times[p['first']]
            else:
                p['first'] = clip.end_index(p['start'])
            if (before and not separate and before['minute'] == p['minute'] and before['end'] is not None
                    and abs(before['end'] - wanted) < SAME and p['start'] > before['start'] + 0.1):
                before['end'] = p['start']
            for p in pieces[1:]:
                p['first'] = 0
            before = pieces[-1]
        for p in self.pieces():
            clip = info[p['clip']]
            p['last'] = max(p['first'] + 1, clip.end_index(p['end']))
            p['seconds'] = sum(clip.track.deltas[p['first']:p['last']]) / clip.track.scale
            p['size'] = sum(clip.track.sizes[p['first']:p['last']])

    def as_dict(self):
        keep = ('clip', 'cam', 'minute', 'start', 'seconds', 'first', 'last', 'copy')
        return {'shots': [[{k: p[k] for k in keep} for p in pieces] for pieces in self.shots], 'seconds': self.seconds,
                'encoded': self.encoded, 'size': self.size, 'width': self.width, 'height': self.height, 'kept': self.kept}


class Render:
    """Encoded frames on their way from the browser window to the file, piece by piece."""

    def __init__(self, window_open):
        self.window_open = window_open
        self.queue = queue.Queue(4)         # the browser waits when the disk is slower
        self.closed = False

    def receive(self, body):
        """Header length, JSON header {piece, config, frames: [[size, seconds, key]], last}, frame data."""
        size, = struct.unpack_from('>I', body)
        head = json.loads(body[4:4 + size])
        data, at, frames = memoryview(body)[4 + size:], 0, []
        for length, seconds, key in head['frames']:
            frames.append((bytes(data[at:at + int(length)]), float(seconds), bool(key)))
            at += int(length)
        if at != len(data) or any(not 0 <= f[1] < 60 for f in frames):
            raise ValueError
        message = int(head['piece']), base64.b64decode(head.get('config') or ''), frames, bool(head.get('last'))
        while not self.closed:
            try:
                self.queue.put(message, timeout=0.5)
                return True
            except queue.Full:
                pass
        return False

    def messages(self, piece, cancelled):
        heard = time.monotonic()
        while True:
            if cancelled():
                raise InterruptedError
            try:
                number, config, frames, last = self.queue.get(timeout=0.5)
            except queue.Empty:
                if not self.window_open() or time.monotonic() - heard > QUIET:
                    raise EditError(t('The window stopped sending the film.'))
                continue
            heard = time.monotonic()
            if number != piece:
                raise EditError(t('The window stopped sending the film.'))
            yield config, frames
            if last:
                return


def file_name(text):
    name = re.sub(r'[<>:"/\\|?*\s\x00-\x1f]+', ' ', text or '').strip(' .')
    name = re.sub(r'\.mp4$', '', name, flags=re.I).strip(' .')
    if re.fullmatch(r'(con|prn|aux|nul|com\d|lpt\d)(\..*)?', name, re.I):
        name = '_' + name
    return name[:120] or 'DashClip'


def _free_name(folder, name):
    n, path = 1, os.path.join(folder, name + '.mp4')
    while os.path.exists(path) or os.path.exists(path + '.part'):
        n += 1
        path = os.path.join(folder, '%s (%d).mp4' % (name, n))
    return path


def save(plan, folder, name, created, progress, cancelled, render=None, separate=False, strip=False):
    """created: for every shot the time it was recorded, in seconds since 1970"""
    free = copying.free_space(folder)
    if free is not None and plan.size * (1 if separate or not plan.encoded else 3) > free:
        raise EditError(t('Not enough free space in this folder.'))
    os.makedirs(folder, exist_ok=True)
    total, done = plan.seconds, [0.0]
    films = [[(n, pieces)] for n, pieces in enumerate(plan.shots)] if separate else [list(enumerate(plan.shots))]
    paths = []
    number, avcc = 0, b''
    try:
        for film_number, shots in enumerate(films):
            title = name if not separate else '%s - %02d %s' % (name, film_number + 1, shots[0][1][0]['cam'])
            path = _free_name(folder, title)
            part = path + '.part'
            paths.append(path)
            with open(part, 'w+b') as out:
                film = Film(out, int(created[shots[0][0]] + MAC_EPOCH), strip)
                for _, pieces in shots:
                    for p in pieces:
                        label = t('Shot %d of %d') % (([p in s for s in plan.shots]).index(True) + 1, len(plan.shots))
                        progress(label, round(done[0] * 1000), round(total * 1000))
                        if p['copy']:
                            step = p['seconds'] / p['size']
                            count = [0]

                            def add(n, p=p, step=step, count=count):
                                count[0] += n
                                progress(label, round((done[0] + count[0] * step) * 1000), round(total * 1000))
                            with plan.open_clip(p['clip']) as f:
                                film.copy(Clip(f), p['first'], p['last'], add, cancelled)
                        else:
                            sent = 0.0
                            for config, frames in render.messages(number, cancelled):
                                if config:
                                    avcc = config
                                film.encode(plan.width, plan.height, avcc, frames)
                                sent += sum(f[1] for f in frames)
                                progress(label, round((done[0] + sent) * 1000), round(total * 1000))
                            if abs(sent - p['seconds']) > 0.2:
                                raise EditError(t('The browser did not encode all frames.'))
                        done[0] += p['seconds']
                        number += 1
                film.finish()
            os.replace(part, path)
    except BaseException:
        if render:
            render.closed = True
        if paths:
            copying._remove(paths[-1] + '.part')
        raise
    return {'dest': folder, 'files': [os.path.basename(p) for p in paths], 'size': sum(os.path.getsize(p) for p in paths)}
