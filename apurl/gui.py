"""PySide6 + QFluentWidgets 图形界面（和 ok-ww / ok-nte 同一套 UI 技术栈）。"""
from __future__ import annotations

import json
import ctypes
import os
import sys
import threading
from pathlib import Path

from PySide6.QtCore import Qt, QThread, QTimer, Signal
from PySide6.QtGui import QColor, QFont, QIcon
from PySide6.QtWidgets import (
    QApplication, QDialog, QGridLayout, QHBoxLayout, QLabel, QScrollArea, QVBoxLayout, QWidget,
)

try:
    from qfluentwidgets import PlainTextEdit as LogEdit
except ImportError:      # 极简情况下退回原生控件
    from PySide6.QtWidgets import QPlainTextEdit as LogEdit

from qfluentwidgets import (
    CaptionLabel, CheckBox, DoubleSpinBox, FluentIcon as FIF, FluentWindow,
    IndeterminateProgressBar, InfoBar, InfoBarPosition, MessageBoxBase,
    NavigationItemPosition, PrimaryPushButton, PushSettingCard, SegmentedWidget,
    SettingCardGroup, SubtitleLabel, TitleLabel, setTheme, setThemeColor, Theme,
)

from .models import POOL_CATEGORIES
from .paths import asset
from .session import Session, UidRequiredError

VK_F8 = 0x77
VK_F9 = 0x78
GOLD = "#e8b552"
MUTED = "#9a94b8"

# 任务栏身份：窗口其实是 pythonw.exe 创建的，不设这个的话
# 任务栏和 alt-tab 都会画 pythonw.exe 的 Python 图标，而不是我们的。
APP_ID = "SunYu.APUrl.GachaCollector"
ICON_REL = "assets/icon.ico"


def _set_taskbar_identity() -> None:
    """让 shell 把本进程当成独立应用（而不是"一个 pythonw 窗口"）。"""
    if sys.platform != "win32":
        return
    try:
        ctypes.windll.shell32.SetCurrentProcessExplicitAppUserModelID(APP_ID)
    except Exception:
        pass


class CollectWorker(QThread):
    logSignal = Signal(str)
    okSignal = Signal(str, str)
    errSignal = Signal(str)
    uidRequired = Signal()

    def __init__(self, data_dir: Path, cfg: dict, mode: int, pools: list[str]):
        super().__init__()
        self.data_dir = Path(data_dir)
        self.cfg = cfg
        self.mode = mode
        self.pools = pools
        self._stop = threading.Event()

    def stop(self):
        self._stop.set()

    def run(self):
        try:
            s = Session(self.data_dir, self.cfg, log=self.logSignal.emit, stop_event=self._stop)
            s.prepare()
            if self.mode == 0:
                s.collect_auto(self.pools)
            else:
                s.collect_manual()
            result = s.finalize()
            detail = "　".join(f"{k} +{v['new']}" for k, v in result["detail"].items()
                              if v["new"])
            msg = f"新增 {result['new']} 条记录"
            withheld = [name for name, item in result['detail'].items() if item.get('withheld')]
            if withheld:
                if result.get('scan_preview_saved'):
                    msg += '；本次识别结果已显示，部分字段待自动确认；已保存历史保留'
                else:
                    msg += '；部分结果待自动确认，结果视图未能保存，请查看日志；已保存历史保留'
            self.okSignal.emit(msg + ("　" + detail if detail else ""), s.uid)
        except UidRequiredError as exc:
            self.logSignal.emit(str(exc))
            self.uidRequired.emit()
        except Exception as e:
            import traceback
            self.logSignal.emit(traceback.format_exc())
            self.errSignal.emit(f"{type(e).__name__}: {e}")
        finally:
            from .screen import close_capture
            close_capture()


class ResourceUpdateWorker(QThread):
    result = Signal(dict)
    error = Signal(str)

    def __init__(self, data_dir, parent=None):
        super().__init__(parent)
        self.data_dir = data_dir

    def run(self):
        try:
            from .online_resources import update_resources
            self.result.emit(update_resources(self.data_dir))
        except Exception as exc:
            import traceback
            self.error.emit(traceback.format_exc())


