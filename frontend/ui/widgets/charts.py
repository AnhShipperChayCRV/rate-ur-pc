"""Widget biểu đồ tự vẽ bằng QPainter (không dùng thư viện ngoài).

Cung cấp: BarChartWidget, RadarChartWidget, HistogramWidget.
Tất cả đều hỗ trợ dark theme và tự co giãn theo kích thước widget.
"""

from __future__ import annotations

import math
from dataclasses import dataclass

from PySide6.QtCore import QPointF, QRectF, Qt
from PySide6.QtGui import QColor, QFont, QPainter, QPainterPath, QPen, QPolygonF
from PySide6.QtWidgets import QSizePolicy, QWidget


def _score_color(score: float) -> QColor:
    """Màu theo thang 0-10: đỏ <4, vàng 4-7, xanh >7."""
    if score < 4:
        return QColor("#e74c3c")
    if score <= 7:
        return QColor("#f1c40f")
    return QColor("#2ecc71")


@dataclass
class BarItem:
    label: str
    value: float
    color: QColor | None = None


class BarChartWidget(QWidget):
    """Biểu đồ cột ngang/đứng đơn giản."""

    def __init__(self, parent: QWidget | None = None, horizontal: bool = False):
        super().__init__(parent)
        self.horizontal = horizontal
        self._items: list[BarItem] = []
        self._max_value: float = 10.0
        self._title = ""
        self.setMinimumHeight(180)
        self.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Expanding)

    def set_data(self, data: dict[str, float] | list[BarItem], max_value: float = 10.0, title: str = "") -> None:
        items: list[BarItem] = []
        if isinstance(data, dict):
            for k, v in data.items():
                val = float(v) if v is not None else 0.0
                items.append(BarItem(label=str(k), value=val, color=_score_color(val)))
        else:
            items = list(data)
        self._items = items
        self._max_value = max(1.0, float(max_value))
        self._title = title
        self.update()

    def paintEvent(self, event) -> None:  # noqa: N802 - Qt API
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        rect = self.rect().adjusted(10, 10, -10, -10)
        p.fillRect(self.rect(), QColor("#1e1e1e"))

        if not self._items:
            p.setPen(QColor("#aaaaaa"))
            p.drawText(rect, Qt.AlignmentFlag.AlignCenter, "Không có dữ liệu")
            p.end()
            return

        title_h = 24 if self._title else 0
        if self._title:
            font = QFont(p.font())
            font.setBold(True)
            font.setPointSize(10)
            p.setFont(font)
            p.setPen(QColor("#e0e0e0"))
            p.drawText(QRectF(rect.left(), rect.top(), rect.width(), 20), Qt.AlignmentFlag.AlignLeft, self._title)

        area = QRectF(rect.left(), rect.top() + title_h, rect.width(), rect.height() - title_h)
        if self.horizontal:
            self._draw_horizontal(p, area)
        else:
            self._draw_vertical(p, area)
        p.end()

    def _draw_vertical(self, p: QPainter, area: QRectF) -> None:
        n = len(self._items)
        label_h = 28
        value_h = 18
        chart = QRectF(area.left(), area.top() + value_h, area.width(), area.height() - label_h - value_h)
        if chart.width() <= 0 or chart.height() <= 0:
            return

        # Lưới nền
        p.setPen(QPen(QColor("#333333"), 1))
        for i in range(5):
            y = chart.bottom() - chart.height() * i / 4
            p.drawLine(QPointF(chart.left(), y), QPointF(chart.right(), y))
            p.setPen(QColor("#777777"))
            p.drawText(QRectF(chart.left(), y - 10, 30, 12), Qt.AlignmentFlag.AlignLeft, f"{int(self._max_value * i / 4)}")
            p.setPen(QPen(QColor("#333333"), 1))

        gap = 8
        bar_w = max(12, (chart.width() - gap * (n + 1)) / n)
        for i, item in enumerate(self._items):
            x = chart.left() + gap + i * (bar_w + gap)
            h = chart.height() * max(0.0, min(item.value, self._max_value)) / self._max_value
            bar_rect = QRectF(x, chart.bottom() - h, bar_w, h)
            color = item.color or _score_color(item.value)
            p.setPen(Qt.PenStyle.NoPen)
            p.setBrush(color)
            p.drawRoundedRect(bar_rect, 4, 4)

            # Giá trị
            p.setPen(QColor("#e0e0e0"))
            font = QFont(p.font())
            font.setPointSize(8)
            font.setBold(True)
            p.setFont(font)
            p.drawText(QRectF(x - 4, bar_rect.top() - 18, bar_w + 8, 16), Qt.AlignmentFlag.AlignCenter, f"{item.value:.1f}")

            # Nhãn
            font.setBold(False)
            p.setFont(font)
            p.setPen(QColor("#cccccc"))
            label_rect = QRectF(x - 6, chart.bottom() + 4, bar_w + 12, label_h - 4)
            p.drawText(label_rect, Qt.AlignmentFlag.AlignHCenter | Qt.AlignmentFlag.AlignTop, item.label)

    def _draw_horizontal(self, p: QPainter, area: QRectF) -> None:
        n = len(self._items)
        label_w = 90
        value_w = 45
        chart = QRectF(area.left() + label_w, area.top(), area.width() - label_w - value_w, area.height())
        if chart.width() <= 0 or chart.height() <= 0:
            return
        gap = 6
        bar_h = max(10, (chart.height() - gap * (n + 1)) / n)
        for i, item in enumerate(self._items):
            y = chart.top() + gap + i * (bar_h + gap)
            w = chart.width() * max(0.0, min(item.value, self._max_value)) / self._max_value
            bar_rect = QRectF(chart.left(), y, w, bar_h)
            color = item.color or _score_color(item.value)
            p.setPen(Qt.PenStyle.NoPen)
            p.setBrush(color)
            p.drawRoundedRect(bar_rect, 3, 3)

            p.setPen(QColor("#cccccc"))
            font = QFont(p.font())
            font.setPointSize(8)
            p.setFont(font)
            p.drawText(QRectF(area.left(), y, label_w - 6, bar_h), Qt.AlignmentFlag.AlignVCenter | Qt.AlignmentFlag.AlignRight, item.label)
            p.setPen(QColor("#e0e0e0"))
            p.drawText(QRectF(chart.right() + 4, y, value_w - 4, bar_h), Qt.AlignmentFlag.AlignVCenter | Qt.AlignmentFlag.AlignLeft, f"{item.value:.1f}")


