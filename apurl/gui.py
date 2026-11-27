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
    QApplication, QGridLayout, QHBoxLayout, QScrollArea, QVBoxLayout, QWidget,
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
from .session import Session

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
    okSignal = Signal(str)
    errSignal = Signal(str)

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
            self.okSignal.emit(msg + ("　" + detail if detail else ""))
        except Exception as e:
            self.errSignal.emit(f"{type(e).__name__}: {e}")


class HomePage(QWidget):
    def __init__(self, window: "MainWindow"):
        super().__init__()
        self.setObjectName("homePage")
        self.w = window
        self._log_fh = None
        self._log_path = None

        lay = QVBoxLayout(self)
        lay.setContentsMargins(30, 22, 30, 22)
        lay.setSpacing(12)

        lay.addWidget(TitleLabel("观测记录采集"))
        cap = CaptionLabel("只截屏 + 点鼠标，不注入进程、不碰网络。窗口会自动躲起来，采完自己回来。")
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

        lay.addSpacing(10)
        lay.addWidget(SubtitleLabel("节奏"))
        row2 = QHBoxLayout()
        row2.setSpacing(10)
        row2.addWidget(CaptionLabel("手动抓图间隔"))
        self.spin_grab = DoubleSpinBox()
        self.spin_grab.setRange(0.15, 2.0)
        self.spin_grab.setSingleStep(0.05)
        self.spin_grab.setDecimals(2)
        self.spin_grab.setValue(0.35)
        self.spin_grab.setSuffix(" s")
        self.spin_grab.setFixedWidth(118)
        row2.addWidget(self.spin_grab)
        row2.addSpacing(20)
        row2.addWidget(CaptionLabel("自动翻页等待"))
        self.spin_page = DoubleSpinBox()
        self.spin_page.setRange(0.4, 5.0)
        self.spin_page.setSingleStep(0.1)
        self.spin_page.setDecimals(1)
        self.spin_page.setValue(1.1)
        self.spin_page.setSuffix(" s")
        self.spin_page.setFixedWidth(118)
        row2.addWidget(self.spin_page)
        row2.addStretch(1)
        lay.addLayout(row2)

        lay.addSpacing(14)
        self.btn = PrimaryPushButton(FIF.PLAY, "开始采集　F8")
        self.btn.setFixedHeight(46)
        self.btn.clicked.connect(self._toggle)
        lay.addWidget(self.btn)

        self.bar = IndeterminateProgressBar(self, start=False)
        self.bar.setVisible(False)
        lay.addWidget(self.bar)

        lay.addSpacing(6)
        lay.addWidget(SubtitleLabel("运行日志"))
        self.logbox = LogEdit(self)
        self.logbox.setReadOnly(True)
        self.logbox.setFont(QFont("Consolas", 9))
        lay.addWidget(self.logbox, 1)

        self._on_mode(0)

    # ---------- 交互 ----------
    def _on_mode(self, v: int):
        if v == 0:
            self.hint.setText("点开始后本窗口会隐藏、把游戏切到前台，脚本自己点分类和右箭头翻页；"
                              "扫完自动回来。中途按 F9 可随时中止。")
        else:
            self.hint.setText("点开始后你自己在游戏里翻页（也可以切分类），工具按上面的抓图间隔抓屏，"
                              "画面变了才送去识别。翻完按 F9，窗口自动回来并合并数据。")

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


