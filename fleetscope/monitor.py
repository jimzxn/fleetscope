"""Column chooser and folded controls shared by the local and room monitors."""

from __future__ import annotations

from functools import partial

from PySide6.QtCore import QPoint, Signal
from PySide6.QtWidgets import QCheckBox, QHBoxLayout, QMenu, QWidget, QWidgetAction

from .profiles import WINDOWS, MonitorLayout
from .strip import MetricStrip
from .style import button


class ColumnMenu(QMenu):
    changed = Signal(bool)

    def __init__(self, table, control, layout: MonitorLayout, keys, labels):
        super().__init__(table)
        self.table = table
        self.prefs = layout
        self.keys = keys
        self.labels = dict(zip(keys, labels, strict=True))
        self.metrics = [k for k in keys if k not in ("pilot", "player", "status")]
        self.incoming = self.addAction("只看承伤 DPS", self.only_incoming)
        self.reset = self.addAction("恢复全部列和默认顺序", self.restore)
        self.addSeparator()
        self.checks = {}
        for key, title in self.labels.items():
            if key == "pilot":
                continue
            check = QCheckBox(title)
            check.setStyleSheet("QCheckBox {padding: 4px 12px;} QCheckBox:hover {background: #1e3644;}")
            check.toggled.connect(partial(self._toggle, key))
            action = QWidgetAction(self)
            action.setDefaultWidget(check)
            self.addAction(action)
            self.checks[key] = check
        self.addSeparator()
        self.addAction("按住表头左右拖动排序").setEnabled(False)
        self._apply()
        self.attach(control)
        table.columns_requested.connect(self.popup)
        table.columns_changed.connect(self._reorder)

    def attach(self, control):
        control.clicked.connect(lambda: self.popup(control.mapToGlobal(QPoint(0, control.height() + 3))))

    def _apply(self):
        visible = [k for k in self.prefs.order if k not in self.prefs.hidden]
        metrics = [k for k in visible if k in self.metrics]
        for key, check in self.checks.items():
            check.blockSignals(True)
            check.setChecked(key in visible)
            check.blockSignals(False)
            check.setEnabled(metrics != [key])
            check.setToolTip("至少保留一项指标，请先勾选另一项" if not check.isEnabled() else "")
        self.table.set_columns([self.keys.index(k) for k in visible])
        self.changed.emit(True)

    def _toggle(self, key, checked):
        if checked:
            self.prefs.hidden.remove(key)
        else:
            self.prefs.hidden.append(key)
            if key == self.prefs.metric:
                available = [k for k in self.prefs.order if k in self.metrics and k not in self.prefs.hidden]
                self.prefs.metric = "incoming" if "incoming" in available else available[0]
        self._apply()

    def _reorder(self, columns):
        # Keep a hidden field's slot so checking it again restores its position.
        keys = iter(self.keys[i] for i in columns)
        self.prefs.order = [k if k in self.prefs.hidden else next(keys) for k in self.prefs.order]
        self.changed.emit(False)

    def only_incoming(self):
        self.prefs.hidden = [k for k in self.keys if k not in ("pilot", "incoming")]
        self.prefs.metric = "incoming"
        self._apply()

    def restore(self):
        self.prefs.order = list(self.keys)
        self.prefs.hidden.clear()
        self._apply()


