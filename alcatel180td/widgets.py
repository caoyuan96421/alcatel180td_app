"""Small painted widgets used by the virtual front panel."""

from __future__ import annotations

import math

from PySide6.QtCore import QRectF, QSize, Qt
from PySide6.QtGui import QColor, QFont, QPainter, QPen
from PySide6.QtWidgets import QHBoxLayout, QLabel, QSizePolicy, QWidget


class Led(QWidget):
    """Round indicator lamp."""

    def __init__(self, color: str = "#35d04b", parent=None):
        super().__init__(parent)
        self._on_color = QColor(color)
        self._on = False
        self.setFixedSize(16, 16)

    def set_on(self, on: bool) -> None:
        if on != self._on:
            self._on = on
            self.update()

    def is_on(self) -> bool:
        return self._on

    def paintEvent(self, _event) -> None:
        painter = QPainter(self)
        painter.setRenderHint(QPainter.Antialiasing)
        painter.setPen(QPen(QColor("#0c0e10"), 1.5))
        painter.setBrush(self._on_color if self._on else QColor("#3a3f45"))
        painter.drawEllipse(QRectF(2, 2, 12, 12))


class Lamp(QWidget):
    """A Led with a caption."""

    def __init__(self, text: str, color: str = "#35d04b", parent=None):
        super().__init__(parent)
        self.led = Led(color)
        label = QLabel(text)
        label.setObjectName("lampLabel")
        layout = QHBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(6)
        layout.addWidget(self.led)
        layout.addWidget(label)
        layout.addStretch(1)

    def set_on(self, on: bool) -> None:
        self.led.set_on(on)


class LogBar(QWidget):
    """Logarithmic bargraph of the leak rate, one segment per third of a decade."""

    def __init__(self, min_exp: int = -11, max_exp: int = -3, parent=None):
        super().__init__(parent)
        self._min, self._max = min_exp, max_exp
        self._value: float | None = None
        self._reject: float | None = None
        self.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Fixed)

    def sizeHint(self) -> QSize:
        return QSize(420, 54)

    def set_value(self, value: float | None) -> None:
        self._value = value
        self.update()

    def set_reject(self, value: float | None) -> None:
        self._reject = value
        self.update()

    def _fraction(self, value: float) -> float:
        frac = (math.log10(value) - self._min) / (self._max - self._min)
        return min(1.0, max(0.0, frac))

    def paintEvent(self, _event) -> None:
        painter = QPainter(self)
        painter.setRenderHint(QPainter.Antialiasing)
        w, bar_h = self.width() - 2, 24
        decades = self._max - self._min
        segments = decades * 3
        seg_w = w / segments
        lit = 0 if not self._value or self._value <= 0 else round(self._fraction(self._value) * segments)
        reject_seg = None
        if self._reject and self._reject > 0:
            reject_seg = self._fraction(self._reject) * segments
        for i in range(segments):
            over = reject_seg is not None and i >= reject_seg
            if i < lit:
                color = QColor("#ff5a4d") if over else QColor("#35d04b")
            else:
                color = QColor("#4a2b2a") if over else QColor("#26352a")
            painter.fillRect(QRectF(1 + i * seg_w + 1, 2, seg_w - 2, bar_h), color)
        painter.setPen(QColor("#aeb6bf"))
        font = QFont(self.font())
        font.setPointSizeF(max(7.0, font.pointSizeF() * 0.8))
        painter.setFont(font)
        for d in range(decades + 1):
            x = 1 + d * 3 * seg_w
            painter.drawLine(int(x), bar_h + 4, int(x), bar_h + 9)
            rect = QRectF(x - 20, bar_h + 10, 40, 16)
            if d == 0:
                rect.moveLeft(0)
                align = Qt.AlignLeft
            elif d == decades:
                rect.moveRight(self.width())
                align = Qt.AlignRight
            else:
                align = Qt.AlignHCenter
            painter.drawText(rect, align | Qt.AlignTop, f"E{self._min + d}")
