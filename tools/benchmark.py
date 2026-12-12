"""Windows integration checks and latency measurements using synthetic data."""

import argparse
import ctypes
import hashlib
import shutil
import statistics
import sys
from ctypes import wintypes
from dataclasses import replace
from io import BytesIO
from pathlib import Path
from time import perf_counter, process_time, time_ns
from uuid import uuid4

from PIL import Image
from PySide6.QtCore import QEventLoop, QProcess, QTimer, Qt
from PySide6.QtGui import QFont, QIcon
from PySide6.QtWidgets import QApplication, QPlainTextEdit, QPushButton, QWidget

from myclipboard.clipboard import windows
from myclipboard.records import Capture
from myclipboard.services.controller import Controller

ROOT = Path(__file__).resolve().parents[1]


def wait_for(predicate, timeout=3000):
    if predicate():
        return
    loop = QEventLoop()
    tick = QTimer()
    tick.setInterval(2)
    tick.timeout.connect(lambda: loop.quit() if predicate() else None)
    QTimer.singleShot(timeout, loop, loop.quit)
    tick.start()
    loop.exec()
    tick.stop()
    if not predicate():
        raise TimeoutError(f"Condition did not complete within {timeout} ms.")


def pause(milliseconds):
    loop = QEventLoop()
    QTimer.singleShot(milliseconds, loop, loop.quit)
    loop.exec()


def elapsed(start):
    return (perf_counter() - start) * 1000


def stats(label, values):
    p95 = statistics.quantiles(values, n=20, method="inclusive")[18] if len(values) > 1 else values[0]
    print(f"{label}: median {statistics.median(values):.1f} ms; p95 {p95:.1f} ms; "
          f"max {max(values):.1f} ms; n={len(values)}",
          flush=True)
    return p95


def input_keys(combinations):
    events = (windows.Input * len(combinations))()
    for event, (key, flags) in zip(events, combinations):
        event.kind = 1
        event.keyboard = windows.KeyboardInput(key, 0, flags, 0, 0)
    assert windows.send_input(len(events), events, ctypes.sizeof(windows.Input)) == len(events)


def press_hotkey(hotkey):
    modifiers, key = hotkey.binding
    keys = [code for flag, code in ((2, 0x11), (4, 0x10), (1, 0x12), (8, 0x5B)) if modifiers & flag]
    keys.append(key)
    input_keys([(code, 0) for code in keys] + [(code, 2) for code in reversed(keys)])


def run_target():
    class PasteTarget(QPlainTextEdit):
        def insertFromMimeData(self, source):
            if source.hasImage():
                image = source.imageData()
                print(f"image {image.width()}x{image.height()}", flush=True)
            elif source.hasText():
                print(f"text {len(source.text())}", flush=True)
                super().insertFromMimeData(source)

    app = QApplication([])
    edit = PasteTarget()
    edit.setWindowTitle("MyClipboard integration test target")
    edit.setWindowFlag(Qt.WindowType.WindowStaysOnTopHint)
    edit.resize(420, 170)
    top_left = app.primaryScreen().availableGeometry().topLeft()
    edit.move(top_left.x() + 30, top_left.y() + 30)
    edit.show()
    edit.activateWindow()
    edit.setFocus()
    print(int(edit.winId()), flush=True)
    return app.exec()


