"""Entry point frontend PySide6 cho Rate UR PC.

Khởi tạo QApplication, dark theme, MainWindow, IPC client backend.
"""

from __future__ import annotations

import os
import sys
from pathlib import Path

from PySide6.QtCore import Qt, QTimer
from PySide6.QtGui import QColor, QFont, QPalette
from PySide6.QtWidgets import QApplication

# Bảo đảm chạy được khi gọi trực tiếp từ thư mục frontend/
THIS_DIR = Path(__file__).resolve().parent
PROJECT_ROOT = THIS_DIR.parent
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from frontend.ipc.client import BenchmarkClient  # noqa: E402
from frontend.services.info_cache import InfoCache  # noqa: E402
from frontend.ui.main_window import MainWindow  # noqa: E402


APP_QSS = """
QWidget {
    background-color: #121212;
    color: #e6e6e6;
    font-family: 'Segoe UI', 'Arial', sans-serif;
}
/* Chữ (QLabel) không tự vẽ nền riêng: để lộ nền của khung chứa. */
QLabel, QCheckBox, QRadioButton {
    background: transparent;
}
QFrame#sidebar {
    background-color: #181818;
    border-right: 1px solid #2b2b2b;
}
QLabel#appTitle { color: #ffffff; }
QLabel#appSubtitle { color: #888888; font-size: 9pt; }
QLabel#sidebarHint { color: #777777; font-size: 8pt; }
QListWidget#navList {
    background: transparent;
    border: none;
    outline: none;
}
QListWidget#navList::item {
    padding: 10px 8px;
    border-radius: 8px;
    color: #dddddd;
}
QListWidget#navList::item:selected {
    background-color: #2d3f5f;
    color: #ffffff;
}
QListWidget#navList::item:hover:!selected {
    background-color: #252525;
}
QFrame#card, QGroupBox {
    background-color: #1e1e1e;
    border: 1px solid #303030;
    border-radius: 10px;
}
QGroupBox {
    margin-top: 10px;
    padding-top: 14px;
    font-weight: bold;
}
QGroupBox::title {
    subcontrol-origin: margin;
    left: 12px;
    padding: 0 4px;
    color: #9ec1ff;
}
QPushButton {
    background-color: #2a2a2a;
    border: 1px solid #3a3a3a;
    border-radius: 6px;
    padding: 6px 12px;
    color: #f0f0f0;
}
QPushButton:hover { background-color: #353535; }
QPushButton:pressed { background-color: #222222; }
QPushButton:disabled { color: #777777; background-color: #222222; border-color: #2a2a2a; }
QPushButton#stopButton {
    background-color: #b71c1c;
    border-color: #d32f2f;
    color: white;
    font-weight: bold;
}
QPushButton#stopButton:hover { background-color: #d32f2f; }
QPushButton#stopButton:disabled { background-color: #4a2020; color: #aa8888; border-color: #5a2a2a; }
QLineEdit, QSpinBox, QComboBox, QTableWidget, QTextEdit {
    background-color: #181818;
    border: 1px solid #333333;
    border-radius: 4px;
    padding: 4px;
    selection-background-color: #3a5f8a;
}
QHeaderView::section {
    background-color: #252525;
    color: #dddddd;
    border: 1px solid #333333;
    padding: 4px;
}
QProgressBar {
    background-color: #202020;
    border: 1px solid #333333;
    border-radius: 4px;
    text-align: center;
    color: #f0f0f0;
}
QProgressBar::chunk {
    background-color: #3a7bd5;
    border-radius: 4px;
}
QScrollArea { background: transparent; }
QStatusBar {
    background: #181818;
    border-top: 1px solid #2b2b2b;
}
QCheckBox::indicator { width: 14px; height: 14px; }
QTableWidget { gridline-color: #333333; alternate-background-color: #202020; }
"""


