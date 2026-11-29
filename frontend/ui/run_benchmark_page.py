"""Trang chạy benchmark: preflight, chọn test, tiến độ, dừng khẩn cấp."""

from __future__ import annotations

from typing import Any

from PySide6.QtCore import Qt, QTimer, Signal
from PySide6.QtGui import QFont, QKeySequence, QShortcut
from PySide6.QtWidgets import (
    QCheckBox,
    QFrame,
    QGridLayout,
    QGroupBox,
    QHBoxLayout,
    QLabel,
    QMessageBox,
    QProgressBar,
    QPushButton,
    QScrollArea,
    QVBoxLayout,
    QWidget,
)

from frontend.ipc.client import BenchmarkClient
from frontend.services.info_cache import InfoCache


TESTS = ["CPU", "RAM", "GPU", "Storage", "Thermal", "System"]
TERMINAL_STATUSES = {"done", "error", "stopped"}
TERMINAL_STATES = {"done", "error", "stopped"}


class RunBenchmarkPage(QWidget):
    """Trang điều khiển chạy benchmark."""

    benchmark_finished = Signal(str)

    def __init__(
        self,
        client: BenchmarkClient,
        cache: InfoCache | None = None,
        parent: QWidget | None = None,
    ):
        super().__init__(parent)
        self.client = client
        self.cache = cache or InfoCache(client)
        self._current_run_id: str | None = None
        self._running = False
        self._starting = False
        self._stop_requested = False
        self._status_poll_inflight = False
        self._ack_ready = False
        self._preflight_ready = False
        self._preflight_inflight = False
        self._preflight_error: str | None = None

        self._poll_timer = QTimer(self)
        self._poll_timer.setInterval(1000)
        self._poll_timer.timeout.connect(self._poll_status)

        self._build_ui()
        self._bind_shortcuts()
        self.client.notification_received.connect(self._on_notification)
        self.cache.snapshot_changed.connect(self._render_preflight_from_cache)
        self._render_preflight_from_cache(self.cache.snapshot())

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
        root.setSpacing(14)

        title = QLabel("Chạy benchmark")
        f = QFont()
        f.setPointSize(22)
        f.setBold(True)
        title.setFont(f)
        root.addWidget(title)

        # Preflight
        pre_box = QGroupBox("Kiểm tra trước khi chạy (Pre-flight)")
        pv = QVBoxLayout(pre_box)
        self.lbl_preflight = QLabel("Chưa kiểm tra. Bấm 'Kiểm tra hệ thống'.")
        self.lbl_preflight.setWordWrap(True)
        self.lbl_preflight.setStyleSheet("color: #dddddd;")
        pv.addWidget(self.lbl_preflight)
        self.lbl_preflight_warn = QLabel("")
        self.lbl_preflight_warn.setWordWrap(True)
        self.lbl_preflight_warn.setStyleSheet("color: #f1c40f;")
        pv.addWidget(self.lbl_preflight_warn)
        ph = QHBoxLayout()
        self.btn_preflight = QPushButton("Kiểm tra hệ thống")
        self.btn_preflight.clicked.connect(self.run_preflight)
        ph.addWidget(self.btn_preflight)
        ph.addStretch(1)
        pv.addLayout(ph)
        root.addWidget(pre_box)

        # Checklist tests
        test_box = QGroupBox("Chọn bài test")
        grid = QGridLayout(test_box)
        self.test_checks: dict[str, QCheckBox] = {}
        for i, name in enumerate(TESTS):
            cb = QCheckBox(name)
            cb.setChecked(True)
            self.test_checks[name] = cb
            grid.addWidget(cb, i // 4, i % 4)
        th = QHBoxLayout()
        self.btn_select_all = QPushButton("Chọn tất cả")
        self.btn_select_all.clicked.connect(lambda: self._set_all_tests(True))
        self.btn_select_none = QPushButton("Bỏ chọn")
        self.btn_select_none.clicked.connect(lambda: self._set_all_tests(False))
        th.addWidget(self.btn_select_all)
        th.addWidget(self.btn_select_none)
        th.addStretch(1)
        grid.addLayout(th, 2, 0, 1, 4)
        root.addWidget(test_box)

        # Acknowledge + run buttons
        ctrl = QFrame()
        ctrl.setObjectName("card")
        cv = QVBoxLayout(ctrl)
        self.chk_ack = QCheckBox("Tôi đã sẵn sàng: đã lưu công việc, đóng ứng dụng nặng, hiểu benchmark có thể gây tải cao.")
        self.chk_ack.toggled.connect(self._on_ack_toggled)
        cv.addWidget(self.chk_ack)

        row = QHBoxLayout()
        self.btn_quick = QPushButton("Chạy nhanh 5 phút")
        self.btn_quick.setMinimumHeight(40)
        self.btn_quick.clicked.connect(lambda: self.start_benchmark("quick"))
        self.btn_full = QPushButton("Chạy đầy đủ 15-20 phút")
        self.btn_full.setMinimumHeight(40)
        self.btn_full.clicked.connect(lambda: self.start_benchmark("full"))
        self.btn_stop = QPushButton("DỪNG KHẨN CẤP")
        self.btn_stop.setObjectName("stopButton")
        self.btn_stop.setMinimumHeight(44)
        self.btn_stop.clicked.connect(self.emergency_stop)
        self.btn_stop.setEnabled(False)
        row.addWidget(self.btn_quick)
        row.addWidget(self.btn_full)
        row.addWidget(self.btn_stop)
        cv.addLayout(row)
        hint = QLabel("Phím tắt dừng khẩn cấp (toàn ứng dụng): Ctrl+Shift+Esc / Ctrl+Shift+X")
        hint.setStyleSheet("color: #888888;")
        cv.addWidget(hint)
        self.lbl_run_status = QLabel("Trạng thái: chờ")
        self.lbl_run_status.setStyleSheet("color: #aaaaaa;")
        cv.addWidget(self.lbl_run_status)
        root.addWidget(ctrl)

        # Chỉ một thanh tiến độ tổng hợp cho toàn bộ phiên đo.
        prog_box = QGroupBox("Tiến độ tổng hợp")
        pv2 = QVBoxLayout(prog_box)
        self.progress_bar = QProgressBar()
        self.progress_bar.setRange(0, 100)
        self.progress_bar.setValue(0)
        self.progress_bar.setTextVisible(True)
        pv2.addWidget(self.progress_bar)
        self.lbl_progress = QLabel("Chờ")
        self.lbl_progress.setStyleSheet("color: #aaaaaa;")
        pv2.addWidget(self.lbl_progress)
        root.addWidget(prog_box)
        root.addStretch(1)
        self._update_controls()

    def _bind_shortcuts(self) -> None:
        # Phím tắt dừng khẩn cấp: dùng cả trong toàn ứng dụng (không chỉ trang này).
        self.sc_esc = QShortcut(QKeySequence("Ctrl+Shift+Esc"), self)
        self.sc_esc.setContext(Qt.ShortcutContext.ApplicationShortcut)
        self.sc_esc.activated.connect(self.emergency_stop)
        self.sc_x = QShortcut(QKeySequence("Ctrl+Shift+X"), self)
        self.sc_x.setContext(Qt.ShortcutContext.ApplicationShortcut)
        self.sc_x.activated.connect(self.emergency_stop)

    def _set_all_tests(self, checked: bool) -> None:
        for cb in self.test_checks.values():
            cb.setChecked(checked)

    def _on_ack_toggled(self, checked: bool) -> None:
        self._ack_ready = checked
        self._update_controls()

    def _update_controls(self) -> None:
        can_run = self._ack_ready and self._preflight_ready and not (self._running or self._starting)
        self.btn_quick.setEnabled(can_run)
        self.btn_full.setEnabled(can_run)
        self.btn_stop.setEnabled(self._running)
        self.btn_preflight.setEnabled(
            not (self._running or self._starting or self._preflight_inflight)
        )

    def on_activated(self) -> None:
        # Hiện cache ngay để tab sáng lên, rồi đo lại TOÀN BỘ ở event loop sau.
        self._render_preflight_from_cache(self.cache.snapshot())
        if self._running or self._starting:
            return
        QTimer.singleShot(0, self.refresh_preflight_silent)

    def refresh_preflight_silent(self) -> None:
        """Đo lại toàn bộ preflight mà không khóa nút hay xóa giá trị cũ."""
        if self._running or self._starting:
            return
        self._preflight_error = None
        self.cache.refresh_all(callback=self._on_preflight_done)

    def run_preflight(self) -> None:
        """Bấm 'Kiểm tra hệ thống': vẫn giữ số cũ, chỉ báo đang cập nhật."""
        if self._running or self._starting or self._preflight_inflight:
            return
        self._preflight_inflight = True
        self._preflight_error = None
        self._update_controls()
        self.cache.refresh_all(callback=self._on_preflight_done)

    def _on_preflight_done(
        self, _snapshot: dict, error: dict | None
    ) -> None:
        self._preflight_inflight = False
        self._preflight_error = None if error is None else str(
            error.get("message", error) if isinstance(error, dict) else error
        )
        self._render_preflight_from_cache(self.cache.snapshot())

    def _render_preflight_from_cache(self, _snapshot: dict | None = None) -> None:
        """Render preflight từ snapshot cache — không đụng RPC, không clear cũ."""
        view = self.cache.preflight_view()
        ready = bool(view.get("ready", False))
        self._preflight_ready = ready

        lines = [
            f"Nguồn điện AC: {view.get('on_ac', 'không rõ')}",
            f"Pin: {view.get('battery_percent', 'không rõ')}%",
            f"Ứng dụng người dùng đang chạy: {view.get('running_user_apps', 'không rõ')}",
            f"Windows Update: {view.get('windows_update_status', 'không rõ')}",
            f"Safe mode: {view.get('safe_mode', 'không rõ')}",
            f"Sẵn sàng: {'Có' if ready else 'Không'}",
        ]
        if self._preflight_inflight:
            lines.append("Đang cập nhật thông tin...")
        self.lbl_preflight.setText("\n".join(lines))
        self.lbl_preflight.setStyleSheet(
            f"color: {'#2ecc71' if ready else '#e74c3c'};"
        )

        warn_parts: list[str] = []
        if self._preflight_error:
            warn_parts.append(f"Không cập nhật được preflight: {self._preflight_error}")
        warnings = view.get("warnings", [])
        if isinstance(warnings, list) and warnings:
            warn_parts.append("Cảnh báo: " + " | ".join(str(w) for w in warnings))
        if not ready and not warn_parts:
            warn_parts.append(
                "Hệ thống chưa đạt điều kiện preflight. Hãy xử lý cảnh báo trước khi chạy benchmark."
            )
        # Chỉ cảnh báo inline, không QMessageBox lặp mỗi lần vào tab.
        self.lbl_preflight_warn.setText("\n".join(warn_parts))
        self._update_controls()

    def selected_tests(self) -> list[str]:
        return [name for name, cb in self.test_checks.items() if cb.isChecked()]

    def start_benchmark(self, mode: str) -> None:
        if self._running or self._starting:
            return
        if not self._ack_ready:
            QMessageBox.warning(self, "Chưa xác nhận", "Bạn cần tick 'Tôi đã sẵn sàng' trước khi chạy benchmark.")
            return
        if not self._preflight_ready:
            QMessageBox.warning(self, "Preflight chưa đạt", "Hệ thống chưa sẵn sàng. Hãy kiểm tra preflight.")
            self.run_preflight()
            return
        tests = self.selected_tests()
        if not tests:
            QMessageBox.warning(self, "Chưa chọn bài test", "Hãy chọn ít nhất một bài test.")
            return

        # Reset thanh tiến độ tổng hợp
        self.progress_bar.setValue(0)
        self.lbl_progress.setText("Chờ")
        self.lbl_progress.setStyleSheet("color: #aaaaaa;")

        # Đánh dấu đang chạy và disable nút chạy TRƯỚC khi gọi RPC: call() chạy
        # QEventLoop lồng nhau, nếu không disable, double-click có thể gọi lại.
        self._running = True
        self._starting = True
        self._stop_requested = False
        self._update_controls()
        self.lbl_run_status.setText("Đang khởi động benchmark...")
        self.lbl_run_status.setStyleSheet("color: #8ab4f8;")

        try:
            res = self.client.call(
                "start_benchmark",
                {"mode": mode, "tests": tests, "acknowledged": True},
                timeout_ms=20000,
            )
        except Exception as exc:  # noqa: BLE001
            self._running = False
            self._starting = False
            self._current_run_id = None
            self.lbl_run_status.setText("Trạng thái: chờ")
            self.lbl_run_status.setStyleSheet("color: #aaaaaa;")
            self._update_controls()
            QMessageBox.critical(self, "Không chạy được benchmark", str(exc))
            return

        run_id = str(res.get("run_id", "")) if isinstance(res, dict) else ""
        started = bool(res.get("started", False)) if isinstance(res, dict) else False
        if not started:
            self._running = False
            self._starting = False
            self._current_run_id = None
            self.lbl_run_status.setText("Trạng thái: chờ")
            self.lbl_run_status.setStyleSheet("color: #aaaaaa;")
            self._update_controls()
            QMessageBox.warning(self, "Không bắt đầu được", f"Backend trả về: {res}")
            return

        self._current_run_id = run_id
        self._starting = False
        self.lbl_run_status.setText(f"Đang chạy ({mode}) - run_id: {run_id}")
        self.lbl_run_status.setStyleSheet("color: #8ab4f8;")
        self._poll_timer.start()
        self._update_controls()

    def emergency_stop(self) -> None:
        """Dừng khẩn cấp: gửi stop; UI chỉ kết thúc khi backend báo terminal."""
        if not (self._running or self._current_run_id):
            self.lbl_run_status.setText("Không có benchmark đang chạy.")
            return
        self._stop_requested = True
        self.lbl_run_status.setText("Đang gửi lệnh DỪNG KHẨN CẤP...")
        self.lbl_run_status.setStyleSheet("color: #e74c3c;")
        try:
            self.client.call("stop", timeout_ms=5000)
        except Exception as exc:  # noqa: BLE001
            self.lbl_run_status.setText(f"Lệnh stop gặp lỗi: {exc} (sẽ thử lại qua polling)")
        # Không tự báo dừng ở đây: giữ _running=True cho tới notification/polling
        # nhận được trạng thái kết thúc thật từ backend.
        if self._running:
            self.lbl_run_status.setText("Đã gửi lệnh dừng, đang chờ backend xác nhận...")
            self.lbl_run_status.setStyleSheet("color: #f1c40f;")
            if not self._poll_timer.isActive():
                self._poll_timer.start()
        self._update_controls()

    def _on_notification(self, msg: dict) -> None:
        if not isinstance(msg, dict):
            return
        method = msg.get("method")
        params = msg.get("params", {})
        if not isinstance(params, dict):
            return
        if method == "progress":
            self._handle_progress(params)
        elif method == "log":
            level = params.get("level", "info")
            message = params.get("message", "")
            self.lbl_run_status.setText(f"[{level}] {message}")

    def _handle_progress(self, params: dict[str, Any]) -> None:
        run_id = str(params.get("run_id", "") or "")
        if self._current_run_id and run_id and run_id != self._current_run_id:
            return  # bỏ qua progress của run khác

        test = str(params.get("test", ""))
        status = str(params.get("status", ""))
        progress = params.get("progress", 0)
        message = str(params.get("message", ""))

        try:
            prog_val = int(float(progress) * 100)
        except Exception:
            prog_val = 0
        prog_val = max(0, min(100, prog_val))

        # Backend luôn gửi SYSTEM/done|error|stopped (progress 1.0) khi kết thúc.
        if test == "SYSTEM" and status in TERMINAL_STATUSES:
            # Trong lúc start_benchmark đang chờ response (QEventLoop lồng nhau)
            # chưa có run_id hợp lệ: bỏ qua để không nhầm notification của run cũ.
            if self._starting or not (self._running or self._current_run_id):
                return
            self.progress_bar.setValue(100)
            self._finish_run(status, message, run_id)
            return

        # Một thanh duy nhất: progress do backend tính theo số bài test đã xong.
        self.progress_bar.setValue(prog_val)
        status_text = {
            "running": "Đang chạy",
            "done": "Hoàn thành",
            "error": "Lỗi",
            "stopped": "Đã dừng",
        }.get(status, status or "Đang chạy")
        if test:
            status_text = f"{test}: {status_text}"
        if message:
            status_text = f"{status_text}: {message}"
        self.lbl_progress.setText(status_text[:80])
        color = {
            "running": "#8ab4f8",
            "done": "#2ecc71",
            "error": "#e74c3c",
            "stopped": "#f1c40f",
        }.get(status, "#aaaaaa")
        self.lbl_progress.setStyleSheet(f"color: {color};")

    def _poll_status(self) -> None:
        """Fallback: hỏi get_status mỗi giây phòng sót notification."""
        if not self._running or self._starting or self._status_poll_inflight:
            return
        self._status_poll_inflight = True
        try:
            self.client.call_async("get_status", callback=self._on_status_polled, timeout_ms=5000)
        except Exception:  # noqa: BLE001
            self._status_poll_inflight = False

    def _on_status_polled(self, result: dict | None, error: dict | None) -> None:
        self._status_poll_inflight = False
        if error or not isinstance(result, dict) or not self._running:
            return
        state = str(result.get("state", ""))
        run_id = str(result.get("run_id", "") or "")
        if run_id and self._current_run_id and run_id != self._current_run_id:
            return
        if state in TERMINAL_STATES:
            self.progress_bar.setValue(100)
            self._finish_run(state, str(result.get("message", "")), run_id)
        elif state == "stopping" and self._stop_requested:
            self.lbl_run_status.setText("Backend đang dừng, vui lòng đợi...")
            self.lbl_run_status.setStyleSheet("color: #f1c40f;")

    def _finish_run(self, status: str, message: str = "", run_id: str = "") -> None:
        """Kết thúc run thật: dừng polling, clear run_id, cập nhật UI."""
        if self._starting or not self._running:
            return
        final_run_id = str(run_id or self._current_run_id or "")
        self._running = False
        self._stop_requested = False
        self._current_run_id = None
        self._poll_timer.stop()
        self._status_poll_inflight = False

        if status == "done":
            self.lbl_run_status.setText(f"Hoàn thành run {final_run_id}.")
            self.lbl_run_status.setStyleSheet("color: #2ecc71;")
        elif status == "error":
            self.lbl_run_status.setText(f"Benchmark lỗi (run {final_run_id}).")
            self.lbl_run_status.setStyleSheet("color: #e74c3c;")
        else:  # stopped
            self.lbl_run_status.setText(f"Benchmark đã dừng (run {final_run_id}).")
            self.lbl_run_status.setStyleSheet("color: #f1c40f;")
        if message:
            self.lbl_run_status.setText(self.lbl_run_status.text() + f" {message}")

        self._update_controls()
        if status == "done":
            self.benchmark_finished.emit(final_run_id)

    def prepare_shutdown(self) -> None:
        """Được gọi khi cửa sổ đóng: cố gắng stop nếu đang chạy."""
        if self._running:
            try:
                self.client.call("stop", timeout_ms=1000)
            except Exception:
                pass
