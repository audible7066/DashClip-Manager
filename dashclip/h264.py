"""Just enough H.264 to keep two differently encoded films in one track.

Every frame names the parameter set it was encoded with by its number. Tesla and the browser's encoder both use
number 0, so the numbers in the browser's frames are changed; then the file can list both sets. Pictures are not touched."""

import re
import struct


def unescape(data):
    return data.replace(b'\0\0\3', b'\0\0')


def escape(data):
    return re.sub(rb'\0\0(?=[\0-\3])', b'\0\0\3', data)


class Bits:
    def __init__(self, data):
        self.value, self.length, self.pos = int.from_bytes(data, 'big'), len(data) * 8, 0

    def u(self, n):
        if self.pos + n > self.length:
            raise ValueError('truncated H.264 data')
        self.pos += n
        return self.value >> (self.length - self.pos) & ((1 << n) - 1)

    def ue(self):
        zeros = 0
        while not self.u(1):
            zeros += 1
            if zeros > 32:
                raise ValueError('invalid H.264 data')
        return (1 << zeros) - 1 + self.u(zeros)

    def rest(self):
        """-> remaining bits as (value, number of bits)"""
        n = self.length - self.pos
        return self.value & ((1 << n) - 1), n


def _ue(number):
    """-> (value, number of bits)"""
    return number + 1, 2 * (number + 1).bit_length() - 1


def _join(*parts):
    value = length = 0
    for v, n in parts:
        value, length = value << n | v, length + n
    return value, length


