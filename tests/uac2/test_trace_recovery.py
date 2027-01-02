"""Negative controls for recovery checks, without adapters or XTC Tools."""
import math
from struct import pack

import pytest

from .latency import Latency, check_recovery
from .trace import AudioStream, CAPTURE, FEEDBACK, PLAYBACK, TAIL, Schedule, Tone, check_trace

spec = pytest.mark.testplan


def pcm(frame):
    return b"".join(pack("<8I", *((ch << 25) | (n << 8) for ch in range(1, 9)))
                    for n in range(frame, frame + 6))


@spec("S_CHK_LATENCY")
def test_latency_excludes_silence_and_tracks_packets_across_wrap():
    stream = AudioStream(48000, True, seconds=1)
    stream.latency = Latency(48000, 8000, None)
    # Start three frames before the 17-bit counter wraps.
    stream.frames[PLAYBACK] = stream.lost = 131069
    first = pcm(131069)[:96] + pcm(0)[:96]
    second = pcm(3)
    stream.record(0, 600, PLAYBACK, first, 600)
    stream.record(1, 600, PLAYBACK, second, 8100)
    # One IN packet spans two OUT packets. Vary only the IN token position.
    stream.record(8, 1200, CAPTURE, bytes(96) + first[:96], 61200)
    stream.record(9, 600, CAPTURE, first[96:] + second[:96], 68100)
    result = stream.latency.summary()
    assert result["frames"] == 9
    assert (result["min_us"], result["median_us"], result["max_us"]) == (1000, 1010, 1125)
    assert result["mean_frames"] == 50
    with pytest.raises(AssertionError, match="expected"):
        stream.record(10, 600, CAPTURE, second, 75600)


@spec("S_CHK_LATENCY")
def test_latency_checks_local_and_cumulative_change():
    plan = Schedule("IN:14,FB:42,OUT:70", 0, "IN:sweep", 5, recovery=True)
    latency = Latency(48000, 40000, plan)
    omitted = {tick for at, length in plan.gaps.items() for tick in range(at, at + length)}
    for tick in range(8, 40000):
        latency.send(tick, 1, tick - 8, (tick - 8) * 7500 + 4200)
        if tick not in omitted:
            latency.receive(tick, tick, tick * 7500 + 840)
    result = latency.summary()
    assert result["baseline"] == 48
    check_recovery(result, 0)
    # A series of individually acceptable changes must not move the baseline.
    for i, gap in enumerate(result["recovery"]):
        gap.update(before=48 + i, after=49 + i, drift=i + 1)
    with pytest.raises(AssertionError, match="Gap 128"):
        check_recovery(result, 1)
    result = latency.summary()
    result["recovery"][0].update(before=47, after=49, drift=1)
    with pytest.raises(AssertionError, match="from before"):
        check_recovery(result, 1)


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


@spec("S_CHK_BOUND")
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


@spec("S_CHK_BOUND")
def test_checker_requires_the_armed_packet_after_overflow():
    plan = Schedule("sweep", 0, "IN:overflow", 5, recovery=True, prime=80)
    resumes = [at + count for at, count in plan.gaps.items()]
    assert {plan.position(CAPTURE, t) for t in resumes} == set(range(8, 95))
    # The 32nd gap starts with a real packet armed. Start the ramp six
    # frames before wrap so that the next retained packet crosses zero.
    at, missed = list(plan.gaps.items())[31]

    def replay(*packets):
        stream = AudioStream(48000, True, plan)
        stream.start = 0
        stream.count[CAPTURE] = plan.before[31]
        stream.frames[CAPTURE] = 131066
        stream.frames[PLAYBACK] = 131400
        for tick, data in enumerate(packets, at + missed):
            stream.record(tick, 60 * plan.position(CAPTURE, tick), CAPTURE, data)
        stream.retention.finish({at: missed})

    # A, B, C, new data; A, C, new data; A, newest pair.
    armed = pcm(131066)
    replay(armed, pcm(0), pcm(6), pcm(204))
    replay(armed, pcm(6), pcm(198), pcm(204))
    replay(armed, pcm(192), pcm(198), pcm(204))
    with pytest.raises(AssertionError, match="Armed packet changed"):
        replay(pcm(186))
    with pytest.raises(AssertionError, match="inside packet"):
        replay(armed, pcm(0)[:96] + pcm(9)[:96])
    with pytest.raises(AssertionError, match="Unexpected losses"):
        replay(armed, pcm(0), pcm(198))
    with pytest.raises(AssertionError, match="one skipped packet"):
        replay(armed, pcm(12), pcm(198))
    with pytest.raises(AssertionError, match="No overflow loss"):
        replay(armed, pcm(0), pcm(6), pcm(12))


