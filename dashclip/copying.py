"""Copy the selected clips, whole or in part, optionally decrypted.

Source files are only read; existing files are never overwritten."""

import datetime
import os
import shutil
import struct
import time

from . import crypto
from .cut import cut
from .i18n import t
from .join import stripped
from .library import parse_clip_name

CHUNK = 4 << 20
RETRIES = 4


class CopyError(Exception):
    pass


def inside(path, folder):
    path = os.path.normcase(os.path.realpath(path))
    folder = os.path.normcase(os.path.realpath(folder))
    try:
        return os.path.commonpath([path, folder]) == folder
    except ValueError:      # different drives
        return False


def check_destination(dest, sources):
    if not dest or not os.path.isabs(dest):
        raise CopyError(t('Enter the full path of the destination folder, e.g. D:\\Clips.'))
    if any(inside(dest, s) for s in sources):
        raise CopyError(t('The destination is inside the folder with the original recordings. Choose another place.'))
    if os.path.exists(dest) and not os.path.isdir(dest):
        raise CopyError(t('This is not a folder: %s') % dest)


def free_space(path):
    """Free disk space, even if the folder itself does not exist yet. None = unknown."""
    while path and not os.path.isdir(path):
        parent = os.path.dirname(path)
        if parent == path:
            return None
        path = parent
    try:
        return shutil.disk_usage(path).free
    except OSError:
        return None


def target_for(path, size, taken):
    """-> (path to write, whether the same file is already there or waiting to be copied)

    taken: {path: size} of files planned in the same operation."""
    base, ext = os.path.splitext(path)
    n = 1
    while True:
        candidate = path if n == 1 else '%s_%d%s' % (base, n, ext)
        existing = taken.get(os.path.normcase(candidate))
        if existing is None:
            if not os.path.exists(candidate):
                return candidate, False
            existing = os.path.getsize(candidate)
        if existing == size:
            return candidate, True
        n += 1


def _copy_bytes(src, part, size, on_bytes, cancelled, opener=lambda path: open(path, 'rb')):
    """Copy with retries: short drop-outs of the USB drive do not stop the whole operation."""
    done = 0
    failures = 0
    with open(part, 'wb') as out:
        while done < size:
            try:
                with opener(src) as f:
                    f.seek(done)
                    while done < size:
                        if cancelled():
                            raise InterruptedError
                        data = f.read(min(CHUNK, size - done))
                        if not data:
                            raise CopyError(t('The file is shorter than the system reports: %s') % os.path.basename(src))
                        try:
                            out.write(data)
                        except OSError as e:
                            raise CopyError(t('Cannot write the destination file: %s') % (e.strerror or e))
                        done += len(data)
                        failures = 0
                        on_bytes(len(data))
            except InterruptedError:
                raise
            except OSError:
                failures += 1
                if failures > RETRIES:
                    raise CopyError(t('The drive stopped responding at %s. Check the connection.')
                                    % os.path.basename(src))
                time.sleep(0.5 * failures)


def fragment_name(path, start):
    """Name of a cut clip: the time is moved by its start so that the recording time stays right."""
    folder, name = os.path.split(path)
    begin, camera = parse_clip_name(name)
    begin += datetime.timedelta(seconds=int(start))
    return os.path.join(folder, '%s-%s_fragment.mp4' % (begin.strftime('%Y-%m-%d_%H-%M-%S'), camera))


def _plan(files, dest, decrypt, on_saved, strip=False):
    """-> ([file with its target and how to copy it], number skipped)

    A file with 'cut' = (start, end) is a part of a clip. strip: leave out driving data and the place of the event."""
    planned, skipped, taken = [], 0, {}
    for f in files:
        if strip and f['rel'].lower().endswith('event.json'):
            continue
        try:
            plain = crypto.encrypted_size(f['path'])
        except OSError:
            plain = None        # copying itself will report the read error
        unlock = decrypt and plain is not None
        if unlock and 'camera' not in f and crypto.without_key(f['path']):
            continue        # event.json and thumb.png that only the car can read
        rel, size = f['rel'], plain if unlock else f['size']
        if unlock:
            rel = os.path.join(*[p for p in rel.replace('\\', '/').split('/') if p.lower() != 'encryptedclips'])
        part = f.get('cut')
        if part:
            # The exact size and a free name are only known after cutting.
            target = os.path.join(dest, fragment_name(rel, part[0]))
            size = min(size, int(size * ((60 if part[1] is None else min(part[1], 60)) - min(part[0], 60)) / 60) or 1)
        elif strip and 'camera' in f:
            target = os.path.join(dest, rel)
        else:
            target, same = target_for(os.path.join(dest, rel), size, taken)
            if same:
                skipped += 1
                if os.path.exists(target):
                    on_saved(target)
                continue
            taken[os.path.normcase(target)] = size
        planned.append({'src': f['path'], 'target': target, 'size': size, 'unlock': unlock, 'cut': part, 'strip': strip and 'camera' in f,
                        'locked': plain is not None and not unlock})
    return planned, skipped


