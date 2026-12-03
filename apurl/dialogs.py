"""深色数据导入与角色管理对话框。"""
import json
import re
from datetime import datetime
from pathlib import Path

from PySide6.QtCore import Qt, QThread, Signal
from PySide6.QtWidgets import (QComboBox, QDialog, QFileDialog, QHBoxLayout, QLabel,
    QLineEdit, QPlainTextEdit, QPushButton, QTableWidget, QTableWidgetItem,
    QTabWidget, QVBoxLayout, QWidget, QHeaderView)

from .banners import load_policy, save_policy
from .characters import catalog, sync_wiki, add_character
from .importer import EXAMPLE, preview_import, extract
from .models import POOL_CATEGORIES
from .store import Store

DARK = """
QDialog,QWidget#form {background:#171b2c;color:#e8eaf7;}
QLabel {color:#c7d1ed;background:transparent;}
QLineEdit,QPlainTextEdit,QTableWidget,QComboBox {background:#222940;color:#e7edff;
 border:1px solid #424c6c;border-radius:5px;padding:6px;selection-background-color:#65552f;selection-color:white;}
QComboBox QAbstractItemView {background:#222940;color:#e7edff;selection-background-color:#645432;selection-color:white;}
QHeaderView::section {background:#2b344f;color:#dce6ff;border:0;padding:8px;}
QPushButton {background:#303a56;color:#e9edfa;border:1px solid #505b7a;border-radius:7px;padding:9px 15px;}
QPushButton#confirm {background:#eabd64;color:#201a10;font-weight:700;}
QPushButton:disabled {background:#303344;color:#777f99;}
QTabWidget::pane {border:1px solid #424c6c;background:#171b2c;}
QTabBar::tab {background:#242c45;color:#aab9dc;padding:10px 18px;}
QTabBar::tab:selected {color:#f5c766;background:#303953;}
QTableCornerButton::section {background:#2b344f;border:0;}
QScrollBar:vertical {background:#171b2c;width:11px;}
QScrollBar::handle:vertical {background:#4a5575;min-height:24px;border-radius:5px;}
QScrollBar::add-line:vertical,QScrollBar::sub-line:vertical {height:0;}
"""


def button(text, fn, row, confirm=False):
    widget = QPushButton(text)
    if confirm:
        widget.setObjectName('confirm')
    widget.clicked.connect(fn)
    row.addWidget(widget)
    return widget


class DarkTitleBar(QWidget):
    def __init__(self, dialog):
        super().__init__(dialog)
        self.dialog = dialog
        self.drag_offset = None
        self.setFixedHeight(38)
        self.setStyleSheet('background:#202438;')
        row = QHBoxLayout(self)
        row.setContentsMargins(8, 0, 0, 0)
        title = QLabel(dialog.windowTitle())
        title.setAttribute(Qt.WA_TransparentForMouseEvents)
        row.addWidget(title)
        row.addStretch()
        close = QPushButton('×')
        close.setFixedSize(36, 30)
        close.setStyleSheet('QPushButton{background:transparent;color:#e8eaf7;border:0;font-size:22px;padding:0;} QPushButton:hover{background:#ad3542;}')
        close.clicked.connect(dialog.reject)
        row.addWidget(close)

    def mousePressEvent(self, event):
        if event.button() == Qt.LeftButton:
            handle = self.dialog.windowHandle()
            if not handle or not handle.startSystemMove():
                self.drag_offset = event.globalPosition().toPoint() - self.dialog.pos()

    def mouseMoveEvent(self, event):
        if self.drag_offset is not None and event.buttons() & Qt.LeftButton:
            self.dialog.move(event.globalPosition().toPoint() - self.drag_offset)

    def mouseReleaseEvent(self, event):
        self.drag_offset = None


class DarkDialog(QDialog):
    def __init__(self, parent=None):
        super().__init__(parent)
        self.setWindowFlag(Qt.FramelessWindowHint, True)
        self.setSizeGripEnabled(True)
        self.title_bar = None

    def showEvent(self, event):
        if self.title_bar is None:
            self.title_bar = DarkTitleBar(self)
            self.layout().insertWidget(0, self.title_bar)
        super().showEvent(event)