class HomePage(QWidget):
    def __init__(self, window: "MainWindow"):
        super().__init__()
        self.setObjectName("homePage")
        self.setAttribute(Qt.WA_StyledBackground, True)
        self.setStyleSheet('QWidget#homePage{background:#202020;}')
        self.w = window
        self._log_fh = None
        self._log_path = None

        lay = QVBoxLayout(self)
        lay.setContentsMargins(30, 22, 30, 22)
        lay.setSpacing(12)

        lay.addWidget(TitleLabel("观测记录采集"))
        cap = CaptionLabel("采集仅截图和模拟点击，不注入进程、不读取游戏网络。采集时窗口沉到底层，结束后自动恢复。")
        cap.setTextColor(MUTED, MUTED)
        lay.addWidget(cap)

        lay.addSpacing(10)
        lay.addWidget(SubtitleLabel("采集方式"))
        self.seg = SegmentedWidget(self)
        self.seg.addItem("auto", "自动切页（脚本翻页）", onClick=lambda: self._on_mode(0))
        self.seg.addItem("manual", "手动切页（自己翻，F9 结束）", onClick=lambda: self._on_mode(1))
        self.seg.setCurrentItem("auto")
        lay.addWidget(self.seg)

        self.hint = CaptionLabel("")
        self.hint.setTextColor(MUTED, MUTED)
        self.hint.setWordWrap(True)
        lay.addWidget(self.hint)

        lay.addSpacing(10)
        lay.addWidget(SubtitleLabel("要扫哪些卡池"))
        row = QHBoxLayout()
        row.setSpacing(18)
        self.chips: dict[str, CheckBox] = {}
        for name in POOL_CATEGORIES:
            cb = CheckBox(name)
            cb.setChecked(True)
            self.chips[name] = cb
            row.addWidget(cb)
        row.addStretch(1)
        lay.addLayout(row)
        self.full_rescan = CheckBox('完整重扫并校准（自动备份旧记录；用于修正 OCR 重复）')
        lay.addWidget(self.full_rescan)

        lay.addSpacing(10)
        lay.addWidget(SubtitleLabel("节奏"))
        row2 = QHBoxLayout()
        row2.setSpacing(10)
        row2.addWidget(CaptionLabel("手动抓图间隔"))
        self.spin_grab = DoubleSpinBox()
        self.spin_grab.setRange(0.03, 2.0)
        self.spin_grab.setSingleStep(0.01)
        self.spin_grab.setDecimals(2)
        self.spin_grab.setValue(float(self.w.cfg.get("manual_interval", .08)))
        self.spin_grab.setSuffix(" s")
        self.spin_grab.setFixedWidth(200)
        row2.addWidget(self.spin_grab)
        row2.addSpacing(20)
        row2.addWidget(CaptionLabel("自动翻页等待"))
        self.spin_page = DoubleSpinBox()
        self.spin_page.setRange(0.4, 5.0)
        self.spin_page.setSingleStep(0.1)
        self.spin_page.setDecimals(1)
        self.spin_page.setValue(1.1)
        self.spin_page.setSuffix(" s")
        self.spin_page.setFixedWidth(200)
        row2.addWidget(self.spin_page)
        row2.addStretch(1)
        lay.addLayout(row2)

        lay.addSpacing(14)
        self.btn = PrimaryPushButton(FIF.PLAY, "开始采集　F8")
        self.btn.setFixedHeight(46)
        self.btn.clicked.connect(self._toggle)
        controls = QHBoxLayout()
        controls.addWidget(self.btn, 1)
        self.restore_btn = PrimaryPushButton('恢复正常')
        self.restore_btn.setFixedHeight(46)
        self.restore_btn.setEnabled(False)
        self.restore_btn.setToolTip('解除窗口置底并恢复显示；采集中会先结束采集，保留已捕获页面。')
        self.restore_btn.clicked.connect(self.w.restore_normal)
        controls.addWidget(self.restore_btn)
        lay.addLayout(controls)

        self.bar = IndeterminateProgressBar(self, start=False)
        self.bar.setVisible(False)
        lay.addWidget(self.bar)

        lay.addSpacing(6)
        log_tools = QHBoxLayout()
        log_tools.addWidget(SubtitleLabel('运行日志'))
        log_tools.addStretch()
        export = PrimaryPushButton('导出日志')
        export.clicked.connect(self.w.export_logs)
        log_tools.addWidget(export)
        lay.addLayout(log_tools)
        self.logbox = LogEdit(self)
        self.logbox.setReadOnly(True)
        self.logbox.setFont(QFont("Consolas", 9))
        self.logbox.document().setMaximumBlockCount(5000)
        lay.addWidget(self.logbox, 1)

        self._on_mode(0)

    # ---------- 交互 ----------
    def _on_mode(self, v: int):
        if v == 0:
            self.hint.setText("点开始后本窗口沉到底层、游戏切到前台，脚本自己点分类和右箭头翻页；"
                              "扫完自动回来。中途按 F9，或从托盘点「恢复正常」可结束采集。")
        else:
            self.hint.setText("点开始后你自己在游戏里翻页（也可以切分类），工具按上面的抓图间隔抓屏，"
                              "画面变了才送去识别。窗口沉到底层；翻完按 F9 或点「恢复正常」结束并合并数据。")

    def current_mode(self) -> int:
        return 0 if self.seg.currentRouteKey() in (None, "auto") else 1

    def selected_pools(self) -> list[str]:
        return [n for n, c in self.chips.items() if c.isChecked()]

    def _toggle(self):
        if self.w.worker and self.w.worker.isRunning():
            self.w.stop_collect()
        else:
            self.w.start_collect()

    def append_log(self, text: str):
        from .runlog import format_line
        if self._log_fh is None:
            from datetime import datetime
            self.open_log(self.w.data_dir / 'debug' / f'session-app-{datetime.now():%Y%m%d}.log')
        text = format_line(text)
        self.logbox.appendPlainText(text)
        self.logbox.verticalScrollBar().setValue(self.logbox.verticalScrollBar().maximum())
        if self._log_fh is not None:
            try:
                self._log_fh.write(text + "\n")
                self._log_fh.flush()
            except Exception:
                pass

    def open_log(self, path):
        """采集日志同时写文件：界面被隐藏或进程被强杀时还能翻记录。"""
        try:
            self.close_log()
            path.parent.mkdir(parents=True, exist_ok=True)
            self._log_fh = open(path, "a", encoding="utf-8")
            self._log_path = path
        except Exception:
            self._log_fh = None

    def close_log(self):
        try:
            if self._log_fh is not None:
                self._log_fh.close()
        except Exception:
            pass
        self._log_fh = None


