"""Texts in the chosen language. English texts are the keys; static/pl.json holds the Polish ones
for both the server and the page."""

import json
import os

with open(os.path.join(os.path.dirname(os.path.abspath(__file__)), 'static', 'pl.json'), encoding='utf-8') as _f:
    _TABLES = {'en': {}, 'pl': json.load(_f)}
_current = 'en'


def t(text):
    return _TABLES[_current].get(text, text)


def language():
    return _current


def use(name):
    global _current
    _current = name if name in _TABLES else 'en'


def system_language():
    if os.name == 'nt':
        import ctypes
        return 'pl' if ctypes.windll.kernel32.GetUserDefaultUILanguage() & 0x3ff == 0x15 else 'en'
    for name in ('LC_ALL', 'LC_MESSAGES', 'LANG'):
        if os.environ.get(name):
            return 'pl' if os.environ[name].startswith('pl') else 'en'
    return 'en'