@spec("S_CHK_BOUND")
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
                                                     ("OUT", PLAYBACK, CAPTURE, 4200)],
                         ids=["IN", "OUT"])
@spec("S_CHK_SCHED")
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


@spec("S_CHK_SCHED")
def test_feedback_sweep_checks_every_poll_and_resume():
    plan = Schedule("IN:14,FB:42,OUT:70", 0, "FB:sweep", 20)
    count = 0
    # A stream that starts at microframe 19 has its first poll at 24.
    for index in range(0, 160000, 8):
        window, phase = divmod(index, 1200)
        if window < 128 and 160 <= phase < 160 + 8 * (window + 1):
            with pytest.raises(AssertionError, match="expected microframe"):
                plan.check(FEEDBACK, count, 19, 24 + index, 2520)
            continue
        plan.check(FEEDBACK, count, 19, 24 + index, 2520)
        count += 1
    assert 20000 - count == plan.omitted(FEEDBACK) == 8256
    assert not plan.omitted(CAPTURE) and not plan.omitted(PLAYBACK)
    plan.check(CAPTURE, 159999, 19, 19 + 159999, 840)
    assert plan.planned(FEEDBACK, 19, 24 + 160 + 1200 * 127, 128)
    assert plan.arguments()[5:7] == [3, 160] and plan.arguments()[9:11] == [129, 0]


@spec("S_CHK_BOUND")
def test_feedback_sweep_is_strict():
    with pytest.raises(AssertionError, match="strict"):
        Schedule("IN:14,FB:42,OUT:70", 0, "FB:sweep", 20, recovery=True)
    with pytest.raises(AssertionError, match="twenty seconds"):
        Schedule("IN:14,FB:42,OUT:70", 0, "FB:sweep", 5)
    # No silence or frame step is permitted during or after a feedback gap.
    plan = Schedule("IN:14,FB:42,OUT:70", 0, "FB:sweep", 20)
    for payload in (bytes(192), pcm(972), pcm(960)):
        stream = AudioStream(48000, True, plan)
        stream.start = 0
        stream.count[CAPTURE] = 160
        stream.frames[CAPTURE] = 960
        stream.frames[PLAYBACK] = 1020
        stream.record(160, 840, CAPTURE, pcm(960))
        with pytest.raises(AssertionError, match="expected"):
            stream.record(161, 840, CAPTURE, payload)


@spec("S_CHK_DIAG")
def test_diagnostic_records_feedback_around_each_gap():
    from .report import GapMeasurements
    stream = {"start": 19}
    plan = Schedule("IN:14,FB:42,OUT:70", 0, "FB:sweep", 20)
    observer = GapMeasurements(stream, plan)
    observer.poll(19 + 157, 393216)
    observer.observe(19 + 160, pcm(0))
    observer.observe(19 + 161, pcm(6))
    observer.poll(19 + 173, 393220)
    observer.poll(19 + 181, 393210)
    observer.poll(19 + 189, 393211)
    observer.observe(19 + 200, bytes(192))  # Silence is invalid here.
    observer.observe(19 + 201, pcm(18))
    observer.observe(19 + 1360, pcm(24))
    case, later = stream["sweep"]
    assert stream["sweepEndpoint"] == "FB"
    assert (case["missed"], case["tick"], case["held"]) == (1, 179, 393216)
    assert case["values"] == [[192, 393220], [200, 393210]]
    assert (case["corrupt"], case["lost"], case["events"]) == (6, 6, [[220, 6]])
    assert (later["missed"], later["held"], later["values"]) == (2, 393211, [])


@spec("S_CHK_BOUND")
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


@spec("S_CHK_DIAG")
def test_diagnostic_records_silence_for_each_out_gap():
    from .report import GapMeasurements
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


@spec("S_CHK_DIAG")
def test_diagnostic_records_backward_step_and_later_gaps():
    from .report import GapMeasurements
    stream = {"start": 20}
    plan = Schedule("sweep", 0, "IN:overflow", 5, recovery=True, prime=80)
    observer = GapMeasurements(stream, plan)
    for index, frame in [(159, 131066), (161, 0), (162, 18), (163, 12), (462, 24)]:
        observer.observe(20 + index, pcm(frame), 60 * plan.position(CAPTURE, index))
    first, second = stream["sweep"]
    assert (first["expected"], first["first"], first["resumeOffset"]) == (0, 0, 3600)
    assert (second["expected"], second["first"], second["resumeOffset"]) == (18, 24, 780)
    assert first["events"] == [[182, 12], [183, -12]]
    assert second["events"] == [[482, 6]]


