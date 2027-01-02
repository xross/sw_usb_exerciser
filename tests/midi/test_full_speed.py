"""MIDI through the serial port of full-speed USB Audio devices.

The host has no isochronous transfers at full speed, so these tests have no
audio streams. They check the descriptors, and the MIDI traffic in the two
directions while the host sets and clears the audio streaming interfaces.

Two MIDI cables connect the MIDI output of each board to the MIDI input of
the other. Without the test bench every case is skipped.
"""
import re

import pytest

from common.usb import ACK, DATA0, DATA1, NAK, PID
from uac2.midi import PATTERNS, MidiTraffic
from .descriptors import check_full_speed, clock_rates

# USB Audio Class 2.0 at full speed, then USB Audio Class 1.0 in its
# asynchronous and synchronous modes.
FULL_SPEED = ["serial_fs", "uac1", "uac1_sync"]
# The high-speed build is the reference: the same traffic, without audio streams.
BUILDS = ["serial", *FULL_SPEED]
VALUE = {name: value for value, name in PID.items()}
# SET_INTERFACE of the playback interface (1) and of the capture interface (2).
START = ["ctl:01:0b:0001:0001", "ctl:01:0b:0001:0002"]
STOP = ["ctl:01:0b:0000:0001", "ctl:01:0b:0000:0002"]


def control(result, index):
    """The data of control request ``index`` of the session. The request must have no error."""
    lines = [line for line in result.lines if line.startswith("CTL ")]
    match = re.fullmatch(r"CTL [0-9a-f ]+ status 0 ?([0-9a-f]*)", lines[index])
    assert match, lines[index]
    return bytes.fromhex(match[1])


def traffic(midi, build, ms=2000, before=(), during=(), **plan):
    """MIDI traffic of ``ms`` with this MIDI plan, and the check of the host and of the trace."""
    plan = dict(dict(out_events=1, out_period=9, in_period=11, hold=(0, 0), pattern="notes"), **plan)
    hold_at, hold_length = plan["hold"]
    step = (f"traffic:{plan['out_events']}:{plan['out_period']}:{plan['in_period']}:{hold_at}:{hold_length}:"
            f"{PATTERNS[plan['pattern']]}")

    def verdict(result):
        assert result.speed == ("high" if build == "serial" else "full"), result.speed
        for line in result.lines:
            if line.startswith("CTL "):
                assert " status 0" in line, line
        checker = MidiTraffic(limit=result.in_size, pattern=plan["pattern"], out_events=plan["out_events"],
                              max_lost=hold_length + hold_length // 64 + 2 if hold_length else 0)
        for t in result.bus:
            if t.direction == "OUT":
                checker.out(bytes([VALUE[t.pid]]) + t.data + b"\0\0", bytes([VALUE[t.handshake]]), 0, "bulk", False)
            elif t.data is None:
                assert t.handshake == "NAK", f"MIDI IN: {t.handshake} without data"
                checker.naks["IN"] += 1
            else:
                checker.into(bytes([VALUE[t.pid]]) + t.data + b"\0\0", bytes([VALUE[t.handshake]]), 0, "bulk", False)
        checker.finish()
        assert "TRAFFIC result 0" in result.lines, "\n".join(l for l in result.lines if l.startswith("MIDI "))

    return midi(build, [*before, step, *during, f"wait:{ms}"], verdict, timeout=60 + ms // 1000)


@pytest.mark.parametrize("build", FULL_SPEED)
def test_full_speed_descriptors(midi, build):
    """Each endpoint is valid at full speed and has space for its highest sample rate."""
    steps = ["ctl:80:06:0100:0000:12", "ctl:80:06:0200:0000:400"]
    if build == "serial_fs":
        steps.append("ctl:a1:02:0100:2900:100")  # RANGE of the clock source 41.

    def verdict(result):
        assert result.speed == "full", result.speed
        config = control(result, 1)
        print(f"Configuration: {config.hex()}")
        rates = clock_rates(control(result, 2)) if build == "serial_fs" else None
        print("\n".join(check_full_speed(control(result, 0), config, rates)))
        assert result.out_size <= 64 and result.in_size <= 64, (result.out_size, result.in_size)

    midi(build, steps, verdict)


@pytest.mark.parametrize("build", BUILDS)
def test_wire_traffic(midi, build):
    """One event each 1.1 ms to the device, and serial MIDI to the device at 97 % of the line capacity."""
    traffic(midi, build)


@pytest.mark.parametrize("build", FULL_SPEED)
def test_wire_traffic_with_audio_interfaces(midi, build):
    """The MIDI traffic continues while the host sets and clears the two audio streaming interfaces.

    The host sends no isochronous packet.
    """
    traffic(midi, build, ms=500, during=["wait:500", *START, "wait:1000", *STOP, "wait:500", *START, *STOP])


@pytest.mark.parametrize("build", BUILDS)
def test_wire_messages(midi, build):
    """Each type of MIDI message in the two directions."""
    traffic(midi, build, pattern="messages", out_events=5)


@pytest.mark.parametrize("build", BUILDS)
def test_wire_out_flow_control(midi, build):
    """OUT packets of 64 bytes with no time between them: the device answers NAK and sends each byte."""
    traffic(midi, build, out_events=16, out_period=1)


@pytest.mark.parametrize("build", BUILDS)
def test_wire_dense_events(midi, build):
    """One event for each byte on the serial input of the device."""
    traffic(midi, build, pattern="dense", in_period=3)


@pytest.mark.parametrize("build", BUILDS)
@pytest.mark.parametrize("hold", [(500, 20), (500, 100)], ids=["20ms", "100ms"])
def test_wire_in_hold(midi, build, hold):
    """No MIDI IN token for a time. The events after are correct, and no IN packet is too long."""
    traffic(midi, build, hold=hold)
