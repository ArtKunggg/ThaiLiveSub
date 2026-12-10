"""Settings: defaults merged with config.json beside this file."""
import copy
import json
import os
from pathlib import Path

APP_DIR = Path(__file__).resolve().parent
CONFIG_PATH = APP_DIR / 'config.json'

DEFAULTS = {
    # Screen rectangle of the subtitle line, in physical pixels: [x, y, width, height].
    # Set it with Ctrl+Alt+S; you rarely need to edit it by hand.
    'region': None,
    # Name of the game. Used as translation context and to keep one cache per game.
    'game': '',
    'interval_ms': 100,          # how often the subtitle box is checked
    'change_threshold': 1.5,     # how much the box must change before it is read again
    'preprocess': 'gray',        # gray | threshold (busy backgrounds) | invert
    'threshold': 185,            # used by preprocess=threshold; lower it for yellow subtitles
    'upscale': 2,                # enlarge small boxes before OCR
    'ocr_lang': 'en-US',
    'clear_after_empty_reads': 3,
    'min_show_ms': 900,          # keep a subtitle at least this long
    'settle_ms': 80,             # wait this long for a new line to settle before paying for a translation
    'fuzzy_cutoff': 90,          # cache match tolerance for OCR mistakes (100 = exact only)
    'jitter_cutoff': 93,         # a new reading this close to the current line counts as the same line
    'context_lines': 3,          # previous lines sent along for pronouns and tone

    'engine': 'gemini',          # gemini | ollama
    'fallback': '',              # '' | ollama | gemini: used when the main engine fails or is rate limited
    'gemini': {
        'api_key': '',           # or set the GEMINI_API_KEY environment variable
        'model': 'gemini-2.5-flash-lite',
        'disable_thinking': True,
        'timeout': 8,
    },
    'ollama': {
        'url': 'http://127.0.0.1:11434',
        'model': 'qwen3:8b',
        'timeout': 10,
    },
    'glossary': {},              # {"Arthur": "อาร์เธอร์"}: fixed spellings for names and terms

    'overlay': {
        'mode': 'cover',         # cover: dark box over the English line | above: Thai floats above it
        'font': 'Leelawadee UI',
        'font_size': 30,
        'color': '#FFFFFF',
        'box_opacity': 0.88,
        'pending': 'english',    # while waiting for a translation: english | keep | blank
    },
    'hotkeys': {
        'select': 'ctrl+alt+s',
        'toggle': 'ctrl+alt+h',
        'mode': 'ctrl+alt+m',
        'quit': 'ctrl+alt+q',
    },
}


def _merge(base, over):
    for k, v in over.items():
        if isinstance(v, dict) and isinstance(base.get(k), dict):
            _merge(base[k], v)
        else:
            base[k] = v
    return base


def load():
    cfg = copy.deepcopy(DEFAULTS)
    if CONFIG_PATH.exists():
        with open(CONFIG_PATH, encoding='utf-8') as f:
            _merge(cfg, json.load(f))
    else:
        save(cfg)
    return cfg


def save(cfg):
    tmp = CONFIG_PATH.with_suffix('.tmp')
    with open(tmp, 'w', encoding='utf-8') as f:
        json.dump(cfg, f, ensure_ascii=False, indent=2)
    os.replace(tmp, CONFIG_PATH)


def gemini_key(cfg):
    return cfg['gemini'].get('api_key') or os.environ.get('GEMINI_API_KEY', '')