def end_of_stream(returned):
    """One second at 48 kHz. Playback is complete and capture has `returned` frames."""
    stream = AudioStream(48000, True, None, 1)
    stream.count[PLAYBACK] = 8000 - TAIL
    stream.frames[PLAYBACK] = 6 * (8000 - TAIL)
    stream.frames[CAPTURE] = returned
    return stream


@spec("S_CHK_END")
def test_only_silence_follows_the_last_playback_frame():
    stream = end_of_stream(6 * (8000 - TAIL) - 6)
    stream.record(7990, 480, CAPTURE, pcm(6 * (8000 - TAIL) - 6))
    stream.record(7991, 480, CAPTURE, bytes(192))
    assert stream.tail == 6
    with pytest.raises(AssertionError, match="IN ahead of OUT"):
        stream.record(7992, 480, CAPTURE, pcm(0))


@spec("S_CHK_END")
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


@spec("S_CHK_SCHED")
def test_two_omissions_check_each_endpoint():
    # IN omits microframes 80 to 95 and OUT omits 88 to 91 of a stream that starts at 19.
    plan = Schedule("IN:14,FB:42,OUT:70", 0, "IN:80:16+OUT:88:4", 1, recovery=True)
    for ep, offset, gap in ((CAPTURE, 840, range(80, 96)), (PLAYBACK, 4200, range(88, 92))):
        count = 0
        for index in range(200):
            if index in gap:
                with pytest.raises(AssertionError, match="expected microframe"):
                    plan.check(ep, count, 19, 19 + index, offset)
                continue
            plan.check(ep, count, 19, 19 + index, offset)
            count += 1
        assert 200 - count == plan.omitted(ep) == len(gap)
    assert not plan.omitted(FEEDBACK)
    assert plan.planned(CAPTURE, 19, 19 + 80, 16) and plan.planned(PLAYBACK, 19, 19 + 88, 4)
    assert not plan.planned(PLAYBACK, 19, 19 + 80, 16)
    # One recovery window, from the first start to the last end.
    assert plan.window(100) == (80, 16)
    assert plan.arguments()[5:7] == [2, 80] and plan.arguments()[9] == 16
    assert plan.arguments()[12:16] == [1, 88, 4, 0]
    with pytest.raises(AssertionError, match="Duplicate"):
        Schedule("IN:14,FB:42,OUT:70", 0, "IN:80:16+IN:120:4", 1, recovery=True)


@spec("S_CHK_BOUND")
def test_two_omissions_permit_silence_and_loss_in_one_window():
    def stream():
        s = after_gap("IN")
        s.schedule = Schedule("IN:8,FB:49,OUT:90", 0, "IN:80:16+OUT:88:4", 1, recovery=True)
        return s

    s = stream()
    s.record(96, 480, CAPTURE, bytes(192))   # Silence from the OUT gap.
    s.record(97, 480, CAPTURE, pcm(492))     # Then 12 frames are lost.
    assert (s.muted, s.lost) == (6, 12)
    with pytest.raises(AssertionError, match="Repeated frame"):
        s.record(98, 480, CAPTURE, pcm(492))
    # The limit of the silence comes from the 4 missed OUT, not the 16 missed IN:
    # 36 packets of seven frames.
    s = stream()
    for tick in range(96, 132):
        s.record(tick, 480, CAPTURE, bytes(224))
    assert s.muted == 252
    with pytest.raises(AssertionError, match="Excessive silence at 132 after 4 missed OUT"):
        s.record(132, 480, CAPTURE, bytes(224))
    # The window ends 5 ms after the last omission.
    s = stream()
    s.count[CAPTURE] = 120
    with pytest.raises(AssertionError, match="expected"):
        s.record(136, 480, CAPTURE, bytes(192))


def ends_in_gap(end=True):
    """250 ms at 48 kHz. IN stops 64 microframes early; 60 frames are in the device."""
    plan = Schedule("IN:14,FB:42,OUT:70", 0, "IN:1936:64", 0.25, recovery=True, end=end)
    stream = AudioStream(48000, True, plan, 0.25)
    stream.start = 0
    stream.count.update({PLAYBACK: 2000 - TAIL, CAPTURE: 1936, FEEDBACK: 250})
    stream.frames[PLAYBACK] = 6 * (2000 - TAIL)
    stream.frames[CAPTURE] = 6 * 1936
    stream.silence = 6 * 1936 - (6 * (2000 - TAIL) - 60)
    stream.feedback[393216] = 1
    for ep in stream.offsets:
        stream.offsets[ep][840] = 1
    return stream


