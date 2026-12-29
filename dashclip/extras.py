"""Add-ons downloaded only when they are needed and the user agrees.

aes     pycryptodome    decrypting clips

They go to the program's data folder, not into the Python installation."""

import importlib
import os
import subprocess
import sys

from . import system
from .i18n import t

PACKAGES = {'aes': ('pycryptodome', '4.8.1')}
FOLDER = os.path.join(system.data_dir(), 'addons', 'py%d%d' % sys.version_info[:2])


def load_aes():
    if FOLDER not in sys.path:
        sys.path.append(FOLDER)
    return importlib.import_module('Crypto.Cipher.AES')


def has_aes():
    try:
        load_aes()
        return True
    except ImportError:
        return False


def install(name, progress, cancelled):
    package, version = PACKAGES[name]
    progress(t('Downloading %s from pypi.org') % package, 0, 0)
    os.makedirs(FOLDER, exist_ok=True)
    proc = subprocess.Popen(
        [sys.executable, '-m', 'pip', 'install', '--target', FOLDER, '--upgrade', '--no-deps', '--only-binary', ':all:',
         '--no-input', '--disable-pip-version-check', '--progress-bar', 'off', '%s==%s' % (package, version)],
        stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, creationflags=system.NO_WINDOW)
    while True:
        try:
            output, _ = proc.communicate(timeout=0.5)
            break
        except subprocess.TimeoutExpired:
            if cancelled():
                proc.kill()
                proc.communicate()
                raise InterruptedError
    importlib.invalidate_caches()
    if proc.returncode or not has_aes():
        lines = output.decode('utf-8', 'replace').strip().splitlines()
        raise OSError(t('Could not download the add-on %s: %s') % (package, lines[-1] if lines else t('unknown error')))
    return {'installed': name}
