"""The Thai subtitle window over the game, and the drag-to-select subtitle box."""
import ctypes

from PyQt6.QtCore import QRect, Qt, QTimer, pyqtSignal
from PyQt6.QtGui import QColor, QFont, QFontMetrics, QPainter, QPen
from PyQt6.QtWidgets import QWidget

WDA_EXCLUDEFROMCAPTURE = 0x11
_OUTLINE = [(dx, dy) for dx in (-2, -1, 0, 1, 2) for dy in (-2, -1, 0, 1, 2) if dx or dy]


def exclude_from_capture(widget):
    """Hides the window from screen capture (Windows 10 2004+), so the OCR never reads our own text.
    Windows refuses this for per-pixel transparent windows, which is why cover mode uses an opaque one."""
    try:
        return bool(ctypes.windll.user32.SetWindowDisplayAffinity(int(widget.winId()), WDA_EXCLUDEFROMCAPTURE))
    except Exception:
        return False


class Overlay(QWidget):
    """cover: an opaque dark box over the English line, hidden from capture so the OCR still sees the game.
    above: transparent text floating clear of the subtitle box, so nothing needs hiding."""
    capture_exclusion_failed = pyqtSignal()

    def __init__(self, cfg):
        super().__init__(None, Qt.WindowType.FramelessWindowHint | Qt.WindowType.WindowStaysOnTopHint
                         | Qt.WindowType.Tool | Qt.WindowType.WindowTransparentForInput)
        self.cfg = cfg
        self.cover = cfg['overlay']['mode'] == 'cover'
        if self.cover:
            self.setWindowOpacity(max(.3, min(1.0, cfg['overlay']['box_opacity'])))
        else:
            self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground)
        self.setAttribute(Qt.WidgetAttribute.WA_ShowWithoutActivating)
        self.text, self.kind = '', 'th'
        self.excluded = None
        self.region, self.dpr = None, 1.0
        self._top = QTimer(self, interval=2000, timeout=self.raise_)   # borderless games like to cover us

    def place(self, region, dpr):
        self.region, self.dpr = region, dpr
        x, y, w, h = [v / dpr for v in region]
        if self.cover:
            rect = QRect(int(x) - 6, int(y) - 6, int(w) + 12, int(h) + 12)
        else:
            hh = int(max(h * 1.3, self.cfg['overlay']['font_size'] * 2.8))
            top = y - hh - 6
            if top < 0:                        # no room above the box: float below it instead
                top = y + h + 6
            rect = QRect(int(x), int(top), int(w), hh)
        self.setGeometry(rect)
        self.update()

    def showEvent(self, e):
        super().showEvent(e)
        if self.excluded is None and self.cover:
            self.excluded = exclude_from_capture(self)
            if not self.excluded:
                self.capture_exclusion_failed.emit()
        self._top.start()

    def show_text(self, text, kind='th'):
        self.text, self.kind = text, kind
        if not self.isVisible():
            self.show()
        self.update()

    def clear_text(self):
        self.text = ''
        self.hide()

    def paintEvent(self, e):
        if not self.text:
            return
        o = self.cfg['overlay']
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        p.setRenderHint(QPainter.RenderHint.TextAntialiasing)
        r = self.rect()
        if self.cover:
            p.fillRect(r, QColor(8, 10, 12))
        inner = r.adjusted(14, 4, -14, -4)
        flags = int(Qt.AlignmentFlag.AlignCenter) | int(Qt.TextFlag.TextWordWrap)
        font = QFont(o['font'])
        font.setWeight(QFont.Weight.DemiBold)
        size = o['font_size'] if self.kind == 'th' else int(o['font_size'] * .75)
        while size > 12:                   # shrink long lines until they fit the box
            font.setPixelSize(size)
            br = QFontMetrics(font).boundingRect(inner, flags, self.text)
            if br.height() <= inner.height() and br.width() <= inner.width():
                break
            size -= 2
        p.setFont(font)
        p.setPen(QColor(0, 0, 0, 235))
        for dx, dy in _OUTLINE:
            p.drawText(inner.translated(dx, dy), flags, self.text)
        p.setPen(QColor(o['color']) if self.kind == 'th' else QColor(190, 190, 190))
        p.drawText(inner, flags, self.text)


class RegionSelector(QWidget):
    """Full-screen veil: drag a box around the subtitle line. Esc cancels."""
    selected = pyqtSignal(QRect)
    cancelled = pyqtSignal()

    def __init__(self, screen):
        super().__init__(None, Qt.WindowType.FramelessWindowHint | Qt.WindowType.WindowStaysOnTopHint | Qt.WindowType.Tool)
        self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground)
        self.setGeometry(screen.geometry())
        self.setCursor(Qt.CursorShape.CrossCursor)
        self.a = self.b = None

    def showEvent(self, e):
        super().showEvent(e)
        self.activateWindow()
        self.setFocus()

    def _rect(self):
        return QRect(self.a, self.b).normalized() if self.a and self.b else None

    def paintEvent(self, e):
        p = QPainter(self)
        p.fillRect(self.rect(), QColor(0, 0, 0, 110))
        r = self._rect()
        if r:
            p.setCompositionMode(QPainter.CompositionMode.CompositionMode_Source)
            p.fillRect(r, QColor(0, 0, 0, 2))          # nearly clear, but still catches the mouse
            p.setCompositionMode(QPainter.CompositionMode.CompositionMode_SourceOver)
            p.setPen(QPen(QColor('#ff6b4a'), 2))
            p.drawRect(r)
        f = QFont('Leelawadee UI')
        f.setPixelSize(22)
        p.setFont(f)
        p.setPen(QColor('white'))
        p.drawText(self.rect().adjusted(0, 40, 0, 0), int(Qt.AlignmentFlag.AlignHCenter),
                   'ลากกรอบครอบบรรทัดซับอังกฤษ (เผื่อพื้นที่ให้ซับ 2 บรรทัด) · Esc ยกเลิก')

    def mousePressEvent(self, e):
        self.a = self.b = e.position().toPoint()
        self.update()

    def mouseMoveEvent(self, e):
        if self.a:
            self.b = e.position().toPoint()
            self.update()

    def mouseReleaseEvent(self, e):
        r = self._rect()
        self.close()
        if r and r.width() > 40 and r.height() > 15:
            self.selected.emit(r)
        else:
            self.cancelled.emit()

    def keyPressEvent(self, e):
        if e.key() == Qt.Key.Key_Escape:
            self.close()
            self.cancelled.emit()
