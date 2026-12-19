"""Explicit Rufa sync. The log watcher keeps running during evaluation and preview."""

from __future__ import annotations

from pathlib import Path

from PySide6.QtCore import Qt
from PySide6.QtGui import QColor
from PySide6.QtWidgets import (
    QAbstractItemView,
    QCheckBox,
    QDialog,
    QFileDialog,
    QFrame,
    QGridLayout,
    QHBoxLayout,
    QHeaderView,
    QLineEdit,
    QPlainTextEdit,
    QTableWidget,
    QTableWidgetItem,
    QVBoxLayout,
    QWidget,
)

from .inspector import Combo
from .profiles import Fit
from .rufa import FIELD_LABELS, Preview, Source, preview_source
from .rufa_client import discover, read_connection
from .style import AMBER, AQUA, MUTED, RED, WHITE, button, label, line
from .tasks import Job


def _show(v):
    if isinstance(v, float):
        return f"{v:,.4f}".rstrip("0").rstrip(".")
    return str(v) if v is not None and v != "" else "—"


class RufaDialog(QDialog):
    def __init__(self, owner: str, current: Fit | None, parent=None, *, draft=False):
        super().__init__(parent)
        self.setWindowTitle("Rufa 配装同步  ·  FleetScope")
        self.resize(870, 658)
        self.setMinimumSize(746, 548)
        self.current = current
        self.link = current.rufa if current else None
        self.job = None
        self.preview: Preview | None = None
        self.result_fit: Fit | None = None
        self.checks = {}
        self.closing = False
        root = QVBoxLayout(self)
        root.setContentsMargins(20, 16, 20, 16)
        root.setSpacing(10)
        title = QHBoxLayout()
        title.addWidget(label("Rufa 配装同步", WHITE, 19, True))
        title.addWidget(label("  /  " + owner, AQUA, 14))
        title.addStretch()
        title.addWidget(label("本机只读  ·  按角色保存", MUTED, 12))
        root.addLayout(title)
        root.addWidget(line())
        self.inputs = QWidget()
        area = QVBoxLayout(self.inputs)
        area.setContentsMargins(0, 0, 0, 0)
        area.setSpacing(8)
        top = QHBoxLayout()
        self.mode = Combo(["关联本机文件", "粘贴文本"], 140)
        self.mode.setAccessibleName("配装来源")
        self.file = QLineEdit()
        self.file.setPlaceholderText("选择 EFT、Stats 或 Rufa 原生 JSON")
        self.file.setAccessibleName("来源文件")
        self.browse = button(" 浏览", "folder")
        self.browse.clicked.connect(
            lambda: self.choose(self.file, "选择一套配装", "Rufa (*.eft *.txt *.json)")
        )
        self.paste_tip = label("支持单套 EFT、Stats、Rufa 原生配置或计算结果 JSON", MUTED, 12)
        self.paste_tip.hide()
        top.addWidget(self.mode)
        top.addWidget(self.file, 1)
        top.addWidget(self.browse)
        top.addWidget(self.paste_tip, 1)
        self.runtime = button("连接设置", kind="flat", check=True)
        top.addWidget(self.runtime)
        area.addLayout(top)
        self.pasted = QPlainTextEdit()
        self.pasted.setAccessibleName("配装文本")
        self.pasted.setPlaceholderText("粘贴一套配装。只读入这次提供的内容，不保存剪贴板文本。")
        self.pasted.setFixedHeight(94)
        self.pasted.setStyleSheet(
            "QPlainTextEdit{background:#0e1722;color:#dce9f6;border:1px solid #2d4155;border-radius:5px;padding:5px;}"
        )
        self.pasted.hide()
        area.addWidget(self.pasted)
        self.setup = QFrame()
        self.setup.setObjectName("strip")
        extra = QGridLayout(self.setup)
        exe, db = discover()
        self.exe = QLineEdit(self.link.exe if self.link and self.link.exe else exe)
        self.db = QLineEdit(self.link.db if self.link and self.link.db else db)
        for i, (prompt, box, flt) in enumerate(
            (("Rufa 中文版", self.exe, "Rufa (rufa.exe)"), ("Pyfa 数据库", self.db, "SQLite (*.db)"))
        ):
            box.setAccessibleName(prompt)
            extra.addWidget(label(prompt, MUTED, 12), i, 0)
            extra.addWidget(box, i, 1)
            pick = button("选择")
            pick.clicked.connect(lambda _, b=box, s=prompt, f=flt: self.choose(b, s, f))
            extra.addWidget(pick, i, 2)
        extra.addWidget(
            label("使用 7afc6ee 中文版与 Pyfa 2.71.0 的 eve.db。读取已导出的结果无需安装。", MUTED, 12),
            2,
            0,
            1,
            2,
        )
        self.connect_file = button("导入连接", tip="从 MCP JSON 或 TOML 读取 Rufa 程序和数据库路径")
        self.connect_file.clicked.connect(self.import_connection)
        extra.addWidget(self.connect_file, 2, 2)
        self.setup.hide()
        self.runtime.toggled.connect(self.setup.setVisible)
        area.addWidget(self.setup)
        opts = QHBoxLayout()
        opts.addWidget(label("试算技能", MUTED, 12))
        self.level = Combo(["全 V", "全 0"], 84)
        self.level.setToolTip("仅用于本地试算。原生 JSON 自带的 pilot 优先，导出结果沿用原条件。")
        self.level.setAccessibleName("试算技能预设")
        opts.addWidget(self.level)
        self.reload = QCheckBox("计入装填")
        self.reload.setToolTip("仅对 Rufa 支持的配装生效。条件不支持会显示原因。")
        opts.addWidget(self.reload)
        opts.addStretch()
        opts.addWidget(label("同步到", MUTED, 12))
        self.target = Combo(["新建配装"] + (["更新当前配装"] if current else []), 149)
        self.target.setAccessibleName("同步方式")
        opts.addWidget(self.target)
        self.read = button("读取并预览", kind="accent")
        self.read.clicked.connect(self.load)
        opts.addWidget(self.read)
        area.addLayout(opts)
        root.addWidget(self.inputs)
        if self.link:
            self.file.setText(self.link.path)
            self.level.setCurrentIndex(int(self.link.level == 0))
            self.reload.setChecked(self.link.reload)
            self.target.setCurrentIndex(1)
            self.read.setText("重新同步")
        self.status = label("", AQUA, 13, True)
        self.status.setWordWrap(True)
        root.addWidget(self.status)
        self.grid = QTableWidget(0, 3)
        self.grid.setAccessibleName("配装字段预览")
        self.grid.setHorizontalHeaderLabels(["同步字段", "当前值", "Rufa 值"])
        self.grid.setAlternatingRowColors(True)
        self.grid.verticalHeader().hide()
        self.grid.verticalHeader().setDefaultSectionSize(32)
        self.grid.setShowGrid(False)
        self.grid.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        self.grid.setSelectionMode(QAbstractItemView.SelectionMode.NoSelection)
        self.grid.horizontalHeader().setSectionResizeMode(QHeaderView.ResizeMode.Stretch)
        root.addWidget(self.grid, 1)
        self.notes = label("", MUTED, 12)
        self.notes.setWordWrap(True)
        self.notes.setMaximumHeight(57)
        self.notes.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        root.addWidget(self.notes)
        root.addWidget(line())
        foot = QHBoxLayout()
        self.help = label("源文件保持原样。更新时只覆盖勾选项。", MUTED, 12)
        self.help.setWordWrap(True)
        foot.addWidget(self.help, 1)
        self.cancel = button("取消")
        self.cancel.clicked.connect(self.reject)
        self.apply_btn = button("应用到草稿" if draft else "保存并启用", kind="primary")
        self.apply_btn.clicked.connect(self.apply)
        foot.addWidget(self.cancel)
        foot.addWidget(self.apply_btn)
        root.addLayout(foot)
        self.mode.currentIndexChanged.connect(self.switch)
        self.file.textChanged.connect(self.invalidate)
        self.pasted.textChanged.connect(self.invalidate)
        self.level.currentIndexChanged.connect(self.invalidate)
        self.reload.toggled.connect(self.invalidate)
        self.exe.textChanged.connect(self.invalidate)
        self.db.textChanged.connect(self.invalidate)
        self.target.currentIndexChanged.connect(self.populate)
        self.grid.itemChanged.connect(self.enable_apply)
        self.invalidate()

    @property
    def updating(self):
        return self.target.currentIndex() == 1

    def choose(self, box, title, filt):
        path, _ = QFileDialog.getOpenFileName(self, title, box.text(), filt)
        if path:
            box.setText(path)
            if box is self.file:
                self.load()

    def import_connection(self):
        path, _ = QFileDialog.getOpenFileName(self, "选择 Rufa MCP 配置", "", "MCP (*.json *.toml)")
        if not path:
            return
        try:
            exe, db = read_connection(path)
        except (ValueError, OSError) as exc:
            self.invalidate()
            self.message("未导入连接，原路径已保留", str(exc), RED)
            return
        self.exe.setText(exe)
        self.db.setText(db)
        self.invalidate()
        self.message("已读入 Rufa 连接", "只使用程序和数据库路径。试算前会校验文件版本。")

    def switch(self, index):
        self.pasted.setVisible(bool(index))
        self.paste_tip.setVisible(bool(index))
        self.file.setVisible(not index)
        self.browse.setVisible(not index)
        self.invalidate()

    def invalidate(self, *args):
        self.preview = None
        self.checks.clear()
        self.grid.setRowCount(0)
        self.apply_btn.setEnabled(False)
        title = (
            "已关联  " + Path(self.link.path).name
            if self.link and self.file.text() == self.link.path and not self.mode.currentIndex()
            else "等待预览"
        )
        self.message(title, "从文件同步后可再次读取同一来源。粘贴文本只导入一次。")

    def message(self, title, note, color=MUTED):
        self.status.setText(title)
        self.notes.setStyleSheet(f"color:{color};background:transparent;")
        self.notes.setText(note[:130] + ("…  悬停查看详情" if len(note) > 130 else ""))
        self.notes.setToolTip(note)

    def load(self):
        if self.job:
            return
        self.invalidate()
        pasted = bool(self.mode.currentIndex())
        source = Source(
            "" if pasted else self.file.text().strip(),
            self.pasted.toPlainText() if pasted else "",
            self.exe.text().strip(),
            self.db.text().strip(),
            0 if self.level.currentIndex() else 5,
            self.reload.isChecked(),
        )
        self.inputs.setEnabled(False)
        self.message("正在读取本机配装…", "后台计算期间可取消。源文件和当前配装保持原样。")
        self.job = Job(preview_source, source, self)
        self.job.result.connect(self.receive)
        self.job.failed.connect(self.failed)
        self.job.finished.connect(self.finish)
        self.job.start()

    def failed(self, message):
        self.message("无法同步，原配装已保留", message, RED)

    def receive(self, preview):
        self.preview = preview
        self.populate()

    def populate(self, *args):
        p = self.preview
        if p is None:
            return
        info = [p.kind, p.context]
        linked = self.link and self.link.path == p.source.path
        if linked:
            info.append("文件未变" if self.link.digest == p.digest else "文件有更新")
        self.message(
            "   ·   ".join(info),
            "  ".join(p.notes) or "只同步已识别的字段。",
            AMBER if any("未计算" in x or "警告" in x or "缺少" in x for x in p.notes) else MUTED,
        )
        self.grid.blockSignals(True)
        self.checks.clear()
        self.grid.setRowCount(len(p.fields))
        self.grid.setHorizontalHeaderLabels(["同步字段", "当前值" if self.updating else "新配装", "Rufa 值"])
        for i, k in enumerate(k for k in FIELD_LABELS if k in p.fields):
            old = getattr(self.current, k) if self.updating else None
            check = QTableWidgetItem(FIELD_LABELS[k])
            check.setFlags(
                Qt.ItemFlag.ItemIsEnabled | Qt.ItemFlag.ItemIsUserCheckable | Qt.ItemFlag.ItemIsSelectable
            )
            enabled = not self.updating or (k in self.link.synced if linked else old in (None, ""))
            check.setCheckState(Qt.CheckState.Checked if enabled else Qt.CheckState.Unchecked)
            self.grid.setItem(i, 0, check)
            self.checks[k] = check
            for col, x in ((1, old), (2, p.fields[k])):
                cell = QTableWidgetItem(_show(x))
                cell.setToolTip(cell.text())
                cell.setForeground(QColor(AQUA if col == 2 and old != x else MUTED if col == 1 else WHITE))
                self.grid.setItem(i, col, cell)
        self.grid.blockSignals(False)
        self.enable_apply()

    def selected(self):
        return [k for k, item in self.checks.items() if item.checkState() == Qt.CheckState.Checked]

    def enable_apply(self, *args):
        self.apply_btn.setEnabled(bool(self.preview and self.selected() and not self.job))

    def finish(self):
        self.job.deleteLater()
        self.job = None
        self.inputs.setEnabled(True)
        self.enable_apply()
        if self.closing:
            super().reject()

    def apply(self):
        if self.job or not self.preview:
            return
        try:
            self.result_fit = self.preview.merge(self.current if self.updating else Fit(), self.selected())
        except (ValueError, OSError) as exc:
            self.failed(str(exc))
            self.apply_btn.setEnabled(False)
            return
        self.accept()

    def reject(self):
        if self.job:
            self.closing = True
            self.cancel.setEnabled(False)
            self.job.requestInterruption()
            return
        super().reject()

    def closeEvent(self, event):
        if self.job:
            event.ignore()
            self.reject()
        else:
            super().closeEvent(event)