class DataPage(QWidget):
    def __init__(self, window: "MainWindow"):
        super().__init__()
        self.setObjectName("dataPage")
        self.w = window

        lay = QVBoxLayout(self)
        lay.setContentsMargins(30, 22, 30, 22)
        lay.setSpacing(12)

        lay.addWidget(TitleLabel("数据"))
        cap = CaptionLabel("记录只存在本地，不会上传任何服务器。")
        cap.setTextColor(MUTED, MUTED)
        lay.addWidget(cap)

        self.stat = CaptionLabel("")
        self.stat.setTextColor(MUTED, MUTED)
        lay.addWidget(self.stat)

        lay.addSpacing(6)
        g2 = SettingCardGroup("统计口径", self)
        self.limited_card = self._push_card("选择…", FIF.TAG, "限定角色",
                                            "没选的话不算不歪率", self.w.pick_limited)
        g2.addSettingCard(self.limited_card)
        lay.addWidget(g2)

        lay.addSpacing(10)
        group = SettingCardGroup("文件", self)
        group.addSettingCard(self._push_card("打开分析页", FIF.DOCUMENT, "分析页",
                                             "data/report.html", self.w.open_report))
        group.addSettingCard(self._push_card("重新生成", FIF.SYNC, "重新生成分析页",
                                             "用当前 records.json 重新渲染", self.w.render_report))
        group.addSettingCard(self._push_card("打开目录", FIF.FOLDER, "数据目录",
                                             "records.json / state.json 都在这里", self.w.open_dir))
        lay.addWidget(group)
        lay.addStretch(1)

    def _push_card(self, text, icon, title, content, fn):
        card = PushSettingCard(text=text, icon=icon, title=title, content=content, parent=self)
        card.clicked.connect(fn)
        return card

    def refresh(self):
        from .banners import load as load_banners
        from .store import Store

        store = Store(self.w.data_dir)
        st = store.load_state(self.w.uid)
        doc = store.load(self.w.uid)
        n = len(doc.get("records", []))
        self.stat.setText(
            f"UID {st.get('uid') or '—'}    ·    记录 {n} 条    ·    上次导入 {st.get('last_import_at') or '从未导入'}"
        )
        lim = load_banners(self.w.data_dir)
        self.limited_card.setContent(f"已选 {len(lim)} 个：{'、'.join(lim[:4])}"
                                     + ("…" if len(lim) > 4 else "") if lim else "没选的话不算不歪率")


