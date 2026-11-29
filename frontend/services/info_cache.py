"""Cache thông tin cơ bản của máy, dùng chung cho Dashboard và trang Chạy benchmark.

Chu kỳ cập nhật:
- Lúc mở app: đo một lần toàn bộ (`get_basic_info`).
- Sau đó mỗi 5 giây: đo LUÂN PHIÊN từng nhóm (`get_info_field`), chỉ một nhóm
  cho mỗi lần, không chồng lấn request.
- Khi user vào tab: đo lại toàn bộ (`get_basic_info`) rồi cập nhật giá trị.

Đây là thông tin tĩnh/cơ bản (OS, CPU, pin, safe mode...), KHÔNG phải benchmark.
"""

from __future__ import annotations

import time
from typing import Any, Callable

from PySide6.QtCore import QObject, QTimer, Signal

from frontend.ipc.client import BenchmarkClient

# Khớp backend::workers::system::BASIC_INFO_FIELDS.
INFO_FIELDS: tuple[str, ...] = (
    "os",
    "cpu",
    "ram",
    "gpu",
    "bios",
    "power",
    "admin",
    "apps",
    "windows_update",
    "safe_mode",
)

InfoCallback = Callable[[dict[str, Any], dict[str, Any] | None], None]


def _as_bool(value: Any, default: bool = False) -> bool:
    if isinstance(value, bool):
        return value
    if value is None:
        return default
    return str(value).strip().lower() in ("1", "true", "yes", "on")


def _as_int(value: Any, default: int = 0) -> int:
    try:
        return int(value)
    except (TypeError, ValueError):
        return default


