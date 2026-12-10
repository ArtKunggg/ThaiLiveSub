"""ThaiLiveSub: reads English game subtitles off the screen and lays a Thai translation over them.

Run: python main.py   (hotkeys and tuning are in README.md)
"""
import re
import signal
import sys
import time
from collections import deque

from PyQt6.QtCore import QObject, QTimer, pyqtSignal
from PyQt6.QtWidgets import QApplication
from rapidfuzz import fuzz

import config
from hotkeys import Hotkeys
from overlay import Overlay, RegionSelector
from pipeline import Pipeline
from translate import Cache, Translator


def log(msg):
    print(time.strftime('%H:%M:%S'), msg, flush=True)


class Controller(QObject):
    translated = pyqtSignal(str, str, str, str, float, str)   # key, src, th, engine, ms, error

    def __init__(self, app, cfg):
        super().__init__()
        self.app, self.cfg = app, cfg
        game = re.sub(r'[^A-Za-z0-9_-]+', '_', cfg.get('game') or 'default').strip('_') or 'default'
        self.cache = Cache(config.APP_DIR / 'cache' / f'{game}.sqlite')
        self.translator = Translator(cfg)
        self.overlay = None
        self.enabled = True
        self._build_overlay()
        self.pipeline = Pipeline(cfg)
        self.hotkeys = Hotkeys(cfg['hotkeys'])
        self.screen = app.primaryScreen()
        self.selector = None

        self.current = None                  # (key, speaker, body) of the line on screen now
        self.context = deque(maxlen=max(0, cfg['context_lines']))
        self.inflight = set()
        self.shown_at = 0.0
        self.hits = self.misses = self.late = 0

        self.settle = QTimer(self, singleShot=True, timeout=self._send)
        self.clear_timer = QTimer(self, singleShot=True, timeout=lambda: self.overlay.clear_text())
        self.translated.connect(self.on_translated)
        self.pipeline.line.connect(self.on_line)
        self.pipeline.cleared.connect(self.on_cleared)
        self.pipeline.status.connect(log)
        self.hotkeys.pressed.connect(self.on_hotkey)
        self.hotkeys.failed.connect(lambda m: log(f'คีย์ลัดใช้ไม่ได้: {m}'))

    def start(self):
        log(f"คลังแปลเกมนี้มี {len(self.cache)} ประโยค · ตัวแปล {self.cfg['engine']}"
            + (f" สำรอง {self.cfg['fallback']}" if self.cfg.get('fallback') else ''))
        if self.cfg['engine'] == 'gemini' and not config.gemini_key(self.cfg):
            log('ยังไม่ได้ใส่ Gemini API key (config.json หรือ GEMINI_API_KEY) จะแปลได้แค่ประโยคที่อยู่ในคลัง')
        self.translator.warm()
        self.hotkeys.start()
        self.pipeline.start()
        if self.cfg.get('region'):
            self._place()
            log(f"ใช้กรอบซับเดิม {self.cfg['region']} · Ctrl+Alt+S เลือกใหม่")
        else:
            log('ยังไม่มีกรอบซับ: ลากกรอบครอบบรรทัดซับอังกฤษบนจอ')
            QTimer.singleShot(400, self.select_region)

    # ---- lines from the screen ----
    def on_line(self, key, speaker, body, ocr_ms):
        if self.current and fuzz.ratio(key, self.current[0]) >= self.cfg['jitter_cutoff']:
            return                           # the same line read slightly differently
        self.clear_timer.stop()
        self.current = (key, speaker, body)
        th, score = self.cache.get(key, self.cfg['fuzzy_cutoff'])
        if th:
            self.hits += 1
            self._push_context(speaker, body)
            self._show(th)
            log(f'[คลัง {score:.0f}% · OCR {ocr_ms:.0f}ms] {body}  →  {th}')
            return
        pend = self.cfg['overlay']['pending']
        if pend == 'english' and self.enabled:
            self.overlay.show_text(body, 'en')
        elif pend == 'blank':
            self.overlay.clear_text()
        self.settle.start(max(0, int(self.cfg['settle_ms'])))

    def _send(self):
        if not self.current:
            return
        key, speaker, body = self.current
        if key in self.inflight:
            return
        self.misses += 1
        self.inflight.add(key)
        ctx = list(self.context)
        self._push_context(speaker, body)
        self.translator.submit(key, speaker, body, ctx, self.translated.emit)

    def on_translated(self, key, body, th, engine, ms, err):
        self.inflight.discard(key)
        if err:
            log(f'[แปลไม่ได้] {body} · {err}')
            return
        self.cache.put(key, body, th, engine)
        if self.current and self.current[0] == key:
            self._show(th)
            log(f'[{engine} {ms:.0f}ms] {body}  →  {th}')
        else:
            self.late += 1
            log(f'[{engine} {ms:.0f}ms มาช้า เก็บลงคลังไว้] {body}  →  {th}')

    def on_cleared(self):
        self.current = None
        self.settle.stop()
        left = self.cfg['min_show_ms'] - (time.monotonic() - self.shown_at) * 1000
        self.clear_timer.start(int(max(0, left)))

    def _show(self, th):
        self.shown_at = time.monotonic()
        if self.enabled:
            self.overlay.show_text(th, 'th')

    # ---- overlay ----
    def _build_overlay(self):
        if self.overlay:
            self.overlay.close()
            self.overlay.deleteLater()
        self.overlay = Overlay(self.cfg)
        self.overlay.capture_exclusion_failed.connect(self._exclusion_failed)

    def _place(self):
        if self.cfg.get('region'):
            self.overlay.place(self.cfg['region'], self.screen.devicePixelRatio())

    def _set_mode(self, mode):
        text, kind = self.overlay.text, self.overlay.kind
        self.cfg['overlay']['mode'] = mode
        config.save(self.cfg)
        self._build_overlay()
        self._place()
        if text and self.enabled:
            self.overlay.show_text(text, kind)

    def _exclusion_failed(self):
        # Without exclusion the OCR would read our own box instead of the game, so move clear of it.
        log('Windows ไม่ยอมซ่อนกล่องซับจากการจับภาพ เปลี่ยนเป็นโหมดลอยเหนือซับอังกฤษให้')
        QTimer.singleShot(0, lambda: self._set_mode('above'))

    def _push_context(self, speaker, body):
        if self.context.maxlen:
            self.context.append(f'{speaker}: {body}' if speaker else body)

    # ---- hotkeys ----
    def on_hotkey(self, name):
        if name == 'select':
            self.select_region()
        elif name == 'toggle':
            self.enabled = not self.enabled
            self.pipeline.paused = not self.enabled
            if self.enabled:
                log('เปิดซับ')
            else:
                self.overlay.clear_text()
                self.current = None
                log('ปิดซับชั่วคราว (Ctrl+Alt+H เปิดคืน)')
        elif name == 'mode':
            mode = 'above' if self.cfg['overlay']['mode'] == 'cover' else 'cover'
            self._set_mode(mode)
            log('ซับไทย: ' + ('ทับซับอังกฤษ' if mode == 'cover' else 'ลอยเหนือซับอังกฤษ'))
        elif name == 'quit':
            self.quit()

    def select_region(self):
        if self.selector:
            return
        self.pipeline.paused = True
        self.overlay.clear_text()
        self.selector = RegionSelector(self.screen)
        self.selector.selected.connect(self._region_chosen)
        self.selector.cancelled.connect(self._region_done)
        self.selector.show()

    def _region_chosen(self, r):
        dpr = self.screen.devicePixelRatio()
        g = self.screen.geometry()
        region = [round((g.x() + r.x()) * dpr), round((g.y() + r.y()) * dpr), round(r.width() * dpr), round(r.height() * dpr)]
        self.cfg['region'] = region
        config.save(self.cfg)
        self.pipeline.set_region(region)
        self.current = None
        log(f'บันทึกกรอบซับ {region} แล้ว')
        self._region_done()

    def _region_done(self):
        self.selector = None
        self._place()
        self.pipeline.paused = not self.enabled

    def quit(self):
        log('กำลังปิด...')
        self.hotkeys.stop()
        self.pipeline.stop()
        self.translator.close()
        reads = self.pipeline.reads
        log(f'สรุป: ใช้คลัง {self.hits} ครั้ง · แปลใหม่ {self.misses} ครั้ง · มาช้า {self.late} · '
            f'OCR เฉลี่ย {self.pipeline.ocr_ms / reads if reads else 0:.0f}ms · ข้ามเพราะภาพเดิม {self.pipeline.skips} ครั้ง')
        for name, (n, total) in self.translator.stats.items():
            log(f'  {name}: เฉลี่ย {total / n:.0f}ms จาก {n} ประโยค')
        self.app.quit()


def main():
    app = QApplication(sys.argv)
    app.setQuitOnLastWindowClosed(False)
    cfg = config.load()
    ctl = Controller(app, cfg)
    signal.signal(signal.SIGINT, lambda *a: ctl.quit())
    tick = QTimer(interval=300, timeout=lambda: None)   # lets Python see Ctrl+C while Qt runs
    tick.start()
    ctl.start()
    sys.exit(app.exec())


if __name__ == '__main__':
    main()
