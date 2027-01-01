"""Join parts of clips into one MP4 file.

Frames are copied unchanged wherever possible. Parts encoded again (by the browser, see static/editor.js) can be
placed between copied ones: both are then listed in the file as separate parameter sets."""

import struct

from .cut import EPS, _box, _full, _runs, _Track
from .h264 import ParameterSets, Renumber, join_sets
from .i18n import t
from .mp4 import boxes, findBox

SEI = 6          # H.264 unit with extra information; the car keeps driving data and GPS there
SCALE = 90000
CHUNK = 4 << 20


def without_data(sample, length_size):
    """A frame without the hidden driving data. The picture is not touched."""
    out, pos = [], 0
    while pos < len(sample):
        end = pos + length_size + int.from_bytes(sample[pos:pos + length_size], 'big')
        if sample[pos + length_size] & 31 != SEI:
            out.append(sample[pos:end])
        pos = end
    return b''.join(out)


class Clip:
    """The video track of an open clip."""

    def __init__(self, f):
        self.f = f
        size = f.seek(0, 2)
        moov = findBox(f, 0, size, [b'moov'])
        if not moov:
            raise ValueError(t('the clip is damaged'))
        tracks = (_Track(f, a, b) for kind, a, b in list(boxes(f, *moov)) if kind == b'trak')
        self.track = track = next((x for x in tracks if x.kind == b'vide' and x.sizes), None)
        if track is None:
            raise ValueError(t('the clip has no video'))
        entry = track._read(track._stbl(b'stsd'))[8:]
        kind = entry[4:8]
        at = entry.find(b'avcC')
        if kind not in (b'avc1', b'avc3') or at < 0 or any(track.shifts):
            raise ValueError(t('this kind of video cannot be joined'))
        self.width, self.height = struct.unpack_from('>HH', entry, 32)
        self.avcc = entry[at + 4:at - 4 + int.from_bytes(entry[at - 4:at], 'big')]
        self.format = self.width, self.height, self.avcc
        mvhd = findBox(f, *moov, [b'mvhd'])
        f.seek(mvhd[0])
        head = f.read(12)
        self.created, = struct.unpack_from('>Q' if head[0] == 1 else '>I', head, 4)
        self.duration = track.times[-1] + track.deltas[-1] / track.scale

    def key_before(self, seconds):
        track = self.track
        return max((k for k in track.keys if track.times[k] <= seconds + EPS), default=0)

    def end_index(self, seconds):
        track = self.track
        return len(track.times) if seconds is None else next((i for i, x in enumerate(track.times) if x >= seconds - EPS), len(track.times))

    def read(self, first, last):
        """Yields the data of frames first..last-1."""
        track, i = self.track, first
        while i < last:
            # Read adjacent frames in one go.
            begin, pos, n = i, track.offsets[i], 0
            while i < last and track.offsets[i] == pos + n and (not n or n + track.sizes[i] <= CHUNK):
                n += track.sizes[i]
                i += 1
            self.f.seek(pos)
            data = self.f.read(n)
            if len(data) != n:
                raise ValueError(t('the clip is cut short'))
            at = 0
            for size in track.sizes[begin:i]:
                yield data[at:at + size]
                at += size


