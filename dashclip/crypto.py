"""Read clips encrypted by the car (Tesla software 2026.20 and later).

Independent implementation of the format described by XGxF3:
https://github.com/XGxF3/tesla-dashcam-decrypt (WRITEUP.md).

File: 0x0000 decrypted size, eCryptfs marker and id; 0x1000 data needed to request the key; from
0x2000 pages of 4096 bytes encrypted with AES-128-CBC. Every page has its own initialisation
vector, so any part can be decrypted without reading the rest of the file.
Tesla gives the keys to the owner of the car. The footage never leaves the computer."""

import base64
import hashlib
import json
import os
import struct
import threading
import urllib.error
import urllib.request

from . import extras, system
from .i18n import t

SITE = 'https://dashcam.tesla.com'
KEY_PATH = '/api/1/decrypt/batch'
BATCH = 20
PAGE = 4096
META = 0x1000
PAYLOAD = 0x2000
MARKER = 0x3c81b7f5
META_FIELDS = struct.Struct('>I65s17sQ44s')     # key_id, public_key, vin, timestamp, wrapped_key


class LockedError(Exception):
    """The file is encrypted and the key is missing."""


class AuthError(LockedError):
    pass


def plain_size(header):
    """Decrypted size, or None if the file was not encrypted by the car."""
    if len(header) < 0x18:
        return None
    size, magic1, magic2, _, page = struct.unpack('>QIIII', header[:0x18])
    return size if magic1 ^ magic2 == MARKER and page == PAGE and 0 < size < 4 << 30 else None


def encrypted_size(path):
    with open(path, 'rb') as f:
        return plain_size(f.read(0x18))


def without_key(path):
    """Whether an encrypted file lacks the data needed to ask Tesla for its key.

    The car leaves it out of event.json and thumb.png, so only the car itself can read them."""
    with open(path, 'rb') as f:
        head = f.read(META + META_FIELDS.size)
    return plain_size(head) is not None and head[META + 4:META + 5] != b'\x04'


def key_request(path):
    """What is sent to Tesla to request the key (no footage)."""
    with open(path, 'rb') as f:
        head = f.read(META + META_FIELDS.size)
    if len(head) < META + META_FIELDS.size:
        raise ValueError(t('the header is incomplete'))
    raw = head[4:20].hex()
    key_id, public, vin, stamp, wrapped = META_FIELDS.unpack_from(head, META)
    if public[:1] != b'\x04':
        raise ValueError(t('unknown file header'))
    return {'id': '-'.join((raw[:8], raw[8:12], raw[12:16], raw[16:20], raw[20:])),
            'vin': vin.decode('ascii').rstrip('\0'), 'key_id': key_id, 'timestamp': stamp,
            'wrapped_key': base64.b64encode(wrapped).decode(), 'public_key': base64.b64encode(public).decode()}


