"""Preferences, roster and multi-file history selection."""

from __future__ import annotations

from copy import deepcopy
from pathlib import Path

from PySide6.QtCore import Qt
from PySide6.QtWidgets import (
    QAbstractItemView,
    QCheckBox,
    QDialog,
    QFileDialog,
    QFrame,
    QHBoxLayout,
    QHeaderView,
    QListWidget,
    QSlider,
    QTableWidget,
    QTableWidgetItem,
    QVBoxLayout,
)

from . import VERSION
from .events import parse_header, utc
from .fitting import FitDialog, field, local_warning
from .inspector import Combo
from .profiles import Pilot, Settings
from .reader import HEADER_SIZE, default_logs, open_log
from .replay import index_folder
from .style import AQUA, CENTER, MUTED, WHITE, button, label, line
from .tasks import Job


def small_note(text):
    w = label(text, MUTED, 12)
    w.setWordWrap(True)
    return w


def standard(parent, title, width, height):
    parent.setWindowTitle(title + "  ·  FleetScope")
    parent.resize(width, height)
    root = QVBoxLayout(parent)
    root.setContentsMargins(20, 18, 20, 16)
    root.setSpacing(12)
    heading = QHBoxLayout()
    heading.addWidget(label(title, WHITE, 19, True))
    heading.addStretch()
    root.addLayout(heading)
    root.addWidget(line())
    return root, heading


def buttons(parent, root, text="保存"):
    root.addWidget(line())
    row = QHBoxLayout()
    row.addStretch()
    cancel = button("取消")
    cancel.clicked.connect(parent.reject)
    ok = button(text, kind="primary")
    row.addWidget(cancel)
    row.addWidget(ok)
    root.addLayout(row)
    return row, ok


class Preferences(QDialog):
    def __init__(self, cfg: Settings, directory: Path, config_file: Path, parent=None):
        super().__init__(parent)
        self.setMinimumWidth(609)
        layout, title = standard(self, "监控设置", 650, 507)
        title.addWidget(label("FleetScope  " + VERSION, MUTED, 12))
        layout.addWidget(label("EVE 日志目录", WHITE, 14, True))
        row = QHBoxLayout()
        self.path = field("选择 Gamelogs 文件夹", 1024)
        self.path.setText(str(directory))
        self.path.setCursorPosition(0)
        self.path.setAccessibleName("日志目录")
        row.addWidget(self.path)
        auto = button("自动定位")
        auto.clicked.connect(lambda: self.path.setText(str(default_logs())))
        row.addWidget(auto)
        browse = button(" 浏览", "folder")
        browse.clicked.connect(self.browse)
        row.addWidget(browse)
        layout.addLayout(row)
        layout.addWidget(
            small_note("仅从所选文件夹读取英文 Gamelogs。角色由 Listener 识别，旧记录不会触发实战提示。")
        )
        layout.addWidget(line())
        self.alerts = QCheckBox("实战视觉提示")
        self.alerts.setChecked(cfg.alerts)
        layout.addWidget(self.alerts)
        layout.addWidget(
            small_note(
                "新收到的反跳尝试、ECM、锁定打断、电容不足及有外部电量变化时的负余量，会短时高亮角色行。关闭后仍保留数值配色。"
            )
        )
        layout.addWidget(line())

        def opacity_slider(mode, value, active):
            row = QHBoxLayout()
            title = mode + "模式不透明度"
            caption = label(title, WHITE)
            caption.setFixedWidth(108)
            current = label("当前" if active else "", AQUA, 12, True)
            current.setFixedWidth(34)
            slider = QSlider(Qt.Orientation.Horizontal)
            slider.setRange(50, 100)
            slider.setValue(value)
            slider.setAccessibleName(title)
            percent = label(f"{value}%", AQUA, 14, True)
            percent.setFixedWidth(46)
            slider.valueChanged.connect(lambda v: percent.setText(f"{v}%"))
            for widget in (caption, current, slider, percent):
                row.addWidget(widget)
            layout.addLayout(row)
            return slider

        self.opacity = opacity_slider("展开", cfg.opacity, not cfg.compact)
        self.compact_opacity = opacity_slider("紧凑", cfg.compact_opacity, cfg.compact)
        layout.addWidget(
            small_note(
                "设置将应用于逐秒回放和监控面板。战斗复盘图保持完全不透明。"
                if getattr(parent, "reviewing", False)
                else "拖动当前模式的滑块可预览。切换模式会恢复各自的设置，战斗复盘图保持完全不透明。"
            )
        )
        layout.addStretch()
        layout.addWidget(line())
        layout.addWidget(
            small_note(
                "快捷键    Ctrl + T 置顶     Ctrl + M 紧凑     Ctrl + O 日志     Ctrl + B 复盘     空格 播放 / 暂停"
            )
        )
        cfg_text = label("本机配置    " + str(config_file), MUTED, 12)
        cfg_text.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        cfg_text.setWordWrap(True)
        layout.addWidget(cfg_text)
        self.row, self.ok = buttons(self, layout, "应用")
        self.ok.clicked.connect(self.submit)

    def browse(self):
        result = QFileDialog.getExistingDirectory(self, "选择 EVE 的 Gamelogs 目录", self.path.text())
        if result:
            self.path.setText(result)

    def submit(self):
        raw = self.path.text().strip().strip('"')
        if not raw or not Path(raw).is_absolute():
            local_warning(self, "请选择 Gamelogs 文件夹的完整路径。")
            return
        self.directory = Path(raw)
        self.accept()


