"""Test parse JSON-RPC response/notification (logic thuần, không cần Qt)."""

from __future__ import annotations

import json


def parse_jsonrpc_line(line: str) -> dict | None:
    """Hàm parse tối giản giống logic client: trả về dict hoặc None."""
    text = line.strip()
    if not text:
        return None
    try:
        msg = json.loads(text)
    except json.JSONDecodeError:
        return None
    return msg if isinstance(msg, dict) else None


def classify_message(msg: dict) -> str:
    """Khớp với frontend.ipc.client.classify_jsonrpc."""
    if not isinstance(msg, dict):
        return "unknown"
    has_id = "id" in msg
    if has_id and ("result" in msg or "error" in msg):
        return "response"
    if "method" in msg and not has_id:
        return "notification"
    if "method" in msg and has_id:
        return "request"
    return "unknown"


def test_parse_valid_response() -> None:
    line = '{"jsonrpc":"2.0","id":1,"result":{"ok":true}}'
    msg = parse_jsonrpc_line(line)
    assert msg is not None
    assert classify_message(msg) == "response"
    assert msg["id"] == 1
    assert msg["result"]["ok"] is True


def test_parse_error_response() -> None:
    line = '{"jsonrpc":"2.0","id":2,"error":{"code":-32000,"message":"fail"}}'
    msg = parse_jsonrpc_line(line)
    assert msg is not None
    assert classify_message(msg) == "response"
    assert msg["error"]["code"] == -32000


def test_parse_progress_notification() -> None:
    line = '{"jsonrpc":"2.0","method":"progress","params":{"run_id":"r1","test":"CPU","status":"running","progress":0.5,"message":"ok"}}'
    msg = parse_jsonrpc_line(line)
    assert msg is not None
    assert classify_message(msg) == "notification"
    assert msg["params"]["progress"] == 0.5


def test_parse_invalid_json() -> None:
    assert parse_jsonrpc_line("not-json") is None
    assert parse_jsonrpc_line("{broken") is None
    assert parse_jsonrpc_line("") is None


def test_parse_non_object_json() -> None:
    assert parse_jsonrpc_line("[1,2,3]") is None
    assert parse_jsonrpc_line('"hello"') is None


def test_response_with_string_or_null_id() -> None:
    assert classify_message({"jsonrpc": "2.0", "id": "abc", "result": {"ok": True}}) == "response"
    assert classify_message({"jsonrpc": "2.0", "id": None, "error": {"code": -32600}}) == "response"


def test_id_without_result_or_error_is_not_response() -> None:
    # Notification/request không được đi vào pending dù có id.
    assert classify_message({"jsonrpc": "2.0", "method": "progress", "id": 7}) == "request"
    assert classify_message({"jsonrpc": "2.0", "id": 7}) == "unknown"
    assert classify_message({"jsonrpc": "2.0", "method": "progress"}) == "notification"