class Film:
    """Writes the parts one after another. The frame tables go to the end of the file."""

    def __init__(self, out, created=0, strip=False):
        """strip: leave out the hidden driving data"""
        self.out, self.created, self.strip = out, created, strip
        self.sizes, self.times, self.keys = [], [], []
        self.now = 0.0
        self.width = self.height = 0
        self.copied = self.encoded = None       # avcC of each kind of part
        self.head = _box(b'ftyp', b'isom\0\0\2\0isomiso2avc1mp41')
        out.write(self.head + struct.pack('>I4sQ', 1, b'mdat', 0))
        self.start = len(self.head) + 16

    def _add(self, data, seconds, key):
        if key:
            self.keys.append(len(self.sizes) + 1)
        self.sizes.append(len(data))
        self.times.append(self.now)
        self.now += seconds
        self.out.write(data)

    def _size(self, width, height):
        if self.width and (width, height) != (self.width, self.height):
            raise ValueError(t('the parts have different picture sizes'))
        self.width, self.height = width, height

    def copy(self, clip, first, last, on_bytes=lambda n: None, cancelled=lambda: False):
        """Frames first..last-1; first has to be a keyframe."""
        self._size(clip.width, clip.height)
        if self.copied not in (None, clip.avcc):
            raise ValueError(t('the parts were recorded with different settings'))
        self.copied = clip.avcc
        track, keys = clip.track, set(clip.track.keys)
        for i, data in enumerate(clip.read(first, last), first):
            if cancelled():
                raise InterruptedError
            on_bytes(len(data))
            if self.strip:
                data = without_data(data, (clip.avcc[4] & 3) + 1)
            self._add(data, track.deltas[i] / track.scale, i in keys)

    def encode(self, width, height, avcc, frames):
        """frames: (data, seconds, whether it is a keyframe)"""
        self._size(width, height)
        if self.encoded is None:
            self.encoded = avcc
            self.sets = ParameterSets(avcc)
            self.renumber = Renumber(self.sets)
        elif self.encoded != avcc:
            raise ValueError(t('the parts were recorded with different settings'))
        for data, seconds, key in frames:
            self._add(self.renumber.frame(data), seconds, key)

    def finish(self):
        if not self.sizes:
            raise ValueError(t('the film is empty'))
        if self.encoded is None:
            avcc = self.copied
        elif self.copied is None:
            sets = self.sets
            avcc = (sets.head + bytes([0xff, 0xe1]) + struct.pack('>H', len(sets.sps[0])) + sets.sps[0]
                    + b'\1' + struct.pack('>H', len(sets.pps[0])) + sets.pps[0] + sets.tail)
        else:
            avcc = join_sets(ParameterSets(self.copied), self.sets)
        ends = [round(x * SCALE) for x in self.times[1:] + [self.now]]
        begins = [0] + ends[:-1]
        deltas = [max(1, b - a) for a, b in zip(begins, ends)]
        length = sum(deltas)
        table = lambda rows, layout: struct.pack('>I', len(rows)) + b''.join(struct.pack(layout, *r) for r in rows)     # noqa: E731
        entry = _box(b'avc1', bytes(6) + struct.pack('>H16xHHIIIH32xHh', 1, self.width, self.height, 0x480000, 0x480000, 0, 1, 24, -1),
                     _box(b'avcC', avcc))
        # Groups of frames, so that players can find their way in long films.
        offsets, at = [], self.start
        for i, size in enumerate(self.sizes):
            if i % 36 == 0:
                offsets.append((at,))
            at += size
        count = len(self.sizes)
        groups = [(1, 36, 1)] if count >= 36 else []
        if count % 36:
            groups.append((len(offsets), count % 36, 1))
        big = at >= 1 << 32
        stbl = _box(b'stbl', _full(b'stsd', struct.pack('>I', 1), entry),
                    _full(b'stts', table(_runs(deltas), '>II')),
                    _full(b'stss', table([(k,) for k in self.keys], '>I')),
                    _full(b'stsc', table(groups, '>III')),
                    _full(b'stsz', struct.pack('>II', 0, count), struct.pack('>%dI' % count, *self.sizes)),
                    _full(b'co64' if big else b'stco', table(offsets, '>Q' if big else '>I')))
        matrix = struct.pack('>9I', 0x10000, 0, 0, 0, 0x10000, 0, 0, 0, 0x40000000)
        when = struct.pack('>II', self.created, self.created)
        minf = _box(b'minf', _box(b'vmhd', b'\0\0\0\1' + bytes(8)),
                    _box(b'dinf', _full(b'dref', struct.pack('>I', 1), _box(b'url ', b'\0\0\0\1'))), stbl)
        mdia = _box(b'mdia', _full(b'mdhd', when, struct.pack('>II', SCALE, length), b'\x55\xc4\0\0'),
                    _full(b'hdlr', bytes(4) + b'vide' + bytes(12) + b'VideoHandler\0'), minf)
        tkhd = _box(b'tkhd', b'\0\0\0\7', when, struct.pack('>II', 1, 0), struct.pack('>I', length), bytes(16), matrix,
                    struct.pack('>II', self.width << 16, self.height << 16))
        mvhd = _full(b'mvhd', when, struct.pack('>IIIH10x', SCALE, length, 0x10000, 0x100), matrix, bytes(24), struct.pack('>I', 2))
        self.out.write(_box(b'moov', mvhd, _box(b'trak', tkhd, mdia)))
        self.out.seek(len(self.head) + 8)
        self.out.write(struct.pack('>Q', at - len(self.head)))
        self.out.seek(0, 2)
        return self.now


def stripped(f, out, start, end, on_bytes=lambda n: None, cancelled=lambda: False):
    """Write seconds [start, end] of clip f (end=None: to the end) without the hidden driving data."""
    clip = Clip(f)
    if start >= clip.duration:
        raise ValueError(t('this camera stopped recording before the selected part'))
    first = clip.key_before(start)
    film = Film(out, clip.created and clip.created + int(clip.track.times[first]), True)
    film.copy(clip, first, max(first + 1, clip.end_index(end)), on_bytes, cancelled)
    film.finish()
