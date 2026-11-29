"""Cửa sổ chính: sidebar + stack trang + trạng thái backend."""

from __future__ import annotations

from PySide6.QtCore import Qt, Signal
from PySide6.QtGui import QFont
from PySide6.QtWidgets import (
    QFrame,
    QHBoxLayout,
    QLabel,
    QListWidget,
    QListWidgetItem,
    QMainWindow,
    QStackedWidget,
    QStatusBar,
    QVBoxLayout,
    QWidget,
)

from frontend.ipc.client import BenchmarkClient
from frontend.services.info_cache import InfoCache
from frontend.ui.about_page import AboutPage
from frontend.ui.compare_page import ComparePage
from frontend.ui.dashboard_page import DashboardPage
from frontend.ui.results_page import ResultsPage
from frontend.ui.run_benchmark_page import RunBenchmarkPage
from frontend.ui.settings_page import SettingsPage


class MainWindow(QMainWindow):
    """MainWindow với sidebar điều hướng và các trang chức năng."""

    navigate_to = Signal(str)

    def __init__(
        self,
        client: BenchmarkClient,
        cache: InfoCache | None = None,
        parent: QWidget | None = None,
    ):
        super().__init__(parent)
        self.client = client
        self.info_cache = cache or InfoCache(client)
        self.setWindowTitle("Rate UR PC - Đánh giá hiệu năng máy tính")
        self.resize(1280, 760)
        self.setMinimumSize(1080, 680)

        root = QWidget()
        self.setCentralWidget(root)
        layout = QHBoxLayout(root)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(0)

        self.sidebar = self._build_sidebar()
        layout.addWidget(self.sidebar)

        self.stack = QStackedWidget()
        self.stack.setObjectName("contentStack")
        layout.addWidget(self.stack, 1)

        self.pages: dict[str, QWidget] = {}
        self._build_pages()
        self._connect_signals()

        self.status = QStatusBar()
        self.setStatusBar(self.status)
        self.lbl_connection = QLabel("Backend: chưa kết nối")
        self.lbl_connection.setObjectName("statusConnection")
        self.status.addPermanentWidget(self.lbl_connection)

        self.nav_list.setCurrentRow(0)

    def _build_sidebar(self) -> QFrame:
        frame = QFrame()
        frame.setObjectName("sidebar")
        frame.setFixedWidth(230)
        v = QVBoxLayout(frame)
        v.setContentsMargins(12, 16, 12, 12)
        v.setSpacing(10)

        title = QLabel("RATE UR PC")
        title.setObjectName("appTitle")
        font = QFont()
        font.setPointSize(16)
        font.setBold(True)
        title.setFont(font)
        v.addWidget(title)

        subtitle = QLabel("Đánh giá hiệu năng toàn diện")
        subtitle.setObjectName("appSubtitle")
        subtitle.setWordWrap(True)
        v.addWidget(subtitle)

        self.nav_list = QListWidget()
        self.nav_list.setObjectName("navList")
        self.nav_list.setSpacing(4)
        for key, icon, label in [
            ("dashboard", "🏠", "Dashboard"),
            ("run", "▶", "Chạy benchmark"),
            ("results", "📊", "Kết quả"),
            ("compare", "⚖", "So sánh"),
            ("settings", "⚙", "Cài đặt"),
            ("about", "ℹ", "Giới thiệu"),
        ]:
            item = QListWidgetItem(f"{icon}  {label}")
            item.setData(Qt.ItemDataRole.UserRole, key)
            item.setSizeHint(item.sizeHint().expandedTo(item.sizeHint().__class__(0, 38)))
            self.nav_list.addItem(item)
        self.nav_list.currentRowChanged.connect(self._on_nav_changed)
        v.addWidget(self.nav_list, 1)

        hint = QLabel(
            "Phím tắt dừng khẩn cấp (toàn ứng dụng):\nCtrl+Shift+Esc / Ctrl+Shift+X"
        )
        hint.setObjectName("sidebarHint")
        hint.setWordWrap(True)
        v.addWidget(hint)
        return frame

    def _build_pages(self) -> None:
        self.dashboard_page = DashboardPage(self.client, self.info_cache, self)
        self.run_page = RunBenchmarkPage(self.client, self.info_cache, self)
        self.results_page = ResultsPage(self.client, self)
        self.compare_page = ComparePage(self.client, self)
        self.settings_page = SettingsPage(self.client, self.info_cache, self)
        self.about_page = AboutPage(self)

        for key, page in [
            ("dashboard", self.dashboard_page),
            ("run", self.run_page),
            ("results", self.results_page),
            ("compare", self.compare_page),
            ("settings", self.settings_page),
            ("about", self.about_page),
        ]:
            self.pages[key] = page
            self.stack.addWidget(page)

    def _connect_signals(self) -> None:
        self.client.connection_changed.connect(self._on_connection_changed)
        self.client.backend_error.connect(self._on_backend_error)
        self.dashboard_page.request_navigate.connect(self.navigate)
        self.run_page.benchmark_finished.connect(self._on_benchmark_finished)
        self.settings_page.crash_acknowledged.connect(
            self.run_page.refresh_preflight_silent
        )
        self.navigate_to.connect(self.navigate)

    def _on_nav_changed(self, row: int) -> None:
        item = self.nav_list.item(row)
        if not item:
            return
        key = item.data(Qt.ItemDataRole.UserRole)
        page = self.pages.get(key)
        if page is not None:
            self.stack.setCurrentWidget(page)
            if hasattr(page, "on_activated"):
                try:
                    page.on_activated()
                except Exception as exc:  # noqa: BLE001
                    self.status.showMessage(f"Lỗi tải trang: {exc}", 5000)

    def navigate(self, key: str) -> None:
        for i in range(self.nav_list.count()):
            item = self.nav_list.item(i)
            if item and item.data(Qt.ItemDataRole.UserRole) == key:
                self.nav_list.setCurrentRow(i)
                return

    def _on_connection_changed(self, connected: bool) -> None:
        text = "Backend: đã kết nối" if connected else "Backend: mất kết nối"
        self.lbl_connection.setText(text)
        color = "#2ecc71" if connected else "#e74c3c"
        self.lbl_connection.setStyleSheet(f"color: {color}; padding: 0 8px;")

    def _on_backend_error(self, message: str) -> None:
        # Hiện lỗi ngắn gọn trên status bar, không popup làm phiền
        self.status.showMessage(message[:180], 8000)

    def _on_benchmark_finished(self, _run_id: str) -> None:
        self.results_page.refresh_results()
        self.navigate("results")

    def closeEvent(self, event) -> None:  # noqa: N802 - Qt API
        # Chỉ gửi lệnh stop RPC ở đây; việc terminate process được main.py
        # thực hiện DUY NHẤT sau app.exec() để tránh stop_backend() trùng.
        try:
            self.run_page.prepare_shutdown()
        except Exception:
            pass
        self.info_cache.stop()
        super().closeEvent(event)