class UidDialog(DarkDialog):
    """采集前补齐账号；重试和手动输入都不会复用上一次的 UID。"""
    def __init__(self, parent=None):
        super().__init__(parent)
        self.setWindowTitle('未能识别 UID')
        self.setStyleSheet(DARK)
        self.setMinimumWidth(520)
        self.retry = False
        self.value = ''
        layout = QVBoxLayout(self)
        note = QLabel('尚未发送自动点击，也没有写入抽卡档案。\n可以重新识别，或输入游戏界面中显示的 UID。')
        note.setWordWrap(True)
        layout.addWidget(note)
        layout.addWidget(QLabel('游戏 UID（1～32 位数字）'))
        self.input = QLineEdit()
        self.input.setPlaceholderText('请输入当前账号的 UID')
        self.input.setMaxLength(32)
        self.input.returnPressed.connect(self._confirm)
        layout.addWidget(self.input)
        self.status = QLabel('手动 UID 仅用于本次采集，不会覆盖其他账号。')
        self.status.setWordWrap(True)
        layout.addWidget(self.status)
        controls = QHBoxLayout()
        button('重新识别', self._retry, controls)
        controls.addStretch()
        button('取消采集', self.reject, controls)
        button('使用此 UID', self._confirm, controls, True)
        layout.addLayout(controls)
        self.input.setFocus()

    def _retry(self):
        self.retry = True
        self.reject()

    def _confirm(self):
        value = self.input.text().strip()
        if not value.isdigit() or not 1 <= len(value) <= 32:
            self.status.setText('UID 必须是 1～32 位数字，请核对后再试。')
            return
        self.value = value
        self.accept()


class JsonImportDialog(DarkDialog):
    def __init__(self, data_dir, uid, parent=None):
        super().__init__(parent)
        self.data_dir, self.preview = Path(data_dir), None
        self.setWindowTitle('JSON 新增导入 · 先预览再写入')
        self.setStyleSheet(DARK)
        self.resize(940, 760)
        layout = QVBoxLayout(self)
        layout.addWidget(QLabel('支持字段别名、数组或嵌套 records/list/data；重复导入会去重，不替换已有档案。'))
        tabs = QTabWidget()
        sample = QPlainTextEdit(EXAMPLE)
        sample.setReadOnly(True)
        tabs.addTab(sample, 'JSON 格式示例')  # 默认先展示样式。
        self.input = QPlainTextEdit()
        self.input.setPlaceholderText('粘贴你的 JSON，或点击下方「选择 JSON 文件」')
        tabs.addTab(self.input, '待导入 JSON')
        layout.addWidget(tabs, 2)
        tools = QHBoxLayout()
        button('选择 JSON 文件', lambda: self._open(tabs), tools)
        tools.addWidget(QLabel('目标 UID'))
        self.uid = QLineEdit(uid)
        self.uid.setPlaceholderText('留空使用文件 UID / 通用档案')
        tools.addWidget(self.uid)
        self.category = QComboBox()
        self.category.addItem('使用文件中的分类', '')
        for category in POOL_CATEGORIES:
            self.category.addItem(f'缺少分类时归入：{category}', category)
        tools.addWidget(self.category)
        button('适配并预览', self._preview, tools)
        layout.addLayout(tools)
        self.table = QTableWidget(0, 5)
        self.table.setHorizontalHeaderLabels(['分类', '时间', '名称', '类型', '星级'])
        self.table.horizontalHeader().setSectionResizeMode(QHeaderView.Stretch)
        self.table.setEditTriggers(QTableWidget.NoEditTriggers)
        self.table.verticalHeader().hide()
        layout.addWidget(self.table, 2)
        self.status = QLabel('尚未预览。文件或字段不符合预期时，会在这里列出原因。')
        self.status.setWordWrap(True)
        layout.addWidget(self.status)
        row = QHBoxLayout()
        row.addStretch()
        button('取消', self.reject, row)
        self.confirm = button('确认新增', self.accept, row, True)
        self.confirm.setEnabled(False)
        layout.addLayout(row)
        self.input.textChanged.connect(self._invalidate)
        self.uid.textChanged.connect(self._invalidate)
        self.category.currentIndexChanged.connect(self._invalidate)

    def _invalidate(self, *_):
        self.preview = None
        self.confirm.setEnabled(False)

    def _open(self, tabs):
        path, _ = QFileDialog.getOpenFileName(self, '选择 JSON', '', 'JSON 文件 (*.json);;所有文件 (*)')
        if path:
            try:
                self.input.setPlainText(Path(path).read_text(encoding='utf-8-sig'))
                payload = json.loads(self.input.toPlainText())
                _, uid = extract(payload)
                if uid:
                    self.uid.setText(uid)
                tabs.setCurrentIndex(1)
            except (OSError, ValueError) as exc:
                self.status.setText(f'读取失败：{exc}')

    def _preview(self):
        self._invalidate()
        try:
            preview = preview_import(json.loads(self.input.toPlainText().lstrip('\ufeff')),
                                     Store(self.data_dir), self.uid.text(), self.category.currentData())
            self.preview = preview
            rows = preview.rows[:200]
            self.table.setRowCount(len(rows))
            for i, item in enumerate(rows):
                for j, value in enumerate([item.pool_category, item.time, item.name, item.type, item.stars]):
                    self.table.setItem(i, j, QTableWidgetItem(str(value)))
            n = preview.result['new']
            text = f'目标 UID：{preview.uid or "通用档案"}；有效 {len(preview.rows)} 条，预计新增 {n} 条，已有 {len(preview.rows)-n} 条，错误跳过 {len(preview.errors)} 条。'
            if len(preview.rows) > 200:
                text += ' 表格仅预览前 200 条。'
            self.status.setText(text + ('\n' + '\n'.join(preview.errors[:5]) if preview.errors else ''))
            self.confirm.setText(f'确认新增 {n} 条' + (f'（跳过 {len(preview.errors)} 条错误）' if preview.errors else ''))
            self.confirm.setEnabled(bool(n))
        except (ValueError, TypeError, KeyError) as exc:
            self.status.setText(f'无法导入：{exc}')


