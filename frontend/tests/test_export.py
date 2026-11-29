"""Test xuất CSV/HTML/PDF (nội dung Unicode và cảnh báo, không chỉ magic byte)."""

from __future__ import annotations

import re
from pathlib import Path
import sys

PROJECT_ROOT = Path(__file__).resolve().parents[2]
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from frontend.utils.export import export_csv, export_html, export_pdf  # noqa: E402


WARNING = "Nhiệt độ CPU cao trong bài test sustained"
METRIC_WITH_PUNCT = "Quét (I/O) \\ nhanh"


def sample_results() -> dict:
    return {
        "run_id": "run_test_001",
        "timestamp": "2026-06-28T10:00:00Z",
        "mode": "quick",
        "scores": {
            "overall": 7.25,
            "CPU": 7.5,
            "GPU": 6.8,
            "RAM": 7.0,
            "Storage": 8.0,
            "Sustained": 6.5,
            "System": 7.7,
        },
        "metrics": {
            "CPU": [
                {"name": "Single-core", "value": 1500, "unit": "pts", "score": 7.4},
                {"name": METRIC_WITH_PUNCT, "value": 8200, "unit": "pts", "score": 7.6},
            ],
            "RAM": [
                {"name": "Băng thông (GB/s)", "value": 25.6, "unit": "GB/s", "score": 7.0},
            ],
        },
        "timings": {"CPU": 12.3, "RAM": 5.1},
        "warnings": [WARNING],
    }


def pdf_texts(data: bytes) -> list[str]:
    """Giải mã mọi PDF hex string <...> Tj thành text UTF-16BE."""
    result: list[str] = []
    for hex_str in re.findall(rb"<([0-9A-Fa-f]+)>\s*Tj", data):
        raw = bytes.fromhex(hex_str.decode("ascii"))
        if raw.startswith(b"\xfe\xff"):
            result.append(raw[2:].decode("utf-16-be", errors="replace"))
        else:
            result.append(raw.decode("latin-1", errors="replace"))
    return result


def test_export_csv(tmp_path: Path) -> None:
    out = tmp_path / "report.csv"
    assert export_csv(sample_results(), out) is True
    content = out.read_text(encoding="utf-8-sig")
    assert "run_test_001" in content
    assert METRIC_WITH_PUNCT in content
    assert "Cảnh báo" in content
    assert WARNING in content
    assert "Điểm overall (0–10)" in content


def test_export_html(tmp_path: Path) -> None:
    out = tmp_path / "report.html"
    assert export_html(sample_results(), out) is True
    content = out.read_text(encoding="utf-8")
    assert "<!doctype html>" in content.lower()
    assert "run_test_001" in content
    assert "Báo cáo Rate UR PC" in content
    assert "Điểm (0–10)" in content
    assert "/10" in content
    assert "Quét (I/O) \\ nhanh" in content
    assert "Cảnh báo" in content
    assert WARNING in content


def test_export_pdf(tmp_path: Path) -> None:
    out = tmp_path / "report.pdf"
    assert export_pdf(sample_results(), out) is True
    data = out.read_bytes()
    assert data.startswith(b"%PDF")
    assert len(data) > 200

    texts = pdf_texts(data)
    assert texts, "PDF phải có ít nhất một hex string"
    joined = "\n".join(texts)
    # Unicode tiếng Việt phải sống sau khi encode/decode.
    assert "BÁO CÁO RATE UR PC" in joined
    assert "Thời gian" in joined
    assert "Cảnh báo" in joined
    assert WARNING in joined
    assert METRIC_WITH_PUNCT in joined
    # Hex string không được chứa escape \( \) \\ (chỉ chữ số hex).
    tj_hex = re.findall(rb"<([^>]*)>\s*Tj", data)
    assert tj_hex
    assert all(re.fullmatch(rb"[0-9A-Fa-f]+", h) and len(h) % 2 == 0 for h in tj_hex)
    assert b"\\(" not in data and b"\\)" not in data and b"\\\\" not in data


def test_export_pdf_keeps_all_metrics_and_warnings(tmp_path: Path) -> None:
    results = sample_results()
    results["metrics"] = {
        "CPU": [
            {"name": f"metric-{i:03d}", "value": i, "unit": "pts", "score": 7.0}
            for i in range(70)  # > 45: từng cắt cứng trước đây
        ]
    }
    results["warnings"] = [
        f"WARN-{i:02d}-Nhiệt độ cao bất thường" for i in range(15)  # > 10
    ] + ["CẢNH_BÁO_DÀI_RẤT_DÀI " + "nội dung dài " * 30]
    out = tmp_path / "long.pdf"
    assert export_pdf(results, out) is True

    joined = "\n".join(pdf_texts(out.read_bytes()))
    for i in range(70):
        assert f"metric-{i:03d}" in joined
    for i in range(15):
        assert f"WARN-{i:02d}" in joined
    assert "CẢNH_BÁO_DÀI_RẤT_DÀI" in joined
    assert "Cảnh báo" in joined
