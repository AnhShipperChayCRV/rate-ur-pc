"""Xuất kết quả benchmark ra CSV, HTML, PDF.

PDF được tự viết bằng cú pháp PDF tối giản (nhiều trang, hex string
UTF-16BE để giữ tiếng Việt), không dùng reportlab. CSV/HTML dùng thư viện
chuẩn.
"""

from __future__ import annotations

import csv
import html
import io
from pathlib import Path
from typing import Any


def _as_dict(results: Any) -> dict:
    if isinstance(results, dict):
        return results
    raise TypeError("results phải là dict")


def _safe_text(value: Any) -> str:
    if value is None:
        return ""
    return str(value)


def _flatten_metrics(results: dict) -> list[dict[str, Any]]:
    rows: list[dict[str, Any]] = []
    metrics = results.get("metrics", {})
    if not isinstance(metrics, dict):
        return rows
    for component, items in metrics.items():
        if not isinstance(items, list):
            continue
        for item in items:
            if not isinstance(item, dict):
                continue
            rows.append(
                {
                    "component": component,
                    "name": _safe_text(item.get("name")),
                    "value": item.get("value", ""),
                    "unit": _safe_text(item.get("unit")),
                    "score": item.get("score", ""),
                }
            )
    return rows


def export_csv(results: dict, path: str | Path) -> bool:
    """Xuất kết quả ra CSV. Trả về True nếu thành công."""
    data = _as_dict(results)
    out = Path(path)
    out.parent.mkdir(parents=True, exist_ok=True)
    rows = _flatten_metrics(data)

    with out.open("w", encoding="utf-8-sig", newline="") as f:
        writer = csv.writer(f)
        writer.writerow(["Thông tin", "Giá trị"])
        writer.writerow(["Run ID", _safe_text(data.get("run_id"))])
        writer.writerow(["Thời gian", _safe_text(data.get("timestamp"))])
        writer.writerow(["Chế độ", _safe_text(data.get("mode"))])
        scores = data.get("scores", {}) if isinstance(data.get("scores"), dict) else {}
        for k in ["overall", "CPU", "GPU", "RAM", "Storage", "Sustained", "System"]:
            if k in scores:
                writer.writerow([f"Điểm {k} (0–10)", scores.get(k, "")])
        writer.writerow([])
        writer.writerow(["Thành phần", "Tên bài test", "Giá trị thô", "Đơn vị", "Điểm"])
        for row in rows:
            writer.writerow([row["component"], row["name"], row["value"], row["unit"], row["score"]])
        warnings = data.get("warnings", [])
        if isinstance(warnings, list) and warnings:
            writer.writerow([])
            writer.writerow(["Cảnh báo"])
            for w in warnings:
                writer.writerow([_safe_text(w)])
    return out.exists() and out.stat().st_size > 0


def _score_badge(score: Any) -> str:
    try:
        s = float(score)
    except Exception:
        return "#95a5a6"
    if s < 4:
        return "#e74c3c"
    if s <= 7:
        return "#f1c40f"
    return "#2ecc71"


