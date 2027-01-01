"""USB MIDI tests on the bulk endpoints of the MIDIStreaming interface.

Each test case is one enumeration on the test bench. The host does a list
of steps. The test makes the verdict from the results of the host and from
the transactions that the analyser recorded. Without the test bench every
case is skipped.
"""
import pytest

from .session import packet
from .trace import answered


def note(k):
    """USB MIDI event k of a sequence: note on, with k in the note and the velocity."""
    return bytes([0x09, 0x90, k & 127, (k >> 7) & 127])


def returned(result):
    """All bytes that the device sent on the IN endpoint, from the analyser."""
    return b"".join(t.data for t in answered(result.bus, "IN"))


def test_probe(midi, midi_steps):
    """The steps of --midi-steps, for an investigation. It has no verdict."""
    build, steps = midi_steps
    result = midi(build, steps)
    for t in result.bus:
        if t.handshake != "NAK":
            print(t.direction, t.pid, None if t.data is None else len(t.data), t.handshake,
                  "" if t.data is None else t.data[:32].hex())


def test_no_event_at_start(midi):
    """With no MIDI source, the device sends no event after its start.

    On the XK-AUDIO-316-MC the serial input is low for 1.6 ms after the
    start, until the 3V3 supply of the board is on.
    """
    def verdict(result):
        data = returned(result)
        assert not data, f"The device sent the event {data.hex()}"

    midi("serial", ["drain:50"], verdict)


@pytest.mark.parametrize("build", ["loop", "loop_fs"])
def test_echo(midi, build):
    """The device returns each event of 2000 one time and in sequence."""
    size = 64 if build == "loop_fs" else 256

    def verdict(result):
        assert result.lines[-1].startswith("ECHO sent 2000 received 2000 mismatches 0 "), result.lines[-1]
        assert returned(result) == b"".join(note(k) for k in range(2000))

    midi(build, [f"echo:2000:{size}:16"], verdict)


@pytest.mark.parametrize("build", ["loop", "loop_fs"])
def test_in_packet_size(midi, build):
    """No IN packet is longer than wMaxPacketSize.

    The host sends 48 events before it takes the first IN packet.
    """
    events = [note(k) for k in range(48)]

    def verdict(result):
        sizes = [len(t.data) for t in answered(result.bus, "IN")]
        assert sizes, "The device returned no event"
        assert max(sizes) <= result.in_size, (
            f"IN packet of {max(sizes)} bytes on an endpoint with wMaxPacketSize {result.in_size}: {sizes}")

    midi(build, [packet(*events[i:i + 16]) for i in range(0, 48, 16)] + ["wait:20", "drain"], verdict)


@pytest.mark.parametrize("build", ["loop", "serial"])
def test_zero_length_out(midi, build):
    """After an OUT packet without data, the device accepts the next OUT packet."""
    def verdict(result):
        out = [line for line in result.lines if line.startswith("OUT ")]
        assert len(out) == 3 and all(" ACK " in line for line in out), "\n".join(out)
        if build == "loop":
            assert returned(result) == note(1) + note(2)

    midi(build, [packet(note(1)), "drain", "out:", packet(note(2)), "drain"], verdict)


@pytest.mark.parametrize("extra", [1, 2, 3])
def test_incomplete_event(midi, extra):
    """The device ignores an incomplete event at the end of a packet.

    The packet has one event and one, two or three bytes more.
    """
    first, second = note(1) + note(2), note(3) + note(4)[:extra]

    def verdict(result):
        data = returned(result)
        assert data[:8] == first
        assert data[8:] in (b"", note(3)), (
            f"The device returned {data[8:].hex()} for the packet {second.hex()}: the second event has bytes "
            "that are not in the packet")

    midi("loop", [packet(first), "drain", packet(second), "drain"], verdict)
