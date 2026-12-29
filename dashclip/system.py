"""Things that depend on the operating system: drives, the folder picker, the program window."""

import os
import shutil
import string
import subprocess
import sys

from .i18n import t

WINDOWS = os.name == 'nt'
NO_WINDOW = 0x08000000 if WINDOWS else 0
REMOVABLE, FIXED = 2, 3


def data_dir():
    base = os.environ.get('LOCALAPPDATA') or os.path.join(os.path.expanduser('~'), '.local', 'share')
    return os.path.join(base, 'DashClip Manager')


def migrate():
    """Take over the data folder from when the program was called DashTrim."""
    new = data_dir()
    old = os.path.join(os.path.dirname(new), 'DashTrim')
    if os.path.exists(new) or not os.path.isdir(old):
        return
    try:
        os.rename(old, new)
    except OSError:
        pass        # the old program is still running; start with a clean folder


def drive_type(root):
    import ctypes
    return ctypes.windll.kernel32.GetDriveTypeW(root)


def _protect(data, undo):
    """Encrypt or decrypt data for the current Windows user (DPAPI)."""
    import ctypes
    from ctypes import wintypes

    class Blob(ctypes.Structure):
        _fields_ = [('size', wintypes.DWORD), ('data', ctypes.c_void_p)]

    buffer = ctypes.create_string_buffer(data, len(data))
    source, result = Blob(len(data), ctypes.addressof(buffer)), Blob()
    crypt32 = ctypes.windll.crypt32
    function = crypt32.CryptUnprotectData if undo else crypt32.CryptProtectData
    # 1: no windows with questions
    if not function(ctypes.byref(source), None, None, None, None, 1, ctypes.byref(result)):
        raise OSError('DPAPI')
    try:
        return ctypes.string_at(result.data, result.size)
    finally:
        free = ctypes.windll.kernel32.LocalFree
        free.argtypes = [ctypes.c_void_p]
        free(result.data)


def protect(data):
    return _protect(data, False)


def unprotect(data):
    return _protect(data, True)


def mark_running():
    """Lets the installer notice that the program is running."""
    if WINDOWS:
        import ctypes
        ctypes.windll.kernel32.CreateMutexW(None, False, 'DashClipManagerRunning')


def recycle(path):
    """Move a file to the Recycle Bin (Windows)."""
    import ctypes
    from ctypes import wintypes

    class FileOperation(ctypes.Structure):
        _pack_ = 1 if ctypes.sizeof(ctypes.c_void_p) == 4 else 8
        _fields_ = [('hwnd', wintypes.HWND), ('func', wintypes.UINT), ('source', ctypes.c_void_p),
                    ('target', ctypes.c_void_p), ('flags', wintypes.WORD), ('aborted', wintypes.BOOL),
                    ('mappings', ctypes.c_void_p), ('title', wintypes.LPCWSTR)]

    if not os.path.exists(path):
        raise FileNotFoundError(path)
    names = ctypes.create_unicode_buffer(path + '\0')       # a list that ends with two zeros
    # FO_DELETE; ALLOWUNDO | NOCONFIRMATION | SILENT | NOERRORUI | WANTNUKEWARNING
    op = FileOperation(func=3, source=ctypes.addressof(names), flags=0x40 | 0x10 | 0x4 | 0x400 | 0x4000)
    code = ctypes.windll.shell32.SHFileOperationW(ctypes.byref(op))
    if code or op.aborted or os.path.exists(path):
        raise OSError(t('could not move to the Recycle Bin (code %d)') % code)


def _windows_volumes():
    import ctypes
    k32 = ctypes.windll.kernel32
    k32.SetErrorMode(1)     # no "insert a disk" dialogs
    mask = k32.GetLogicalDrives()
    for i, letter in enumerate(string.ascii_uppercase):
        if not mask & (1 << i):
            continue
        root = letter + ':\\'
        kind = k32.GetDriveTypeW(root)
        if kind not in (REMOVABLE, FIXED):
            continue
        label = ctypes.create_unicode_buffer(261)
        if not k32.GetVolumeInformationW(root, label, 261, None, None, None, None, 0):
            continue        # e.g. an empty card reader
        yield root, label.value, kind == REMOVABLE


def _unix_volumes():
    bases = ['/Volumes'] if sys.platform == 'darwin' else [
        os.path.join(p, os.environ.get('USER', '')) for p in ('/media', '/run/media')] + ['/mnt']
    for base in bases:
        try:
            names = sorted(os.listdir(base))
        except OSError:
            continue
        for name in names:
            path = os.path.join(base, name)
            if os.path.ismount(path) or os.path.isdir(os.path.join(path, 'TeslaCam')):
                yield path, name, True


def list_drives():
    """Drives with a TeslaCam folder and other removable drives."""
    drives = []
    for root, label, removable in (_windows_volumes() if WINDOWS else _unix_volumes()):
        cam = os.path.join(root, 'TeslaCam')
        tesla = os.path.isdir(cam)      # USB SSDs report themselves as fixed, so the folder decides
        if not tesla and not removable:
            continue
        try:
            usage = shutil.disk_usage(root)
        except OSError:
            continue
        drives.append({'path': cam if tesla else root, 'name': root.rstrip('\\') if WINDOWS else label,
                       'label': label, 'tesla': tesla, 'removable': removable, 'total': usage.total, 'free': usage.free})
    return sorted(drives, key=lambda d: not d['tesla'])


