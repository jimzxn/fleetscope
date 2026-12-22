"""Temporary room. The only input to publication is explicitly selected live data or a sample."""

from __future__ import annotations

import time
from functools import partial
from time import monotonic

from PySide6.QtCore import QPoint, QRectF, Qt, QTimer, Signal
from PySide6.QtGui import QColor
from PySide6.QtWidgets import (
    QAbstractItemView,
    QApplication,
    QButtonGroup,
    QCheckBox,
    QDialog,
    QFrame,
    QGridLayout,
    QHBoxLayout,
    QHeaderView,
    QLineEdit,
    QScrollArea,
    QSizePolicy,
    QStyledItemDelegate,
    QTableWidget,
    QTableWidgetItem,
    QVBoxLayout,
    QWidget,
)

from .monitor import ColumnMenu, FoldBar
from .profiles import ROOM_FIELDS, WINDOWS
from .room import SNAPSHOT_TTL, RoomClient, source_rank
from .room_lines import RoomLineSource
from .room_metrics import MAX_PILOTS, build_rows, row_view, sample_rows, total_view
from .room_recording import RoomRecorder
from .strip import StripEntry
from .style import (
    AMBER,
    AQUA,
    BLUE,
    CENTER,
    DIM,
    LEFT,
    LILAC,
    MUTED,
    RED,
    WHITE,
    button,
    font,
    label,
    line,
    pixmap,
    rate,
    sign_color,
)
from .type_chart import paint_type_bars, type_tip


class _Types(QStyledItemDelegate):
    def paint(self, painter, option, index):
        super().paint(painter, option, index)
        profiles = index.data(Qt.ItemDataRole.UserRole)
        if profiles:
            painter.save()
            paint_type_bars(painter, QRectF(option.rect).adjusted(5, 5, -5, -5), profiles)
            painter.restore()


def _late(age):
    if age >= SNAPSHOT_TTL:
        return "离线"
    return "延迟" if age >= 3 else ""


def _member_status(member):
    return "离线" if member["route"] == "离线" else _late(member["age"])


def _time_tip(age, offset):
    text = f"距上次更新 {age:.1f} 秒。各角色异步计算，合计使用各自最新的有效结果。"
    if abs(offset) >= 3:
        direction = "早" if offset > 0 else "晚"
        text += (
            f"\n采样时间比本机{direction}约 {abs(offset)} 秒，包含传输耗时及系统钟差。"
            "\n时区不影响联机。若长期相差较大，可检查 Windows 时间同步。"
        )
    return text


def _cycle(value):
    return "待下轮" if value is None else rate(value, 2)


