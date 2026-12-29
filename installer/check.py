"""Checks an installed copy. Run it with the Python of that copy: python\\python.exe installer/check.py"""

import json
import os
import subprocess
import sys
import urllib.request

import dashclip
from dashclip import extras, system

APP = os.path.dirname(os.path.dirname(os.path.abspath(sys.executable)))
assert os.path.abspath(dashclip.__file__).startswith(os.path.join(APP, 'program')), dashclip.__file__
aes = extras.load_aes()
assert os.path.abspath(aes.__file__).startswith(APP), aes.__file__      # the bundled one, not one downloaded earlier
assert len(aes.new(bytes(16), aes.MODE_CBC, bytes(16)).encrypt(bytes(16))) == 16
if system.WINDOWS:
    assert system.unprotect(system.protect(b'secret')) == b'secret'
    # The folder picker, up to the point where the window would open.
    code = system.PICKER_WINDOWS.split('# An invisible window')[0]
    subprocess.run([sys.executable, '-c', code, 'Test', os.path.expanduser('~')], check=True, timeout=60)
server = subprocess.Popen([sys.executable, '-X', 'utf8', '-m', 'dashclip', '--no-window'], stdout=subprocess.PIPE, text=True)
try:
    url = server.stdout.readline().strip()
    page = urllib.request.urlopen(url, timeout=30).read().decode('utf-8')
    assert '<title>DashClip Manager</title>' in page
    base, key = url.split('/?k=')
    state = json.load(urllib.request.urlopen(base + '/api/state?k=' + key, timeout=30))
    assert state['aes'], state
finally:
    server.kill()
print('DashClip Manager', dashclip.__version__, 'works on Python', sys.version.split()[0])
