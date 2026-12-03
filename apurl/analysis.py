"""工具内的原生抽卡分析页面，不依赖浏览器或本地 Web 服务。"""
from __future__ import annotations

from collections import Counter
import json
from pathlib import Path

from PySide6.QtCore import Qt, QRectF
from PySide6.QtGui import QColor, QLinearGradient, QPainter, QPainterPath, QPixmap, QPen
from PySide6.QtWidgets import (
    QButtonGroup, QComboBox, QFrame, QGridLayout, QHBoxLayout, QLabel,
    QPushButton, QScrollArea, QStackedWidget, QTabBar, QTableWidget,
    QTableWidgetItem, QHeaderView, QVBoxLayout, QWidget, QSizePolicy, QStyledItemDelegate,
)

from .banners import load as load_banners, load_policy
from .models import POOL_CATEGORIES
from .gacha_probability import ROLE, RULES
from .report import build_stats, load_avatars
from .store import Store, StateCorruptError
from qfluentwidgets import FlowLayout
from .analysis_charts import DistributionChart, ActivityChart
from .zoom_view import ZoomScrollArea
from .file_actions import reveal_file, save_widget_png

GOLD = "#f5c766"
DIM = "#8f9bbf"


class ScrollTabBar(QTabBar):
    def wheelEvent(self, event):
        event.ignore()  # 交给外层纵向滚动，不以滚轮切换卡池。


class SoftComboBox(QComboBox):
    def paintEvent(self, event):
        super().paintEvent(event)
        painter = QPainter(self)
        painter.setRenderHint(QPainter.Antialiasing)
        painter.setPen(QPen(QColor('#9aa9cc' if self.isEnabled() else '#5e6883'), 1.4, Qt.SolidLine, Qt.RoundCap, Qt.RoundJoin))
        x, y = self.width() - 17, self.height() / 2
        arrow = QPainterPath()
        arrow.moveTo(x - 4, y - 2)
        arrow.lineTo(x, y + 2)
        arrow.lineTo(x + 4, y - 2)
        painter.drawPath(arrow)


def dark_combo():
    combo = SoftComboBox()
    combo.setItemDelegate(QStyledItemDelegate(combo))
    combo.setStyleSheet('''
        QComboBox {background:#21283e;color:#cbd3ed;border:1px solid #2e3650;border-radius:10px;padding:7px 30px 7px 11px;}
        QComboBox:hover {border-color:#46516d;}
        QComboBox:focus {border-color:#81704a;}
        QComboBox::drop-down {subcontrol-origin:padding;subcontrol-position:top right;width:26px;background:transparent;border:0;}
        QComboBox::down-arrow {image:none;width:0;height:0;}
    ''')
    combo.view().setStyleSheet('QAbstractItemView {background:#222940;color:#e7edff;selection-background-color:#665332;selection-color:white;border:1px solid #343d58;outline:0;padding:4px;}')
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
    def __init__(self, count, pending=False, pool=''):
        super().__init__()
        self.count, self.pending = count, pending
        self.limit = RULES.get(pool, ROLE).hard
        self.setMinimumHeight(42)
        self.setMinimumWidth(160)
        self.setToolTip(f'条形长度按该卡池 {self.limit} 抽保底计算')

    def fill_width(self, available_width):
        return min(available_width - 2, max(6 if self.pending else 80,
                                           (available_width - 2) * min(self.count / self.limit, 1)))

    def paintEvent(self, event):
        painter = QPainter(self)
        painter.setRenderHint(QPainter.Antialiasing)
        if self.count is None:
            painter.fillRect(self.rect(), QColor('#30354c'))
            painter.setPen(QColor('#b9c3df'))
            painter.drawText(self.rect().adjusted(12, 0, 0, 0), Qt.AlignVCenter, '待完整校准')
            return
        color = "#44bf83" if self.count < 45 else "#edbd46" if self.count < 65 else "#ef6268"
        width = self.fill_width(self.width())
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