def discover(directory: Path, cancel):
    names = {}
    for path in directory.iterdir():
        if cancel():
            break
        if path.suffix.lower() != ".txt" or path.is_symlink():
            continue
        try:
            with open_log(path) as f:
                h = parse_header(f.read(HEADER_SIZE))
            if h:
                names[h.pilot] = max(h.start, names.get(h.pilot, 0))
        except OSError:
            continue
    return sorted(names, key=lambda name: -names[name])


class Roster(QDialog):
    def __init__(
        self, keys: list[str], profiles: dict[str, Pilot], current: str, directory: Path | None, parent=None
    ):
        super().__init__(parent)
        self.keys = list(keys)
        self.profiles = {k: deepcopy(profiles.get(k, Pilot())) for k in keys}
        self.current = ""
        self.directory = directory
        self.job = None
        root, top = standard(self, "角色管理", 681, 470)
        self.find = button(" 从日志发现角色", "folder", "只读目录内各会话的角色头信息")
        self.find.clicked.connect(self.search)
        top.addWidget(self.find)
        self.find.setVisible(directory is not None)
        main = QHBoxLayout()
        main.setSpacing(17)
        left = QVBoxLayout()
        self.people = QListWidget()
        self.people.setMinimumWidth(208)
        self.people.currentRowChanged.connect(self.select)
        left.addWidget(self.people)
        row = QHBoxLayout()
        self.up = button(" 上移", "up")
        self.down = button(" 下移", "down")
        self.up.clicked.connect(lambda: self.move_item(-1))
        self.down.clicked.connect(lambda: self.move_item(1))
        row.addWidget(self.up)
        row.addWidget(self.down)
        left.addLayout(row)
        main.addLayout(left, 4)
        self.form = QFrame()
        self.form.setObjectName("card")
        form = QVBoxLayout(self.form)
        form.setContentsMargins(17, 14, 17, 14)
        form.setSpacing(10)
        self.name = label("请选择角色", AQUA, 15, True)
        form.addWidget(self.name)
        form.addWidget(line())
        self.alias = field("留空时显示日志中的角色名", 36)
        self.group = field("例  后勤一组、火力、主号", 16)
        for title, w in (("显示别名", self.alias), ("分组", self.group)):
            form.addWidget(label(title, MUTED, 12))
            form.addWidget(w)
        self.pin = QCheckBox("固定显示，未写入日志时也保留一行")
        self.hide_row = QCheckBox("从面板隐藏，不参加合计")
        form.addWidget(self.pin)
        form.addWidget(self.hide_row)
        self.edit_fit = button(" 编辑角色配装", "fit")
        self.edit_fit.clicked.connect(self.edit)
        form.addStretch()
        form.addWidget(self.edit_fit)
        main.addWidget(self.form, 6)
        root.addLayout(main, 1)
        self.notice = small_note(
            "可以从以往日志中找到角色，提前设置配装。调整后点击保存，后续会话沿用相同顺序。"
        )
        root.addWidget(self.notice)
        row, ok = buttons(self, root)
        ok.clicked.connect(self.submit)
        self.rebuild(current)
        if not self.keys and self.directory:
            self.search()

    def search(self):
        if self.job and self.job.isRunning():
            return
        self.job = Job(discover, self.directory, self)
        self.job.result.connect(self.found)
        self.job.failed.connect(self.on_error)
        self.find.setEnabled(False)
        self.notice.setText("正在读取角色名称…")
        self.job.start()

    def found(self, names):
        if not self.isVisible():
            return
        self.store()
        extra = [k for k in names if k not in self.profiles]
        for k in extra:
            self.keys.append(k)
            self.profiles[k] = Pilot()
        self.rebuild(self.current)
        self.notice.setText(
            f"读到 {len(names)} 个角色，新增 {len(extra)} 个。勾选固定显示可在开游戏前检查布局。"
        )
        self.find.setEnabled(True)

    def on_error(self, message):
        self.notice.setText("无法读取日志目录，请先在设置中选择 Gamelogs。")
        self.find.setEnabled(True)

    def store(self):
        if not self.current:
            return
        p = self.profiles[self.current]
        p.alias = self.alias.text().strip()
        p.group = self.group.text().strip()
        p.pinned = self.pin.isChecked()
        p.hidden = self.hide_row.isChecked()
        idx = self.keys.index(self.current)
        if self.people.item(idx):
            self.people.item(idx).setText(self.row_text(self.current))

    def row_text(self, key):
        p = self.profiles[key]
        return ("隐藏  " if p.hidden else "固定  " if p.pinned else "") + (p.alias or key)

    def rebuild(self, target):
        self.people.blockSignals(True)
        self.people.clear()
        self.people.addItems([self.row_text(k) for k in self.keys])
        idx = self.keys.index(target) if target in self.keys else 0 if self.keys else -1
        self.people.setCurrentRow(idx)
        self.people.blockSignals(False)
        self.current = ""
        self.select(idx)

    def select(self, idx):
        self.store()
        self.up.setEnabled(idx > 0)
        self.down.setEnabled(0 <= idx < len(self.keys) - 1)
        self.form.setEnabled(idx >= 0)
        if idx < 0:
            return
        self.current = self.keys[idx]
        p = self.profiles[self.current]
        self.name.setText(self.current)
        self.alias.setText(p.alias)
        self.group.setText(p.group)
        self.pin.setChecked(p.pinned)
        self.hide_row.setChecked(p.hidden)
        self.edit_fit.setText("  " + (p.fit.name if p.fit else "编辑角色配装"))

    def move_item(self, direction):
        self.store()
        old = self.people.currentRow()
        new = old + direction
        if old >= 0 and 0 <= new < len(self.keys):
            self.keys[old], self.keys[new] = self.keys[new], self.keys[old]
            self.rebuild(self.current)

    def edit(self):
        self.store()
        dlg = FitDialog(self.current, self.profiles[self.current], self)
        if dlg.exec():
            self.profiles[self.current] = dlg.pilot
            self.select(self.people.currentRow())

    def submit(self):
        self.store()
        self.accept()

    def done(self, result):
        if self.job and self.job.isRunning():
            self.job.requestInterruption()
            self.job.wait()
        super().done(result)


