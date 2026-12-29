"""Builds the Windows installer and the portable ZIP: python installer/build.py

Result: build/DashClip-Manager-Setup-X.Y.Z.exe and build/DashClip-Manager-X.Y.Z-portable.zip.
The installer needs Inno Setup 6 (https://jrsoftware.org/isinfo.php)."""

import hashlib
import os
import re
import shutil
import subprocess
import sys
import urllib.request
import zipfile

HERE = os.path.dirname(os.path.abspath(__file__))
REPO = os.path.dirname(HERE)
BUILD = os.path.join(REPO, 'build')
APP = os.path.join(BUILD, 'app')

# The official embeddable package. The checksum is on python.org, on the page of the release.
PYTHON = '3.14.11'
PYTHON_URL = 'https://www.python.org/ftp/python/%s/python-%s-embed-amd64.zip' % (PYTHON, PYTHON)
PYTHON_SHA256 = '52b9775fe08eb7344068fb2ea161482cd78fdccbbe921603271cd60aaaec5964'

STARTER = '@echo off\r\ncd /d "%~dp0"\r\nstart "" "python\\pythonw.exe" -m dashclip %*\r\n'


def version():
    with open(os.path.join(REPO, 'dashclip', '__init__.py'), encoding='utf-8') as f:
        return re.search(r'__version__ = "([\d.]+)"', f.read()).group(1)


def download(url, sha256):
    path = os.path.join(BUILD, url.rsplit('/', 1)[1])
    if not os.path.exists(path):
        print('Downloading', url, flush=True)
        with urllib.request.urlopen(url, timeout=120) as r, open(path, 'wb') as f:
            shutil.copyfileobj(r, f)
    with open(path, 'rb') as f:
        if hashlib.sha256(f.read()).hexdigest() != sha256:
            raise SystemExit('Wrong checksum: ' + path)
    return path


def prepare():
    """build/app: python/ (Python), program/ (DashClip Manager and pycryptodome), licenses."""
    shutil.rmtree(APP, ignore_errors=True)
    python, program = os.path.join(APP, 'python'), os.path.join(APP, 'program')
    os.makedirs(program)
    with zipfile.ZipFile(download(PYTHON_URL, PYTHON_SHA256)) as z:
        z.extractall(python)
    # Python looks for modules only in the folders listed in this file.
    short = ''.join(PYTHON.split('.')[:2])
    with open(os.path.join(python, 'python%s._pth' % short), 'w', encoding='ascii') as f:
        f.write('python%s.zip\n.\n..\\program\n' % short)
    shutil.copytree(os.path.join(REPO, 'dashclip'), os.path.join(program, 'dashclip'),
                    ignore=shutil.ignore_patterns('__pycache__'))
    subprocess.run([sys.executable, '-m', 'pip', 'install', '--target', program, '--no-deps', '--no-compile', '--require-hashes',
                    '--only-binary', ':all:', '--platform', 'win_amd64', '--python-version', '.'.join(PYTHON.split('.')[:2]),
                    '--disable-pip-version-check', '-r', os.path.join(HERE, 'requirements.txt')], check=True)
    shutil.rmtree(os.path.join(program, 'Crypto', 'SelfTest'))
    for name in ('LICENSE', 'README.md', 'README.pl.md', 'THIRD_PARTY_NOTICES.md'):
        shutil.copy(os.path.join(REPO, name), os.path.join(APP, name + ('.txt' if name == 'LICENSE' else '')))
    shutil.copytree(os.path.join(REPO, 'docs'), os.path.join(APP, 'docs'))
    shutil.copy(os.path.join(HERE, 'dashclip.ico'), APP)


def portable(name):
    path = os.path.join(BUILD, '%s-portable.zip' % name)
    with zipfile.ZipFile(path, 'w', zipfile.ZIP_DEFLATED, compresslevel=9) as z:
        z.writestr('DashClip Manager/DashClip Manager.bat', STARTER)
        for folder, _, files in os.walk(APP):
            for file in files:
                full = os.path.join(folder, file)
                z.write(full, os.path.join('DashClip Manager', os.path.relpath(full, APP)))
    return path


def find_inno():
    for base in (os.environ.get('ProgramFiles(x86)'), os.environ.get('ProgramFiles'),
                 os.path.join(os.environ.get('LOCALAPPDATA') or '', 'Programs')):
        path = os.path.join(base or '', 'Inno Setup 6', 'ISCC.exe')
        if os.path.isfile(path):
            return path
    return shutil.which('ISCC')


def main():
    os.makedirs(BUILD, exist_ok=True)
    number = version()
    prepare()
    print(portable('DashClip-Manager-' + number))
    inno = find_inno()
    if not inno:
        raise SystemExit('Inno Setup 6 not found, so there is only the portable ZIP.')
    subprocess.run([inno, '/Qp', '/DVersion=' + number, os.path.join(HERE, 'setup.iss')], check=True)
    print(os.path.join(BUILD, 'DashClip-Manager-Setup-%s.exe' % number))


if __name__ == '__main__':
    main()
