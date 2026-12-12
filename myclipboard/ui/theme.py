from dataclasses import dataclass

from PySide6.QtCore import Qt
from PySide6.QtGui import QColor, QPalette


@dataclass(frozen=True)
class Colors:
    background: str
    panel: str
    outline: str
    foreground: str
    secondary: str
    accent: str
    hover: str
    selection: str


DARK = Colors("#171b24", "#1e2430", "#333c4d", "#f0f4f9", "#a8b4c8",
              "#80ebca", "#272f3f", "#263c3a")
LIGHT = Colors("#f6f8fc", "#ffffff", "#c9d3e0", "#182438", "#4b5d74",
               "#08795d", "#edf2f9", "#dcefe8")


def apply_theme(application, preference):
    dark = preference == "Dark" or (
        preference == "System" and application.styleHints().colorScheme() == Qt.ColorScheme.Dark
    )
    colors = DARK if dark else LIGHT
    palette = QPalette()
    for role, color in {
        QPalette.ColorRole.Window: colors.background,
        QPalette.ColorRole.WindowText: colors.foreground,
        QPalette.ColorRole.Base: colors.panel,
        QPalette.ColorRole.Text: colors.foreground,
        QPalette.ColorRole.Button: colors.panel,
        QPalette.ColorRole.ButtonText: colors.foreground,
        QPalette.ColorRole.Highlight: colors.selection,
        QPalette.ColorRole.HighlightedText: colors.foreground,
        QPalette.ColorRole.PlaceholderText: colors.secondary,
    }.items():
        palette.setColor(role, QColor(color))
    application.setPalette(palette)
    application.setStyleSheet(f"""
        QWidget {{ color: {colors.foreground}; }}
        QFrame#surface {{ background: {colors.background}; border: 1px solid {colors.outline};
                           border-radius: 16px; }}
        QDialog, QMenu {{ background: {colors.background}; }}
        QLabel#title {{ font-size: 19px; font-weight: 700; }}
        QLabel#muted {{ color: {colors.secondary}; }}
        QLabel#accent {{ color: {colors.accent}; font-weight: 650; }}
        QLineEdit, QSpinBox, QComboBox, QKeySequenceEdit {{
            background: {colors.panel}; border: 1px solid {colors.outline};
            border-radius: 8px; padding: 7px 9px; selection-background-color: {colors.selection};
        }}
        QLineEdit#search {{ font-size: 14px; min-height: 25px; }}
        QLineEdit:focus, QSpinBox:focus, QComboBox:focus, QPushButton:focus {{
            border: 1px solid {colors.accent};
        }}
        QPushButton, QToolButton {{
            background: transparent; border: 1px solid transparent; border-radius: 7px;
            padding: 6px 10px;
        }}
        QPushButton:hover, QToolButton:hover, QMenu::item:selected {{ background: {colors.hover}; }}
        QPlainTextEdit {{
            background: transparent; border: 0; font-size: 14px;
            selection-background-color: {colors.accent}; selection-color: {colors.background};
        }}
        QPushButton#primary {{ background: {colors.selection}; border-color: {colors.outline}; }}
        QPushButton:disabled {{ color: {colors.secondary}; }}
        QListView {{ background: transparent; border: 0; outline: 0; }}
        QScrollBar:vertical {{ background: transparent; width: 9px; margin: 1px; }}
        QScrollBar::handle:vertical {{ background: {colors.outline}; min-height: 28px; border-radius: 3px; }}
        QScrollBar::add-line:vertical, QScrollBar::sub-line:vertical {{ height: 0; }}
        QScrollBar::add-page:vertical, QScrollBar::sub-page:vertical {{ background: transparent; }}
    """)
    return colors
