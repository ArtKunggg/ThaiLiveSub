"""Translation: a per-game cache first, then Gemini or a local Ollama model."""
import re
import sqlite3
import threading
import time
from concurrent.futures import ThreadPoolExecutor

import requests
from rapidfuzz import fuzz, process

from config import gemini_key

SYSTEM = (
    'You translate English video game dialogue into Thai subtitles shown live on screen.\n'
    'Reply with the Thai subtitle only: one line, no quotes, no notes, no romanization, no speaker name.\n'
    'Write natural spoken Thai that matches the speaker\'s tone. Casual lines stay casual and swearing stays strong.\n'
    'Choose pronouns and politeness that fit who is talking to whom, consistent with the previous lines.\n'
    'Keep it short enough to read at a glance. Keep names in English unless the glossary gives a Thai spelling.\n'
    'If the text is a menu label or partly garbled by OCR, give the most likely short meaning.'
)


class TranslateError(RuntimeError):
    pass


class Cache:
    """Every translated line is kept, so a line seen twice costs nothing the second time."""

    def __init__(self, path):
        path.parent.mkdir(parents=True, exist_ok=True)
        self.db = sqlite3.connect(str(path), check_same_thread=False)
        self.db.execute('CREATE TABLE IF NOT EXISTS lines (key TEXT PRIMARY KEY, src TEXT, th TEXT, engine TEXT, ts REAL)')
        self.db.commit()
        self.map = dict(self.db.execute('SELECT key, th FROM lines'))
        self.keys = list(self.map)
        self.lock = threading.Lock()

    def __len__(self):
        return len(self.map)

    def get(self, key, cutoff=90):
        th = self.map.get(key)
        if th is not None:
            return th, 100.0
        if cutoff < 100 and len(key) >= 8 and self.keys:
            m = process.extractOne(key, self.keys, scorer=fuzz.ratio, score_cutoff=cutoff)
            if m:
                return self.map[m[0]], m[1]
        return None, 0.0

    def put(self, key, src, th, engine):
        with self.lock:
            if key not in self.map:
                self.keys.append(key)
            self.map[key] = th
            self.db.execute('INSERT OR REPLACE INTO lines VALUES (?,?,?,?,?)', (key, src, th, engine, time.time()))
            self.db.commit()


def build_prompt(cfg, speaker, body, context):
    parts = []
    if cfg.get('game'):
        parts.append(f"Game: {cfg['game']}")
    if cfg.get('glossary'):
        parts.append('Glossary: ' + '; '.join(f'{k} = {v}' for k, v in cfg['glossary'].items()))
    if context:
        parts.append('Previous lines (context only, do not translate):\n' + '\n'.join(f'- {c}' for c in context))
    parts.append('Translate this line:\n' + (f'{speaker}: {body}' if speaker else body))
    return '\n\n'.join(parts)


def tidy(text, speaker=''):
    text = re.sub(r'<think>.*?</think>', '', text, flags=re.S).strip()
    lines = [l.strip() for l in text.splitlines() if l.strip()]
    text = (lines[0] if lines else '').strip('"“”\'').strip()
    if speaker:
        # The model sometimes echoes the speaker, in English or Thai: "ARTHUR: ..." / "อาเธอร์: ..."
        text = re.sub(r'^[^:：\s]{1,20}(?:\s[^:：\s]{1,20})?\s*[:：]\s*', '', text)
    return text.strip('"“”\'').strip()


class Gemini:
    name = 'gemini'
    BASE = 'https://generativelanguage.googleapis.com/v1beta/models/'
    SAFETY = [{'category': c, 'threshold': 'BLOCK_NONE'} for c in (
        'HARM_CATEGORY_HARASSMENT', 'HARM_CATEGORY_HATE_SPEECH',
        'HARM_CATEGORY_SEXUALLY_EXPLICIT', 'HARM_CATEGORY_DANGEROUS_CONTENT')]

    def __init__(self, cfg):
        c = cfg['gemini']
        self.key, self.model, self.timeout = gemini_key(cfg), c['model'], c.get('timeout', 8)
        self.no_think = c.get('disable_thinking', True)
        self.s = requests.Session()
        self.cool_until = 0.0

    def ready(self):
        return bool(self.key) and time.time() >= self.cool_until

    def warm(self):
        """Opens the HTTPS connection ahead of the first line, which saves a few hundred ms on it."""
        try:
            self.s.get(self.BASE + self.model, headers={'x-goog-api-key': self.key}, timeout=5)
        except requests.RequestException:
            pass

    def translate(self, system, user):
        gen = {'temperature': 0.3, 'maxOutputTokens': 300}
        if self.no_think:
            gen['thinkingConfig'] = {'thinkingBudget': 0}
        body = {'system_instruction': {'parts': [{'text': system}]},
                'contents': [{'role': 'user', 'parts': [{'text': user}]}],
                'generationConfig': gen, 'safetySettings': self.SAFETY}
        try:
            r = self.s.post(self.BASE + self.model + ':generateContent', json=body,
                            headers={'x-goog-api-key': self.key}, timeout=self.timeout)
        except requests.RequestException as e:
            raise TranslateError(f'ต่อ Gemini ไม่ได้: {type(e).__name__}') from e
        if r.status_code == 400 and self.no_think and 'think' in r.text.lower():
            self.no_think = False        # this model cannot switch thinking off; ask again without it
            return self.translate(system, user)
        if r.status_code == 429:
            self.cool_until = time.time() + 20
            raise TranslateError('Gemini โควตาเต็ม (429) พัก 20 วินาที')
        if r.status_code == 404:
            raise TranslateError(f'ไม่พบโมเดล {self.model} ให้รัน selftest.py --models เพื่อดูชื่อที่ใช้ได้')
        if r.status_code != 200:
            raise TranslateError(f'Gemini HTTP {r.status_code}: {r.text[:200]}')
        d = r.json()
        cands = d.get('candidates') or []
        parts = (cands[0].get('content') or {}).get('parts', []) if cands else []
        text = ''.join(p.get('text', '') for p in parts if not p.get('thought'))
        if not text.strip():
            why = cands[0].get('finishReason') if cands else d.get('promptFeedback')
            raise TranslateError(f'Gemini ไม่ส่งคำแปลกลับมา ({why})')
        return text

    def models(self):
        r = self.s.get(self.BASE.rstrip('/'), headers={'x-goog-api-key': self.key}, params={'pageSize': 200}, timeout=10)
        r.raise_for_status()
        return [m['name'].split('/', 1)[1] for m in r.json().get('models', [])
                if 'generateContent' in m.get('supportedGenerationMethods', [])]


