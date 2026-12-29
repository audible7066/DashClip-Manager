"""Cut a part out of an MP4 clip without re-encoding.

Frames are copied unchanged, so quality and driving data are kept. The part has to begin with a
keyframe, so it starts up to about half a second before the chosen point."""

import struct

from .i18n import t
from .mp4 import boxes, findBox

CHUNK = 4 << 20
EPS = 0.001


def _box(kind, *parts):
    data = b''.join(parts)
    return struct.pack('>I4s', len(data) + 8, kind) + data


def _full(kind, *parts):
    return _box(kind, b'\0\0\0\0', *parts)


def _runs(values):
    """[5, 5, 7] -> [(2, 5), (1, 7)]"""
    out = []
    for v in values:
        if out and out[-1][1] == v:
            out[-1][0] += 1
        else:
            out.append([1, v])
    return out


class _Track:
    def __init__(self, f, start, end):
        self.f, self.start, self.end = f, start, end
        self.kind = self._read([b'mdia', b'hdlr'])[8:12]
        mdhd = self._read([b'mdia', b'mdhd'])
        self.scale, = struct.unpack_from('>I', mdhd, 20 if mdhd[0] == 1 else 12)
        sizes = self._read(self._stbl(b'stsz'))
        fixed, count = struct.unpack_from('>II', sizes, 4)
        self.sizes = [fixed] * count if fixed else list(struct.unpack_from('>%dI' % count, sizes, 12))
        self.deltas = [d for n, d in self._table(b'stts', '>II') for _ in range(n)][:count]
        self.deltas += [self.deltas[-1] if self.deltas else 0] * (count - len(self.deltas))
        self.times = []
        t = 0
        for d in self.deltas:
            self.times.append(t / self.scale)
            t += d
        self.shifts = [s for n, s in self._table(b'ctts', '>Ii') for _ in range(n)]
        keys = self._table(b'stss', '>I')
        self.keys = [k - 1 for k, in keys] if keys else list(range(count))
        self.offsets = self._offsets(count)

    @staticmethod
    def _stbl(kind):
        return [b'mdia', b'minf', b'stbl', kind]

    def _read(self, path):
        found = findBox(self.f, self.start, self.end, path)
        if not found:
            return b''
        self.f.seek(found[0])
        return self.f.read(found[1] - found[0])

    def _table(self, kind, layout):
        data = self._read(self._stbl(kind))
        if not data:
            return []
        count, = struct.unpack_from('>I', data, 4)
        step = struct.calcsize(layout)
        return [struct.unpack_from(layout, data, 8 + i * step) for i in range(count)]

    def _offsets(self, count):
        chunks = [c for c, in self._table(b'stco', '>I') or self._table(b'co64', '>Q')]
        groups = self._table(b'stsc', '>III')
        out = []
        for i, (first, per_chunk, _) in enumerate(groups):
            last = groups[i + 1][0] - 1 if i + 1 < len(groups) else len(chunks)
            for chunk in chunks[first - 1:last]:
                for _ in range(per_chunk):
                    if len(out) == count:
                        return out
                    out.append(chunk)
                    chunk += self.sizes[len(out) - 1]
        if len(out) != count:
            raise ValueError(t('the frame table is incomplete'))
        return out

    def select(self, first, last):
        self.first, self.last = first, last

    def bytes(self):
        return sum(self.sizes[self.first:self.last])

    def seconds(self):
        return sum(self.deltas[self.first:self.last]) / self.scale

    def stbl(self, offset):
        a, b = self.first, self.last
        table = lambda rows, layout: struct.pack('>I', len(rows)) + b''.join(struct.pack(layout, *r) for r in rows)     # noqa: E731
        parts = [_box(b'stsd', self._read(self._stbl(b'stsd'))),
                 _full(b'stts', table(_runs(self.deltas[a:b]), '>II'))]
        if self.shifts:
            # Version 1 allows negative offsets; positive ones mean the same in both versions.
            parts.append(_box(b'ctts', b'\1\0\0\0', table(_runs(self.shifts[a:b]), '>Ii')))
        keys = [(k - a + 1,) for k in self.keys if a <= k < b]
        if len(keys) < b - a:
            parts.append(_full(b'stss', table(keys, '>I')))
        parts += [_full(b'stsc', table([(1, b - a, 1)], '>III')),
                  _full(b'stsz', struct.pack('>II', 0, b - a), struct.pack('>%dI' % (b - a), *self.sizes[a:b])),
                  _full(b'stco', struct.pack('>II', 1, offset))]
        return _box(b'stbl', *parts)