class RoomTable(QTableWidget):
    """Pinning and collapsing affect presentation only. All current rows still count."""

    columns_changed = Signal(list)
    columns_requested = Signal(QPoint)

    COLUMNS = (
        "玩家",
        "角色",
        "状态",
        "输出\nDPS",
        "承伤\nDPS",
        "承伤构成\n电热动爆混未",
        "给修\nHP/s",
        "有效率",
        "收修\nHP/s",
        "毁电\nGJ/s",
        "被毁电\nGJ/s",
        "净电\nGJ/s",
    )

    def __init__(self):
        super().__init__(0, len(self.COLUMNS))
        self.columns = list(range(len(self.COLUMNS)))
        self._setting_columns = False
        self.setHorizontalHeaderLabels(self.COLUMNS)
        self.verticalHeader().hide()
        self.verticalHeader().setDefaultSectionSize(33)
        header = self.horizontalHeader()
        header.setSectionsMovable(True)
        header.sectionMoved.connect(self._columns_moved)
        header.setContextMenuPolicy(Qt.ContextMenuPolicy.CustomContextMenu)
        header.customContextMenuRequested.connect(
            lambda pos: self.columns_requested.emit(header.viewport().mapToGlobal(pos))
        )
        for col in self.columns:
            self.horizontalHeaderItem(col).setToolTip("按住表头左右拖动排序，右键选择监控列。")
        header.setMinimumSectionSize(60)
        header.setSectionResizeMode(QHeaderView.ResizeMode.Stretch)
        for col, width in enumerate((126, 165, 163, 0, 0, 98)):
            if width:
                header.setSectionResizeMode(col, QHeaderView.ResizeMode.Interactive)
                self.setColumnWidth(col, width)
        self.setItemDelegateForColumn(5, _Types(self))
        self.setShowGrid(False)
        self.setAlternatingRowColors(True)
        self.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        self.setSelectionMode(QAbstractItemView.SelectionMode.NoSelection)
        self.setHorizontalScrollMode(QAbstractItemView.ScrollMode.ScrollPerPixel)
        self.setMinimumHeight(130)
        self.setAccessibleName("房间战斗统计")
        self.cellDoubleClicked.connect(self._toggle)
        self.strip_column = None
        self.reset_room()

    def set_columns(self, columns: list[int]):
        if columns == self.columns:
            return
        header = self.horizontalHeader()
        self._setting_columns = True
        try:
            for col in range(self.columnCount()):
                self.setColumnHidden(col, col not in columns)
            for visual, col in enumerate(columns):
                header.moveSection(header.visualIndex(col), visual)
            self.columns = columns.copy()
        finally:
            self._setting_columns = False
        if self.members:
            self.display(self.members, self.period, playback=self.playback)

    def _columns_moved(self):
        if not self._setting_columns:
            self.columns.sort(key=self.horizontalHeader().visualIndex)
            self.columns_changed.emit(self.columns.copy())

    def preferred_width(self):
        header = self.horizontalHeader()
        width = header.contentsMargins().left() + header.contentsMargins().right()
        for col in self.columns:
            if header.sectionResizeMode(col) == QHeaderView.ResizeMode.Stretch:
                width += 84
            else:
                width += self.columnWidth(col)
        return width + self.verticalScrollBar().sizeHint().width() + 2 * self.frameWidth()

    def reset_room(self):
        self.entries = []
        self.members = []
        self.keys = []
        self.pinned = set()
        self.collapsed = set()
        self._samples = {}
        self.row_ages = {}
        self.playback = False
        self.setRowCount(0)

    def _toggle(self, row, col):
        if row >= len(self.keys):
            return
        member, pilot = self.keys[row]
        if col == 0 or (col == 1 and not pilot):
            self.collapsed.symmetric_difference_update([member])
        elif col == 1 and pilot:
            self.pinned.symmetric_difference_update([(member, pilot)])
        else:
            return
        self.display(self.members, self.period, playback=self.playback)

    def display(self, members, period, *, playback=False):
        self.playback = playback
        self.members, self.period = members, period
        self.entries = []
        self.keys = []
        current, rows = [], []
        tick = 0 if playback else monotonic()
        now = 0 if playback else int(time.time())  # Diagnostic text only.
        samples = {}
        self.row_ages = {}
        count = 0
        has_real = any(not r.get("sample") for m in members for r in m["rows"])
        # Older hosts can forward duplicates. A healthy connection can still
        # be repeating an old sample. Decide on row freshness *before* deduping.
        sources = {}
        for m in members:
            for r in m["rows"]:
                pilot = r["pilot"]
                if playback:
                    age = r["age"]
                else:
                    sample = (m["id"], pilot, r["at"])
                    changed = samples[sample] = self._samples.get(sample, tick)
                    age = max(m["age"], tick - changed)
                self.row_ages[m["id"], pilot] = age
                if m["route"] == "离线" or age >= SNAPSHOT_TTL or (has_real and r.get("sample")):
                    continue
                rank = (source_rank(r, age), age)
                name = pilot.casefold()
                if name not in sources or rank < sources[name][0]:
                    sources[name] = (rank, m["id"])
        for member in members:
            key, name = member["id"], member["name"]
            old = _member_status(member)
            group = []
            group_age = member["age"]
            for row in member["rows"]:
                count += 1
                pilot = row["pilot"]
                age = self.row_ages[key, pilot]
                status = "离线" if old == "离线" else _late(age)
                excluded = status == "离线"
                if has_real and row.get("sample"):
                    status, excluded = "模拟 · 不计入", True
                elif not excluded and sources[pilot.casefold()][1] != key:
                    status, excluded = "重复 · 不计入", True
                if not excluded and not row["reason"]:
                    current.append(row)
                    group.append(row)
                    group_age = max(group_age, age)
                if key not in self.collapsed:
                    pinned = (key, pilot) in self.pinned
                    tip = f"录制时距上次更新 {age:.1f} 秒" if playback else _time_tip(age, now - row["at"])
                    rows.append((pinned, key, name, pilot, row_view(row, period), status, age, tip))
            if key in self.collapsed and member["rows"]:
                status = old or _late(group_age) or "小计"
                rows.append((False, key, name, "", total_view(group, period), status, group_age, ""))
        self._samples = samples
        self.setRowCount(len(rows) + int(count > 0))
        rows.sort(key=lambda r: not r[0])
        for i, (pin, key, name, pilot, value, status, age, tip) in enumerate(rows):
            self.keys.append((key, pilot))
            self._render(i, name, ("★ " if pin else "") + pilot, value, status, age, tip)
        if count:
            self._render(len(rows), "合计", f"{len(current)} / {count} 有效", total_view(current, period), "")
        return len(current), count

    def _render(self, i, name, pilot, metrics, status, age=0, time_tip=""):
        total = i == len(self.keys)
        delayed = status == "延迟"
        live = metrics.enabled and status in ("", "小计", "延迟")
        alarm = bool(live and metrics.alert and not status)
        status_text = f"延迟 · {int(age)} 秒前" if delayed else status or ("" if total else metrics.status)
        subtotal = not pilot
        strip_name = "合计" if total else pilot or f"{name} · 小计"
        if subtotal:
            pilot = f"小计 · {name}" if self.isColumnHidden(0) else "双击展开"
        elif total and self.isColumnHidden(0):
            pilot = "合计  " + pilot
        pilot_color = WHITE
        if self.isColumnHidden(2) and not total and (delayed or not live):
            if status_text and status_text != "小计":
                pilot = f"{status_text.split(' · ')[0]} · {pilot}"
            pilot_color = AMBER
        cells = [
            (name, MUTED),
            (pilot, pilot_color),
            (status_text, RED if alarm else AMBER if delayed or not live else MUTED),
        ]
        if live:
            cells.extend(
                (
                    (rate(metrics.dps), BLUE),
                    (rate(metrics.incoming), RED),
                    ("" if metrics.damage_types else "—", DIM),
                    (_cycle(metrics.rep_out), AQUA),
                    (metrics.efficiency, AQUA),
                    (_cycle(metrics.rep_in), WHITE),
                    (_cycle(metrics.neut_out), LILAC),
                    (_cycle(metrics.neut_in), AMBER),
                    (rate(metrics.net), sign_color(metrics.net)),
                )
            )
        else:
            cells.extend([("—", DIM)] * (len(self.COLUMNS) - len(cells)))
        if self.strip_column is not None and not (total and self.strip_column == 2):
            value, color = cells[self.strip_column]
            types = metrics.damage_types if live and self.strip_column == 5 else None
            tip = [pilot if total else name, status_text, time_tip]
            if types is not None:
                tip.append(type_tip(types, self.period))
            if not live and not total and self.strip_column != 2:
                value, color = status_text.split(" · ")[0] or "—", AMBER
            self.entries.append(
                StripEntry(
                    strip_name, value, color, "\n".join(filter(None, tip)), types, total, delayed or alarm
                )
            )
        for j, (text, color) in enumerate(cells):
            item = self.item(i, j)
            if item is None:
                item = QTableWidgetItem()
                item.setTextAlignment(LEFT if j < 3 else CENTER)
                self.setItem(i, j, item)
            item.setText(text)
            item.setFont(font(13, total or j == 1))
            item.setForeground(QColor(AQUA if total and j < 2 else color))
            item.setBackground(QColor("#183439" if total else "#371f27" if alarm else "transparent"))
            tip = text
            if j == 2 and time_tip:
                tip += "\n" + time_tip
            if j == 5:
                item.setData(Qt.ItemDataRole.UserRole, metrics.damage_types if live else None)
                if live:
                    tip = type_tip(metrics.damage_types, self.period)
            if not total and j == 0:
                tip += "\n双击展开或折叠该玩家。"
            if not total and j == 1:
                if self.isColumnHidden(0) and not subtotal:
                    tip += f"\n玩家  {name}"
                if self.isColumnHidden(2):
                    tip += f"\n{status_text}"
                    if time_tip:
                        tip += "\n" + time_tip
                tip += "\n双击展开该玩家。" if subtotal else "\n双击固定或取消固定。"
            item.setToolTip(tip)


