"""The archive: a folder on the computer where recordings are kept, and an index of what is in it.

The index makes marking recordings fast. It may be out of date, so before deleting anything the
files themselves are compared (see verify)."""

import datetime
import json
import os
import threading

from . import crypto
from .copying import inside
from .library import parse_clip_name, walk

SAMPLE = 1 << 16


def _key(name):
    parsed = parse_clip_name(name)
    return parsed and '%s %s' % (parsed[0].isoformat(), parsed[1])


class Archive:
    def __init__(self, index):
        self.index = index
        self.folder = ''
        self.updated = None
        self.files = {}         # recording time and camera -> {path in the archive: size}
        self._lock = threading.RLock()
        try:
            with open(index, encoding='utf-8') as f:
                data = json.load(f)
            self.folder, self.updated, self.files = data['folder'], data['updated'], data['files']
        except (OSError, ValueError, KeyError, TypeError):
            pass

    def available(self):
        return bool(self.folder) and os.path.isdir(self.folder)

    def count(self):
        with self._lock:
            return sum(map(len, self.files.values()))

    def size(self):
        """Bytes taken by the recordings in the archive."""
        with self._lock:
            return sum(sum(copies.values()) for copies in self.files.values())

    def save(self):
        with self._lock:
            data = json.dumps({'folder': self.folder, 'updated': self.updated, 'files': self.files}, ensure_ascii=False)
            os.makedirs(os.path.dirname(self.index), exist_ok=True)
            with open(self.index + '.tmp', 'w', encoding='utf-8') as f:
                f.write(data)
            os.replace(self.index + '.tmp', self.index)

    def use(self, folder):
        with self._lock:
            if os.path.normcase(folder) != os.path.normcase(self.folder):
                self.folder, self.updated, self.files = folder, None, {}
                self.save()

    def scan(self, progress, cancelled):
        """Read the whole archive folder and replace the index."""
        folder, found = self.folder, {}
        for path, entries in walk(folder, progress, cancelled):
            for entry in entries:
                key = _key(entry.name)
                if key:
                    try:
                        found.setdefault(key, {})[os.path.relpath(entry.path, folder)] = entry.stat().st_size
                    except OSError:
                        continue
        with self._lock:
            if folder == self.folder:
                self.files = found
                self.updated = datetime.datetime.now().isoformat(timespec='seconds')
                self.save()

    def add(self, path):
        """Remember a file that was just saved. Files outside the archive are ignored."""
        key = _key(os.path.basename(path))
        if key and self.folder and inside(path, self.folder):
            with self._lock:
                self.files.setdefault(key, {})[os.path.relpath(path, self.folder)] = os.path.getsize(path)

    def forget(self, path):
        key = _key(os.path.basename(path))
        if key and self.folder and inside(path, self.folder):
            with self._lock:
                self.files.get(key, {}).pop(os.path.relpath(path, self.folder), None)

    def _candidates(self, clip):
        """Archived files with the same time, camera and size. A decrypted copy counts as well."""
        with self._lock:
            files = dict(self.files.get(_key(os.path.basename(clip['path'])), {}))
        if not files:
            return []
        sizes = {clip['size']}
        if clip.get('encrypted') and clip['size'] not in files.values():
            if 'plain' not in clip:
                try:
                    clip['plain'] = crypto.encrypted_size(clip['path'])
                except OSError:
                    return []
            sizes.add(clip['plain'])
        return [(rel, size) for rel, size in files.items() if size in sizes]

    def covers(self, root):
        """The opened folder is the archive itself or a part of it."""
        return self.available() and inside(root, self.folder)

    def matches(self, library):
        """-> ids of clips that are in the archive according to the index"""
        if not self.available() or self.covers(library.root):
            return []
        holds_archive = inside(self.folder, library.root)
        found = [i for i, clip in enumerate(library.clips)
                 if self._candidates(clip) and not (holds_archive and inside(clip['path'], self.folder))]
        # The archive opened through another path (a mapped drive) must not look like a second copy.
        if found and self._is_original(library.clips[found[0]]):
            return []
        return found

    def _is_original(self, clip):
        for rel, _ in self._candidates(clip):
            try:
                if os.path.samefile(os.path.join(self.folder, rel), clip['path']):
                    return True
            except OSError:
                continue
        return False

    def verify(self, clip, opener):
        """Whether the archive really holds another copy of this clip: looks at the files, not the index."""
        for rel, size in self._candidates(clip):
            path = os.path.join(self.folder, rel)
            try:
                if os.path.getsize(path) != size:
                    continue
                # The same file seen through another path (a mapped drive, a link) is not a copy.
                if os.path.samefile(path, clip['path']):
                    continue
                if _same_content(clip, path, size, opener):
                    return True
            except OSError:
                continue
        return False


def _same_content(clip, path, size, opener):
    """Compare the beginning, middle and end; reading everything would take as long as copying."""
    try:
        source = open(clip['path'], 'rb') if size == clip['size'] else opener(clip['path'])
    except crypto.LockedError:
        return True         # decrypted copy, but not signed in: time, camera and exact size agree
    with source, open(path, 'rb') as copy:
        for start in {0, max(0, size // 2 - SAMPLE // 2), max(0, size - SAMPLE)}:
            source.seek(start)
            copy.seek(start)
            if source.read(SAMPLE) != copy.read(SAMPLE):
                return False
    return True
