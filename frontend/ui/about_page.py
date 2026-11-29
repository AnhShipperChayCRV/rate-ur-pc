"""Trang Giới thiệu phần mềm."""

from __future__ import annotations

from PySide6.QtCore import Qt
from PySide6.QtGui import QFont
from PySide6.QtWidgets import QFrame, QLabel, QVBoxLayout, QWidget


class AboutPage(QWidget):
    """Thông tin về ứng dụng."""

    def __init__(self, parent: QWidget | None = None):
        super().__init__(parent)
        root = QVBoxLayout(self)
        root.setContentsMargins(24, 24, 24, 24)
        root.setSpacing(12)

        title = QLabel("Giới thiệu")
        f = QFont()
        f.setPointSize(22)
        f.setBold(True)
        title.setFont(f)
        root.addWidget(title)

        card = QFrame()
        card.setObjectName("card")
        cv = QVBoxLayout(card)
        cv.setContentsMargins(18, 16, 18, 16)
        cv.setSpacing(10)

        name = QLabel("Rate UR PC")
        nf = QFont()
        nf.setPointSize(18)
        nf.setBold(True)
        name.setFont(nf)
        cv.addWidget(name)

        version = QLabel("Phiên bản: 0.1.0 (frontend prototype)")
        version.setStyleSheet("color: #bbbbbb;")
        cv.addWidget(version)

        desc = QLabel(
            "Phần mềm đánh giá hiệu năng máy tính Windows theo kiến trúc hybrid: "
            "frontend Python (PySide6) chịu trách nhiệm giao diện, backend Rust chịu trách nhiệm "
            "đo lường, chấm điểm và an toàn. Hai bên giao tiếp qua JSON-RPC 2.0 trên stdio."
        )
        desc.setWordWrap(True)
        cv.addWidget(desc)

        arch = QLabel(
            "<b>Kiến trúc:</b><br>"
            "• Frontend: Python 3 + PySide6, Qt dark theme, QPainter charts, export CSV/HTML/PDF.<br>"
            "• Backend: Rust, workers benchmark, safety guards, scoring, IPC server.<br>"
            "• IPC: JSON-RPC 2.0, newline-delimited JSON, stdin/stdout."
        )
        arch.setWordWrap(True)
        arch.setTextFormat(Qt.TextFormat.RichText)
        cv.addWidget(arch)

        note = QLabel(
            "<b>Lưu ý:</b> Công cụ này phục vụ mục đích tham khảo và so sánh tương đối. "
            "Không thay thế các bộ benchmark chuyên dụng như WinSAT, Cinebench, 3DMark, PassMark, v.v. "
            "Kết quả phụ thuộc vào điều kiện hệ thống, driver, nhiệt độ và nền chạy."
        )
        note.setWordWrap(True)
        note.setTextFormat(Qt.TextFormat.RichText)
        note.setStyleSheet("color: #f0c36a;")
        cv.addWidget(note)

        root.addWidget(card)
        root.addStretch(1)

    def on_activated(self) -> None:
        pass
