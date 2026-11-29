"""Test animation 0/1/2/3 dấu chấm cho dòng đang lấy thông tin hệ thống."""

from __future__ import annotations

import pytest

from frontend.services.info_cache import InfoCache
from frontend.ui.dashboard_page import LOADING_TEXT, DashboardPage


class FakeClient:
    def call_async(self, *args, **kwargs):
        return 0


@pytest.fixture()
def qapp():
    from PySide6.QtWidgets import QApplication

    app = QApplication.instance() or QApplication([])
    yield app


def test_loading_dots_cycle_and_stop(qapp) -> None:
    client = FakeClient()
    cache = InfoCache(client, interval_ms=60000)  # type: ignore[arg-type]
    cache.stop()
    page = DashboardPage(client, cache)  # type: ignore[arg-type]

    page._render_cards({})

    seen: list[str] = []
    for _ in range(5):
        seen.append(page.card_os.body.text())
        page._advance_loading_animation()

    assert seen == [
        LOADING_TEXT,
        LOADING_TEXT + ".",
        LOADING_TEXT + "..",
        LOADING_TEXT + "...",
        LOADING_TEXT,
    ]
    assert page._loading_timer.isActive()

    page._render_cards({"os": "Windows 11"})
    assert not page._loading_timer.isActive()
    assert page.card_os.body.text() == "Windows 11"
