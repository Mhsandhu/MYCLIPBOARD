from PySide6.QtCore import Qt
from PySide6.QtGui import QKeySequence
from PySide6.QtWidgets import (
    QCheckBox, QComboBox, QDialog, QDialogButtonBox, QFormLayout, QHBoxLayout,
    QKeySequenceEdit, QLabel, QPushButton, QSpinBox, QVBoxLayout,
)

from myclipboard import APP_NAME
from myclipboard.settings.preferences import Preferences


class SettingsDialog(QDialog):
    def __init__(self, parent, preferences, storage, save, clear):
        super().__init__(parent)
        self.setWindowTitle(f"{APP_NAME} Settings")
        self.setMinimumWidth(440)
        self.save_preferences = save
        self.clear_history = clear
        layout = QVBoxLayout(self)
        layout.setContentsMargins(20, 18, 20, 16)
        layout.setSpacing(13)
        title = QLabel("Settings")
        title.setObjectName("title")
        layout.addWidget(title)

        form = QFormLayout()
        form.setVerticalSpacing(10)
        self.shortcut = QKeySequenceEdit(QKeySequence.fromString(preferences.shortcut))
        self.shortcut.setMaximumSequenceLength(1)
        self.shortcut.setClearButtonEnabled(True)
        form.addRow("Global shortcut", self.shortcut)
        self.maximum = QSpinBox()
        self.maximum.setRange(1, 50_000)
        self.maximum.setValue(preferences.maximum)
        self.maximum.setToolTip("Pinned items are kept in addition to this limit.")
        form.addRow("Maximum unpinned items", self.maximum)
        self.theme = QComboBox()
        self.theme.addItems(["Dark", "Light", "System"])
        self.theme.setCurrentText(preferences.theme)
        form.addRow("Theme", self.theme)
        layout.addLayout(form)

        self.monitoring = self.checkbox(layout, "Record clipboard history", preferences.monitoring)
        self.images = self.checkbox(layout, "Record images and screenshots", preferences.images)
        self.paste = self.checkbox(layout, "Paste into the previous app after restoring", preferences.auto_paste)
        self.startup = self.checkbox(layout, "Start with Windows", preferences.startup)
        self.images.setEnabled(preferences.monitoring)
        self.monitoring.toggled.connect(self.images.setEnabled)

        location = QLabel(f"Local storage\n{storage}")
        location.setObjectName("muted")
        location.setTextFormat(Qt.TextFormat.PlainText)
        location.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        location.setWordWrap(True)
        layout.addWidget(location)
        self.error = QLabel()
        self.error.setWordWrap(True)
        self.error.setObjectName("accent")
        self.error.hide()
        layout.addWidget(self.error)

        buttons = QHBoxLayout()
        clear = QPushButton("Clear all history…")
        clear.clicked.connect(lambda: self.clear_history(True, self))
        buttons.addWidget(clear)
        reset = QPushButton("Reset app data…")
        reset.clicked.connect(lambda: self.clear_history(True, self, reset=True))
        buttons.addWidget(reset)
        buttons.addStretch()
        self.actions = QDialogButtonBox(
            QDialogButtonBox.StandardButton.Save | QDialogButtonBox.StandardButton.Cancel
        )
        self.actions.button(QDialogButtonBox.StandardButton.Save).setObjectName("primary")
        self.actions.accepted.connect(self.submit)
        self.actions.rejected.connect(self.reject)
        buttons.addWidget(self.actions)
        layout.addLayout(buttons)

    @staticmethod
    def checkbox(layout, text, checked):
        control = QCheckBox(text)
        control.setChecked(checked)
        layout.addWidget(control)
        return control

    def submit(self):
        candidate = Preferences(
            self.shortcut.keySequence().toString(QKeySequence.SequenceFormat.PortableText),
            self.maximum.value(), self.theme.currentText(), self.monitoring.isChecked(),
            self.images.isChecked(), self.paste.isChecked(), self.startup.isChecked(),
        )
        self.actions.setEnabled(False)
        self.save_preferences(candidate, self.finished_saving)

    def finished_saving(self, error):
        if error:
            self.actions.setEnabled(True)
            self.error.setText(error)
            self.error.show()
        else:
            self.accept()
