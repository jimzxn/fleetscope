"""Qt shell. Only the GUI thread modifies live timelines, profiles and the selected view."""

from __future__ import annotations

import os
import time
from pathlib import Path

from PySide6.QtCore import Qt, QTimer
from PySide6.QtGui import QKeySequence, QShortcut
from PySide6.QtWidgets import (
    QApplication,
    QFileDialog,
    QMainWindow,
    QMenu,
    QMessageBox,
    QScrollArea,
    QSizePolicy,
    QVBoxLayout,
    QWidget,
)

from .board import HEADINGS, MINI, TYPE_COL, Board, metric_text
from .chrome import Standby, Status, Toolbar, Transport
from .diagnostics import field_report
from .dialogs import Library, Preferences, Roster, TimeJump
from .engine import HISTORY, LiveFleet, snapshot
from .events import utc
from .fitting import FitDialog, local_warning
from .inspector import Inspector
from .modules import EW_MODULES, snapshot_group
from .monitor import ColumnMenu, FoldBar
from .profiles import LOCAL_FIELDS, MODES, Settings, save_json
from .reader import Batch, default_logs
from .replay import Replay, demo_replay, load_files
from .review import Review
from .review_demo import review_demo
from .review_parts import DamagePeers, ModulePeers
from .rufa_dialog import RufaDialog
from .strip import StripEntry
from .style import AMBER, AQUA, BLUE, CENTER, MUTED, RED, button, label
from .tasks import Job, Watcher
from .type_chart import type_tip


def dark_title(window):
    if os.name == "nt" and QApplication.platformName() == "windows":
        import ctypes

        val = ctypes.c_int(1)
        try:
            ctypes.windll.dwmapi.DwmSetWindowAttribute(
                ctypes.c_void_p(int(window.winId())), 20, ctypes.byref(val), 4
            )
        except (AttributeError, OSError):
            pass