class AnalysisPage(ZoomScrollArea):
    def __init__(self, window):
        super().__init__()
        self.w = window
        self.setObjectName("analysisPage")
        self.setWidgetResizable(True)
        self.setFrameShape(QFrame.NoFrame)
        self.setStyleSheet("""
            QGraphicsView, QWidget#analysisBody { background:#101322; border:0; }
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
        # 嵌入图形代理后，内容不再继承视图的样式，必须显式保留深色主题。
        self.body.setStyleSheet(self.styleSheet())
        self.layout = QVBoxLayout(self.body)
        self.layout.setContentsMargins(26, 24, 26, 30)
        self.layout.setSpacing(16)
        self.setWidget(self.body)
        self.mode = 0
        self.pool_index = 0
        self.stats = {}
        self.prefer_scan = True
        self.viewing_scan = False
        self.quality_message = ''
        self._restoring_zoom = True
        preferences = self._preferences()
        try:
            self.row_detail = max(0, min(2, int(preferences.get('row_detail', 0))))
        except (OSError, ValueError, TypeError):
            self.row_detail = 0
        self.zoomChanged.connect(self._zoom_changed)
        self.refresh()
        try:
            self.set_zoom(float(preferences.get('zoom', 1)))
        except (ValueError, TypeError):
            pass
        self._restoring_zoom = False

    def _preferences(self):
        from .data_layout import settings_file
        try:
            value = json.loads(settings_file(self.w.data_dir, 'ui_preferences.json').read_text('utf-8'))
            return value if isinstance(value, dict) else {}
        except (OSError, ValueError):
            return {}

    def _save_preferences(self, **changes):
        from .data_layout import settings_file
        path = settings_file(self.w.data_dir, 'ui_preferences.json', write=True)
        value = self._preferences()
        value.update(changes)
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps(value), encoding='utf-8')

    def _zoom_changed(self, value):
        if hasattr(self, 'zoom_badge'):
            self.zoom_badge.setText(f'{round(value * 100)}%')
        if not self._restoring_zoom:
            self._save_preferences(zoom=value)

    def _notify(self, text, error=False):
        if hasattr(self.w, '_toast'):
            self.w._toast(text, error=error)

    def locate_data_file(self):
        try:
            return reveal_file(Store(self.w.data_dir).records_path(self.w.uid))
        except (OSError, ValueError) as exc:
            self._notify(str(exc), error=True)
            return None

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
        latest = None
        self.viewing_scan = False
        self.quality_message = ''
        try:
            archive = store.load(self.w.uid)
            from .scan_results import load_scan_result
            latest = load_scan_result(self.w.data_dir, self.w.uid)
            if latest and (not latest.get('scan_preview') or latest.get('archive_hash') != archive._storage_token['records']):
                latest = None
            self.viewing_scan = bool(latest and self.prefer_scan)
            document = latest if self.viewing_scan else archive
            try:
                self.stats = build_stats(document, load_banners(self.w.data_dir), load_policy(self.w.data_dir))
            except (ValueError, TypeError, AttributeError, KeyError):
                if not self.viewing_scan:
                    raise
                # 结果视图属于派生数据；它损坏时仍应能打开正式档案。
                latest = None
                self.viewing_scan = False
                self.stats = build_stats(archive, load_banners(self.w.data_dir), load_policy(self.w.data_dir))
            if self.viewing_scan:
                incomplete = [pool for pool, value in latest.get('scan_results', {}).items() if not value.get('complete')]
                unknown = self.stats.get('totals', {}).get('unknown', 0)
                self.quality_message = (f'本次已读结果已保留：{unknown} 条星级尚未确认，只有受影响的出金区间暂不计算。'
                    '可确认的结果正常展示；其他卡池保留已保存历史。' +
                    ('读取不完整的卡池：' + '、'.join(incomplete) + '，条目数不代表完整抽数。' if incomplete else '当前窗口页数已核对。'))
                if latest.get('unassigned_frames'):
                    self.quality_message += f'另有 {latest["unassigned_frames"]} 个无法定位画面，未当成抽卡次数。'
        except (OSError, ValueError, TypeError, AttributeError, KeyError, StateCorruptError) as exc:
            self.stats = {'empty': True}
            self.load_error = str(exc)
        head = QWidget()
        row = QHBoxLayout(head)
        row.setContentsMargins(0, 0, 0, 0)
        row.addWidget(label("本次识别结果" if self.viewing_scan else "观测档案", 23, bold=True))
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
        tools = QWidget()
        controls = QHBoxLayout(tools)
        controls.setContentsMargins(0, 0, 0, 0)
        if latest:
            view = dark_combo()
            view.addItems(['本次识别结果', '已保存历史档案'])
            view.setCurrentIndex(0 if self.prefer_scan else 1)
            view.currentIndexChanged.connect(self._result_view_changed)
            controls.addWidget(view)
        locate = QPushButton('定位数据文件')
        locate.clicked.connect(self.locate_data_file)
        controls.addWidget(locate)
        export = QPushButton('导出完整长图')
        export.setEnabled(not self.stats.get('empty'))
        export.clicked.connect(self.export_pool_image)
        controls.addWidget(export)
        controls.addStretch()
        minus = QPushButton('−')
        minus.setToolTip('缩小页面（Ctrl＋滚轮向下）')
        minus.clicked.connect(lambda: self.set_zoom(self.zoom_factor - .1))
        controls.addWidget(minus)
        self.zoom_badge = QPushButton(f'{round(self.zoom_factor * 100)}%')
        self.zoom_badge.setToolTip('点击或按 Ctrl＋0 恢复 100%')
        self.zoom_badge.clicked.connect(lambda: self.set_zoom(1))
        controls.addWidget(self.zoom_badge)
        plus = QPushButton('+')
        plus.setToolTip('放大页面（Ctrl＋滚轮向上）')
        plus.clicked.connect(lambda: self.set_zoom(self.zoom_factor + .1))
        controls.addWidget(plus)
        self.layout.addWidget(tools)
        if self.stats.get("empty"):
            box, layout = panel()
            layout.addWidget(label('档案暂时无法读取' if self.load_error else "还没有观测记录", 26, GOLD, True))
            notice = label(f'请到「设置 → 本地自检」检查或恢复备份：{self.load_error}' if self.load_error else
                           "在「采集」页导入后，抽卡分析会直接显示在这里。", 14, DIM)
            notice.setWordWrap(True)
            layout.addWidget(notice)
            self.layout.addWidget(box)
            self.layout.addStretch()
            return
        self.layout.addWidget(self._hero())
        try:
            state = store.load_state(self.w.uid)
            pending = [pool for pool, item in state.get('pools', {}).items() if item.get('pending_scan')]
            if state.get('pending_manual_scan'):
                pending.append('无法定位的手动页面')
            message = ('有采集结果尚未入库：' + '、'.join(pending) +
                       '。可切换查看本次识别结果，已确认历史会保留。') if pending else ''
        except (OSError, ValueError, StateCorruptError) as exc:
            message = f'档案状态需要核验：{exc}。请到设置页自检或恢复备份。'
        if self.viewing_scan:
            message = self.quality_message
        if message:
            notice = label(message, 12, GOLD)
            notice.setWordWrap(True)
            self.layout.addWidget(notice)
        if self.stats.get('unverified_pools'):
            text = ('这些卡池的位置证据尚不连续：' + '、'.join(self.stats['unverified_pools']) +
                    '。已读条目保留，条目数不代表完整抽数。') if self.viewing_scan else (
                    '以下旧 OCR 档案尚无可靠抽卡序号，出金间隔暂不显示：' + '、'.join(self.stats['unverified_pools']) +
                    '。请完整重扫校准；当前记录条数仅表示档案条数。')
            notice = label(text, 12, GOLD)
            notice.setWordWrap(True)
            self.layout.addWidget(notice)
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

    def _result_view_changed(self, index):
        self.prefer_scan = index == 0
        self.refresh()

    def _account_changed(self, _index):
        self.w.uid = self.accounts.currentData() or ""
        self.w.data.refresh()
        self.refresh()

    def _detail_changed(self, index):
        self.row_detail = index
        self._save_preferences(row_detail=index)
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
        self.sync_content()

    def _hero(self):
        box, layout = panel("hero")
        top = QHBoxLayout()
        main = QVBoxLayout()
        main.addWidget(label("经分析，你的抽卡运气为", 14, DIM))
        totals = self.stats["totals"]
        title = label(totals["grade"], 34, GOLD, True)
        title.setWordWrap(True)
        main.addWidget(title)
        for text, value, unit in [("当前展示条目" if self.viewing_scan else "总抽卡数", totals["pulls"], "条" if self.viewing_scan else "抽"),
                                  ("平均出金", totals["avg_pity"] or "—", "抽/金"),
                                  ("已确认五星" if totals.get('unknown') else "五星总数", totals["five"], "金")]:
            line = QHBoxLayout()
            caption = label(text, 15, "#b8c3de")
            if text == '平均出金':
                caption.setToolTip('排除新手池；仅统计已确认的完整出金区间，未知区间不参与平均。')
            line.addWidget(caption)
            line.addWidget(label(f"{value} {unit}", 23, GOLD, True))
            line.addStretch()
            main.addLayout(line)
        top.addLayout(main, 1)
        latest = QHBoxLayout()
        latest.setSpacing(18)
        up = next((f for f in reversed(self.stats['fives']) if f['pool'] in ('弦定观测', '羁点观测')), None)
        standard = next((f for f in reversed(self.stats['fives']) if f['pool'] in ('角色常驻', '灵子常驻', '新手观测')), None)
        latest.addWidget(self._latest_tile('最新 UP', up, 'latestUp'))
        latest.addWidget(self._latest_tile('最新常驻', standard, 'latestStandard'))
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

    def _latest_tile(self, title, five, object_name):
        tile = QWidget()
        tile.setObjectName(object_name)
        tile.setFixedWidth(140)
        layout = QVBoxLayout(tile)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(10)
        name = five['name'] if five else '?'
        layout.addWidget(self.avatar(name, 106), 0, Qt.AlignCenter)
        layout.addWidget(label(title, 14, GOLD), 0, Qt.AlignCenter)
        caption = label(name if five else '暂无记录', 16, bold=True)
        caption.setWordWrap(True)
        caption.setAlignment(Qt.AlignCenter)
        layout.addWidget(caption)
        layout.addStretch()
        tile.setToolTip(f'{five["pool"]} · {five["time"]}' if five else '当前档案没有这类五星记录')
        return tile

    def _five_star_roster(self):
        """五星汇总同时服务于普通分析页和完整长图，始终使用当前账号数据。"""
        roster, roster_layout = panel()
        roster.setProperty('exportSection', 'fiveStarRoster')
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
        return roster

    def _summary(self):
        page = QWidget()
        layout = QVBoxLayout(page)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(16)
        layout.addWidget(self._five_star_roster())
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
                                                     four=pool.get('current_four_characters', {}), pool=category))
        for five in reversed(self.stats["fives"]):
            if five["pool"] == category:
                self.history_layout.addWidget(self._pull_row(five["name"], five["pity"], five=five, pool=category))
        self.history_layout.addWidget(label("● 欧（<45 抽）    ● 平（45–64 抽）    ● 非（≥65 抽）", 11, DIM))

    def _pull_row(self, name, count, pending=False, five=None, four=None, pool=''):
        widget = QWidget()
        row = QHBoxLayout(widget)
        row.setContentsMargins(0, 2, 0, 2)
        row.setSpacing(12)
        row.addWidget(self.avatar(name, 50))
        content = QVBoxLayout()
        content.setSpacing(1)
        content.addWidget(PityBar(count, pending, pool))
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
            grade = ('部分待确认' if p.get('unknown') or (p.get('five') and not avg) else '待校准' if p and not p.get('sequence_verified', True)
                     else _grade(avg)[0] if avg else '欧非守恒')
            badge = label(grade, 17, '#332607', True)
            badge.setStyleSheet(badge.styleSheet() + 'background:#efbf61;border-radius:12px;padding:8px 12px;')
            header.addWidget(badge)
            header.addWidget(label(category, 16, bold=True))
            header.addStretch(1)
            for value, title in [(p.get('pulls', 0), '总抽数'),
                                 (f'{avg:.1f} 抽' if p.get('five') and p.get('sequence_verified', True) else '—', '每金花费'),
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
            pending = p.get('current_pity', 0)
            flow.addWidget(self._portrait_tile('?', f'垫{pending}' if pending is not None else '待校准', '当前已垫抽数'))
            for five in reversed(self.stats['fives']):
                if five['pool'] == category:
                    flow.addWidget(self._portrait_tile(five['name'], str(five['pity']) if five['pity'] is not None else '待校准',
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
            for col, value in enumerate(['灵子常驻' if p['name'] == '灵子常驻' else p['name'], p['pulls'], p['five'], p['four'],
                                         p['avg_pity'] or '—', p['current_pity']]):
                item = QTableWidgetItem(str(value) if value is not None else '—')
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
        for text in ['角色池期望 58.3抽', '灵子池期望 46.7抽']:
            item = label(text, 13, GOLD)
            item.setToolTip('固定参考期望值；不代表本账号的实际平均出金。')
            rate_flow.addWidget(item)
        layout.addWidget(rates)
        note = label("统计仅基于已导入记录；历史不完整时，最早一段出金抽数可能偏低。运气分级仅供参考。", 12, DIM)
        note.setWordWrap(True)
        layout.addWidget(note)
        self._stat_modules(layout)
        layout.addWidget(self._pool_summaries())
        return box

    def _pool_summaries(self, exporting=False):
        body = QWidget()
        body.setObjectName('analysisBody' if exporting else 'poolSummaries')
        layout = QVBoxLayout(body)
        layout.setContentsMargins(22, 20, 22, 20) if exporting else layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(16)
        if exporting:
            header = QWidget()
            header_layout = QHBoxLayout(header)
            header_layout.setContentsMargins(0, 0, 0, 0)
            title = label('蓝色星原 · 本次识别结果' if self.viewing_scan else '蓝色星原 · 抽卡分析', 24, GOLD, True)
            title.setObjectName('exportTitle')
            uid = label(f'UID：{self.w.uid or "未标注"}', 13, DIM)
            uid.setObjectName('exportUid')
            header_layout.addWidget(title)
            header_layout.addStretch()
            header_layout.addWidget(uid, 0, Qt.AlignRight | Qt.AlignVCenter)
            layout.addWidget(header)
            if self.viewing_scan:
                notice = label(self.quality_message, 12, GOLD)
                notice.setWordWrap(True)
                layout.addWidget(notice)
            overview = self._hero()
            overview.setProperty('exportSection', 'overview')
            layout.addWidget(overview)
            layout.addWidget(self._five_star_roster())
        by_name = {p['name']: p for p in self.stats['pools']}
        for category in POOL_CATEGORIES:
            summary, section = panel()
            summary.setProperty('poolCategory', category)
            summary.setProperty('exportSection', 'pool')
            section.addWidget(label(category, 18, GOLD, True))
            pool = by_name.get(category, {})
            section.addWidget(label(f"共 {pool.get('pulls', 0)} 抽 · {pool.get('five', 0)} 金 · 平均出金 {pool.get('avg_pity') or '—'} 抽", 13, DIM))
            section.addWidget(self._pull_row('?', pool.get('current_pity', 0), pending=True,
                                           four=pool.get('current_four_characters', {}), pool=category))
            for five in reversed(self.stats['fives']):
                if five['pool'] == category:
                    section.addWidget(self._pull_row(five['name'], five['pity'], five=five, pool=category))
            layout.addWidget(summary)
        if exporting:
            layout.addWidget(label('最新记录在上 · ' + str(self.stats.get('exported_at', '')), 11, DIM))
        return body

    def export_pool_image_to(self, destination, width=1100):
        if self.stats.get('empty'):
            raise ValueError('当前账号没有可导出的记录')
        body = self._pool_summaries(exporting=True)
        try:
            body.setStyleSheet(self.styleSheet())
            body.ensurePolished()
            layout = body.layout()
            width = max(int(width), body.minimumSizeHint().width())
            body.resize(width, 1)
            layout.activate()
            height = max(layout.minimumSize().height(), layout.heightForWidth(width), layout.sizeHint().height())
            body.resize(width, height)
            layout.activate()
            if body.height() != height:
                raise ValueError('长图超过界面尺寸上限，无法完整导出')
            return save_widget_png(body, destination)
        finally:
            body.hide()
            body.deleteLater()

    def export_pool_image(self):
        from datetime import datetime
        from PySide6.QtWidgets import QFileDialog, QApplication
        if self.stats.get('empty'):
            self._notify('当前账号没有可导出的记录', error=True)
            return
        folder = Path(self.w.data_dir) / 'exports'
        folder.mkdir(parents=True, exist_ok=True)
        path, _ = QFileDialog.getSaveFileName(self, '导出完整抽卡分析长图',
            str(folder / f'gacha-analysis-{datetime.now():%Y%m%d-%H%M%S}.png'), 'PNG 图片 (*.png)')
        if not path:
            return
        if not path.lower().endswith('.png'):
            path += '.png'
        QApplication.setOverrideCursor(Qt.WaitCursor)
        try:
            result = self.export_pool_image_to(path)
            self._notify(f'已导出完整分析长图（{result["width"]}×{result["height"]}）：{path}')
        except Exception as exc:
            self._notify(f'长图导出失败：{exc}', error=True)
        finally:
            QApplication.restoreOverrideCursor()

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
        sample = label(f'不含新手池 · 样本 {d["samples"]} 金（角色 {d["role"]} / 灵子 {d["weapon"]}）', 12, DIM)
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
