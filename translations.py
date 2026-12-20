"""Load the user interface catalog from the source tree or the one-file bundle."""
import json
from pathlib import Path

DIRECTORY = Path(__file__).resolve().parent / 'locale'
LANGUAGES = {p.stem: p for p in DIRECTORY.glob('*.json')}
_ENGLISH = json.loads(LANGUAGES['en_US'].read_text(encoding='utf-8'))
_catalog = _ENGLISH


def select_language(code):
    global _catalog
    path = LANGUAGES.get(code, LANGUAGES['en_US'])
    _catalog = {**_ENGLISH, **json.loads(path.read_text(encoding='utf-8'))}


def tr(key, **values):
    template = _catalog[key]
    return template.format(**values) if values else template
