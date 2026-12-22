"""Offline overlays preserve time gaps, repair intervals and absolute UTC gestures."""

import os
from itertools import combinations, pairwise

import pytest
from PySide6.QtCore import QEvent, QPoint, QPointF, Qt
from PySide6.QtGui import QWheelEvent
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication

from fleetscope.events import timestamp
from fleetscope.room_plot import ComparisonPlot, _envelope
from fleetscope.style import AQUA, BLUE, configure
from fleetscope.trends import ALL_LANES, NET, ROUND_LANES

FIRST = timestamp("2041.12.31 23:59:54")
LAST = FIRST + 12
COLORS = {"Alpha": AQUA, "Beta": BLUE}
LEFT = Qt.MouseButton.LeftButton


class Curves:
    first, last = FIRST, LAST
    reads = 0
    segments = {
        ("Alpha", 0): [[(0, 50), (2, 20)], [(5, 20), (6, 0)], [(8, 30)]],
        ("Beta", 0): [[(2, 75), (8, 50)]],
        ("Beta", 3): [[(2, 40), (4, 55), (5, 55)], [(11, 100)]],
    }

    def paths(self, pilot, lane, start, end):
        self.reads += 1
        for group in self.segments.get((pilot, lane), []):
            clipped = [(t + FIRST, v) for t, v in group if start <= t + FIRST <= end]
            if clipped:
                yield clipped

    def value(self, pilot, lane, at):
        for group in self.segments.get((pilot, lane), []):
            if group[0][0] <= at - FIRST <= group[-1][0]:
                return next(v for t, v in reversed(group) if t <= at - FIRST)


class SevenLanes(Curves):
    segments = {
        **Curves.segments,
        ("Alpha", 1): [[(1, 18), (7, 60)]],
        ("Alpha", NET): [[(1, -150), (4, 0), (6, 50)], [(9, -110)]],
        **{("Alpha", lane): [[(0, 15), (3, 5), (4, 5)], [(8, 17)]] for lane in ROUND_LANES},
    }

    def peak(self, pilot, lane, start, end):
        groups = self.paths(pilot, lane, start, end)
        return max((abs(v) for points in groups for _, v in points), default=None)


@pytest.fixture(scope="module")
def app():
    os.environ["QT_QPA_PLATFORM"] = "offscreen"
    app = QApplication.instance() or QApplication([])
    app.setQuitOnLastWindowClosed(False)
    configure(app)
    return app


@pytest.fixture
def plot(app):
    widget = ComparisonPlot()
    widget.resize(955, 580)
    widget.assign(Curves(), COLORS, tuple(COLORS), (0, 1, 3), FIRST, LAST, FIRST + 5)
    widget.show()
    app.processEvents()
    yield widget
    widget.close()
    app.processEvents()


def test_gaps_points_and_last_repair_second(plot):
    assert plot.cross_day and len(plot.graphs) == 3
    assert "12.31" in plot.labels[0][1] and "01.01" in plot.labels[-1][1]
    _, _, damage = plot.graphs[0]
    stroke, points = damage["Alpha"]
    assert [i for i in range(stroke.elementCount()) if stroke.elementAt(i).isMoveTo()] == [0, 2]
    assert len(points) == 1 and points[0].x() == pytest.approx(plot.pos_at(FIRST + 8))
    assert not plot.graphs[1][2]
    _, _, repair = plot.graphs[3]
    path, dots = repair["Beta"]
    assert len(dots) == 1
    segments = [path.elementAt(i) for i in range(path.elementCount())]
    for a, b in pairwise(segments):
        assert b.isMoveTo() or a.x == b.x or a.y == b.y
    gap = next(i for i in range(1, len(segments)) if segments[i].isMoveTo())
    assert plot.pos_at(FIRST + 5) < segments[gap - 1].x < plot.pos_at(FIRST + 6)
    assert segments[gap].x < plot.pos_at(FIRST + 11) < segments[-1].x


def test_hover_focus_and_pin_reuse_cached_curves(plot, app):
    before = plot.grab().toImage()
    reads = plot.data.reads
    events = []
    plot.hovered.connect(events.append)
    point = QPoint(round(plot.pos_at(FIRST + 6)), 30)
    QTest.mouseMove(plot, point)
    assert events[-1] == FIRST + 6
    app.sendEvent(plot, QEvent(QEvent.Type.Leave))
    assert events[-1] is None
    plot.set_pin(FIRST + 4)
    plot.highlight("Beta")
    assert plot.grab().toImage() != before
    plot.highlight("")
    plot.set_pin(FIRST + 5)
    assert plot.grab().toImage() == before and reads == plot.data.reads


def test_click_reverse_drag_double_click_and_reset(plot):
    pins, selections, inspections, resets = [], [], [], []
    plot.pinned.connect(pins.append)
    plot.selected.connect(lambda a, b: selections.append((a, b)))
    plot.inspect.connect(inspections.append)
    plot.reset.connect(lambda: resets.append(True))
    left = QPoint(round(plot.pos_at(FIRST + 1)), 42)
    right = QPoint(round(plot.pos_at(LAST - 1)), 202)
    QTest.mouseClick(plot, LEFT, pos=left)
    QTest.mousePress(plot, LEFT, pos=right)
    QTest.mouseMove(plot, left)
    assert not plot.grab().isNull()
    QTest.mouseRelease(plot, LEFT, pos=left)
    QTest.mouseDClick(plot, LEFT, pos=right)
    QTest.mouseClick(plot, Qt.MouseButton.RightButton, pos=left)
    assert selections == [(FIRST + 1, LAST - 1)]
    assert pins == [FIRST + 1] and inspections == [LAST - 1] and resets == [True]