def apply_dark_palette(app: QApplication) -> None:
    """Dark palette Fusion: plan từ palette chuẩn rồi override mọi role.

    Không dùng QPalette() rỗng vì các nhóm Inactive/Disabled/Accent có thể
    giữ lại màu đen mặc định, làm chữ trên nền tối biến mất.
    """
    app.setStyle("Fusion")
    palette = QPalette(QApplication.style().standardPalette())

    colors: dict[QPalette.ColorRole, str] = {
        QPalette.ColorRole.Window: "#121212",
        QPalette.ColorRole.WindowText: "#e6e6e6",
        QPalette.ColorRole.Base: "#181818",
        QPalette.ColorRole.AlternateBase: "#202020",
        QPalette.ColorRole.ToolTipBase: "#2b2b2b",
        QPalette.ColorRole.ToolTipText: "#ffffff",
        QPalette.ColorRole.Text: "#e6e6e6",
        QPalette.ColorRole.Button: "#2a2a2a",
        QPalette.ColorRole.ButtonText: "#e6e6e6",
        QPalette.ColorRole.BrightText: "#ff6b6b",
        QPalette.ColorRole.Highlight: "#3a7bd5",
        QPalette.ColorRole.HighlightedText: "#ffffff",
        QPalette.ColorRole.Link: "#8ab4f8",
        QPalette.ColorRole.LinkVisited: "#c58af9",
        QPalette.ColorRole.PlaceholderText: "#888888",
        QPalette.ColorRole.Accent: "#3a7bd5",
        QPalette.ColorRole.Light: "#3a3a3a",
        QPalette.ColorRole.Midlight: "#2f2f2f",
        QPalette.ColorRole.Mid: "#303030",
        QPalette.ColorRole.Dark: "#242424",
        QPalette.ColorRole.Shadow: "#1a1a1a",
    }

    for group in (
        QPalette.ColorGroup.Active,
        QPalette.ColorGroup.Inactive,
        QPalette.ColorGroup.Disabled,
    ):
        for role in QPalette.ColorRole:
            if role in (QPalette.ColorRole.NoRole, QPalette.ColorRole.NColorRoles):
                continue
            palette.setColor(group, role, QColor(colors.get(role, "#dddddd")))

    # Nhóm disabled/accent: vẫn sáng trên nền tối, không để role nào đen.
    for role, hex_color in {
        QPalette.ColorRole.Text: "#777777",
        QPalette.ColorRole.WindowText: "#777777",
        QPalette.ColorRole.ButtonText: "#777777",
        QPalette.ColorRole.HighlightedText: "#777777",
        QPalette.ColorRole.BrightText: "#aa6666",
        QPalette.ColorRole.Link: "#6b8299",
        QPalette.ColorRole.LinkVisited: "#7a6b99",
        QPalette.ColorRole.PlaceholderText: "#555555",
        QPalette.ColorRole.Accent: "#2f4a6b",
        QPalette.ColorRole.Highlight: "#2f3b4f",
    }.items():
        palette.setColor(QPalette.ColorGroup.Disabled, role, QColor(hex_color))

    app.setPalette(palette)


def main() -> int:
    # DPI tốt trên Windows
    os.environ.setdefault("QT_ENABLE_HIGHDPI_SCALING", "1")
    app = QApplication(sys.argv)
    app.setApplicationName("Rate UR PC")
    app.setOrganizationName("RateURPC")

    font = QFont("Segoe UI", 10)
    app.setFont(font)
    apply_dark_palette(app)
    app.setStyleSheet(APP_QSS)

    client = BenchmarkClient(project_root=PROJECT_ROOT)
    info_cache = InfoCache(client)
    window = MainWindow(client, info_cache)
    window.show()

    # Khởi động backend không chặn UI; lỗi sẽ hiển thị qua status/signal
    try:
        client.start()
    except Exception:
        pass

    # Đo thông tin cơ bản MỘT LẦN lúc mở app. Các lần sau là luân phiên 5s
    # hoặc khi user vào tab (do các page gọi refresh_all()).
    QTimer.singleShot(0, info_cache.refresh_all)

    exit_code = app.exec()
    info_cache.stop()
    try:
        client.stop_backend()
    except Exception:
        pass
    return int(exit_code)


if __name__ == "__main__":
    raise SystemExit(main())
