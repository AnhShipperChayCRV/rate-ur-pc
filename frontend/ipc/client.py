"""Client IPC JSON-RPC 2.0 qua stdio, giao tiếp với backend Rust.

Backend được spawn như process con. Mỗi request/response/notification là
một dòng JSON (newline-delimited) trên **stdout**; stderr chỉ là log/debug
và không bao giờ được trộn vào luồng JSON. QProcess đọc stdout trên main
thread Qt, request chờ phản hồi bằng QEventLoop cục bộ với timeout.
"""

from __future__ import annotations

import json
import logging
import os
import shutil
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Callable

from PySide6.QtCore import QEventLoop, QObject, QProcess, QTimer, Signal

logger = logging.getLogger("frontend.ipc.client")

# Mã lỗi nội bộ cho timeout (không phải lỗi do backend trả về).
_TIMEOUT_CODE = -32001


def classify_jsonrpc(msg: Any) -> str:
    """Phân loại một message JSON-RPC 2.0 nhận từ backend.

    Chỉ message có ``result`` hoặc ``error`` **và** có khóa ``id`` mới là
    response. ``id`` có thể là int, string hoặc null theo chuẩn JSON-RPC.
    Notification không được có ``id`` và không bao giờ đi vào pending.
    """
    if not isinstance(msg, dict):
        return "unknown"
    has_id = "id" in msg
    if has_id and ("result" in msg or "error" in msg):
        return "response"
    if "method" in msg and not has_id:
        return "notification"
    if "method" in msg and has_id:
        # Request do backend gửi lại cho frontend: không phải response của ta.
        return "request"
    return "unknown"


@dataclass
class PendingRequest:
    """Thông tin request đang chờ phản hồi."""

    method: str
    callback: Callable[[dict | None, dict | None], None] | None
    loop: QEventLoop | None
    result: dict | None = None
    error: dict | None = None
    done: bool = False
    timer: QTimer | None = None


