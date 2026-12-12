"""Windows clipboard, global hotkeys and input synthesis."""

import ctypes as ct
import struct
from contextlib import contextmanager
from ctypes import wintypes as w
from time import sleep

from myclipboard.records import Capture

USER = ct.WinDLL("user32", use_last_error=True)
KERNEL = ct.WinDLL("kernel32", use_last_error=True)


def bind(library, name, result, *arguments):
    function = getattr(library, name)
    function.restype = result
    function.argtypes = arguments
    return function


sequence = bind(USER, "GetClipboardSequenceNumber", w.DWORD)
foreground = bind(USER, "GetForegroundWindow", w.HWND)
focus = bind(USER, "SetForegroundWindow", w.BOOL, w.HWND)
is_window = bind(USER, "IsWindow", w.BOOL, w.HWND)
window_process = bind(USER, "GetWindowThreadProcessId", w.DWORD, w.HWND, ct.POINTER(w.DWORD))
add_listener = bind(USER, "AddClipboardFormatListener", w.BOOL, w.HWND)
remove_listener = bind(USER, "RemoveClipboardFormatListener", w.BOOL, w.HWND)
register_hotkey = bind(USER, "RegisterHotKey", w.BOOL, w.HWND, ct.c_int, w.UINT, w.UINT)
unregister_hotkey = bind(USER, "UnregisterHotKey", w.BOOL, w.HWND, ct.c_int)
register_format = bind(USER, "RegisterClipboardFormatW", w.UINT, w.LPCWSTR)
open_clipboard = bind(USER, "OpenClipboard", w.BOOL, w.HWND)
close_clipboard = bind(USER, "CloseClipboard", w.BOOL)
empty_clipboard = bind(USER, "EmptyClipboard", w.BOOL)
has_format = bind(USER, "IsClipboardFormatAvailable", w.BOOL, w.UINT)
enum_formats = bind(USER, "EnumClipboardFormats", w.UINT, w.UINT)
get_data = bind(USER, "GetClipboardData", w.HANDLE, w.UINT)
set_data = bind(USER, "SetClipboardData", w.HANDLE, w.UINT, w.HANDLE)
clipboard_owner = bind(USER, "GetClipboardOwner", w.HWND)
global_alloc = bind(KERNEL, "GlobalAlloc", w.HGLOBAL, w.UINT, ct.c_size_t)
global_free = bind(KERNEL, "GlobalFree", w.HGLOBAL, w.HGLOBAL)
global_lock = bind(KERNEL, "GlobalLock", w.LPVOID, w.HGLOBAL)
global_unlock = bind(KERNEL, "GlobalUnlock", w.BOOL, w.HGLOBAL)
global_size = bind(KERNEL, "GlobalSize", ct.c_size_t, w.HGLOBAL)
key_state = bind(USER, "GetAsyncKeyState", w.SHORT, ct.c_int)

WM_HOTKEY = 0x0312
WM_CLIPBOARDUPDATE = 0x031D
MOD_NOREPEAT = 0x4000
UNICODE = 13
MAX_FORMAT_BYTES = 256 * 1024 * 1024
MAX_RICH_BYTES = 16 * 1024 * 1024
OWN_FORMAT = register_format("MyClipboard.Restored.v1")
EXCLUDE_FORMAT = register_format("ExcludeClipboardContentFromMonitorProcessing")
HISTORY_FORMAT = register_format("CanIncludeInClipboardHistory")
CLOUD_FORMAT = register_format("CanUploadToCloudClipboard")
PASSWORD_FORMAT = register_format("Clipboard Viewer Ignore")
FORMATS = {
    "PNG": register_format("PNG"),
    "DIBV5": 17,
    "DIB": 8,
    "HTML Format": register_format("HTML Format"),
    "Rich Text Format": register_format("Rich Text Format"),
}
RICH_FORMATS = ("HTML Format", "Rich Text Format")


class ChangedClipboard(Exception):
    """The clipboard changed before the requested operation could run."""


@contextmanager
def clipboard(hwnd, expected=None):
    for delay in (0, .002, .004, .008, .016, .032, .064):
        if delay:
            sleep(delay)
        if expected is not None and sequence() != expected:
            raise ChangedClipboard
        if open_clipboard(hwnd):
            break
    else:
        raise OSError("The Windows clipboard is busy.")
    try:
        if expected is not None and sequence() != expected:
            raise ChangedClipboard
        yield
    finally:
        close_clipboard()


def read_format(format_id, maximum=MAX_FORMAT_BYTES):
    handle = get_data(format_id)
    if not handle:
        return b""
    size = global_size(handle)
    if not size or size > maximum:
        return b""
    pointer = global_lock(handle)
    if not pointer:
        return b""
    try:
        return ct.string_at(pointer, size)
    finally:
        global_unlock(handle)


def capture(hwnd, expected, images):
    snapshot = read_snapshot(hwnd, expected, images)
    if snapshot is None:
        return None
    raw_text, formats = snapshot
    if raw_text:
        text = raw_text.decode("utf-16-le", errors="replace").partition("\0")[0]
        return Capture("text", text, formats)
    return Capture("image", "", formats)


