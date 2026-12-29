"""Sign in to Tesla in an ordinary Edge/Chrome window and pick up the token the site uses to request keys.

The approach comes from tesla-dashcam-recovery (teslarecover/auth.py, MIT License):
https://github.com/Arquiteto/tesla-dashcam-recovery. Here without Playwright, using a small CDP client.

Users sign in themselves, including the captcha and the second factor. Meanwhile the program only
checks the address of the window. It reads the token once the window is back on dashcam.tesla.com.
It never sees the password."""

import base64
import json
import os
import re
import secrets
import shutil
import socket
import struct
import subprocess
import time
import urllib.request
from urllib.parse import urlsplit

from . import crypto, system
from .i18n import t

LOGIN_HOST = 'auth.tesla.com'
PROFILE = os.path.join(system.data_dir(), 'signin')
TIMEOUT = 900
JWT = re.compile(r'eyJ[\w-]+\.[\w-]+\.[\w-]+')
STORAGE_JS = '''(() => { const out = []; for (const s of [localStorage, sessionStorage])
  for (let i = 0; i < s.length; i++) out.push([s.key(i), s.getItem(s.key(i))]); return JSON.stringify(out); })()'''


class LoginError(OSError):
    pass


class DevTools:
    """Minimal Chrome DevTools Protocol client (WebSocket on the standard library)."""

    def __init__(self, url, on_event=lambda method, params: None):
        parts = urlsplit(url)
        self.on_event = on_event
        self._id = 0
        self._buffer = b''
        self._sock = socket.create_connection((parts.hostname, parts.port), timeout=10)
        self._sock.sendall(('GET %s HTTP/1.1\r\nHost: %s\r\nUpgrade: websocket\r\nConnection: Upgrade\r\n'
                            'Sec-WebSocket-Key: %s\r\nSec-WebSocket-Version: 13\r\n\r\n' % (
                                parts.path, parts.netloc, base64.b64encode(secrets.token_bytes(16)).decode())).encode())
        while b'\r\n\r\n' not in self._buffer:
            self._fill()
        head, self._buffer = self._buffer.split(b'\r\n\r\n', 1)
        if b' 101 ' not in head.split(b'\r\n')[0]:
            raise ConnectionError(t('the browser refused the connection'))

    def close(self):
        self._sock.close()

    def _fill(self):
        data = self._sock.recv(65536)
        if not data:
            raise ConnectionError(t('the sign-in window was closed'))
        self._buffer += data

    def _take(self, n):
        out, self._buffer = self._buffer[:n], self._buffer[n:]
        return out

    def _frame(self):
        """A whole frame, or TimeoutError; nothing in the buffer is lost then."""
        while True:
            b = self._buffer
            if len(b) >= 2:
                length, pos = b[1] & 0x7F, 2
                if length == 126:
                    length, pos = (struct.unpack('>H', b[2:4])[0] if len(b) >= 4 else None), 4
                elif length == 127:
                    length, pos = (struct.unpack('>Q', b[2:10])[0] if len(b) >= 10 else None), 10
                if length is not None and len(b) >= pos + length:
                    frame = self._take(pos + length)
                    return frame[0], frame[pos:]
            self._fill()

    def _send(self, opcode, data):
        mask = secrets.token_bytes(4)
        n = len(data)
        size = bytes([0x80 | n]) if n < 126 else b'\xfe' + struct.pack('>H', n) if n < 65536 else b'\xff' + struct.pack('>Q', n)
        body = bytes(c ^ mask[i & 3] for i, c in enumerate(data))
        self._sock.sendall(bytes([0x80 | opcode]) + size + mask + body)

    def _message(self):
        parts = []
        while True:
            head, data = self._frame()
            opcode = head & 0x0F
            if opcode == 9:
                self._send(10, data)
            elif opcode == 8:
                raise ConnectionError(t('the sign-in window was closed'))
            elif opcode in (0, 1, 2):
                parts.append(data)
                if head & 0x80:
                    return json.loads(b''.join(parts))

    def call(self, method, **params):
        self._id += 1
        self._send(1, json.dumps({'id': self._id, 'method': method, 'params': params}).encode())
        self._sock.settimeout(10)
        while True:
            message = self._message()
            if message.get('id') == self._id:
                return message.get('result') or {}
            if 'method' in message:
                self.on_event(message['method'], message.get('params') or {})

    def listen(self, seconds):
        end = time.monotonic() + seconds
        while time.monotonic() < end:
            self._sock.settimeout(max(0.05, end - time.monotonic()))
            try:
                message = self._message()
            except (socket.timeout, TimeoutError):
                return
            if 'method' in message:
                self.on_event(message['method'], message.get('params') or {})


def _free_port():
    with socket.socket() as s:
        s.bind(('127.0.0.1', 0))
        return s.getsockname()[1]


def _debug(port, what):
    opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
    with opener.open('http://127.0.0.1:%d/json/%s' % (port, what), timeout=2) as r:
        return json.load(r)


def _host(url):
    return (urlsplit(url).hostname or '').lower()