class FoldBar(QWidget):
    """One horizontal metric, or the existing table with just its essential controls."""

    mode_changed = Signal()
    metric_changed = Signal()

    def __init__(self, menu: ColumnMenu, periods, pin):
        super().__init__()
        self.menu = menu
        self.before = None
        self.setObjectName("fold")
        self.setStyleSheet(
            "QWidget#fold QPushButton {padding:3px 6px; min-height:20px;}"
            "QWidget#fold QPushButton::menu-indicator {image:none;}"
        )
        self.row = QHBoxLayout(self)
        self.row.setContentsMargins(0, 0, 0, 0)
        self.row.setSpacing(4)
        self.expand = button("", "expand", "展开窗口", kind="accent")
        self.expand.clicked.connect(self.unfold)
        self.columns = button("监视列", tip="选择竖表中显示的列")
        menu.attach(self.columns)
        self.metric_button = button("指标", tip="切换横条显示的指标", kind="accent")
        self.metrics = QMenu(self.metric_button)
        for key, title in menu.labels.items():
            if key not in ("player", "pilot"):
                action = self.metrics.addAction(title, partial(self.select_metric, key))
                action.setCheckable(True)
                action.setData(key)
        self.metric_button.setMenu(self.metrics)
        self.period = button("10s", tip="切换统计窗口")
        choices = QMenu(self.period)
        for width in WINDOWS:
            choices.addAction(f"{width} 秒", periods.button(width).click)
        self.period.setMenu(choices)
        self.strip = MetricStrip()
        self.pin = button("", "pin", "窗口置顶", check=True)
        self.pin.clicked.connect(pin.click)
        pin.toggled.connect(self.pin.setChecked)
        self.pin.setChecked(pin.isChecked())
        self.direction = button("竖表", tip="在单指标横条和多列竖表之间切换", check=True)
        self.direction.toggled.connect(self._switch)
        for w in (self.expand, self.columns, self.metric_button, self.period):
            self.row.addWidget(w)
        self.row.addWidget(self.strip, 1)
        self.row.addStretch(0)
        self.row.addWidget(self.pin)
        self.row.addWidget(self.direction)
        self.hide()

    @property
    def folded(self):
        return self.before is not None

    @property
    def vertical(self):
        return self.folded and self.direction.isChecked()

    @property
    def horizontal(self):
        return self.folded and not self.direction.isChecked()

    @property
    def column(self):
        return self.menu.keys.index(self.menu.prefs.metric)

    def select_metric(self, key):
        self.menu.prefs.metric = key
        self._update_metric()
        self.metric_changed.emit()

    def _update_metric(self):
        key = self.menu.prefs.metric
        self.metric_button.setText(self.menu.labels[key] + " ▾")
        for action in self.metrics.actions():
            action.setChecked(action.data() == key)

    def fold(self):
        if self.folded:
            return
        window = self.window()
        self.maximized = window.isMaximized()
        if self.maximized:
            window.showNormal()
        self.before = window.geometry()
        self.max_height = window.maximumHeight()
        self.direction.blockSignals(True)
        self.direction.setChecked(False)
        self.direction.blockSignals(False)
        self.show()
        self._switch()

    def _switch(self):
        self.window().setMaximumHeight(self.max_height)
        self.columns.setVisible(self.vertical)
        self.metric_button.setVisible(self.horizontal)
        self.strip.setVisible(self.horizontal)
        self.direction.setText("横条" if self.vertical else "竖表")
        if self.horizontal:
            self._update_metric()
        self.mode_changed.emit()

    def unfold(self):
        if not self.folded:
            return
        old, self.before = self.before, None
        self.hide()
        self.strip.display([], "")
        window = self.window()
        window.setMaximumHeight(self.max_height)
        if window.isMaximized():
            window.showNormal()
        self.mode_changed.emit()
        self.parentWidget().layout().activate()
        window.layout().activate()
        window.setGeometry(old)
        if self.maximized:
            window.showMaximized()

    def fit(self, table_width, table_height):
        """Resize only at a layout change. Live samples must not fight manual sizing."""
        window = self.window()
        if window.isMaximized():
            window.showNormal()
        # Flush the table's previous minimum height before sizing its parent window.
        self.parentWidget().layout().activate()
        window.layout().activate()
        area = window.screen().availableGeometry()
        if self.horizontal:
            width = min(max(850, self.before.width()), area.width() - 20)
            height = self.strip.height() + 8
            window.setMaximumHeight(height)
        else:
            width = min(table_width + 12, area.width() - 20)
            height = min(48 + table_height, area.height() - 62)
        window.resize(width, height)
        frame = window.frameGeometry()
        window.move(
            max(area.left(), min(frame.left(), area.right() - frame.width() + 1)),
            max(area.top(), min(frame.top(), area.bottom() - frame.height() + 1)),
        )