class MainWindow(FluentWindow):
    def __init__(self, data_dir: Path, cfg: dict):
        super().__init__()
        self.data_dir = Path(data_dir)
        self.cfg = cfg or {}
        self.uid = ""
        self.worker: CollectWorker | None = None
        self.report_path = self.data_dir / "report.html"
        self._prev_key: dict[int, bool] = {}

        self.home = HomePage(self)
        self.data = DataPage(self)
        self.addSubInterface(self.home, FIF.PLAY, "采集")
        self.addSubInterface(self.data, FIF.DOCUMENT, "数据", NavigationItemPosition.TOP)

        self.resize(940, 780)
        self.setWindowTitle("蓝色星原 · 观测记录采集")
        try:
            self.setMicaEffectEnabled(True)
        except Exception:
            pass
        self._init_tray()

        self._timer = QTimer(self)
        self._timer.timeout.connect(self._poll_keys)
        self._timer.start(45)

        try:
            self.data.refresh()
        except Exception:
            pass

    # ---------- 采集控制 ----------
    def _init_tray(self):
        """托盘图标：采集时窗口最小化了，这是「找到它 / 停掉它 / 退掉它」的入口。"""
        from PySide6.QtWidgets import QMenu, QSystemTrayIcon

        try:
            self.tray = QSystemTrayIcon(self)
            icon = QIcon(str(asset(ICON_REL)))
            if not icon.isNull():
                self.tray.setIcon(icon)
            menu = QMenu()
            menu.addAction("显示界面", lambda: self._show_back())
            menu.addAction("停止采集 (F9)", lambda: self.stop_collect())
            menu.addSeparator()
            menu.addAction("退出", lambda: self._quit_app())
            self.tray.setContextMenu(menu)
            self.tray.setToolTip("蓝色星原 · 观测记录采集")
            self.tray.activated.connect(
                lambda reason: self._show_back() if reason == QSystemTrayIcon.Trigger else None
            )
            self.tray.show()
        except Exception:
            self.tray = None

    def _quit_app(self):
        self.close()

    def start_collect(self):
        pools = self.home.selected_pools()
        if not pools:
            self._toast("先选一个卡池", error=True)
            return
        self.worker = CollectWorker(self.data_dir, self._cfg_with_ui(), self.home.current_mode(), pools)
        self.worker.logSignal.connect(self.home.append_log)
        self.worker.okSignal.connect(self._on_ok)
        self.worker.errSignal.connect(self._on_err)
        self.worker.finished.connect(self._on_worker_finished)
        self.home.btn.setText("采集中…　F9 结束")
        self.home.bar.setVisible(True)
        self.home.bar.start()
        self.home.append_log("—— 开始 ——")
        try:
            from datetime import datetime

            self.home.open_log(Path(self.data_dir) / "debug"
                               / f"session-{datetime.now():%Y%m%d-%H%M%S}.log")
        except Exception:
            pass
        # 最小化而不是彻底隐藏：任务栏留个入口，找不到进程时也能点回来
        self.showMinimized()
        QTimer.singleShot(150, self.worker.start)
    def _cfg_with_ui(self) -> dict:
        """把界面上的两个节奏参数合并进配置。"""
        return {
            **self.cfg,
            "manual_interval": float(self.home.spin_grab.value()),
            "page_delay": float(self.home.spin_page.value()),
        }

    def stop_collect(self):
        if self.worker and self.worker.isRunning():
            self.worker.stop()
            self.home.append_log("收到 F9，正在收尾（等当前这页 OCR 完，最多几秒）…")
            self._show_back()          # 先把界面拉回来，别让人以为它卡死
            self._toast("已停止，正在收尾…")

    def _show_back(self):
        self.setWindowState(self.windowState() & ~Qt.WindowMinimized)
        self.showNormal()
        self.raise_()
        self.activateWindow()
        try:
            from .capture import focus_window

            focus_window(int(self.winId()))
        except Exception:
            pass

    def _on_ok(self, msg: str):
        self._reset_ui()
        self._show_back()
        self.home.append_log("—— 结束 ——")
        self.home.close_log()
        self.render_report(silent=True)
        from .store import Store
        st = Store(self.data_dir).load_state(self.uid)
        self.uid = st.get("uid") or self.uid
        self.data.refresh()
        self._toast(msg)

    def _on_err(self, msg: str):
        self._reset_ui()
        self._show_back()
        self.home.append_log(msg)
        self.home.close_log()
        self._toast(msg, error=True)

    def _on_worker_finished(self):
        """兜底：不管从哪条路径退出，界面都要回来。"""
        self._reset_ui()
        self._show_back()
        try:
            self.home.close_log()
        except Exception:
            pass

    def _reset_ui(self):
        self.home.btn.setText("再采一次　F8")
        self.home.bar.stop()
        self.home.bar.setVisible(False)

    def _toast(self, text: str, error: bool = False):
        fn = InfoBar.error if error else InfoBar.success
        try:
            fn(title="出错了" if error else "完成", content=text, orient=Qt.Horizontal,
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
            self.stop_collect()

    # ---------- 限定名单 ----------
    def pick_limited(self):
        from .banners import load as load_banners, save as save_banners
        from .store import Store

        cand: set[str] = set()
        try:
            cand |= set(json.loads((self.data_dir / "avatars.json").read_text(encoding="utf-8")))
        except Exception:
            pass
        try:
            doc = Store(self.data_dir).load(self.uid)
            for r in doc.get("records", []):
                if int(r.get("stars", 0) or 0) >= 5:
                    cand.add(str(r.get("name", "")))
        except Exception:
            pass
        cand = {c for c in cand if c}

        dlg = LimitedDialog(sorted(cand), load_banners(self.data_dir), self)
        if not dlg.exec():
            return
        save_banners(self.data_dir, dlg.selected())
        self.data.refresh()
        self.render_report(silent=True)
        self._toast(f"已保存限定名单（{len(dlg.selected())} 个）")

    # ---------- 文件 ----------
    def render_report(self, silent: bool = False):
        from .report import render
        from .store import Store

        try:
            doc = Store(self.data_dir).load(self.uid)
            self.report_path.write_text(render(doc, self.data_dir), encoding="utf-8")
            if not silent:
                self._toast(f"已更新 {self.report_path.name}")
        except Exception as e:
            if not silent:
                self._toast(f"生成失败：{e}", error=True)
        return self.report_path

    def open_report(self):
        if not self.report_path.exists():
            self.render_report(silent=True)
        if self.report_path.exists():
            os.startfile(str(self.report_path))
        else:
            self._toast("还没有数据，先采一次", error=True)

    def open_dir(self):
        os.startfile(str(self.data_dir))

    def closeEvent(self, event):
        if self.worker and self.worker.isRunning():
            self.worker.stop()
            if not self.worker.wait(2000):     # 等不到就强杀，别留个关不掉的进程
                self.worker.terminate()
                self.worker.wait(800)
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
    sys.exit(app.exec())