class DecryptedFile:
    """An encrypted file that reads like an ordinary one."""

    def __init__(self, path, key):
        self._aes = extras.load_aes()
        self._key = key
        self._seed = hashlib.md5(key).digest()
        self._pos = 0
        self._f = open(path, 'rb')
        self.size = plain_size(self._f.read(0x18))
        if self.size is None:
            self._f.close()
            raise ValueError(t('this is not an encrypted clip'))

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        self.close()

    def close(self):
        self._f.close()

    def tell(self):
        return self._pos

    def seek(self, offset, whence=os.SEEK_SET):
        base = {os.SEEK_SET: 0, os.SEEK_CUR: self._pos, os.SEEK_END: self.size}[whence]
        self._pos = max(0, base + offset)
        return self._pos

    def _iv(self, page):
        return hashlib.md5((self._seed + b'%d' % page).ljust(32, b'\0')).digest()

    def read(self, n=-1):
        end = self.size if n is None or n < 0 else min(self.size, self._pos + n)
        if end <= self._pos:
            return b''
        first, last = self._pos // PAGE, (end - 1) // PAGE
        self._f.seek(PAYLOAD + first * PAGE)
        data = self._f.read((last - first + 1) * PAGE)
        out = []
        for i in range(len(data) // PAGE):      # an incomplete last page means a file that was cut short
            block = data[i * PAGE:(i + 1) * PAGE]
            out.append(self._aes.new(self._key, self._aes.MODE_CBC, self._iv(first + i)).decrypt(block))
        skip = self._pos - first * PAGE
        result = b''.join(out)[skip:skip + end - self._pos]
        self._pos += len(result)
        return result


class KeyStore:
    """The sign-in token, kept in memory only, and the clip keys.

    If the user agrees, the keys are also saved in a file that only the same Windows user can read, so clips
    opened once need no signing in later."""

    def __init__(self, file=None):
        self.token = None
        self.file = file if system.WINDOWS else None
        self._saved = {}        # file id -> key
        self._keys = {}         # path -> key
        self._refused = {}
        self._lock = threading.Lock()
        try:
            if self.file:
                with open(self.file, 'rb') as f:
                    saved = json.loads(system.unprotect(f.read()))
                self._saved = {i: base64.b64decode(k) for i, k in saved.items()}
        except (OSError, ValueError, AttributeError):
            pass

    @property
    def usable(self):
        """Whether decrypting may work: signed in, or with keys saved earlier."""
        return self.signed_in or bool(self._saved)

    @property
    def saved(self):
        return len(self._saved)

    def remember(self, on):
        """Save the keys, now and from now on, or delete the saved ones."""
        with self._lock:
            self.remembering = bool(on and self.file)
            if not self.remembering:
                self._saved = {}
                try:
                    if self.file:
                        os.remove(self.file)
                except OSError:
                    pass

    remembering = False

    def _save(self):
        data = system.protect(json.dumps({i: base64.b64encode(k).decode() for i, k in self._saved.items()}).encode())
        try:
            os.makedirs(os.path.dirname(self.file), exist_ok=True)
            with open(self.file + '.tmp', 'wb') as f:
                f.write(data)
            os.replace(self.file + '.tmp', self.file)
        except OSError:
            pass        # signing in again will bring the keys back

    @property
    def signed_in(self):
        return self.token is not None

    def sign_in(self, token):
        token = token.strip().strip('"')
        if token.lower().startswith('bearer '):
            token = token[7:].strip()
        if not token or not token.isascii() or any(c.isspace() for c in token):
            raise ValueError(t('This does not look like a token.'))
        with self._lock:
            self.token = token
            self._refused.clear()

    def sign_out(self):
        with self._lock:
            self.token = None
            self._keys.clear()
            self._refused.clear()

    def has_key(self, path):
        return path in self._keys

    def ensure(self, paths, cancelled=lambda: False):
        """Fetch the missing keys for the given files; files that are not encrypted are skipped."""
        with self._lock:
            items = {}
            for path in paths:
                if path in self._keys or path in self._refused:
                    continue
                try:
                    if encrypted_size(path) is not None:
                        request = key_request(path)
                        if request['id'] in self._saved:
                            self._keys[path] = self._saved[request['id']]
                            continue
                        items.setdefault(request['id'], (request, []))[1].append(path)
                except OSError:
                    continue        # opening the file will report the read error
                except ValueError as e:
                    self._refused[path] = str(e)
            if items and not self.token:
                raise LockedError(t('Sign in to Tesla to decrypt the recordings.'))
            todo = list(items.values())
            for i in range(0, len(todo), BATCH):
                if cancelled():
                    raise InterruptedError
                self._fetch(todo[i:i + BATCH])
            if todo and self.remembering:
                self._save()

    def _fetch(self, batch):
        request = urllib.request.Request(
            SITE + KEY_PATH, data=json.dumps({'items': [r for r, _ in batch]}).encode(), method='POST',
            headers={'Authorization': 'Bearer ' + self.token, 'Content-Type': 'application/json',
                     'Accept': 'application/json', 'Origin': SITE, 'Referer': SITE + '/', 'User-Agent': 'DashClip Manager'})
        try:
            with urllib.request.urlopen(request, timeout=30) as response:
                results = json.load(response).get('results') or []
        except urllib.error.HTTPError as e:
            if e.code in (401, 403):
                self.token = None
                raise AuthError(t('Tesla refused the sign-in (code %d). Sign in again.') % e.code)
            raise LockedError(t('The Tesla server did not provide the keys (code %d). Try again later.') % e.code)
        except (OSError, ValueError, AttributeError):
            raise LockedError(t('Could not get the keys from the Tesla server. Check your internet connection.'))
        found = {r.get('id'): r for r in results if isinstance(r, dict)}
        for item, paths in batch:
            result = found.get(item['id']) or {}
            try:
                key = base64.b64decode(result.get('key') or '')
            except ValueError:
                key = b''
            if len(key) == 16 and self.remembering:
                self._saved[item['id']] = key
            for path in paths:
                if len(key) == 16:
                    self._keys[path] = key
                else:
                    self._refused[path] = str(result.get('error') or t('no key'))

    def open(self, path):
        """Open a clip for reading. Encrypted clips are decrypted on the fly."""
        if encrypted_size(path) is None:
            return open(path, 'rb')
        key = self._keys.get(path)
        if key is None:
            if path in self._refused:
                raise LockedError(t('Tesla did not provide a key for this clip (%s).') % self._refused[path])
            raise LockedError(t('This recording is encrypted by the car.'))
        return DecryptedFile(path, key)
