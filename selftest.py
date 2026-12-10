"""Checks each part on its own before you play.

python selftest.py            OCR, screen capture and translation speed
python selftest.py --models   list the Gemini models your key can use
"""
import statistics
import sys
import time

import config

OK, BAD = '[ผ่าน]', '[ไม่ผ่าน]'


def check_imports():
    print('== แพ็กเกจ')
    good = True
    for mod in ('numpy', 'cv2', 'mss', 'rapidfuzz', 'requests', 'PyQt6.QtWidgets',
                'winrt.windows.media.ocr', 'winrt.windows.graphics.imaging', 'winrt.windows.storage.streams'):
        try:
            __import__(mod)
            print(OK, mod)
        except Exception as e:
            good = False
            print(BAD, mod, '-', e)
    if not good:
        print('   รัน: pip install -r requirements.txt')
    return good


def check_ocr(cfg):
    print('\n== OCR ของ Windows')
    import cv2
    import numpy as np
    from ocr import WinOcr, preprocess
    from textutil import clean_ocr
    try:
        ocr = WinOcr(cfg.get('ocr_lang', 'en-US'))
    except Exception as e:
        print(BAD, e)
        return
    want = 'Did you bring the keys or not?'
    img = np.full((70, 900), 25, np.uint8)
    cv2.putText(img, want, (20, 48), cv2.FONT_HERSHEY_DUPLEX, 1.2, 0, 6, cv2.LINE_AA)
    cv2.putText(img, want, (20, 48), cv2.FONT_HERSHEY_DUPLEX, 1.2, 255, 2, cv2.LINE_AA)
    times, got = [], ''
    for _ in range(5):
        t0 = time.perf_counter()
        got = clean_ocr(ocr.recognize(preprocess(img, cfg)))
        times.append((time.perf_counter() - t0) * 1000)
    print(OK if got.lower().startswith('did you') else BAD, f'ภาษา {ocr.language} · อ่านได้ "{got}" · {statistics.median(times):.0f}ms')


def check_capture():
    print('\n== จับภาพหน้าจอ')
    try:
        import mss
        with (getattr(mss, "MSS", None) or mss.mss)() as sct:
            times = []
            for _ in range(10):
                t0 = time.perf_counter()
                sct.grab({'left': 0, 'top': 0, 'width': 1200, 'height': 120})
                times.append((time.perf_counter() - t0) * 1000)
        print(OK, f'กรอบ 1200×120 ใช้ {statistics.median(times):.1f}ms')
    except Exception as e:
        print(BAD, e)


LINES = [('ARTHUR', 'We need to leave before the storm hits the coast.'),
         ('SADIE', 'You really think they followed us all the way out here?'),
         ('ARTHUR', 'Hell if I know. Just keep your rifle close.')]


def check_engine(cfg, name):
    from translate import ENGINES, SYSTEM, TranslateError, build_prompt, tidy
    print(f'\n== ตัวแปล {name}')
    if name == 'gemini' and not config.gemini_key(cfg):
        print(BAD, 'ยังไม่มี API key: ใส่ใน config.json หรือ setx GEMINI_API_KEY "<key>"')
        return
    eng = ENGINES[name](cfg)
    t0 = time.perf_counter()
    eng.warm()
    print(f'   เตรียมการเชื่อมต่อ/โหลดโมเดล {(time.perf_counter() - t0) * 1000:.0f}ms')
    times, ctx = [], []
    for speaker, body in LINES:
        t0 = time.perf_counter()
        try:
            th = tidy(eng.translate(SYSTEM, build_prompt(cfg, speaker, body, ctx)), speaker)
        except TranslateError as e:
            print(BAD, e)
            return
        ms = (time.perf_counter() - t0) * 1000
        times.append(ms)
        ctx.append(f'{speaker}: {body}')
        print(f'   {ms:5.0f}ms  {body}  →  {th}')
    print(OK, f'เฉลี่ย {statistics.mean(times):.0f}ms ต่อประโยค')


def list_models(cfg):
    from translate import Gemini
    if not config.gemini_key(cfg):
        print(BAD, 'ยังไม่มี Gemini API key')
        return
    names = Gemini(cfg).models()
    print('โมเดลที่ใช้ได้ (ตัวที่มีคำว่า flash-lite หรือ flash เร็วที่สุด):')
    for n in sorted(names):
        if 'flash' in n:
            print('  ', n)


def main():
    cfg = config.load()
    if '--models' in sys.argv:
        list_models(cfg)
        return
    if not check_imports():
        return
    check_ocr(cfg)
    check_capture()
    for name in dict.fromkeys([cfg['engine'], cfg.get('fallback')]):
        if name:
            check_engine(cfg, name)


if __name__ == '__main__':
    main()
