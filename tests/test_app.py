"""Tests that need no game, key or network: python tests/test_app.py  (add --e2e on a real, unlocked desktop)."""
import json
import os
import sys
import tempfile
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

APP = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(APP))
OUT = Path(tempfile.mkdtemp(prefix='thailivesub-test-'))
fails = []


def check(name, cond, info=''):
    print(('PASS ' if cond else 'FAIL ') + name + (f'  [{info}]' if info else ''))
    if not cond:
        fails.append(name)


# ---------- text ----------
from textutil import clean_ocr, looks_like_text, make_key, split_speaker
check('clean joins lines + junk', clean_ocr(['| ARTHUR: We need', 'to leave now. ~']) == 'ARTHUR: We need to leave now.', clean_ocr(['| ARTHUR: We need', 'to leave now. ~']))
check('speaker split', split_speaker('ARTHUR: Get down!') == ('ARTHUR', 'Get down!'))
check('two-word speaker', split_speaker('Dutch van der Linde: We have a plan.')[0] == '')  # 4 words -> not a name
check('no false speaker', split_speaker('Look: it is fine.') == ('Look', 'it is fine.'))
check('key', make_key("I've got it, OK?") == "i've got it ok")
check('rejects specks', not looks_like_text('l .') and not looks_like_text('') and looks_like_text('Get down') and looks_like_text('Hello'))

# ---------- cache ----------
from translate import Cache, tidy
with tempfile.TemporaryDirectory() as d:
    c = Cache(Path(d) / 'g.sqlite')
    c.put('we need to leave before the storm hits', 'src', 'เราต้องไปก่อนพายุมา', 'gemini')
    check('cache exact', c.get('we need to leave before the storm hits')[0] == 'เราต้องไปก่อนพายุมา')
    th, sc = c.get('we need to leave bcfore the storm hlts', 90)
    check('cache fuzzy', th == 'เราต้องไปก่อนพายุมา', f'{sc:.0f}')
    check('cache miss', c.get('completely different line here', 90)[0] is None)
    c.db.close()
    c2 = Cache(Path(d) / 'g.sqlite')
    check('cache persists', len(c2) == 1)
    c2.db.close()
check('tidy strips speaker/quotes/think', tidy('<think>x</think>\n"อาเธอร์: ไปกันเถอะ"\nnote', 'อาเธอร์') == 'ไปกันเถอะ', tidy('<think>x</think>\n"อาเธอร์: ไปกันเถอะ"\nnote', 'อาเธอร์'))
check('tidy speaker in english', tidy('ARTHUR: ไปกันเถอะ', 'ARTHUR') == 'ไปกันเถอะ')

# ---------- mock APIs ----------
seen = []


class H(BaseHTTPRequestHandler):
    def log_message(self, *a):
        pass

    def _send(self, code, obj):
        b = json.dumps(obj).encode()
        self.send_response(code)
        self.send_header('Content-Type', 'application/json')
        self.send_header('Content-Length', str(len(b)))
        self.end_headers()
        self.wfile.write(b)

    def do_GET(self):
        self._send(200, {'models': [{'name': 'models/gemini-x-flash-lite', 'supportedGenerationMethods': ['generateContent']}]})

    def do_POST(self):
        body = json.loads(self.rfile.read(int(self.headers['Content-Length'])))
        seen.append((self.path, body, self.headers.get('x-goog-api-key')))
        if self.path.startswith('/v1beta/models/'):
            user = body['contents'][0]['parts'][0]['text']
            if 'RATE' in user:
                return self._send(429, {'error': 'quota'})
            if 'thinkingConfig' in body['generationConfig'] and 'nothink-model' in self.path:
                return self._send(400, {'error': {'message': 'thinking budget not supported'}})
            return self._send(200, {'candidates': [{'content': {'parts': [{'text': 'ARTHUR: "ไปกันเถอะ"'}]}}]})
        if self.path == '/api/chat':
            if 'think' in body:
                return self._send(400, {'error': 'model does not support think'})
            time.sleep(0.05)
            return self._send(200, {'message': {'content': '<think></think>ไปกันเถอะ'}})
        self._send(404, {})


srv = ThreadingHTTPServer(('127.0.0.1', 0), H)
threading.Thread(target=srv.serve_forever, daemon=True).start()
base = f'http://127.0.0.1:{srv.server_port}'

import config
import translate
from translate import SYSTEM, Gemini, Ollama, TranslateError, Translator, build_prompt

