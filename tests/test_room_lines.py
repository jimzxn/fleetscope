"""A shared combat stream starts at the exact approved byte, before local pairing."""

from pathlib import Path

import pytest

from fleetscope.alignment import PairBuffer
from fleetscope.engine import LiveFleet, Session
from fleetscope.events import Header, parse_record, timestamp
from fleetscope.reader import MAX_LINE, LiveReader
from fleetscope.room_lines import MAX_LINE_BYTES, RoomLineSource, validate_line

STAMP = "2026.12.19 17:13:49"
NOW = timestamp(STAMP)
PREFIX = f"[ {STAMP} ] (combat) "
HIT = PREFIX + "<color=0xffe57f7f>519</color> from NPC - Warrior II - Hits"
UNKNOWN = PREFIX + "new combat detail"
CAP = f"[ {STAMP} ] (notify) Laser requires 14 units of charge. The capacitor has only 3 units."
CHAT = f"[ {STAMP} ] (chat) Private text"
NOTIFY = f"[ {STAMP} ] (notify) Private notification"
TRANSIT = f"[ {STAMP} ] (None) Jumping from One to Two."


def head(pilot):
    return f"Listener: {pilot}\r\nSession Started: 2026.12.19 17:13:00\r\n".encode()


def append(path, *lines):
    with path.open("ab") as file:
        for line in lines:
            file.write((line + "\r\n").encode())


def test_single_line_validator_preserves_rich_text_unrecognized_combat_and_low_cap():
    for line in (HIT, UNKNOWN, CAP, PREFIX + "测试" * 70, PREFIX.ljust(MAX_LINE_BYTES, "x")):
        assert validate_line(line) == parse_record(line)