def read_snapshot(hwnd, expected, images):
    with clipboard(hwnd, expected):
        if any(has_format(marker) for marker in (OWN_FORMAT, EXCLUDE_FORMAT, PASSWORD_FORMAT)):
            return None
        if has_format(HISTORY_FORMAT) and read_format(HISTORY_FORMAT, 64)[:4] == b"\0" * 4:
            return None
        raw_text = read_format(UNICODE) if has_format(UNICODE) else b""
        if len(raw_text) >= 2 and not raw_text.startswith(b"\0\0"):
            rich = tuple((name, data) for name in RICH_FORMATS
                         if has_format(FORMATS[name])
                         and (data := read_format(FORMATS[name], MAX_RICH_BYTES)))
            return raw_text, rich
        if not images:
            return None
        available = []
        format_id = enum_formats(0)
        while format_id and format_id not in available:
            available.append(format_id)
            format_id = enum_formats(format_id)
        formats = []
        if FORMATS["PNG"] in available and (data := read_format(FORMATS["PNG"])):
            formats.append(("PNG", data))
        # Windows enumerates the source formats before the formats it can synthesize.
        bitmap_names = {FORMATS["DIBV5"]: "DIBV5", FORMATS["DIB"]: "DIB"}
        for format_id in available:
            if format_id in bitmap_names and (data := read_format(format_id)):
                formats.append((bitmap_names[format_id], data))
                break
        if not formats and has_format(FORMATS["DIB"]) and (data := read_format(FORMATS["DIB"])):
            formats.append(("DIB", data))
        return (b"", tuple(formats)) if formats else None


def allocate(data):
    handle = global_alloc(0x0002, len(data))
    if not handle:
        raise MemoryError("Windows could not allocate clipboard memory.")
    pointer = global_lock(handle)
    if not pointer:
        global_free(handle)
        raise OSError("Windows could not lock clipboard memory.")
    try:
        ct.memmove(pointer, data, len(data))
    finally:
        global_unlock(handle)
    return handle


def restore(hwnd, item, expected=None):
    data = []
    if item.kind == "text":
        data.append((UNICODE, item.text.encode("utf-16-le") + b"\0\0"))
    data.extend((FORMATS[name], raw) for name, raw in item.formats if name in FORMATS and raw)
    if not data:
        raise ValueError("This item contains no supported clipboard data.")
    primary = len(data)
    data.extend(((OWN_FORMAT, b"\1"), (EXCLUDE_FORMAT, b"\1"),
                 (HISTORY_FORMAT, struct.pack("<I", 0)), (CLOUD_FORMAT, struct.pack("<I", 0))))
    handles = {}
    try:
        # Prepare memory before taking ownership, so other apps can keep using Ctrl+C.
        for format_id, raw in data:
            handles[format_id] = allocate(raw)
        with clipboard(hwnd, expected):
            if not empty_clipboard():
                raise OSError("Windows could not clear the clipboard for the selected item.")
            restored = 0
            for index, (format_id, _) in enumerate(data):
                if set_data(format_id, handles[format_id]):
                    handles.pop(format_id)
                    if index < primary:
                        restored += 1
            if not restored:
                raise OSError("Windows could not restore the selected item.")
        # Windows publishes synthesized formats as the clipboard closes.
        committed = sequence()
        if clipboard_owner() != hwnd or sequence() != committed:
            raise ChangedClipboard
        return committed
    finally:
        for handle in handles.values():
            global_free(handle)


def process_id(hwnd):
    if not hwnd:
        return 0
    result = w.DWORD()
    window_process(hwnd, ct.byref(result))
    return result.value


class KeyboardInput(ct.Structure):
    _fields_ = [("key", w.WORD), ("scan", w.WORD), ("flags", w.DWORD),
                ("time", w.DWORD), ("extra", ct.c_size_t)]


class MouseInput(ct.Structure):
    _fields_ = [("x", w.LONG), ("y", w.LONG), ("data", w.DWORD),
                ("flags", w.DWORD), ("time", w.DWORD), ("extra", ct.c_size_t)]


class InputData(ct.Union):
    _fields_ = [("keyboard", KeyboardInput), ("mouse", MouseInput)]


class Input(ct.Structure):
    _anonymous_ = ("data",)
    _fields_ = [("kind", w.DWORD), ("data", InputData)]


send_input = bind(USER, "SendInput", w.UINT, w.UINT, ct.POINTER(Input), ct.c_int)


def keys_busy():
    return any(key_state(key) & 0x8000 for key in (0x10, 0x11, 0x12, 0x5B, 0x5C, 0x56))


def send_paste(target, restored_sequence):
    if foreground() != target or sequence() != restored_sequence or keys_busy():
        return False
    events = (Input * 4)()
    for event, (key, flags) in zip(events, ((0x11, 0), (0x56, 0), (0x56, 2), (0x11, 2))):
        event.kind = 1
        event.keyboard = KeyboardInput(key, 0, flags, 0, 0)
    sent = send_input(4, events, ct.sizeof(Input))
    if 0 < sent < 4:
        releases = (Input * 2)(events[2], events[3])
        send_input(2, releases, ct.sizeof(Input))
    return sent == 4
