"""Windows' built-in OCR (Windows.Media.Ocr): offline, free, about 30-100 ms per read."""
import asyncio

import cv2
import numpy as np


class OcrUnavailable(RuntimeError):
    pass


class WinOcr:
    def __init__(self, lang='en-US'):
        try:
            from winrt.windows.globalization import Language
            from winrt.windows.graphics.imaging import BitmapAlphaMode, BitmapPixelFormat, SoftwareBitmap
            from winrt.windows.media.ocr import OcrEngine
            from winrt.windows.storage.streams import DataWriter
        except ImportError as e:
            raise OcrUnavailable(f'ยังไม่ได้ติดตั้งแพ็กเกจ winrt ({e.name}) ให้รัน: pip install -r requirements.txt') from e
        self._SoftwareBitmap, self._Fmt, self._Alpha, self._DataWriter = SoftwareBitmap, BitmapPixelFormat, BitmapAlphaMode, DataWriter
        engine = None
        try:
            engine = OcrEngine.try_create_from_language(Language(lang))
        except Exception:
            engine = None
        if engine is None:
            for l in OcrEngine.available_recognizer_languages:
                if l.language_tag.lower().startswith('en'):
                    engine = OcrEngine.try_create_from_language(l)
                    break
        if engine is None:
            raise OcrUnavailable('Windows ยังไม่มี OCR ภาษาอังกฤษ ดูวิธีติดตั้งใน README หัวข้อ "OCR ภาษาอังกฤษ"')
        self.engine = engine
        self.language = engine.recognizer_language.language_tag
        self.loop = asyncio.new_event_loop()

    def _bitmap(self, bgra):
        h, w = bgra.shape[:2]
        data = np.ascontiguousarray(bgra, dtype=np.uint8).tobytes()
        dw = self._DataWriter()
        try:
            dw.write_bytes(data)
        except TypeError:
            dw.write_bytes(list(data))
        return self._SoftwareBitmap.create_copy_from_buffer(
            dw.detach_buffer(), self._Fmt.BGRA8, w, h, self._Alpha.PREMULTIPLIED)

    async def _recognize(self, bmp):
        return await self.engine.recognize_async(bmp)

    def recognize(self, bgra):
        """Returns the recognised lines, top to bottom."""
        result = self.loop.run_until_complete(self._recognize(self._bitmap(bgra)))
        return [line.text for line in result.lines]


def preprocess(gray, cfg):
    """Grey frame of the subtitle box -> BGRA image ready for OCR."""
    h = gray.shape[0]
    scale = cfg.get('upscale', 2) if h < 150 else 1
    if scale and scale > 1:
        gray = cv2.resize(gray, None, fx=scale, fy=scale, interpolation=cv2.INTER_CUBIC)
    mode = cfg.get('preprocess', 'gray')
    if mode == 'threshold':
        _, gray = cv2.threshold(gray, cfg.get('threshold', 185), 255, cv2.THRESH_BINARY_INV)
    elif mode == 'invert':
        gray = 255 - gray
    return cv2.cvtColor(gray, cv2.COLOR_GRAY2BGRA)
