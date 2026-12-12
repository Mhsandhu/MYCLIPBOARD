import ctypes

from PySide6.QtCore import Qt
from PySide6.QtGui import QKeySequence

from myclipboard.clipboard import windows


def parse_shortcut(text):
    sequence = QKeySequence.fromString(text, QKeySequence.SequenceFormat.PortableText)
    if sequence.count() != 1:
        raise ValueError("Choose one key combination, such as Ctrl+Shift+V.")
    combination = sequence[0]
    modifiers = combination.keyboardModifiers()
    keys = Qt.KeyboardModifier
    modifier_bits = sum(bit for flag, bit in (
        (keys.AltModifier, 1), (keys.ControlModifier, 2),
        (keys.ShiftModifier, 4), (keys.MetaModifier, 8),
    ) if modifiers & flag)
    key = combination.key()
    if Qt.Key.Key_A <= key <= Qt.Key.Key_Z or Qt.Key.Key_0 <= key <= Qt.Key.Key_9:
        vk = int(key)
    elif Qt.Key.Key_F1 <= key <= Qt.Key.Key_F11:
        vk = int(key - Qt.Key.Key_F1) + 0x70
    else:
        raise ValueError("Choose a letter, number, or a function key from F1 to F11.")
    if not modifier_bits & 3:
        raise ValueError("Include Ctrl or Alt in the shortcut.")
    if modifier_bits == 2 and vk in map(ord, "ACVXZ"):
        raise ValueError("Choose a shortcut that leaves common editing keys available.")
    return modifier_bits | windows.MOD_NOREPEAT, vk


class Hotkey:
    def __init__(self, hwnd):
        self.hwnd = hwnd
        self.active_id = 0
        self.binding = None
        self.text = ""

    def set(self, text):
        binding = parse_shortcut(text)
        if binding == self.binding:
            self.text = text
            return
        candidate = 1 if self.active_id != 1 else 2
        if not windows.register_hotkey(self.hwnd, candidate, *binding):
            code = ctypes.get_last_error()
            raise ValueError(f"Windows could not register {text} (error {code}). Choose another shortcut.")
        if self.active_id:
            windows.unregister_hotkey(self.hwnd, self.active_id)
        self.active_id = candidate
        self.binding = binding
        self.text = text

    def set_with_fallback(self, text):
        try:
            self.set(text)
        except ValueError as original:
            for fallback in ("Ctrl+Alt+V", "Ctrl+Alt+F9", "Ctrl+Alt+F11"):
                if fallback == text:
                    continue
                try:
                    self.set(fallback)
                    return True
                except ValueError:
                    continue
            raise original
        return False

    def close(self):
        if self.active_id:
            windows.unregister_hotkey(self.hwnd, self.active_id)
