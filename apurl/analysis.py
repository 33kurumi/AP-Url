"""工具内的原生抽卡分析页面，不依赖浏览器或本地 Web 服务。"""
from __future__ import annotations

from collections import Counter
import json
from pathlib import Path

from PySide6.QtCore import Qt, QRectF
from PySide6.QtGui import QColor, QLinearGradient, QPainter, QPainterPath, QPixmap
from PySide6.QtWidgets import (
    QButtonGroup, QComboBox, QFrame, QGridLayout, QHBoxLayout, QLabel,
    QPushButton, QScrollArea, QStackedWidget, QTabBar, QTableWidget,
    QTableWidgetItem, QHeaderView, QVBoxLayout, QWidget, QSizePolicy, QStyledItemDelegate,
)

from .banners import load as load_banners, load_policy
from .models import POOL_CATEGORIES
from .report import build_stats, load_avatars
from .store import Store
from qfluentwidgets import FlowLayout
from .analysis_charts import DistributionChart, ActivityChart

GOLD = "#f5c766"
DIM = "#8f9bbf"


class ScrollTabBar(QTabBar):
    def wheelEvent(self, event):
        event.ignore()  # 交给外层纵向滚动，不以滚轮切换卡池。


def dark_combo():
    combo = QComboBox()
    combo.setItemDelegate(QStyledItemDelegate(combo))
    combo.view().setStyleSheet('QAbstractItemView {background:#222940;color:#e7edff;selection-background-color:#665332;selection-color:white;border:1px solid #465174;}')
    return combo


def label(text, size=13, color="#e8eaf7", bold=False):
    widget = QLabel(str(text))
    widget.setTextFormat(Qt.PlainText)
    widget.setStyleSheet(f"color:{color};font-size:{size}px;font-weight:{700 if bold else 400};background:transparent;border:0;")
    return widget


def panel(name="panel"):
    widget = QFrame()
    widget.setObjectName(name)
    layout = QVBoxLayout(widget)
    layout.setContentsMargins(22, 18, 22, 18)
    layout.setSpacing(14)
    return widget, layout


class PityBar(QWidget):
    def __init__(self, count, pending=False):
        super().__init__()
        self.count, self.pending = count, pending
        self.setMinimumHeight(42)
        self.setMinimumWidth(160)

    def paintEvent(self, event):
        painter = QPainter(self)
        painter.setRenderHint(QPainter.Antialiasing)
        color = "#44bf83" if self.count < 45 else "#edbd46" if self.count < 65 else "#ef6268"
        width = min(self.width() - 2, max(6 if self.pending else 80,
                                       (self.width() - 2) * min(self.count / 80, 1)))
        rect = QRectF(0, 4, width, self.height() - 8)
        path = QPainterPath()
        path.addRoundedRect(rect, 7, 7)
        painter.fillPath(path, QColor(color))
        painter.save()
        painter.setClipPath(path)
        painter.setPen(Qt.NoPen)
        painter.setBrush(QColor(255, 255, 255, 23))
        for x in range(-50, int(width) + 60, 36):
            stripe = QPainterPath()
            stripe.moveTo(x, 0)
            stripe.lineTo(x + 18, 0)
            stripe.lineTo(x + 65, self.height())
            stripe.lineTo(x + 47, self.height())
            stripe.closeSubpath()
            painter.drawPath(stripe)
        painter.restore()
        painter.setPen(QColor("white"))
        font = painter.font()
        font.setPixelSize(19)
        font.setBold(True)
        painter.setFont(font)
        text_rect = QRectF(0, 4, self.width(), self.height() - 8) if self.pending else rect
        painter.drawText(text_rect.adjusted(12, 0, 0, 0), Qt.AlignVCenter,
                         f"已垫 {self.count} 抽" if self.pending else f"{self.count} 抽")