class BenchmarkClient(QObject):
    """Client IPC spawn backend và trao đổi JSON-RPC qua stdin/stdout."""

    # Signal phát khi nhận phản hồi JSON-RPC có id
    response_received = Signal(dict)
    # Signal phát khi nhận notification (không có id)
    notification_received = Signal(dict)
    # Signal phát khi có lỗi backend/kết nối
    backend_error = Signal(str)
    # Signal phát khi trạng thái kết nối thay đổi
    connection_changed = Signal(bool)

    def __init__(self, project_root: Path | str | None = None, parent: QObject | None = None):
        super().__init__(parent)
        self.project_root = Path(project_root) if project_root else Path(__file__).resolve().parents[2]
        self.process = QProcess(self)
        # QUAN TRỌNG: stdout chỉ chứa JSON-RPC, stderr là log riêng.
        self.process.setProcessChannelMode(QProcess.ProcessChannelMode.SeparateChannels)
        self.process.readyReadStandardOutput.connect(self._on_ready_read)
        self.process.readyReadStandardError.connect(self._on_ready_read_stderr)
        self.process.errorOccurred.connect(self._on_process_error)
        self.process.finished.connect(self._on_process_finished)
        self.process.stateChanged.connect(self._on_state_changed)

        self._buffer = bytearray()
        self._next_id = 1
        self._pending: dict[int | str, PendingRequest] = {}
        self._connected = False
        self._expected_stop = False
        # Log stderr gần đây (phục vụ debug, không trộn vào JSON).
        self.stderr_log: list[str] = []

    @property
    def connected(self) -> bool:
        return self._connected

    def _set_connected(self, value: bool) -> None:
        if self._connected != value:
            self._connected = value
            self.connection_changed.emit(value)

    def _backend_command(self) -> tuple[str, list[str], str]:
        """Xác định lệnh spawn backend: ưu tiên exe release, fallback cargo run."""
        backend_dir = self.project_root / "backend"
        exe_name = "yourbenchmark.exe" if os.name == "nt" else "yourbenchmark"
        release_exe = backend_dir / "target" / "release" / exe_name
        if release_exe.exists():
            return str(release_exe), ["--ipc", "stdio"], str(backend_dir)

        cargo = shutil.which("cargo") or "cargo"
        manifest = backend_dir / "Cargo.toml"
        args = [
            "run",
            "--release",
            "--manifest-path",
            str(manifest),
            "--",
            "--ipc",
            "stdio",
        ]
        return cargo, args, str(self.project_root)

    def start(self) -> bool:
        """Khởi động backend process. Trả về True nếu đã bắt đầu spawn."""
        if self.process.state() != QProcess.ProcessState.NotRunning:
            return True

        self._expected_stop = False
        program, args, workdir = self._backend_command()
        self.process.setWorkingDirectory(workdir)
        self.process.setProgram(program)
        self.process.setArguments(args)
        try:
            self.process.start()
        except Exception as exc:  # noqa: BLE001 - cần báo lỗi lên UI, không crash
            self.backend_error.emit(f"Không thể khởi động backend: {exc}")
            self._set_connected(False)
            return False

        started = self.process.waitForStarted(5000)
        if not started:
            self.backend_error.emit(
                "Backend không khởi động được. Kiểm tra file exe hoặc cargo."
            )
            self._set_connected(False)
            return False
        self._set_connected(True)
        return True

    def stop_backend(self) -> None:
        """Dừng backend process một cách an toàn (chỉ gọi một lần lúc thoát app)."""
        if self.process.state() == QProcess.ProcessState.NotRunning:
            return
        # Đánh dấu để _on_process_finished không báo "thoát bất thường".
        self._expected_stop = True
        # Cố gắng gửi stop để backend tự dọn dẹp
        try:
            self.call("stop", timeout_ms=1500)
        except Exception:
            pass
        try:
            self.process.terminate()
            if not self.process.waitForFinished(2000):
                self.process.kill()
                self.process.waitForFinished(2000)
        finally:
            # _on_process_finished cũng reset cờ; reset ở đây phòng khi signal
            # không tới (ví dụ backend đã chết từ trước).
            if self.process.state() == QProcess.ProcessState.NotRunning:
                self._expected_stop = False
        self._set_connected(False)

    def call(
        self,
        method: str,
        params: dict[str, Any] | None = None,
        timeout_ms: int = 15000,
    ) -> dict[str, Any]:
        """Gửi request JSON-RPC và chờ phản hồi.

        Dùng QEventLoop cục bộ để chờ mà không block event loop Qt toàn cục.
        Ném TimeoutError nếu hết hạn, RuntimeError nếu backend lỗi/mất kết nối.
        """
        if self.process.state() == QProcess.ProcessState.NotRunning:
            if not self.start():
                raise RuntimeError("Backend chưa chạy và không thể khởi động")

        req_id = self._next_id
        self._next_id += 1
        payload: dict[str, Any] = {"jsonrpc": "2.0", "id": req_id, "method": method}
        if params is not None:
            payload["params"] = params

        loop = QEventLoop(self)
        pending = PendingRequest(method=method, callback=None, loop=loop)
        self._pending[req_id] = pending

        # Ghi lỗi -> fail pending ngay, không ngồi chờ hết timeout.
        if not self._write_payload(payload, req_id=req_id):
            raise RuntimeError(f"Không gửi được request '{method}' tới backend")

        timer = QTimer(self)
        timer.setSingleShot(True)
        pending.timer = timer
        timer.timeout.connect(
            lambda: self._fail_request(
                req_id,
                f"Hết thời gian chờ phản hồi cho method '{method}'",
                code=_TIMEOUT_CODE,
            )
        )
        timer.start(max(1, timeout_ms))
        loop.exec()
        timer.stop()

        req = self._pending.pop(req_id, pending)
        if not req.done:
            raise TimeoutError(f"Hết thời gian chờ phản hồi cho method '{method}'")
        if req.error is not None:
            msg = req.error.get("message", "Lỗi không xác định")
            code = req.error.get("code")
            if code == _TIMEOUT_CODE:
                raise TimeoutError(str(msg))
            raise RuntimeError(f"Backend lỗi ({code}): {msg}")
        # Backend trả Null khi chưa có kết quả -> UI cần dict rỗng để xử lý đúng.
        return {} if req.result is None else req.result if isinstance(req.result, dict) else {"value": req.result}

    def call_async(
        self,
        method: str,
        params: dict[str, Any] | None = None,
        callback: Callable[[dict | None, dict | None], None] | None = None,
        timeout_ms: int = 30000,
    ) -> int:
        """Gửi request không chờ đồng bộ; callback nhận (result, error).

        Request có timeout riêng: khi hết hạn, pending bị xóa và callback được
        gọi với error object, không để rớt request trong dict chờ.
        """
        if self.process.state() == QProcess.ProcessState.NotRunning:
            if not self.start():
                raise RuntimeError("Backend chưa chạy")

        req_id = self._next_id
        self._next_id += 1
        payload: dict[str, Any] = {"jsonrpc": "2.0", "id": req_id, "method": method}
        if params is not None:
            payload["params"] = params
        pending = PendingRequest(method=method, callback=callback, loop=None)
        self._pending[req_id] = pending

        timer = QTimer(self)
        timer.setSingleShot(True)
        pending.timer = timer
        timer.timeout.connect(
            lambda: self._fail_request(
                req_id,
                f"Hết thời gian chờ phản hồi cho method '{method}'",
                code=_TIMEOUT_CODE,
                emit_error=True,
            )
        )
        timer.start(max(1, timeout_ms))

        # _write_payload sẽ fail pending (và gọi callback) ngay nếu ghi thất bại.
        self._write_payload(payload, req_id=req_id)
        return req_id

    def notify(self, method: str, params: dict[str, Any] | None = None) -> None:
        """Gửi notification JSON-RPC (không có id)."""
        payload: dict[str, Any] = {"jsonrpc": "2.0", "method": method}
        if params is not None:
            payload["params"] = params
        self._write_payload(payload)

    def _write_payload(self, payload: dict[str, Any], req_id: int | str | None = None) -> bool:
        """Ghi một dòng JSON vào stdin backend.

        Trả False nếu ghi thất bại; khi có ``req_id``, request tương ứng bị
        fail ngay lập tức thay vì chờ tới hết timeout.
        """
        line = json.dumps(payload, ensure_ascii=False, separators=(",", ":")) + "\n"
        data = line.encode("utf-8")
        try:
            written = self.process.write(data)
        except Exception as exc:  # noqa: BLE001
            written = -1
            logger.debug("Lỗi ghi stdin backend: %s", exc)
        if written != len(data):
            msg = f"Không ghi được dữ liệu vào backend stdin (method={payload.get('method')})"
            logger.debug(msg)
            self.backend_error.emit(msg)
            if req_id is not None:
                self._fail_request(req_id, msg)
            return False
        return True

    def _on_ready_read(self) -> None:
        """Đọc **stdout**, tách theo dòng JSON (không đọc stderr ở đây)."""
        chunk = bytes(self.process.readAllStandardOutput())
        if not chunk:
            return
        self._buffer.extend(chunk)
        while True:
            nl = self._buffer.find(b"\n")
            if nl < 0:
                break
            raw = bytes(self._buffer[:nl])
            del self._buffer[: nl + 1]
            self._handle_line(raw)

    def _on_ready_read_stderr(self) -> None:
        """stderr là log/debug của backend; chỉ lưu lại, không parse JSON."""
        chunk = bytes(self.process.readAllStandardError())
        if not chunk:
            return
        text = chunk.decode("utf-8", errors="replace")
        for line in text.splitlines():
            line = line.rstrip()
            if not line:
                continue
            self.stderr_log.append(line[:500])
            logger.debug("backend stderr: %s", line)
        del self.stderr_log[:-100]

    def _handle_line(self, raw: bytes) -> None:
        """Parse và xử lý một dòng JSON-RPC từ stdout."""
        text = raw.decode("utf-8", errors="replace").strip()
        if not text:
            return
        try:
            msg = json.loads(text)
        except json.JSONDecodeError:
            # stdout phải sạch JSON; dòng lạ chỉ ghi log, không báo giả lỗi RPC.
            logger.debug("Bỏ qua dòng không phải JSON từ stdout: %s", text[:200])
            return

        kind = classify_jsonrpc(msg)
        if kind == "response":
            self._handle_response(msg)
        elif kind == "notification":
            self.notification_received.emit(msg)
        else:
            logger.debug("Bỏ qua message JSON-RPC không xác định: %s", text[:200])

    def _handle_response(self, msg: dict[str, Any]) -> None:
        """Ghép response với request đang chờ (id int/str/null đều hợp lệ)."""
        req_id = msg.get("id")
        # bool là subclass của int nhưng không phải id JSON-RPC hợp lệ.
        if isinstance(req_id, bool) or not isinstance(req_id, (int, str, type(None))):
            return
        pending = self._pending.get(req_id)
        if pending is None:
            # Response không có request tương ứng (hoặc id null): chỉ phát signal.
            self.response_received.emit(msg)
            return
        pending.done = True
        pending.result = msg.get("result")
        pending.error = msg.get("error")
        self.response_received.emit(msg)
        self._settle_pending(req_id, pending)

    def _settle_pending(
        self,
        req_id: int | str,
        pending: PendingRequest,
        *,
        emit_error: bool = False,
        message: str = "",
    ) -> None:
        """Gọi callback / thoát event loop / dọn timer cho một pending request."""
        self._pending.pop(req_id, None)
        if pending.timer is not None:
            pending.timer.stop()
        if pending.callback is not None:
            try:
                pending.callback(pending.result, pending.error)
            except Exception as exc:  # noqa: BLE001
                self.backend_error.emit(f"Lỗi callback IPC: {exc}")
        if pending.loop is not None and pending.loop.isRunning():
            pending.loop.quit()
        if emit_error and message:
            self.backend_error.emit(message)

    def _fail_request(
        self,
        req_id: int | str,
        message: str,
        *,
        code: int = -32000,
        emit_error: bool = False,
    ) -> None:
        """Fail một request đang chờ ngay lập tức."""
        pending = self._pending.get(req_id)
        if pending is None or pending.done:
            return
        pending.done = True
        pending.error = {"code": code, "message": message}
        self._settle_pending(req_id, pending, emit_error=emit_error, message=message)

    def _on_process_error(self, error: QProcess.ProcessError) -> None:
        msg = f"Lỗi process backend: {error.name}"
        if not self._expected_stop:
            self.backend_error.emit(msg)
        self._fail_all_pending(msg)
        self._set_connected(False)

    def _on_process_finished(self, exit_code: int, status: QProcess.ExitStatus) -> None:
        self._set_connected(False)
        if exit_code != 0 and not self._expected_stop:
            self.backend_error.emit(
                f"Backend thoát bất thường (code={exit_code}, status={status.name})"
            )
        self._fail_all_pending(
            "Backend đã dừng theo yêu cầu" if self._expected_stop else "Backend đã thoát"
        )
        self._expected_stop = False

    def _on_state_changed(self, state: QProcess.ProcessState) -> None:
        self._set_connected(state == QProcess.ProcessState.Running)

    def _fail_all_pending(self, message: str) -> None:
        """Fail toàn bộ request đang chờ khi backend chết."""
        for req_id, pending in list(self._pending.items()):
            if pending.done:
                self._pending.pop(req_id, None)
                continue
            self._fail_request(req_id, message)
