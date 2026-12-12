from PySide6.QtCore import QEvent, Qt, QTimer, Signal
from PySide6.QtGui import QCursor, QGuiApplication, QKeySequence, QShortcut
from PySide6.QtWidgets import (
    QAbstractItemView, QApplication, QFrame, QHBoxLayout, QLabel, QLineEdit, QListView, QMenu,
    QPushButton, QSizePolicy, QStackedWidget, QVBoxLayout, QWidget,
)

from myclipboard import APP_NAME
from myclipboard.clipboard import windows
from myclipboard.ui.history_view import ENTRY_ROLE, CardDelegate, HistoryModel

CLIPBOARD_SIZE = (492, 574)


class Popup(QWidget):
    hotkey = Signal(int)
    clipboard_changed = Signal()
    native_handle_changed = Signal(object)
    query_changed = Signal(str)
    preview_requested = Signal(int, int)
    item_requested = Signal(int, bool)
    pin_requested = Signal(int)
    delete_requested = Signal(int)
    clear_requested = Signal(bool)
    settings_requested = Signal()
    page_requested = Signal()
    painted = Signal()

    def __init__(self, icon, colors, thumbnail):
        super().__init__(None, Qt.WindowType.Tool | Qt.WindowType.FramelessWindowHint
                         | Qt.WindowType.WindowStaysOnTopHint)
        self.setWindowTitle(APP_NAME)
        self.setWindowIcon(icon)
        self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground)
        self.resize(*CLIPBOARD_SIZE)
        self.model = HistoryModel(self)
        self.view = QListView()
        self.view.setAccessibleName("Clipboard history")
        self.view.setModel(self.model)
        self.delegate = CardDelegate(self.view, self.model, colors, thumbnail)
        self.view.setItemDelegate(self.delegate)
        self.view.setMouseTracking(True)
        self.view.setLayoutMode(QListView.LayoutMode.Batched)
        self.view.setBatchSize(24)
        self.view.setVerticalScrollMode(QAbstractItemView.ScrollMode.ScrollPerPixel)
        self.view.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.view.setContextMenuPolicy(Qt.ContextMenuPolicy.CustomContextMenu)
        self.view.customContextMenuRequested.connect(self.context_menu)
        self.view.clicked.connect(self.select)
        self.view.verticalScrollBar().valueChanged.connect(self.request_more)

        self.search = QLineEdit()
        self.search.setObjectName("search")
        self.search.setPlaceholderText("Search clipboard history")
        self.search.setAccessibleName("Search clipboard history")
        self.search.setClearButtonEnabled(True)
        self.search.textChanged.connect(self.query_changed)
        self.search.installEventFilter(self)
        self.view.installEventFilter(self)

        surface = QFrame()
        surface.setObjectName("surface")
        layout = QVBoxLayout(surface)
        layout.setContentsMargins(16, 13, 16, 12)
        layout.setSpacing(9)
        header = QHBoxLayout()
        brand = QLabel()
        brand.setPixmap(icon.pixmap(25, 25))
        title = QLabel(APP_NAME)
        title.setObjectName("title")
        header.addWidget(brand)
        header.addWidget(title)
        header.addStretch()
        settings = QPushButton("Settings")
        settings.clicked.connect(self.settings_requested)
        header.addWidget(settings)
        close = QPushButton("×")
        close.setAccessibleName("Close popup")
        close.setToolTip("Close popup (Esc)")
        close.clicked.connect(self.hide)
        header.addWidget(close)
        layout.addLayout(header)

        layout.addWidget(self.search)
        self.ticket = 0
        self.pressed_expand = None
        self.viewport = self.view.viewport()
        self.viewport.installEventFilter(self)

        self.empty_title = QLabel("Loading history…")
        self.empty_title.setObjectName("accent")
        self.empty_title.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.empty_hint = QLabel()
        self.empty_hint.setObjectName("muted")
        self.empty_hint.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.empty_hint.setWordWrap(True)
        empty = QWidget()
        placeholder = QVBoxLayout(empty)
        placeholder.setContentsMargins(28, 0, 28, 0)
        placeholder.addStretch()
        placeholder.addWidget(self.empty_title)
        placeholder.addWidget(self.empty_hint)
        placeholder.addStretch()
        self.content = QStackedWidget()
        self.content.addWidget(empty)
        self.content.addWidget(self.view)
        layout.addWidget(self.content, 1)

        footer = QHBoxLayout()
        self.status = QLabel()
        self.status.setObjectName("muted")
        self.status.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Preferred)
        footer.addWidget(self.status, 1)
        clear = QPushButton("Clear history")
        menu = QMenu(clear)
        menu.addAction("Clear unpinned items", lambda: self.clear_requested.emit(False))
        menu.addAction("Clear all items…", lambda: self.clear_requested.emit(True))
        clear.setMenu(menu)
        footer.addWidget(clear)
        layout.addLayout(footer)

        frame = QVBoxLayout(self)
        frame.setContentsMargins(0, 0, 0, 0)
        frame.addWidget(surface)
        self.escape = QShortcut(QKeySequence(Qt.Key.Key_Escape), self)
        self.escape.activated.connect(self.back_or_hide)
        self.ensurePolished()
        self.hwnd = int(self.winId())
        QApplication.instance().applicationStateChanged.connect(self.application_state_changed)

    def event(self, event):
        if event.type() == QEvent.Type.WinIdChange and getattr(self, "hwnd", 0):
            QTimer.singleShot(0, self, self.update_native_handle)
        return super().event(event)

    def update_native_handle(self):
        hwnd = int(self.effectiveWinId() or 0)
        if hwnd and hwnd != self.hwnd:
            self.hwnd = hwnd
            self.native_handle_changed.emit(hwnd)

    def application_state_changed(self, state):
        if self.isVisible() and state != Qt.ApplicationState.ApplicationActive:
            QTimer.singleShot(0, self, self.dismiss_if_inactive)

    def dismiss_if_inactive(self):
        if (self.isVisible() and QApplication.applicationState() != Qt.ApplicationState.ApplicationActive
                and not QApplication.activeModalWidget() and not QApplication.activePopupWidget()):
            self.hide()

    def nativeEvent(self, event_type, pointer):
        if bytes(event_type) == b"windows_generic_MSG":
            message = windows.w.MSG.from_address(int(pointer))
            if message.message == windows.WM_HOTKEY:
                self.hotkey.emit(int(message.wParam))
                return True, 0
            if message.message == windows.WM_CLIPBOARDUPDATE:
                self.clipboard_changed.emit()
                return True, 0
        return super().nativeEvent(event_type, pointer)

    def paintEvent(self, event):
        super().paintEvent(event)
        self.painted.emit()

    def layout_card(self):
        # Keep the visible rows in Qt's first batch so relayout cannot clamp
        # the scrollbar to the first 24 items when reading older clips.
        bar = self.view.verticalScrollBar()
        position = bar.value()
        batch = self.view.batchSize()
        self.view.setBatchSize(max(batch, self.expanded_row + 16, position // 73 + 16))
        self.view.doItemsLayout()
        bar.setValue(position)
        self.view.setBatchSize(batch)

    def collapse(self):
        if self.delegate.expanded is None:
            return
        self.ticket += 1
        index = self.model.index(self.expanded_row)
        self.view.closePersistentEditor(index)
        self.delegate.body = None
        self.delegate.expanded = None
        self.layout_card()

    def expand(self, entry):
        if not entry or entry.kind != "text":
            return
        same = self.delegate.expanded == entry.id
        self.collapse()
        if same:
            return
        row = next((i for i, item in enumerate(self.model.entries) if item.id == entry.id), None)
        if row is None:
            return
        self.ticket += 1
        self.expanded_row = row
        self.delegate.expanded = entry.id
        self.delegate.extra = 38
        index = self.model.index(row)
        self.layout_card()
        self.view.openPersistentEditor(index)
        self.delegate.body.installEventFilter(self)
        self.view.scrollTo(index)
        self.preview_requested.emit(entry.id, self.ticket)

    def display_text(self, ticket, text, error):
        if ticket != self.ticket or self.delegate.body is None:
            return
        body = self.delegate.body
        body.setPlainText("Text unavailable" if error else text)
        # Grow just this row. Long clips scroll inside the card.
        limit = min(240, max(60, self.viewport.height() - 110))
        height = limit
        if error or len(text) <= 1500:
            bounds = body.fontMetrics().boundingRect(
                0, 0, max(1, body.width() - 20), limit,
                Qt.TextFlag.TextWordWrap | Qt.TextFlag.TextWrapAnywhere | Qt.TextFlag.TextExpandTabs,
                body.toPlainText())
            height = min(limit, bounds.height() + body.fontMetrics().height() + 8)
        self.delegate.extra = max(18, height - 17)
        self.layout_card()
        self.view.scrollTo(self.model.index(self.expanded_row))

    def back_or_hide(self):
        if self.delegate.expanded is None:
            self.hide()
        else:
            self.collapse()
            self.search.setFocus()

    def hideEvent(self, event):
        self.collapse()
        super().hideEvent(event)

    def present(self):
        screen = QGuiApplication.screenAt(QCursor.pos()) or QGuiApplication.primaryScreen()
        self.position_for(screen, CLIPBOARD_SIZE)
        self.search.setFocus(Qt.FocusReason.ShortcutFocusReason)
        if self.search.text():
            self.search.selectAll()
        self.show()
        if windows.foreground() != self.hwnd and not windows.focus(self.hwnd):
            self.activateWindow()

    def position_for(self, screen, size):
        available = screen.availableGeometry()
        width = min(size[0], available.width())
        height = min(size[1], available.height())
        if (self.width(), self.height()) != (width, height):
            self.resize(width, height)
        x = available.center().x() - width // 2
        y = available.center().y() - height // 2
        if (self.x(), self.y()) != (x, y):
            self.move(x, y)

    def closeEvent(self, event):
        event.ignore()
        self.hide()

    def eventFilter(self, watched, event):
        if event.type() in (
                QEvent.Type.MouseButtonPress, QEvent.Type.MouseButtonRelease,
                QEvent.Type.MouseButtonDblClick) and watched is self.viewport and event.button() == Qt.MouseButton.LeftButton:
            point = event.position().toPoint()
            index = self.view.indexAt(point)
            entry = index.data(ENTRY_ROLE)
            hit = (entry and entry.kind == "text"
                   and self.delegate.expand_rect(self.view.visualRect(index), index).contains(point))
            if event.type() == QEvent.Type.MouseButtonRelease:
                pressed, self.pressed_expand = self.pressed_expand, None
                if pressed is not None:
                    if hit and entry.id == pressed:
                        self.expand(entry)
                    return True
            else:
                self.pressed_expand = entry.id if hit else None
                if hit:
                    self.view.setCurrentIndex(index)
                    return True
        if event.type() == QEvent.Type.KeyPress:
            key = event.key()
            if watched is self.delegate.body and key == Qt.Key.Key_Escape:
                self.back_or_hide()
                return True
            if key == Qt.Key.Key_E and event.modifiers() == Qt.KeyboardModifier.ControlModifier:
                self.expand(self.view.currentIndex().data(ENTRY_ROLE))
                return True
            if watched is self.delegate.body:
                return False
            if key in (Qt.Key.Key_Return, Qt.Key.Key_Enter):
                copy_only = bool(event.modifiers() & Qt.KeyboardModifier.ControlModifier)
                self.select(self.view.currentIndex(), copy_only)
                return True
            if key in (Qt.Key.Key_Up, Qt.Key.Key_Down) and watched is self.search:
                row = self.view.currentIndex().row()
                if self.model.rowCount():
                    next_row = max(0, min(self.model.rowCount() - 1,
                                          row + (1 if key == Qt.Key.Key_Down else -1)))
                    self.view.setCurrentIndex(self.model.index(next_row))
                    self.view.scrollTo(self.view.currentIndex())
                    self.request_more()
                return True
        return super().eventFilter(watched, event)

    def request_more(self):
        bar = self.view.verticalScrollBar()
        if bar.value() > 0 and bar.maximum() - bar.value() < 240:
            self.page_requested.emit()

    def select(self, index, copy_only=False):
        entry = index.data(ENTRY_ROLE)
        if entry:
            self.item_requested.emit(entry.id, copy_only)

    def context_menu(self, point):
        index = self.view.indexAt(point)
        entry = index.data(ENTRY_ROLE)
        if not entry:
            return
        self.view.setCurrentIndex(index)
        menu = QMenu(self)
        if entry.kind == "text":
            label = "Collapse" if self.delegate.expanded == entry.id else "Expand text"
            menu.addAction(label + "    Ctrl+E", lambda: self.expand(entry))
        menu.addAction("Paste into previous app", lambda: self.item_requested.emit(entry.id, False))
        menu.addAction("Copy to clipboard", lambda: self.item_requested.emit(entry.id, True))
        menu.addSeparator()
        label = "Unpin item" if entry.pinned else "Pin item"
        menu.addAction(label, lambda: self.pin_requested.emit(entry.id))
        menu.addAction("Delete item", lambda: self.delete_requested.emit(entry.id))
        menu.exec(self.view.viewport().mapToGlobal(point))

    def set_entries(self, entries, *, preserve=False):
        current = self.view.currentIndex().data(ENTRY_ROLE) if preserve else None
        scroll = self.view.verticalScrollBar().value() if preserve else 0
        if self.delegate.expanded is not None and entries != self.model.entries:
            self.collapse()
        changed = self.model.replace(entries)
        if entries:
            self.content.setCurrentWidget(self.view)
            if changed:
                selected = next((i for i, item in enumerate(entries) if current and item.id == current.id), 0)
                self.view.setCurrentIndex(self.model.index(selected))
                self.view.verticalScrollBar().setValue(scroll)
        else:
            self.content.setCurrentIndex(0)

    def message(self, text):
        self.status.setText(text)
        self.status.setToolTip(text)
