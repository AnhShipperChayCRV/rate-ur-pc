"""Trang Dashboard: thông tin hệ thống, điểm gần nhất, lối tắt."""

from __future__ import annotations

from PySide6.QtCore import Qt, QTimer, Signal
from PySide6.QtGui import QFont
from PySide6.QtWidgets import (
    QFrame,
    QGridLayout,
    QHBoxLayout,
    QLabel,
    QPushButton,
    QScrollArea,
    QVBoxLayout,
    QWidget,
)

from frontend.ipc.client import BenchmarkClient
from frontend.services.info_cache import InfoCache

LOADING_TEXT = "Đang lấy thông tin hệ thống"
LOADING_DOTS = ("", ".", "..", "...")


def _score_color(score: float) -> str:
    if score < 4:
        return "#e74c3c"
    if score <= 7:
        return "#f1c40f"
    return "#2ecc71"


class InfoCard(QFrame):
    """Card hiển thị một nhóm thông tin."""

    def __init__(self, title: str, parent: QWidget | None = None):
        super().__init__(parent)
        self.setObjectName("card")
        self.setFrameShape(QFrame.Shape.StyledPanel)
        v = QVBoxLayout(self)
        v.setContentsMargins(14, 12, 14, 12)
        self.title = QLabel(title)
        font = QFont()
        font.setBold(True)
        font.setPointSize(10)
        self.title.setFont(font)
        self.title.setStyleSheet("color: #8ab4f8;")
        v.addWidget(self.title)
        self.body = QLabel("-")
        self.body.setWordWrap(True)
        self.body.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        self.body.setStyleSheet("color: #dddddd;")
        v.addWidget(self.body)

    def set_text(self, text: str) -> None:
        self.body.setText(text or "-")