def test_single_lane_and_wheel_zoom_stay_inside_coverage(plot, app):
    windows = []
    plot.selected.connect(lambda a, b: windows.append((a, b)))

    def wheel(amount):
        pos = QPointF(plot.pos_at(plot.end), 100)
        event = QWheelEvent(
            pos,
            pos,
            QPoint(),
            QPoint(0, amount),
            Qt.MouseButton.NoButton,
            Qt.KeyboardModifier.NoModifier,
            Qt.ScrollPhase.ScrollUpdate,
            False,
        )
        app.sendEvent(plot, event)

    height = plot.graphs[0][0].height()
    plot.assign(plot.data, COLORS, ("Alpha",), (0,), FIRST, LAST, LAST)
    plot.grab()
    assert plot.graphs[0][0].height() > height * 3 and not windows
    wheel(120)
    assert FIRST < windows[0][0] < LAST and windows[0][1] == LAST
    plot.assign(plot.data, COLORS, ("Alpha",), (0,), LAST, LAST, LAST)
    assert plot.time_at(0) == plot.time_at(plot.width()) == LAST
    assert not plot.grab().isNull()
    wheel(-120)
    assert windows[-1] == (LAST - 1, LAST)
    plot.assign(plot.data, COLORS, (), (0,), FIRST, LAST, None)
    assert not plot.grab().isNull() and not plot.graphs


def test_dense_sampling_keeps_peaks_troughs_and_endpoints():
    values = [(i, 10) for i in range(10000)]
    values[47] = (47, 1000)
    values[48] = (48, 0)
    reduced = list(_envelope(values, 0, 0.01))
    assert reduced[0] == values[0] and reduced[-1] == values[-1]
    assert values[47] in reduced and values[48] in reduced
    assert sorted(reduced) == reduced and len(reduced) <= 202


@pytest.mark.parametrize("size", [(703, 425), (1000, 595)])
def test_compact_seven_metrics_have_room_for_zero_and_round_endpoints(plot, size):
    plot.assign(SevenLanes(), COLORS, tuple(COLORS), ALL_LANES, FIRST, LAST, FIRST + 1)
    plot.resize(*size)
    plot.highlight("Alpha")
    assert not plot.grab().isNull()
    assert plot.compact and plot.minimumHeight() == 405 and plot.height() == size[1]
    assert tuple(plot.graphs) == ALL_LANES
    boxes = [value[0] for value in plot.graphs.values()]
    assert boxes[-1].bottom() < plot.area().bottom()
    for upper, lower in pairwise(boxes):
        assert lower.top() - upper.bottom() >= 17
        assert upper.height() >= 36 and upper.left() == lower.left()
    box, scale, traces = plot.graphs[NET]
    stroke, dots = traces["Alpha"]
    axis = box.center().y()
    assert stroke.elementAt(0).y == pytest.approx(axis + 150 * scale)
    assert stroke.elementAt(0).y <= box.bottom() + 1e-6
    assert stroke.elementAt(1).y == pytest.approx(axis)
    assert box.top() <= stroke.elementAt(2).y < axis
    assert dots[0].y() == pytest.approx(axis + 110 * scale)
    for lane in ROUND_LANES:
        stroke, dots = plot.graphs[lane][2]["Alpha"]
        elements = [stroke.elementAt(i) for i in range(stroke.elementCount())]
        assert len(dots) == 1
        assert all(b.isMoveTo() or a.x == b.x or a.y == b.y for a, b in pairwise(elements))
        assert plot.pos_at(FIRST + 8) < elements[-1].x < plot.pos_at(FIRST + 9)


def test_all_nonempty_metric_combinations_render_only_the_selected_lanes(plot):
    data = SevenLanes()
    for count in range(1, 8):
        for lanes in combinations(ALL_LANES, count):
            plot.assign(data, COLORS, ("Alpha",), lanes, FIRST, LAST, FIRST + 1)
            plot.resize(500, plot.minimum_for(count))
            assert not plot.grab().isNull()
            assert tuple(plot.graphs) == lanes
            assert all(set(graph[2]) == {"Alpha"} for graph in plot.graphs.values())


def test_empty_selections_explain_what_is_missing_and_ignore_input(plot, app):
    signals = []
    for signal in (plot.hovered, plot.pinned, plot.selected, plot.reset, plot.inspect):
        signal.connect(lambda *args: signals.append(args))
    empty = []
    pos = QPoint(150, 52)
    for pilots, lanes in (((), ALL_LANES), (tuple(COLORS), ())):
        plot.assign(plot.data, COLORS, pilots, lanes, FIRST, LAST, FIRST)
        empty.append(plot.grab().toImage())
        QTest.mouseMove(plot, pos)
        QTest.mouseClick(plot, LEFT, pos=pos)
        QTest.mouseDClick(plot, LEFT, pos=pos)
        QTest.mouseClick(plot, Qt.MouseButton.RightButton, pos=pos)
        wheel = QWheelEvent(
            pos,
            pos,
            QPoint(),
            QPoint(0, 120),
            Qt.MouseButton.NoButton,
            Qt.KeyboardModifier.NoModifier,
            Qt.ScrollPhase.ScrollUpdate,
            False,
        )
        app.sendEvent(plot, wheel)
        assert not wheel.isAccepted() and not plot.active and not plot.graphs
    assert empty[0] != empty[1] and not signals
