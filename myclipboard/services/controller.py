import logging
import os
from collections import OrderedDict
from dataclasses import replace
from functools import partial
from threading import Event
from time import monotonic, time_ns

from PySide6.QtCore import QObject, QTimer, Signal
from PySide6.QtGui import QImage, QPixmap
from PySide6.QtWidgets import QMenu, QMessageBox, QSystemTrayIcon

from myclipboard import APP_NAME
from myclipboard.clipboard import windows
from myclipboard.clipboard.images import prepare_image
from myclipboard.database.history import History
from myclipboard.services.hotkey import Hotkey
from myclipboard.services.workers import Workers
from myclipboard.settings.preferences import Preferences, set_startup
from myclipboard.ui.popup import Popup
from myclipboard.ui.settings_dialog import SettingsDialog
from myclipboard.ui.theme import apply_theme

LOGGER = logging.getLogger(__name__)
PAGE_SIZE = 80


class Controller(QObject):
    history_available = Signal()
    capture_saved = Signal(int)
    restored = Signal(bool)

    def __init__(self, application, root, icon, *, isolated=False):
        super().__init__()
        self.app = application
        self.root = root
        self.isolated = isolated
        self.icon = icon
        self.history = History(root)
        self.preferences = Preferences.load(root)
        self.workers = Workers()
        self.ready = False
        self.exiting = False
        self.exit_waiting = False
        self.epoch = 0
        self.last_sequence = windows.sequence()
        self.capture_active = False
        self.pending_capture = None
        self.images_active = 0
        self.images_writing = 0
        self.previous_target = None
        self.selection_active = False
        self.presentation = 0
        self.settings_dialog = None
        self.settings_busy = False
        self.clearing = False

        self.query = ""
        self.displayed_query = None
        self.query_ticket = 0
        self.query_active = False
        self.search_cancel = None
        self.next_read = None
        self.more = False
        self.refresh_pending = False
        self.search_timer = self.timer(self.request_refresh)
        self.image_cache_timer = self.timer(self.history.expire_image_cache)
        self.pixmaps = OrderedDict()
        self.thumbnail_pending = set()

        colors = apply_theme(self.app, self.preferences.theme)
        self.popup = Popup(icon, colors, self.thumbnail)
        self.popup.hotkey.connect(self.global_hotkey)
        self.popup.clipboard_changed.connect(self.clipboard_update)
        self.popup.native_handle_changed.connect(self.bind_native_window)
        self.popup.query_changed.connect(self.search_changed)
        self.popup.page_requested.connect(self.next_page)
        self.popup.item_requested.connect(self.select)
        self.popup.preview_requested.connect(self.preview_text)
        self.popup.settings_requested.connect(self.show_settings)
        self.popup.pin_requested.connect(self.pin)
        self.popup.delete_requested.connect(self.delete)
        self.popup.clear_requested.connect(self.clear)
        self.hotkey = None
        self.listening = False
        self.tray = QSystemTrayIcon(icon, self)
        self.tray_menu = QMenu()
        self.tray_menu.addAction(f"Open {APP_NAME}", self.open_popup)
        self.tray_menu.addAction("Settings", self.show_settings)
        self.pause_action = self.tray_menu.addAction("Pause clipboard history", self.toggle_monitoring)
        self.tray_menu.addSeparator()
        self.tray_menu.addAction("Exit", self.quit)
        self.tray.setContextMenu(self.tray_menu)
        self.tray.activated.connect(self.tray_click)
        if not isolated:
            self.tray.show()
        self.app.styleHints().colorSchemeChanged.connect(self.system_theme_changed)
        self.bind_native_window(self.popup.hwnd)
        self.workers.run("write", self.history.open_writer, self.initialized)

    def bind_native_window(self, hwnd):
        if self.exiting:
            return
        shortcut = self.preferences.shortcut
        if self.hotkey is not None:
            shortcut = self.hotkey.text or shortcut
            if self.listening:
                windows.remove_listener(self.hotkey.hwnd)
            self.hotkey.close()
        self.hotkey = Hotkey(hwnd)
        try:
            fallback = self.hotkey.set_with_fallback(shortcut)
        except ValueError as error:
            fallback = False
            self.report(str(error))
        self.update_status()
        if fallback:
            self.report(f"{shortcut} is unavailable. Using {self.hotkey.text}.")
        self.listening = bool(windows.add_listener(hwnd))
        if not self.listening:
            self.report(f"Windows clipboard notifications are unavailable. Restart {APP_NAME} to retry.")
        self.clipboard_update()

    def timer(self, callback):
        timer = QTimer(self)
        timer.setSingleShot(True)
        timer.timeout.connect(callback)
        return timer

    def initialized(self, _, error):
        if error:
            self.report("Clipboard history storage could not be opened.", error)
            self.popup.empty_title.setText("History unavailable")
            self.popup.empty_hint.setText(f"Check access to the local storage folder and restart {APP_NAME}.")
        else:
            self.ready = True
            self.request_refresh()
            self.start_capture()

    def global_hotkey(self, identity):
        if self.exiting or not identity or identity != self.hotkey.active_id:
            return
        if self.settings_dialog and self.settings_dialog.isVisible():
            self.settings_dialog.raise_()
            self.settings_dialog.activateWindow()
        elif self.popup.isVisible():
            self.popup.hide()
        else:
            self.open_popup()

    def open_popup(self):
        if self.exiting:
            return
        if not self.popup.isVisible():
            foreground = windows.foreground()
            pid = windows.process_id(foreground)
            self.previous_target = (foreground, pid) if pid and pid != os.getpid() else None
            self.presentation += 1
        self.popup.present()
        if self.ready and (self.displayed_query != self.query or self.refresh_pending):
            self.search_timer.start(0)

    def tray_click(self, reason):
        if reason == QSystemTrayIcon.ActivationReason.Trigger:
            self.open_popup()

    def update_status(self):
        watching = self.preferences.monitoring
        self.pause_action.setText("Pause clipboard history" if watching else "Resume clipboard history")
        self.tray.setToolTip(APP_NAME if watching else f"{APP_NAME} · Recording paused")
        if not watching:
            status = "Recording paused"
        elif not self.hotkey.active_id:
            status = "Choose an available shortcut in Settings"
        else:
            status = f"{self.hotkey.text} to toggle  ·  Enter to {'paste' if self.preferences.auto_paste else 'copy'}"
        self.popup.message(status)

    def report(self, message, error=None):
        if error:
            LOGGER.warning("%s [%s]", message, type(error).__name__)
        self.popup.message(message)
        if not self.popup.isVisible() and self.tray.isVisible():
            self.tray.showMessage(APP_NAME, message, QSystemTrayIcon.MessageIcon.Information, 3200)

    def clipboard_update(self):
        if not self.preferences.monitoring or self.exiting or self.clearing:
            return
        current = windows.sequence()
        if current == self.last_sequence:
            return
        self.last_sequence = current
        self.pending_capture = (current, time_ns(), self.epoch, self.preferences.images)
        self.start_capture()

    def start_capture(self):
        if (not self.ready or self.exiting or self.capture_active or not self.pending_capture
                or self.images_active + self.images_writing >= 3):
            return
        identity, timestamp, epoch, images = self.pending_capture
        self.pending_capture = None
        self.capture_active = True
        self.workers.run("capture", windows.capture, partial(self.captured, timestamp, epoch),
                         self.popup.hwnd, identity, images)

    def captured(self, timestamp, epoch, item, error):
        self.capture_active = False
        if error and not isinstance(error, windows.ChangedClipboard):
            self.report("A clipboard item could not be read.", error)
        if item and epoch == self.epoch:
            if item.kind == "image":
                self.images_active += 1
                self.workers.run("images", prepare_image, partial(self.image_ready, item, timestamp, epoch), item)
            else:
                self.save_capture(item, timestamp)
        self.start_capture()
        self.finish_quit()

    def image_ready(self, original, timestamp, epoch, image, error):
        self.images_active -= 1
        if epoch == self.epoch:
            if error:
                self.report("Image preview could not be generated. The original image was kept.", error)
            self.images_writing += 1
            self.save_capture(image or original, timestamp)
        self.start_capture()
        self.finish_quit()

    def save_capture(self, item, timestamp):
        self.workers.run("write", self.history.save, partial(self.saved, item.kind),
                         item, timestamp, self.preferences.maximum)

    def saved(self, kind, identity, error):
        if kind == "image":
            self.images_writing -= 1
            self.start_capture()
            if not error and not self.exiting:
                self.image_cache_timer.start(45_000)
        if error:
            self.report("A clipboard item could not be saved.", error)
        else:
            self.capture_saved.emit(identity)
            self.schedule_refresh()
        self.finish_quit()

    def search_changed(self, value):
        query = value.strip()
        if query == self.query:
            return
        self.query = query
        self.query_ticket += 1
        self.next_read = None
        if self.search_cancel:
            self.search_cancel.set()
        self.popup.message("Searching history…" if query else "Loading recent items…")
        self.schedule_refresh(20)

    def schedule_refresh(self, delay=30):
        self.refresh_pending = True
        if self.ready and not self.exiting and not self.search_timer.isActive():
            self.search_timer.start(delay)

    def request_refresh(self):
        if self.exiting or not self.ready:
            return
        self.refresh_pending = False
        self.query_ticket += 1
        self.queue_page(self.query_ticket, self.query, 0)

    def next_page(self):
        if (self.more and not self.query_active and not self.refresh_pending
                and self.query == self.displayed_query and not self.exiting):
            self.queue_page(self.query_ticket, self.query, self.popup.model.rowCount())

    def queue_page(self, ticket, query, offset):
        if self.query_active:
            self.next_read = (ticket, query, offset)
            return
        self.query_active = True
        self.search_cancel = Event()
        self.workers.run("search", self.history.page, partial(self.page_loaded, ticket, query, offset),
                         query, offset, PAGE_SIZE + 1, self.search_cancel)

    def page_loaded(self, ticket, query, offset, rows, error):
        self.query_active = False
        self.search_cancel = None
        if ticket == self.query_ticket:
            if error:
                self.report("Clipboard history could not be loaded.", error)
            else:
                self.more = len(rows) > PAGE_SIZE
                page = rows[:PAGE_SIZE]
                if offset:
                    self.popup.model.append(page)
                else:
                    preserve = query == self.displayed_query
                    self.displayed_query = query
                    self.popup.empty_title.setText("No matches" if query else "Your history is empty")
                    if query:
                        hint = "Try another word or phrase."
                    elif not self.preferences.monitoring:
                        hint = "Resume recording from the tray or Settings."
                    else:
                        hint = "Copy text or an image to save it here."
                    self.popup.empty_hint.setText(hint)
                    self.popup.set_entries(page, preserve=preserve)
                    self.update_status()
                    self.history_available.emit()
        if self.next_read and not self.exiting:
            job, self.next_read = self.next_read, None
            self.queue_page(*job)

    def thumbnail(self, name):
        if name in self.pixmaps:
            self.pixmaps.move_to_end(name)
            return self.pixmaps[name]
        if name not in self.thumbnail_pending and len(self.thumbnail_pending) < 24 and not self.exiting:
            self.thumbnail_pending.add(name)
            self.workers.run("thumbnails", self.read_thumbnail, partial(self.thumbnail_ready, name), name)
        return None

    def read_thumbnail(self, name):
        data = self.history.thumbnail(name)
        return QImage.fromData(data, "PNG") if data else QImage()

    def thumbnail_ready(self, name, image, error):
        self.thumbnail_pending.discard(name)
        self.pixmaps[name] = QPixmap.fromImage(image) if not error and not image.isNull() else None
        if len(self.pixmaps) > 96:
            self.pixmaps.popitem(last=False)
        if self.popup.isVisible():
            self.popup.view.viewport().update()

    def pin(self, identity):
        if not self.exiting and not self.clearing:
            self.workers.run("write", self.history.pin, self.history_changed, identity, self.preferences.maximum)

    def delete(self, identity):
        if not self.exiting and not self.clearing:
            self.workers.run("write", self.history.delete, self.history_changed, identity)

    def history_changed(self, _, error):
        if error:
            self.report("Clipboard history could not be updated.", error)
        else:
            self.schedule_refresh(0)

    def clear(self, include_pinned, parent=None, *, reset=False):
        if not self.ready or self.clearing or self.exiting:
            return
        if include_pinned:
            prompt = ("Delete all clipboard history and restore the default settings?"
                      if reset else "Permanently delete all saved items, including pinned items?")
            if QMessageBox.question(parent or self.popup, f"Reset {APP_NAME}" if reset else "Clear all history",
                                    prompt, QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.Cancel,
                                    QMessageBox.StandardButton.Cancel) != QMessageBox.StandardButton.Yes:
                return
        self.clearing = True
        self.invalidate_capture()
        self.workers.run("write", self.history.clear, partial(self.cleared, reset, parent), include_pinned)

    def cleared(self, reset, parent, _, error):
        self.clearing = False
        self.last_sequence = windows.sequence()
        self.pixmaps.clear()
        self.history_changed(None, error)
        if reset and not error:
            if self.settings_dialog is parent:
                self.save_settings(Preferences(), parent.finished_saving, allow_fallback=True)
            else:
                self.save_settings(Preferences(), lambda _: None, allow_fallback=True)

    def invalidate_capture(self):
        self.epoch += 1
        self.pending_capture = None
        self.last_sequence = windows.sequence()

    def select(self, identity, copy_only):
        if (self.selection_active or self.clearing or self.exiting
                or self.query != self.displayed_query):
            return
        self.selection_active = True
        target = self.previous_target if self.preferences.auto_paste and not copy_only else None
        presentation = self.presentation
        self.workers.run("paste", self.restore_item, partial(self.item_restored, presentation, target),
                         identity, windows.sequence())

    def preview_text(self, identity, ticket):
        self.workers.run("search", self.history.full_text,
                         partial(self.popup.display_text, ticket), identity)

    def restore_item(self, identity, previous_sequence):
        item = self.history.read(identity)
        return windows.restore(self.popup.hwnd, item, previous_sequence)

    def item_restored(self, presentation, target, restored_sequence, error):
        if error:
            self.selection_active = False
            if isinstance(error, windows.ChangedClipboard):
                self.report("Clipboard changed. Select the item again to copy it.")
            else:
                self.report("The selected item could not be copied.", error)
            self.restored.emit(False)
            return
        active_popup = presentation == self.presentation and self.popup.isVisible()
        should_focus = active_popup and windows.foreground() == self.popup.hwnd
        if active_popup:
            self.popup.hide()
        if not self.exiting:
            self.image_cache_timer.start(45_000)
        if target and active_popup and windows.is_window(target[0]) and windows.process_id(target[0]) == target[1]:
            if should_focus and windows.foreground() != target[0]:
                windows.focus(target[0])
            self.paste_when_ready(target[0], restored_sequence, monotonic() + .22)
        else:
            self.finish_paste(copied_only=bool(target))

    def paste_when_ready(self, target, restored_sequence, deadline):
        if (self.exiting or windows.sequence() != restored_sequence or windows.foreground() != target):
            self.finish_paste(copied_only=True)
        elif windows.keys_busy():
            if monotonic() >= deadline:
                self.finish_paste(copied_only=True)
                return
            QTimer.singleShot(8, self, lambda: self.paste_when_ready(target, restored_sequence, deadline))
        else:
            self.finish_paste(copied_only=not windows.send_paste(target, restored_sequence))

    def finish_paste(self, *, copied_only):
        self.selection_active = False
        if copied_only:
            self.report("Copied to the clipboard. Press Ctrl+V to paste.")
        self.restored.emit(not copied_only)

    def show_settings(self):
        if self.exiting or self.settings_dialog:
            return
        if not self.popup.isVisible():
            self.open_popup()
        settings = replace(self.preferences, shortcut=self.hotkey.text or self.preferences.shortcut)
        dialog = SettingsDialog(self.popup, settings, self.root, self.save_settings, self.clear)
        self.settings_dialog = dialog
        dialog.finished.connect(lambda: self.close_settings(dialog))
        dialog.open()

    def close_settings(self, dialog):
        self.settings_dialog = None
        dialog.deleteLater()

    def toggle_monitoring(self):
        candidate = replace(self.preferences, monitoring=not self.preferences.monitoring)
        self.save_settings(candidate, lambda error: self.report(error) if error else None, keep_binding=True)

    def save_settings(self, candidate, finished, *, keep_binding=False, allow_fallback=False):
        if self.exiting or self.settings_busy or not self.ready:
            finished("Settings are currently unavailable. Try again shortly.")
            return
        if self.isolated and candidate.startup:
            finished("Startup is available when using the default storage folder.")
            return
        previous = self.preferences
        previous_binding = self.hotkey.text
        try:
            if allow_fallback:
                self.hotkey.set_with_fallback(candidate.shortcut)
            elif not keep_binding:
                self.hotkey.set(candidate.shortcut)
        except ValueError as error:
            finished(str(error))
            return
        self.settings_busy = True
        self.workers.run("write", self.persist_settings,
                         partial(self.settings_saved, previous, candidate, previous_binding, finished),
                         previous, candidate)

    def persist_settings(self, previous, candidate):
        if previous.startup != candidate.startup:
            set_startup(candidate.startup)
        try:
            candidate.save(self.root)
        except OSError:
            if previous.startup != candidate.startup:
                set_startup(previous.startup)
            raise

    def settings_saved(self, previous, candidate, previous_binding, finished, _, error):
        self.settings_busy = False
        if error:
            try:
                if previous_binding:
                    self.hotkey.set(previous_binding)
            except ValueError as hotkey_error:
                self.report(str(hotkey_error))
            LOGGER.warning("Settings save failed [%s]", type(error).__name__)
            if not hasattr(finished, "__self__") or self.settings_dialog is finished.__self__:
                finished("Windows settings or local preferences could not be saved.")
            return
        self.preferences = candidate
        if previous.monitoring != candidate.monitoring or previous.images != candidate.images:
            self.invalidate_capture()
        if previous.theme != candidate.theme:
            self.update_theme()
        if previous.maximum != candidate.maximum:
            self.workers.run("write", self.history.apply_limit, self.history_changed, candidate.maximum)
        self.update_status()
        self.schedule_refresh(0)
        # The dialog may have been closed while the save was in progress.
        if not hasattr(finished, "__self__") or self.settings_dialog is finished.__self__:
            finished(None)

    def system_theme_changed(self):
        if self.preferences.theme == "System":
            self.update_theme()

    def update_theme(self):
        self.popup.delegate.colors = apply_theme(self.app, self.preferences.theme)
        self.popup.view.viewport().update()

    def quit(self):
        if self.exiting:
            return
        self.exiting = True
        self.search_timer.stop()
        self.image_cache_timer.stop()
        if self.search_cancel:
            self.search_cancel.set()
        self.popup.hide()
        self.tray.hide()
        if self.listening:
            windows.remove_listener(self.hotkey.hwnd)
        self.hotkey.close()
        self.finish_quit()

    def finish_quit(self):
        if self.exiting and not self.capture_active and not self.images_active and not self.exit_waiting:
            self.exit_waiting = True
            self.workers.run("write", self.history.close_writer, self.quit_after_writes)

    def quit_after_writes(self, _, error):
        self.workers.close()
        self.app.quit()