@spec("S_CHK_END")
def test_omission_at_the_end_does_not_require_the_last_frames():
    with pytest.raises(AssertionError):  # Without the option the omission must end earlier.
        ends_in_gap(end=False)
    with pytest.raises(AssertionError, match="requires recovery"):
        Schedule("IN:14,FB:42,OUT:70", 0, "IN:1936:64", 0.25, end=True)
    stream = ends_in_gap()
    assert stream.schedule.total == 2000 and stream.schedule.omitted(CAPTURE) == 64
    stream.finish(0.25)
    # The option does not permit more frames than the host sent.
    stream = ends_in_gap()
    stream.lost = 61
    with pytest.raises(AssertionError, match="Returned 11521 of 11520 playback frames"):
        stream.finish(0.25)


@spec("S_CHK_END")
def test_omission_at_the_end_keeps_the_order_of_frames():
    # OUT omits 64 transactions that end 8 microframes before playback stops.
    plan = Schedule("IN:14,FB:42,OUT:70", 0, "OUT:1848:64", 0.25, recovery=True, end=True)
    stream = AudioStream(48000, True, plan, 0.25)
    stream.start = 0
    stream.count.update({PLAYBACK: 2000 - TAIL - 64, CAPTURE: 1900})
    stream.frames[PLAYBACK] = 6 * (2000 - TAIL - 64)
    stream.frames[CAPTURE] = 11000
    # Silence and lost frames have no limit after the omission starts. The
    # usual limit for 64 missed OUT is 672 silent frames.
    for tick in range(1900, 1997):
        stream.record(tick, 840, CAPTURE, bytes(224))
    stream.record(1997, 840, CAPTURE, pcm(11060))
    assert (stream.muted, stream.lost) == (679, 60)
    with pytest.raises(AssertionError, match="Repeated frame"):
        stream.record(1998, 840, CAPTURE, pcm(11060))


@spec("S_CHK_SCHED")
def test_independent_interfaces_check_each_window():
    # Capture is active for the stream. Playback and feedback are active from 800 to 7200.
    plan = Schedule("IN:14,FB:42,OUT:70", 0, None, 1, split="IN:0-8000,OUT:800-7200")
    assert plan.interface_events() == [(CAPTURE, 1), (PLAYBACK, 1), (PLAYBACK, 0), (CAPTURE, 0)]
    plan.check(CAPTURE, 0, 19, 19, 840)
    plan.check(PLAYBACK, 0, 19, 19 + 800, 4200)
    with pytest.raises(AssertionError, match="expected microframe 800"):
        plan.check(PLAYBACK, 0, 19, 19 + 799, 4200)
    # The stream starts at microframe 19, thus the first poll after 819 is at 824.
    plan.check(FEEDBACK, 0, 19, 824, 2520)
    assert plan.planned(PLAYBACK, 19, 19, 800) and not plan.planned(PLAYBACK, 19, 19, 799)
    assert plan.arguments()[-4:] == [0, 8000, 800, 7200]
    stream = AudioStream(48000, True, plan, 1)
    assert stream.packets == {PLAYBACK: 6400, CAPTURE: 8000, FEEDBACK: 800}
    assert stream.silence_limit == 480 + 800 * 7 and not stream.first_free and not stream.open_end
    # The other orders of the four requests.
    for split, events in [
            ("OUT:0-7200,IN:800-8000", [(PLAYBACK, 1), (CAPTURE, 1), (PLAYBACK, 0), (CAPTURE, 0)]),
            ("IN:0-4000,OUT:0-8000", [(CAPTURE, 1), (PLAYBACK, 1), (CAPTURE, 0), (PLAYBACK, 0)]),
            ("OUT:0-6000,IN:2000-8000", [(PLAYBACK, 1), (CAPTURE, 1), (PLAYBACK, 0), (CAPTURE, 0)]),
            ("IN:0-6000,OUT:2000-8000", [(CAPTURE, 1), (PLAYBACK, 1), (CAPTURE, 0), (PLAYBACK, 0)])]:
        assert Schedule("IN:14,FB:42,OUT:70", 0, None, 1, split=split).interface_events() == events
    for split in ("IN:80-8000,OUT:800-7200", "IN:0-8000,OUT:804-7200", "IN:0-800,OUT:800-7200", "IN:0-8000,OUT:40-7200"):
        with pytest.raises(AssertionError):
            Schedule("IN:14,FB:42,OUT:70", 0, None, 1, split=split)
    with pytest.raises(AssertionError, match="without an omission"):
        Schedule("IN:14,FB:42,OUT:70", 0, "IN:4000:8", 1, split="IN:0-8000,OUT:800-7200")