class WikiWorker(QThread):
    result = Signal(str)

    def __init__(self, data_dir, parent):
        super().__init__(parent)
        self.data_dir = data_dir

    def run(self):
        try:
            self.result.emit(f'Wiki 同步完成：{sync_wiki(self.data_dir)} 个角色。未知星级或分类保留为待确认。')
        except Exception as exc:
            self.result.emit(f'Wiki 同步失败，已保留本地目录：{exc}')


class CharacterDialog(DarkDialog):
    def __init__(self, data_dir, parent=None):
        super().__init__(parent)
        self.data_dir = Path(data_dir)
        self.policy = load_policy(data_dir)
        self.pending = {}
        self.worker = None
        self.setWindowTitle('角色分类与历史 UP 规则')
        self.setStyleSheet(DARK)
        self.resize(1060, 740)
        layout = QVBoxLayout(self)
        note = QLabel('目录来自本地索引、抽卡记录和 Wiki 缓存；仅点击「同步 Wiki」联网。角色是否限定与某期是否 UP 分开配置。')
        note.setWordWrap(True)
        layout.addWidget(note)
        self.tabs = QTabWidget()
        roles = QWidget()
        roles.setObjectName('form')
        form = QVBoxLayout(roles)
        search = QHBoxLayout()
        self.search = QLineEdit()
        self.search.setPlaceholderText('搜索角色名')
        search.addWidget(self.search)
        self.filter = QComboBox()
        self.filter.addItems(['五星', '四星', '全部', '待确认'])
        search.addWidget(self.filter)
        self.sync = button('同步 Wiki', self._sync, search)
        button('采用 Wiki 分类建议', self._adopt_wiki, search)
        form.addLayout(search)
        self.table = QTableWidget(0, 5)
        self.table.setHorizontalHeaderLabels(['角色', '星级', '角色分类', '转常驻日期（可空）', '目录来源'])
        self.table.verticalHeader().hide()
        self.table.horizontalHeader().setSectionResizeMode(QHeaderView.Stretch)
        form.addWidget(self.table)
        add = QHBoxLayout()
        self.new_name = QLineEdit()
        self.new_name.setPlaceholderText('新角色名称，例如源千代')
        add.addWidget(self.new_name)
        self.new_stars = QComboBox()
        self.new_stars.addItems(['5', '4'])
        add.addWidget(self.new_stars)
        button('添加到目录', self._add, add)
        form.addLayout(add)
        self.tabs.addTab(roles, '角色分类')
        rules = QWidget()
        rules.setObjectName('form')
        form = QVBoxLayout(rules)
        explanation = QLabel('UP 名单按卡池和日期生效；日期留空表示不限。历史限定转常驻后，旧记录仍按获得时的身份统计。')
        explanation.setWordWrap(True)
        form.addWidget(explanation)
        self.rules = QTableWidget(0, 5)
        self.rules.setHorizontalHeaderLabels(['卡池分类', '卡池名称（可空）', '开始日期', '结束日期', 'UP 角色（逗号分隔）'])
        self.rules.verticalHeader().hide()
        self.rules.horizontalHeader().setSectionResizeMode(QHeaderView.Stretch)
        form.addWidget(self.rules)
        controls = QHBoxLayout()
        button('新增 UP 规则', lambda: self._add_rule({}), controls)
        button('删除选中规则', self._delete_rule, controls)
        form.addLayout(controls)
        self.tabs.addTab(rules, '卡池 UP 规则')
        layout.addWidget(self.tabs)
        self.status = QLabel('五星、四星和待确认分开管理；Wiki 新增角色不会自动被认定为已上线或进入常驻。')
        self.status.setWordWrap(True)
        layout.addWidget(self.status)
        buttons = QHBoxLayout()
        buttons.addStretch()
        self.cancel = button('取消', self.reject, buttons)
        self.save = button('保存', self._save, buttons, True)
        layout.addLayout(buttons)
        self.entries = catalog(data_dir)
        for name in self.policy.get('limited', []):
            self.entries.setdefault(name, dict(stars=5, source='原限定名单'))
        self._populate()
        old_rules = self.policy.get('rules', [])
        if not old_rules and self.policy.get('limited'):
            old_rules = [dict(category='弦定观测', up=self.policy['limited'])]
        for rule in old_rules:
            self._add_rule(rule)
        self.search.textChanged.connect(self._filter)
        self.filter.currentIndexChanged.connect(self._filter)

    def _populate(self):
        self.table.setRowCount(0)
        for name, info in sorted(self.entries.items()):
            row = self.table.rowCount()
            self.table.insertRow(row)
            item = QTableWidgetItem(name)
            item.setFlags(item.flags() & ~Qt.ItemIsEditable)
            self.table.setItem(row, 0, item)
            stars = QComboBox()
            for title, value in [('待确认', 0), ('五星', 5), ('四星', 4)]:
                stars.addItem(title, value)
            role = self.policy.get('roles', {}).get(name, {})
            stars.setCurrentIndex(max(0, stars.findData(role.get('stars', info.get('stars', 0)))))
            self.table.setCellWidget(row, 1, stars)
            kind = QComboBox()
            for title, value in [('待确认', 'unknown'), ('限定五星', 'limited'), ('常驻五星', 'standard'), ('四星', 'four')]:
                kind.addItem(title, value)
            default = 'limited' if name in self.policy.get('limited', []) else 'unknown'
            kind.setCurrentIndex(max(0, kind.findData(role.get('classification', 'four' if stars.currentData() == 4 else default))))
            self.table.setCellWidget(row, 2, kind)
            self.table.setItem(row, 3, QTableWidgetItem(role.get('standard_since', '')))
            self.table.setItem(row, 4, QTableWidgetItem(info.get('source', '本地')))
            self.table.item(row, 4).setToolTip(f"Wiki 建议：{info.get('suggested_classification', '未提供')}；实装日期：{info.get('release_date') or '未提供'}。建议需手动采用。")
            stars.currentIndexChanged.connect(self._filter)
        self._filter()

    def _adopt_wiki(self):
        count = 0
        for row in range(self.table.rowCount()):
            info = self.entries[self.table.item(row, 0).text()]
            combo = self.table.cellWidget(row, 2)
            suggestion = info.get('suggested_classification', 'unknown')
            if combo.currentData() == 'unknown' and suggestion in ('limited', 'standard'):
                combo.setCurrentIndex(combo.findData(suggestion))
                count += 1
        self.status.setText(f'已暂用 {count} 个待确认角色的 Wiki 建议；检查后点保存。已有分类与转常驻日期保持不变。')
        self._filter()

    def _filter(self, *_):
        text, mode = self.search.text().strip(), self.filter.currentIndex()
        for row in range(self.table.rowCount()):
            star = self.table.cellWidget(row, 1).currentData()
            kind = self.table.cellWidget(row, 2).currentData()
            visible = (not text or text in self.table.item(row, 0).text()) and (
                mode == 2 or mode == 0 and star == 5 or mode == 1 and star == 4 or mode == 3 and (star == 0 or kind == 'unknown'))
            self.table.setRowHidden(row, not visible)

    def _add(self):
        name = self.new_name.text().strip()
        if not name:
            return
        self.pending[name] = int(self.new_stars.currentText())
        # 保留表格中尚未保存的修改。
        self.policy['roles'] = self._roles()
        self.entries[name] = dict(stars=self.pending[name], source='手动补充')
        self._populate()
        self.new_name.clear()
        self.search.setText(name)
        self.filter.setCurrentIndex(2)

    def _add_rule(self, rule):
        row = self.rules.rowCount()
        self.rules.insertRow(row)
        combo = QComboBox()
        combo.addItems(POOL_CATEGORIES)
        combo.setCurrentText(rule.get('category', '弦定观测'))
        self.rules.setCellWidget(row, 0, combo)
        for col, key in [(1, 'pool_name'), (2, 'start'), (3, 'end')]:
            self.rules.setItem(row, col, QTableWidgetItem(rule.get(key, '')))
        self.rules.setItem(row, 4, QTableWidgetItem('、'.join(rule.get('up', []))))

    def _delete_rule(self):
        row = self.rules.currentRow()
        if row >= 0:
            self.rules.removeRow(row)

    def _roles(self):
        result = {}
        for row in range(self.table.rowCount()):
            result[self.table.item(row, 0).text()] = dict(stars=self.table.cellWidget(row, 1).currentData(),
                classification='four' if self.table.cellWidget(row, 1).currentData() == 4 else self.table.cellWidget(row, 2).currentData(),
                standard_since=self.table.item(row, 3).text().strip())
        return result

    def _save(self):
        try:
            roles, rules = self._roles(), []
            for role in roles.values():
                if role['standard_since']:
                    datetime.strptime(role['standard_since'], '%Y-%m-%d')
            for row in range(self.rules.rowCount()):
                rule = dict(category=self.rules.cellWidget(row, 0).currentText(),
                    pool_name=self.rules.item(row, 1).text().strip(), start=self.rules.item(row, 2).text().strip(),
                    end=self.rules.item(row, 3).text().strip(),
                    up=[n.strip() for n in re.split('[,，、]', self.rules.item(row, 4).text()) if n.strip()])
                for key in ['start', 'end']:
                    if rule[key]:
                        datetime.strptime(rule[key], '%Y-%m-%d')
                if rule['start'] and rule['end'] and rule['start'] > rule['end']:
                    raise ValueError('开始日期不能晚于结束日期')
                if rule['up']:
                    rules.append(rule)
            save_policy(self.data_dir, dict(version=2, roles=roles, rules=rules,
                limited=[name for name, role in roles.items() if role['classification'] == 'limited']))
            for name, stars in self.pending.items():
                add_character(self.data_dir, name, stars)
            self.accept()
        except ValueError as exc:
            self.status.setText(f'保存失败，请使用 YYYY-MM-DD 日期：{exc}')

    def _sync(self):
        self.policy['roles'] = self._roles()
        self.worker = WikiWorker(self.data_dir, self)
        self.sync.setEnabled(False)
        self.save.setEnabled(False)
        self.cancel.setEnabled(False)
        self.status.setText('正在同步 Wiki 目录；本地抽卡记录不会上传。请等待同步结束。')
        self.worker.result.connect(self.status.setText)
        self.worker.finished.connect(self._synced)
        self.worker.start()

    def _synced(self):
        self.entries.update(catalog(self.data_dir))
        self._populate()
        self.sync.setEnabled(True)
        self.save.setEnabled(True)
        self.cancel.setEnabled(True)

    def reject(self):
        if self.worker and self.worker.isRunning():
            return
        super().reject()

    def closeEvent(self, event):
        if self.worker and self.worker.isRunning():
            event.ignore()
        else:
            super().closeEvent(event)
