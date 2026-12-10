"""Reads the subtitle box over and over on its own thread and reports each new line."""
import time

import cv2
import numpy as np
from PyQt6.QtCore import QThread, pyqtSignal

from ocr import WinOcr, preprocess
from textutil import clean_ocr, looks_like_text, make_key, split_speaker


class Pipeline(QThread):
    line = pyqtSignal(str, str, str, float)   # key, speaker, text, ocr ms
    cleared = pyqtSignal()
    status = pyqtSignal(str)

    def __init__(self, cfg):
        super().__init__()
        self.cfg = cfg
        self.region = tuple(cfg['region']) if cfg.get('region') else None
        self.running = True
        self.paused = False
        self._reset = True
        self.reads = 0
        self.skips = 0
        self.ocr_ms = 0.0

    def set_region(self, region):
        self.region = tuple(region) if region else None
        self._reset = True

    def stop(self):
        self.running = False
        self.wait(2000)

    def _wait(self, t0):
        left = self.cfg['interval_ms'] / 1000 - (time.perf_counter() - t0)
        if left > 0:
            time.sleep(left)

    def run(self):
        import mss
        try:
            ocr = WinOcr(self.cfg.get('ocr_lang', 'en-US'))
        except Exception as e:
            self.status.emit(f'OCR ใช้ไม่ได้: {e}')
            return
        self.status.emit(f'OCR พร้อม ({ocr.language})')
        prev, last_key, empty, last_empty = None, '', 0, True
        new_capture = getattr(mss, 'MSS', None) or mss.mss
        sct, fails = new_capture(), 0
        try:
            while self.running:
                t0 = time.perf_counter()
                if self.paused or not self.region:
                    time.sleep(0.1)
                    continue
                if self._reset:
                    prev, last_key, empty, last_empty = None, '', 0, True
                    self._reset = False
                x, y, w, h = self.region
                try:
                    shot = sct.grab({'left': x, 'top': y, 'width': w, 'height': h})
                except Exception as e:
                    # Lock screen, UAC prompt or Ctrl+Alt+Del: the desktop cannot be captured for a while.
                    # The old capture handle can stay broken afterwards, so open a fresh one each retry.
                    fails += 1
                    if fails == 1:
                        self.status.emit(f'จับภาพไม่ได้ชั่วคราว (จอถูกล็อกหรือมีหน้าต่างระบบบัง): {e}')
                    try:
                        sct.close()
                    except Exception:
                        pass
                    time.sleep(1.0)
                    sct, prev = new_capture(), None
                    continue
                if fails:
                    self.status.emit('จับภาพได้อีกครั้ง')
                    fails = 0
                img = np.frombuffer(shot.bgra, np.uint8).reshape(shot.height, shot.width, 4)
                gray = cv2.cvtColor(img, cv2.COLOR_BGRA2GRAY)
                small = cv2.resize(gray, (max(1, w // 4), max(1, h // 4)), interpolation=cv2.INTER_AREA)

                # The box looks the same as last time: the answer is the same too, so skip the OCR.
                if prev is not None and prev.shape == small.shape and \
                        float(cv2.absdiff(prev, small).mean()) < self.cfg['change_threshold']:
                    self.skips += 1
                    if last_empty:
                        empty = self._empty(empty)
                    self._wait(t0)
                    continue
                prev = small

                t1 = time.perf_counter()
                try:
                    lines = ocr.recognize(preprocess(gray, self.cfg))
                except Exception as e:
                    self.status.emit(f'OCR ผิดพลาด: {e}')
                    time.sleep(0.5)
                    continue
                ms = (time.perf_counter() - t1) * 1000
                self.reads += 1
                self.ocr_ms += ms

                text = clean_ocr(lines)
                if not looks_like_text(text):
                    last_empty = True
                    empty = self._empty(empty)
                    if empty >= self.cfg['clear_after_empty_reads']:
                        last_key = ''
                else:
                    last_empty, empty = False, 0
                    speaker, body = split_speaker(text)
                    key = make_key(body)
                    if key and key != last_key:
                        last_key = key
                        self.line.emit(key, speaker, body, ms)
                self._wait(t0)
        finally:
            sct.close()

    def _empty(self, empty):
        empty += 1
        if empty == self.cfg['clear_after_empty_reads']:
            self.cleared.emit()
        return empty