def _pack(value, length):
    pad = -length % 8
    return (value << pad).to_bytes((length + pad) // 8, 'big')


def _trimmed(value, length):
    """Without the zeros after the closing 1 bit."""
    zeros = (value & -value).bit_length() - 1 if value else 0
    return value >> zeros, length - zeros


class ParameterSets:
    """The contents of an avcC box."""

    def __init__(self, avcc):
        self.head = avcc[:4]
        self.length_size = (avcc[4] & 3) + 1
        self.sps, pos = self._list(avcc, 6, avcc[5] & 31)
        self.pps, pos = self._list(avcc, pos + 1, avcc[pos])
        self.tail = avcc[pos:]
        if len(self.sps) != 1 or len(self.pps) != 1:
            raise ValueError('unexpected H.264 parameter sets')

    @staticmethod
    def _list(data, pos, count):
        out = []
        for _ in range(count):
            size, = struct.unpack_from('>H', data, pos)
            out.append(data[pos + 2:pos + 2 + size])
            pos += 2 + size
        return out, pos


def join_sets(first, second):
    """avcC with the parameter sets of both; the ones in second must already have other numbers."""
    pack = lambda items: b''.join(struct.pack('>H', len(i)) + i for i in items)         # noqa: E731
    head = first.head[:3] + max(first.head[3:], second.head[3:])
    return (head + bytes([0xfc | first.length_size - 1, 0xe0 | 2]) + pack(first.sps + second.sps)
            + bytes([2]) + pack(first.pps + second.pps) + first.tail)


class Renumber:
    """Changes the parameter set number from 0 to 1 in the parameter sets and frames of one film."""

    def __init__(self, sets):
        self.length_size = sets.length_size
        self._read_sps(Bits(unescape(sets.sps[0][1:])))
        self._read_pps(Bits(unescape(sets.pps[0][1:])))
        bits = Bits(unescape(sets.sps[0][1:]))
        start = bits.u(24), 24
        bits.ue()
        sets.sps = [sets.sps[0][:1] + escape(_pack(*_trimmed(*_join(start, _ue(1), bits.rest()))))]
        bits = Bits(unescape(sets.pps[0][1:]))
        bits.ue(), bits.ue()
        sets.pps = [sets.pps[0][:1] + escape(_pack(*_trimmed(*_join(_ue(1), _ue(1), bits.rest()))))]

    def _read_sps(self, b):
        profile = b.u(8)
        b.u(16), b.ue()
        self.separate_planes = 0
        if profile in (100, 110, 122, 244, 44, 83, 86, 118, 128):
            chroma = b.ue()
            if chroma == 3:
                self.separate_planes = b.u(1)
            b.ue(), b.ue(), b.u(1)
            if b.u(1):
                raise ValueError('scaling lists are not supported')
        self.frame_num_bits = b.ue() + 4
        self.poc_type = b.ue()
        self.poc_bits = self.delta_always_zero = 0
        if self.poc_type == 0:
            self.poc_bits = b.ue() + 4
        elif self.poc_type == 1:
            self.delta_always_zero = b.u(1)
            b.ue(), b.ue()
            for _ in range(b.ue()):
                b.ue()
        b.ue(), b.u(1), b.ue(), b.ue()
        if not b.u(1):
            raise ValueError('interlaced video is not supported')

    def _read_pps(self, b):
        b.ue(), b.ue()
        self.cabac, self.pic_order_present = b.u(1), b.u(1)
        if b.ue():
            raise ValueError('slice groups are not supported')
        self.refs = b.ue() + 1
        b.ue()
        self.weighted = b.u(1)
        b.u(2), b.ue(), b.ue(), b.ue()
        self.deblocking, _, self.redundant = b.u(1), b.u(1), b.u(1)

    def _skip_header(self, b, nal, kind):
        """The part of a slice header after the parameter set number."""
        if self.separate_planes:
            b.u(2)
        b.u(self.frame_num_bits)
        if nal & 31 == 5:
            b.ue()
        if self.poc_type == 0:
            b.u(self.poc_bits)
            if self.pic_order_present:
                b.ue()
        elif self.poc_type == 1 and not self.delta_always_zero:
            b.ue()
            if self.pic_order_present:
                b.ue()
        if self.redundant:
            b.ue()
        if kind == 0:
            refs = self.refs
            if b.u(1):
                refs = b.ue() + 1
            if b.u(1):
                while b.ue() != 3:
                    b.ue()
            if self.weighted:
                b.ue()
                if not self.separate_planes:
                    b.ue()
                for _ in range(refs):
                    if b.u(1):
                        b.ue(), b.ue()
                    if b.u(1):
                        b.ue(), b.ue(), b.ue(), b.ue()
        if nal >> 5 & 3:
            if nal & 31 == 5:
                b.u(2)
            elif b.u(1):
                while True:
                    op = b.ue()
                    if op == 0:
                        break
                    b.ue()
                    if op == 3:
                        b.ue()
        if self.cabac and kind == 0:
            b.ue()
        b.ue()
        if self.deblocking and b.ue() != 1:
            b.ue(), b.ue()

    def slice(self, nal):
        # The header is short; the picture after it can be long.
        data = unescape(nal[1:])
        b = Bits(data[:200])
        b.ue()
        kind = b.ue() % 5
        if kind not in (0, 2):
            raise ValueError('only I and P frames are supported')
        before = b.value >> (b.length - b.pos), b.pos
        b.ue()
        after = b.pos
        if self.cabac:
            self._skip_header(b, nal[0], kind)
            middle = b.value >> (b.length - b.pos) & ((1 << b.pos - after) - 1), b.pos - after
            value, length = _join(before, _ue(1), middle)
            pad = -length % 8
            out = _pack(*_join((value, length), ((1 << pad) - 1, pad))) + data[(b.pos + 7) // 8:]
        else:
            whole = Bits(data)
            whole.pos = after
            out = _pack(*_trimmed(*_join(before, _ue(1), whole.rest())))
        return nal[:1] + escape(out)

    def frame(self, sample):
        out, pos, n = [], 0, self.length_size
        while pos < len(sample):
            size = int.from_bytes(sample[pos:pos + n], 'big')
            nal = sample[pos + n:pos + n + size]
            pos += n + size
            kind = nal[0] & 31 if nal else 0
            if kind in (1, 5):
                nal = self.slice(nal)
            elif kind in (0, 7, 8, 9):
                continue
            out.append(struct.pack('>I', len(nal)) + nal)
        return b''.join(out)
