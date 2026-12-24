"""Negative controls for recovery checks, without adapters or XTC Tools."""
from struct import pack

import pytest

from uac2_trace import AudioStream, CAPTURE, PLAYBACK, TAIL, Schedule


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


@pytest.mark.parametrize("name, ep, other, offset", [("IN", CAPTURE, PLAYBACK, 840),
                                                     ("OUT", PLAYBACK, CAPTURE, 4200)])
def test_gap_sweep_checks_every_service_and_resume(name, ep, other, offset):
    plan = Schedule("IN:14,FB:42,OUT:70", 0, f"{name}:sweep", 5, recovery=True)
    count = 0
    for tick in range(40000):
        window, phase = divmod(tick, 300)
        if window < 128 and 160 <= phase < 161 + window:
            with pytest.raises(AssertionError, match="expected microframe"):
                plan.check(ep, count, 19, 19 + tick, offset)
            continue
        plan.check(ep, count, 19, 19 + tick, offset)
        count += 1
    assert 40000 - count == plan.omitted(ep) == 8256
    assert not plan.omitted(other)
    plan.check(other, 39999, 19, 19 + 39999, 5040 - offset)
    assert plan.arguments()[5:7] == [1 if ep == PLAYBACK else 2, 160]


def test_out_sweep_bounds_silence_for_each_gap():
    plan = Schedule("IN:14,FB:42,OUT:70", 0, "OUT:sweep", 5, recovery=True)
    stream = AudioStream(48000, True, plan)
    stream.start = 0
    stream.count[CAPTURE] = 160
    stream.frames[CAPTURE] = 960
    stream.frames[PLAYBACK] = 1020
    # One missed OUT at index 160: at most 33 packets of seven silent frames.
    for tick in range(160, 198):
        stream.record(tick, 840, CAPTURE, bytes(192))
    assert stream.gap_muted[160] == 228
    stream.record(198, 840, CAPTURE, bytes(96) + pcm(960)[:96])
    with pytest.raises(AssertionError, match="Excessive silence"):
        stream.record(199, 840, CAPTURE, bytes(192))


def test_diagnostic_records_silence_for_each_out_gap():
    from report import GapMeasurements
    stream = {"start": 20}
    plan = Schedule("IN:14,FB:42,OUT:70", 0, "OUT:sweep", 5, recovery=True)
    observer = GapMeasurements(stream, plan)
    observer.observe(20 + 159, pcm(0))
    observer.observe(20 + 160, pcm(6))
    observer.observe(20 + 162, bytes(192))
    observer.observe(20 + 163, bytes(96) + pcm(12)[:96])
    observer.observe(20 + 164, pcm(15))
    observer.observe(20 + 460, pcm(21))
    observer.observe(20 + 461, bytes(192))
    first, second = stream["sweep"]
    assert stream["sweepEndpoint"] == "OUT"
    assert (first["silent"], first["mute"], first["events"]) == (9, [182, 183], [])
    assert (second["missed"], second["silent"], second["late"]) == (2, 6, 0)
    observer.observe(20 + 460 + 42, bytes(192))
    assert second["late"] == 6 and not second["corrupt"] and not second["events"]


def test_diagnostic_records_backward_step_and_later_gaps():
    from report import GapMeasurements
    stream = {"start": 20}
    plan = Schedule("IN:14,FB:42,OUT:70", 0, "IN:sweep", 5, recovery=True)
    observer = GapMeasurements(stream, plan)
    for index, frame in [(159, 131066), (161, 0), (162, 18), (163, 12), (462, 24)]:
        observer.observe(20 + index, pcm(frame))
    first, second = stream["sweep"]
    assert first["events"] == [[182, 12], [183, -12]]
    assert second["events"] == [[482, 6]]


def end_of_stream(returned):
    """One second at 48 kHz. Playback is complete and capture has `returned` frames."""
    stream = AudioStream(48000, True, None, 1)
    stream.count[PLAYBACK] = 8000 - TAIL
    stream.frames[PLAYBACK] = 6 * (8000 - TAIL)
    stream.frames[CAPTURE] = returned
    return stream


def test_only_silence_follows_the_last_playback_frame():
    stream = end_of_stream(6 * (8000 - TAIL) - 6)
    stream.record(7990, 480, CAPTURE, pcm(6 * (8000 - TAIL) - 6))
    stream.record(7991, 480, CAPTURE, bytes(192))
    assert stream.tail == 6
    with pytest.raises(AssertionError, match="IN ahead of OUT"):
        stream.record(7992, 480, CAPTURE, pcm(0))


def test_every_playback_frame_must_return():
    stream = end_of_stream(6 * (8000 - TAIL) - 6)
    with pytest.raises(AssertionError, match="expected"):
        stream.record(7990, 480, CAPTURE, bytes(192))
    # The last six frames never arrive. Capture then ends with 486 silent frames.
    stream = end_of_stream(48000)
    stream.tail = 486
    stream.count.update({CAPTURE: 8000, 0x82: 1000})
    stream.feedback[393216] = 1
    for ep in stream.offsets:
        stream.offsets[ep][480] = 1
    with pytest.raises(AssertionError, match="Returned 47514 of 47520 playback frames"):
        stream.finish(1)