def _stamp(data, created, duration_at, duration):
    """Header with a new duration and a shifted start time. duration_at: (version 0, version 1)"""
    data = bytearray(data)
    layout = '>Q' if data[0] == 1 else '>I'
    begin, = struct.unpack_from(layout, data, 4)
    if begin:
        struct.pack_into(layout, data, 4, begin + created)
    struct.pack_into(layout, data, duration_at[data[0] == 1], duration)
    return bytes(data)


def _rebuild(f, start, end, path, replace):
    """Copy the contents of a box, replacing the given boxes (None = leave out)."""
    out = []
    for kind, a, b in list(boxes(f, start, end)):
        here = path + (kind,)
        if here in replace:
            make = replace[here]
            if make is None:
                continue
            f.seek(a)
            out.append(make(f.read(b - a)) if callable(make) else make)
        elif any(p[:len(here)] == here for p in replace):
            out.append(_box(kind, _rebuild(f, a, b, here, replace)))
        else:
            f.seek(a)
            out.append(_box(kind, f.read(b - a)))
    return b''.join(out)


def cut(f, out, start, end, on_bytes=lambda n: None, cancelled=lambda: False):
    """Write seconds [start, end] of clip f to out (end=None: to the end). -> actual start"""
    size = f.seek(0, 2)
    moov = findBox(f, 0, size, [b'moov'])
    if not moov:
        raise ValueError(t('the clip is damaged'))
    ftyp = findBox(f, 0, size, [b'ftyp'])
    traks = [(a, b, _Track(f, a, b)) for kind, a, b in list(boxes(f, *moov)) if kind == b'trak']
    video = next((track for _, _, track in traks if track.kind == b'vide' and track.sizes), None)
    if video is None:
        raise ValueError(t('the clip has no video'))
    if start >= video.times[-1] + video.deltas[-1] / video.scale:
        raise ValueError(t('this camera stopped recording before the selected part'))
    first = max((k for k in video.keys if video.times[k] <= start + EPS), default=0)
    begin = video.times[first]
    for _, _, track in traks:
        a = first if track is video else next((i for i, x in enumerate(track.times) if x >= begin - EPS), len(track.times))
        b = len(track.times) if end is None else next((i for i, x in enumerate(track.times) if x >= end - EPS), len(track.times))
        track.select(a, max(b, a + 1) if track is video else max(a, b))
    kept = [(a, b, track) for a, b, track in traks if track.last > track.first]
    total = sum(track.bytes() for _, _, track in kept)
    length = max(track.seconds() for _, _, track in kept)
    created = int(begin)

    def build(offset):
        """moov for frames that begin at offset"""
        parts = []
        for kind, a, b in list(boxes(f, *moov)):
            f.seek(a)
            if kind == b'mvhd':
                data = f.read(b - a)
                scale, = struct.unpack_from('>I', data, 20 if data[0] == 1 else 12)
                parts.append(_box(kind, _stamp(data, created, (16, 24), round(length * scale))))
                movie_scale = scale
            elif kind != b'trak':
                parts.append(_box(kind, f.read(b - a)))
        for a, b, track in kept:
            parts.append(_box(b'trak', _rebuild(f, a, b, (), {
                (b'tkhd',): lambda d, track=track: _box(b'tkhd', _stamp(d, created, (20, 28), round(track.seconds() * movie_scale))),
                (b'edts',): None,
                (b'mdia', b'mdhd'): lambda d, track=track: _box(b'mdhd', _stamp(d, created, (16, 24), sum(track.deltas[track.first:track.last]))),
                (b'mdia', b'minf', b'stbl'): track.stbl(offset),
            })))
            offset += track.bytes()
        return _box(b'moov', *parts)

    head = b''
    if ftyp:
        f.seek(ftyp[0])
        head = _box(b'ftyp', f.read(ftyp[1] - ftyp[0]))
    offset = len(head) + len(build(0)) + 8
    out.write(head + build(offset) + struct.pack('>I4s', total + 8, b'mdat'))
    for _, _, track in kept:
        i = track.first
        while i < track.last:
            # Read adjacent frames in one go.
            pos, n = track.offsets[i], 0
            while i < track.last and track.offsets[i] == pos + n and (not n or n + track.sizes[i] <= CHUNK):
                n += track.sizes[i]
                i += 1
            if cancelled():
                raise InterruptedError
            f.seek(pos)
            data = f.read(n)
            if len(data) != n:
                raise ValueError(t('the clip is cut short'))
            out.write(data)
            on_bytes(n)
    return begin