class RadarChartWidget(QWidget):
    """Biểu đồ radar cho các component điểm."""

    def __init__(self, parent: QWidget | None = None):
        super().__init__(parent)
        self._data: dict[str, float] = {}
        self._max_value = 10.0
        self.setMinimumHeight(260)
        self.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Expanding)

    def set_data(self, data: dict[str, float], max_value: float = 10.0) -> None:
        self._data = {str(k): float(v) if v is not None else 0.0 for k, v in data.items()}
        self._max_value = max(1.0, float(max_value))
        self.update()

    def paintEvent(self, event) -> None:  # noqa: N802
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        p.fillRect(self.rect(), QColor("#1e1e1e"))
        rect = self.rect().adjusted(16, 16, -16, -16)
        if len(self._data) < 3:
            p.setPen(QColor("#aaaaaa"))
            p.drawText(rect, Qt.AlignmentFlag.AlignCenter, "Cần ít nhất 3 thành phần để vẽ radar")
            p.end()
            return

        labels = list(self._data.keys())
        values = [max(0.0, min(self._max_value, self._data[k])) for k in labels]
        n = len(labels)
        cx = rect.center().x()
        cy = rect.center().y() + 5
        radius = min(rect.width(), rect.height()) / 2 - 30
        if radius <= 20:
            p.end()
            return

        # Lưới đa giác
        for level in range(1, 6):
            r = radius * level / 5
            poly = QPolygonF()
            for i in range(n):
                ang = -math.pi / 2 + 2 * math.pi * i / n
                poly.append(QPointF(cx + r * math.cos(ang), cy + r * math.sin(ang)))
            p.setPen(QPen(QColor("#3a3a3a"), 1))
            p.setBrush(Qt.BrushStyle.NoBrush)
            p.drawPolygon(poly)

        # Trục và nhãn
        font = QFont(p.font())
        font.setPointSize(8)
        p.setFont(font)
        for i, label in enumerate(labels):
            ang = -math.pi / 2 + 2 * math.pi * i / n
            px = cx + radius * math.cos(ang)
            py = cy + radius * math.sin(ang)
            p.setPen(QPen(QColor("#444444"), 1))
            p.drawLine(QPointF(cx, cy), QPointF(px, py))
            lx = cx + (radius + 18) * math.cos(ang)
            ly = cy + (radius + 18) * math.sin(ang)
            p.setPen(QColor("#dddddd"))
            text_rect = QRectF(lx - 35, ly - 10, 70, 20)
            p.drawText(text_rect, Qt.AlignmentFlag.AlignCenter, label)

        # Dữ liệu
        data_poly = QPolygonF()
        for i, v in enumerate(values):
            ang = -math.pi / 2 + 2 * math.pi * i / n
            r = radius * v / self._max_value
            data_poly.append(QPointF(cx + r * math.cos(ang), cy + r * math.sin(ang)))
        fill = QColor("#3498db")
        fill.setAlpha(90)
        p.setPen(QPen(QColor("#5dade2"), 2))
        p.setBrush(fill)
        p.drawPolygon(data_poly)
        for pt in data_poly:
            p.setBrush(QColor("#85c1e9"))
            p.setPen(Qt.PenStyle.NoPen)
            p.drawEllipse(pt, 3, 3)
        p.end()