@spec("S_CHK_BOUND")
def test_capture_that_starts_later_begins_at_a_recent_frame():
    def stream():
        plan = Schedule("IN:14,FB:42,OUT:70", 0, None, 1, split="OUT:0-7200,IN:800-8000")
        s = AudioStream(48000, True, plan, 1)
        s.start = 0
        s.count[PLAYBACK] = 800
        s.frames[PLAYBACK] = 4800
        return s

    s = stream()
    assert s.first_free and not s.open_end and s.silence_limit == 480
    s.record(800, 840, CAPTURE, bytes(192))
    s.record(801, 840, CAPTURE, pcm(4740))
    assert (s.silence, s.lost) == (6, 4740)
    s.record(802, 840, CAPTURE, pcm(4746))
    with pytest.raises(AssertionError, match="expected"):
        s.record(803, 840, CAPTURE, pcm(4758))
    # The device cannot hold more than 5 ms of audio: 280 frames at 48 kHz.
    s = stream()
    with pytest.raises(AssertionError, match="First frame 4500 at 800, after 4800 playback frames"):
        s.record(800, 840, CAPTURE, pcm(4500))
    # A frame that the host has not sent is an error.
    s = stream()
    with pytest.raises(AssertionError, match="IN ahead of OUT"):
        s.record(800, 840, CAPTURE, pcm(4800))


@spec("S_CHK_END")
def test_capture_that_stops_first_does_not_require_the_last_frames():
    plan = Schedule("IN:14,FB:42,OUT:70", 0, None, 1, split="IN:0-4000,OUT:0-8000")
    stream = AudioStream(48000, True, plan, 1)
    assert stream.open_end and stream.packets == {PLAYBACK: 8000, CAPTURE: 4000, FEEDBACK: 1000}
    stream.count.update(stream.packets)
    stream.frames.update({PLAYBACK: 48000, CAPTURE: 24000})
    stream.silence = 50
    stream.feedback[393216] = 1
    for ep in stream.offsets:
        stream.offsets[ep][840] = 1
    stream.finish(1)
    # Playback that stops first is not an open end: each frame must return.
    plan = Schedule("IN:14,FB:42,OUT:70", 0, None, 1, split="IN:0-8000,OUT:0-4000")
    stream = AudioStream(48000, True, plan, 1)
    assert not stream.open_end
    stream.count.update(stream.packets)
    stream.frames.update({PLAYBACK: 24000, CAPTURE: 48000})
    stream.silence, stream.tail = 50, 23956
    stream.feedback[393216] = 1
    for ep in stream.offsets:
        stream.offsets[ep][840] = 1
    with pytest.raises(AssertionError, match="Returned 23994 of 24000 playback frames"):
        stream.finish(1)


def tone(seconds=0.1, rate=48000, hz=(3000, 4000), level=1 << 29):
    """Frames of a sine on the first two channels, as unsigned 32-bit words."""
    return [tuple(round(level * math.sin(2 * math.pi * f * n / rate)) & 0xffffffff for f in hz) + (0,) * 6
            for n in range(int(seconds * rate))]


@spec("S_CHK_TONE")
def test_tone_check_accepts_a_continuous_tone_only():
    def measure(frames, rate=48000):
        meter = Tone(rate, (3000, 4000))
        for frame in frames:
            meter.frame(frame)
        return meter

    for rate in (44100, 48000, 192000):
        meter = measure(tone(rate=rate), rate)
        meter.check()
        # The first block starts in the middle of a period, thus it can have one crossing less.
        assert meter.blocks == 10 and meter.most == [30, 40] and meter.least in ([29, 39], [30, 40])
    with pytest.raises(AssertionError, match="No complete block"):
        measure(tone(0.005)).check()
    # 2 ms of silence in one block.
    frames = tone()
    frames[2000:2096] = [(0,) * 8] * 96
    with pytest.raises(AssertionError, match=r"Channel 0: 2[0-9]\.\.30 crossings in 10 ms, expected 30"):
        measure(frames).check()
    # The limit of this check: it cannot find a loss of a whole number of periods (here 2 ms).
    frames = tone(0.102)
    del frames[2000:2096]
    measure(frames).check()
    with pytest.raises(AssertionError, match="expected"):
        measure(tone(hz=(3200, 4000))).check()
    # The two channels are exchanged.
    with pytest.raises(AssertionError, match=r"Channel 0: (39|40)\.\.40 crossings in 10 ms, expected 30"):
        measure(tone(hz=(4000, 3000))).check()
    # The level falls to less than half in the second half of the tone.
    with pytest.raises(AssertionError, match="Channel 0: peak"):
        measure(tone(0.05) + tone(0.05, level=1 << 27)).check()
    with pytest.raises(AssertionError, match="peak"):
        measure(tone(level=3 << 23)).check()


