"""Trang Kết quả: điểm tổng, breakdown, bảng chi tiết, export, histogram."""

from __future__ import annotations

import os
from pathlib import Path
from typing import Any

from PySide6.QtCore import Qt
from PySide6.QtGui import QColor, QFont
from PySide6.QtWidgets import (
    QFileDialog,
    QFrame,
    QGridLayout,
    QHBoxLayout,
    QHeaderView,
    QLabel,
    QMessageBox,
    QPushButton,
    QScrollArea,
    QSplitter,
    QTableWidget,
    QTableWidgetItem,
    QVBoxLayout,
    QWidget,
)

from frontend.ipc.client import BenchmarkClient
from frontend.ui.widgets.charts import BarChartWidget, HistogramWidget, RadarChartWidget
from frontend.utils.export import export_csv, export_html, export_pdf


COMPONENTS = ["CPU", "GPU", "RAM", "Storage", "Sustained", "System"]


def _score_color(score: float) -> str:
    if score < 4:
        return "#e74c3c"
    if score <= 7:
        return "#f1c40f"
    return "#2ecc71"


class ResultsPage(QWidget):
    """Hiển thị kết quả benchmark."""

    def __init__(self, client: BenchmarkClient, parent: QWidget | None = None):
        super().__init__(parent)
        self.client = client
        self._results: dict | None = None
        self._baseline_overalls: list[float] = []
        self._build_ui()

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

        header = QHBoxLayout()
        title = QLabel("Kết quả")
        f = QFont()
        f.setPointSize(22)
        f.setBold(True)
        title.setFont(f)
        header.addWidget(title)
        header.addStretch(1)
        self.btn_refresh = QPushButton("Làm mới")
        self.btn_refresh.clicked.connect(self.refresh_results)
        self.btn_compare_baseline = QPushButton("So sánh với baseline trước đó")
        self.btn_compare_baseline.clicked.connect(self.compare_with_baseline)
        self.btn_csv = QPushButton("Export CSV")
        self.btn_csv.clicked.connect(lambda: self.export("csv"))
        self.btn_html = QPushButton("Export HTML")
        self.btn_html.clicked.connect(lambda: self.export("html"))
        self.btn_pdf = QPushButton("Export PDF")
        self.btn_pdf.clicked.connect(lambda: self.export("pdf"))
        for b in (self.btn_refresh, self.btn_compare_baseline, self.btn_csv, self.btn_html, self.btn_pdf):
            header.addWidget(b)
        root.addLayout(header)

        # Score summary
        summary = QFrame()
        summary.setObjectName("card")
        sh = QHBoxLayout(summary)
        sh.setContentsMargins(18, 16, 18, 16)
        left = QVBoxLayout()
        self.lbl_overall_title = QLabel("Điểm tổng")
        self.lbl_overall_title.setStyleSheet("color: #bbbbbb;")
        left.addWidget(self.lbl_overall_title)
        self.lbl_overall = QLabel("--")
        of = QFont()
        of.setPointSize(48)
        of.setBold(True)
        self.lbl_overall.setFont(of)
        left.addWidget(self.lbl_overall)
        self.lbl_meta = QLabel("Chưa có dữ liệu")
        self.lbl_meta.setStyleSheet("color: #aaaaaa;")
        self.lbl_meta.setWordWrap(True)
        left.addWidget(self.lbl_meta)
        sh.addLayout(left, 1)

        self.bar_chart = BarChartWidget(horizontal=False)
        self.bar_chart.setMinimumHeight(220)
        sh.addWidget(self.bar_chart, 2)
        root.addWidget(summary)

        # Charts row
        charts_row = QHBoxLayout()
        radar_card = QFrame()
        radar_card.setObjectName("card")
        rv = QVBoxLayout(radar_card)
        rv.addWidget(QLabel("Radar thành phần"))
        self.radar_chart = RadarChartWidget()
        rv.addWidget(self.radar_chart)
        charts_row.addWidget(radar_card, 1)

        hist_card = QFrame()
        hist_card.setObjectName("card")
        hv = QVBoxLayout(hist_card)
        hv.addWidget(QLabel("Phân bố so với baseline"))
        self.hist_chart = HistogramWidget()
        hv.addWidget(self.hist_chart)
        charts_row.addWidget(hist_card, 1)
        root.addLayout(charts_row)

        # Detail table
        table_card = QFrame()
        table_card.setObjectName("card")
        tv = QVBoxLayout(table_card)
        tv.addWidget(QLabel("Chi tiết bài test con"))
        self.table = QTableWidget(0, 5)
        self.table.setHorizontalHeaderLabels(["Thành phần", "Tên bài test", "Giá trị thô", "Đơn vị", "Điểm"])
        self.table.horizontalHeader().setSectionResizeMode(QHeaderView.ResizeMode.Stretch)
        self.table.verticalHeader().setVisible(False)
        self.table.setEditTriggers(QTableWidget.EditTrigger.NoEditTriggers)
        self.table.setAlternatingRowColors(True)
        tv.addWidget(self.table)
        root.addWidget(table_card, 1)

    def on_activated(self) -> None:
        self.refresh_results()

    def _clear_results(self, message: str) -> None:
        """Xóa sạch dữ liệu/bảng/màu cũ; không để lại số của run trước."""
        self._results = None
        self._baseline_overalls = []
        self.lbl_overall.setText("--")
        self.lbl_overall.setStyleSheet("color: #dddddd;")
        self.lbl_meta.setText(message)
        self.table.setRowCount(0)
        self.table.clearContents()
        self.bar_chart.set_data({}, title="Điểm thành phần")
        self.radar_chart.set_data({})
        self.hist_chart.set_data([], None, title="Phân bố overall baseline")

    def refresh_results(self) -> None:
        try:
            res = self.client.call("get_results", timeout_ms=15000)
        except Exception as exc:  # noqa: BLE001
            self._clear_results(f"Không lấy được kết quả: {exc}")
            return
        if not isinstance(res, dict) or not res:
            self._clear_results("Chưa có kết quả benchmark.")
            return
        self._results = res
        self._render_results(res)

    def _render_results(self, res: dict[str, Any]) -> None:
        scores = res.get("scores", {}) if isinstance(res.get("scores"), dict) else {}
        overall = _to_float(scores.get("overall"))
        if overall is None:
            self.lbl_overall.setText("--")
            self.lbl_overall.setStyleSheet("color: #dddddd;")
        else:
            self.lbl_overall.setText(f"{overall:.1f}/10")
            self.lbl_overall.setStyleSheet(f"color: {_score_color(overall)};")
        run_id = res.get("run_id", "-")
        ts = res.get("timestamp", "-")
        mode = res.get("mode", "-")
        self.lbl_meta.setText(f"Run: {run_id} | Chế độ: {mode} | Thời gian: {ts}")

        # Không ép điểm malformed thành 0.0: bỏ qua giá trị không parse được.
        comp_scores = {
            k: val
            for k in COMPONENTS
            if (val := _to_float(scores.get(k))) is not None
        }
        self.bar_chart.set_data(comp_scores, max_value=10, title="Điểm thành phần")
        self.radar_chart.set_data(comp_scores, max_value=10)
        self.hist_chart.set_data(self._baseline_overalls, highlight=overall, title="Phân bố overall baseline")

        # Table
        metrics = res.get("metrics", {}) if isinstance(res.get("metrics"), dict) else {}
        rows: list[list[str]] = []
        for comp, items in metrics.items():
            if not isinstance(items, list):
                continue
            for it in items:
                if not isinstance(it, dict):
                    continue
                rows.append([
                    str(comp),
                    str(it.get("name", "")),
                    str(it.get("value", "")),
                    str(it.get("unit", "")),
                    str(it.get("score", "")),
                ])
        self.table.setRowCount(len(rows))
        for r, row in enumerate(rows):
            for c, val in enumerate(row):
                item = QTableWidgetItem(val)
                if c == 4:
                    sc = _to_float(val)
                    if sc is not None:
                        item.setForeground(QColor(_score_color(sc)))
                self.table.setItem(r, c, item)

    def compare_with_baseline(self) -> None:
        """Lấy lịch sử run để vẽ histogram baseline."""
        try:
            data = self.client.call("list_runs", timeout_ms=15000)
        except Exception as exc:  # noqa: BLE001
            self._baseline_overalls = []
            overall = None
            if self._results:
                scores = self._results.get("scores", {}) if isinstance(self._results.get("scores"), dict) else {}
                overall = _to_float(scores.get("overall"))
            self.hist_chart.set_data([], overall, title="Phân bố overall baseline")
            QMessageBox.warning(self, "Lỗi", f"Không lấy được baseline: {exc}")
            return
        runs = data.get("runs", []) if isinstance(data, dict) else []
        vals: list[float] = []
        for r in runs:
            if not isinstance(r, dict):
                continue
            v = _to_float(r.get("overall"))
            if v is not None:
                vals.append(v)
        self._baseline_overalls = vals
        overall = None
        if self._results:
            scores = self._results.get("scores", {}) if isinstance(self._results.get("scores"), dict) else {}
            overall = _to_float(scores.get("overall"))
        self.hist_chart.set_data(self._baseline_overalls, highlight=overall, title="Phân bố overall baseline")
        if not vals:
            QMessageBox.information(self, "Baseline", "Chưa có dữ liệu baseline để so sánh.")

    def export(self, kind: str) -> None:
        if not self._results:
            QMessageBox.information(self, "Chưa có dữ liệu", "Hãy chạy benchmark hoặc làm mới kết quả trước khi export.")
            return
        filters = {
            "csv": "CSV (*.csv)",
            "html": "HTML (*.html)",
            "pdf": "PDF (*.pdf)",
        }
        default_name = f"rate-ur-pc-{self._results.get('run_id', 'result')}.{kind}"
        path, _ = QFileDialog.getSaveFileName(self, "Xuất báo cáo", default_name, filters.get(kind, "*.*"))
        if not path:
            return
        try:
            if kind == "csv":
                ok = export_csv(self._results, path)
            elif kind == "html":
                ok = export_html(self._results, path)
            elif kind == "pdf":
                ok = export_pdf(self._results, path)
            else:
                ok = False
            if ok:
                QMessageBox.information(self, "Thành công", f"Đã xuất báo cáo: {path}")
            else:
                QMessageBox.warning(self, "Thất bại", "Không xuất được báo cáo.")
        except Exception as exc:  # noqa: BLE001
            QMessageBox.critical(self, "Lỗi export", str(exc))


def _to_float(v: Any) -> float | None:
    try:
        if v is None:
            return None
        return float(v)
    except Exception:
        return None
