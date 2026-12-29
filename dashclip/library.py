"""Find Tesla recordings in a folder and arrange them into events and drives.

Works the same for the USB drive and for folders on the computer. Never writes anything."""

import datetime
import json
import os
import re
from concurrent.futures import ThreadPoolExecutor

from . import crypto
from .i18n import t

CAMERAS = ('front', 'back', 'left_repeater', 'right_repeater', 'left_pillar', 'right_pillar')
# 2026-10-11_12-49-30-front.mp4; anything may follow the camera name, e.g. "_Downtown_Main-Street".
CLIP_NAME = re.compile(r'^(\d{4}-\d\d-\d\d)_(\d\d-\d\d-\d\d)-(%s)([_. (-].*)?\.mp4$' % '|'.join(CAMERAS), re.I)
CATEGORIES = {'recentclips': 'recent', 'savedclips': 'saved', 'sentryclips': 'sentry'}
ENCRYPTED_DIR = 'encryptedclips'
SKIP_DIRS = {'system volume information', '$recycle.bin', 'windows', 'program files', 'program files (x86)',
             'programdata', 'appdata', 'node_modules', '.git', '.trash', '.trashes'}
MAX_DEPTH = 10
SESSION_GAP = 150      # seconds between the starts of minutes; a longer break = a new drive
CLIP_SECONDS = 60


def parse_clip_name(name):
    """-> (start as naive local time of the car, camera) or None"""
    m = CLIP_NAME.match(name)
    if not m:
        return None
    try:
        start = datetime.datetime.strptime(m.group(1) + ' ' + m.group(2), '%Y-%m-%d %H-%M-%S')
    except ValueError:
        return None
    return start, m.group(3).lower()


def split_parts(path):
    drive, rest = os.path.splitdrive(path)
    return drive, [p for p in re.split(r'[\\/]+' if os.name == 'nt' else r'/+', rest) if p]


def locate(folder, root):
    """-> (category, category folder, relative path kept when copying)"""
    drive, parts = split_parts(folder)
    for i in range(len(parts) - 1, -1, -1):
        category = CATEGORIES.get(parts[i].lower())
        if category:
            first = i - 1 if i and parts[i - 1].lower() == ENCRYPTED_DIR else i
            return category, (drive, tuple(parts[:i + 1])), os.path.join(*parts[first:])
    rel = os.path.relpath(folder, root)
    if rel == '.':
        rel = os.path.basename(folder.rstrip('\\/'))   # '' for the root of a drive
    return None, None, rel


def walk(root, progress, cancelled):
    """Yield (folder, [file entries]). Folders that cannot be read are skipped."""
    stack = [(root, 0)]
    seen = 0
    while stack:
        if cancelled():
            raise InterruptedError
        folder, depth = stack.pop()
        files = []
        try:
            with os.scandir(folder) as it:
                for entry in it:
                    try:
                        if entry.is_dir(follow_symlinks=False):
                            junction = getattr(entry, 'is_junction', None)
                            if (depth < MAX_DEPTH and entry.name.lower() not in SKIP_DIRS
                                    and not (junction and junction())):
                                stack.append((entry.path, depth + 1))
                        elif not entry.name.startswith('._'):
                            files.append(entry)
                    except OSError:
                        continue
        except OSError:
            if folder == root:
                raise
            continue
        seen += len(files)
        progress(t('Looking for recordings'), seen, 0)
        yield folder, files


def read_event(path, opener):
    try:
        with opener(path) as f:
            data = json.loads(f.read().decode('utf-8-sig'))
        return data if isinstance(data, dict) else {}
    except (OSError, ValueError, crypto.LockedError):
        return {}


def _encrypted(path):
    try:
        return crypto.encrypted_size(path) is not None
    except OSError:
        return False


def _number(value):
    try:
        return float(value)
    except (TypeError, ValueError):
        return None


def _folder_time(group):
    """An event folder is named after the time of the event. Needed when event.json cannot be read."""
    if not group['single'] or group['category'] not in ('saved', 'sentry'):
        return None
    try:
        return datetime.datetime.strptime(os.path.basename(group['folder']), '%Y-%m-%d_%H-%M-%S').isoformat()
    except ValueError:
        return None


def _describe(group, event):
    lat, lon = _number(event.get('est_lat')), _number(event.get('est_lon'))
    if not lat and not lon:
        lat = lon = None
    try:
        time = datetime.datetime.fromisoformat(str(event.get('timestamp'))).replace(tzinfo=None).isoformat()
    except ValueError:
        time = _folder_time(group)
    reason = str(event.get('reason') or '')
    if group['category'] == 'other' and event:
        group['category'] = 'sentry' if reason.startswith('sentry') else 'saved'
    group.update(event_time=time, reason=reason, city=str(event.get('city') or ''),
                 street=str(event.get('street') or ''), lat=lat, lon=lon)


