"""Trang So sánh: chọn nhiều run, gọi compare, hiển thị lưới và chênh lệch."""

from __future__ import annotations

from typing import Any

from PySide6.QtCore import Qt
from PySide6.QtGui import QColor, QFont
from PySide6.QtWidgets import (
    QAbstractItemView,
    QFrame,
    QHBoxLayout,
    QHeaderView,
    QLabel,
    QMessageBox,
    QPushButton,
    QSplitter,
    QTableWidget,
    QTableWidgetItem,
    QVBoxLayout,
    QWidget,
)

from frontend.ipc.client import BenchmarkClient


COMPONENTS = ["overall", "CPU", "GPU", "RAM", "Storage", "Sustained", "System"]


class ComparePage(QWidget):
    """So sánh nhiều lần chạy benchmark."""

    def __init__(self, client: BenchmarkClient, parent: QWidget | None = None):
        super().__init__(parent)
        self.client = client
        self._runs: list[dict] = []
        self._build_ui()

    def _build_ui(self) -> None:
        root = QVBoxLayout(self)
        root.setContentsMargins(24, 24, 24, 24)
        root.setSpacing(12)

        title = QLabel("So sánh")
        f = QFont()
        f.setPointSize(22)
        f.setBold(True)
        title.setFont(f)
        root.addWidget(title)

        self.lbl_hint = QLabel(
            "Chọn 2 hoặc nhiều lần chạy ở bảng bên trái, sau đó bấm 'So sánh'.\n"
            "Lưu ý: backend trả kết quả theo thứ tự baseline, KHÔNG theo thứ tự bạn chọn."
        )
        self.lbl_hint.setWordWrap(True)
        self.lbl_hint.setStyleSheet("color: #aaaaaa;")
        root.addWidget(self.lbl_hint)

        actions = QHBoxLayout()
        self.btn_refresh = QPushButton("Tải danh sách")
        self.btn_refresh.clicked.connect(self.refresh_runs)
        self.btn_compare = QPushButton("So sánh")
        self.btn_compare.clicked.connect(self.compare_selected)
        self.btn_clear = QPushButton("Bỏ chọn")
        self.btn_clear.clicked.connect(self.clear_selection)
        for b in (self.btn_refresh, self.btn_compare, self.btn_clear):
            actions.addWidget(b)
        actions.addStretch(1)
        root.addLayout(actions)

        splitter = QSplitter(Qt.Orientation.Horizontal)

        left = QFrame()
        left.setObjectName("card")
        lv = QVBoxLayout(left)
        lv.addWidget(QLabel("Danh sách lần chạy"))
        self.run_table = QTableWidget(0, 4)
        self.run_table.setHorizontalHeaderLabels(["Run ID", "Thời gian", "Chế độ", "Overall"])
        self.run_table.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        self.run_table.setSelectionMode(QAbstractItemView.SelectionMode.MultiSelection)
        self.run_table.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        self.run_table.horizontalHeader().setSectionResizeMode(QHeaderView.ResizeMode.Stretch)
        self.run_table.verticalHeader().setVisible(False)
        lv.addWidget(self.run_table)
        splitter.addWidget(left)

        right = QFrame()
        right.setObjectName("card")
        rv = QVBoxLayout(right)
        rv.addWidget(QLabel("Lưới so sánh (component × run)"))
        self.compare_table = QTableWidget(0, 0)
        self.compare_table.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        self.compare_table.horizontalHeader().setSectionResizeMode(QHeaderView.ResizeMode.Stretch)
        self.compare_table.verticalHeader().setVisible(True)
        rv.addWidget(self.compare_table)
        splitter.addWidget(right)
        splitter.setSizes([420, 700])
        root.addWidget(splitter, 1)

    def on_activated(self) -> None:
        self.refresh_runs()

    def clear_selection(self) -> None:
        self.run_table.clearSelection()
        self.compare_table.clear()
        self.compare_table.setRowCount(0)
        self.compare_table.setColumnCount(0)

    def refresh_runs(self) -> None:
        try:
            data = self.client.call("list_runs", timeout_ms=10000)
        except Exception as exc:  # noqa: BLE001
            self._runs = []
            self.clear_selection()
            self.run_table.setRowCount(0)
            self.lbl_hint.setText(
                f"Không tải được danh sách run: {exc}\n"
                "Backend trả kết quả theo thứ tự baseline, không theo thứ tự chọn."
            )
            return
        runs = data.get("runs", []) if isinstance(data, dict) else []
        self._runs = [r for r in runs if isinstance(r, dict)]
        # Refresh luôn xóa lựa chọn/bảng cũ, tránh so sánh số cũ với run mới.
        self.clear_selection()
        self.lbl_hint.setText(
            "Chọn 2 hoặc nhiều lần chạy ở bảng bên trái, sau đó bấm 'So sánh'.\n"
            "Lưu ý: backend trả kết quả theo thứ tự baseline, KHÔNG theo thứ tự bạn chọn."
        )
        self.run_table.setRowCount(len(self._runs))
        for i, run in enumerate(self._runs):
            vals = [
                run.get("run_id", ""),
                run.get("timestamp", ""),
                run.get("mode", ""),
                run.get("overall", ""),
            ]
            for c, v in enumerate(vals):
                item = QTableWidgetItem(str(v))
                if c == 0:
                    item.setData(Qt.ItemDataRole.UserRole, run.get("run_id"))
                self.run_table.setItem(i, c, item)

    def compare_selected(self) -> None:
        selected = self.run_table.selectionModel().selectedRows() if self.run_table.selectionModel() else []
        run_ids: list[str] = []
        for idx in selected:
            row = idx.row()
            item = self.run_table.item(row, 0)
            if item:
                rid = item.data(Qt.ItemDataRole.UserRole) or item.text()
                if rid:
                    run_ids.append(str(rid))
        if len(run_ids) < 2:
            QMessageBox.information(self, "Chọn run", "Hãy chọn ít nhất 2 lần chạy để so sánh.")
            return
        try:
            data = self.client.call("compare", {"run_ids": run_ids}, timeout_ms=15000)
        except Exception as exc:  # noqa: BLE001
            self.compare_table.clear()
            self.compare_table.setRowCount(0)
            self.compare_table.setColumnCount(0)
            QMessageBox.warning(self, "Lỗi", f"Không so sánh được: {exc}")
            return
        runs = data.get("runs", []) if isinstance(data, dict) else []
        runs = [r for r in runs if isinstance(r, dict)]
        if not runs:
            self.compare_table.clear()
            self.compare_table.setRowCount(0)
            self.compare_table.setColumnCount(0)
            QMessageBox.information(self, "Không có dữ liệu", "Backend không trả về dữ liệu so sánh.")
            return
        self._populate_compare(runs)

    def _populate_compare(self, runs: list[dict[str, Any]]) -> None:
        cols = len(runs)
        self.compare_table.clear()
        self.compare_table.setColumnCount(cols)
        self.compare_table.setRowCount(len(COMPONENTS) + 1)
        headers = []
        for r in runs:
            rid = str(r.get("run_id", ""))[-8:]
            mode = str(r.get("mode", ""))
            headers.append(f"{rid}\n{mode}")
        self.compare_table.setHorizontalHeaderLabels(headers)
        self.compare_table.setVerticalHeaderLabels([*COMPONENTS, "Chênh lệch vs đầu"])

        base_scores = runs[0].get("scores", {}) if isinstance(runs[0].get("scores"), dict) else {}
        for r_idx, comp in enumerate(COMPONENTS):
            for c_idx, run in enumerate(runs):
                scores = run.get("scores", {}) if isinstance(run.get("scores"), dict) else {}
                val = scores.get(comp)
                txt = "" if val is None else f"{float(val):.1f}" if _is_number(val) else str(val)
                item = QTableWidgetItem(txt)
                item.setTextAlignment(Qt.AlignmentFlag.AlignCenter)
                self.compare_table.setItem(r_idx, c_idx, item)

        # Hàng chênh lệch % so với run đầu (overall)
        base_overall = _to_float(base_scores.get("overall"))
        for c_idx, run in enumerate(runs):
            scores = run.get("scores", {}) if isinstance(run.get("scores"), dict) else {}
            val = _to_float(scores.get("overall"))
            if base_overall is None or val is None or base_overall == 0:
                txt = "-"
                delta = 0.0
            else:
                delta = (val - base_overall) / base_overall * 100.0
                txt = f"{delta:+.1f}%"
            item = QTableWidgetItem(txt)
            item.setTextAlignment(Qt.AlignmentFlag.AlignCenter)
            if c_idx > 0:
                if delta > 0.5:
                    item.setForeground(QColor("#2ecc71"))
                elif delta < -0.5:
                    item.setForeground(QColor("#e74c3c"))
            self.compare_table.setItem(len(COMPONENTS), c_idx, item)


def _is_number(v: Any) -> bool:
    try:
        float(v)
        return True
    except Exception:
        return False


def _to_float(v: Any) -> float | None:
    try:
        if v is None:
            return None
        return float(v)
    except Exception:
        return None