@pytest.mark.parametrize(
    "line",
    [
        None,
        42,
        CHAT,
        NOTIFY,
        TRANSIT,
        HIT + "\n" + CHAT,
        HIT + "\r",
        HIT + "\x00",
        HIT + "\u2028",
        HIT + "\ud800",
        HIT + "\ufffd",
        HIT.replace("2026", "9999"),
        HIT.replace("12.19", "02.31"),
        HIT.replace("519", "9" * 310),
        CAP.replace("14", "9" * 310),
        HIT.replace("(combat)", "(notify)"),
        PREFIX,
        PREFIX + "Jumping from One to Two.",
        PREFIX + "舰" * (MAX_LINE_BYTES // 3),
        PREFIX + "&#" + "9" * 4800 + ";",
    ],
)
def test_reject_invalid_or_private_input(line):
    with pytest.raises(ValueError):
        validate_line(line)


class Stream:
    def __init__(self, root: Path):
        self.reader = LiveReader(root)
        self.pairs = PairBuffer()
        self.fleet = LiveFleet()
        self.source = RoomLineSource()

    def poll(self, dt=0):
        batch = self.pairs.process(self.reader.poll(NOW + dt, force_scan=True), dt)
        self.fleet.apply(batch)
        return batch

    def collect(self, batch):
        return self.source.collect(batch, self.fleet.sessions)

    def select(self, *names):
        self.source.select(self.fleet.sessions, set(names))


def test_consent_cutoff_pending_bytes_queued_revocation_and_rejoin(tmp_path):
    stream = Stream(tmp_path)
    path = tmp_path / "a.txt"
    path.write_bytes(head("A"))
    append(path, HIT)
    assert not stream.poll().shared_lines
    append(path, UNKNOWN)
    with path.open("ab") as file:
        file.write(HIT[:44].encode())
    stream.select("A")
    assert stream.source.selected == {"A"}
    append(path, HIT[44:], CHAT, CAP, TRANSIT, NOTIFY, HIT, UNKNOWN)
    batch = stream.poll()
    assert "Private" not in str(batch.shared_lines) and "Jumping" not in str(batch.shared_lines)
    assert stream.collect(batch) == ([("A", line) for line in (CAP, HIT, UNKNOWN)], 0)
    assert not batch.shared_lines and stream.collect(batch) == ([], 0)
    append(path, HIT)
    queued = stream.poll()
    stream.select()
    append(path, UNKNOWN)
    assert not stream.poll().shared_lines
    append(path, CAP)
    stream.select("A")
    assert stream.collect(queued) == ([], 0)
    append(path, HIT)
    assert stream.collect(stream.poll()) == ([("A", HIT)], 0)


def test_pair_delay_does_not_reorder_or_duplicate_original_lines(tmp_path):
    stream = Stream(tmp_path)
    a, b = tmp_path / "a.txt", tmp_path / "b.txt"
    a.write_bytes(head("A"))
    b.write_bytes(head("B"))
    stream.poll()
    repair = PREFIX + "0 remote armor repaired to B - Module"
    append(a, repair)
    assert not stream.poll().changes
    stream.select("A")
    append(a, repair, HIT, repair, CAP)
    stream.select("A", "B")  # Existing grants retain their original starting byte.
    batch = stream.poll(0.05)
    assert len(batch.changes[0].records) == 2
    assert stream.collect(batch) == ([("A", line) for line in (repair, HIT, repair, CAP)], 0)
    incoming = PREFIX + "0 remote armor repaired by A - Module"
    append(b, incoming)
    assert stream.collect(stream.poll(0.1)) == ([("B", incoming)], 0)
    assert stream.collect(stream.poll(0.4)) == ([], 0)
    assert stream.pairs.pairs == 1 and stream.pairs.timeouts == 2


def test_pending_header_and_partial_multibyte_line(tmp_path):
    stream = Stream(tmp_path)
    path = tmp_path / "a.txt"
    path.write_bytes(head("A")[:-1])
    stream.poll()
    with path.open("ab") as file:
        file.write(b"\n")
    stream.poll()
    stream.select("A")
    msg = PREFIX + "队友"
    data = (msg + "\r\n").encode()
    with path.open("ab") as file:
        file.write(data[:-3])
    assert stream.collect(stream.poll()) == ([], 0)
    with path.open("ab") as file:
        file.write(data[-3:])
    assert stream.collect(stream.poll()) == ([("A", msg)], 0)


def test_skip_damaged_and_oversize_records_without_affecting_local_events(tmp_path):
    stream = Stream(tmp_path)
    path = tmp_path / "a.txt"
    path.write_bytes(head("A"))
    stream.poll()
    stream.select("A")
    append(path, PREFIX + "x" * MAX_LINE_BYTES, PREFIX + "y" * MAX_LINE, PREFIX + "&#" + "9" * 4800 + ";")
    with path.open("ab") as file:
        file.write(PREFIX.encode() + b"\xff\n")
    append(path, HIT)
    assert stream.collect(stream.poll()) == ([("A", HIT)], 4)
    assert stream.fleet.sessions["A"].events[-1].amount == 519


@pytest.mark.parametrize("mode", ["removed", "truncated", "replaced", "rewritten"])
def test_no_grant_on_mismatched_current_file(tmp_path, mode):
    stream = Stream(tmp_path)
    path = tmp_path / "a.txt"
    path.write_bytes(head("A"))
    append(path, HIT)
    stream.poll()
    if mode == "removed":
        path.rename(tmp_path / "gone")
    elif mode == "truncated":
        path.write_bytes(head("A"))
    elif mode == "replaced":
        other = tmp_path / "new"
        other.write_bytes(path.read_bytes())
        other.replace(path)
    else:
        path.write_bytes(head("A"))
        append(path, HIT.replace("519", "610"), HIT)
    stream.select("A")
    assert not stream.source.selected
    stream.source.select({"A": Session(Header("A", NOW), path)}, {"A"})
    assert not stream.source.selected


def test_same_pilot_rotation_revokes_instead_of_backfilling_a_new_log(tmp_path):
    stream = Stream(tmp_path)
    path = tmp_path / "a.txt"
    path.write_bytes(head("A"))
    stream.poll()
    stream.select("A")
    replacement = tmp_path / "replacement"
    replacement.write_bytes(head("A"))
    append(replacement, HIT)
    replacement.replace(path)
    assert stream.collect(stream.poll()) == ([], 0)
    assert not stream.source.selected
    append(path, CAP)
    assert not stream.poll().shared_lines
    stream.select("A")
    append(path, HIT)
    assert stream.collect(stream.poll()) == ([("A", HIT)], 0)
    path.rename(tmp_path / "gone")
    assert stream.collect(stream.poll()) == ([], 0)
    assert not stream.source.selected