class TimeJump(QDialog):
    def __init__(self, replay, parent=None):
        super().__init__(parent)
        self.replay = replay
        root, top = standard(self, "跳转到日志时间", 450, 230)
        top.addWidget(label("UTC", AQUA, 14, True))
        self.time = field("年.月.日 时:分:秒", 24)
        self.time.setText(utc(replay.now, "%Y.%m.%d %H:%M:%S"))
        self.time.setSelection(11, 8)
        root.addWidget(self.time)
        self.help = small_note(
            "可跳转范围    "
            + utc(replay.start, "%Y.%m.%d %H:%M:%S")
            + "  –  "
            + utc(replay.end, "%Y.%m.%d %H:%M:%S")
        )
        root.addWidget(self.help)
        row, ok = buttons(self, root, "跳转")
        ok.clicked.connect(self.submit)
        self.time.returnPressed.connect(self.submit)

    def submit(self):
        try:
            self.replay.goto(self.time.text())
        except ValueError as err:
            self.help.setText(str(err))
            return
        self.accept()


class Library(QDialog):
    def __init__(self, directory: Path, parent=None):
        super().__init__(parent)
        self.catalog = []
        self.paths = []
        self.demo = False
        self.room_replay = False
        self.review = True
        self.directory = directory
        self.setMinimumSize(695, 415)
        root, heading = standard(self, "战斗回放", 865, 548)
        self.room_btn = button(" 房间回放", "folder", "打开已录制的多人房间日志（.fsroom）")
        self.room_btn.clicked.connect(self.use_recording)
        heading.addWidget(self.room_btn)
        self.demo_btn = button(" 三角色演示", "play", kind="accent")
        self.demo_btn.clicked.connect(self.use_demo)
        heading.addWidget(self.demo_btn)
        top = QHBoxLayout()
        self.search = field("搜索角色、日期或文件名", 100)
        self.search.textChanged.connect(self.filter)
        top.addWidget(self.search, 1)
        self.category = Combo(
            ["有战斗记录", "含给修", "含收修", "含电容", "含电子战", "含火力", "所有会话"], 130
        )
        self.category.currentIndexChanged.connect(self.filter)
        top.addWidget(self.category)
        self.join = button("选中同时段角色")
        self.join.clicked.connect(self.overlap)
        top.addWidget(self.join)
        root.addLayout(top)
        self.grid = QTableWidget(0, 5)
        self.grid.setHorizontalHeaderLabels(["角色", "会话开始 UTC", "结束 UTC", "战斗行", "事件类别"])
        self.grid.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        self.grid.setSelectionMode(QAbstractItemView.SelectionMode.ExtendedSelection)
        self.grid.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        self.grid.setAlternatingRowColors(True)
        self.grid.setShowGrid(False)
        self.grid.setWordWrap(False)
        self.grid.verticalHeader().hide()
        self.grid.verticalHeader().setDefaultSectionSize(31)
        self.grid.horizontalHeader().setSectionResizeMode(0, QHeaderView.ResizeMode.Stretch)
        self.grid.horizontalHeader().setSectionResizeMode(4, QHeaderView.ResizeMode.Stretch)
        for j, n in enumerate((0, 162, 95, 80)):
            if j:
                self.grid.setColumnWidth(j, n)
        self.grid.itemSelectionChanged.connect(self.status)
        self.grid.itemDoubleClicked.connect(lambda item: self.submit())
        root.addWidget(self.grid, 1)
        self.info = small_note("正在扫描历史日志…")
        root.addWidget(self.info)
        footer, self.ok = buttons(self, root, "战斗复盘")
        self.ok.setEnabled(False)
        self.ok.clicked.connect(self.submit)
        self.classic = button("逐秒回放")
        self.classic.setEnabled(False)
        self.classic.clicked.connect(self.classic_playback)
        footer.insertWidget(footer.count() - 1, self.classic)
        external = button(" 选择其他文件", "folder")
        external.clicked.connect(self.external)
        footer.insertWidget(0, external)
        self.job = Job(index_folder, directory, self)
        self.job.result.connect(self.found)
        self.job.failed.connect(self.error)
        self.job.start()

    def found(self, result):
        self.catalog, failed = result
        self.failed = failed
        self.grid.setUpdatesEnabled(False)
        self.grid.setRowCount(len(self.catalog))
        for i, item in enumerate(self.catalog):
            for j, text in enumerate(
                (
                    item.pilot,
                    utc(item.start, "%Y.%m.%d  %H:%M:%S"),
                    utc(item.end),
                    str(item.count),
                    "  ".join(k for k in ("给修", "收修", "电容", "电子战", "火力") if k in item.categories)
                    or "—",
                )
            ):
                cell = QTableWidgetItem(text)
                cell.setToolTip(text + "\n" + item.path.name)
                if j in (1, 2, 3):
                    cell.setTextAlignment(CENTER)
                self.grid.setItem(i, j, cell)
        self.grid.setUpdatesEnabled(True)
        self.filter()

    def error(self, message):
        self.info.setText("找不到日志目录。可以选择其他文件，或直接使用三角色演示。")

    def filter(self):
        q = self.search.text().casefold().strip()
        self.grid.clearSelection()
        first = None
        category = self.category.currentText()
        for i, item in enumerate(self.catalog):
            match = (
                category == "所有会话"
                or (category == "有战斗记录" and item.count > 0)
                or category.removeprefix("含") in item.categories
            )
            visible = match and (
                not q
                or q in (item.pilot + " " + item.path.name + " " + utc(item.start, "%Y.%m.%d")).casefold()
            )
            self.grid.setRowHidden(i, not visible)
            if visible and first is None:
                first = i
        if first is not None:
            self.grid.selectRow(first)
        self.status()

    def selection(self):
        return [
            self.catalog[m.row()]
            for m in self.grid.selectionModel().selectedRows()
            if not self.grid.isRowHidden(m.row())
        ]

    def status(self):
        selected = self.selection()
        n = sum(not self.grid.isRowHidden(i) for i in range(len(self.catalog)))
        note = f"显示 {n} 份会话，已选 {len(selected)} 份。按住 Ctrl 多选，或自动匹配同时段的角色。"
        if getattr(self, "failed", 0):
            note += f"   {self.failed} 份读取失败"
        self.info.setText(note)
        self.ok.setEnabled(bool(selected))
        self.classic.setEnabled(bool(selected))
        self.join.setEnabled(bool(selected))

    def overlap(self):
        sel = self.selection()
        if not sel:
            return
        self.search.clear()
        if self.category.currentText() != "所有会话":
            self.category.setCurrentIndex(0)
        self.grid.blockSignals(True)
        self.grid.clearSelection()
        for i, item in enumerate(self.catalog):
            if self.grid.isRowHidden(i):
                continue
            if any(item.start <= s.end and s.start <= item.end for s in sel):
                for j in range(5):
                    self.grid.item(i, j).setSelected(True)
        self.grid.blockSignals(False)
        self.status()

    def use_recording(self):
        self.room_replay = True
        self.accept()

    def use_demo(self):
        self.demo = True
        self.accept()

    def external(self):
        paths, _ = QFileDialog.getOpenFileNames(
            self, "选择一个或多个角色的日志", str(self.directory), "EVE Gamelogs (*.txt)"
        )
        if paths:
            self.paths = [Path(x) for x in paths]
            self.accept()

    def classic_playback(self):
        self.review = False
        self.submit()

    def submit(self):
        self.paths = [x.path for x in self.selection()]
        if self.paths:
            self.accept()

    def done(self, result):
        if self.job.isRunning():
            self.job.requestInterruption()
            self.job.wait()
        super().done(result)
