"""Asks GitHub which version is the newest. Nothing is downloaded or installed."""

import json
import re
import urllib.request

from . import __version__

REPO = 'audible7066/DashClip-Manager'
LATEST = 'https://api.github.com/repos/%s/releases/latest' % REPO      # leaves out drafts and pre-releases


def numbers(version):
    """'v1.10.0' -> (1, 10, 0); None if it is something else"""
    m = re.fullmatch(r'v?(\d+(?:\.\d+)*)', version or '')
    return tuple(int(n) for n in m.group(1).split('.')) if m else None


def newer(version, than=__version__):
    a, b = numbers(version), numbers(than)
    if not a or not b:
        return False
    size = max(len(a), len(b))
    return a + (0,) * (size - len(a)) > b + (0,) * (size - len(b))


def latest():
    """-> (version, address of its page, when it was published)"""
    request = urllib.request.Request(LATEST, headers={'User-Agent': 'DashClip-Manager', 'Accept': 'application/vnd.github+json'})
    with urllib.request.urlopen(request, timeout=8) as response:
        release = json.loads(response.read(1 << 20))
    tag = release.get('tag_name')
    if not numbers(tag):
        raise ValueError(tag)
    return tag.lstrip('v'), 'https://github.com/%s/releases/tag/%s' % (REPO, tag), str(release.get('published_at') or '')