class Target:
    def __init__(self):
        self.process = QProcess()
        self.process.setWorkingDirectory(str(ROOT))
        self.process.readyReadStandardOutput.connect(self.read)
        self.data = b""
        self.lines = []
        self.process.start(sys.executable, ["-m", "tools.benchmark", "--target"])
        try:
            wait_for(lambda: bool(self.lines) or self.process.state() == QProcess.ProcessState.NotRunning, 7000)
            if not self.lines:
                raise RuntimeError(self.process.errorString() + " " +
                                   bytes(self.process.readAllStandardError()).decode(errors="replace"))
            self.hwnd = int(self.lines.pop(0))
        except Exception:
            self.close()
            raise

    def read(self):
        self.data += bytes(self.process.readAllStandardOutput())
        while b"\n" in self.data:
            line, self.data = self.data.split(b"\n", 1)
            self.lines.append(line.rstrip(b"\r"))

    def focus(self):
        windows.focus(self.hwnd)
        if windows.foreground() != self.hwnd:
            self.click_own_window()
        wait_for(lambda: windows.foreground() == self.hwnd, 1500)

    def click_own_window(self):
        user, w = windows.USER, wintypes
        rect = w.RECT()
        cursor = w.POINT()
        rectangle = windows.bind(user, "GetWindowRect", w.BOOL, w.HWND, ctypes.POINTER(w.RECT))
        cursor_position = windows.bind(user, "GetCursorPos", w.BOOL, ctypes.POINTER(w.POINT))
        move_cursor = windows.bind(user, "SetCursorPos", w.BOOL, ctypes.c_int, ctypes.c_int)
        window_at = windows.bind(user, "WindowFromPoint", w.HWND, w.POINT)
        root_owner = windows.bind(user, "GetAncestor", w.HWND, w.HWND, w.UINT)
        if not rectangle(self.hwnd, ctypes.byref(rect)) or not cursor_position(ctypes.byref(cursor)):
            return
        point = w.POINT((rect.left + rect.right) // 2, (rect.top + rect.bottom) // 2)
        if root_owner(window_at(point), 2) != self.hwnd:
            return
        events = (windows.Input * 2)()
        events[0].mouse = windows.MouseInput(0, 0, 0, 2, 0, 0)
        events[1].mouse = windows.MouseInput(0, 0, 0, 4, 0, 0)
        if move_cursor(point.x, point.y):
            windows.send_input(2, events, ctypes.sizeof(windows.Input))
            pause(45)
            move_cursor(cursor.x, cursor.y)

    def close(self):
        if self.process.state() == QProcess.ProcessState.NotRunning:
            return
        self.process.terminate()
        if not self.process.waitForFinished(750):
            self.process.kill()
            self.process.waitForFinished(750)


class ClipboardTest:
    """Back up supported current clipboard formats before publishing synthetic data."""

    bitmap = 2
    copy_image = windows.bind(windows.USER, "CopyImage", wintypes.HANDLE,
                              wintypes.HANDLE, wintypes.UINT, ctypes.c_int, ctypes.c_int, wintypes.UINT)
    delete_object = windows.bind(ctypes.WinDLL("gdi32"), "DeleteObject", wintypes.BOOL, wintypes.HANDLE)

    def __init__(self, controller):
        self.controller = controller
        self.source = QWidget()
        self.hwnd = int(self.source.winId())
        self.expected = None
        self.original = {}

    def __enter__(self):
        allowed = {1, 2, 7, 8, 13, 16, 17, *windows.FORMATS.values(),
                   windows.HISTORY_FORMAT, windows.CLOUD_FORMAT, windows.EXCLUDE_FORMAT,
                   windows.PASSWORD_FORMAT, windows.OWN_FORMAT}
        try:
            with windows.clipboard(self.hwnd):
                identity = windows.enum_formats(0)
                while identity:
                    if identity not in allowed:
                        raise RuntimeError("Unsupported current clipboard format. Existing clipboard was left intact.")
                    if identity == self.bitmap:
                        handle = self.copy_image(windows.get_data(identity), 0, 0, 0, 0)
                    else:
                        data = windows.read_format(identity)
                        handle = windows.allocate(data) if data else None
                    if not handle:
                        raise RuntimeError("Current clipboard could not be backed up. Existing clipboard was left intact.")
                    self.original[identity] = handle
                    identity = windows.enum_formats(identity)
                self.expected = windows.sequence()
        except Exception:
            self.release(self.original)
            raise
        return self

    def __exit__(self, *exc):
        self.controller.preferences = replace(self.controller.preferences, monitoring=False)
        self.controller.invalidate_capture()
        try:
            if windows.clipboard_owner() in {self.hwnd, self.controller.popup.hwnd}:
                self.expected = windows.sequence()
                self.publish(self.original, restore=True)
        finally:
            self.release(self.original)

    def confirm_restore(self):
        with windows.clipboard(self.hwnd):
            if windows.clipboard_owner() == self.controller.popup.hwnd and windows.has_format(windows.OWN_FORMAT):
                self.expected = windows.sequence()

    def publish(self, handles, *, restore=False):
        with windows.clipboard(self.hwnd, self.expected):
            if restore and windows.clipboard_owner() not in {self.hwnd, self.controller.popup.hwnd}:
                return
            if not windows.empty_clipboard():
                raise OSError("Clipboard test could not take ownership.")
            try:
                for identity, handle in list(handles.items()):
                    if not windows.set_data(identity, handle):
                        raise OSError("Clipboard test could not publish a format.")
                    handles.pop(identity)
            finally:
                self.expected = windows.sequence()
        if windows.clipboard_owner() == self.hwnd:
            self.expected = windows.sequence()

    def copy(self, formats, *, excluded=False):
        formats = {**formats, windows.CLOUD_FORMAT: b"\0" * 4}
        if excluded:
            formats[windows.EXCLUDE_FORMAT] = b"\1"
        handles = {}
        try:
            for identity, data in formats.items():
                handles[identity] = windows.allocate(data)
            self.publish(handles)
        finally:
            self.release(handles)

    def release(self, handles):
        for identity, handle in handles.items():
            if identity == self.bitmap:
                self.delete_object(handle)
            else:
                windows.global_free(handle)
        handles.clear()


def seed(controller, count):
    def add_items():
        def rows():
            for index in range(count):
                content = f"Benchmark record {index:05} · {'x' * 220}"
                yield hashlib.sha256(content.encode()).digest(), time_ns(), content, content, content.casefold()

        with controller.history.connection(write=True) as connection, connection:
            connection.executemany("""
                INSERT INTO entries(kind, digest, timestamp, text, preview, search)
                VALUES ('text', ?, ?, ?, ?, ?)
            """, rows())

    finished = []
    controller.workers.run("write", add_items, lambda _, error: finished.append(error))
    wait_for(lambda: bool(finished), 30_000)
    if finished[0]:
        raise finished[0]
    controller.request_refresh()
    wait_for(lambda: controller.popup.model.rowCount() == 80)


def benchmark_popup(controller, target):
    assert controller.hotkey.active_id, "No available hotkey."
    measurements = []
    frame = []
    popup = controller.popup
    popup.painted.connect(lambda: QTimer.singleShot(0, lambda: frame.append(perf_counter())))
    for _ in range(16):
        target.focus()
        assert not windows.keys_busy()
        frame.clear()
        start = perf_counter()
        press_hotkey(controller.hotkey)
        wait_for(lambda: popup.isVisible() and bool(frame))
        assert windows.foreground() == popup.hwnd
        measurements.append((frame[0] - start) * 1000)
        press_hotkey(controller.hotkey)
        wait_for(lambda: not popup.isVisible())
    p95 = stats(f"Global hotkey ({controller.hotkey.text}) to first popup paint", measurements)
    return p95


def benchmark_search(controller):
    controller.open_popup()
    results = []
    for number in (4999, 3141, 2718, 1337, 999):
        query = f"record {number:05}"
        start = perf_counter()
        controller.popup.search.setText(query)
        try:
            wait_for(lambda: controller.displayed_query == query)
        except TimeoutError as error:
            raise RuntimeError(
                f"Search query {query!r} did not display. Status: {controller.popup.status.text()!r}, "
                f"active query: {controller.query_active}, timer: {controller.search_timer.isActive()}."
            ) from error
        assert controller.popup.model.rowCount() == 1
        results.append(elapsed(start))
    stats("Search input to displayed result with 5,000 entries", results)
    controller.popup.search.clear()
    wait_for(lambda: controller.displayed_query == "")
    controller.popup.hide()


def verify_outside_click(controller, target):
    target.focus()
    press_hotkey(controller.hotkey)
    wait_for(controller.popup.isVisible)
    popup = controller.popup
    clear = next(button for button in popup.findChildren(QPushButton) if button.menu())
    menu = clear.menu()
    menu.popup(clear.mapToGlobal(clear.rect().bottomLeft()))
    wait_for(menu.isVisible)
    pause(50)
    assert popup.isVisible(), "The popup hid while its menu was open."
    menu.hide()
    controller.show_settings()
    wait_for(controller.settings_dialog.isVisible)
    pause(50)
    assert popup.isVisible(), "The popup hid while Settings was open."
    controller.settings_dialog.reject()
    wait_for(lambda: windows.foreground() == popup.hwnd)
    target.click_own_window()
    wait_for(lambda: windows.foreground() == target.hwnd)
    assert not popup.isVisible(), "Clicking another window left the popup open."
    print("Clicking outside hid the popup and activated the clicked window.", flush=True)


def benchmark_capture(controller, target):
    saved = []
    controller.capture_saved.connect(saved.append)
    restored = []
    restore_times = []
    controller.restored.connect(restored.append)
    measurements = []
    with ClipboardTest(controller) as clipboard:
        for index in range(8):
            original = f"Native clipboard benchmark {index} · Unicode ✓"
            start = perf_counter()
            clipboard.copy({windows.UNICODE: original.encode("utf-16-le") + b"\0\0"})
            ready = perf_counter()
            wait_for(lambda: len(saved) == index + 1)
            assert controller.history.read(saved[-1]).text == original
            measurements.append((perf_counter() - ready) * 1000)
            assert elapsed(start) < 2000
        stats("Native text clipboard update to persisted history", measurements)
        text_id = saved[-1]
        # An opted-out payload must never be written to history.
        secret = "Synthetic excluded test " + uuid4().hex
        clipboard.copy({windows.UNICODE: secret.encode("utf-16-le") + b"\0\0"}, excluded=True)
        with windows.clipboard(clipboard.hwnd, clipboard.expected):
            assert windows.has_format(windows.EXCLUDE_FORMAT), "Windows removed the test clipboard marker."
        pause(100)
        assert not controller.history.page(secret, 0, 1), "An opted-out item was saved."
        count = len(saved)
        target.focus()
        press_hotkey(controller.hotkey)
        wait_for(controller.popup.isVisible)
        start = perf_counter()
        controller.select(text_id, False)
        wait_for(lambda: bool(restored))
        clipboard.confirm_restore()
        assert restored[-1], controller.popup.status.text()
        wait_for(lambda: bool(target.lines))
        assert target.lines.pop(0) == f"text {len(original)}".encode()
        restore_times.append(elapsed(start))
        stats("Select text to paste in a separate process", restore_times)
        measurements = []
        for dimensions in ((1920, 1080), (3840, 2160)):
            buffer = BytesIO()
            with Image.new("RGB", dimensions, "#65bb99") as image:
                image.save(buffer, format="DIB")
            clipboard.copy({windows.FORMATS["DIB"]: buffer.getvalue()})
            start = perf_counter()
            count += 1
            wait_for(lambda: len(saved) == count, 5000)
            measurements.append(elapsed(start))
            data = controller.history.read(saved[-1])
            assert data.dimensions == dimensions
            assert data.formats[0][0] == "DIB", data.formats[0][0]
            assert data.formats[0][1].startswith(buffer.getvalue())
            stats(f"Native {dimensions[0]}x{dimensions[1]} DIB update to history and thumbnail",
                  measurements[-1:])
            target.focus()
            press_hotkey(controller.hotkey)
            wait_for(controller.popup.isVisible)
            start = perf_counter()
            controller.select(saved[-1], False)
            wait_for(lambda: len(restored) == len(measurements) + 1)
            clipboard.confirm_restore()
            assert restored[-1], controller.popup.status.text()
            wait_for(lambda: bool(target.lines))
            assert target.lines.pop(0) == f"image {dimensions[0]}x{dimensions[1]}".encode()
            stats(f"Select {dimensions[0]}x{dimensions[1]} image to paste in a separate process",
                  [elapsed(start)])
            if dimensions == (3840, 2160):
                cold, warm = [], []
                for _ in range(5):
                    controller.history.expire_image_cache()
                    start = perf_counter()
                    controller.history.read(saved[-1])
                    cold.append(elapsed(start))
                    start = perf_counter()
                    controller.history.read(saved[-1])
                    warm.append(elapsed(start))
                stats("4K native payload read from file", cold)
                stats("4K native payload read with recent-image cache", warm)


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--target", action="store_true", help=argparse.SUPPRESS)
    parser.add_argument("--native-clipboard", action="store_true",
                        help="Temporarily replace supported clipboard content with test data, then restore it.")
    options = parser.parse_args()
    if options.target:
        return run_target()
    root = ROOT / "build" / "benchmarks" / uuid4().hex
    app = QApplication([])
    app.setQuitOnLastWindowClosed(False)
    app.setStyle("Fusion")
    app.setFont(QFont("Segoe UI", 10))
    controller = Controller(app, root, QIcon(str(ROOT / "assets" / "myclipboard.ico")), isolated=True)
    target = None
    try:
        wait_for(lambda: controller.displayed_query == "")
        controller.preferences = replace(controller.preferences, maximum=6000)
        seed(controller, 5000)
        target = Target()
        verify_outside_click(controller, target)
        popup_p95 = benchmark_popup(controller, target)
        benchmark_search(controller)
        if options.native_clipboard:
            benchmark_capture(controller, target)
        pause(300)
        started = perf_counter()
        cpu = process_time()
        pause(5000)
        print(f"Idle process CPU over 5 s: {(process_time() - cpu) / (perf_counter() - started) * 100:.2f}%",
              flush=True)
        assert popup_p95 < 100, f"Popup p95 missed the 100 ms target: {popup_p95:.1f} ms."
    finally:
        if target:
            target.close()
        controller.quit()
        wait_for(lambda: not controller.workers.active, 6000)
        if root.exists():
            shutil.rmtree(root)
    return 0


if __name__ == "__main__":
    sys.exit(main())
