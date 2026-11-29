"""本地历史自检、修改预览和备份恢复。"""
import json
from dataclasses import asdict

from PySide6.QtCore import Qt
from PySide6.QtWidgets import QHBoxLayout, QLabel, QPlainTextEdit, QTableWidget, QTableWidgetItem, QVBoxLayout, QFileDialog, QHeaderView

from .audit import inspect_history, file_digest, preview_fixes, apply_fixes
from .dialogs import DarkDialog, DARK, button
from .models import POOL_CATEGORIES
from .store import Store


class AuditDialog(DarkDialog):
    def __init__(self, data_dir, uid, parent=None):
        super().__init__(parent)
        self.store, self.uid = Store(data_dir), uid
        self.findings, self.doc = [], None
        self.changed = False
        self.pending_restore = None
        self.pending_restore_state = None
        self.setWindowTitle('本地 JSON 历史自检 · 建议需确认')
        self.setStyleSheet(DARK)
        self.resize(1100, 780)
        layout = QVBoxLayout(self)
        note = QLabel('检查名称错字、星级、时间、位置重复和扫描数量。普通同分钟同名抽卡不会自动删除；所有修改先预览、再备份保存。')
        note.setWordWrap(True)
        layout.addWidget(note)
        tools = QHBoxLayout()
        button('重新自检', self.scan, tools)
        button('勾选名称建议', self.select_names, tools)
        button('预览所选修改', self.preview, tools)
        button('从备份恢复…', self.restore, tools)
        button('导出自检报告', self.export_report, tools)
        layout.addLayout(tools)
        self.table = QTableWidget(0, 5)
        self.table.setHorizontalHeaderLabels(['选择', '记录位置', '问题类型', '证据', '修改建议'])
        self.table.verticalHeader().hide()
        self.table.setEditTriggers(QTableWidget.NoEditTriggers)
        self.table.horizontalHeader().setSectionResizeMode(QHeaderView.Stretch)
        self.table.horizontalHeader().setSectionResizeMode(0, QHeaderView.ResizeToContents)
        layout.addWidget(self.table, 2)
        self.diff = QPlainTextEdit()
        self.diff.setReadOnly(True)
        self.diff.setPlaceholderText('勾选建议后点击预览。删除建议默认不勾选。')
        layout.addWidget(self.diff, 1)
        self.status = QLabel('')
        self.status.setWordWrap(True)
        layout.addWidget(self.status)
        controls = QHBoxLayout()
        controls.addStretch()
        button('关闭', self.reject, controls)
        self.confirm = button('备份并应用预览', self.apply, controls, True)
        self.confirm.setEnabled(False)
        layout.addLayout(controls)
        self.table.itemChanged.connect(self.invalidate)
        self.scan()

    def invalidate(self, *_):
        self.confirm.setEnabled(False)
        self.pending_restore = None

    def scan(self):
        self.invalidate()
        self.digest = file_digest(self.store, self.uid)
        try:
            self.doc = self.store.load(self.uid)
            self.findings = inspect_history(self.doc, self.store.dir, self.store.latest_scan_counts(self.uid))
            self.table.setRowCount(len(self.findings))
            for index, finding in enumerate(self.findings):
                check = QTableWidgetItem()
                if finding.changes or finding.delete:
                    check.setFlags(Qt.ItemIsUserCheckable | Qt.ItemIsEnabled)
                    check.setCheckState(Qt.Unchecked)
                else:
                    check.setFlags(Qt.NoItemFlags)
                self.table.setItem(index, 0, check)
                row = self.doc['records'][finding.index] if finding.index >= 0 else {}
                if not isinstance(row, dict):
                    row = {}
                location = f'第 {finding.index+1} 条 · {row.get("pool_category", "")} · {row.get("name", "")}' if finding.index >= 0 else '全局'
                for col, text in [(1, location), (2, finding.kind), (3, finding.message), (4, finding.suggestion)]:
                    item = QTableWidgetItem(text)
                    item.setToolTip(text)
                    self.table.setItem(index, col, item)
            self.table.resizeRowsToContents()
            self.diff.clear()
            self.status.setText(f'UID {self.uid or "通用档案"}：{len(self.doc["records"])} 条，发现 {len(self.findings)} 项可疑点。建议不等于已证实错误。')
        except Exception as exc:
            self.doc, self.findings = None, []
            self.table.setRowCount(0)
            self.status.setText(f'JSON 自检失败：{exc}。可选择一份有效备份恢复，当前文件会先另存备份。')

    def selected(self):
        return [finding for index, finding in enumerate(self.findings)
                if self.table.item(index, 0).checkState() == Qt.Checked]

    def select_names(self):
        for index, finding in enumerate(self.findings):
            if finding.kind == '名称疑似 OCR 错字' and finding.changes:
                self.table.item(index, 0).setCheckState(Qt.Checked)

    def preview(self):
        selected = self.selected()
        if not selected or self.doc is None:
            self.status.setText('请先勾选至少一项可执行建议。')
            return
        lines = []
        for finding in selected:
            row = self.doc['records'][finding.index]
            lines.append(f'第 {finding.index+1} 条：' + ('删除此副本' if finding.delete else
                '；'.join(f'{key}: {row.get(key)} → {value}' for key, value in finding.changes.items())))
        proposed = preview_fixes(self.doc, selected)
        self.diff.setPlainText('\n'.join(lines))
        self.status.setText(f'预览：{len(self.doc["records"])} → {len(proposed["records"])} 条。确认后先备份旧记录和状态，再保存。')
        self.confirm.setText('备份并应用预览')
        self.confirm.setEnabled(True)

    def apply(self):
        try:
            if self.pending_restore is not None:
                if file_digest(self.store, self.uid) != self.digest:
                    raise ValueError('档案已改变，请重新选择备份')
                doc = self.pending_restore
                self.store.save(doc, self.uid)
                state = self.pending_restore_state or self.store.load_state(self.uid)
                for pool in POOL_CATEGORIES:
                    state.setdefault('pools', {}).setdefault(pool, {})['count'] = sum(r.get('pool_category') == pool for r in doc['records'])
                self.store.save_state(state, self.uid)
            else:
                apply_fixes(self.store, self.uid, self.selected(), self.digest)
            self.changed = True
            self.accept()
        except Exception as exc:
            self.status.setText(f'未应用修改：{exc}')

    def restore(self):
        from pathlib import Path
        path, _ = QFileDialog.getOpenFileName(self, '选择历史记录备份', str(self.store.dir / 'backups'), '记录 JSON (records*.json)')
        if not path:
            return
        try:
            doc = json.loads(Path(path).read_text(encoding='utf-8'))
            if not isinstance(doc, dict) or not isinstance(doc.get('records'), list) or not all(isinstance(r, dict) for r in doc['records']):
                raise ValueError('备份结构无效')
            if str(doc.get('uid', '')) != self.uid:
                raise ValueError('备份 UID 与当前账号不一致')
            self.pending_restore = doc
            state_path = Path(path).with_name(Path(path).name.replace('records', 'state', 1))
            self.pending_restore_state = json.loads(state_path.read_text('utf-8')) if state_path.exists() else None
            if not isinstance(self.pending_restore_state, dict):
                self.pending_restore_state = None
            self.digest = file_digest(self.store, self.uid)
            self.diff.setPlainText(f'恢复预览\n来源：{Path(path).name}\nUID：{self.uid}\n记录数：{len(doc["records"])}')
            self.confirm.setText('备份当前文件并恢复此版本')
            self.confirm.setEnabled(True)
        except Exception as exc:
            self.status.setText(f'无法恢复：{exc}')

    def export_report(self):
        from pathlib import Path
        path, _ = QFileDialog.getSaveFileName(self, '导出自检建议', 'apurl-audit.json', 'JSON (*.json)')
        if path:
            Path(path).write_text(json.dumps(dict(uid=self.uid, digest=self.digest,
                findings=[asdict(f) for f in self.findings]), ensure_ascii=False, indent=2), encoding='utf-8')
