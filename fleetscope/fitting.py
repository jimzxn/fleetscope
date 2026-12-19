"""Per-character fitting editor. All mutations stay in a draft until Save."""

from __future__ import annotations

from copy import deepcopy
from pathlib import Path

from PySide6.QtCore import Qt
from PySide6.QtWidgets import (
    QDialog,
    QFileDialog,
    QFrame,
    QGridLayout,
    QHBoxLayout,
    QLineEdit,
    QListWidget,
    QMessageBox,
    QSizePolicy,
    QTableWidget,
    QTabWidget,
    QVBoxLayout,
    QWidget,
)

from .inspector import Combo
from .profiles import Fit, Pilot
from .rufa_dialog import RufaDialog
from .style import AQUA, MUTED, RED, WHITE, button, fmt, label, line


def field(placeholder="", limit=80):
    box = QLineEdit()
    box.setMaxLength(limit)
    box.setPlaceholderText(placeholder)
    box.setClearButtonEnabled(True)
    return box


def number_text(n):
    return "" if n is None else f"{n:.10f}".rstrip("0").rstrip(".")


def local_warning(parent, text):
    msg = QMessageBox(parent)
    msg.setWindowTitle("FleetScope")
    msg.setIcon(QMessageBox.Icon.Warning)
    msg.setTextFormat(Qt.TextFormat.PlainText)
    msg.setText(str(text))
    msg.addButton("知道了", QMessageBox.ButtonRole.AcceptRole)
    msg.exec()