cfg = json.loads(json.dumps(config.DEFAULTS))
cfg['gemini']['api_key'] = 'TESTKEY'
cfg['ollama']['url'] = base
cfg['game'] = 'Test Game'
cfg['glossary'] = {'Arthur': 'อาเธอร์'}
Gemini.BASE = base + '/v1beta/models/'

g = Gemini(cfg)
out = tidy(g.translate(SYSTEM, build_prompt(cfg, 'ARTHUR', 'Lets go.', ['SADIE: Ready?'])), 'ARTHUR')
p, b, key = seen[-1]
check('gemini request shape', p.endswith(':generateContent') and key == 'TESTKEY' and b['generationConfig']['thinkingConfig'] == {'thinkingBudget': 0}
      and 'Glossary: Arthur = อาเธอร์' in b['contents'][0]['parts'][0]['text'] and 'SADIE: Ready?' in b['contents'][0]['parts'][0]['text'])
check('gemini parse + tidy', out == 'ไปกันเถอะ', out)
cfg2 = json.loads(json.dumps(cfg)); cfg2['gemini']['model'] = 'nothink-model'
g2 = Gemini(cfg2)
check('gemini retries without thinking', tidy(g2.translate(SYSTEM, 'x')) and g2.no_think is False)
try:
    g.translate(SYSTEM, 'RATE')
    check('gemini 429 raises', False)
except TranslateError:
    check('gemini 429 cools down', not g.ready())
check('gemini models list', Gemini(cfg).models() == ['gemini-x-flash-lite'])

o = Ollama(cfg)
check('ollama retries without think + strips', tidy(o.translate(SYSTEM, 'x')) == 'ไปกันเถอะ' and o.think_param is False)

# fallback: gemini rate-limited -> ollama answers
cfg3 = json.loads(json.dumps(cfg)); cfg3['fallback'] = 'ollama'
tr = Translator(cfg3)
tr.primary.cool_until = time.time() + 60
res = {}
ev = threading.Event()
tr.submit('k', 'ARTHUR', 'RATE line', [], lambda *a: (res.update(a=a), ev.set()))
ev.wait(5)
check('fallback to ollama', res.get('a', [None] * 6)[3] == 'ollama' and res['a'][2] == 'ไปกันเถอะ', str(res.get('a')))
tr.close()

# ---------- controller flow (offscreen Qt) ----------
os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen') if '--e2e' not in sys.argv else None
from PyQt6.QtCore import QEventLoop, QRect, QTimer
from PyQt6.QtGui import QColor, QFont, QPainter
from PyQt6.QtWidgets import QApplication, QWidget
app = QApplication(sys.argv)


def pump(ms):
    loop = QEventLoop()
    QTimer.singleShot(ms, loop.quit)
    loop.exec()


import main as appmain
config.CONFIG_PATH = OUT / 'test_config.json'
tmpcache = tempfile.mkdtemp()
config.APP_DIR = Path(tmpcache)
cfgc = json.loads(json.dumps(cfg))
cfgc['region'] = [100, 100, 900, 90]
cfgc['settle_ms'] = 50
ctl = appmain.Controller(app, cfgc)
calls = []


def fake_submit(key, speaker, body, ctx, done):
    calls.append((key, ctx))
    delay = 0.6 if 'slow' in key else 0.15
    threading.Timer(delay, lambda: done(key, body, 'TH:' + body, 'fake', delay * 1000, '')).start()


ctl.translator.submit = fake_submit
ctl.overlay.place(cfgc['region'], 1.0)
ctl.pipeline.line.emit('hello there partner', 'ARTHUR', 'Hello there partner', 20.0)
pump(30)
check('pending shows english', ctl.overlay.text == 'Hello there partner' and ctl.overlay.kind == 'en', repr((ctl.overlay.text, ctl.overlay.kind, ctl.enabled, ctl.current)))
pump(300)
check('translation shown', ctl.overlay.text == 'TH:Hello there partner' and ctl.overlay.kind == 'th')
ctl.pipeline.line.emit('hello there partncr', 'ARTHUR', 'Hello there partncr', 20.0)
pump(100)
check('jitter ignored (no new request)', len(calls) == 1)
ctl.pipeline.line.emit('this one is slow to translate', '', 'this one is slow to translate', 20.0)
pump(80)
ctl.pipeline.line.emit('a quick different line now', '', 'a quick different line now', 20.0)
pump(900)
check('stale reply not shown, kept in cache', ctl.overlay.text == 'TH:a quick different line now' and ctl.cache.get('this one is slow to translate')[0] == 'TH:this one is slow to translate')
check('context passed', calls[-1][1][-1] == 'this one is slow to translate' and calls[1][1][0] == 'ARTHUR: Hello there partner', str(calls))
n = len(calls)
ctl.pipeline.cleared.emit(); pump(50)
ctl.pipeline.line.emit('hello there partner', 'ARTHUR', 'Hello there partner', 20.0)
pump(30)
check('second time from cache, instant', ctl.overlay.text == 'TH:Hello there partner' and len(calls) == n)
ctl.pipeline.line.emit('flicker line', '', 'flicker line', 1.0)
ctl.pipeline.line.emit('another flicker', '', 'another flicker', 1.0)
pump(200)
check('settle skips transient lines', len(calls) == n + 1, str(calls[n:]))
ctl.pipeline.cleared.emit()
pump(cfgc['min_show_ms'] + 150)
check('cleared after min_show', ctl.overlay.text == '')

