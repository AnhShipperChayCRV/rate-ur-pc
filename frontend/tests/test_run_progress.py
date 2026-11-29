"""Test trang chạy benchmark chỉ còn một thanh tiến độ tổng hợp.

Không tạo widget Qt thật trong test để tránh lỗi teardown PySide6 khi chạy
nhiều file UI test trong cùng process.
"""

from __future__ import annotations

import inspect
from pathlib import Path

import pytest

from frontend.ui.run_benchmark_page import RunBenchmarkPage


class _StubBar:
    def __init__(self) -> None:
        self.value_ = 0

    def setValue(self, value: int) -> None:
        self.value_ = value

    def value(self) -> int:
        return self.value_


class _StubLabel:
    def __init__(self) -> None:
        self.text_ = ""

    def setText(self, text: str) -> None:
        self.text_ = text

    def text(self) -> str:
        return self.text_

    def setStyleSheet(self, _: str) -> None:
        pass


class _StubPage:
    def __init__(self) -> None:
        self.progress_bar = _StubBar()
        self.lbl_progress = _StubLabel()
        self._current_run_id = "run-check"
        self._running = True
        self._starting = False
        self._finished: list[tuple[str, str, str]] = []

    def _finish_run(self, status: str, message: str = "", run_id: str = "") -> None:
        self._finished.append((status, message, run_id))


@pytest.fixture()
def qapp():
    from PySide6.QtWidgets import QApplication

    return QApplication.instance() or QApplication([])


def test_source_has_single_overall_progress_bar(qapp) -> None:
    source = inspect.getsource(RunBenchmarkPage)
    assert "Tiến độ từng bài test" not in source
    assert "progress_bars" not in source
    assert "progress_labels" not in source
    assert "self.progress_bar = QProgressBar()" in source
    assert 'QGroupBox("Tiến độ tổng hợp")' in source

    path = Path(__file__).resolve().parents[1] / "ui" / "run_benchmark_page.py"
    assert path.read_text(encoding="utf-8").count("QProgressBar()") == 1


def test_progress_notification_updates_single_bar(qapp) -> None:
    page = _StubPage()

    RunBenchmarkPage._handle_progress(
        page,  # type: ignore[arg-type]
        {
            "run_id": "run-check",
            "test": "CPU",
            "status": "running",
            "progress": 0.5,
            "message": "Đang đo...",
        },
    )
    assert page.progress_bar.value() == 50
    assert page.lbl_progress.text().startswith("CPU:")

    RunBenchmarkPage._handle_progress(
        page,  # type: ignore[arg-type]
        {
            "run_id": "run-check",
            "test": "SYSTEM",
            "status": "error",
            "progress": 1.0,
            "message": "Lỗi test Storage",
        },
    )
    assert page.progress_bar.value() == 100
    assert page._finished == [("error", "Lỗi test Storage", "run-check")]