def sign_in(sample, progress, cancelled):
    """sample: an encrypted clip to open on the page. The page only asks for a key once it gets a file.
    -> token"""
    browser = system.find_browser()
    if not browser:
        raise LoginError(t('Signing in requires Edge or Chrome.'))
    port = _free_port()
    os.makedirs(PROFILE, exist_ok=True)
    progress(t('Opening the sign-in window'), 0, 0)
    proc = subprocess.Popen([browser, '--remote-debugging-port=%d' % port, '--user-data-dir=' + PROFILE,
                             '--no-first-run', '--no-default-browser-check', '--new-window', crypto.SITE],
                            stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    started = time.monotonic()

    def check():
        if cancelled():
            raise InterruptedError
        if time.monotonic() - started > TIMEOUT:
            raise LoginError(t('Signing in took too long.'))
        if proc.poll() is not None:         # the launcher may have handed the window over to another process
            try:
                _debug(port, 'version')
            except OSError:
                raise LoginError(t('The sign-in window was closed.'))

    try:
        target = _wait_for_site(port, progress, check)
        try:
            return _read_token(target['webSocketDebuggerUrl'], sample, progress, check)
        except (ConnectionError, socket.timeout):
            raise LoginError(t('The sign-in window was closed.'))
    finally:
        _close(proc, port)


def _wait_for_site(port, progress, check):
    progress(t('Waiting for you to sign in in the Tesla window'), 0, 0)
    seen_login, since = False, None
    while True:
        time.sleep(0.5)
        check()
        try:
            pages = [p for p in _debug(port, 'list') if p.get('type') == 'page']
        except (OSError, ValueError):
            continue
        if any(_host(p['url']) == LOGIN_HOST for p in pages):
            seen_login, since = True, None
            continue
        ours = [p for p in pages if _host(p['url']) == _host(crypto.SITE) and '/callback' not in p['url']]
        if not ours:
            since = None
            continue
        since = since or time.monotonic()
        # The page needs a moment to finish signing in or to redirect to it.
        if time.monotonic() - since > (3 if seen_login else 6):
            return ours[0]


def _read_token(url, sample, progress, check):
    found, responses = {}, set()
    trusted = _host(crypto.SITE), LOGIN_HOST

    def on_event(method, params):
        if method == 'Network.requestWillBeSent':
            request = params.get('request') or {}
            for name, value in (request.get('headers') or {}).items():
                if name.lower() == 'authorization' and value.lower().startswith('bearer ') and _host(request['url']) in trusted:
                    found.setdefault('token', value[7:].strip())
        elif method == 'Network.responseReceived':
            address = params['response']['url']
            if '/oauth2/v3/token' in address and _host(address) in trusted:
                responses.add(params['requestId'])
        elif method == 'Network.loadingFinished' and params['requestId'] in responses:
            responses.discard(params['requestId'])
            ready.append(params['requestId'])

    ready = []
    page = DevTools(url, on_event)
    try:
        progress(t('Reading the sign-in'), 0, 0)
        page.call('Network.enable')
        page.call('Page.reload')
        begin = time.monotonic()
        opened = False
        while 'token' not in found:
            check()
            page.listen(0.5)
            while ready and 'token' not in found:
                try:
                    body = json.loads(page.call('Network.getResponseBody', requestId=ready.pop()).get('body') or '{}')
                    if body.get('access_token'):
                        found['token'] = body['access_token']
                except (ValueError, AttributeError):
                    pass
            waited = time.monotonic() - begin
            if 'token' not in found and waited > 5:
                token = _stored_token(page)
                if token:
                    found['token'] = token
                elif not opened:
                    opened = True
                    if sample and _give_clip(page, sample):
                        progress(t('Opening one of your clips on the Tesla page to finish signing in'), 0, 0)
                    else:
                        progress(t('Open any encrypted clip on the dashcam.tesla.com page'), 0, 0)
        return found['token']
    finally:
        page.close()


def _stored_token(page):
    raw = (page.call('Runtime.evaluate', expression=STORAGE_JS, returnByValue=True).get('result') or {}).get('value')
    for name, value in json.loads(raw or '[]'):
        value = (value or '').strip('"')
        if 'access' in name.lower() and JWT.fullmatch(value):
            return value
        try:
            data = json.loads(value)
        except ValueError:
            continue
        if isinstance(data, dict):
            for key in ('access_token', 'accessToken'):
                if isinstance(data.get(key), str):
                    return data[key]
    for cookie in page.call('Network.getCookies', urls=[crypto.SITE]).get('cookies') or []:
        if cookie['name'] in ('token', 'access_token'):
            return cookie['value']
    return None


def _give_clip(page, path):
    root = page.call('DOM.getDocument', depth=1).get('root') or {}
    node = page.call('DOM.querySelector', nodeId=root.get('nodeId', 0), selector='input[type=file]').get('nodeId')
    if not node:
        return False
    page.call('DOM.setFileInputFiles', files=[path], nodeId=node)
    return True


def _close(proc, port):
    try:
        browser = DevTools(_debug(port, 'version')['webSocketDebuggerUrl'])
        try:
            browser.call('Browser.close')
        finally:
            browser.close()
    except (OSError, ValueError, KeyError):
        pass
    try:
        proc.wait(5)
    except subprocess.TimeoutExpired:
        proc.terminate()


def forget():
    """Delete the Tesla cookies remembered by the sign-in window."""
    shutil.rmtree(PROFILE, ignore_errors=True)
