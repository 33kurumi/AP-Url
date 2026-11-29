"""原生统计图；各区间横向虚线为逐抽概率模型的期望个数。"""

from PySide6.QtCore import Qt, QRectF
from PySide6.QtGui import QColor, QPainter, QPen
from PySide6.QtWidgets import QWidget, QSizePolicy
from .gacha_probability import gold_distribution


class DistributionChart(QWidget):
    def __init__(self, fives):
        super().__init__()
        self.distribution = gold_distribution(fives)
        self.values = self.distribution['values']
        self.step = self.distribution['step']
        self.bins = self.distribution['bins']
        self.expected = self.distribution['expected']
        self.setFixedHeight(220)
        self.setMinimumWidth(260)
        self.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Fixed)
        self.setMouseTracking(True)
        self.setToolTip('已排除新手池。统一参考概率为 1.3/14、1.2/14、1.1/14、1.0/14、0.9/14、0.8/14、2.2/14、4/14、1.5/14；每档期望个数 = 概率 × 当前五星样本数。')

    def mouseMoveEvent(self, event):
        i = max(0, min(8, int((event.position().x() - 25) / max(1, self.width() - 45) * 9)))
        self.setToolTip(f'{i * self.step + 1}–{(i + 1) * self.step} 抽：实际 {self.bins[i]} 个，期望 {self.expected[i]:.3f} 个，参考概率 {self.distribution["probabilities"][i]:.2%}\n'
                       f'样本 {self.distribution["samples"]} 金：角色 {self.distribution["role"]}，武器 {self.distribution["weapon"]}；不含新手池。')
        super().mouseMoveEvent(event)

    def paintEvent(self, event):
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        area = QRectF(25, 24, self.width() - 45, self.height() - 53)
        p.setPen(QColor('#35405c'))
        p.drawLine(area.bottomLeft(), area.bottomRight())
        max_n = max(max(self.bins), max(self.expected), 1)
        slot = area.width() / 9
        font = p.font(); font.setPixelSize(12); p.setFont(font)
        for i, n in enumerate(self.bins):
            x = area.left() + i * slot
            height = n / max_n * (area.height() - 22)
            end = (i + 1) * self.step
            color = '#44bf83' if end <= 40 else '#edbd46' if end <= 70 else '#ef6268'
            rect = QRectF(x + 3, area.bottom() - height, slot - 6, height)
            p.setPen(Qt.NoPen); p.setBrush(QColor(color)); p.drawRoundedRect(rect, 4, 4)
            if n:
                p.setPen(QColor('#e8eaf7'))
                p.drawText(QRectF(x, rect.top() - 22, slot, 20), Qt.AlignCenter, str(n))
            p.setPen(QColor('#8f9bbf'))
            p.drawText(QRectF(x, area.bottom() + 5, slot, 20), Qt.AlignCenter, str(end))
        for i, value in enumerate(self.expected):
            x = area.left() + i * slot
            y = area.bottom() - value / max_n * (area.height() - 22)
            p.setPen(QPen(QColor('#b5a0ee'), 1.3, Qt.DashLine))
            p.drawLine(x + 2, y, x + slot - 2, y)


class ActivityChart(QWidget):
    def __init__(self, days):
        super().__init__()
        self.days = days
        self.setFixedHeight(145)
        self.setMinimumWidth(260)
        self.setMouseTracking(True)
        self.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Fixed)

    def mouseMoveEvent(self, event):
        if self.days:
            i = max(0, min(len(self.days) - 1, int((event.position().x() - 5) / max(1, self.width() - 10) * len(self.days))))
            day = self.days[i]
            self.setToolTip(f'{day["date"]} · {day["pulls"]} 抽 · {day["five"]} 金')
        super().mouseMoveEvent(event)

    def paintEvent(self, event):
        p = QPainter(self); p.setRenderHint(QPainter.Antialiasing)
        if not self.days:
            p.setPen(QColor('#8f9bbf')); p.drawText(self.rect(), Qt.AlignCenter, '暂无有效日期记录')
            return
        area = QRectF(5, 5, self.width() - 10, self.height() - 34)
        maximum = max(1, max(d['pulls'] for d in self.days))
        slot = area.width() / len(self.days)
        for i, day in enumerate(self.days):
            if not day['pulls']:
                continue
            height = max(3, day['pulls'] / maximum * area.height())
            p.setPen(Qt.NoPen)
            p.setBrush(QColor('#f5c766' if day['five'] else '#5177b1'))
            width = min(28, max(.5, slot - min(3, slot * .18)))
            p.drawRoundedRect(QRectF(area.left() + i * slot + (slot - width) / 2, area.bottom() - height,
                                    width, height), 2, 2)
        p.setPen(QColor('#8f9bbf'))
        p.drawText(QRectF(5, area.bottom() + 6, 120, 22), Qt.AlignLeft, self.days[0]['date'])
        p.drawText(QRectF(self.width() - 125, area.bottom() + 6, 120, 22), Qt.AlignRight, self.days[-1]['date'])
