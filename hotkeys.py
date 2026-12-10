"""Global hotkeys through RegisterHotKey, so they work while the game has focus."""
import ctypes
from ctypes import wintypes

from PyQt6.QtCore import QThread, pyqtSignal

MODS = {'alt': 0x1, 'ctrl': 0x2, 'shift': 0x4, 'win': 0x8}
MOD_NOREPEAT = 0x4000
WM_HOTKEY, WM_QUIT = 0x0312, 0x0012


def parse(combo):
    mods, vk = 0, None
    for part in combo.lower().replace(' ', '').split('+'):
        if part in MODS:
            mods |= MODS[part]
        elif len(part) == 1 and part.isalnum():
            vk = ord(part.upper())
        elif part.startswith('f') and part[1:].isdigit() and 1 <= int(part[1:]) <= 24:
            vk = 0x6F + int(part[1:])
        else:
            raise ValueError(f'ไม่รู้จักปุ่ม "{part}" ใน "{combo}"')
    if vk is None:
        raise ValueError(f'"{combo}" ไม่มีปุ่มหลัก')
    return mods, vk


class Hotkeys(QThread):
    pressed = pyqtSignal(str)
    failed = pyqtSignal(str)

    def __init__(self, binds):
        super().__init__()
        self.binds = binds
        self.tid = None

    def run(self):
        user32 = ctypes.windll.user32
        self.tid = ctypes.windll.kernel32.GetCurrentThreadId()
        names = {}
        for i, (name, combo) in enumerate(self.binds.items(), 1):
            try:
                mods, vk = parse(combo)
            except ValueError as e:
                self.failed.emit(str(e))
                continue
            if user32.RegisterHotKey(None, i, mods | MOD_NOREPEAT, vk):
                names[i] = name
            else:
                self.failed.emit(f'{combo} ถูกโปรแกรมอื่นจองไว้ ({name})')
        msg = wintypes.MSG()
        while user32.GetMessageW(ctypes.byref(msg), None, 0, 0) > 0:
            if msg.message == WM_HOTKEY and msg.wParam in names:
                self.pressed.emit(names[msg.wParam])
        for i in names:
            user32.UnregisterHotKey(None, i)

    def stop(self):
        if self.tid:
            ctypes.windll.user32.PostThreadMessageW(self.tid, WM_QUIT, 0, 0)
        self.wait(1000)