class Ollama:
    name = 'ollama'

    def __init__(self, cfg):
        c = cfg['ollama']
        self.url, self.model, self.timeout = c['url'].rstrip('/'), c['model'], c.get('timeout', 10)
        self.think_param = True
        self.s = requests.Session()
        self.cool_until = 0.0

    def ready(self):
        return time.time() >= self.cool_until

    def warm(self):
        """Loads the model into VRAM now, so the first line is not slow."""
        try:
            self.translate('Reply with OK.', 'OK', num_predict=1, timeout=120)
        except TranslateError:
            pass

    def translate(self, system, user, num_predict=300, timeout=None):
        body = {'model': self.model, 'stream': False, 'keep_alive': '30m',
                'messages': [{'role': 'system', 'content': system}, {'role': 'user', 'content': user}],
                'options': {'temperature': 0.3, 'num_predict': num_predict}}
        if self.think_param:
            body['think'] = False
        try:
            r = self.s.post(self.url + '/api/chat', json=body, timeout=timeout or self.timeout)
        except requests.RequestException as e:
            self.cool_until = time.time() + 10
            raise TranslateError(f'ต่อ Ollama ไม่ได้ที่ {self.url}: {type(e).__name__}') from e
        if r.status_code == 400 and self.think_param and 'think' in r.text.lower():
            self.think_param = False     # older model or Ollama without the think switch
            return self.translate(system, user, num_predict, timeout)
        if r.status_code != 200:
            raise TranslateError(f'Ollama HTTP {r.status_code}: {r.text[:200]}')
        return r.json().get('message', {}).get('content', '')


ENGINES = {'gemini': Gemini, 'ollama': Ollama}


class Translator:
    """Runs translations on worker threads so a slow reply never holds up reading the screen."""

    def __init__(self, cfg):
        self.cfg = cfg
        self.primary = ENGINES[cfg['engine']](cfg)
        fb = cfg.get('fallback')
        self.fallback = ENGINES[fb](cfg) if fb and fb != cfg['engine'] else None
        self.pool = ThreadPoolExecutor(max_workers=4, thread_name_prefix='translate')
        self.stats = {}

    def warm(self):
        for e in (self.primary, self.fallback):
            if e:
                self.pool.submit(e.warm)

    def _run(self, speaker, body, context):
        user = build_prompt(self.cfg, speaker, body, context)
        errors = []
        for e in (self.primary, self.fallback):
            if not e:
                continue
            if not e.ready():
                errors.append(f'{e.name} ยังพักอยู่')
                continue
            t0 = time.perf_counter()
            try:
                th = tidy(e.translate(SYSTEM, user), speaker)
            except TranslateError as err:
                errors.append(str(err))
                continue
            if th:
                ms = (time.perf_counter() - t0) * 1000
                n, total = self.stats.get(e.name, (0, 0.0))
                self.stats[e.name] = (n + 1, total + ms)
                return th, e.name, ms, ''
            errors.append(f'{e.name} ตอบว่าง')
        return '', '', 0.0, ' | '.join(errors) or 'ไม่มีตัวแปลที่ใช้ได้'

    def submit(self, key, speaker, body, context, done):
        """done(key, body, th, engine, ms, error) is called on a worker thread."""
        def job():
            try:
                th, eng, ms, err = self._run(speaker, body, context)
            except Exception as e:          # never let a worker die silently
                th, eng, ms, err = '', '', 0.0, f'{type(e).__name__}: {e}'
            done(key, body, th, eng, ms, err)
        self.pool.submit(job)

    def close(self):
        self.pool.shutdown(wait=False, cancel_futures=True)
