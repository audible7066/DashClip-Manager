# Sources and licenses

DashClip Manager is released under the MIT License (see [LICENSE](LICENSE)). It builds on the projects below.

## Code included in the program

### tesla-dashcam-recovery (Arquiteto, MIT)

<https://github.com/Arquiteto/tesla-dashcam-recovery>, version `434d145` of 13 October 2026.

| File in this repository | What comes from the original |
|---|---|
| `dashclip/mp4.py` | functions copied and adapted from `telemetry.py` and `naming.py`: MP4 structure, driving data, keyframes |
| `dashclip/teslalogin.py` | the sign-in approach of `auth.py`: ordinary browser window, order of steps, finding the token; some code adapted, the CDP client written from scratch |
| `dashclip/static/app.js` | the idea of fast playback by keyframes; names of gears and Autopilot modes |
| `dashclip/system.py`, `dashclip/server.py` | drive detection and the folder picker, modelled on `server.py` |

The overall idea of the program also comes from this project. Its license:

```
MIT License

Copyright (c) 2026 Arquiteto

Permission is hereby granted, free of charge, to any person obtaining a copy
of this software and associated documentation files (the "Software"), to deal
in the Software without restriction, including without limitation the rights
to use, copy, modify, merge, publish, distribute, sublicense, and/or sell
copies of the Software, and to permit persons to whom the Software is
furnished to do so, subject to the following conditions:

The above copyright notice and this permission notice shall be included in all
copies or substantial portions of the Software.

THE SOFTWARE IS PROVIDED "AS IS", WITHOUT WARRANTY OF ANY KIND, EXPRESS OR
IMPLIED, INCLUDING BUT NOT LIMITED TO THE WARRANTIES OF MERCHANTABILITY,
FITNESS FOR A PARTICULAR PURPOSE AND NONINFRINGEMENT. IN NO EVENT SHALL THE
AUTHORS OR COPYRIGHT HOLDERS BE LIABLE FOR ANY CLAIM, DAMAGES OR OTHER
LIABILITY, WHETHER IN AN ACTION OF CONTRACT, TORT OR OTHERWISE, ARISING FROM,
OUT OF OR IN CONNECTION WITH THE SOFTWARE OR THE USE OR OTHER DEALINGS IN THE
SOFTWARE.
```

## Sources of knowledge, no code copied

- **tesla-dashcam-decrypt** (XGxF3), <https://github.com/XGxF3/tesla-dashcam-decrypt>, version `aceb414`: description
  of the encrypted clip format and of the key requests (`WRITEUP.md`). `dashclip/crypto.py` is an independent
  implementation of that description. The author states the MIT License in the README; the repository has no license
  file.
- **dashcam** (Tesla), <https://github.com/teslamotors/dashcam>: meaning of the driving data fields (`dashcam.proto`).
  The repository does not state a license, so no file from it is included here.
- **eCryptfs**, <https://www.kernel.org/doc/html/latest/filesystems/ecryptfs.html>: the file system Tesla's format is
  based on.

## Included in the installer and the portable ZIP

These are not part of the repository. The Release workflow downloads them from python.org and pypi.org and checks their
checksums. When DashClip Manager is run from source, it downloads pycryptodome from pypi.org after the user clicks a button.

| Package | Purpose | License |
|---|---|---|
| [Python](https://www.python.org/) 3.14.11, embeddable package | runs the program | PSF License, in `python/LICENSE.txt` |
| [pycryptodome](https://github.com/Legrandin/pycryptodome) 4.8.1 | AES decryption | BSD-2-Clause, Unlicense and MIT, in `program/pycryptodome-4.8.1.dist-info` |

The installer is made with [Inno Setup](https://jrsoftware.org/isinfo.php).

## Trademarks

Tesla, Autopilot and Sentry Mode are trademarks of Tesla, Inc. DashClip Manager is not a Tesla product and is not
affiliated with Tesla.