class HistogramWidget(QWidget):
    """Histogram đơn giản so sánh điểm với baseline."""

    def __init__(self, parent: QWidget | None = None):
        super().__init__(parent)
        self._values: list[float] = []
        self._highlight: float | None = None
        self._bins = 10
        self._title = "Phân bố điểm"
        self.setMinimumHeight(180)
        self.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Expanding)

    def set_data(self, values: list[float], highlight: float | None = None, bins: int = 10, title: str = "Phân bố điểm") -> None:
        self._values = [float(v) for v in values if v is not None]
        self._highlight = float(highlight) if highlight is not None else None
        self._bins = max(3, int(bins))
        self._title = title
        self.update()

    def paintEvent(self, event) -> None:  # noqa: N802
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        p.fillRect(self.rect(), QColor("#1e1e1e"))
        rect = self.rect().adjusted(12, 12, -12, -12)

        p.setPen(QColor("#e0e0e0"))
        font = QFont(p.font())
        font.setBold(True)
        font.setPointSize(9)
        p.setFont(font)
        p.drawText(QRectF(rect.left(), rect.top(), rect.width(), 18), Qt.AlignmentFlag.AlignLeft, self._title)

        area = QRectF(rect.left(), rect.top() + 24, rect.width(), rect.height() - 24)
        if not self._values:
            p.setPen(QColor("#aaaaaa"))
            font.setBold(False)
            p.setFont(font)
            p.drawText(area, Qt.AlignmentFlag.AlignCenter, "Chưa có dữ liệu baseline")
            p.end()
            return

        lo, hi = 0.0, 10.0
        bin_w = (hi - lo) / self._bins
        counts = [0] * self._bins
        for v in self._values:
            idx = int((min(max(v, lo), hi - 1e-6) - lo) / bin_w)
            idx = max(0, min(self._bins - 1, idx))
            counts[idx] += 1
        max_count = max(1, max(counts))

        chart = QRectF(area.left() + 28, area.top(), area.width() - 32, area.height() - 24)
        # Trục
        p.setPen(QPen(QColor("#555555"), 1))
        p.drawLine(QPointF(chart.left(), chart.top()), QPointF(chart.left(), chart.bottom()))
        p.drawLine(QPointF(chart.left(), chart.bottom()), QPointF(chart.right(), chart.bottom()))

        gap = 2
        bw = (chart.width() - gap * (self._bins + 1)) / self._bins
        for i, c in enumerate(counts):
            x = chart.left() + gap + i * (bw + gap)
            h = chart.height() * c / max_count
            bar = QRectF(x, chart.bottom() - h, bw, h)
            p.setPen(Qt.PenStyle.NoPen)
            p.setBrush(QColor("#5d6d7e"))
            p.drawRect(bar)

        # Vạch highlight điểm hiện tại
        if self._highlight is not None:
            hx = chart.left() + chart.width() * min(max(self._highlight, lo), hi) / (hi - lo)
            p.setPen(QPen(_score_color(self._highlight), 2))
            p.drawLine(QPointF(hx, chart.top()), QPointF(hx, chart.bottom()))
            p.setPen(_score_color(self._highlight))
            font.setBold(True)
            font.setPointSize(8)
            p.setFont(font)
            p.drawText(QRectF(hx - 30, chart.top() - 2, 60, 14), Qt.AlignmentFlag.AlignHCenter, f"Bạn: {self._highlight:.1f}")

        # Nhãn trục X
        p.setPen(QColor("#999999"))
        font.setBold(False)
        font.setPointSize(7)
        p.setFont(font)
        for i in range(0, self._bins + 1, 2):
            x = chart.left() + chart.width() * i / self._bins
            p.drawText(QRectF(x - 12, chart.bottom() + 2, 24, 14), Qt.AlignmentFlag.AlignCenter, str(int(lo + bin_w * i)))
        p.end()
