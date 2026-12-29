"""Delete recordings: to the Recycle Bin on the computer, permanently on USB drives (they have no Recycle Bin)."""

import os
import time

from . import system
from .i18n import t

RETRIES = 12        # the player may not have released the file yet


def is_permanent(root):
    """Whether deleting from this folder cannot be undone."""
    if not system.WINDOWS:
        return True
    drive = os.path.splitdrive(os.path.abspath(root))[0] + '\\'
    # An SSD from the car reports itself as fixed, but a Recycle Bin there would not free space for the car.
    return system.drive_type(drive) != system.FIXED or os.path.isdir(os.path.join(drive, 'TeslaCam'))


def _remove(path, permanent):
    for attempt in range(RETRIES):
        try:
            if permanent:
                os.remove(path)
            else:
                system.recycle(path)
            return
        except FileNotFoundError:
            return
        except OSError:
            if attempt == RETRIES - 1:
                raise
            time.sleep(0.25)


def delete(library, clip_ids, permanent, progress, cancelled, on_deleted=lambda path: None):
    wanted = set(clip_ids)
    clips = [library.clips[i] for i in sorted(wanted)]
    failed, deleted, freed = [], 0, 0
    for i, clip in enumerate(clips):
        if cancelled():
            break
        name = os.path.basename(clip['path'])
        progress(t('%d of %d: %s') % (i + 1, len(clips), name), i, len(clips))
        try:
            _remove(clip['path'], permanent)
            deleted += 1
            freed += clip['size']
            on_deleted(clip['path'])
        except OSError as e:
            failed.append({'name': name, 'error': e.strerror or str(e)})
    _tidy_events(library, wanted, permanent)
    return {'deleted': deleted, 'freed': freed, 'failed': failed, 'permanent': permanent,
            'stopped': deleted + len(failed) < len(clips)}


def _tidy_events(library, wanted, permanent):
    """Once the last clip of an event is gone, remove its description, thumbnail and empty folder."""
    for group in library.groups:
        if not group['single'] or not any(c['id'] in wanted for m in group['minutes'] for c in m['clips'].values()):
            continue
        folder = group['folder']
        extras = {os.path.basename(e['path']) for e in group['extras']}
        try:
            if any(n.lower().endswith('.mp4') and n not in extras for n in os.listdir(folder)):
                continue
            for extra in group['extras']:
                _remove(extra['path'], permanent)
            if group['extras'] or group['category'] in ('saved', 'sentry'):
                os.rmdir(folder)        # only removes an empty folder
        except OSError:
            pass