class MainWindow(QMainWindow):
    def __init__(
        self,
        config_path: Path,
        *,
        directory: Path | None = None,
        watch=True,
        initial_demo=False,
        review_only=False,
    ):
        super().__init__()
        self.config_path = config_path
        self.config_error = ""
        self.cfg = Settings()
        try:
            self.cfg = Settings.read(config_path)
        except (ValueError, OSError, TypeError) as ex:
            self.config_error = f"设置读取失败 ({type(ex).__name__})，保留原文件，改用 recovery.json"
            self.config_path = config_path.with_name("recovery.json")
            try:
                self.cfg = Settings.read(self.config_path)
            except (ValueError, OSError, TypeError):
                self.config_path = config_path.with_name("recovery-" + str(time.time_ns()) + ".json")
                self.config_error = "设置文件异常，原文件已保留，新设置保存在 " + self.config_path.name
        self.directory = directory or (Path(self.cfg.directory) if self.cfg.directory else default_logs())
        self.fleet = LiveFleet()
        self.watcher = None
        self.workers = []
        self.job = None
        self.busy = False
        self.review_only = review_only
        self.watch_enabled = watch and not review_only
        self.reviewing = False
        self.review: Review | None = None
        self.room_dialog = None
        self.review_geometry = None
        self.review_after_load = False
        self.replay: Replay | None = None
        self.live_choice = ""
        self.choice = ""
        self.selected_hidden = ""
        self.cutoffs = {}
        self.demo_order = []
        self.stopped = False
        self.last_tick = time.monotonic()
        self.last_shown = None
        self.dirty = True
        self.message = ""
        self.expire = 0.0
        self.last_count = -1
        self.save_timer = QTimer(self)
        self.save_timer.setSingleShot(True)
        self.save_timer.setInterval(320)
        self.save_timer.timeout.connect(self.save)
        self.setWindowTitle("FleetScope   /   舰队战斗监控")
        self.setWindowFlag(Qt.WindowType.WindowStaysOnTopHint, self.cfg.top)
        container = QWidget()
        self.setCentralWidget(container)
        self.pages = QVBoxLayout(container)
        self.pages.setContentsMargins(0, 0, 0, 0)
        self.pages.setSpacing(0)
        root = self.dashboard = QWidget()
        self.pages.addWidget(root)
        self.stack = QVBoxLayout(root)
        self.bar = Toolbar()
        self.bar.room.setVisible(not review_only)
        self.playback = Transport()
        if review_only:
            self.playback.live.hide()
        self.scroller = QScrollArea()
        self.scroller.setWidgetResizable(True)
        self.scroller.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.scroller.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Expanding)
        self.scroller.setStyleSheet(
            "QScrollArea {border:1px solid #263645; border-radius:6px; background:#101923;}"
        )
        self.board = Board()
        self.scroller.setWidget(self.board)
        self.scroller.verticalScrollBar().valueChanged.connect(self.board.scroll_heading)
        titles = [title + (" " + unit if unit.endswith(("/s", "DPS")) else "") for title, unit, _ in HEADINGS]
        self.columns = ColumnMenu(self.board, self.bar.columns, self.cfg.local_layout, LOCAL_FIELDS, titles)
        self.fold = FoldBar(self.columns, self.bar.periods, self.bar.pin)
        self.fold_play = button("回放", tip="播放 / 暂停回放  空格", kind="flat")
        self.fold_play.clicked.connect(self.play_pause)
        self.fold.row.addWidget(self.fold_play)
        self.fold_empty = label("", MUTED)
        self.fold_empty.setAlignment(CENTER)
        self.fold_empty.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Preferred)
        self.idle = Standby()
        self.inspector = Inspector()
        self.footer = Status()
        self.stack.addWidget(self.bar)
        self.stack.addWidget(self.fold)
        self.stack.addWidget(self.fold_empty)
        self.stack.addWidget(self.playback)
        self.stack.addWidget(self.scroller, 9)
        self.stack.addWidget(self.idle, 5)
        self.stack.addWidget(self.inspector, 1)
        self.stack.addWidget(self.footer)
        self._wire()
        self.setAcceptDrops(True)
        self.setFocusPolicy(Qt.FocusPolicy.StrongFocus)
        self.setFocus()
        self.appearance()
        self.restore_position()
        self.timer = QTimer(self)
        self.timer.setTimerType(Qt.TimerType.PreciseTimer)
        self.timer.setInterval(32)
        self.timer.timeout.connect(self.tick)
        if review_only:
            self.open_review_demo()
        elif initial_demo:
            self.enter(demo_replay())
        if self.watch_enabled:
            self.start_watch()
        self.refresh()
        self.timer.start()
        dark_title(self)

    def _wire(self):
        b = self.bar
        b.periods.button(self.cfg.window).setChecked(True)
        b.pin.setChecked(self.cfg.top)
        b.compact.setChecked(self.cfg.compact)
        b.window_changed.connect(self.set_width)
        b.pin.clicked.connect(self.set_top)
        b.compact.clicked.connect(self.set_compact)
        b.fold.clicked.connect(self.fold.fold)
        self.fold.mode_changed.connect(self._fold_changed)
        self.fold.metric_changed.connect(self._metric_changed)
        self.columns.changed.connect(self._columns_changed)
        b.options.clicked.connect(self.preferences)
        b.history.clicked.connect(self.history)
        b.room.clicked.connect(self.open_room)
        self.board.selected.connect(self.choose)
        self.board.context.connect(self.context_menu)
        self.board.activated.connect(self.expand_pilot)
        self.board.types_activated.connect(self.show_damage_types)
        self.board.reorder.connect(self.reorder)
        self.footer.folder.clicked.connect(self.preferences)
        self.footer.show_details.clicked.connect(lambda: self.detail_visible(True))
        self.footer.people.clicked.connect(self.roster)
        self.footer.rufa.clicked.connect(self.sync_rufa)
        self.footer.demo.clicked.connect(self.start_demo)
        self.idle.demo.clicked.connect(self.start_demo)
        self.idle.people.clicked.connect(self.roster)
        self.idle.location.clicked.connect(self.preferences)
        ins = self.inspector
        ins.change_fit.connect(self.set_fit)
        ins.change_mode.connect(self.set_mode)
        ins.edit.connect(self.edit_fit)
        ins.rufa.clicked.connect(self.sync_rufa)
        ins.export.clicked.connect(self.export_diagnostics)
        ins.damage_selected.connect(self.damage_peers)
        ins.module_selected.connect(self.module_peers)
        ins.manage.connect(self.roster)
        ins.collapse.connect(lambda: self.detail_visible(False))
        ins.select_tab(self.cfg.panel)
        ins.switched.connect(self.set_tab)
        v = self.playback
        v.prev.clicked.connect(lambda: self.jump(-1))
        v.next.clicked.connect(lambda: self.jump(1))
        v.play.clicked.connect(self.play_pause)
        v.stamp.clicked.connect(self.goto)
        v.track.valueChanged.connect(self.seek)
        v.track.sliderPressed.connect(self.pause)
        v.speed.currentTextChanged.connect(self.set_speed)
        v.skip.toggled.connect(self.set_skip)
        v.analysis.clicked.connect(self.show_review)
        v.live.clicked.connect(self.leave)
        self.panel_shortcuts = []
        for key, fn in [
            ("Ctrl+T", self.bar.pin.click),
            ("Ctrl+M", self.bar.compact.click),
            ("Ctrl+O", self.history),
            ("Ctrl+J", self.open_room),
            ("Ctrl+B", self.show_review),
            ("Ctrl+L", self.leave),
            ("Ctrl+G", self.goto),
            ("Ctrl+,", self.preferences),
            ("Ctrl+R", self.roster),
            ("Ctrl+Shift+R", self.sync_rufa),
            ("Ctrl+D", self.start_demo),
            ("Ctrl+1", lambda: self.set_width(5)),
            ("Ctrl+2", lambda: self.set_width(10)),
            ("Ctrl+3", lambda: self.set_width(30)),
            ("Space", self.play_pause),
            ("Left", lambda: self.jump(-1)),
            ("Right", lambda: self.jump(1)),
            ("Shift+Left", lambda: self.second(-1)),
            ("Shift+Right", lambda: self.second(1)),
        ]:
            shortcut = QShortcut(QKeySequence(key), self)
            shortcut.activated.connect(fn)
            self.panel_shortcuts.append(shortcut)

    def open_room(self):
        if self.review_only or self.replay or self.reviewing or self.stopped:
            return
        if self.room_dialog is None:
            from .room_dialog import RoomDialog

            self.room_dialog = RoomDialog(self)
            self.room_dialog.sharing_changed.connect(self._room_state)
        dialog = self.room_dialog
        if dialog.isMinimized():
            dialog.showNormal()
        dialog.show()
        dark_title(dialog)
        dialog.raise_()
        dialog.activateWindow()

    def _room_state(self, status):
        self.bar.room.setText(" " + (status or "联机"))
        self.bar.room.setFixedWidth(91 if status else 79)

    @property
    def recording_dir(self):
        return self.config_path.parent / "RoomLogs"

    def open_recording(self, path=None, *, parent=None):
        from .room_recording import RoomRecording
        from .room_viewer import RoomViewer

        parent = parent or self
        if self.room_dialog and self.room_dialog.client:
            QMessageBox.information(parent, "房间回放", "请先离开当前房间再回放。房主离开将解散房间。")
            return
        if not path:
            path, _ = QFileDialog.getOpenFileName(
                parent, "选择房间日志", str(self.recording_dir), "FleetScope 房间日志 (*.fsroom)"
            )
        if not path:
            return
        self.pause()
        if self.reviewing:
            self.review.stop_preview()
        try:
            with RoomRecording(Path(path)) as recording:
                viewer = RoomViewer(parent, recording)
                try:
                    viewer.exec()
                finally:
                    viewer.deleteLater()
        except (ValueError, OSError):
            QMessageBox.warning(parent, "房间回放", "无法打开房间日志。请检查文件是否可读且包含有效录制。")

    def start_watch(self):
        if not self.watch_enabled:
            return
        if self.room_dialog and self.room_dialog.client:
            self.room_dialog.stop_sharing()
        if self.watcher:
            self.watcher.stop()
        self.fleet = LiveFleet()
        self.cutoffs.clear()
        self.watcher = Watcher(self.directory, self)
        self.workers.append(self.watcher)
        self.watcher.batch.connect(self.receive)
        self.watcher.finished.connect(self.clean_workers)
        self.watcher.start()

    def clean_workers(self):
        for w in self.workers[:]:
            if w is not self.watcher and w.isFinished():
                self.workers.remove(w)
                w.deleteLater()

    def receive(self, batch: Batch):
        if self.stopped or self.sender() != self.watcher:
            return
        self.consume(batch)

    def consume(self, batch: Batch):
        prev = self.fleet.last_batch
        self.fleet.apply(batch)
        if self.room_dialog and self.room_dialog.client:
            self.room_dialog.collect_logs(batch)
        changed = batch.changes or (prev.error, prev.files, prev.failures, prev.pending) != (
            batch.error,
            batch.files,
            batch.failures,
            batch.pending,
        )
        if changed:
            for key in self.fleet.sessions:
                if key not in self.cfg.pilots:
                    self.cfg.remember(key)
                    self.defer_save()
            if not self.replay:
                self.dirty = True

    def tick(self):
        current = time.monotonic()
        if self.reviewing:
            self.last_tick = current
            return
        if self.replay and self.replay.playing:
            before = self.replay.playing
            self.replay.step(max(0, current - self.last_tick))
            if before != self.replay.playing:
                self.dirty = True
        self.last_tick = current
        if self.dirty or self.now != self.last_shown:
            self.refresh()

    @property
    def now(self):
        return self.replay.now if self.replay else int(time.time())

    @property
    def demo(self):
        return self.replay is not None and self.replay.demo is not None

    @property
    def profiles(self):
        return self.replay.demo if self.demo else self.cfg.pilots

    @property
    def order(self):
        return self.demo_order if self.demo else self.cfg.order

    def active_keys(self):
        if self.replay:
            keys = list(self.replay.tracks)
        else:
            keys = list(self.fleet.sessions)
            keys.extend(k for k in self.cfg.order if self.cfg.pilot(k).pinned and k not in keys)
        for k in keys:
            if k not in self.profiles:
                self.cfg.remember(k)
        return [
            k
            for k in self.order
            if k in keys and (not self.profiles[k].hidden or (self.replay and self.selected_hidden == k))
        ], bool(keys)

    def refresh(self):
        if self.stopped or self.reviewing:
            return
        now = self.now
        self.last_shown = now
        self.dirty = False
        live = self.replay is None
        b = self.fleet.last_batch
        mini = self.cfg.compact or self.fold.folded
        if self.replay:
            self.playback.sync(self.replay, mini)
            self.bar.badge("demo" if self.demo else "replay")
        else:
            self.bar.badge("bad" if b.error or b.failures else "live" if b.sampled else "start")
        keys, any_keys = self.active_keys()
        if self.choice not in keys:
            self.choice = keys[0] if keys else ""
        rows = []
        for k in keys:
            session = self.fleet.sessions.get(k) if live else self.replay.at(k)
            rows.append(
                snapshot(
                    k,
                    session,
                    self.profiles[k],
                    now,
                    self.cfg.window,
                    live=live,
                    alerts=self.cfg.alerts,
                    cutoff=self.cutoffs.get(k, 0) if live else 0,
                    directory_error=b.error if live else "",
                )
            )
        active = sum(s.enabled for s in rows)
        if rows:
            self.board.set_rows(rows, self.profiles, self.choice, mini)
            hh = self.board.height() + 2
            self.scroller.setMinimumHeight(min(hh, 77 if mini else 122))
            self.scroller.setMaximumHeight(hh)
        else:
            self.board.set_rows([], {}, "", mini)
        self.scroller.setVisible(bool(rows) and not self.fold.horizontal)
        self.idle.setVisible(not rows and not self.fold.folded)
        self.fold_empty.setVisible(not rows and self.fold.vertical)
        self.idle.art.setVisible(not mini)
        if not rows:
            self.idle.show_state(b.error if live else "", any_keys)
            self.fold_empty.setText(self.idle.heading.text())
        if self.fold.folded:
            self.fold_play.setVisible(not live)
            if not live:
                self.fold_play.setText("演示" if self.demo else "回放")
                self.fold_play.setIcon(self.playback.play.icon())
            self.fold.period.setText(f"{self.cfg.window}s")
            if self.fold.horizontal:
                self._display_strip()
        show = bool(rows) and not mini and self.cfg.details
        self.inspector.setVisible(show)
        minimum = 182 if mini else (485 if show else 290 if not rows else 255)
        if self.replay:
            minimum += 52
        if not self.fold.folded:
            self.setMinimumHeight(minimum)
        if show:
            current = next(s for s in rows if s.pilot == self.choice)
            self.inspector.display(current, self.profiles[self.choice], live)
        if len(rows) != self.last_count:
            self.last_count = len(rows)
            if self.fold.vertical:
                self._fit_fold()
            elif mini and not self.fold.folded:
                self.fit_height()
        self.footer.show_details.setVisible(bool(rows) and not mini and not show)
        self.footer.people.setVisible(mini or not show)
        self.footer.rufa.setVisible(bool(rows) and not show)
        self.footer.demo.setVisible(live and bool(rows) and not mini and active == 0)
        self.footer.clock.setText(utc(now) + "  UTC")
        self.footer.folder.setToolTip("设置日志目录\n" + str(self.directory))
        self.footer.info.setToolTip(
            str(self.directory)
            + f"\n本次监听已对齐 {b.aligned_pairs} 对本机命中或遥修，{b.aligned_timeouts} 条等待约 250 毫秒后独立显示。"
            if live
            else "历史回放，实时监听已关闭。"
            if not self.watch_enabled
            else "当前仅展示历史事件，实时日志仍在后台监听。"
        )
        if self.busy:
            self.status("正在载入战斗回放…", AMBER)
        elif self.config_error:
            self.status(self.config_error, RED)
        elif self.message and time.monotonic() < self.expire:
            self.status(self.message, AQUA)
        elif not live:
            suffix = "演示配装仅本次有效" if self.demo else "当前为历史日志"
            if self.review_only:
                suffix += "    ·    监听关闭"
            self.status(f"{len(rows)} 个角色    ·    {suffix}    ·    实战提示关闭", AMBER)
        elif b.error:
            self.status(b.error + "，正在重试。点击左侧文件夹检查目录。", RED)
        elif b.failures:
            self.status(f"{b.failures} 份日志读取异常，正在重试", RED)
        elif not b.sampled:
            self.status("正在检查 Gamelogs…")
        else:
            alerts = sum(bool(s.alert) for s in rows)
            if alerts:
                self.status(f"{alerts} 个角色有提示    ·    {active}/{len(rows)} 路有写入", RED)
            else:
                detail = "实战提示开" if self.cfg.alerts else "实战提示关"
                text = f"{len(rows)} 个角色    ·    {active} 路近期写入    ·    {detail}"
                if not rows:
                    text = f"已连接 Gamelogs    ·    {b.files:,} 份日志    ·    等待角色"
                if b.pending:
                    text += f"    ·    {b.pending} 份日志等待读取角色"
                self.status(text)

    def status(self, text, color=MUTED):
        self.footer.info.setStyleSheet(f"color:{color};")
        self.footer.info.setText(text)

    def notify(self, text):
        self.message = text
        self.expire = time.monotonic() + 4
        self.dirty = True

    def choose(self, key):
        if key not in self.profiles:
            return
        self.choice = key
        if not self.cfg.compact and not self.cfg.details and not self.fold.folded:
            self.detail_visible(True)
        else:
            self.refresh()
        self.ensure_chosen()

    def ensure_chosen(self):
        for i, s in enumerate(self.board.rows):
            if s.pilot == self.choice:
                scroll = self.scroller.verticalScrollBar()
                start = i * self.board.row_height
                bottom = start + self.board.head + self.board.row_height
                height = self.scroller.viewport().height()
                if start < scroll.value():
                    scroll.setValue(start)
                elif bottom > scroll.value() + height:
                    scroll.setValue(bottom - height)
                break

    def expand_pilot(self, key):
        self.fold.unfold()
        if self.cfg.compact:
            self.set_compact(False)
        self.choose(key)
        self.detail_visible(True)

    def show_damage_types(self, key):
        self.expand_pilot(key)
        self.inspector.show_damage_types()

    def context_menu(self, key, pos):
        self.choice = key
        self.refresh()
        a = self.profiles[key]
        menu = QMenu(self)
        menu.addAction("编辑配装", self.edit_fit)
        menu.addAction("同步 Rufa 配装", self.sync_rufa)
        menu.addAction("角色管理与排序", self.roster)
        fits = menu.addMenu("切换配装")
        for i, txt in enumerate(["未绑定"] + [f.title for f in a.fits]):
            item = fits.addAction(txt.replace("&", "&&"))
            item.setCheckable(True)
            item.setChecked(a.selected == i - 1)
            item.triggered.connect(lambda checked=False, n=i - 1: self.set_fit(n))
        modes = menu.addMenu("战斗模式")
        modes.setEnabled(bool(a.fit))
        for i, txt in enumerate(MODES):
            item = modes.addAction(txt)
            item.setCheckable(True)
            item.setChecked(a.mode == i)
            item.triggered.connect(lambda checked=False, n=i: self.set_mode(n))
        menu.addSeparator()
        if not self.replay:
            menu.addAction("取消固定显示" if a.pinned else "固定显示此角色", lambda: self.toggle_pin(key))
        menu.addAction("隐藏此角色", lambda: self.hide_pilot(key))
        menu.exec(pos)
        menu.deleteLater()

    def hide_pilot(self, key):
        if key == self.selected_hidden:
            self.selected_hidden = ""
        self.profiles[key].hidden = True
        self.defer_save()
        self.refresh()

    def toggle_pin(self, key):
        a = self.profiles[key]
        a.pinned = not a.pinned
        self.defer_save()
        self.refresh()

    def reorder(self, key, target):
        if key not in self.order or target not in self.order:
            return
        i = self.order.index(target)
        self.order.remove(key)
        self.order.insert(i, key)
        self.refresh()
        self.ensure_chosen()
        self.defer_save()

    def reset_comparison(self, key):
        if not self.demo:
            self.cutoffs[key] = int(time.time()) + 1
        self.notify("已重新积累实战窗口" if not self.replay else "已按当前配装重新计算回放数据")

    def set_fit(self, index):
        if not self.choice:
            return
        p = self.profiles[self.choice]
        if index != p.selected and -1 <= index < len(p.fits):
            p.selected = index
            self.reset_comparison(self.choice)
            self.refresh()
            self.defer_save()

    def set_mode(self, index):
        if not self.choice:
            return
        p = self.profiles[self.choice]
        if index != p.mode and 0 <= index < len(MODES):
            p.mode = index
            self.reset_comparison(self.choice)
            self.refresh()
            self.defer_save()

    def sync_rufa(self):
        key = self.choice
        if not key:
            self.roster()
            return
        self.pause()
        pilot = self.profiles[key]
        dlg = RufaDialog(key, pilot.fit, self)
        if dlg.exec():
            changed = not dlg.updating or dlg.result_fit != pilot.fit
            if dlg.updating:
                pilot.fits[pilot.selected] = dlg.result_fit
            else:
                pilot.fits.append(dlg.result_fit)
                pilot.selected = len(pilot.fits) - 1
            if changed:
                self.reset_comparison(key)
            self.notify(
                "已同步 Rufa 配装    ·    "
                + pilot.fit.title
                + ("    ·    演示中仅本次有效" if self.demo else "")
            )
            self.refresh()
            self.defer_save()
        dlg.deleteLater()

    def edit_fit(self):
        key = self.choice
        if not key:
            return
        self.pause()
        old = self.profiles[key]
        dialog = FitDialog(key, old, self)
        if dialog.exec():
            if old.fit != dialog.pilot.fit or old.selected != dialog.pilot.selected:
                self.reset_comparison(key)
            self.profiles[key] = dialog.pilot
            self.refresh()
            self.defer_save()
        dialog.deleteLater()

    def roster(self):
        self.pause()
        dlg = Roster(self.order, self.profiles, self.choice, None if self.demo else self.directory, self)
        if dlg.exec():
            for k, p in dlg.profiles.items():
                prev = self.profiles.get(k)
                if prev and (prev.fit != p.fit or prev.mode != p.mode):
                    self.reset_comparison(k)
            self.profiles.update(dlg.profiles)
            self.order[:] = dlg.keys + [k for k in self.order if k not in dlg.keys]
            if dlg.current:
                self.choice = dlg.current
            self.refresh()
            self.defer_save()
        dlg.deleteLater()

    def preferences(self):
        self.pause()
        if self.reviewing:
            self.review.stop_preview()
        dlg = Preferences(self.cfg, self.directory, self.config_path, self)
        slider = dlg.compact_opacity if self.cfg.compact else dlg.opacity
        if not self.reviewing:
            slider.valueChanged.connect(lambda value: self.setWindowOpacity(value / 100))
        if dlg.exec():
            self.cfg.alerts = dlg.alerts.isChecked()
            self.cfg.opacity = dlg.opacity.value()
            self.cfg.compact_opacity = dlg.compact_opacity.value()
            if self.directory != dlg.directory:
                self.directory = dlg.directory
                self.cfg.directory = str(self.directory)
                if self.review:
                    self.review.directory = self.directory
                if self.watch_enabled:
                    self.start_watch()
            self.refresh()
            self.defer_save()
        self.setWindowOpacity(1 if self.reviewing else self.cfg.active_opacity / 100)
        dlg.deleteLater()

    def set_tab(self, index):
        self.cfg.panel = index
        self.defer_save()

    def module_peers(self, kind, module):
        s = self.inspector.sample
        if not s or not s.enabled:
            return
        width = HISTORY if kind in EW_MODULES else s.width
        group = snapshot_group(s, kind, module, width)
        if group is None:
            return
        self.pause()
        dialog = ModulePeers(
            group,
            s.now - width + 1,
            s.now,
            self,
            lambda pilot: self.profiles[pilot].alias or pilot,
            live=True,
        )
        dialog.exec()
        dialog.deleteLater()

    def damage_peers(self, name, incoming, by="class"):
        s = self.inspector.sample
        if not s or not s.enabled:
            return
        self.pause()
        dialog = DamagePeers(
            {s.pilot: s.events},
            s.now - s.width + 1,
            s.now,
            by,
            name,
            incoming,
            self,
            lambda pilot: self.profiles[pilot].alias or pilot,
        )
        dialog.exec()
        dialog.deleteLater()

    def export_diagnostics(self):
        self.pause()
        s = self.inspector.sample
        if not s:
            return
        report = field_report(s, self.replay is None)
        filename = "FleetScope-" + utc(s.now, "%Y%m%d-%H%M%S") + ".json"
        path, _ = QFileDialog.getSaveFileName(self, "导出所选角色匿名统计", filename, "JSON (*.json)")
        if not path:
            return
        path = Path(path)
        if path.suffix.lower() != ".json" or path.resolve().is_relative_to(self.directory.resolve()):
            local_warning(self, "请在游戏日志目录之外另存为 .json 文件。")
            return
        try:
            save_json(path, report)
        except (ValueError, OSError) as err:
            local_warning(self, err)
            return
        self.notify("已导出匿名统计，不含角色名、路径或日志原文")

    def set_width(self, seconds):
        if seconds not in (5, 10, 30):
            return
        follow = self.cfg.smooth == self.cfg.window
        self.cfg.window = seconds
        if follow:
            self.cfg.smooth = seconds
            if self.review:
                self.review.set_smoothing(seconds)
        elif self.review:
            self.review.same_window.setChecked(self.cfg.smooth == seconds)
        self.bar.periods.button(seconds).setChecked(True)
        self.refresh()
        self.defer_save()

    def set_top(self, value):
        self.cfg.top = value
        self.bar.pin.setChecked(value)
        self.setWindowFlag(Qt.WindowType.WindowStaysOnTopHint, value)
        self.show()
        dark_title(self)
        self.defer_save()

    def _display_strip(self):
        col = self.fold.column
        entries = []
        for s in self.board.rows:
            name = self.profiles[s.pilot].alias or s.pilot
            note = [s.pilot] if name != s.pilot else []
            types = None
            if not s.enabled:
                value, color = "—", MUTED
                note.append(s.reason)
            elif col == TYPE_COL:
                value, color, types = "", MUTED, s.damage_types
                note.append(type_tip(types, s.width))
            elif col == 3:
                ew = s.last_ew
                value, color = "近期未见", MUTED
                if ew:
                    incoming = ew.direction == "in"
                    value = ("受" if incoming else "施") + ew.ewar
                    color = AMBER if incoming else BLUE
                    note.append(f"{ew.peer} · {s.now - ew.at}s")
            else:
                value, color = metric_text(s, col)
            if s.alert:
                note.append(s.alert)
            entries.append(StripEntry(name, value, color, "\n".join(note), types, warning=bool(s.alert)))
        self.fold.strip.display(entries, self.idle.heading.text())

    def _metric_changed(self):
        self._display_strip()
        self.defer_save()

    def _columns_changed(self, visibility):
        if self.fold.vertical and visibility:
            self._fit_fold()
        self.defer_save()

    def _fit_fold(self):
        width = sum(MINI[i] for i in self.board.columns)
        if self.fold.vertical:
            self.setMinimumSize(max(self.fold.minimumSizeHint().width() + 12, int(width * 0.84)), 117)
        else:
            self.setMinimumSize(0, self.fold.strip.height() + 8)
        self.fold.fit(width + 12, max(76, self.board.height()))

    def _fold_changed(self):
        folded = self.fold.folded
        self.bar.setVisible(not folded)
        self.footer.setVisible(not folded)
        self.playback.setVisible(not folded and self.replay is not None)
        if folded:
            self.setMinimumSize(0, 0)
            self.stack.setContentsMargins(6, 4, 6, 4)
            self.stack.setSpacing(4)
        else:
            self.appearance()
        self.refresh()
        if folded:
            self._fit_fold()

    def appearance(self):
        mini = self.cfg.compact
        self.setWindowOpacity(self.cfg.active_opacity / 100)
        self.setMinimumSize(704 if mini else 892, 182 if mini else 323)
        self.bar.mini(mini)
        self.bar.compact.setChecked(mini)
        self.stack.setContentsMargins(*((7, 4, 7, 3) if mini else (15, 10, 15, 6)))
        self.stack.setSpacing(4 if mini else 9)

    def save_geometry(self):
        if self.reviewing or self.isMaximized() or self.isMinimized() or not self.isVisible():
            return
        pos = list((self.fold.before if self.fold.folded else self.geometry()).getRect())
        if self.cfg.compact:
            self.cfg.compact_geometry = pos
        else:
            self.cfg.geometry = pos

    def restore_position(self):
        rect = self.cfg.compact_geometry if self.cfg.compact else self.cfg.geometry
        screens = QApplication.screens()
        avail = self.screen().availableGeometry()
        if rect:
            x, y, w, h = rect
            screen = next((s for s in screens if s.availableGeometry().contains(x + 40, y + 20)), None)
            if screen:
                avail = screen.availableGeometry()
                w = max(self.minimumWidth(), min(w, avail.width()))
                h = max(self.minimumHeight(), min(h, avail.height() - 42))
                self.setGeometry(
                    max(avail.left(), min(x, avail.right() - w + 1)),
                    max(avail.top() + 31, min(y, avail.bottom() - h + 1)),
                    w,
                    h,
                )
                return
        if self.cfg.compact:
            self.resize(833, 291)
        else:
            self.resize(max(892, min(1190, avail.width() - 42)), min(772, avail.height() - 55))

    def fit_height(self):
        if self.isMaximized() or self.fold.folded:
            return
        extra = 52 if self.replay else 0
        n = self.board.height() if self.board.rows else 224
        height = n + (96 if self.cfg.compact else 126) + extra
        avail = self.screen().availableGeometry().height()
        self.resize(self.width(), min(height, avail - 58))

    def set_compact(self, value):
        self.fold.unfold()
        if self.cfg.compact == value:
            return
        self.save_geometry()
        if self.isMaximized():
            self.showNormal()
        self.cfg.compact = value
        self.appearance()
        self.refresh()
        self.restore_position()
        if value:
            self.fit_height()
        self.defer_save()

    def detail_visible(self, value):
        self.cfg.details = value
        self.refresh()
        if not value:
            self.fit_height()
        elif not self.isMaximized():
            self.resize(
                self.width(),
                min(
                    self.screen().availableGeometry().height() - 55,
                    max(self.height(), self.board.height() + 425 + (52 if self.replay else 0)),
                ),
            )
        self.defer_save()

    @staticmethod
    def dropped_logs(event):
        urls = event.mimeData().urls()
        if not urls or not all(url.isLocalFile() and not url.host() for url in urls):
            return []
        paths = [Path(url.toLocalFile()) for url in urls]
        if len(paths) == 1 and paths[0].suffix.lower() == ".fsroom":
            return paths
        return paths if all(p.suffix.lower() == ".txt" for p in paths) else []

    def dragEnterEvent(self, event):
        if not self.busy and self.dropped_logs(event):
            event.acceptProposedAction()

    def dropEvent(self, event):
        paths = self.dropped_logs(event)
        if paths and not self.busy:
            self.pause()
            self.load_history(paths, review=True)
            event.acceptProposedAction()

    def history(self):
        if self.busy:
            return
        self.pause()
        if self.reviewing:
            self.review.stop_preview()
        dlg = Library(self.directory, self)
        if dlg.exec():
            if dlg.room_replay:
                self.open_recording()
            elif dlg.demo:
                self.open_review_demo()
            elif dlg.paths:
                self.load_history(dlg.paths, review=dlg.review)
        dlg.deleteLater()

    def load_history(self, paths, *, review=False):
        if self.busy:
            return
        if len(paths) == 1 and paths[0].suffix.lower() == ".fsroom":
            self.open_recording(paths[0])
            return
        self.busy = True
        self.review_after_load = review
        if self.reviewing:
            self.review.set_busy(True)
        self.job = Job(load_files, paths, self)
        self.job.result.connect(self.loaded)
        self.job.failed.connect(self.load_failure)
        self.job.start()
        self.refresh()

    def loaded(self, r):
        if self.stopped or self.sender() != self.job:
            return
        self.busy = False
        if self.reviewing:
            self.review.set_busy(False)
            if not self.review_after_load:
                self._close_review()
        self.enter(r)
        if self.review_after_load:
            self.show_review(from_position=False)

    def load_failure(self, message):
        if self.stopped or self.sender() != self.job:
            return
        self.busy = False
        if self.reviewing:
            self.review.set_busy(False)
        self.refresh()
        local_warning(self, message)

    def cancel_load(self):
        if self.busy and self.job:
            self.job.requestInterruption()
            self.job.wait()
            self.job = None
            self.busy = False
            if self.reviewing:
                self.review.set_busy(False)

    def start_demo(self):
        self.cancel_load()
        self.enter(demo_replay())

    def open_review_demo(self):
        self.cancel_load()
        self.enter(review_demo())
        self.show_review(from_position=False)

    def _create_review(self):
        self.review = Review(self.cfg, self.directory, offline=not self.watch_enabled)
        self.pages.addWidget(self.review)
        self.review.history.connect(self.history)
        self.review.settings.clicked.connect(self.preferences)
        self.review.new_demo.connect(self.open_review_demo)
        self.review.inspect.connect(self.inspect_moment)
        self.review.live.connect(self.leave)
        self.review.changed.connect(self.defer_save)
        self.review_shortcuts = []
        for key, fn in [
            ("Ctrl+O", self.history),
            ("Ctrl+D", self.open_review_demo),
            ("Ctrl+,", self.preferences),
            ("Ctrl+B", self.review.drill_down),
            ("Ctrl+L", self.leave),
            ("Space", self.review.drill_down),
            ("P", self.review.toggle_preview),
            ("L", self.review.loop.toggle),
            ("Left", lambda: self.review.step(-1)),
            ("Right", lambda: self.review.step(1)),
            ("Esc", self.review.whole),
        ]:
            shortcut = QShortcut(QKeySequence(key), self)
            shortcut.activated.connect(fn)
            self.review_shortcuts.append(shortcut)

    def show_review(self, checked=False, *, from_position=True):
        self.fold.unfold()
        if not self.replay:
            self.history()
            return
        self.pause()
        if self.review is None:
            self._create_review()
        self.review.directory = self.directory
        if not self.reviewing:
            self.save_geometry()
            self.before_review = self.geometry()
            self.reviewing = True
            for shortcut in self.panel_shortcuts:
                shortcut.setEnabled(False)
            for shortcut in self.review_shortcuts:
                shortcut.setEnabled(True)
            self.dashboard.hide()
            self.setMinimumSize(968, 610)
            self.setWindowTitle(
                "FleetScope   /   战斗复盘" + ("   ·   监听关闭" if not self.watch_enabled else "")
            )
            self.setWindowOpacity(1)
            self.review.show()
            if not self.isMaximized():
                avail = self.screen().availableGeometry()
                if self.review_geometry and avail.contains(self.review_geometry.center()):
                    self.setGeometry(self.review_geometry)
                else:
                    self.resize(min(1320, avail.width() - 36), min(820, avail.height() - 55))
                    self.move(
                        avail.x() + max(0, (avail.width() - self.width()) // 2),
                        avail.y() + max(0, (avail.height() - self.height() - 38) // 2),
                    )
        self.review.attach(
            self.replay, self.choice if from_position else "", self.now if from_position else None
        )
        self.setFocus()

    def _close_review(self):
        if not self.reviewing:
            return
        if not self.isMaximized():
            self.review_geometry = self.geometry()
        self.reviewing = False
        self.review.stop_preview()
        self.review.hide()
        for shortcut in self.review_shortcuts:
            shortcut.setEnabled(False)
        for shortcut in self.panel_shortcuts:
            shortcut.setEnabled(True)
        self.setWindowTitle(
            "FleetScope   /   " + ("逐秒回放   ·   监听关闭" if self.review_only else "舰队战斗监控")
        )
        self.dashboard.show()
        self.appearance()
        if not self.isMaximized():
            self.setGeometry(self.before_review)
        self.setFocus()

    def inspect_moment(self, key, at):
        if self.busy:
            return
        self._close_review()
        self.replay.seek(at)
        self.choice = key
        self.selected_hidden = key if key in self.profiles and self.profiles[key].hidden else ""
        self.refresh()
        self.ensure_chosen()
        if self.cfg.compact:
            self.fit_height()

    def enter(self, r: Replay):
        self.fold.unfold()
        if self.room_dialog:
            self.room_dialog.close()
        self.bar.room.hide()
        if self.review and self.review.replay is not r:
            self.review.release()
        self.selected_hidden = ""
        if not self.replay:
            self.live_choice = self.choice
        self.replay = r
        if self.demo:
            self.demo_order = list(r.tracks)
        else:
            for k in r.tracks:
                self.cfg.remember(k)
        self.choice = next(iter(r.tracks))
        self.playback.attach(r)
        self.last_tick = time.monotonic()
        self.message = ""
        self.refresh()
        if self.cfg.compact and not self.reviewing:
            self.fit_height()

    def leave(self):
        self.cancel_load()
        if not self.replay:
            return
        self.fold.unfold()
        if self.review_only:
            if not self.reviewing:
                self.show_review()
            return
        self._close_review()
        if self.review:
            self.review.release()
        self.replay = None
        self.bar.room.show()
        self.choice = self.live_choice
        self.playback.hide()
        self.message = ""
        self.refresh()
        if self.cfg.compact:
            self.fit_height()

    def pause(self):
        if self.replay:
            self.replay.playing = False
            self.playback.sync(self.replay, self.cfg.compact)

    def play_pause(self):
        if not self.replay:
            return
        r = self.replay
        if not r.playing and r.position >= r.end:
            r.seek(r.start)
        r.playing = not r.playing
        self.last_tick = time.monotonic()
        self.refresh()

    def jump(self, direction):
        if self.replay:
            self.pause()
            self.replay.jump(direction)
            self.refresh()

    def second(self, direction):
        if self.replay:
            self.pause()
            self.replay.seek(self.now + direction)
            self.refresh()

    def seek(self, value):
        if self.replay:
            self.replay.seek(value + self.replay.start)
            self.refresh()

    def goto(self):
        if self.replay:
            self.pause()
            dialog = TimeJump(self.replay, self)
            if dialog.exec():
                self.refresh()
            dialog.deleteLater()

    def set_speed(self, text):
        if self.replay:
            self.replay.speed = float(text.rstrip("×"))

    def set_skip(self, enabled):
        if self.replay:
            self.replay.skip = enabled

    def defer_save(self):
        self.save_timer.start()

    def save(self):
        try:
            self.cfg.save(self.config_path)
        except (OSError, ValueError) as ex:
            self.config_error = f"配置保存失败 ({type(ex).__name__})，本次更改仅在内存中生效"

    def closeEvent(self, event):
        self.stopped = True
        if self.room_dialog:
            self.room_dialog.close()
        if self.review:
            self.review.stop_preview()
        self.timer.stop()
        self.save_timer.stop()
        self.cancel_load()
        for worker in self.workers:
            worker.stop()
        for worker in self.workers:
            worker.wait()
        if self.job and self.job.isRunning():
            self.job.wait()
        self.save_geometry()
        self.save()
        super().closeEvent(event)