@spec("S_CHK_TONE")
def test_tone_check_uses_the_capture_range_of_the_stream():
    plan = Schedule("IN:14,FB:42,OUT:70", 0, None, 1, split="IN:4000-8000,OUT:0-8000")
    stream = AudioStream(48000, False, plan, 1, analogue=True)
    stream.start = 0
    payload = lambda frames: b"".join(pack("<8I", *frame) for frame in frames)
    frames = tone(0.5)
    # Silence in the 50 ms after capture starts and in the last 20 ms is not measured.
    for index in range(4000):
        chunk = frames[index * 6:index * 6 + 6]
        measured = 4400 <= 4000 + index < 7840
        stream.record(4000 + index, 840, CAPTURE, payload(chunk if measured else [(0,) * 8] * 6))
    stream.tone.check()
    assert stream.tone.blocks == 43
    # An interface that is not set has no tone to check.
    plan = Schedule("IN:14,FB:42,OUT:70", 0, None, 1, split="OUT:0-8000")
    assert plan.interface_events() == [(PLAYBACK, 1), (PLAYBACK, 0)]
    assert AudioStream(48000, False, plan, 1, analogue=True).packets == {PLAYBACK: 8000, CAPTURE: 0, FEEDBACK: 1000}


def subslots(frame, count, subslot, bits=24):
    """Frames with samples of this size. Each byte is made here, not by the checker."""
    data = bytearray()
    for n in range(frame, frame + count):
        for ch in range(1, 9):
            value = (ch << 17 | n & 0x1ffff) if bits == 24 else (ch << 12 | n & 0xfff)
            # The most significant bytes of the sample, as the device sends them.
            shift = 8 * subslot - bits
            data += (value << shift if shift >= 0 else value >> -shift).to_bytes(subslot, "little")
    return bytes(data)


@pytest.mark.parametrize("alternates, sizes, bits", [
    pytest.param((3, 3), (3, 3), 24, id="packed-24-bit"),
    pytest.param((2, 2), (2, 2), 16, id="16-bit"),
    pytest.param((3, 1), (3, 4), 24, id="packed-playback"),
    pytest.param((2, 3), (2, 3), 16, id="16-bit-playback"),
])
@spec("S_CHK_FORMAT")
def test_format_check_reads_each_subslot_size(alternates, sizes, bits):
    def stream():
        s = AudioStream(48000, True, alternates=alternates)
        s.record(0, 840, PLAYBACK, subslots(0, 6, sizes[0], bits))
        return s

    s = stream()
    # The 12-bit frame counter of a 16-bit stream wraps at frame 4096.
    for tick in range(1, 700):
        s.record(tick, 840, PLAYBACK, subslots(tick * 6, 6, sizes[0], bits))
        s.record(tick, 120, CAPTURE, subslots(tick * 6 - 6, 6, sizes[1], bits))
    assert s.frames == {PLAYBACK: 4200, CAPTURE: 4194}
    # One incorrect bit in the last byte of one sample, in each direction.
    for ep, size in zip((PLAYBACK, CAPTURE), sizes):
        payload = bytearray(subslots(6 if ep == PLAYBACK else 0, 6, size, bits))
        payload[5 * size - 1] ^= 0x10
        with pytest.raises(AssertionError, match="channel 5: expected"):
            stream().record(1, 480, ep, bytes(payload))
    # A packet with the subslot size of a different alternate setting.
    other = 4 if sizes[0] != 4 else 3
    with pytest.raises(AssertionError):
        stream().record(1, 480, PLAYBACK, subslots(6, 6, other, bits))
    # A 24-bit signal in a stream that has 16-bit samples in one direction.
    if bits == 16:
        with pytest.raises(AssertionError, match="expected"):
            stream().record(1, 480, PLAYBACK, subslots(6, 6, sizes[0], 24))


