from datetime import datetime

from PySide6.QtCore import QAbstractListModel, QModelIndex, QRect, QSize, Qt
from PySide6.QtGui import QColor, QFont, QFontMetrics, QPainter, QPen
from PySide6.QtWidgets import QPlainTextEdit, QStyle, QStyledItemDelegate

ENTRY_ROLE = Qt.ItemDataRole.UserRole + 1


class HistoryModel(QAbstractListModel):
    def __init__(self, parent=None):
        super().__init__(parent)
        self.entries = []

    def rowCount(self, parent=QModelIndex()):
        return 0 if parent.isValid() else len(self.entries)

    def data(self, index, role=Qt.ItemDataRole.DisplayRole):
        if not index.isValid() or not 0 <= index.row() < len(self.entries):
            return None
        entry = self.entries[index.row()]
        if role == ENTRY_ROLE:
            return entry
        if role in (Qt.ItemDataRole.DisplayRole, Qt.ItemDataRole.AccessibleTextRole):
            return entry.preview
        return None

    def replace(self, entries):
        if entries == self.entries:
            return False
        self.beginResetModel()
        self.entries = entries
        self.endResetModel()
        return True

    def append(self, entries):
        if entries:
            start = len(self.entries)
            self.beginInsertRows(QModelIndex(), start, start + len(entries) - 1)
            self.entries.extend(entries)
            self.endInsertRows()

    def section(self, row):
        entry = self.entries[row]
        if row == 0 or self.entries[row - 1].pinned != entry.pinned:
            return "Pinned" if entry.pinned else "Recent"
        return ""


class CardDelegate(QStyledItemDelegate):
    def __init__(self, view, model, colors, thumbnail):
        super().__init__(view)
        self.model = model
        self.colors = colors
        self.thumbnail = thumbnail
        self.expanded = None
        self.extra = 0
        self.body = None

    def sizeHint(self, option, index):
        entry = index.data(ENTRY_ROLE)
        if entry is None:
            return QSize(0, 73)
        extra = self.extra if entry.id == self.expanded else 0
        return QSize(0, extra + (102 if entry.image else 73) + (25 if self.model.section(index.row()) else 0))

    def expand_rect(self, row, index):
        top = row.top() + (20 if self.model.section(index.row()) else 0)
        return QRect(row.right() - 46, top + 2, 40, 38)

    def createEditor(self, parent, option, index):
        self.body = QPlainTextEdit(parent)
        self.body.setAccessibleName("Full clipboard text")
        self.body.setReadOnly(True)
        self.body.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.body.setUndoRedoEnabled(False)
        self.body.setPlaceholderText("Loading text…")
        self.body.document().setDocumentMargin(0)
        return self.body

    def setEditorData(self, editor, index):
        # Full text arrives from the database worker, never from the short preview.
        pass

    def updateEditorGeometry(self, editor, option, index):
        top = 42 + (20 if self.model.section(index.row()) else 0)
        editor.setGeometry(option.rect.adjusted(13, top, -12, -14))

    def paint(self, painter, option, index):
        entry = index.data(ENTRY_ROLE)
        if entry is None:
            return
        painter.save()
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        painter.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform)
        colors = self.colors
        rect = option.rect.adjusted(1, 0, -2, -5)
        section = self.model.section(index.row())
        if section:
            heading = QFont(option.font)
            heading.setPointSizeF(9)
            heading.setWeight(QFont.Weight.DemiBold)
            painter.setFont(heading)
            painter.setPen(QColor(colors.accent))
            painter.drawText(rect.adjusted(8, 0, 0, 0), Qt.AlignmentFlag.AlignTop, section)
            rect.adjust(0, 20, 0, 0)
        selected = bool(option.state & QStyle.StateFlag.State_Selected)
        hovered = bool(option.state & QStyle.StateFlag.State_MouseOver)
        painter.setPen(QPen(QColor(colors.accent if selected else colors.outline)))
        surface = colors.selection if selected else colors.hover if hovered else colors.panel
        painter.setBrush(QColor(surface))
        painter.drawRoundedRect(rect, 10, 10)
        text = rect.adjusted(13, 9, -13, -7)
        if entry.image:
            thumb_rect = QRect(text.x(), text.y(), 108, max(1, text.height()))
            painter.setPen(Qt.PenStyle.NoPen)
            painter.setBrush(QColor(colors.background))
            painter.drawRoundedRect(thumb_rect, 6, 6)
            pixmap = self.thumbnail(entry.image)
            if pixmap is not None and not pixmap.isNull():
                size = pixmap.size().scaled(thumb_rect.size(), Qt.AspectRatioMode.KeepAspectRatio)
                target = QRect(thumb_rect.center().x() - size.width() // 2,
                               thumb_rect.center().y() - size.height() // 2, size.width(), size.height())
                painter.drawPixmap(target, pixmap)
            else:
                painter.setPen(QColor(colors.secondary))
                painter.drawText(thumb_rect, Qt.AlignmentFlag.AlignCenter, "Image")
            text.adjust(121, 5, 0, 0)

        title = QFont(option.font)
        title.setPointSizeF(10.5)
        title.setWeight(QFont.Weight.Medium)
        painter.setFont(title)
        painter.setPen(QColor(colors.foreground))
        metrics = QFontMetrics(title)
        expanded = entry.id == self.expanded
        if entry.kind == "text":
            text.adjust(0, 0, -36, 0)
        preview = " ".join(entry.preview.split())
        if expanded:
            text.setHeight(21)
        else:
            painter.drawText(text, Qt.AlignmentFlag.AlignTop, metrics.elidedText(
                preview or "Whitespace", Qt.TextElideMode.ElideRight, max(1, text.width())
            ))
        meta = QFont(option.font)
        meta.setPointSizeF(8.5)
        painter.setFont(meta)
        painter.setPen(QColor(colors.secondary))
        timestamp = datetime.fromtimestamp(entry.timestamp / 1_000_000_000)
        date = timestamp.strftime("%H:%M") if timestamp.date() == datetime.now().date() else timestamp.strftime("%b %d, %H:%M")
        painter.drawText(text, Qt.AlignmentFlag.AlignBottom, f"{entry.kind.title()}  ·  {date}")
        if entry.kind == "text":
            center = self.expand_rect(option.rect, index).center()
            painter.translate(center)
            if expanded:
                painter.rotate(180)
            painter.setPen(QPen(QColor(colors.accent if selected or hovered else colors.secondary),
                                1.8, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap))
            painter.drawLine(-5, -2, 0, 3)
            painter.drawLine(0, 3, 5, -2)
        painter.restore()