class LimitedDialog(MessageBoxBase):
    """勾选哪些角色算「限定 UP」。"""

    def __init__(self, names: list[str], selected: list[str], parent=None):
        super().__init__(parent)
        self.viewLayout.addWidget(SubtitleLabel("限定角色", self))
        tip = CaptionLabel("出金命中勾选的角色算「不歪」，其余算「歪」。一个都不勾就不统计。", self)
        tip.setTextColor(MUTED, MUTED)
        tip.setWordWrap(True)
        self.viewLayout.addWidget(tip)

        scroll = QScrollArea(self)
        scroll.setWidgetResizable(True)
        scroll.setFrameShape(QScrollArea.NoFrame)
        scroll.setMinimumHeight(360)
        body = QWidget()
        grid = QGridLayout(body)
        grid.setContentsMargins(2, 6, 2, 6)
        grid.setHorizontalSpacing(8)
        grid.setVerticalSpacing(2)

        self.boxes: dict[str, CheckBox] = {}
        sel = set(selected)
        if not names:
            grid.addWidget(CaptionLabel("还没有角色名单，先跑一次 scripts/fetch_avatars.py", body), 0, 0)
        for i, nm in enumerate(sorted(names)):
            cb = CheckBox(nm, body)
            cb.setChecked(nm in sel)
            self.boxes[nm] = cb
            grid.addWidget(cb, i // 3, i % 3)
        scroll.setWidget(body)
        self.viewLayout.addWidget(scroll)

        self.yesButton.setText("保存")
        self.cancelButton.setText("取消")
        self.widget.setMinimumWidth(600)

    def selected(self) -> list[str]:
        return [nm for nm, cb in self.boxes.items() if cb.isChecked()]


class DataPage(QScrollArea):
    def __init__(self, window: "MainWindow"):
        super().__init__()
        self.setObjectName("dataPage")
        self.w = window

        self.setWidgetResizable(True)
        self.setFrameShape(QScrollArea.NoFrame)
        body = QWidget()
        body.setObjectName('dataBody')
        self.setWidget(body)
        self.setStyleSheet('QScrollArea{background:#202020;border:0;} QWidget#dataBody{background:#202020;}')
        lay = QVBoxLayout(body)
        lay.setContentsMargins(30, 22, 30, 22)
        lay.setSpacing(12)

        from . import __version__
        heading = QHBoxLayout()
        heading.addWidget(TitleLabel("设置"))
        version = QLabel(f'v{__version__}')
        version.setObjectName('currentVersion')
        version.setStyleSheet(f'color:{GOLD};font-size:16px;font-weight:600;padding:4px 10px;')
        heading.addWidget(version)
        heading.addStretch()
        lay.addLayout(heading)
        cap = CaptionLabel("记录只存在本地，不会上传任何服务器。")
        cap.setTextColor(MUTED, MUTED)
        lay.addWidget(cap)

        self.stat = CaptionLabel("")
        self.stat.setTextColor(MUTED, MUTED)
        lay.addWidget(self.stat)

        g2 = SettingCardGroup("统计口径", self)
        self.limited_card = self._push_card("管理…", FIF.TAG, "角色分类与 UP 规则",
                                            "星级、限定/常驻、转常驻日期和历史 UP", self.w.pick_limited)
        g2.addSettingCard(self.limited_card)
        lay.addWidget(g2)

        group = SettingCardGroup("导入导出", self)
        group.addSettingCard(self._push_card('导出长图', FIF.DOCUMENT, '完整抽卡分析',
                                             '保存概览、五星汇总和五个卡池的完整 PNG 长图', self.w.export_pool_image))
        group.addSettingCard(self._push_card("导入 JSON", FIF.DOCUMENT, "JSON 新增导入",
                                             "先看格式示例，适配并预览后确认新增", self.w.import_json))
        group.addSettingCard(self._push_card("打开目录", FIF.FOLDER, "JSON 导出定位",
                                             "可打开抽卡记录 records.json 所在目录", self.w.open_dir))
        lay.addWidget(group)
        updates = SettingCardGroup('更新同步', self)
        self.software_card = self._push_card('检查更新', FIF.SYNC, '软件版本更新',
            f'当前 v{__version__} · 从 GitHub 正式 Release 下载新版软件', self.w.check_software_updates)
        updates.addSettingCard(self.software_card)
        self.update_card = self._push_card('更新数据', FIF.SYNC, '从 GitHub 更新公共资料',
            '下载作者维护的词典、角色分类与头像；保留个人记录及自定义规则', self.w.update_public_data)
        updates.addSettingCard(self.update_card)
        updates.addSettingCard(self._push_card('打开备份', FIF.FOLDER, '历史备份',
                                             '打开当前账号的 records/state 成对历史备份', self.w.open_backups))
        updates.addSettingCard(self._push_card('本地自检', FIF.SEARCH, 'JSON 历史自检与恢复',
                                             '检查错字、位置重复和数量差异，预览后修正或恢复备份', self.w.audit_history))
        self.auto_software = CheckBox('独立版自动检查软件更新（启动时及每 6 小时）', self)
        self.auto_software.setChecked(bool(getattr(self.w, '_software_auto_enabled', True)))
        self.auto_software.toggled.connect(self.w.set_auto_software_updates)
        updates.addSettingCard(self._push_card('导出资源包', FIF.DOCUMENT, '作者公共数据分发',
            '导出词典、角色默认分类和头像；不含账号记录、UP 期次或日志', self.w.export_resources))
        updates.addSettingCard(self._push_card('导入资源包', FIF.FOLDER, '更新作者公共数据',
            '用户可导入你分发的资源包，不必操作 Wiki', self.w.import_resources))
        lay.addWidget(updates)
        lay.addWidget(self.auto_software)
        project = SettingCardGroup('项目反馈', self)
        project.addSettingCard(self._push_card('打开 GitHub', FIF.LINK, 'AP-Url 项目地址',
            'https://github.com/33kurumi/AP-Url', self.w.open_project))
        project.addSettingCard(self._push_card('导出日志', FIF.DOCUMENT, '运行诊断日志',
            '导出带时间、错误堆栈、逐页记录与环境信息的日志包', self.w.export_logs))
        lay.addWidget(project)
        lay.addStretch(1)

    def _push_card(self, text, icon, title, content, fn):
        card = PushSettingCard(text=text, icon=icon, title=title, content=content, parent=self)
        card.clicked.connect(fn)
        return card

    def refresh(self):
        from .banners import load as load_banners, load_policy
        from .store import Store, StateCorruptError

        store = Store(self.w.data_dir)
        st = {'uid': self.w.uid, 'pools': {}}
        load_error = ''
        try:
            st = store.load_state(self.w.uid)
            doc = store.load(self.w.uid)
            if not isinstance(doc, dict) or not isinstance(doc.get('records', []), list):
                raise ValueError('records 应为记录数组')
            if not all(isinstance(r, dict) for r in doc.get('records', [])):
                raise ValueError('记录数组中存在非对象条目')
        except (OSError, ValueError, StateCorruptError) as exc:
            doc, load_error = {'records': []}, str(exc)
        n = len(doc.get("records", []))
        self.stat.setText(
            f"UID {st.get('uid') or '—'}    ·    记录 {n} 条    ·    上次导入 {st.get('last_import_at') or '从未导入'}"
        )
        self.stat.setWordWrap(True)
        checkpoints = [f'{pool}：#{item["checkpoint"]["draw_index"]}，{item["checkpoint"].get("time", "")}'
                       for pool, item in st.get('pools', {}).items() if item.get('checkpoint')]
        if checkpoints:
            self.stat.setText(self.stat.text() + '\n上次结束点：' + '；'.join(checkpoints))
        if load_error:
            self.stat.setText('档案读取失败，请使用下方「本地自检」：' + load_error)
        pending = []
        for pool, item in st.get('pools', {}).items():
            if item.get('pending_scan'):
                pages = item['pending_scan'].get('pages', [])
                where = '、'.join(str(p) if p else '未知页码' for p in pages) or '结束点尚未对齐'
                pending.append(f'{pool}：{where}')
        if st.get('pending_manual_scan'):
            pending.append('手动采集：存在无法定位的页面，请查看日志并重新完整采集')
        if pending:
            self.stat.setText(self.stat.text() + '\n部分字段待确认（可在分析页查看本次结果）：' + '；'.join(pending))
        scans = store.latest_scan_counts(self.w.uid)
        mismatches = [f'{pool}：本地 {sum(r.get("pool_category") == pool for r in doc.get("records", []))} / 上次完整扫描 {count}'
                      for pool, count in scans.items()
                      if sum(r.get('pool_category') == pool for r in doc.get('records', [])) != count]
        if mismatches and st.get('last_import_source') != 'json':
            self.stat.setText(self.stat.text() + '\n窗口数量提示：' + '；'.join(mismatches) + '。180天滚动、历史导入都可能产生此差异；只供核验，不会因此自动删历史或重扫覆盖。')
        lim = load_banners(self.w.data_dir)
        policy = load_policy(self.w.data_dir)
        self.limited_card.setContent(f"已配置 {len(policy.get('roles', {}))} 个角色、{len(policy.get('rules', []))} 组历史 UP 规则"
                                    if policy.get('roles') else f"原限定名单 {len(lim)} 个；可管理星级、分类和历史 UP")


class MainWindow(FluentWindow):
    def __init__(self, data_dir: Path, cfg: dict):
        super().__init__()
        self.data_dir = Path(data_dir)
        self.cfg = cfg or {}
        from .store import Store
        accounts = Store(self.data_dir).available_uids()
        self.uid = accounts[0] if accounts else ""
        self.worker: CollectWorker | None = None
        self._manual_uid = ''
        self.resource_worker = None
        from .software_update import load_settings
        self._software_auto_enabled = load_settings(self.data_dir)
        self.software_check_worker = None
        self.software_dialog = None
        self._software_release = None
        self._software_handoff_pending = False
        self._bottom_mode = False
        self._close_when_finished = False
        self._prev_key: dict[int, bool] = {}

        self.home = HomePage(self)
        self.data = DataPage(self)
        from .analysis import AnalysisPage
        self.analysis = AnalysisPage(self)
        self.addSubInterface(self.analysis, FIF.DOCUMENT, "抽卡分析")
        self.addSubInterface(self.home, FIF.PLAY, "采集")
        self.addSubInterface(self.data, FIF.SETTING, "设置", NavigationItemPosition.TOP)

        self.resize(1120, 860)
        from .window_state import restore_window_state
        restore_window_state(self, self.data_dir)
        from . import __version__
        self.setWindowTitle(f"蓝色星原 · 观测档案 v{__version__}")
        try:
            self.setMicaEffectEnabled(True)
        except Exception:
            pass
        self._init_tray()

        self._timer = QTimer(self)
        self._timer.timeout.connect(self._poll_keys)
        self._timer.start(45)
        self._software_timer = QTimer(self)
        self._software_timer.setInterval(6 * 60 * 60 * 1000)
        self._software_timer.timeout.connect(self._auto_check_software)
        self._software_timer.start()
        QTimer.singleShot(2500, self._auto_check_software)

        try:
            self.data.refresh()
        except Exception:
            pass

    # ---------- 采集控制 ----------
    def _init_tray(self):
        """窗口置底时，托盘仍提供恢复和结束采集入口。"""
        from PySide6.QtWidgets import QMenu, QSystemTrayIcon

        try:
            self.tray = QSystemTrayIcon(self)
            icon = QIcon(str(asset(ICON_REL)))
            if not icon.isNull():
                self.tray.setIcon(icon)
            menu = QMenu()
            menu.addAction("恢复正常（采集中先结束）", self.restore_normal)
            menu.addAction("停止采集 (F9)", lambda: self.stop_collect('托盘停止'))
            menu.addSeparator()
            menu.addAction("退出", lambda: self._quit_app())
            self.tray.setContextMenu(menu)
            self.tray.setToolTip("蓝色星原 · 观测记录采集")
            self.tray.activated.connect(
                lambda reason: self.restore_normal() if reason == QSystemTrayIcon.Trigger else None
            )
            self.tray.show()
        except Exception:
            self.tray = None

    def _quit_app(self):
        self.close()

    def start_collect(self):
        if getattr(self, '_software_handoff_pending', False):
            self._toast('正在准备软件更新，请稍候')
            return
        if QApplication.activeModalWidget():
            return
        if self.worker and self.worker.isRunning():
            return
        if self.resource_worker and self.resource_worker.isRunning():
            self._toast('公共资料正在更新，完成后即可采集')
            return
        pools = self.home.selected_pools()
        if not pools:
            self._toast("先选一个卡池", error=True)
            return
        cfg = self._cfg_with_ui()
        manual_uid = getattr(self, '_manual_uid', '')
        if manual_uid:
            cfg['manual_uid'] = manual_uid
            self._manual_uid = ''
        self.worker = CollectWorker(self.data_dir, cfg, self.home.current_mode(), pools)
        self.worker.logSignal.connect(self.home.append_log)
        self.worker.okSignal.connect(self._on_ok)
        self.worker.errSignal.connect(self._on_err)
        self.worker.uidRequired.connect(self._on_uid_required)
        self.worker.finished.connect(self._on_worker_finished)
        self.home.btn.setText("采集中…　F9 结束")
        self.home.bar.setVisible(True)
        self.home.bar.start()
        try:
            from datetime import datetime

            self.home.open_log(Path(self.data_dir) / "debug"
                               / f"session-{datetime.now():%Y%m%d-%H%M%S}.log")
            self.worker.cfg['trace_path'] = str(self.home._log_path.with_suffix('.pages.jsonl'))
        except Exception:
            pass
        self.home.append_log('—— 开始 ——')
        from .runlog import environment
        self.home.append_log('环境与参数：' + json.dumps(environment(self._cfg_with_ui()), ensure_ascii=False))
        self._set_bottom_mode(True)
        # prepare 会切到游戏并等待画面稳定；直接启动可避免延迟启动期间取消失效。
        self.worker.start()

    def _cfg_with_ui(self) -> dict:
        """把界面上的两个节奏参数合并进配置。"""
        return {
            **self.cfg,
            "manual_interval": float(self.home.spin_grab.value()),
            "page_delay": float(self.home.spin_page.value()),
            "full_rescan": self.home.full_rescan.isChecked(),
        }

    def stop_collect(self, reason='停止请求'):
        if self.worker and self.worker.isRunning():
            self.worker.stop()
            self.home.append_log(f"收到{reason}，已停止抓图，正在处理已捕获的页面；耗时取决于待识别页数…")
            self._show_back()          # 先把界面拉回来，别让人以为它卡死
            self._toast("已停止，正在收尾…")

    def _show_back(self):
        self._set_bottom_mode(False)
        self.setWindowState(self.windowState() & ~Qt.WindowMinimized)
        self.show()
        self.raise_()
        self.activateWindow()
        try:
            from .capture import focus_window

            focus_window(int(self.winId()))
        except Exception:
            pass

    def _set_bottom_mode(self, enabled):
        if self._bottom_mode == enabled:
            return
        self._bottom_mode = enabled
        if enabled:
            # 只调整 Z 序，保持原有原生窗口句柄；动态改窗口 flags 会重建
            # 无边框/Mica 窗口，并可能触发原生库崩溃。
            if self.isMinimized():
                self.setWindowState(self.windowState() & ~Qt.WindowMinimized)
            self.show()
            self.lower()
        self.home.restore_btn.setEnabled(enabled)

    def restore_normal(self):
        if self.worker and self.worker.isRunning():
            # 提升工具前先请求停止，避免自动点击与用户操作争夺前台窗口。
            self.stop_collect('恢复正常')
        else:
            self._show_back()

    def _on_ok(self, msg: str, uid: str):
        self.uid = uid
        self._reset_ui()
        self._show_back()
        self.home.append_log("—— 结束 ——")
        self.home.close_log()
        self.analysis.prefer_scan = True
        self.render_report(silent=True)
        self.switchTo(self.analysis)
        self.data.refresh()
        self._toast(msg, warning='待自动确认' in msg)

    def _on_err(self, msg: str):
        self._reset_ui()
        self._show_back()
        self.home.append_log(msg)
        self.home.close_log()
        self._toast(msg, error=True)

    def _on_uid_required(self):
        if self._close_when_finished:
            return
        self._show_back()
        QTimer.singleShot(0, self._prompt_for_uid)

    def _prompt_for_uid(self):
        # 等原线程彻底退出后再重启，避免两个采集任务同时存在。
        if self.worker and self.worker.isRunning():
            QTimer.singleShot(50, self._prompt_for_uid)
            return
        from .dialogs import UidDialog

        dialog = UidDialog(self)
        accepted = dialog.exec() == QDialog.Accepted
        if accepted:
            self._manual_uid = dialog.value
            self.start_collect()
        elif dialog.retry:
            self.start_collect()
        else:
            self._toast('已取消采集，未写入任何档案')

    def _on_worker_finished(self):
        """兜底：不管从哪条路径退出，界面都要回来。"""
        self._reset_ui()
        self._show_back()
        try:
            self.home.close_log()
        except Exception:
            pass
        if self._close_when_finished:
            QTimer.singleShot(0, self.close)

    def _reset_ui(self):
        self.home.btn.setText("再采一次　F8")
        self.home.bar.stop()
        self.home.bar.setVisible(False)

    def _toast(self, text: str, error: bool = False, warning: bool = False):
        fn = InfoBar.error if error else InfoBar.warning if warning else InfoBar.success
        try:
            fn(title="出错了" if error else "待核验" if warning else "完成", content=text, orient=Qt.Horizontal,
               isClosable=True, position=InfoBarPosition.TOP,
               duration=4000 if error else 3000, parent=self)
        except Exception:
            pass

    # ---------- 全局热键 ----------
    def _poll_keys(self):
        for vk, act in ((VK_F8, self._hot_start), (VK_F9, self._hot_stop)):
            down = bool(ctypes.windll.user32.GetAsyncKeyState(vk) & 0x8000)
            if down and not self._prev_key.get(vk):
                act()
            self._prev_key[vk] = down

    def _hot_start(self):
        if not (self.worker and self.worker.isRunning()):
            self.start_collect()

    def _hot_stop(self):
        if self.worker and self.worker.isRunning():
            self.stop_collect('F9')

    # ---------- 限定名单 ----------
    def pick_limited(self):
        from .dialogs import CharacterDialog
        dlg = CharacterDialog(self.data_dir, self)
        if not dlg.exec():
            return
        self.data.refresh()
        self.render_report(silent=True)
        self._toast('角色分类与 UP 规则已保存')

    def import_json(self):
        if self.worker and self.worker.isRunning():
            self._toast('请先结束采集，再导入 JSON', error=True)
            return
        from .dialogs import JsonImportDialog
        from .importer import commit_import
        from .store import Store
        dialog = JsonImportDialog(self.data_dir, self.uid, self)
        if dialog.exec() and dialog.preview:
            try:
                result = commit_import(dialog.preview, Store(self.data_dir))
                self.uid = dialog.preview.uid
                self.data.refresh()
                self.open_report()
                self._toast(f'JSON 已新增 {result["new"]} 条；导入前档案已备份')
            except Exception as exc:
                self._toast(f'导入失败：{exc}', error=True)

    def open_project(self):
        from PySide6.QtCore import QUrl
        from PySide6.QtGui import QDesktopServices
        QDesktopServices.openUrl(QUrl('https://github.com/33kurumi/AP-Url'))

    # ---------- 软件更新（不替代公共资料更新） ----------
    def set_auto_software_updates(self, enabled):
        from .software_update import save_settings
        self._software_auto_enabled = bool(enabled)
        try:
            save_settings(self.data_dir, enabled)
        except OSError as exc:
            self.home.append_log('自动检查设置保存失败：' + str(exc))

    def _auto_check_software(self):
        from .paths import is_frozen
        if not is_frozen() or not self._software_auto_enabled or self._close_when_finished:
            return
        if self.worker and self.worker.isRunning() or self.software_dialog:
            return
        self.check_software_updates(False)

    def check_software_updates(self, manual=True):
        if self.software_check_worker and self.software_check_worker.isRunning():
            return
        from .software_update_ui import CheckWorker
        self._software_check_manual = bool(manual)
        self.data.software_card.setEnabled(False)
        self.data.software_card.setContent('正在检查 GitHub 正式 Release…')
        self.software_check_worker = CheckWorker(self)
        self.software_check_worker.result.connect(self._software_checked)
        self.software_check_worker.error.connect(self._software_check_error)
        self.software_check_worker.finished.connect(self._software_check_finished)
        self.software_check_worker.start()

    def _software_checked(self, release):
        from . import __version__
        if self._close_when_finished:
            return
        self._software_release = release
        self.data.software_card.setContent(f'发现 v{release.version} · 当前 v{__version__}' if release
            else f'当前 v{__version__} · 暂无更高版本的正式 Release')
        if release:
            self.home.append_log(f'发现软件新版本 v{release.version}；可在设置页查看说明并下载。')
            if self._software_check_manual:
                self._show_software_update(release)
            else:
                InfoBar.info(title='发现软件更新', content=f'v{release.version} 已发布，可在「设置 → 软件版本更新」查看。',
                    duration=10000, position=InfoBarPosition.TOP, parent=self)
        elif self._software_check_manual:
            self._toast('当前已是最新版本，或作者尚未发布更高版本的正式 Release')

    def _software_check_error(self, text):
        self.data.software_card.setContent('软件更新检查失败，可稍后重试；当前版本仍可使用')
        self.home.append_log('软件更新检查失败：' + text)
        if self._software_check_manual and not self._close_when_finished:
            self._toast('检查失败：' + text, error=True)

    def _software_check_finished(self):
        self.data.software_card.setEnabled(True)
        if self._close_when_finished:
            self.close()

    def _show_software_update(self, release):
        if self.worker and self.worker.isRunning() or self.resource_worker and self.resource_worker.isRunning():
            self._toast('请先结束采集或公共资料更新，再下载软件新版', error=True)
            return
        if self.software_dialog:
            self.software_dialog.raise_()
            return
        from .software_update_ui import SoftwareUpdateDialog
        dialog = SoftwareUpdateDialog(release, self.data_dir, self)
        self.software_dialog = dialog
        dialog.installRequested.connect(self._begin_software_install)
        dialog.exec()
        self.software_dialog = None
        dialog.deleteLater()
        if self._close_when_finished:
            QTimer.singleShot(0, self.close)

    def _begin_software_install(self, candidate, digest, version):
        if self.worker and self.worker.isRunning() or self.resource_worker and self.resource_worker.isRunning():
            self._toast('请等待当前任务结束后再安装', error=True)
            return
        try:
            from .software_update import prepare_install, launch_installer
            import time
            plan, helper = prepare_install(candidate, digest, self.data_dir, version)
            self._software_installer = launch_installer(plan, helper)
            self._software_job = plan.parent
            self._software_install_deadline = time.monotonic() + 25
            self._software_handoff_pending = True
            self.setEnabled(False)
            self._software_install_poll = QTimer(self)
            self._software_install_poll.timeout.connect(self._poll_software_installer)
            self._software_install_poll.start(100)
        except Exception as exc:
            self._toast('无法准备更新：' + str(exc), error=True)

    def _poll_software_installer(self):
        import time
        status = {}
        try:
            status = json.loads((self._software_job / 'status.json').read_text('utf-8-sig'))
        except (OSError, ValueError):
            pass
        if status.get('state') == 'waiting':
            self._software_install_poll.stop()
            self.home.append_log('新版已校验，正在退出并由独立更新助手替换程序、重启；个人档案保留。')
            if self.software_dialog:
                self.software_dialog.accept()
            self.close()
            return
        if status.get('state') == 'error' or self._software_installer.poll() is not None or time.monotonic() > self._software_install_deadline:
            self._software_install_poll.stop()
            self._software_handoff_pending = False
            self.setEnabled(True)
            message = status.get('message') or '更新助手没有就绪，当前软件未退出。请查看 data/updates/jobs 下的状态。'
            self.home.append_log('软件更新交接失败：' + message)
            if self.software_dialog:
                self.software_dialog.status.setText(message)
            self._toast(message, error=True)

    def _mark_software_startup(self):
        from .software_update import write_startup_ready
        try:
            write_startup_ready(self.data_dir)
        except OSError as exc:
            self.home.append_log('软件更新启动确认失败：' + str(exc))

    def export_logs(self):
        from PySide6.QtWidgets import QFileDialog
        from .runlog import export_logs
        from datetime import datetime
        path, _ = QFileDialog.getSaveFileName(self, '导出运行日志',
            f'apurl-logs-{datetime.now():%Y%m%d-%H%M%S}.zip', '日志包 (*.zip);;文本日志 (*.txt)')
        if path:
            try:
                if self.home._log_fh:
                    self.home._log_fh.flush()
                count = export_logs(self.data_dir, path, self._cfg_with_ui())
                self._toast(f'已导出 {count} 个日志文件及环境信息')
            except Exception as exc:
                self._toast(f'日志导出失败：{exc}', error=True)

    def audit_history(self):
        if self.worker and self.worker.isRunning():
            self._toast('请先结束采集，再进行历史自检', error=True)
            return
        from .audit_dialog import AuditDialog
        dialog = AuditDialog(self.data_dir, self.uid, self)
        self.home.append_log(f'历史自检：UID {self.uid}，可疑点 {len(dialog.findings)} 项')
        dialog.exec()
        if dialog.changed:
            self.home.append_log(f'历史自检修正已保存；上一份备份：{dialog.store.last_backup}')
            self.data.refresh()
            self.render_report(silent=True)
            self._toast('修改已保存，上一份档案已备份')

    def open_backups(self):
        from .store import Store
        directory = Store(self.data_dir).backups_dir(self.uid)
        directory.mkdir(parents=True, exist_ok=True)
        os.startfile(str(directory))

    def update_public_data(self):
        if self.worker and self.worker.isRunning():
            self._toast('请先结束采集，再更新公共资料', error=True)
            return
        if self.resource_worker and self.resource_worker.isRunning():
            return
        self.data.update_card.setEnabled(False)
        self.home.append_log('正在从 GitHub 检查公共资料更新…')
        self.resource_worker = ResourceUpdateWorker(self.data_dir, self)
        self.resource_worker.result.connect(self._public_data_updated)
        self.resource_worker.error.connect(self._public_data_error)
        self.resource_worker.finished.connect(self._resource_update_finished)
        self.resource_worker.start()

    def _public_data_updated(self, result):
        text = f'公共资料已更新：{result["version"]}' if result['updated'] else f'公共资料已是最新：{result["version"]}'
        self.home.append_log(text)
        self.data.refresh()
        self.render_report(silent=True)
        self._toast(text)

    def _public_data_error(self, traceback_text):
        self.home.append_log('公共资料更新失败，继续使用本地资料：\n' + traceback_text)
        self._toast('更新失败，已保留本地资料。请检查网络；详细原因可导出运行日志。', error=True)

    def _resource_update_finished(self):
        self.data.update_card.setEnabled(True)
        if self._close_when_finished:
            self.close()

    def export_resources(self):
        from PySide6.QtWidgets import QFileDialog
        from .resources import export_resource_pack
        path, _ = QFileDialog.getSaveFileName(self, '导出公共数据资源包', 'apurl-public-resources.zip', '资源包 (*.zip)')
        if path:
            try:
                info = export_resource_pack(self.data_dir, path)
                self._toast(f'已导出 {info["characters"]} 个角色、{info["images"]} 张头像；不包含个人档案')
            except Exception as exc:
                self._toast(f'资源包导出失败：{exc}', error=True)

    def import_resources(self):
        if self.resource_worker and self.resource_worker.isRunning():
            self._toast('正在从 GitHub 更新，请等待完成')
            return
        if self.worker and self.worker.isRunning():
            self._toast('请先结束采集，再更新公共数据', error=True)
            return
        from PySide6.QtWidgets import QFileDialog
        from .resources import import_resource_pack
        path, _ = QFileDialog.getOpenFileName(self, '选择作者分发的资源包', '', '资源包 (*.zip)')
        if path:
            try:
                version = import_resource_pack(self.data_dir, path)
                self.home.append_log(f'公共资源包已更新：{version}；个人记录和角色规则保持原值')
                self.render_report(silent=True)
                self._toast('公共数据已更新')
            except Exception as exc:
                self._toast(f'资源包导入失败：{exc}', error=True)

    # ---------- 文件 ----------
    def render_report(self, silent: bool = False):
        try:
            self.analysis.refresh()
            if not silent:
                self._toast("分析已更新")
        except Exception as exc:
            self._toast(f"分析加载失败：{exc}", error=True)

    def open_report(self):
        self.render_report(silent=True)
        self.switchTo(self.analysis)

    def open_dir(self):
        from .store import Store
        directory = Store(self.data_dir).records_path(self.uid).parent
        directory.mkdir(parents=True, exist_ok=True)
        os.startfile(str(directory))

    def export_pool_image(self):
        return self.analysis.export_pool_image()

    def closeEvent(self, event):
        # Stop game input immediately, even if a background version check must
        # finish before Qt can safely destroy its worker thread.
        if self.worker and self.worker.isRunning():
            self.worker.stop()
        if self.software_check_worker and self.software_check_worker.isRunning():
            self._close_when_finished = True
            self.software_check_worker.requestInterruption()
            event.ignore()
            return
        if self.software_dialog and self.software_dialog.worker and self.software_dialog.worker.isRunning():
            self._close_when_finished = True
            self.software_dialog.reject()
            event.ignore()
            return
        if self.resource_worker and self.resource_worker.isRunning():
            self._close_when_finished = True
            self.home.append_log('正在完成公共资料更新，结束后自动退出…')
            event.ignore()
            return
        if self.worker and self.worker.isRunning():
            self.worker.stop()
            self._close_when_finished = True
            self.home.append_log("正在处理已捕获的页面并保存，完成后自动退出…")
            event.ignore()
            return
        from .window_state import save_window_state
        save_window_state(self, self.data_dir)
        try:
            self.home.close_log()
        except Exception:
            pass
        try:
            if getattr(self, "tray", None):
                self.tray.hide()
        except Exception:
            pass
        super().closeEvent(event)


def run(data_dir: Path, cfg: dict | None = None):
    _set_taskbar_identity()
    app = QApplication(sys.argv)
    app.setFont(QFont("Microsoft YaHei UI", 10))
    icon = QIcon(str(asset(ICON_REL)))
    if not icon.isNull():
        app.setWindowIcon(icon)
    setTheme(Theme.DARK)
    setThemeColor(QColor(GOLD))

    w = MainWindow(Path(data_dir), cfg or {})
    if not icon.isNull():
        w.setWindowIcon(icon)
    w.show()
    QTimer.singleShot(0, w._mark_software_startup)
    sys.exit(app.exec())