# overlay render snapshot
for mode in ('cover', 'above'):
    ctl._set_mode(mode)
    ctl.overlay.place([0, 120, 900, 90], 1.0)
    ctl.overlay.show_text('ครั้งที่แล้วนายก็พูดแบบนี้ ก่อนเรือจะจมพอดี แล้วก็ยังไม่ยอมรับอีกว่าผิดเอง', 'th')
    canvas = QWidget(); canvas.resize(900, 220)
    img = ctl.overlay.grab()
    from PyQt6.QtGui import QImage
    bg = QImage(900, img.height(), QImage.Format.Format_RGB32); bg.fill(QColor('#2a6f78'))
    pnt = QPainter(bg); pnt.drawPixmap(0, 0, img); pnt.end()
    bg.save(str(OUT / f'overlay_{mode}.png'))
check('overlay rendered', (OUT / 'overlay_cover.png').exists())

# ---------- end to end on the real screen ----------
ctl.overlay.clear_text()
if '--e2e' in sys.argv:
    win = QWidget()
    win.setWindowTitle('fake game')
    win.setGeometry(0, 0, 1000, 300)
    state = {'text': 'ARTHUR: We need to leave before the storm hits the coast.'}

    def paint(e):
        p = QPainter(win); p.fillRect(win.rect(), QColor('#14323a'))
        f = QFont('Arial'); f.setPixelSize(30); f.setBold(True); p.setFont(f); p.setPen(QColor('white'))
        p.drawText(QRect(0, 200, 1000, 60), 0x84, state['text']); p.end()
    win.paintEvent = paint
    win.show(); pump(500)
    dpr = app.primaryScreen().devicePixelRatio()
    tl = win.mapToGlobal(win.rect().topLeft())
    region = [int(tl.x() * dpr), int((tl.y() + 195) * dpr), int(1000 * dpr), int(70 * dpr)]
    cfge = json.loads(json.dumps(cfgc)); cfge['region'] = region; cfge['overlay']['mode'] = 'cover'
    ctl2 = appmain.Controller(app, cfge)
    ctl2.translator.submit = fake_submit
    got = []
    ctl2.pipeline.line.connect(lambda k, s, b, ms: got.append((s, b, round(ms))))
    ctl2.pipeline.status.connect(lambda m: print('   status:', m))
    ctl2.pipeline.start()
    ctl2.overlay.place(region, dpr); ctl2.overlay.show()
    pump(1500)
    state['text'] = 'SADIE: You really think they followed us out here?'; win.update()
    pump(1500)
    check('e2e: read first line', any(b.startswith('We need to leave') and s == 'ARTHUR' for s, b, _ in got), str(got))
    check('e2e: read second line (overlay not re-read)', any(b.startswith('You really think') for s, b, _ in got), str(got))
    check('e2e: overlay shows thai', ctl2.overlay.text.startswith('TH:You really'), ctl2.overlay.text)
    check('e2e: excluded from capture', ctl2.overlay.excluded is True, str(ctl2.overlay.excluded))
    print('   reads', ctl2.pipeline.reads, 'skips', ctl2.pipeline.skips, 'ocr avg ms', round(ctl2.pipeline.ocr_ms / max(1, ctl2.pipeline.reads)))
    ctl2.pipeline.stop()

srv.shutdown()
print('\nFAILED:', fails if fails else 'none')
print('overlay snapshots:', OUT)
sys.exit(1 if fails else 0)