@spec("S_CHK_FORMAT")
def test_format_check_requires_the_alternate_setting_of_each_stream(tmp_path):
    """The requests of a trace must select the alternate settings of the test."""
    crc = b"\x00\x00"

    def control(lines, setup, data=None):
        token = lambda pid: bytes([pid, 1, 0])
        direction_in = bool(setup[0] & 0x80)
        lines += [token(0x2d), bytes([0xc3]) + setup + crc, b"\xd2"]
        if data is not None:
            lines += [token(0x69 if direction_in else 0xe1), bytes([0x4b]) + data + crc, b"\xd2"]
        lines += [token(0xe1 if direction_in and data is not None else 0x69), bytes([0x4b]) + crc, b"\xd2"]

    def trace(playback, capture):
        lines = [bytes([0xa5, 0, 0]), bytes([0x2d, 0, 0]), b"\xc3\x00\x05\x01\x00\x00\x00\x00\x00" + crc, b"\xd2",
                 bytes([0x69, 0, 0]), bytes([0x4b]) + crc, b"\xd2"]
        rate = (48000).to_bytes(4, "little")
        control(lines, b"\x21\x01\x00\x01\x00\x29\x04\x00", rate)
        control(lines, b"\xa1\x01\x00\x01\x00\x29\x04\x00", rate)
        # A request to the mixer unit is not a stream request.
        control(lines, b"\x21\x01\x40\x01\x00\x3c\x02\x00", b"\x00\x00")
        for interface, alt in ((2, capture), (1, playback), (1, 0), (2, 0)):
            control(lines, bytes([1, 11, alt, 0, interface, 0, 0, 0]))
        path = tmp_path / f"{playback}{capture}.tsv"
        rows = ["0\t0\t0\t262144\t"] + [f"{i}\t0\t0\t0\t{line.hex()}" for i, line in enumerate(lines, 1)]
        path.write_text("\n".join(rows) + "\n")
        return path

    with pytest.raises(AssertionError, match=r"\(2, 1\), \[\(2, 3\)\]"):
        check_trace(trace(1, 1), "loopback", [48000], 0.001, formats=[(3, 3)])
    with pytest.raises(AssertionError, match=r"\(1, 2\), \[\(1, 3\)\]"):
        check_trace(trace(2, 3), "loopback", [48000], 0.001, formats=[(3, 3)])
    # With the correct requests, the first fault is the stream without transactions.
    with pytest.raises(AssertionError, match=r"^\(1, 0\)$"):
        check_trace(trace(3, 3), "loopback", [48000], 0.001, formats=[(3, 3)])


def midi_data(pid, *events):
    return bytes([pid]) + b"".join(events) + b"\x00\x00"


@spec("S_CHK_MIDI")
def test_midi_check_requires_each_event_one_time_and_in_sequence():
    from .midi import MidiTraffic, event

    ack, nak = b"\xd2", b"\x5a"
    out = lambda k: event(9, 0x90, k)
    into = lambda k: event(8, 0x80, k)

    def traffic():
        m = MidiTraffic()
        m.out(midi_data(0xc3, out(0)), ack, 600, "SOF", True)
        m.out(midi_data(0x4b, out(1)), nak, 900, "audio OUT", True)  # The device did not accept this packet.
        m.out(midi_data(0x4b, out(1)), ack, 600, "SOF", True)
        # Events from the start of the boards, then two packets of the sequence.
        m.into(midi_data(0xc3, b"\x0f\xfe\x00\x00", into(0)), ack, 1200, "audio IN", True)
        m.into(midi_data(0x4b, into(1), into(2)), ack, 3000, "feedback", False)
        return m

    m = traffic()
    m.finish()
    assert (m.sent, m.received, m.before_first, m.naks["OUT"], m.longest) == (2, 3, 1, 1, 8)
    assert m.after["OUT"] == {"SOF": 2} and m.after["IN"] == {"audio IN": 1, "feedback": 1}
    # An event two times, an event that is missing, and a different byte.
    with pytest.raises(AssertionError, match="MIDI OUT event 2"):
        traffic().out(midi_data(0xc3, out(1)), ack, 600, "SOF", True)
    with pytest.raises(AssertionError, match="MIDI IN event 3"):
        traffic().into(midi_data(0xc3, into(4)), ack, 600, "SOF", True)
    with pytest.raises(AssertionError, match="MIDI IN event 3"):
        traffic().into(midi_data(0xc3, into(3)[:3] + b"\x7f"), ack, 600, "SOF", True)
    # The same data PID two times, a length that is not a number of events, and a packet that is too long.
    with pytest.raises(AssertionError, match="two packets with DATA1"):
        traffic().out(midi_data(0x4b, out(2)), ack, 600, "SOF", True)
    with pytest.raises(AssertionError, match="MIDI IN packet of 5 bytes"):
        traffic().into(midi_data(0xc3, into(3), b"\x08"), ack, 600, "SOF", True)
    with pytest.raises(AssertionError, match="MIDI IN packet of 516 bytes"):
        traffic().into(midi_data(0xc3, *(into(k) for k in range(3, 132))), ack, 600, "SOF", True)
    # More than eight events before the sequence, and no event in one direction.
    with pytest.raises(AssertionError, match="before the sequence"):
        MidiTraffic().into(midi_data(0xc3, *[b"\x0f\xfe\x00\x00"] * 9), ack, 600, "SOF", True)
    m = MidiTraffic()
    m.out(midi_data(0xc3, out(0)), ack, 600, "SOF", True)
    with pytest.raises(AssertionError, match="0 from the device"):
        m.finish()