class InfoCache(QObject):
    """Giữ snapshot thông tin cơ bản và điều phối cập nhật nền."""

    snapshot_changed = Signal(dict)
    field_changed = Signal(str, object)
    busy_changed = Signal(bool)

    def __init__(
        self,
        client: BenchmarkClient,
        interval_ms: int = 5000,
        parent: QObject | None = None,
    ) -> None:
        super().__init__(parent)
        self.client = client
        self.values: dict[str, Any] = {}
        self.updated_at: dict[str, float] = {}
        self._all_inflight = False
        self._all_callbacks: list[InfoCallback] = []
        self._field_inflight: str | None = None
        self._field_callbacks: list[InfoCallback] = []
        self._index = 0

        self._timer = QTimer(self)
        self._timer.setInterval(max(1, interval_ms))
        self._timer.timeout.connect(self.rotate_next)
        self._timer.start()

    def start(self) -> None:
        self._timer.start()

    def stop(self) -> None:
        self._timer.stop()

    def snapshot(self) -> dict[str, Any]:
        """Trả bản sao để widget không sửa trực tiếp cache."""
        return dict(self.values)

    def is_busy(self) -> bool:
        return self._all_inflight or self._field_inflight is not None

    # ------------------------------------------------------------------
    # Cập nhật
    # ------------------------------------------------------------------
    def refresh_all(self, callback: InfoCallback | None = None) -> None:
        """Đo toàn bộ thông tin cơ bản; gọi lại callback dù đã có request trước."""
        if callback is not None:
            self._all_callbacks.append(callback)
        if self._all_inflight:
            return

        self._all_inflight = True
        self.busy_changed.emit(True)

        def _done(result: dict | None, error: dict | None) -> None:
            err = error
            if err is None and isinstance(result, dict) and result:
                self._merge(result)
            elif err is None:
                err = {"message": "Phản hồi get_basic_info không hợp lệ"}
            self._finish_all(err)

        try:
            self.client.call_async("get_basic_info", callback=_done, timeout_ms=15000)
        except Exception as exc:  # noqa: BLE001
            self._finish_all({"message": str(exc)})

    def refresh_field(
        self, key: str, callback: InfoCallback | None = None
    ) -> None:
        """Đo đúng một nhóm; request đang chạy thì chỉ xếp callback."""
        if key not in INFO_FIELDS:
            raise ValueError(f"Trường thông tin không hợp lệ: {key}")
        if callback is not None:
            self._field_callbacks.append(callback)
        if self._all_inflight or self._field_inflight is not None:
            return

        self._field_inflight = key

        def _done(result: dict | None, error: dict | None) -> None:
            err = error
            if err is None and isinstance(result, dict) and result:
                self._merge(result, key)
            elif err is None:
                err = {"message": f"Phản hồi get_info_field({key}) không hợp lệ"}
            self._finish_field(key, err)

        try:
            self.client.call_async(
                "get_info_field",
                {"key": key},
                callback=_done,
                timeout_ms=15000,
            )
        except Exception as exc:  # noqa: BLE001
            self._finish_field(key, {"message": str(exc)})

    def rotate_next(self) -> None:
        """Mỗi tick chỉ đo một trường; nếu còn request trước đó thì bỏ tick."""
        if self._all_inflight or self._field_inflight is not None:
            return
        key = INFO_FIELDS[self._index % len(INFO_FIELDS)]
        self._index += 1
        self.refresh_field(key)

    def set_local(self, key: str, value: Any) -> None:
        """Cập nhật ngay từ UI (vd safe_mode vừa đổi trong Settings)."""
        if key not in self.values and key not in INFO_FIELDS:
            return
        self.values[key] = value
        self._touch(key)
        self.field_changed.emit(key, value)
        self.snapshot_changed.emit(self.snapshot())

    # ------------------------------------------------------------------
    # Views
    # ------------------------------------------------------------------
    def preflight_view(self) -> dict[str, Any]:
        """Tạo lại shape của RPC preflight từ snapshot đã cache."""
        on_ac = _as_bool(self.values.get("on_ac"), False)
        admin = _as_bool(self.values.get("is_admin"), False)
        apps = _as_int(self.values.get("running_user_apps"), 0)
        safe_mode = _as_bool(self.values.get("safe_mode"), False)
        warnings: list[str] = []
        if "on_ac" in self.values and not on_ac:
            warnings.append("Máy đang chạy bằng pin — hãy cắm sạc trước khi đo")
        if apps > 8:
            warnings.append(
                f"Đang có {apps} cửa sổ ứng dụng; hãy tự đóng bớt trước khi đo"
            )
        if safe_mode:
            warnings.append("Chế độ an toàn đang bật: nên chọn 'Chạy nhanh 5 phút'")
        return {
            "on_ac": on_ac,
            "battery_percent": self.values.get("battery_percent", "không rõ"),
            "is_admin": admin,
            "running_user_apps": apps,
            "windows_update_status": self.values.get(
                "windows_update_status", "không rõ"
            ),
            "safe_mode": safe_mode,
            # Admin chỉ là thông tin; packaged app chạy được ở user thường.
            "ready": on_ac,
            "warnings": warnings,
        }

    # ------------------------------------------------------------------
    # Nội bộ
    # ------------------------------------------------------------------
    def _touch(self, key: str) -> None:
        self.updated_at[key] = time.monotonic()

    def _merge(self, data: dict[str, Any], only_key: str | None = None) -> None:
        for key, value in data.items():
            if only_key is not None and key not in self.values and key != only_key:
                # Với request đơn trường, chỉ tin các key thuộc nhóm đó.
                continue
            self.values[key] = value
            self._touch(key)
            self.field_changed.emit(key, value)
        self.snapshot_changed.emit(self.snapshot())

    def _finish_all(self, error: dict[str, Any] | None) -> None:
        self._all_inflight = False
        callbacks, self._all_callbacks = self._all_callbacks, []
        self.busy_changed.emit(False)
        for callback in callbacks:
            try:
                callback(self.snapshot(), error)
            except Exception:  # noqa: BLE001 - callback lỗi không được chặn cache
                pass

    def _finish_field(self, key: str, error: dict[str, Any] | None) -> None:
        if self._field_inflight == key:
            self._field_inflight = None
        callbacks, self._field_callbacks = self._field_callbacks, []
        for callback in callbacks:
            try:
                callback(self.snapshot(), error)
            except Exception:  # noqa: BLE001
                pass
