"""Theme manager for Agent OS UI."""

from __future__ import annotations

from PySide6.QtGui import QColor, QPalette, QFont
from PySide6.QtWidgets import QApplication


# Color palette (dark theme)
COLORS = {
    "bg_primary": "#1e1e2e",
    "bg_secondary": "#2a2a3c",
    "bg_input": "#313145",
    "text_primary": "#e0e0f0",
    "text_secondary": "#9090b0",
    "accent": "#7c8cf8",
    "success": "#50c878",
    "error": "#ff6b6b",
    "warning": "#ffb347",
    "border": "#3a3a50",
    "radius": "8px",
}


def apply_dark_theme(app: QApplication) -> None:
    """Apply dark theme to the application."""
    palette = QPalette()

    bg = QColor(COLORS["bg_primary"])
    bg2 = QColor(COLORS["bg_secondary"])
    text = QColor(COLORS["text_primary"])
    accent = QColor(COLORS["accent"])
    border = QColor(COLORS["border"])

    palette.setColor(QPalette.Window, bg)
    palette.setColor(QPalette.WindowText, text)
    palette.setColor(QPalette.Base, bg2)
    palette.setColor(QPalette.AlternateBase, bg)
    palette.setColor(QPalette.ToolTipBase, bg2)
    palette.setColor(QPalette.ToolTipText, text)
    palette.setColor(QPalette.Text, text)
    palette.setColor(QPalette.Button, bg2)
    palette.setColor(QPalette.ButtonText, text)
    palette.setColor(QPalette.BrightText, QColor(COLORS["error"]))
    palette.setColor(QPalette.Link, accent)
    palette.setColor(QPalette.Highlight, accent)
    palette.setColor(QPalette.HighlightedText, QColor("#ffffff"))

    app.setPalette(palette)

    # Global stylesheet
    app.setStyleSheet(f"""
        QWidget {{
            background-color: {COLORS['bg_primary']};
            color: {COLORS['text_primary']};
            font-family: "Microsoft YaHei", "Noto Sans CJK SC", sans-serif;
            font-size: 13px;
        }}
        QWidget#Overlay {{
            background-color: rgba(30, 30, 46, 0.95);
            border-radius: 10px;
            border: 1px solid {COLORS['border']};
        }}
        QPushButton {{
            background-color: {COLORS['bg_secondary']};
            color: {COLORS['text_primary']};
            border: 1px solid {COLORS['border']};
            border-radius: 6px;
            padding: 6px 16px;
            min-height: 28px;
        }}
        QPushButton:hover {{
            background-color: {COLORS['bg_input']};
            border-color: {COLORS['accent']};
        }}
        QPushButton:pressed {{
            background-color: {COLORS['accent']};
        }}
        QPushButton#primary {{
            background-color: {COLORS['accent']};
            color: white;
            border: none;
        }}
        QPushButton#primary:hover {{
            background-color: #9098ff;
        }}
        QPushButton#danger {{
            background-color: {COLORS['error']};
            color: white;
            border: none;
        }}
        QLineEdit, QTextEdit, QPlainTextEdit {{
            background-color: {COLORS['bg_input']};
            color: {COLORS['text_primary']};
            border: 1px solid {COLORS['border']};
            border-radius: 6px;
            padding: 8px;
        }}
        QLineEdit:focus, QTextEdit:focus, QPlainTextEdit:focus {{
            border-color: {COLORS['accent']};
        }}
        QComboBox {{
            background-color: {COLORS['bg_input']};
            color: {COLORS['text_primary']};
            border: 1px solid {COLORS['border']};
            border-radius: 6px;
            padding: 6px;
        }}
        QTabWidget::pane {{
            border: 1px solid {COLORS['border']};
            border-radius: 6px;
        }}
        QTabBar::tab {{
            background-color: {COLORS['bg_secondary']};
            color: {COLORS['text_secondary']};
            padding: 8px 20px;
            border: 1px solid {COLORS['border']};
            border-bottom: none;
            border-top-left-radius: 6px;
            border-top-right-radius: 6px;
        }}
        QTabBar::tab:selected {{
            background-color: {COLORS['bg_primary']};
            color: {COLORS['accent']};
            border-bottom: 2px solid {COLORS['accent']};
        }}
        QScrollArea {{
            border: none;
            background: transparent;
        }}
        QLabel#title {{
            font-size: 16px;
            font-weight: bold;
            color: {COLORS['accent']};
        }}
        QLabel#step_success {{
            color: {COLORS['success']};
        }}
        QLabel#step_failed {{
            color: {COLORS['error']};
        }}
        QCheckBox {{
            color: {COLORS['text_primary']};
            spacing: 8px;
        }}
        QSlider::groove:horizontal {{
            background: {COLORS['bg_input']};
            height: 4px;
            border-radius: 2px;
        }}
        QSlider::handle:horizontal {{
            background: {COLORS['accent']};
            width: 16px;
            margin: -6px 0;
            border-radius: 8px;
        }}
    """)