def _card():
    card = QFrame()
    card.setObjectName("card")
    box = QVBoxLayout(card)
    box.setContentsMargins(12, 9, 12, 9)
    box.setSpacing(6)
    top = QHBoxLayout()
    box.addLayout(top)
    scroll = QScrollArea()
    scroll.setWidgetResizable(True)
    scroll.setMinimumHeight(64)
    box.addWidget(scroll, 1)
    return card, top, scroll


def _grid(scroll):
    body = QWidget()
    grid = QGridLayout(body)
    grid.setContentsMargins(1, 2, 6, 2)
    grid.setHorizontalSpacing(8)
    grid.setVerticalSpacing(4)
    grid.setAlignment(Qt.AlignmentFlag.AlignTop)
    scroll.setWidget(body)
    body.setAutoFillBackground(False)
    return grid


class RoomDialog(QDialog):
    sharing_changed = Signal(str)

    def __init__(self, parent):
        super().__init__(parent)
        self.main = parent
        self.client = None
        self.recorder = None
        self.last_path = None
        self.record_error = ""
        self.state = {}
        self.selected = set()
        self.checks = {}
        self.log_checks = {}
        self.source = RoomLineSource()
        self.log_pilots = set()
        self.routes = {}
        self.roster_key = None
        self.notice_until = 0
        self.full_height = 605
        self.setWindowTitle("舰队联机  ·  FleetScope")
        self.setWindowFlag(Qt.WindowType.WindowMinMaxButtonsHint)
        root = QVBoxLayout(self)
        root.setContentsMargins(14, 12, 14, 12)
        self.lobby = QWidget()
        self.room = QWidget()
        root.addWidget(self.lobby)
        root.addWidget(self.room)
        self._lobby()
        self._dashboard()
        self.room.hide()
        self.resize(600, 420)
        self.timer = QTimer(self)
        self.timer.setInterval(500)
        self.timer.timeout.connect(self.refresh)

    def _lobby(self):
        layout = QVBoxLayout(self.lobby)
        layout.setSpacing(12)
        heading = QHBoxLayout()
        mark = label()
        mark.setPixmap(pixmap("brand", AQUA, 34))
        heading.addWidget(mark)
        heading.addWidget(label("舰队联机", WHITE, 20, True))
        heading.addStretch()
        heading.addWidget(label("P2P   /   公网穿透测试", AQUA, 13, True))
        layout.addLayout(heading)
        layout.addWidget(line())
        form = QGridLayout()
        form.setColumnStretch(2, 1)
        form.setHorizontalSpacing(14)
        form.setVerticalSpacing(12)
        self.name = QLineEdit()
        self.name.setAccessibleName("房间昵称")
        self.name.setMaxLength(20)
        self.name.setPlaceholderText("仅在本次房间显示，最多 20 个字")
        self.lan = QCheckBox("仅局域网")
        self.lan.setToolTip("只影响创建房间。加入时自动识别邀请类型。")
        self.host = button(" 创建房间", "plus", kind="primary")
        self.host.clicked.connect(lambda: self.start(True))
        self.invitation = QLineEdit()
        self.invitation.setAccessibleName("队友邀请")
        self.invitation.setMaxLength(512)
        self.invitation.setPlaceholderText("粘贴房主发来的一次性邀请  FS2-…")
        self.join = button(" 加入房间", "pilots", kind="accent")
        self.join.clicked.connect(lambda: self.start(False))
        self.invitation.returnPressed.connect(self.join.click)
        form.addWidget(label("昵称", MUTED), 0, 0)
        form.addWidget(self.name, 0, 1, 1, 3)
        form.addWidget(label("开房", MUTED), 1, 0)
        form.addWidget(self.lan, 1, 1)
        mode = label("默认自动穿透", MUTED, 12)
        self.lan.toggled.connect(lambda lan: mode.setText("不使用公共中继" if lan else "默认自动穿透"))
        form.addWidget(mode, 1, 2)
        form.addWidget(self.host, 1, 3)
        form.addWidget(label("加入", MUTED), 2, 0)
        form.addWidget(self.invitation, 2, 1, 1, 2)
        form.addWidget(self.join, 2, 3)
        layout.addLayout(form)
        self.auto_record = QCheckBox("本次入房后录制共享统计和已授权战斗原文（请先征得队友同意）")
        layout.addWidget(self.auto_record)
        files = QHBoxLayout()
        self.open_file = button(" 房间回放", "folder", "打开本机保存的 .fsroom 房间日志，无需联机")
        self.open_file.clicked.connect(lambda: self.main.open_recording(parent=self))
        self.last_file = button(" 回放上次录制", "play", kind="accent")
        self.last_file.clicked.connect(lambda: self.main.open_recording(self.last_path, parent=self))
        self.last_file.hide()
        files.addWidget(self.open_file)
        files.addWidget(self.last_file)
        files.addStretch()
        layout.addLayout(files)
        self.feedback = label("", AMBER)
        self.feedback.setWordWrap(True)
        layout.addWidget(self.feedback)
        layout.addStretch()
        layout.addWidget(line())
        privacy = label(
            "入房默认只看。原文按角色单独勾选，含目标和装备。成员可保存，撤回不删除已有录制。", WHITE
        )
        privacy.setWordWrap(True)
        layout.addWidget(privacy)
        note = label(
            "创建或加入公网房间将连接 iroh 公共测试中继并尝试直连。对端可能看到你的 IP，中继可见连接时间、"
            "IP 和流量大小。局域网邀请仅在同一网络使用。关闭此窗口会离房，房主离开即解散。",
            MUTED,
            12,
        )
        note.setWordWrap(True)
        layout.addWidget(note)

    def _dashboard(self):
        layout = QVBoxLayout(self.room)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(9)
        self.header = QWidget()
        head = QHBoxLayout(self.header)
        head.setContentsMargins(0, 0, 0, 0)
        self.role = label("", WHITE, 17, True)
        self.status = label("", AQUA, 13, True)
        self.status.setWordWrap(True)
        self.status.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Preferred)
        self.pin = button(" 置顶", "pin", check=True)
        self.pin.toggled.connect(self._on_top)
        self.compact = button(" 紧凑", "compact", check=True)
        self.compact.toggled.connect(self._compact)
        self.choose_columns = button("监视列", tip="选择联机监视列，按住表头左右拖动排序")
        self.collapse = button("收起", tip="收起为单指标横条，默认显示承伤 DPS。保持联机和当前共享。")
        self.leave = button("离开房间", kind="danger")
        self.leave.clicked.connect(self.shutdown)
        head.addWidget(self.role)
        head.addWidget(self.status, 1)
        for control in (self.choose_columns, self.pin, self.compact, self.collapse, self.leave):
            head.addWidget(control)
        layout.addWidget(self.header)
        self.setup = QWidget()
        self.setup.setFixedHeight(190)
        columns = QHBoxLayout(self.setup)
        columns.setContentsMargins(0, 0, 0, 0)
        share, top, self.pilots = _card()
        columns.addWidget(share, 1)
        self.sample = button("发送模拟数据", check=True)
        self.sample.toggled.connect(self._sample)
        self.sample.setToolTip("发送虚构角色和战斗数值，同时取消真实角色共享。有真实角色时模拟行不计入合计。")
        top.addWidget(label("我的角色", WHITE, 14, True))
        self.log_status = label("", AQUA, 12)
        self.log_status.setToolTip("战斗结束后，请等「待发」和「转发」归零再撤回、停录或离房。")
        top.addWidget(self.log_status)
        top.addStretch()
        top.addWidget(self.sample)
        info = label(
            "勾选角色共享统计。另勾「战斗原文」会向全房间发送此后的战斗和缺电行，含对手、舰船、装备及标识。成员可保存。",
            MUTED,
            12,
        )
        info.setWordWrap(True)
        share.layout().addWidget(info)
        users, actions, self.people = _card()
        columns.addWidget(users, 1)
        self.count = label("成员", WHITE, 14, True)
        self.copy = button(" 复制邀请", "copy", "一次邀请仅限一人使用，10 分钟内有效", kind="accent")
        self.copy.clicked.connect(self._copy)
        self.renew = button("新邀请", tip="生成新的邀请，之前的邀请失效")
        self.renew.clicked.connect(lambda: self.client.command("invite"))
        self.lock = button("锁房", check=True)
        self.lock.clicked.connect(lambda checked: self.client.command("lock", checked))
        actions.addWidget(self.count)
        actions.addStretch()
        for control in (self.copy, self.renew, self.lock):
            actions.addWidget(control)
        layout.addWidget(self.setup)
        self.controls = QWidget()
        bar = QHBoxLayout(self.controls)
        bar.setContentsMargins(0, 0, 0, 0)
        self.sharing = label("", AQUA, 13, True)
        self.stop = button("停止共享", tip="立即撤回本机所有角色，继续观看其他成员的共享数据")
        self.stop.clicked.connect(self.stop_sharing)
        bar.addWidget(self.sharing)
        bar.addWidget(self.stop)
        self.record = button("录制房间", check=True)
        self.record.clicked.connect(self._toggle_record)
        self.record.setStyleSheet(
            "QPushButton:checked {background:#371f27;color:#ff9691;border-color:#773842;}"
        )
        bar.addWidget(self.record)
        self.log_count = label("", AQUA, 12)
        self.log_count.hide()
        bar.addWidget(self.log_count)
        self.notice = label("", AMBER, 12)
        self.notice.setWordWrap(True)
        self.notice.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Preferred)
        bar.addWidget(self.notice, 1)
        self.periods = QButtonGroup(self)
        self.periods.idClicked.connect(self._display)
        for width in WINDOWS:
            b = button(f"{width}s", kind="window", check=True)
            self.periods.addButton(b, width)
            b.setChecked(width == self.main.cfg.window)
            bar.addWidget(b)
        layout.addWidget(self.controls)
        self.table = RoomTable()
        labels = [s.replace("\n", " ") for s in self.table.COLUMNS]
        labels[5] = "承伤构成"
        self.columns = ColumnMenu(
            self.table, self.choose_columns, self.main.cfg.room_layout, ROOM_FIELDS, labels
        )
        self.columns.changed.connect(self._columns_changed)
        self.fold = FoldBar(self.columns, self.periods, self.pin)
        self.collapse.clicked.connect(self.fold.fold)
        self.fold.mode_changed.connect(self._fold_changed)
        self.fold.metric_changed.connect(self._metric_changed)
        self.quick_stop = button("停止共享", tip=self.stop.toolTip(), kind="danger")
        self.quick_stop.clicked.connect(self.stop_sharing)
        self.fold.row.addWidget(self.quick_stop)
        self.quick_record = button("●", tip="正在录制房间，点击停止并保存", kind="danger")
        self.quick_record.clicked.connect(self.record.click)
        self.fold.row.addWidget(self.quick_record)
        self._record_status()
        layout.addWidget(self.fold)
        self.empty = label("尚无共享角色", MUTED, 14)
        self.empty.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Preferred)
        self.empty.setAlignment(CENTER)
        layout.addWidget(self.empty, 1)
        layout.addWidget(self.table, 1)
        self.hint = label(
            "拖动表头排序，右键选列。双击玩家折叠，双击角色固定。3 秒未更新标黄，10 秒后移出合计。",
            MUTED,
            12,
        )
        layout.addWidget(self.hint)

    def start(self, hosting):
        if self.client is not None:
            return
        if self.main.replay is not None or self.main.review_only or self.main.reviewing:
            self.feedback.setText("请先回到实时监听。演示和复盘期间无法联机。")
            return
        invite = self.invitation.text().strip()
        if not hosting and not invite:
            self.feedback.setText("请先粘贴房主发来的一次性邀请。")
            self.invitation.setFocus()
            return
        name = self.name.text().strip()
        try:
            client = RoomClient(name, lan=self.lan.isChecked()) if hosting else RoomClient(name, invite)
            client.start()
        except (ValueError, OSError, ImportError, RuntimeError) as exc:
            self.feedback.setText(
                str(exc) if isinstance(exc, ValueError) else "连接组件启动失败，请检查安装。"
            )
            return
        self.client = client
        self.record_error = ""
        self.hosting = hosting
        lan = self.lan.isChecked() if hosting else invite.startswith("FS2-L.")
        self.role.setText(("局域网" if lan else "公网") + ("  /  房主" if hosting else "  /  队员"))
        self.leave.setText("解散房间" if hosting else "离开房间")
        for control in (self.copy, self.renew, self.lock):
            control.setVisible(hosting)
        self.invitation.clear()
        self.feedback.clear()
        self.lobby.hide()
        self.room.show()
        screen = self.screen().availableGeometry()
        self.resize(min(1190, screen.width() - 30), min(605, screen.height() - 55))
        self.move(screen.center() - self.rect().center())
        self.sharing_changed.emit("联机中")
        self.timer.start()
        self.refresh()

    def _record_status(self):
        recording = self.recorder is not None
        self.record.setChecked(recording)
        self.quick_record.setVisible(recording)
        self.log_count.setVisible(recording)
        if recording:
            recorder = self.recorder
            seconds = recorder.elapsed_ms // 1000
            count = f"原文 {recorder.log_count:,} 行"
            if recorder.log_full:
                count += " · 已达上限"
            elif recorder.log_gaps:
                count += " · 有缺口"
            self.log_count.setText(count)
            self.log_count.setToolTip(
                "只保存队友主动授权、录制期间收到的战斗和缺电原文。停录前请等队友的待发数归零。"
            )
            self.record.setText(f"● 停止录制  {seconds // 60:02d}:{seconds % 60:02d}")
            self.record.setToolTip(f"点击停止并保存。离房时自动保存。\n{self.recorder.path}")
        else:
            self.record.setText("录制房间")
            self.record.setToolTip("请先征得队友同意。在本机保存共享统计及已授权的战斗原文，用于全队复盘。")

    def _toggle_record(self, checked=False, *, on_join=False):
        if self.recorder:
            self._finish_recording()
        elif self.client and self.state.get("ready"):
            self.record_error = ""
            if not on_join:
                self._drain_logs()  # Never include lines received before the local recording began.
            try:
                self.recorder = RoomRecorder(self.main.recording_dir)
            except OSError:
                self._record_failed()
                return
            self._note("正在本机录制房间，离房后可回放。")
            self._capture()
        self._record_status()

    def _capture(self):
        try:
            self.recorder.append(self.table.members, self.table.row_ages)
            self._drain_logs(self.recorder)
        except (OSError, ValueError):
            self._record_failed()
        else:
            self._record_status()

    def _record_failed(self):
        self._finish_recording(failed=True)
        self.main.notify(self.record_error)

    def _finish_recording(self, failed=False, *, incomplete=False):
        recorder, self.recorder = self.recorder, None
        if recorder:
            if not failed:
                try:
                    self._drain_logs(recorder, incomplete=incomplete)
                except (ValueError, OSError):
                    failed = True
            try:
                recorder.close(complete=not failed)
            except OSError:
                failed = True
            if not failed:
                self.last_path = recorder.path
                self.last_file.setToolTip(str(self.last_path))
                self.last_file.show()
                self._note("已保存房间日志。离房后点「回放上次录制」。")
        if failed:
            self.record_error = "录制已停止，请检查保存目录、磁盘空间或录制时长。"
            self._note(self.record_error)
        self._record_status()

    def _drain_logs(self, recorder=None, *, incomplete=False):
        if self.client:
            entries, gaps = self.client.drain_logs()
            if recorder:
                recorder.append_logs(entries, gaps + int(incomplete))

    def _set_logs(self, pilots):
        requested = self.selected.intersection(pilots)
        if not self.state.get("log_supported") or not self.state.get("ready"):
            requested.clear()
        self.source.select(self.main.fleet.sessions, requested)
        active = set(self.source.selected)
        if self.client and active != self.log_pilots:
            self.client.set_log_pilots(active)
        self.log_pilots = active
        if requested - active:
            self._note("无法开启原文共享。请确认日志仍在写入，重新勾选。")
        self._sync_log_checks()

    def _sync_log_checks(self):
        supported = self.state.get("log_supported", False)
        for name, check in self.log_checks.items():
            check.blockSignals(True)
            check.setChecked(name in self.log_pilots)
            check.blockSignals(False)
            check.setEnabled(supported and name in self.selected)
        pending = self.state.get("log_pending", 0)
        relaying = self.state.get("log_down_pending", 0)
        if not supported:
            text = "房主未支持原文" if self.state.get("ready") else ""
        elif self.log_pilots:
            text = f"原文共享 {len(self.log_pilots)}"
        else:
            text = "原文关闭"
        if pending:
            text += f" · 待发 {pending}"
        if relaying:
            text += f" · 转发 {relaying}"
        self.log_status.setText(text)
        self.quick_stop.setText(
            "结束模拟" if self.sample.isChecked() else "停止共享含原文" if self.log_pilots else "停止共享"
        )

    def _select_log(self, name, checked):
        self._set_logs(self.log_pilots | {name} if checked else self.log_pilots - {name})
        if checked and name in self.log_pilots:
            self._note("已共享此后新增的战斗原文。其他成员可录制，撤回不删除已有记录。")

    def collect_logs(self, batch):
        if not self.log_pilots:
            batch.shared_lines.clear()
            return
        lines, gaps = self.source.collect(batch, self.main.fleet.sessions)
        if self.source.selected != self.log_pilots:
            self._set_logs(self.source.selected)
            self._note("日志已切换或中断，相关角色的原文共享已关闭。")
        if gaps:
            self.client.mark_log_gap()
        if lines and self.log_pilots:
            self.client.send_logs(lines)

    def _on_top(self, checked):
        self.setWindowFlag(Qt.WindowType.WindowStaysOnTopHint, checked)
        self.show()

    def _compact(self, checked):
        self.setup.setVisible(not checked)
        self.hint.setVisible(not checked)
        if self.client and not self.isMaximized():
            if checked:
                self.full_height = self.height()
                self.resize(self.width(), max(270, self.height() - 222))
            else:
                self.resize(self.width(), self.full_height)

    def _metric_changed(self):
        self.main.defer_save()
        self._display()

    def _columns_changed(self, visibility):
        self.main.defer_save()
        if self.fold.vertical and visibility:
            self._fit_fold()

    def _fit_fold(self):
        height = self.table.horizontalHeader().height() + self.table.verticalHeader().length()
        self.fold.fit(self.table.preferred_width(), max(134, height + 4))

    def _fold_changed(self):
        folded = self.fold.folded
        self.header.setVisible(not folded)
        self.controls.setVisible(not folded)
        self.setup.setVisible(not folded and not self.compact.isChecked())
        self.hint.setVisible(not folded and not self.compact.isChecked())
        self.layout().setContentsMargins(*((6, 4, 6, 4) if folded else (14, 12, 14, 12)))
        self.room.layout().setSpacing(4 if folded else 9)
        self._display()
        if folded:
            self._fit_fold()

    def _copy(self):
        state = self.client.state()
        if not state["invite"] or state["locked"]:
            self._note("邀请不可用，请解锁并生成新邀请。")
            return
        QApplication.clipboard().setText(state["invite"])
        self._note("已复制一次性邀请。10 分钟内有效，请私发给一名队友。")

    def _note(self, text):
        self.notice.setText(text)
        self.notice_until = time.monotonic() + 4

    def _local_pilots(self):
        names = tuple(self.main.fleet.sessions)
        if tuple(self.checks) == names and self.pilots.widget() and self.pilots.widget().layout().count():
            return
        self.selected.intersection_update(names)
        self.checks.clear()
        self.log_checks.clear()
        grid = _grid(self.pilots)
        grid.setColumnStretch(0, 1)
        if not names:
            grid.addWidget(label("尚未发现本机角色。可先发送模拟数据，测试连接。", MUTED, 12))
        for i, name in enumerate(names):
            check = QCheckBox(name.replace("&", "&&"))
            check.setChecked(name in self.selected)
            check.toggled.connect(partial(self._select, name))
            self.checks[name] = check
            grid.addWidget(check, i, 0)
            logs = QCheckBox("战斗原文")
            logs.setAccessibleName(f"共享 {name} 的战斗原文")
            logs.setToolTip(
                "先勾选角色。向当前和之后加入的成员共享此后新增的原始战斗行，含目标、装备和标识。"
            )
            logs.toggled.connect(partial(self._select_log, name))
            self.log_checks[name] = logs
            grid.addWidget(logs, i, 1)

    def _select(self, name, checked):
        if checked:
            if len(self.selected) >= MAX_PILOTS:
                self.checks[name].setChecked(False)
                self._note(f"每人最多共享 {MAX_PILOTS} 个角色。")
                return
            self.selected.add(name)
        else:
            self.selected.discard(name)
        self._publish()

    def _clear_checks(self):
        self.selected.clear()
        self._set_logs(set())
        for check in self.checks.values():
            check.blockSignals(True)
            check.setChecked(False)
            check.blockSignals(False)

    def _sample(self):
        self._clear_checks()
        self._publish()

    def stop_sharing(self):
        self._clear_checks()
        self.sample.blockSignals(True)
        self.sample.setChecked(False)
        self.sample.blockSignals(False)
        self._publish()

    def _publish(self):
        if self.client is None:
            return
        ready = self.state["ready"] and self.main.replay is None and not self.main.reviewing
        sample = self.sample.isChecked()
        if self.log_pilots and (
            not ready or not self.state.get("log_supported") or not self.log_pilots <= self.selected
        ):
            self._set_logs(self.log_pilots if ready else set())
        self._sync_log_checks()
        self.pilots.setEnabled(ready and not sample)
        self.sample.setEnabled(ready)
        self.sample.setText("结束模拟" if sample else "发送模拟数据")
        self.stop.setEnabled(bool(sample or self.selected))
        self.quick_stop.setVisible(self.stop.isEnabled())
        now = int(time.time())
        rows = []
        if ready:
            try:
                if sample:
                    rows = sample_rows(self.state["me"], now)
                elif self.selected:
                    rows = build_rows(self.main.fleet, self.selected, now, self.main.cutoffs)
            except ValueError:
                self._clear_checks()
                self._note("角色数据校验失败，已停止共享。请检查日志或减少共享角色。")
        self.client.publish(rows)
        if sample and rows:
            text, tag = "模拟数据 · 测试中", "测试中"
        elif rows:
            text, tag = f"已选 {len(rows)} 个角色" + (" · 含原文" if self.log_pilots else ""), "共享中"
        else:
            text, tag = ("只看" if ready else "未共享"), "联机中"
        if self.sharing.text() != text:
            self.sharing.setText(text)
            self.sharing_changed.emit(tag)

    def _roster(self):
        pending, members, me = self.state["pending"], self.state["members"], self.state["me"]
        key = (pending, [(m["id"], m["name"]) for m in members], me)
        if key != self.roster_key:
            self.roster_key = key
            self.routes.clear()
            grid = _grid(self.people)
            grid.setColumnStretch(0, 1)
            for i, user in enumerate(pending + members):
                uid = user["id"]
                request = i < len(pending)
                prefix = "申请" if request else "房主" if i == len(pending) else "队员"
                identity = f"{prefix}   {user['name']}" + ("（我）" if uid == me else "")
                who = label(identity, AMBER if request else AQUA if uid == me else WHITE)
                who.setToolTip(f"{identity} · {uid[:8]}")
                grid.addWidget(who, i, 0)
                if request:
                    grid.addWidget(label(uid[:8], MUTED, 12), i, 1)
                else:
                    self.routes[uid] = label("", MUTED, 12)
                    grid.addWidget(self.routes[uid], i, 1)
                if self.hosting and uid != me:
                    if request:
                        accept = button("允许", kind="accent")
                        accept.clicked.connect(partial(self._command, "approve", uid))
                        grid.addWidget(accept, i, 2)
                    reject = button("拒绝" if request else "移除", kind="flat")
                    reject.clicked.connect(partial(self._command, "deny" if request else "kick", uid))
                    grid.addWidget(reject, i, 3)
        for member in members:
            route = member["route"]
            late = _member_status(member)
            path = route
            if late and route != "离线":
                path += f" · {late} {int(member['age'])}s"
            info = self.routes[member["id"]]
            logs = [r["pilot"] for r in member["rows"] if r["pilot"] in self.state.get("log_pilots", ())]
            info.setText(
                f"{path}    ·   {len(member['rows'])} 角色" + (f" · 原文 {len(logs)}" if logs else "")
            )
            info.setToolTip(f"距上次收到更新 {member['age']:.1f} 秒。直连和中继显示的是往返耗时。")
            if logs:
                info.setToolTip(info.toolTip() + "\n正在共享战斗原文  " + "、".join(logs))
            info.setStyleSheet(f"color:{AMBER if late or '中继' in path else MUTED};")
        self.count.setText(f"{len(members)} 人" + (f" · {len(pending)} 待审" if pending else " · 成员"))

    def _command(self, action, uid):
        self.client.command(action, uid)

    def _display(self):
        members = self.state.get("members", []) if self.state.get("ready") else []
        self.table.strip_column = self.fold.column if self.fold.horizontal else None
        _, total = self.table.display(members, self.periods.checkedId())
        self.table.setVisible(bool(total) and not self.fold.horizontal)
        self.empty.setVisible(not total and not self.fold.horizontal)
        if not total:
            if not self.state.get("ready"):
                text = self.state.get("status", "正在准备联机…")
            elif self.hosting and len(members) == 1:
                text = "复制邀请发给队友，批准申请后可互看。也可先发送模拟数据。"
            else:
                text = "尚无共享角色。勾选本机角色，或点击「发送模拟数据」测试联机。"
            if self.fold.folded and self.state.get("ready"):
                text = "尚无共享角色，展开可管理共享"
            self.empty.setText(text)
        if self.fold.folded:
            self.fold.period.setText(f"{self.periods.checkedId()}s")
            pending = len(self.state.get("pending", []))
            self.fold.expand.setText(str(pending) if pending else "")
            self.fold.expand.setFixedWidth(48 if pending else 34)
            self.fold.expand.setToolTip(
                f"{pending} 人待批准，展开查看" if pending else self.notice.text() or "展开联机窗口"
            )
            if self.fold.horizontal:
                self.fold.strip.display(self.table.entries, self.empty.text())

    def refresh(self):
        if self.client is None:
            return
        if self.main.replay is not None or self.main.reviewing or self.main.stopped:
            self.shutdown()
            return
        self.state = state = self.client.state()
        if not state["active"]:
            message = state["status"]
            self.shutdown()
            self.feedback.setText("  ".join(filter(None, (message, self.record_error))))
            return
        self.status.setText(state["status"])
        self.status.setToolTip(state["status"])
        self.copy.setEnabled(bool(state["invite"]) and not state["locked"] and state["ready"])
        self.renew.setEnabled(state["ready"] and not state["locked"])
        self.lock.setEnabled(state["ready"])
        self.lock.setChecked(state["locked"])
        self.lock.setText("解锁" if state["locked"] else "锁房")
        self._local_pilots()
        self._roster()
        self._publish()
        if time.monotonic() >= self.notice_until:
            if (self.compact.isChecked() or self.fold.folded) and state["pending"]:
                self.notice.setText(f"{len(state['pending'])} 人等待批准，请展开房间。")
            elif self.record_error:
                self.notice.setText(self.record_error)
            elif state["conflict"]:
                self.notice.setText(state["conflict"])
            elif self.hosting and not state["invite"] and not state["locked"] and state["ready"]:
                self.notice.setText("邀请已使用或过期。可生成新邀请。")
            else:
                self.notice.clear()
        self._display()
        self.record.setEnabled(state["ready"] or self.recorder is not None)
        if self.recorder:
            self._capture()
        elif state["ready"] and self.auto_record.isChecked():
            self.auto_record.setChecked(False)
            self._toggle_record(on_join=True)
        else:
            self._drain_logs()

    def shutdown(self):
        self.auto_record.setChecked(False)
        if self.client is None:
            return
        self.timer.stop()
        client = self.client
        # Stop collecting new lines first. Let the transport finish already
        # authorised batches before draining the last entries into the file.
        self.source.select(self.main.fleet.sessions, set())
        client.stop()
        incomplete = False
        if self.recorder and self.state.get("log_supported"):
            # Even the first shared line can arrive before the next roster refresh.
            incomplete = not client.wait_stopped(timeout=1.0)
        self.log_pilots.clear()
        self._finish_recording(incomplete=incomplete)
        self.feedback.setText(self.record_error)
        self.fold.unfold()
        self.client = None
        self.state = {}
        self.table.reset_room()
        self.checks.clear()
        self.log_checks.clear()
        self.routes.clear()
        self.selected.clear()
        self.roster_key = None
        self.notice_until = 0
        self.notice.clear()
        self.sharing.clear()
        self.status.clear()
        self.sample.setChecked(False)
        self.compact.setChecked(False)
        _grid(self.people)
        _grid(self.pilots)
        self.room.hide()
        self.lobby.show()
        self.resize(600, 420)
        self.sharing_changed.emit("")

    def done(self, result):
        self.shutdown()
        super().done(result)

    def closeEvent(self, event):
        self.shutdown()
        super().closeEvent(event)
