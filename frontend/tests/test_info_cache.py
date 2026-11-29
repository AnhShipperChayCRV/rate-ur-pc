"""Test cache thông tin cơ bản: đo 1 lần, luân phiên 5s, đo lại khi vào tab."""

from __future__ import annotations

import pytest

from frontend.services.info_cache import INFO_FIELDS, InfoCache

ALL_RESULT = {
    "os": "Windows 11 Pro",
    "cpu": "Ryzen 9 7950X",
    "cpu_cores": 16,
    "cpu_threads": 32,
    "on_ac": True,
    "battery_percent": 84,
    "is_admin": True,
    "running_user_apps": 4,
    "safe_mode": False,
    "windows_update_status": "Bản cập nhật gần nhất: 03/10/2026",
}


@pytest.fixture()
def qapp():
    from PySide6.QtCore import QCoreApplication

    app = QCoreApplication.instance() or QCoreApplication([])
    yield app


class FakeClient:
    """Trả lời ngay để test luồng đồng bộ hóa trong cache."""

    def __init__(self, result: dict | None = None) -> None:
        self.calls: list[tuple[str, dict | None]] = []
        self.result = result
        self.callbacks: list = []

    def call_async(self, method, params=None, callback=None, timeout_ms=30000):
        self.calls.append((method, params))
        if callback is not None:
            if self.result is not None:
                callback(dict(self.result), None)
            else:
                self.callbacks.append(callback)
        return len(self.calls)


def make_cache(client) -> InfoCache:
    cache = InfoCache(client, interval_ms=60000)
    cache.stop()  # test gọi rotate_next() thủ công, không cần timer thật
    return cache


def test_refresh_all_merges_snapshot(qapp) -> None:
    client = FakeClient(ALL_RESULT)
    cache = make_cache(client)

    cache.refresh_all()

    assert client.calls == [("get_basic_info", None)]
    assert cache.snapshot()["os"] == "Windows 11 Pro"
    assert cache.snapshot()["on_ac"] is True
    assert not cache.is_busy()


def test_rotation_measures_exactly_one_field_per_tick(qapp) -> None:
    client = FakeClient({"os": "Windows 11"})
    cache = make_cache(client)

    for _ in range(3):
        cache.rotate_next()

    assert client.calls == [
        ("get_info_field", {"key": "os"}),
        ("get_info_field", {"key": "cpu"}),
        ("get_info_field", {"key": "ram"}),
    ]
    # Mỗi tick chỉ sinh đúng một request; callback trả lời ngay nên hết tick khác.
    assert cache.is_busy() is False


def test_rotation_skips_tick_while_request_inflight(qapp) -> None:
    client = FakeClient()  # không trả lời ngay
    cache = make_cache(client)

    cache.rotate_next()
    assert len(client.calls) == 1
    cache.rotate_next()  # vẫn còn request cũ -> bỏ tick này
    assert len(client.calls) == 1

    client.callbacks.pop()(None, None)
    cache.rotate_next()
    assert client.calls[-1] == ("get_info_field", {"key": INFO_FIELDS[1]})


def test_refresh_all_queues_callback_when_already_busy(qapp) -> None:
    client = FakeClient()
    cache = make_cache(client)
    seen: list[dict] = []

    cache.refresh_all(callback=lambda snap, err: seen.append(snap))
    cache.refresh_all(callback=lambda snap, err: seen.append(snap))
    assert len(client.calls) == 1  # không đo trùng

    client.callbacks.pop()(dict(ALL_RESULT), None)
    assert len(seen) == 2
    assert seen[0]["os"] == "Windows 11 Pro"
    assert not cache.is_busy()


def test_preflight_view_derives_ready_and_warnings(qapp) -> None:
    client = FakeClient(ALL_RESULT)
    cache = make_cache(client)
    cache.refresh_all()

    view = cache.preflight_view()
    assert view["ready"] is True
    assert view["warnings"] == []

    cache.set_local("on_ac", False)
    cache.set_local("safe_mode", True)
    view = cache.preflight_view()
    assert view["ready"] is False
    assert any("pin" in w for w in view["warnings"])
    assert any("an toàn" in w for w in view["warnings"])


def test_preflight_khong_nhac_quyen_admin(qapp) -> None:
    client = FakeClient(ALL_RESULT)
    cache = make_cache(client)
    cache.refresh_all()

    cache.set_local("is_admin", False)
    view = cache.preflight_view()
    assert view["ready"] is True
    assert view["warnings"] == []


def test_set_local_updates_snapshot_without_rpc(qapp) -> None:
    client = FakeClient()
    cache = make_cache(client)

    cache.set_local("safe_mode", True)

    assert cache.snapshot()["safe_mode"] is True
    assert client.calls == []
