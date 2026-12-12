"""Verify the frozen build runs from a different working directory."""

import ctypes
import os
import subprocess
import tempfile
from ctypes import wintypes
from pathlib import Path
from time import monotonic, sleep

from myclipboard import APP_ID, APP_NAME
from myclipboard.clipboard import windows
from myclipboard.database.history import History
from myclipboard.records import Capture
from myclipboard.settings.preferences import Preferences

ROOT = Path(__file__).resolve().parents[1]
CALLBACK = ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HWND, wintypes.LPARAM)
enum_windows = windows.bind(windows.USER, "EnumWindows", wintypes.BOOL, CALLBACK, wintypes.LPARAM)
window_text = windows.bind(windows.USER, "GetWindowTextW", ctypes.c_int, wintypes.HWND,
                           wintypes.LPWSTR, ctypes.c_int)
visible = windows.bind(windows.USER, "IsWindowVisible", wintypes.BOOL, wintypes.HWND)
post = windows.bind(windows.USER, "PostMessageW", wintypes.BOOL, wintypes.HWND,
                    wintypes.UINT, wintypes.WPARAM, wintypes.LPARAM)


def popup_for(pid):
    matches = []
    title = ctypes.create_unicode_buffer(50)

    @CALLBACK
    def examine(hwnd, _):
        if windows.process_id(hwnd) == pid:
            window_text(hwnd, title, len(title))
            if title.value == APP_NAME:
                matches.append(hwnd)
        return True

    enum_windows(examine, 0)
    return next(iter(matches), 0)


def until(predicate):
    deadline = monotonic() + 10
    while monotonic() < deadline:
        if result := predicate():
            return result
        sleep(.02)
    raise TimeoutError("The packaged application did not respond within ten seconds.")


def main():
    program = ROOT / "dist" / APP_ID / "CopyPaste.exe"
    existing_shortcuts = [program.with_name(name) for name in ("MyClipboard.exe", "SandhuClipboard.exe")]
    assert program.is_file()
    assert all(shortcut.is_file() for shortcut in existing_shortcuts)
    with tempfile.TemporaryDirectory(dir=ROOT / "build") as temporary:
        appdata = Path(temporary)
        data = appdata / APP_ID
        history = History(data)
        history.initialize()
        identity = history.save(Capture("text", "Package persistence smoke check", ()), 1, 100)
        Preferences(monitoring=False).save(data)
        environment = {**os.environ, "LOCALAPPDATA": str(appdata)}
        instance = subprocess.Popen([str(program), "--background"], cwd=appdata, env=environment)
        try:
            popup = until(lambda: popup_for(instance.pid))
            assert not visible(popup)
            for shortcut in existing_shortcuts:
                subprocess.run([str(shortcut)], cwd=appdata, env=environment, check=True, timeout=10)
                until(lambda: visible(popup))
                assert popup_for(instance.pid) == popup
                post(popup, 0x0010, 0, 0)  # WM_CLOSE hides the popup without exiting.
                until(lambda: not visible(popup))
            assert history.read(identity).text == "Package persistence smoke check"
            assert instance.poll() is None
        finally:
            if instance.poll() is None:
                instance.terminate()
            instance.wait(timeout=10)
    print("Packaged smoke check passed: background launch, same-window reopen, hide, and storage.")


if __name__ == "__main__":
    main()