# Windows: the system dialog called directly, because the Python in the installer comes without tkinter.
PICKER_WINDOWS = r'''
import ctypes, sys, uuid
from ctypes import byref, c_void_p, c_wchar_p, wintypes
ole32, shell32, user32 = ctypes.OleDLL("ole32"), ctypes.OleDLL("shell32"), ctypes.windll.user32
def guid(text): return ctypes.create_string_buffer(uuid.UUID(text).bytes_le, 16)
def call(obj, index, types, *args):
    table = ctypes.cast(obj, ctypes.POINTER(ctypes.POINTER(c_void_p))).contents
    return ctypes.WINFUNCTYPE(ctypes.HRESULT, c_void_p, *types)(table[index])(obj, *args)
try: ctypes.windll.shcore.SetProcessDpiAwareness(1)
except (AttributeError, OSError): pass
ole32.CoInitialize(None)
dialog = c_void_p()
ole32.CoCreateInstance(guid("DC1C5A9C-E88A-4DDE-A5A1-60F82A20AEF7"), None, 1, guid("D57C7288-D4AD-4768-BE02-9D969532D960"), byref(dialog))
options = wintypes.DWORD()
call(dialog, 10, [c_void_p], byref(options))                                # GetOptions
call(dialog, 9, [wintypes.DWORD], options.value | 0x20 | 0x40)              # SetOptions: folders, real paths only
call(dialog, 17, [c_wchar_p], sys.argv[1])                                  # SetTitle
if sys.argv[2]:
    start = c_void_p()
    try:
        shell32.SHCreateItemFromParsingName(c_wchar_p(sys.argv[2]), None, guid("43826D1E-E718-42EE-BC55-A1E261C37BFE"), byref(start))
        call(dialog, 12, [c_void_p], start)                                 # SetFolder
    except OSError: pass
# An invisible window on top of the others, so that the dialog does not open behind the browser.
user32.CreateWindowExW.restype = wintypes.HWND
user32.CreateWindowExW.argtypes = [wintypes.DWORD, c_wchar_p, c_wchar_p, wintypes.DWORD] + [ctypes.c_int] * 4 + [c_void_p] * 4
user32.SetForegroundWindow.argtypes = [wintypes.HWND]
width, height = user32.GetSystemMetrics(0), user32.GetSystemMetrics(1)
owner = user32.CreateWindowExW(0x88, "Static", sys.argv[1], 0x80000000, width // 5, height // 5, width // 2, height // 2,
                               None, None, None, None)
user32.SetForegroundWindow(owner)
try: call(dialog, 3, [wintypes.HWND], owner)                                # Show
except OSError as e:
    if e.winerror & 0xFFFFFFFF == 0x800704C7: sys.exit(0)                   # cancelled
    raise
item, name = c_void_p(), c_void_p()
call(dialog, 20, [c_void_p], byref(item))                                   # GetResult
call(item, 5, [ctypes.c_uint, c_void_p], 0x80058000, byref(name))           # GetDisplayName: the path
sys.stdout.buffer.write(ctypes.wstring_at(name.value).encode("utf-8"))
'''

PICKER = r'''
import sys, tkinter
from tkinter import filedialog
root = tkinter.Tk()
root.withdraw()
root.attributes("-topmost", True)
root.update()
path = filedialog.askdirectory(parent=root, title=sys.argv[1], initialdir=sys.argv[2] or None)
sys.stdout.buffer.write((path or "").encode("utf-8"))
'''


def pick_folder(title, initial=''):
    """The system folder picker, in a separate process. -> path or None (cancelled)"""
    while initial and not os.path.isdir(initial) and os.path.dirname(initial) != initial:
        initial = os.path.dirname(initial)
    result = subprocess.run([sys.executable, '-c', PICKER_WINDOWS if WINDOWS else PICKER, title, initial or ''], stdin=subprocess.DEVNULL,
                            stdout=subprocess.PIPE, stderr=subprocess.PIPE, creationflags=NO_WINDOW)
    if result.returncode:
        raise OSError(t('Could not open the folder picker. Type the path instead.'))
    path = result.stdout.decode('utf-8').strip()
    return os.path.normpath(path) if path else None


def open_folder(path):
    if WINDOWS:
        os.startfile(path)
    else:
        subprocess.Popen(['open' if sys.platform == 'darwin' else 'xdg-open', path])


def find_browser():
    if WINDOWS:
        bases = [os.environ.get(v) for v in ('ProgramFiles(x86)', 'ProgramFiles', 'LOCALAPPDATA')]
        for rel in (r'Microsoft\Edge\Application\msedge.exe', r'Google\Chrome\Application\chrome.exe'):
            for base in bases:
                if base and os.path.isfile(os.path.join(base, rel)):
                    return os.path.join(base, rel)
        return None
    for name in ('google-chrome', 'chromium', 'chromium-browser', 'microsoft-edge'):
        if shutil.which(name):
            return shutil.which(name)
    return None


def open_window(url):
    """The program window: Edge/Chrome without an address bar, or else the default browser."""
    browser = find_browser()
    if browser:
        subprocess.Popen([browser, '--app=' + url, '--user-data-dir=' + os.path.join(data_dir(), 'window'),
                          '--no-first-run', '--no-default-browser-check', '--window-size=1500,940',
                          '--autoplay-policy=no-user-gesture-required',
                          '--disable-features=Translate,msEdgeTranslate'],
                         stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    else:
        import webbrowser
        webbrowser.open(url)
