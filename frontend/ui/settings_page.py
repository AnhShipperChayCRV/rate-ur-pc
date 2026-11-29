"""Trang Cài đặt: ngưỡng cảnh báo, safe mode, temp path, reset baseline."""

from __future__ import annotations

from typing import Any

from PySide6.QtCore import QSettings, Signal
from PySide6.QtGui import QFont
from PySide6.QtWidgets import (
    QCheckBox,
    QFileDialog,
    QFormLayout,
    QFrame,
    QGroupBox,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QMessageBox,
    QPushButton,
    QSpinBox,
    QVBoxLayout,
    QWidget,
)

from frontend.ipc.client import BenchmarkClient
from frontend.services.info_cache import InfoCache


class SettingsPage(QWidget):
    """Cài đặt ứng dụng, lưu bằng QSettings và đồng bộ xuống backend."""

    # MainWindow connects this to RunBenchmarkPage.run_preflight().
    crash_acknowledged = Signal()

    def __init__(
        self,
        client: BenchmarkClient,
        cache: InfoCache | None = None,
        parent: QWidget | None = None,
    ):
        super().__init__(parent)
        self.client = client
        self.cache = cache or InfoCache(client)
        self.settings = QSettings("RateURPC", "Frontend")
        self._build_ui()
        self.load_settings()

    def _build_ui(self) -> None:
        root = QVBoxLayout(self)
        root.setContentsMargins(24, 24, 24, 24)
        root.setSpacing(14)

        title = QLabel("Cài đặt")
        f = QFont()
        f.setPointSize(22)
        f.setBold(True)
        title.setFont(f)
        root.addWidget(title)

        # Ngưỡng cảnh báo
        g_warn = QGroupBox("Ngưỡng cảnh báo")
        form = QFormLayout(g_warn)
        self.sp_cpu_temp = QSpinBox()
        self.sp_cpu_temp.setRange(60, 110)
        self.sp_cpu_temp.setSuffix(" °C")
        self.sp_gpu_temp = QSpinBox()
        self.sp_gpu_temp.setRange(60, 110)
        self.sp_gpu_temp.setSuffix(" °C")
        self.sp_ram = QSpinBox()
        self.sp_ram.setRange(50, 99)
        self.sp_ram.setSuffix(" %")
        self.sp_timeout = QSpinBox()
        self.sp_timeout.setRange(10, 600)
        self.sp_timeout.setSuffix(" giây")
        form.addRow("Nhiệt độ CPU tối đa:", self.sp_cpu_temp)
        form.addRow("Nhiệt độ GPU tối đa:", self.sp_gpu_temp)
        form.addRow("Ngưỡng RAM:", self.sp_ram)
        form.addRow("Timeout mỗi test:", self.sp_timeout)
        root.addWidget(g_warn)

        # Safe mode
        g_safe = QGroupBox("Chế độ an toàn")
        sv = QVBoxLayout(g_safe)
        self.chk_safe_mode = QCheckBox("Bật safe mode (giảm cường độ benchmark khi máy có dấu hiệu bất ổn)")
        # Mặc định khớp backend: safe_mode = False.
        self.chk_safe_mode.setChecked(False)
        sv.addWidget(self.chk_safe_mode)
        self.btn_ack_crash = QPushButton("Bỏ qua cảnh báo phiên đo trước")
        self.btn_ack_crash.setToolTip("Xóa marker phiên đo trước trên backend rồi làm mới preflight")
        self.btn_ack_crash.clicked.connect(self.acknowledge_crash)
        sv.addWidget(self.btn_ack_crash)
        root.addWidget(g_safe)

        # Temp path (chỉ đọc)
        g_temp = QGroupBox("Đường dẫn tạm")
        tv = QHBoxLayout(g_temp)
        self.txt_temp = QLineEdit()
        self.txt_temp.setReadOnly(True)
        self.txt_temp.setPlaceholderText("%TEMP%\\YourBenchmark\\")
        tv.addWidget(self.txt_temp, 1)
        self.btn_pick_temp = QPushButton("Chọn...")
        self.btn_pick_temp.setToolTip("Chỉ để tham khảo hiển thị; backend quyết định đường dẫn thực tế")
        self.btn_pick_temp.clicked.connect(self._pick_temp)
        tv.addWidget(self.btn_pick_temp)
        root.addWidget(g_temp)

        # Baseline
        g_base = QGroupBox("Baseline")
        bv = QHBoxLayout(g_base)
        self.btn_reset_baseline = QPushButton("Reset baseline")
        self.btn_reset_baseline.clicked.connect(self.reset_baseline)
        bv.addWidget(self.btn_reset_baseline)
        bv.addStretch(1)
        root.addWidget(g_base)

        # Nút lưu
        actions = QHBoxLayout()
        actions.addStretch(1)
        self.btn_save = QPushButton("Lưu cài đặt")
        self.btn_save.setMinimumHeight(34)
        self.btn_save.clicked.connect(self.save_settings)
        actions.addWidget(self.btn_save)
        root.addLayout(actions)

        root.addStretch(1)
        self.lbl_status = QLabel("")
        self.lbl_status.setStyleSheet("color: #aaaaaa;")
        root.addWidget(self.lbl_status)

    def _setting_int(self, key: str, default: int) -> int:
        """Đọc QSettings an toàn: giá trị hỏng không được crash trang Cài đặt."""
        try:
            return int(self.settings.value(key, default))
        except (TypeError, ValueError):
            return default

    @staticmethod
    def _as_bool(value: Any) -> bool:
        if isinstance(value, bool):
            return value
        return str(value).strip().lower() in ("1", "true", "yes", "on")

    def load_settings(self) -> None:
        self.sp_cpu_temp.setValue(self._setting_int("warn_cpu_temp", 95))
        self.sp_gpu_temp.setValue(self._setting_int("warn_gpu_temp", 90))
        self.sp_ram.setValue(self._setting_int("warn_ram_percent", 85))
        self.sp_timeout.setValue(self._setting_int("test_timeout_sec", 60))
        self.chk_safe_mode.setChecked(self._as_bool(self.settings.value("safe_mode", False)))
        default_temp = self.settings.value("temp_path", r"%TEMP%\YourBenchmark\\")
        self.txt_temp.setText(str(default_temp))

    def save_settings(self) -> None:
        cpu_temp = float(self.sp_cpu_temp.value())
        gpu_temp = float(self.sp_gpu_temp.value())
        ram_percent = float(self.sp_ram.value())
        timeout_secs = int(self.sp_timeout.value())
        safe_mode = bool(self.chk_safe_mode.isChecked())

        # Lưu locally trước (để UI giữ nguyên lựa chọn), sau đó đẩy sang backend.
        self.settings.setValue("warn_cpu_temp", int(cpu_temp))
        self.settings.setValue("warn_gpu_temp", int(gpu_temp))
        self.settings.setValue("warn_ram_percent", int(ram_percent))
        self.settings.setValue("test_timeout_sec", timeout_secs)
        self.settings.setValue("safe_mode", safe_mode)
        self.settings.setValue("temp_path", self.txt_temp.text())  # chỉ tham khảo, KHÔNG gửi backend

        # Hợp đồng backend: RAM là TỶ LỆ 0..1, frontend nhập phần trăm.
        payload = {
            "cpu_temp_max": cpu_temp,
            "gpu_temp_max": gpu_temp,
            "ram_used_max": ram_percent / 100.0,
            "test_timeout_secs": timeout_secs,
            "safe_mode": safe_mode,
        }
        try:
            self.client.call("update_settings", payload, timeout_ms=10000)
        except Exception as exc:  # noqa: BLE001
            QMessageBox.critical(self, "Lỗi", f"Không lưu cài đặt lên backend: {exc}")
            self.lbl_status.setText("Không lưu được cài đặt lên backend.")
            self.lbl_status.setStyleSheet("color: #e74c3c;")
            return
        # Cập nhật ngay cache dùng chung để Dashboard/trang Chạy không phải chờ 5s.
        self.cache.set_local("safe_mode", safe_mode)
        self.lbl_status.setText("Đã lưu cài đặt (backend + giao diện).")
        self.lbl_status.setStyleSheet("color: #2ecc71;")

    def acknowledge_crash(self) -> None:
        """Xóa marker phiên đo trước rồi refresh preflight ở trang Chạy benchmark."""
        try:
            self.client.call("acknowledge_crash", timeout_ms=10000)
        except Exception as exc:  # noqa: BLE001
            QMessageBox.critical(self, "Lỗi", f"Không bỏ qua được cảnh báo phiên trước: {exc}")
            return
        self.lbl_status.setText("Đã bỏ qua cảnh báo phiên đo trước; đang làm mới preflight.")
        self.lbl_status.setStyleSheet("color: #2ecc71;")
        self.crash_acknowledged.emit()

    def _pick_temp(self) -> None:
        d = QFileDialog.getExistingDirectory(self, "Chọn thư mục tạm (tham khảo)")
        if d:
            self.txt_temp.setText(d)

    def reset_baseline(self) -> None:
        ok = QMessageBox.question(
            self,
            "Xác nhận reset baseline",
            "Bạn có chắc muốn xóa baseline local? Hành động này không thể hoàn tác.",
        )
        if ok != QMessageBox.StandardButton.Yes:
            return
        try:
            res = self.client.call("reset_baseline", timeout_ms=10000)
            if isinstance(res, dict) and res.get("ok"):
                QMessageBox.information(self, "Thành công", "Đã reset baseline.")
            else:
                QMessageBox.warning(self, "Không thành công", f"Backend trả về: {res}")
        except Exception as exc:  # noqa: BLE001
            QMessageBox.critical(self, "Lỗi", f"Không reset được baseline: {exc}")

    def on_activated(self) -> None:
        self.load_settings()
