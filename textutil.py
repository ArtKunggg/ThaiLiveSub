"""Cleaning OCR output into a subtitle line and a cache key."""
import re

_SPEAKER = re.compile(r"^\s*([A-Z][A-Za-z0-9 .'\-]{0,24}?)\s*[:：]\s+(?=\S)")
_LEAD_JUNK = re.compile(r"^[\s|~_\-–—•·*>»]+")
_TRAIL_JUNK = re.compile(r"[\s|~_•·*<«]+$")


def clean_ocr(lines):
    text = ' '.join(l.strip() for l in lines if l and l.strip())
    text = text.replace('’', "'").replace('‘', "'").replace('`', "'").replace('“', '"').replace('”', '"')
    text = re.sub(r'\s+', ' ', text)
    text = _LEAD_JUNK.sub('', text)
    return _TRAIL_JUNK.sub('', text).strip()


def split_speaker(text):
    """'ARTHUR: Get down!' -> ('ARTHUR', 'Get down!'). Names are short and start with a capital."""
    m = _SPEAKER.match(text)
    if m and len(m.group(1).split()) <= 3:
        return m.group(1).strip(), text[m.end():].strip()
    return '', text.strip()


def make_key(text):
    t = text.lower()
    t = re.sub(r"[^a-z0-9' ]+", ' ', t)
    return re.sub(r'\s+', ' ', t).strip()


def looks_like_text(text):
    """Rejects empty frames and specks the OCR turns into one or two letters."""
    words = re.findall(r"[A-Za-z]{2,}", text)
    return len(words) >= 2 or (len(words) == 1 and len(words[0]) >= 4)