class DashboardPage(QWidget):
    """Dashboard tổng quan."""

    request_navigate = Signal(str)

    def __init__(
        self,
        client: BenchmarkClient,
        cache: InfoCache | None = None,
        parent: QWidget | None = None,
    ):
        super().__init__(parent)
        self.client = client
        self.cache = cache or InfoCache(client)
        self._build_ui()

        # Animation 0→1→2→3 dấu chấm cho dòng "Đang lấy thông tin hệ thống".
        self._loading_step = 0
        self._loading_timer = QTimer(self)
        self._loading_timer.setInterval(400)
        self._loading_timer.timeout.connect(self._advance_loading_animation)

        self.cache.snapshot_changed.connect(self._render_cards)

    def _build_ui(self) -> None:
        outer = QVBoxLayout(self)
        outer.setContentsMargins(0, 0, 0, 0)
        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setFrameShape(QFrame.Shape.NoFrame)
        outer.addWidget(scroll)
        content = QWidget()
        scroll.setWidget(content)
        root = QVBoxLayout(content)
        root.setContentsMargins(24, 24, 24, 24)
        root.setSpacing(16)

        title = QLabel("Dashboard")
        f = QFont()
        f.setPointSize(22)
        f.setBold(True)
        title.setFont(f)
        root.addWidget(title)
        subtitle = QLabel("Tổng quan hệ thống và điểm benchmark gần nhất.")
        subtitle.setStyleSheet("color: #aaaaaa;")
        root.addWidget(subtitle)

        # Điểm gần nhất
        self.score_card = QFrame()
        self.score_card.setObjectName("card")
        sc = QHBoxLayout(self.score_card)
        sc.setContentsMargins(18, 16, 18, 16)
        left = QVBoxLayout()
        lbl = QLabel("Điểm tổng gần nhất")
        lbl.setStyleSheet("color: #bbbbbb;")
        left.addWidget(lbl)
        self.overall_label = QLabel("--")
        of = QFont()
        of.setPointSize(42)
        of.setBold(True)
        self.overall_label.setFont(of)
        left.addWidget(self.overall_label)
        self.overall_meta = QLabel("Chưa có dữ liệu")
        self.overall_meta.setStyleSheet("color: #aaaaaa;")
        left.addWidget(self.overall_meta)
        sc.addLayout(left, 1)

        btns = QVBoxLayout()
        btns.setSpacing(8)
        self.btn_run = QPushButton("Chạy benchmark")
        self.btn_run.clicked.connect(lambda: self.request_navigate.emit("run"))
        self.btn_results = QPushButton("Xem kết quả")
        self.btn_results.clicked.connect(lambda: self.request_navigate.emit("results"))
        self.btn_refresh = QPushButton("Làm mới")
        self.btn_refresh.clicked.connect(self.refresh)
        for b in (self.btn_run, self.btn_results, self.btn_refresh):
            b.setMinimumHeight(34)
            btns.addWidget(b)
        btns.addStretch(1)
        sc.addLayout(btns)
        root.addWidget(self.score_card)

        # Cards hệ thống
        grid = QGridLayout()
        grid.setSpacing(12)
        self.card_os = InfoCard("Hệ điều hành")
        self.card_cpu = InfoCard("CPU")
        self.card_ram = InfoCard("RAM")
        self.card_gpu = InfoCard("GPU")
        self.card_storage = InfoCard("Lưu trữ")
        self.card_display = InfoCard("Màn hình / BIOS")
        self.card_state = InfoCard("Nguồn / trạng thái")
        cards = [
            self.card_os,
            self.card_cpu,
            self.card_ram,
            self.card_gpu,
            self.card_storage,
            self.card_display,
            self.card_state,
        ]
        for i, card in enumerate(cards):
            grid.addWidget(card, i // 3, i % 3)
        root.addLayout(grid)
        root.addStretch(1)

    def on_activated(self) -> None:
        # Hiện ngay giá trị đã cache, rồi đo lại TOÀN BỘ khi vào tab.
        self._render_cards(self.cache.snapshot())
        self.cache.refresh_all()
        self._clear_score("Đang tải...")
        self._load_last_result()

    def refresh(self) -> None:
        self.on_activated()

    def _clear_cards(self, message: str) -> None:
        for card in (
            self.card_os,
            self.card_cpu,
            self.card_ram,
            self.card_gpu,
            self.card_storage,
            self.card_display,
            self.card_state,
        ):
            card.set_text(message)

    def _start_loading_animation(self) -> None:
        self._loading_step = 0
        self._render_loading_text()
        if not self._loading_timer.isActive():
            self._loading_timer.start()

    def _advance_loading_animation(self) -> None:
        self._loading_step = (self._loading_step + 1) % len(LOADING_DOTS)
        self._render_loading_text()

    def _render_loading_text(self) -> None:
        self._clear_cards(LOADING_TEXT + LOADING_DOTS[self._loading_step])

    def _stop_loading_animation(self) -> None:
        self._loading_timer.stop()

    def _clear_score(self, message: str) -> None:
        self.overall_label.setText("--")
        self.overall_label.setStyleSheet("color: #dddddd;")
        self.overall_meta.setText(message)

    @staticmethod
    def _fmt(value: object, default: str = "-") -> str:
        return default if value is None or value == "" else str(value)

    def _render_cards(self, info: dict) -> None:
        """Vẽ từ snapshot cache; không xóa số cũ khi một trường vẫn chưa có."""
        if not info:
            self._start_loading_animation()
            return
        self._stop_loading_animation()
        f = self._fmt
        self.card_os.set_text(f(info.get("os")))
        self.card_cpu.set_text(
            f"{f(info.get('cpu'))}\nNhân: {f(info.get('cpu_cores'))} | Luồng: {f(info.get('cpu_threads'))}"
        )
        self.card_ram.set_text(
            f"Dung lượng: {f(info.get('ram_total_gb'))} GB\nTốc độ: {f(info.get('ram_speed_mhz'))} MHz"
        )
        self.card_gpu.set_text(
            f"{f(info.get('gpu'))}\nVRAM: {f(info.get('gpu_vram_mb'))} MB"
        )
        self.card_storage.set_text(f(info.get("storage")))
        self.card_display.set_text(
            f"BIOS: {f(info.get('bios'))}\n"
            f"Độ phân giải: {f(info.get('resolution'))}\n"
            f"Tần số quét: {f(info.get('refresh_rate_hz'))} Hz\n"
            f"HDR: {f(info.get('hdr'))}"
        )
        self.card_state.set_text(
            f"Nguồn AC: {f(info.get('on_ac'))}\n"
            f"Pin: {f(info.get('battery_percent'))}%\n"
            f"Quyền admin: {f(info.get('is_admin'))}\n"
            f"Safe mode: {f(info.get('safe_mode'))}\n"
            f"Ứng dụng đang chạy: {f(info.get('running_user_apps'))}\n"
            f"{f(info.get('windows_update_status'))}"
        )

    def _load_last_result(self) -> None:
        try:
            self.client.call_async(
                "get_results", callback=self._on_last_result, timeout_ms=10000
            )
        except Exception:  # noqa: BLE001
            self._clear_score("Chưa lấy được kết quả")

    def _on_last_result(self, result: dict | None, error: dict | None) -> None:
        if error or not isinstance(result, dict) or not result:
            self._clear_score("Chưa có lần benchmark nào")
            return
        scores = result.get("scores", {}) if isinstance(result.get("scores"), dict) else {}
        try:
            val = float(scores.get("overall"))
        except (TypeError, ValueError):
            # Không ép điểm malformed thành 0.0.
            self._clear_score("Kết quả chưa có điểm tổng hợp lệ")
            return
        self.overall_label.setText(f"{val:.1f}/10")
        self.overall_label.setStyleSheet(f"color: {_score_color(val)};")
        ts = self._fmt(result.get("timestamp"))
        mode = self._fmt(result.get("mode"))
        run_id = self._fmt(result.get("run_id"))
        self.overall_meta.setText(f"Run: {run_id} | Chế độ: {mode}\nThời gian: {ts}")
