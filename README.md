# DashClip Manager

**English** · [Polski](README.pl.md)

Watch Tesla dashcam and Sentry clips straight from the USB drive or from a folder on your computer: 4 or 6 cameras in
sync. Copy whole recordings or just the part you need, archive recordings and see which ones you already have, delete
what you don't need, and decrypt clips from your own car.

> Unofficial program, not affiliated with Tesla, Inc.

![DashClip Manager window](docs/window.png)

![Advanced editing](docs/editor.png)

## Getting started (Windows 10/11, 64-bit)

Download `DashClip-Manager-Setup-….exe` from [Releases](https://github.com/audible7066/DashClip-Manager/releases) and run
it. It needs neither administrator rights nor Python. The window opens in Edge or Chrome, and the program ends by itself
when you close it (after finishing any copying in progress).

The installer is not digitally signed, so Windows may show “Windows protected your PC”. Click “More info”, then “Run
anyway”. The checksums of the files are in `SHA256SUMS.txt`, and you can see on GitHub how they were built.

If you prefer not to install anything, extract the `portable` ZIP and start `DashClip Manager.bat`.

The interface is available in English and Polish. Change the language on the start screen or in the top bar.

**From source:** with Python 3.9 or later, download the repository and double-click `DashClip.bat`. On macOS and Linux run
`python3 -m dashclip`. Decryption then needs one extra package, pycryptodome; the program offers to download it when
necessary.

## Using it

- **Source:** a USB drive with a `TeslaCam` folder appears by itself. A folder on the computer can be a whole
  `TeslaCam`, a single event or a folder with many copies.
- **Selecting recordings:** tick the box next to a recording (Shift + click for a range).
- **Selecting a part:** drag along the upper bar of the timeline. The light handles change where the selection starts
  and ends. Clicking the bar selects a whole minute. For precise edges, press I (start) and O (end) at the playback
  position.
- **Copying:** choose the cameras and a folder. The `SentryClips`, `SavedClips` and `RecentClips` subfolders are kept,
  along with the event description and thumbnail.
- **Parts** are cut without re-encoding, so quality and driving data are kept. They start up to about half a second
  before the chosen point, because a clip has to begin with a keyframe. Every camera and minute is still a separate
  file, with `_fragment` in its name and the time moved to the start of the part.
- **Advanced editing:** put together one film from shots of different cameras, in any order. Choose a camera, select a
  part on the timeline and press “Add to film”; click a shot to change it, drag shots to reorder them. The frames are
  copied unchanged whenever that is possible. On cars with Hardware 4 the front camera records a larger picture than the
  others, so a film that mixes them needs a choice: separate files without any loss (the default), or one film in which
  the front stays original and only the other shots are encoded again. Date, time and camera name,
  driving data (speed, gear, turn signals, steering, pedals, Autopilot) and GPS coordinates can be added to the picture,
  each separately; that always means encoding. Nothing is ever encoded without asking.
- **Hidden data:** the car stores speed, GPS position and other driving data inside the recordings, and copies keep them.
  When copying or saving a film you can choose to remove them, for example before publishing; the picture stays unchanged,
  and `event.json` (which contains the place) is left out. The archive always keeps everything.
- **Archive:** set a folder on the start screen or with “Archive…” in the top bar. The start screen also shows how
  much space it takes. “Archive selected…” saves whole files there. Recordings that are already in the archive are
  marked in the list, also when you open another folder, and you can filter by it. The list of archived files is kept
  in an index; press “Rebuild index” after changing the folder outside DashClip Manager. A file counts as archived if
  the time, camera and exact size match. Before deleting, DashClip Manager checks the actual files and compares their
  beginning, middle and end.
- **Deleting:** “Delete selected…” first shows what will go and whether it can be undone. The car writes a separate
  file for every minute and camera, so 11 minutes from 6 cameras are 66 files. Files on the computer go to the Recycle
  Bin. Files on a USB drive (and any drive with `TeslaCam` in its root) are deleted permanently. The description and
  thumbnail of an event go with its last clip. Only whole minutes can be deleted.

| Key | Action |
|---|---|
| Space | play / pause |
| ← → | 5 seconds back / forward |
| , . | one frame back / forward (hold to continue; also as buttons next to play) |
| ↑ ↓ | previous / next minute |
| Page Up / Page Down | previous / next recording in the list |
| 1–6, 0 | enlarge a camera (front, back, left and right repeater, left and right pillar) / all |
| I, O | start / end the selection here |
| X | select this minute |
| Delete | delete the selection (asks first) |
| E | 10 seconds before the event |
| F | full screen |

## Encrypted recordings

Tesla software 2026.20 and later can encrypt recordings. Tesla gives the keys to the owner of the car, so you have to
sign in: “Decrypt recordings…” opens a window with dashcam.tesla.com. After that, clips play straight from the USB
drive, and you can save decrypted copies.

**Status:** signing in and decryption work with recordings from a real car (December 2026). Never attach clips or your
token when reporting a problem.

Thumbnails (`thumb.png`) and event descriptions (`event.json`) cannot be decrypted outside the car: the car leaves the
data needed to request a key out of these files. DashClip Manager makes the thumbnail from the film instead and takes
the time of the event from the folder name. The place and the reason stay unknown, and decrypted copies do not include
these two files.

The Tesla interface used to get the keys is not publicly documented and may change.

## Privacy and data safety

- Watching and copying never change the originals. Only “Delete selected…” removes them, after you confirm.
- Copying into the `TeslaCam` folder the recordings come from is blocked.
- Existing files are never overwritten: a file with the same name and size is skipped, one with a different size gets
  the suffix `_2`.
- The footage never leaves your computer. At startup the program asks GitHub whether there is a
  newer version; you can turn this off on the start screen. Otherwise it only goes online when you click something: Tesla (sign-in and
  keys; the server receives the file id, the VIN and the key data from the file header), pypi.org (add-on) and
  openstreetmap.org (“Map”).
- You type your password only on Tesla's own page. The token is kept in memory only. The keys of recordings you have
  already opened can be remembered in `keys.bin`, encrypted by Windows for your account, so that these recordings open
  later without signing in; untick the box in the sign-in window if you do not want that. The sign-in window has its
  own browser profile that remembers your Tesla session; “Sign out of Tesla” deletes that profile and the saved keys.

Settings, the archive index, the add-on and the sign-in profile are stored in `%LOCALAPPDATA%\DashClip Manager`.

## For developers

A Python server without dependencies and a plain JavaScript interface. Tests:

```
pip install -r requirements-dev.txt
python -m unittest
```

| File | Purpose |
|---|---|
| `library.py` | finds clips and arranges them into events and drives |
| `server.py`, `static/` | local server (127.0.0.1, random key) and interface |
| `copying.py`, `cut.py`, `deleting.py` | copying, cutting, deleting |
| `archive.py` | the archive, its index and comparing with it |
| `crypto.py`, `teslalogin.py` | decryption on the fly, signing in to Tesla |
| `mp4.py` | duration, driving data, keyframes |
| `system.py`, `extras.py` | Windows functions, add-ons |
| `installer/` | the Windows installer and portable ZIP; built by the Release workflow |
| `editing.py`, `join.py`, `h264.py` | films from several cameras: planning, joining, parameter sets |
| `update.py` | asking GitHub for the newest version |
| `i18n.py`, `static/pl.json` | texts: English in the code, Polish in the table |

## Credits and license

[MIT](LICENSE). DashClip Manager is modelled on
[tesla-dashcam-recovery](https://github.com/Arquiteto/tesla-dashcam-recovery) (Arquiteto, MIT) and contains parts of
it. Decryption is based on the format description in
[tesla-dashcam-decrypt](https://github.com/XGxF3/tesla-dashcam-decrypt) (XGxF3). The driving data fields are
documented in [teslamotors/dashcam](https://github.com/teslamotors/dashcam). See
[THIRD_PARTY_NOTICES.md](THIRD_PARTY_NOTICES.md) for details.

The code was written with the help of Claude (Anthropic).
