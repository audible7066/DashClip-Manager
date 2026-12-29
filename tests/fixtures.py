"""Synthetic clips for the tests: a minimal MP4 and a file encrypted the way the car does it."""

import base64
import hashlib
import json
import os
import struct
import threading
from http.server import BaseHTTPRequestHandler, HTTPServer

KEY = bytes(range(16))
PAGE = 4096


def box(kind, data):
    return struct.pack('>I4s', len(data) + 8, kind) + data


def clip(seconds=60, filler=10000):
    mvhd = bytes(12) + struct.pack('>II', 1000, seconds * 1000) + bytes(80)
    return box(b'ftyp', b'mp42' + bytes(8)) + box(b'mdat', os.urandom(filler)) + box(b'moov', box(b'mvhd', mvhd))


def movie(frames=360, fps=36, every=18):
    """A clip with complete frame tables. Every frame has its own recognisable content."""
    data = [struct.pack('>I', n) * (3 + n % 5) for n in range(frames)]
    head = box(b'ftyp', b'mp42' + bytes(8))
    offset, chunks = len(head) + 8, []
    for n in range(0, frames, 7):
        chunks.append(offset)
        offset += sum(map(len, data[n:n + 7]))
    full = lambda kind, layout, *v: box(kind, bytes(4) + struct.pack(layout, *v))       # noqa: E731
    last = frames % 7
    groups = [(1, 7, 1)] + ([(len(chunks), last, 1)] if last else [])
    keys = range(1, frames + 1, every)
    stbl = box(b'stbl', full(b'stsd', '>I', 0) + full(b'stts', '>III', 1, frames, 1000)
               + full(b'stss', '>%dI' % (len(keys) + 1), len(keys), *keys)
               + full(b'stsc', '>%dI' % (1 + 3 * len(groups)), len(groups), *[x for g in groups for x in g])
               + full(b'stsz', '>%dI' % (frames + 2), 0, frames, *map(len, data))
               + full(b'stco', '>%dI' % (len(chunks) + 1), len(chunks), *chunks))
    length = frames * 1000
    clock = struct.pack('>IIII', 3900000000, 3900000000, fps * 1000, length)
    trak = box(b'trak', full(b'tkhd', '>IIIII', 3900000000, 3900000000, 1, 0, length) + box(
        b'mdia', box(b'mdhd', bytes(4) + clock + bytes(4)) + box(b'hdlr', bytes(8) + b'vide' + bytes(12)) + box(b'minf', stbl)))
    return head + box(b'mdat', b''.join(data)) + box(b'moov', box(b'mvhd', bytes(4) + clock + bytes(80)) + trak + box(b'udta', b'info')), data


def encrypt(plain, key=KEY, seed=1, for_car_only=False):
    from Crypto.Cipher import AES
    first = struct.pack('>QIIII', len(plain), seed, seed ^ 0x3c81b7f5, 2, PAGE).ljust(PAGE, b'\0')
    meta = struct.pack('>I65s17sQ44s', 7, b'\x04' + bytes(64), b'5YJTESTTESTTEST01', 1790000000, bytes(44)).ljust(PAGE, b'\0')
    if for_car_only:        # as in event.json and thumb.png
        meta = bytes(PAGE)
    out = [first, meta]
    root = hashlib.md5(key).digest()
    for n in range(0, len(plain), PAGE):
        iv = hashlib.md5((root + str(n // PAGE).encode()).ljust(32, b'\0')).digest()
        out.append(AES.new(key, AES.MODE_CBC, iv).encrypt(plain[n:n + PAGE].ljust(PAGE, b'\0')))
    return b''.join(out)


def write(path, data):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, 'wb') as f:
        f.write(data)
    return path


class KeyServer:
    """Pretends to be the Tesla key server; only accepts the token 'good'."""

    def __init__(self):
        server = self
        self.requests = []

        class Handler(BaseHTTPRequestHandler):
            def do_POST(self):
                body = json.loads(self.rfile.read(int(self.headers['Content-Length'])))
                server.requests.append(body)
                ok = self.headers['Authorization'] == 'Bearer good'
                results = [{'id': i['id'], 'key': base64.b64encode(KEY).decode(), 'error': None} for i in body['items']]
                data = json.dumps({'results': results} if ok else {}).encode()
                self.send_response(200 if ok else 401)
                self.send_header('Content-Length', str(len(data)))
                self.end_headers()
                self.wfile.write(data)

            def log_message(self, *args):
                pass
        self.http = HTTPServer(('127.0.0.1', 0), Handler)
        self.url = 'http://127.0.0.1:%d' % self.http.server_address[1]
        threading.Thread(target=self.http.serve_forever, daemon=True).start()

    def close(self):
        self.http.shutdown()
        self.http.server_close()