class FitDialog(QDialog):
    def __init__(self, key: str, pilot: Pilot, parent=None):
        super().__init__(parent)
        self.setWindowTitle("船体与配装  ·  FleetScope")
        self.resize(842, 565)
        self.setMinimumSize(754, 525)
        self.pilot = deepcopy(pilot)
        self.owner = key
        self.current = -1
        self.busy = True
        self.boxes = {}
        root = QVBoxLayout(self)
        root.setContentsMargins(20, 17, 20, 14)
        root.setSpacing(12)
        header = QHBoxLayout()
        header.addWidget(label("船体与配装", WHITE, 19, True))
        header.addWidget(label("   /   " + key, AQUA, 14))
        header.addStretch()
        header.addWidget(label("按角色保存  ·  所有面板数值均可留空", MUTED, 12))
        root.addLayout(header)
        root.addWidget(line())
        main = QHBoxLayout()
        main.setSpacing(16)
        left = QVBoxLayout()
        left.setSpacing(8)
        self.list = QListWidget()
        self.list.setFixedWidth(186)
        self.list.currentRowChanged.connect(self.change)
        left.addWidget(self.list)
        row = QHBoxLayout()
        row.setSpacing(5)
        self.add_btn = button(" 新建", "plus", kind="accent")
        self.add_btn.clicked.connect(self.create)
        self.copy_btn = button(" 复制", "copy")
        self.copy_btn.clicked.connect(self.duplicate)
        self.del_btn = button("", "trash", "移除选中的配装，保存后生效", kind="danger")
        self.del_btn.clicked.connect(self.remove)
        for w in (self.add_btn, self.copy_btn, self.del_btn):
            row.addWidget(w)
        left.addLayout(row)
        iorow = QHBoxLayout()
        imp = button(" 导入", "import", "导入单套 JSON 配装")
        imp.clicked.connect(self.from_file)
        self.exp = button(" 导出", "export", "导出当前配装为 JSON，不含角色名")
        self.exp.clicked.connect(self.to_file)
        iorow.addWidget(imp)
        iorow.addWidget(self.exp)
        left.addLayout(iorow)
        self.rufa_btn = button("Rufa 同步", tip="读取本机 EFT、Stats 或 Rufa 原生配置", kind="accent")
        self.rufa_btn.clicked.connect(self.sync_rufa)
        left.addWidget(self.rufa_btn)
        self.unlink_btn = button("解除文件关联", tip="保留已同步的数值和源文件", kind="flat")
        self.unlink_btn.clicked.connect(self.unlink_rufa)
        left.addWidget(self.unlink_btn)
        main.addLayout(left)
        self.form = QWidget()
        right = QVBoxLayout(self.form)
        right.setContentsMargins(0, 0, 0, 0)
        right.setSpacing(12)
        row = QHBoxLayout()
        for key2, txt, ph in (("name", "配装名", "例  舰队后勤"), ("hull", "船体", "例  Guardian")):
            row.addWidget(label(txt, MUTED))
            self.boxes[key2] = box = field(ph, 42 if key2 == "name" else 80)
            box.setAccessibleName(txt)
            box.textChanged.connect(self.update_preview)
            row.addWidget(box, 1)
        right.addLayout(row)
        self.tabs = QTabWidget()
        right.addWidget(self.tabs, 1)
        self._tab(
            "电容与模式",
            [
                ("peak", "峰值回电  GJ/s", "可直接填入最终值"),
                ("regular", "常规耗电  GJ/s", "全船持续耗电"),
                ("capacity", "最大电容  GJ", "容量"),
                ("prop", "开推进耗电  GJ/s", "该模式全船合计"),
                ("recharge", "回充时间  s", "完整回充秒数"),
                ("full", "全开遥修耗电  GJ/s", "该模式全船合计"),
                ("burst", "单次大额耗电  GJ", "仅作配装参考"),
            ],
            "峰值回电优先采用手填值，留空时按 2.5 × 容量 ÷ 回充时间估算。各模式填写已计入技能与加成的总耗电，明确无耗电时填 0。",
        )
        self._tab(
            "火力与 Apply",
            [
                ("ship_dps", "整船纸面 DPS", "优先使用，含无人机"),
                ("ammo", "弹药或无人机", "例  Barrage M"),
                ("weapon_dps", "主武器 DPS", "可用齐射和周期推算"),
                ("drone_dps", "无人机 DPS", "已计入加成的数值"),
                ("volley", "主武器齐射  HP", "一次齐射的总伤害"),
                ("cycle", "武器周期  s", "秒"),
            ],
            "整船 DPS 留空时合计已填分组，主武器 DPS 也可由齐射 ÷ 周期推算。兑现率按实伤除以纸面值计算。若只填写部分分组，请同时填写整船值。",
        )
        self._repair_tab()
        self.preview = QFrame()
        self.preview.setObjectName("strip")
        bottom = QVBoxLayout(self.preview)
        bottom.setContentsMargins(12, 8, 12, 8)
        self.summary = label("", AQUA, 13, True)
        self.summary.setWordWrap(True)
        self.summary.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Preferred)
        bottom.addWidget(self.summary)
        right.addWidget(self.preview)
        main.addWidget(self.form, 1)
        root.addLayout(main, 1)
        root.addWidget(line())
        foot = QHBoxLayout()
        foot.addWidget(label("切换或修改配装后，相关窗口会重新积累。", MUTED, 12))
        foot.addStretch()
        cancel = button("取消")
        cancel.clicked.connect(self.reject)
        self.save_btn = button("保存并启用", kind="primary")
        self.save_btn.clicked.connect(self.commit)
        foot.addWidget(cancel)
        foot.addWidget(self.save_btn)
        root.addLayout(foot)
        if not self.pilot.fits:
            self.pilot.fits.append(Fit())
        self.busy = False
        self.rebuild(max(pilot.selected, 0))

    def _tab(self, title, fields, note):
        page = QWidget()
        layout = QVBoxLayout(page)
        layout.setContentsMargins(15, 13, 15, 10)
        layout.setSpacing(10)
        inputs = QGridLayout()
        inputs.setColumnStretch(0, 1)
        inputs.setColumnStretch(1, 1)
        inputs.setHorizontalSpacing(16)
        inputs.setVerticalSpacing(7)
        for i, (key, text, hint) in enumerate(fields):
            box = field(hint, 80 if key == "ammo" else 18)
            box.setAccessibleName(text)
            box.textChanged.connect(self.update_preview)
            self.boxes[key] = box
            pair = QVBoxLayout()
            pair.setSpacing(3)
            pair.addWidget(label(text, MUTED, 12))
            pair.addWidget(box)
            inputs.addLayout(pair, i // 2, i % 2)
        layout.addLayout(inputs)
        layout.addStretch()
        hint = label(note, MUTED, 12)
        hint.setWordWrap(True)
        layout.addWidget(hint)
        self.tabs.addTab(page, title)

    def _repair_tab(self):
        page = QWidget()
        layout = QVBoxLayout(page)
        layout.setContentsMargins(12, 12, 12, 12)
        overrides = QHBoxLayout()
        for key, text in (("armor_hp_s", "甲修合计"), ("shield_hp_s", "盾修合计")):
            overrides.addWidget(label(text + " HP/s", MUTED, 12))
            self.boxes[key] = box = field("可从 Rufa 同步", 18)
            box.setAccessibleName(text)
            box.textChanged.connect(self.update_preview)
            overrides.addWidget(box)
        layout.addLayout(overrides)
        top = QHBoxLayout()
        top.addWidget(label("每行一组同规格模块", MUTED, 12))
        top.addStretch()
        b = button(" 添加一组", "plus", kind="accent")
        b.clicked.connect(lambda: self.add_group())
        top.addWidget(b)
        layout.addLayout(top)
        self.repairs = QTableWidget(0, 6)
        self.repairs.setHorizontalHeaderLabels(["类型", "数量", "单次 HP", "周期 s", "单次 GJ", ""])
        self.repairs.verticalHeader().hide()
        self.repairs.setShowGrid(False)
        self.repairs.verticalHeader().setDefaultSectionSize(39)
        self.repairs.horizontalHeader().setMinimumSectionSize(34)
        for i, n in enumerate([80, 56, 92, 92, 92, 40]):
            self.repairs.setColumnWidth(i, n)
        for i in (2, 3, 4):
            self.repairs.horizontalHeader().setSectionResizeMode(
                i, self.repairs.horizontalHeader().ResizeMode.Stretch
            )
        layout.addWidget(self.repairs)
        tip = label(
            "优先使用上方理论合计，留空时按下方模块数量 × 单次值 ÷ 周期估算。给修有效率始终用日志同类最高修量计算。",
            MUTED,
            12,
        )
        tip.setWordWrap(True)
        layout.addWidget(tip)
        self.tabs.addTab(page, "遥修模块")

    def add_group(self, data=None):
        row = self.repairs.rowCount()
        if row >= 20:
            local_warning(self, "每套配装最多支持 20 组遥修。")
            return
        self.repairs.insertRow(row)
        kind = Combo(["甲修", "盾修"])
        if data:
            kind.setCurrentText(data.kind)
        kind.currentIndexChanged.connect(self.update_preview)
        self.repairs.setCellWidget(row, 0, kind)
        for j, key in enumerate(("qty", "hp", "cycle", "gj"), 1):
            box = field("", 12)
            box.setClearButtonEnabled(False)
            box.setText(number_text(getattr(data, key)) if data else "1" if j == 1 else "")
            box.textChanged.connect(self.update_preview)
            self.repairs.setCellWidget(row, j, box)
        b = button("", "trash", "移除这组", kind="flat")
        b.clicked.connect(lambda: self.remove_group(b))
        self.repairs.setCellWidget(row, 5, b)
        self.update_preview()

    def remove_group(self, btn):
        for i in range(self.repairs.rowCount()):
            if self.repairs.cellWidget(i, 5) is btn:
                self.repairs.removeRow(i)
                break
        self.update_preview()

    def values(self):
        fields = {k: b.text().strip() for k, b in self.boxes.items()}
        groups = []
        for r in range(self.repairs.rowCount()):
            qty = self.repairs.cellWidget(r, 1).text().strip()
            if not qty.isdecimal():
                raise ValueError("模块数量请填整数")
            groups.append(
                dict(
                    kind=self.repairs.cellWidget(r, 0).currentText(),
                    qty=int(qty),
                    hp=self.repairs.cellWidget(r, 2).text(),
                    cycle=self.repairs.cellWidget(r, 3).text(),
                    gj=self.repairs.cellWidget(r, 4).text(),
                )
            )
        fit = Fit.load({**fields, "repairs": groups})
        if self.current >= 0:
            original = self.pilot.fits[self.current]
            fit.rufa = deepcopy(original.rufa)
            for key, content in fields.items():
                old = getattr(original, key)
                if isinstance(old, float) and number_text(old) == content:
                    setattr(fit, key, old)
                if fit.rufa and key in fit.rufa.synced and getattr(fit, key) != old:
                    fit.rufa.synced.remove(key)
        return fit

    def update_preview(self, *args):
        if self.busy or self.current < 0:
            return
        try:
            fit = self.values()
        except ValueError as err:
            self.summary.setStyleSheet(f"color:{RED};")
            self.summary.setText(str(err))
            return
        self.summary.setStyleSheet(f"color:{AQUA};")
        hp = fit.repair_rate
        cost = (
            sum(g.cost for g in fit.repairs)
            if fit.repairs and all(g.cost is not None for g in fit.repairs)
            else None
        )
        self.summary.setText(
            f"峰值 {fmt(fit.peak_rate)} GJ/s   ·   火力 {fmt(fit.paper)} DPS   ·   遥修 {fmt(hp)} HP/s   ·   修耗 {fmt(cost)} GJ/s"
        )
        if self.list.item(self.current):
            self.list.item(self.current).setText(fit.name)

    def store(self):
        if self.current < 0:
            return True
        try:
            self.pilot.fits[self.current] = self.values()
        except ValueError as err:
            local_warning(self, err)
            return False
        return True

    def rebuild(self, index):
        self.busy = True
        self.list.clear()
        for fit in self.pilot.fits:
            self.list.addItem(fit.name)
        self.list.setCurrentRow(index)
        self.current = -1
        self.busy = False
        self.change(index)

    def change(self, index):
        if self.busy:
            return
        if not self.store():
            self.list.blockSignals(True)
            self.list.setCurrentRow(self.current)
            self.list.blockSignals(False)
            return
        self.current = index
        exists = index >= 0
        for w in (self.form, self.exp, self.del_btn, self.copy_btn):
            w.setEnabled(exists)
        self.save_btn.setText("保存并启用" if exists else "保存并解除绑定")
        self.busy = True
        fit = self.pilot.fits[index] if exists else Fit()
        self.unlink_btn.setVisible(bool(fit.rufa))
        self.rufa_btn.setText("重新同步 Rufa" if fit.rufa else "Rufa 同步")
        self.rufa_btn.setToolTip(fit.rufa.path if fit.rufa else "读取 EFT、Stats 或 Rufa 原生配置")
        for k, box in self.boxes.items():
            val = getattr(fit, k)
            box.setText(val if isinstance(val, str) else number_text(val))
        self.repairs.setRowCount(0)
        for group in fit.repairs:
            self.add_group(group)
        self.busy = False
        self.summary.setText("")
        self.update_preview()

    def create(self):
        if not self.store():
            return
        self.pilot.fits.append(Fit())
        self.rebuild(len(self.pilot.fits) - 1)
        self.boxes["name"].setFocus()
        self.boxes["name"].selectAll()

    def duplicate(self):
        if not self.store() or self.current < 0:
            return
        copy = deepcopy(self.pilot.fits[self.current])
        copy.rufa = None
        copy.name = copy.name[:38] + " 副本"
        self.pilot.fits.append(copy)
        self.rebuild(len(self.pilot.fits) - 1)

    def remove(self):
        if self.current < 0:
            return
        del self.pilot.fits[self.current]
        self.rebuild(min(self.current, len(self.pilot.fits) - 1))

    def sync_rufa(self):
        if not self.store():
            return
        fit = self.pilot.fits[self.current] if self.current >= 0 else None
        dlg = RufaDialog(self.owner, fit, self, draft=True)
        if dlg.exec():
            if dlg.updating or self.pilot.fits == [Fit()]:
                self.pilot.fits[self.current] = dlg.result_fit
                self.rebuild(self.current)
            else:
                self.pilot.fits.append(dlg.result_fit)
                self.rebuild(len(self.pilot.fits) - 1)
            self.tabs.setCurrentIndex(2 if dlg.result_fit.repair_rate is not None else 1)
        dlg.deleteLater()

    def unlink_rufa(self):
        if self.current >= 0 and self.store():
            self.pilot.fits[self.current].rufa = None
            self.rebuild(self.current)

    def from_file(self):
        if not self.store():
            return
        path, _ = QFileDialog.getOpenFileName(self, "导入配装", "", "JSON (*.json)")
        if not path:
            return
        try:
            fit = Fit.read(Path(path))
        except (OSError, ValueError) as err:
            local_warning(self, err)
            return
        if self.pilot.fits == [Fit()]:
            self.pilot.fits.clear()
        self.pilot.fits.append(fit)
        self.rebuild(len(self.pilot.fits) - 1)

    def to_file(self):
        if self.current < 0 or not self.store():
            return
        path, _ = QFileDialog.getSaveFileName(self, "导出配装", "FleetScope-fit.json", "JSON (*.json)")
        if not path:
            return
        if Path(path).suffix.lower() != ".json":
            local_warning(self, "请选择后缀为 .json 的保存位置。")
            return
        try:
            self.pilot.fits[self.current].export(Path(path))
        except (OSError, ValueError) as err:
            local_warning(self, err)

    def commit(self):
        if not self.store():
            return
        self.pilot.selected = self.current
        self.accept()