@spec("S_CHK_MIDI")
def test_midi_check_of_absent_events_packets_and_table():
    from .midi import MESSAGE_EVENTS, MidiTraffic, event

    ack = b"\xd2"
    into = lambda k: event(8, 0x80, k)

    def traffic(*packets, max_lost=3):
        m = MidiTraffic(max_lost=max_lost)
        for i, events in enumerate(packets):
            m.into(midi_data(0x4b if i % 2 else 0xc3, *(into(k) for k in events)), ack, 600, "SOF", True)
        return m

    m = traffic([0, 1], [5, 6])
    assert (m.received, m.lost, m.gaps, m.next) == (4, 3, 1, 7)
    with pytest.raises(AssertionError, match="MIDI IN event 2"):
        traffic([0, 1], [6])  # One more than the number.
    with pytest.raises(AssertionError, match="second position"):
        traffic([0, 1], [3], [5])
    with pytest.raises(AssertionError, match="MIDI IN event 4"):
        traffic([0, 1], [3], [2])
    with pytest.raises(AssertionError, match="MIDI IN event 2"):
        traffic([0, 1], [3], max_lost=0)

    m = MidiTraffic(pattern="messages", out_events=5)
    table = MESSAGE_EVENTS * 2
    m.out(midi_data(0xc3, *table[:5]), ack, 600, "SOF", True)
    m.out(midi_data(0x4b, *table[5:10]), ack, 600, "SOF", True)
    m.into(midi_data(0xc3, *table[:50]), ack, 600, "SOF", True)
    assert (m.sent, m.received) == (10, 50)
    with pytest.raises(AssertionError, match="MIDI OUT packet of 4 bytes"):
        m.out(midi_data(0xc3, table[10]), ack, 600, "SOF", True)
    with pytest.raises(AssertionError, match="MIDI OUT event 11"):
        m.out(midi_data(0x4b, table[10], *table[12:16]), ack, 600, "SOF", True)
    with pytest.raises(AssertionError, match="MIDI IN event 50"):
        m.into(midi_data(0x4b, table[51]), ack, 600, "SOF", True)

    m = MidiTraffic(pattern="dense")
    m.into(midi_data(0xc3, *(bytes([0x0d, 0xd0, k & 127, 0]) for k in range(100))), ack, 600, "SOF", True)
    m.into(midi_data(0x4b, *(bytes([0x0d, 0xd0, k & 127, 0]) for k in range(100, 130))), ack, 600, "SOF", True)
    with pytest.raises(AssertionError, match="MIDI IN event 130"):
        m.into(midi_data(0xc3, bytes([0x0d, 0xd0, 3, 0])), ack, 600, "SOF", True)


@spec("S_CHK_MIDI_TABLE")
def test_midi_conversion_and_tables():
    from .midi import HEADER, MESSAGE_EVENTS, bytes_from_events, events_from_bytes, tables_header

    examples = {
        "903c40": ["09903c40"], "803c00": ["08803c00"], "a10203": ["0aa10203"], "b20740": ["0bb20740"],
        "c305": ["0cc30500"], "d406": ["0dd40600"], "e50040": ["0ee50040"],
        "f123": ["02f12300"], "f21122": ["03f21122"], "f305": ["02f30500"], "f6": ["05f60000"],
        "f8": ["0ff80000"], "fe": ["0ffe0000"],
        "f0f7": ["06f0f700"], "f001f7": ["07f001f7"], "f00102f7": ["04f00102", "05f70000"],
        "f0010203f7": ["04f00102", "0603f700"], "f001020304f7": ["04f00102", "070304f7"],
    }
    for serial, events in examples.items():
        got = events_from_bytes(bytes.fromhex(serial))
        assert [e.hex() for e in got] == events, serial
        assert bytes_from_events(got).hex() == serial
    # Running status, and a real-time byte in a message: the event of that byte is first.
    assert [e.hex() for e in events_from_bytes(bytes.fromhex("903c403e41"))] == ["09903c40", "09903e41"]
    assert [e.hex() for e in events_from_bytes(bytes.fromhex("903cf840"))] == ["0ff80000", "09903c40"]
    assert [e.hex() for e in events_from_bytes(bytes.fromhex("f001f8f7"))] == ["0ff80000", "07f001f7"]
    # A different event at each position, also from the end of the table to its start.
    assert all(a != b for a, b in zip(MESSAGE_EVENTS, MESSAGE_EVENTS[1:] + MESSAGE_EVENTS[:1]))
    assert {e[0] for e in MESSAGE_EVENTS} == set(range(2, 16))
    assert HEADER.read_text() == tables_header(), "Make the tables again: cd tests && python -m uac2.midi"