class Library:
    def __init__(self, root, opener=lambda path: open(path, 'rb')):
        self.root = os.path.abspath(root)
        self.opener = opener
        self.clips = []        # clip id = index
        self.groups = []
        self.ignored = 0       # .mp4 files with an unknown name or a repeated camera

    def scan(self, progress=lambda *a: None, cancelled=lambda: False):
        buckets = {}
        events = {}
        for folder, files in walk(self.root, progress, cancelled):
            found = []
            extras = {}
            for entry in files:
                name = entry.name.lower()
                if name.endswith('.mp4') and name != 'event.mp4':
                    parsed = parse_clip_name(entry.name)
                    if parsed is None:
                        self.ignored += 1
                        continue
                    try:
                        found.append((parsed[0], parsed[1], entry.name, entry.stat().st_size))
                    except OSError:
                        self.ignored += 1
                elif name in ('event.json', 'thumb.png', 'event.mp4'):
                    try:
                        extras[name] = (entry.path, entry.stat().st_size)
                    except OSError:
                        pass
            if not found:
                continue
            category, base, rel = locate(folder, self.root)
            # Recent clips may be split into day folders; join them into continuous drives.
            single = category in ('saved', 'sentry') or 'event.json' in extras
            key = ('recent', base) if category == 'recent' and not single else ('dir', folder)
            bucket = buckets.setdefault(key, {'category': category, 'single': single, 'folder': folder,
                                              'extras': extras, 'rel': rel, 'items': []})
            encrypted = ENCRYPTED_DIR in (p.lower() for p in split_parts(folder)[1])
            for start, camera, name, size in found:
                bucket['items'].append((start, camera, os.path.join(folder, name), os.path.join(rel, name),
                                        size, encrypted))
            if 'event.json' in extras:
                events[key] = extras['event.json'][0]

        progress(t('Reading event descriptions'), 0, len(events))
        with ThreadPoolExecutor(8) as pool:
            info = dict(zip(events, pool.map(lambda p: read_event(p, self.opener), events.values())))
        for key, bucket in buckets.items():
            self._add_bucket(bucket, info.get(key, {}))
        self.groups.sort(key=lambda g: g['start'], reverse=True)
        for i, group in enumerate(self.groups):
            group['id'] = i
            for n, minute in enumerate(group['minutes']):
                for clip in minute['clips'].values():
                    self.clips[clip['id']]['at'] = (i, n)
        self._find_encrypted(progress, cancelled)
        return self

    def _find_encrypted(self, progress, cancelled):
        """Outside EncryptedClips, detect encryption from the header of one camera per minute."""
        minutes = [m['clips'] for g in self.groups for m in g['minutes']
                   if not any(c['encrypted'] for c in m['clips'].values())]

        def check(clips):
            if cancelled():
                raise InterruptedError
            if _encrypted(self.clips[next(iter(clips.values()))['id']]['path']):
                for clip in clips.values():
                    clip['encrypted'] = self.clips[clip['id']]['encrypted'] = True
        progress(t('Checking for encryption'), 0, 0)
        with ThreadPoolExecutor(8) as pool:
            list(pool.map(check, minutes))

    def event_files(self):
        """Descriptions and thumbnails of encrypted events; the car encrypts them along with the clips."""
        return [e['path'] for g in self.groups for e in g['extras']
                if not e['name'].lower().endswith('.mp4') and any(c['encrypted'] for m in g['minutes'] for c in m['clips'].values())]

    def refresh_events(self):
        """Fill in event descriptions that could be decrypted after signing in."""
        for group in self.groups:
            for extra in group['extras']:
                if extra['name'].lower() == 'event.json' and not group['reason']:
                    _describe(group, read_event(extra['path'], self.opener))

    def _add_bucket(self, bucket, event):
        minutes = {}
        for item in sorted(bucket['items'], key=lambda i: (i[0], i[2])):
            clips = minutes.setdefault(item[0], {})
            if item[1] in clips:
                self.ignored += 1
                continue
            clips[item[1]] = item
        runs, last = [], None
        for start in sorted(minutes):
            if last is None or (not bucket['single'] and (start - last).total_seconds() > SESSION_GAP):
                runs.append([])
            runs[-1].append((start, minutes[start]))
            last = start
        for run in runs:
            self._add_group(bucket, event, run)

    def _add_group(self, bucket, event, run):
        out = []
        cameras = set()
        for start, by_camera in run:
            clips = {}
            for camera, (_, _, path, rel, size, encrypted) in by_camera.items():
                clips[camera] = {'id': len(self.clips), 'size': size, 'encrypted': encrypted}
                self.clips.append({'path': path, 'rel': rel, 'size': size, 'camera': camera, 'encrypted': encrypted})
                cameras.add(camera)
            out.append({'start': start.isoformat(), 'clips': clips})
        group = {
            'category': bucket['category'] or 'other', 'single': bucket['single'], 'start': out[0]['start'],
            'end': (run[-1][0] + datetime.timedelta(seconds=CLIP_SECONDS)).isoformat(),
            'folder': bucket['folder'], 'cameras': [c for c in CAMERAS if c in cameras], 'minutes': out,
            'thumb': bucket['single'] and 'thumb.png' in bucket['extras'],
            'extras': [{'name': os.path.basename(p), 'path': p, 'size': s,
                        'rel': os.path.join(bucket['rel'], os.path.basename(p))}
                       for p, s in bucket['extras'].values()] if bucket['single'] else [],
        }
        _describe(group, event)
        self.groups.append(group)

    def as_dict(self):
        groups = [{k: v for k, v in g.items() if k not in ('extras', 'single')} for g in self.groups]
        return {'root': self.root, 'ignored': self.ignored, 'groups': groups}

    def files_for(self, clip_ids, cuts=()):
        """Files to copy: whole clips, parts (id, start, end) and the description and thumbnail of their events."""
        wanted = set(clip_ids)
        files = [self.clips[i] for i in sorted(wanted)]
        files += [dict(self.clips[i], cut=(start, end)) for i, start, end in sorted(cuts, key=lambda c: c[:2])]
        wanted.update(c[0] for c in cuts)
        for group in self.groups:
            if group['extras'] and any(c['id'] in wanted for m in group['minutes'] for c in m['clips'].values()):
                files.extend(group['extras'])
        return files