def export_html(results: dict, path: str | Path) -> bool:
    """Xuất kết quả ra HTML độc lập, dark theme."""
    data = _as_dict(results)
    out = Path(path)
    out.parent.mkdir(parents=True, exist_ok=True)
    scores = data.get("scores", {}) if isinstance(data.get("scores"), dict) else {}
    metrics_rows = _flatten_metrics(data)
    warnings = data.get("warnings", []) if isinstance(data.get("warnings"), list) else []

    def esc(v: Any) -> str:
        return html.escape(_safe_text(v))

    rows_html = "".join(
        "<tr>"
        f"<td>{esc(r['component'])}</td><td>{esc(r['name'])}</td>"
        f"<td>{esc(r['value'])}</td><td>{esc(r['unit'])}</td><td>{esc(r['score'])}</td>"
        "</tr>"
        for r in metrics_rows
    )
    score_cards = "".join(
        f"<div class='card'><div class='k'>{esc(k)}</div><div class='v' style='color:{_score_badge(scores.get(k))}'>{esc(scores.get(k))}/10</div></div>"
        for k in ["overall", "CPU", "GPU", "RAM", "Storage", "Sustained", "System"]
        if k in scores
    )
    warn_html = "".join(f"<li>{esc(w)}</li>" for w in warnings)

    doc = f"""<!doctype html>
<html lang="vi"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">
<title>Báo cáo benchmark</title>
<style>
body{{font-family:Segoe UI,Arial,sans-serif;background:#121212;color:#eee;margin:24px}}
.card{{display:inline-block;background:#1e1e1e;border:1px solid #333;border-radius:10px;padding:12px 16px;margin:6px;min-width:110px}}
.k{{font-size:12px;color:#bbb}} .v{{font-size:28px;font-weight:700}}
table{{border-collapse:collapse;width:100%;margin-top:16px;background:#1a1a1a}}
th,td{{border:1px solid #333;padding:8px;text-align:left;font-size:13px}}
th{{background:#252525}} h1,h2{{margin:0 0 10px 0}} .meta{{color:#bbb;margin-bottom:16px}}
.warn{{background:#2a1a1a;border:1px solid #663333;padding:12px;border-radius:8px}}
</style></head><body>
<h1>Báo cáo Rate UR PC</h1>
<div class="meta">Run ID: {esc(data.get('run_id'))} | Thời gian: {esc(data.get('timestamp'))} | Chế độ: {esc(data.get('mode'))}</div>
<div>{score_cards}</div>
<h2>Chi tiết bài test</h2>
<table><thead><tr><th>Thành phần</th><th>Tên bài test</th><th>Giá trị thô</th><th>Đơn vị</th><th>Điểm (0–10)</th></tr></thead>
<tbody>{rows_html}</tbody></table>
{"<h2>Cảnh báo</h2><ul class='warn'>" + warn_html + "</ul>" if warn_html else ""}
</body></html>"""
    out.write_text(doc, encoding="utf-8")
    return out.exists() and out.stat().st_size > 0


# --- PDF tối giản tự viết, không phụ thuộc thư viện ngoài ---

# Trang A4; dùng để ước tính số ký tự mỗi dòng khi wrap.
_PDF_PAGE_WIDTH = 595


def _pdf_hex_string(text: str) -> str:
    """Tạo PDF hex string, mã hóa UTF-16BE (có BOM) để giữ tiếng Việt.

    Bên trong ``<...>`` chỉ có chữ số hex: KHÔNG escape ``\\``, ``(``, ``)``.
    """
    encoded = b"\xfe\xff" + text.encode("utf-16-be", errors="replace")
    return "<" + encoded.hex().upper() + ">"


def _pdf_text_line(x: int, y: int, size: int, text: str) -> str:
    return f"BT /F1 {size} Tf {x} {y} Td {_pdf_hex_string(text)} Tj ET"


def _wrap_pdf_text(text: str, size: int, x: int, indent: int = 0) -> list[str]:
    """Wrap theo chiều rộng trang; không cắt cứng/không mất ký tự."""
    max_chars = max(16, int((_PDF_PAGE_WIDTH - x - 50 - indent) / max(1.0, size * 0.52)))
    words = text.split()
    if not words:
        return [""]
    result: list[str] = []
    current = ""
    for word in words:
        candidate = f"{current} {word}" if current else word
        if len(candidate) <= max_chars:
            current = candidate
            continue
        if current:
            result.append(current)
            current = ""
        while len(word) > max_chars:
            result.append(word[:max_chars])
            word = word[max_chars:]
        current = word
    if current:
        result.append(current)
    return result