class AnalysisPage(QScrollArea):
    def __init__(self, window):
        super().__init__()
        self.w = window
        self.setObjectName("analysisPage")
        self.setWidgetResizable(True)
        self.setFrameShape(QFrame.NoFrame)
        self.setStyleSheet("""
            QScrollArea, QWidget#analysisBody { background:#101322; border:0; }
            QFrame#panel { background:#191e33;border:1px solid #30354c;border-radius:18px; }
            QFrame#hero { background:qlineargradient(x1:0,y1:0,x2:1,y2:1,stop:0 #303459,stop:1 #191c30);
                           border:1px solid #706044;border-radius:22px; }
            QPushButton {color:#a7b5dc;background:#1c2238;border:1px solid #343b55;
                          padding:10px 18px;border-radius:17px;font-size:14px;}
            QPushButton:checked {color:#332607;background:#efbf61;border-color:#efbf61;font-weight:700;}
            QPushButton:hover {border-color:#e9bd67;}
            QComboBox {background:#222941;color:#cbd3ed;border:1px solid #3c4564;border-radius:8px;padding:7px;}
            QTabBar::tab {color:#899dca;padding:10px 14px;background:transparent;border-bottom:2px solid transparent;}
            QTabBar::tab:selected {color:#f5c766;border-bottom:3px solid #f5c766;font-weight:700;}
            QTableWidget {background:#171d31;alternate-background-color:#1d243b;color:#e7e9f5;
                          border:0;gridline-color:#303750;font-size:13px;}
            QHeaderView::section {background:#242c45;color:#aebde1;border:0;padding:10px;}
        """)
        self.body = QWidget()
        self.body.setObjectName("analysisBody")
        self.layout = QVBoxLayout(self.body)
        self.layout.setContentsMargins(26, 24, 26, 30)
        self.layout.setSpacing(16)
        self.setWidget(self.body)
        self.mode = 0
        self.pool_index = 0
        self.stats = {}
        try:
            self.row_detail = max(0, min(2, int(json.loads((Path(self.w.data_dir) / 'ui_preferences.json').read_text('utf-8')).get('row_detail', 0))))
        except (OSError, ValueError, TypeError):
            self.row_detail = 0
        self.refresh()

    def avatar(self, name, size=54):
        widget = label((name or "?")[:1], max(18, size // 3), GOLD, True)
        widget.setAlignment(Qt.AlignCenter)
        widget.setFixedSize(size, size)
        widget.setStyleSheet(widget.styleSheet() + "background:#59454d;border:1px solid #b39575;border-radius:10px;")
        source = self.avatars.get(name, "")
        path = Path(self.w.data_dir) / source
        if source and not source.startswith(("http:", "https:")) and path.is_file():
            pixmap = QPixmap(str(path))
            if not pixmap.isNull():
                widget.setPixmap(pixmap.scaled(size - 2, size - 2, Qt.KeepAspectRatioByExpanding, Qt.SmoothTransformation))
        return widget

    def refresh(self):
        while self.layout.count():
            item = self.layout.takeAt(0)
            widget = item.widget()
            if widget:
                widget.hide()
                widget.setParent(None)
                widget.deleteLater()
        store = Store(self.w.data_dir)
        self.avatars = load_avatars(self.w.data_dir)
        self.load_error = ''
        try:
            self.stats = build_stats(store.load(self.w.uid), load_banners(self.w.data_dir), load_policy(self.w.data_dir))
        except (OSError, ValueError, TypeError, AttributeError, KeyError) as exc:
            self.stats = {'empty': True}
            self.load_error = str(exc)
        head = QWidget()
        row = QHBoxLayout(head)
        row.setContentsMargins(0, 0, 0, 0)
        row.addWidget(label("观测档案", 23, bold=True))
        row.addStretch()
        details = dark_combo()
        details.addItems(['隐藏条目小字', '显示出金详情', '显示四星角色数'])
        details.setCurrentIndex(self.row_detail)
        details.currentIndexChanged.connect(self._detail_changed)
        row.addWidget(details)
        self.accounts = dark_combo()
        uids = store.available_uids()
        if self.w.uid and self.w.uid not in uids:
            uids.insert(0, self.w.uid)
        self.accounts.addItem("本地通用档案", "")
        for uid in uids:
            self.accounts.addItem(f"UID {uid}", uid)
        self.accounts.setCurrentIndex(max(0, self.accounts.findData(self.w.uid)))
        self.accounts.currentIndexChanged.connect(self._account_changed)
        row.addWidget(self.accounts)
        refresh = QPushButton("刷新")
        refresh.clicked.connect(lambda: self.refresh())
        row.addWidget(refresh)
        self.layout.addWidget(head)
        if self.stats.get("empty"):
            box, layout = panel()
            layout.addWidget(label('档案暂时无法读取' if self.load_error else "还没有观测记录", 26, GOLD, True))
            notice = label(f'请到「数据 → 本地自检」检查或恢复备份：{self.load_error}' if self.load_error else
                           "在「采集」页导入后，抽卡分析会直接显示在这里。", 14, DIM)
            notice.setWordWrap(True)
            layout.addWidget(notice)
            self.layout.addWidget(box)
            self.layout.addStretch()
            return
        self.layout.addWidget(self._hero())
        modes = QWidget()
        buttons = QHBoxLayout(modes)
        buttons.setContentsMargins(0, 0, 0, 0)
        group = QButtonGroup(modes)
        for index, text in enumerate(["抽卡总结", "卡片模式", "数据统计"]):
            button = QPushButton(text)
            button.setCheckable(True)
            button.setChecked(index == self.mode)
            group.addButton(button, index)
            buttons.addWidget(button)
        group.idClicked.connect(self._mode_changed)
        self.layout.addWidget(modes)
        self.stack = QStackedWidget()
        self.layout.addWidget(self.stack)
        self._mode_changed(self.mode)
        footer = label(f"最新记录在上 · 数据仅保存在本机 · 更新于 {self.stats.get('exported_at', '')}", 11, DIM)
        footer.setWordWrap(True)
        self.layout.addWidget(footer)
        self.layout.addStretch()

    def _account_changed(self, _index):
        self.w.uid = self.accounts.currentData() or ""
        self.w.data.refresh()
        self.refresh()

    def _detail_changed(self, index):
        self.row_detail = index
        path = Path(self.w.data_dir) / 'ui_preferences.json'
        path.write_text(json.dumps({'row_detail': index}), encoding='utf-8')
        if not self.stats.get('empty'):
            self._mode_changed(self.mode)

    def _mode_changed(self, index):
        self.mode = index
        # 仅构建当前视图，避免隐藏视图的最小高度和四星换行互相挤压。
        while self.stack.count():
            old = self.stack.widget(0)
            self.stack.removeWidget(old)
            old.hide()
            old.setParent(None)
            old.deleteLater()
        builders = (self._summary, self._cards, self._statistics)
        for i in range(3):
            self.stack.addWidget(builders[i]() if i == index else QWidget())
        self.stack.setCurrentIndex(index)
        self.stack.updateGeometry()
        self.layout.invalidate()

    def _hero(self):
        box, layout = panel("hero")
        top = QHBoxLayout()
        main = QVBoxLayout()
        main.addWidget(label("经分析，你的抽卡运气为", 14, DIM))
        totals = self.stats["totals"]
        title = label(totals["grade"], 34, GOLD, True)
        title.setWordWrap(True)
        main.addWidget(title)
        for text, value, unit in [("总抽卡数", totals["pulls"], "抽"),
                                  ("平均出金", totals["avg_pity"] or "—", "抽/金"),
                                  ("五星总数", totals["five"], "金")]:
            line = QHBoxLayout()
            caption = label(text, 15, "#b8c3de")
            if text == '平均出金':
                caption.setToolTip('排除新手池；已完成出金区间抽数之和 / 对应五星数。')
            line.addWidget(caption)
            line.addWidget(label(f"{value} {unit}", 23, GOLD, True))
            line.addStretch()
            main.addLayout(line)
        top.addLayout(main, 1)
        latest = QVBoxLayout()
        name = self.stats["fives"][-1]["name"] if self.stats["fives"] else "?"
        latest.addWidget(self.avatar(name, 106), 0, Qt.AlignCenter)
        latest.addWidget(label("最新五星", 14, GOLD), 0, Qt.AlignCenter)
        latest.addWidget(label(name if name != "?" else "尚未出金", 16, bold=True), 0, Qt.AlignCenter)
        latest.addStretch()
        top.addLayout(latest)
        layout.addLayout(top)
        per_pool = QHBoxLayout()
        by_name = {p["name"]: p for p in self.stats["pools"]}
        for category in POOL_CATEGORIES:
            p = by_name.get(category, {})
            cell = QVBoxLayout()
            values = QHBoxLayout()
            values.setSpacing(3)
            values.addStretch()
            value = p.get('avg_pity')
            values.addWidget(label(str(value) if value else '—', 24, GOLD, True), 0, Qt.AlignBottom)
            values.addWidget(label('抽/金', 12, GOLD), 0, Qt.AlignBottom)
            values.addStretch()
            cell.addLayout(values)
            cell.addWidget(label(category, 12, DIM), 0, Qt.AlignCenter)
            per_pool.addLayout(cell)
        layout.addLayout(per_pool)
        return box

    def _summary(self):
        page = QWidget()
        layout = QVBoxLayout(page)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(16)
        roster, roster_layout = panel()
        banner = self.stats["banner"]
        text = f"已获得五星 {self.stats['totals']['five']} 个"
        text += f"  ·  限定 {banner['limited']} 个  ·  常驻 {banner['standard']} 个"
        if banner['unknown']:
            text += f"  ·  待确认 {banner['unknown']} 个"
        roster_layout.addWidget(label(text, 16, "#c5d5f7"))
        avatars = QHBoxLayout()
        counts = Counter(f["name"] for f in self.stats["fives"])
        names = list(dict.fromkeys(f["name"] for f in reversed(self.stats["fives"])))
        for name in names[:8]:
            item = QVBoxLayout()
            item.addWidget(self.avatar(name), 0, Qt.AlignCenter)
            item.addWidget(label(f"{name} ×{counts[name]}", 11, DIM), 0, Qt.AlignCenter)
            avatars.addLayout(item)
        avatars.addStretch()
        roster_layout.addLayout(avatars)
        layout.addWidget(roster)
        history, history_layout = panel()
        tabs = ScrollTabBar()
        tabs.setDrawBase(False)
        tabs.setExpanding(True)
        for category in POOL_CATEGORIES:
            tabs.addTab(category)
        tabs.setCurrentIndex(self.pool_index)
        history_layout.addWidget(tabs)
        self.history_body = QWidget()
        self.history_layout = QVBoxLayout(self.history_body)
        self.history_layout.setContentsMargins(0, 0, 0, 0)
        self.history_layout.setSpacing(10)
        history_layout.addWidget(self.history_body)
        tabs.currentChanged.connect(self._pool_changed)
        self._pool_changed(self.pool_index)
        layout.addWidget(history)
        return page

    def _pool_changed(self, index):
        self.pool_index = index
        if self.mode != 0:
            return
        while self.history_layout.count():
            item = self.history_layout.takeAt(0)
            widget = item.widget()
            if widget:
                widget.hide()
                widget.setParent(None)
                widget.deleteLater()
        category = POOL_CATEGORIES[index]
        pool = next((p for p in self.stats["pools"] if p["name"] == category), {})
        self.history_layout.addWidget(label(
            f"共 {pool.get('pulls', 0)} 抽 · {pool.get('five', 0)} 金    平均 {pool.get('avg_pity') or '—'} 抽", 13, DIM))
        self.history_layout.addWidget(self._pull_row("?", pool.get("current_pity", 0), pending=True,
                                                     four=pool.get('current_four_characters', {})))
        for five in reversed(self.stats["fives"]):
            if five["pool"] == category:
                self.history_layout.addWidget(self._pull_row(five["name"], five["pity"], five=five))
        self.history_layout.addWidget(label("● 欧（<45 抽）    ● 平（45–64 抽）    ● 非（≥65 抽）", 11, DIM))

    def _pull_row(self, name, count, pending=False, five=None, four=None):
        widget = QWidget()
        row = QHBoxLayout(widget)
        row.setContentsMargins(0, 2, 0, 2)
        row.setSpacing(12)
        row.addWidget(self.avatar(name, 50))
        content = QVBoxLayout()
        content.setSpacing(1)
        content.addWidget(PityBar(count, pending))
        if five and self.row_detail == 1:
            badge = " · UP" if five["limited"] else " · 歪" if five["off"] else ""
            content.addWidget(label(f"{name}{badge}  ·  {five['time']}", 11, DIM))
        if self.row_detail == 2:
            counts = five.get('four_characters', {}) if five else (four or {})
            text = '四星角色：' + ('  ·  '.join(f'{n} ×{c}' for n, c in counts.items()) or '本段暂无')
            text_widget = label(text, 12, '#b9a7ed')
            text_widget.setWordWrap(True)
            text_widget.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Preferred)
            text_widget.setMinimumWidth(0)
            content.addWidget(text_widget)
        if five:
            widget.setToolTip(f"{name} · {five['time']} · {five['pool']}")
        row.addLayout(content, 1)
        return widget

    def _cards(self):
        box, layout = panel()
        layout.setContentsMargins(0, 16, 0, 14)
        layout.setSpacing(0)
        layout.addWidget(label("全部卡池 · 五星从新到旧", 13, DIM), 0, Qt.AlignCenter)
        pools = {p['name']: p for p in self.stats['pools']}
        for category in POOL_CATEGORIES:
            p = pools.get(category, {})
            section = QWidget()
            content = QVBoxLayout(section)
            content.setContentsMargins(14, 16, 14, 16)
            content.setSpacing(12)
            header = QHBoxLayout()
            avg = p.get('avg_pity', 0)
            from .report import _grade
            grade = _grade(avg)[0] if p.get('five') else '欧非守恒'
            badge = label(grade, 17, '#332607', True)
            badge.setStyleSheet(badge.styleSheet() + 'background:#efbf61;border-radius:12px;padding:8px 12px;')
            header.addWidget(badge)
            header.addWidget(label(category, 16, bold=True))
            header.addStretch(1)
            for value, title in [(p.get('pulls', 0), '总抽数'),
                                 (f'{avg:.1f} 抽' if p.get('five') else '—', '每金花费'),
                                 (p.get('five', 0), '五星数')]:
                cell = QVBoxLayout()
                cell.addWidget(label(value, 24, GOLD, True), 0, Qt.AlignCenter)
                cell.addWidget(label(title, 11, '#b5c4e7'), 0, Qt.AlignCenter)
                header.addLayout(cell, 1)
            content.addLayout(header)
            flow_body = QWidget()
            flow = FlowLayout(flow_body)
            flow.setContentsMargins(0, 0, 0, 0)
            flow.setHorizontalSpacing(9)
            flow.setVerticalSpacing(10)
            flow.addWidget(self._portrait_tile('?', f'垫{p.get("current_pity", 0)}', '当前已垫抽数'))
            for five in reversed(self.stats['fives']):
                if five['pool'] == category:
                    flow.addWidget(self._portrait_tile(five['name'], str(five['pity']),
                                                      f'{five["name"]} · {five["pity"]} 抽 · {five["time"]}'))
            content.addWidget(flow_body)
            layout.addWidget(section)
            divider = QFrame(); divider.setFixedHeight(1); divider.setStyleSheet('background:#30354c;border:0;')
            layout.addWidget(divider)
        layout.addWidget(label('● 欧（<45 抽）    ● 平（45–64 抽）    ● 非（≥65 抽）', 11, DIM), 0, Qt.AlignCenter)
        return box

    def _portrait_tile(self, name, text, tooltip='', count=None):
        tile = QFrame()
        tile.setFixedSize(76, 101)
        tile.setToolTip(tooltip or name)
        content = QVBoxLayout(tile)
        content.setContentsMargins(0, 0, 0, 0)
        content.setSpacing(0)
        image = self.avatar(name, 76)
        content.addWidget(image)
        bottom = label(text, 11 if count is not None else 16, '#19213b', True)
        bottom.setText(bottom.fontMetrics().elidedText(str(text), Qt.ElideRight, 72))
        bottom.setAlignment(Qt.AlignCenter)
        bottom.setFixedHeight(25)
        bottom.setStyleSheet(bottom.styleSheet() + 'background:white;border-bottom-left-radius:7px;border-bottom-right-radius:7px;')
        content.addWidget(bottom)
        if count is not None:
            badge = label(str(count), 12, 'white', True)
            badge.setParent(tile)
            badge.setAlignment(Qt.AlignCenter)
            badge.setGeometry(48, 2, 26, 20)
            badge.setStyleSheet(badge.styleSheet() + 'background:#222940;border-radius:4px;')
            badge.raise_()
        return tile

    def _statistics(self):
        box, layout = panel()
        layout.addWidget(label("卡池统计", 19, GOLD, True))
        all_pools = self.stats['pools']
        by_name = {p['name']: p for p in all_pools}
        pools = [by_name.get(name, dict(name=name, pulls=0, five=0, four=0, avg_pity=0, current_pity=0))
                 for name in ['弦定观测', '羁点观测', '角色常驻', '灵子常驻']]
        table = QTableWidget(len(pools), 6)
        table.setObjectName('poolStatistics')
        table.setHorizontalHeaderLabels(["卡池", "总抽数", "五星", "四星", "平均出金（抽/金）", "当前已垫"])
        table.horizontalHeader().setSectionResizeMode(QHeaderView.Stretch)
        table.verticalHeader().hide()
        table.setEditTriggers(QTableWidget.NoEditTriggers)
        table.setAlternatingRowColors(True)
        table.setMinimumHeight(60 + len(pools) * 42)
        for index, p in enumerate(pools):
            for col, value in enumerate(['武器常驻' if p['name'] == '灵子常驻' else p['name'], p['pulls'], p['five'], p['four'],
                                         p['avg_pity'] or '—', p['current_pity']]):
                item = QTableWidgetItem(str(value))
                item.setTextAlignment(Qt.AlignCenter)
                table.setItem(index, col, item)
            table.setRowHeight(index, 42)
        layout.addWidget(table)
        totals = self.stats["totals"]
        layout.addWidget(label(f"五星率 {totals['five_rate']}%    四星 {totals['four']} 个    三星 {totals['three']} 个", 15))
        banner = self.stats["banner"]
        rates = QWidget()
        rate_flow = FlowLayout(rates)
        rate_flow.setContentsMargins(0, 0, 0, 0)
        rate_flow.setHorizontalSpacing(24)
        rate_flow.setVerticalSpacing(8)
        rate_flow.addWidget(label(f"不歪率 {banner['up_rate']}%" if banner['judged'] else '不歪率 —（尚无可判定记录）', 13, DIM))
        for text in ['角色池期望 58.3抽', '武器池期望 46.7抽']:
            item = label(text, 13, GOLD)
            item.setToolTip('固定参考期望值；不代表本账号的实际平均出金。')
            rate_flow.addWidget(item)
        layout.addWidget(rates)
        note = label("统计仅基于已导入记录；历史不完整时，最早一段出金抽数可能偏低。运气分级仅供参考。", 12, DIM)
        note.setWordWrap(True)
        layout.addWidget(note)
        self._stat_modules(layout)
        for category in POOL_CATEGORIES:
            summary, section = panel()
            section.addWidget(label(category, 18, GOLD, True))
            pool = by_name.get(category, {})
            section.addWidget(label(f"共 {pool.get('pulls', 0)} 抽 · {pool.get('five', 0)} 金 · 平均出金 {pool.get('avg_pity') or '—'} 抽", 13, DIM))
            section.addWidget(self._pull_row('?', pool.get('current_pity', 0), pending=True,
                                             four=pool.get('current_four_characters', {})))
            for five in reversed(self.stats['fives']):
                if five['pool'] == category:
                    section.addWidget(self._pull_row(five['name'], five['pity'], five=five))
            layout.addWidget(summary)
        return box

    def _stat_modules(self, layout):
        insights = self.stats['insights']
        distribution, content = panel()
        head = QWidget()
        head.setObjectName('distributionHeader')
        row = QHBoxLayout(head)
        row.setContentsMargins(0, 0, 0, 0)
        row.setSpacing(16)
        row.addWidget(label('出金分布', 18, bold=True))
        legend = label('柱：你的五星  ·  横虚线：各区间期望个数', 12, DIM)
        legend.setWordWrap(True)
        legend.setMinimumWidth(0)
        row.addWidget(legend, 1)
        chart = DistributionChart(self.stats['fives'])
        d = chart.distribution
        sample = label(f'不含新手池 · 样本 {d["samples"]} 金（角色 {d["role"]} / 武器 {d["weapon"]}）', 12, DIM)
        sample.setWordWrap(True)
        sample.setMinimumWidth(0)
        sample.setAlignment(Qt.AlignRight | Qt.AlignVCenter)
        row.addWidget(sample, 1)
        content.addWidget(head)
        content.addWidget(chart)
        layout.addWidget(distribution)
        metrics = QWidget()
        grid = QGridLayout(metrics)
        grid.setContentsMargins(0, 0, 0, 0)
        for index, (value, caption, color) in enumerate([
                (f'{insights["fastest"]} 抽' if insights['fastest'] is not None else '—', '最快出金', '#44bf83'),
                (f'{insights["longest"]} 抽' if insights['longest'] is not None else '—', '最久出金', '#ef6268'),
                (str(self.stats['totals']['four']), f'四星 · 每 {insights["four_interval"] or "—"} 抽', '#b5a0ee'),
                (str(insights['close_golds']), '十抽内连金', '#d1dfff')]):
            card, cell = panel()
            cell.setContentsMargins(12, 14, 12, 14)
            cell.addWidget(label(value, 25, color, True), 0, Qt.AlignCenter)
            cell.addWidget(label(caption, 12, DIM), 0, Qt.AlignCenter)
            if index == 3:
                card.setToolTip('同一卡池相邻五星间隔不超过 10 抽的次数。记录没有十连批次 ID，因此不据此判定实际十连多金。')
            grid.addWidget(card, 0, index)
        layout.addWidget(metrics)
        four, content = panel()
        common = insights['common_four']
        content.addWidget(label(f'常见四星角色 · {len(common)} 种', 18, bold=True))
        if common:
            body = QWidget()
            flow = FlowLayout(body)
            flow.setContentsMargins(0, 0, 0, 0)
            flow.setHorizontalSpacing(9); flow.setVerticalSpacing(10)
            for name, count in common[:12]:
                flow.addWidget(self._portrait_tile(name, name, f'{name} ×{count}', count=count))
            content.addWidget(body)
            if len(common) > 12:
                content.addWidget(label('按数量展示前 12 种', 11, DIM))
        else:
            content.addWidget(label('暂无四星角色记录', 13, DIM))
        layout.addWidget(four)
        activity, content = panel()
        days = insights['activity']
        active_days = sum(day['pulls'] > 0 for day in days)
        content.addWidget(label('观测节奏', 18, bold=True))
        content.addWidget(label(f'最近最多 180 个自然日 · {active_days} 天有抽卡 · 金色为当天出金', 12, DIM))
        content.addWidget(ActivityChart(days))
        layout.addWidget(activity)
