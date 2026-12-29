"""Start with: python -m dashclip [FOLDER] [--port N] [--no-window]"""

import argparse
import os
import sys
import time
import traceback

from . import server, system
from .i18n import t


def main():
    parser = argparse.ArgumentParser(prog='dashclip', description='Manager for Tesla dashcam clips')
    parser.add_argument('folder', nargs='?', help='folder with recordings to open right away')
    parser.add_argument('--port', type=int, default=0)
    parser.add_argument('--no-window', action='store_true', help='only run the server and print its address')
    args = parser.parse_args()
    system.mark_running()
    system.migrate()
    app, url = server.start(args.port)
    if args.folder:
        app.post_open({'path': args.folder})
    if args.no_window:
        print(url, flush=True)
        while True:
            time.sleep(3600)
    system.open_window(url)
    while not app.idle(15):
        time.sleep(1)


def fatal(text):
    log = os.path.join(system.data_dir(), 'error.txt')
    try:
        os.makedirs(os.path.dirname(log), exist_ok=True)
        with open(log, 'w', encoding='utf-8') as f:
            f.write(text)
    except OSError:
        pass
    if system.WINDOWS:
        import ctypes
        ctypes.windll.user32.MessageBoxW(None, t('The program could not start.\n\n%s\n\nDetails: %s')
                                         % (text.strip().splitlines()[-1], log), 'DashClip Manager', 0x10)


if __name__ == '__main__':
    if sys.stdout is None:          # pythonw: no console
        sys.stdout = open(os.devnull, 'w')
    if sys.stderr is None:
        sys.stderr = open(os.devnull, 'w')
    try:
        main()
    except KeyboardInterrupt:
        pass
    except Exception:
        traceback.print_exc()
        fatal(traceback.format_exc())
        sys.exit(1)