def export_pdf(results: dict, path: str | Path) -> bool:
    """Xuất báo cáo PDF nhiều trang (A4), đủ metric và đủ cảnh báo."""
    data = _as_dict(results)
    out = Path(path)
    out.parent.mkdir(parents=True, exist_ok=True)

    pages: list[list[str]] = []
    page: list[str] = []
    y = 800

    def new_page() -> None:
        nonlocal page, y
        if page:
            pages.append(page)
        page = []
        y = 800

    def add(text: str, size: int = 11, x: int = 50) -> None:
        nonlocal y
        for index, part in enumerate(_wrap_pdf_text(text, size, x)):
            if y < 60:
                new_page()
            page.append(_pdf_text_line(x if index == 0 else x + 10, y, size, part))
            y -= size + 6

    add("BÁO CÁO RATE UR PC", 20)
    add(f"Run ID: {_safe_text(data.get('run_id'))}", 10)
    add(f"Thời gian: {_safe_text(data.get('timestamp'))}", 10)
    add(f"Chế độ: {_safe_text(data.get('mode'))}", 10)
    y -= 6

    scores = data.get("scores", {}) if isinstance(data.get("scores"), dict) else {}
    add("Điểm thành phần", 14)
    for k in ["overall", "CPU", "GPU", "RAM", "Storage", "Sustained", "System"]:
        if k in scores:
            add(f"- {k}: {_safe_text(scores.get(k))}", 11, 60)
    y -= 4

    add("Chi tiết bài test", 14)
    # Không cắt 45 dòng và không cắt 110 ký tự: wrap + sang trang mới.
    for row in _flatten_metrics(data):
        txt = (
            f"{row['component']} | {row['name']} | "
            f"{row['value']} {row['unit']} | điểm {row['score']}"
        )
        add(txt, 9, 55)

    warnings = data.get("warnings", []) if isinstance(data.get("warnings"), list) else []
    if warnings:
        y -= 4
        add("Cảnh báo", 12)
        # Không cắt 10 warning: tất cả đều được ghi, kể cả khi phải thêm trang.
        for w in warnings:
            add(f"- {_safe_text(w)}", 9, 55)

    if page:
        pages.append(page)
    if not pages:
        pages.append([])

    num_pages = len(pages)
    page_ids = [3 + i for i in range(num_pages)]
    content_ids = [3 + num_pages + i for i in range(num_pages)]
    font_id = 3 + 2 * num_pages

    objects: list[bytes | None] = [None] * font_id
    objects[0] = b"<< /Type /Catalog /Pages 2 0 R >>"
    kids = " ".join(f"{pid} 0 R" for pid in page_ids)
    objects[1] = f"<< /Type /Pages /Kids [{kids}] /Count {num_pages} >>".encode("ascii")

    for i, lines in enumerate(pages):
        objects[page_ids[i] - 1] = (
            f"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 595 842] "
            f"/Contents {content_ids[i]} 0 R "
            f"/Resources << /Font << /F1 {font_id} 0 R >> >> >>"
        ).encode("ascii")

    for i, lines in enumerate(pages):
        stream = "\n".join(lines).encode("ascii")
        objects[content_ids[i] - 1] = (
            b"<< /Length " + str(len(stream)).encode("ascii") + b" >>\nstream\n"
            + stream + b"\nendstream"
        )
    # Helvetica là font chuẩn; nội dung hex UTF-16BE giữ nguyên tiếng Việt.
    objects[font_id - 1] = b"<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica >>"

    buf = io.BytesIO()
    buf.write(b"%PDF-1.4\n%\xe2\xe3\xcf\xd3\n")
    offsets = [0]
    for i, data_bytes in enumerate(objects, start=1):
        assert data_bytes is not None
        offsets.append(buf.tell())
        buf.write(f"{i} 0 obj\n".encode("ascii"))
        buf.write(data_bytes)
        buf.write(b"\nendobj\n")
    xref_pos = buf.tell()
    buf.write(f"xref\n0 {len(objects)+1}\n".encode("ascii"))
    buf.write(b"0000000000 65535 f \n")
    for off in offsets[1:]:
        buf.write(f"{off:010d} 00000 n \n".encode("ascii"))
    buf.write(
        f"trailer\n<< /Size {len(objects)+1} /Root 1 0 R >>\n"
        f"startxref\n{xref_pos}\n%%EOF\n".encode("ascii")
    )

    out.write_bytes(buf.getvalue())
    return out.exists() and out.stat().st_size > 0