def _check_clip(path):
    """A wrong key gives random bytes instead of the beginning of an MP4 file."""
    with open(path, 'rb') as f:
        if f.read(8)[4:] != b'ftyp':
            raise CopyError(t('The decrypted file is not a valid clip: %s') % os.path.basename(path)[:-5])


def _cut_file(p, part, report, cancelled, opener):
    start, end = p['cut'] or (0, None)
    make = stripped if p['strip'] else cut
    for attempt in range(RETRIES + 1):
        try:
            with opener(p['src']) as f, open(part, 'wb') as out:
                make(f, out, start, end, _counter([0], report), cancelled)
            return
        except InterruptedError:
            raise
        except OSError as e:
            if attempt == RETRIES:
                raise CopyError(t('Could not read or write the file: %s') % (e.strerror or e))
            time.sleep(0.5 * (attempt + 1))
        except (ValueError, struct.error, IndexError) as e:
            raise CopyError(t('Could not cut the clip: %s') % e)


def copy_files(files, dest, progress, cancelled, keys=None, decrypt=False, on_saved=lambda path: None, strip=False):
    """on_saved gets the path of every file that is now in the destination, also of those already there."""
    free = free_space(dest)
    planned, skipped = _plan(files, dest, decrypt, on_saved, strip)
    total = sum(p['size'] for p in planned)
    if free is not None and total > free:
        raise CopyError(t('Not enough space: %.1f GB needed, %.1f GB free.') % (total / 1e9, free / 1e9))

    failed = []
    copied = done = 0
    for i, p in enumerate(planned):
        target = p['target']
        name = os.path.basename(target)
        label = t('%d of %d: %s') % (i + 1, len(planned), name)
        part = target + '.part'
        report = lambda n: progress(label, done + min(n, p['size']), total)      # noqa: E731
        report(0)
        try:
            if p['strip'] and p['locked']:
                raise CopyError(t('Driving data can only be removed from a decrypted copy.'))
            if p['cut'] and p['locked']:
                raise CopyError(t('Part of an encrypted clip can only be saved decrypted.'))
            if p['unlock'] and not keys.has_key(p['src']):
                try:
                    keys.ensure([x['src'] for x in planned[i:i + crypto.BATCH] if x['unlock']], cancelled)
                except crypto.LockedError:
                    if not keys.has_key(p['src']):
                        raise
            os.makedirs(os.path.dirname(target), exist_ok=True)
            opener = keys.open if p['unlock'] else lambda path: open(path, 'rb')
            if p['cut'] or p['strip']:
                _cut_file(p, part, report, cancelled, opener)
                target, same = target_for(target, os.path.getsize(part), {})
                if same:
                    _remove(part)
                    skipped += 1
                    done += p['size']
                    continue
            else:
                _copy_bytes(p['src'], part, p['size'], _counter([0], report), cancelled, opener)
                if os.path.getsize(part) != p['size']:
                    raise CopyError(t('The size of the copy does not match: %s') % name)
                if p['unlock'] and name.lower().endswith('.mp4'):
                    _check_clip(part)
            os.replace(part, target)
            copied += 1
            on_saved(target)
        except InterruptedError:
            _remove(part)
            raise
        except (CopyError, crypto.LockedError, OSError, ValueError) as e:
            _remove(part)
            done += p['size']
            failed.append({'name': name, 'error': str(e)})
            # If the drive or the sign-in is gone, there is no point in trying more files.
            gone = not os.path.isdir(os.path.dirname(p['src'])) or not os.path.isdir(os.path.dirname(target))
            if gone or isinstance(e, crypto.AuthError):
                reason = t('not copied, the drive is not available') if gone else t('not copied, the sign-in has expired')
                failed.extend({'name': os.path.basename(x['target']), 'error': reason} for x in planned[i + 1:])
                break
            continue
        done += p['size']
        try:
            stat = os.stat(p['src'])
            os.utime(target, ns=(stat.st_atime_ns, stat.st_mtime_ns))
        except OSError:
            pass
    return {'copied': copied, 'skipped': skipped, 'failed': failed, 'dest': dest}


def _counter(seen, report):
    def add(n):
        seen[0] += n
        report(seen[0])
    return add


def _remove(path):
    try:
        os.remove(path)
    except OSError:
        pass
