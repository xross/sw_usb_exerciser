"""Negative controls for recovery checks, without adapters or XTC Tools."""
from struct import pack

import pytest

from uac2_trace import AudioStream, CAPTURE, PLAYBACK, Schedule


def pcm(frame):
    return b"".join(pack("<8I", *((ch << 25) | (n << 8) for ch in range(1, 9)))
                    for n in range(frame, frame + 6))


def after_gap(endpoint, recovery=True):
    # At 48 kHz the next IN after 16 missed polls at tick 80 is tick 96.
    # Model a FIFO that held 60 frames of previously transmitted data.
    plan = Schedule("IN:8,FB:49,OUT:90", 0, f"{endpoint}:80:16", 1, recovery=recovery)
    stream = AudioStream(48000, True, plan)
    stream.start = 0
    stream.count[CAPTURE] = 80
    stream.frames[CAPTURE] = 480
    stream.frames[PLAYBACK] = 540
    return stream


def test_overflow_is_explicit_and_bounded():
    with pytest.raises(AssertionError, match="expected"):
        after_gap("IN", False).record(96, 480, CAPTURE, pcm(492))
    stream = after_gap("IN")
    stream.record(96, 480, CAPTURE, pcm(492))
    assert stream.lost == 12
    with pytest.raises(AssertionError, match="Repeated frame"):
        stream.record(97, 480, CAPTURE, pcm(492))
    with pytest.raises(AssertionError, match="expected microframe"):
        after_gap("IN").record(97, 480, CAPTURE, pcm(480))


def test_underflow_requires_silence_then_exact_continuation():
    stream = after_gap("OUT")
    stream.record(80, 480, CAPTURE, bytes(192))
    stream.record(81, 480, CAPTURE, pcm(480))
    assert stream.muted == 6
    with pytest.raises(AssertionError, match="expected"):
        stream.record(82, 480, CAPTURE, pcm(487))
    stream = after_gap("OUT")
    stream.count[CAPTURE] = 136  # Exactly 5 ms after the gap.
    with pytest.raises(AssertionError, match="expected"):
        stream.record(136, 480, CAPTURE, bytes(192))
