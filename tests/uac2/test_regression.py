"""The hardware regression specified in doc/rst/testplan.rst.

Each test case is one enumeration on the test bench. The test plan selects
the sample rates. Without the test bench every case is skipped.
"""
import pytest

from .trace import Control

FIXED = "IN:14,FB:42,OUT:70"
spec = pytest.mark.testplan


@spec("S_LOOPBACK")
def test_loopback(uac2, rate):
    uac2([rate])


@spec("S_SOAK")
def test_soak(uac2, rate):
    uac2([rate], seconds=60)


@spec("S_RESTART")
def test_restart(uac2):
    uac2([44100, 44100, 48000, 48000, 88200, 96000, 176400, 192000, 44100])


@spec("S_CYCLING")
def test_restart_cycling(uac2):
    # 120 streams: 30 restarts at the same rate and 89 rate changes.
    uac2([44100, 44100, 48000, 96000, 96000, 192000, 176400, 88200], seconds=0.25, repeat=15)


@pytest.mark.parametrize("order", [
    pytest.param(FIXED, id="in-first"),
    pytest.param("OUT:14,FB:42,IN:70", id="out-first"),
])
@spec("S_ORDER")
def test_token_order_and_jitter(uac2, rate, order):
    uac2([rate], seconds=1, order=order, jitter=4)


# Each interface is active in its own range of microframes of a stream of 8000.
@pytest.mark.parametrize("split", [
    pytest.param("IN:0-8000,OUT:800-7200", id="capture-first"),
    pytest.param("IN:0-8000,OUT:80-7200", id="capture-first-10ms"),
    pytest.param("OUT:0-7200,IN:800-8000", id="playback-first"),
    pytest.param("OUT:0-7200,IN:80-8000", id="playback-first-10ms"),
    pytest.param("IN:0-4000,OUT:0-8000", id="capture-stops-first"),
    pytest.param("IN:0-8000,OUT:0-4000", id="playback-stops-first"),
    pytest.param("IN:0-6000,OUT:2000-8000", id="capture-then-playback"),
    pytest.param("OUT:0-6000,IN:2000-8000", id="playback-then-capture"),
])
@spec("S_SPLIT")
def test_independent_interfaces(uac2, rate, split):
    uac2([rate, rate], seconds=1, order=FIXED, split=split)


# The audio of each direction through the analogue connections of the two boards.
@pytest.mark.parametrize("split", [
    pytest.param("OUT:0-8000", id="playback-only"),
    pytest.param("IN:0-8000", id="capture-only"),
    pytest.param("OUT:0-8000,IN:4000-8000", id="capture-starts"),
    pytest.param("IN:0-8000,OUT:4000-8000", id="playback-starts"),
    pytest.param("OUT:0-8000,IN:0-4000", id="capture-stops"),
    pytest.param("IN:0-8000,OUT:0-4000", id="playback-stops"),
])
@spec("S_SOLO")
def test_single_direction_audio(analogue, rate, split):
    analogue([rate, rate], seconds=1, order=FIXED, split=split)


# A tone through the mixer of the device, from its first analogue input to
# its first analogue output, while the interfaces start and stop.
@pytest.mark.parametrize("split", [
    pytest.param("OUT:0-8000", id="playback-only"),
    pytest.param("IN:0-8000", id="capture-only"),
    pytest.param("IN:0-8000,OUT:0-8000", id="playback-and-capture"),
    pytest.param("OUT:0-8000,IN:4000-8000", id="capture-starts"),
    pytest.param("IN:0-8000,OUT:4000-8000", id="playback-starts"),
    pytest.param("OUT:0-8000,IN:0-4000", id="capture-stops"),
    pytest.param("IN:0-8000,OUT:0-4000", id="playback-stops"),
])
@spec("S_MIXER")
def test_mixer_loop_continues(mixer, rate, split):
    mixer([rate, rate], seconds=1, order=FIXED, split=split)


# Alternate settings of playback and capture. 1: 24 bits in four bytes,
# 2: 16 bits in two bytes, 3: 24 bits in three bytes.
@pytest.mark.parametrize("alternates", [
    pytest.param((3, 3), id="packed-24-bit"),
    pytest.param((2, 2), id="16-bit"),
    pytest.param((3, 1), id="packed-playback"),
    pytest.param((1, 3), id="packed-capture"),
])
@spec("S_FORMAT")
def test_stream_format(uac2_formats, rate, alternates):
    uac2_formats([rate], seconds=1, formats=alternates)


@spec("S_FORMAT_CHANGE")
def test_stream_format_change(uac2_formats, rate):
    # Each stream has a different format from the stream before it, in each direction.
    sequence = [(1, 1), (3, 3), (2, 2), (3, 1), (1, 3), (2, 3), (3, 2), (1, 1)]
    uac2_formats([rate] * len(sequence), seconds=0.25, formats=sequence)


# Late initial capture is a separate test. Prime the profiles that start late.
@pytest.mark.parametrize("profile, prime", [
    pytest.param("extreme", 0, id="extreme", marks=spec("S_EXTREME")),
    pytest.param("move-in", 0, id="move-in", marks=spec("S_MOVE")),
    pytest.param("move-out", 0, id="move-out", marks=spec("S_MOVE")),
    pytest.param("move-fb", 0, id="move-fb", marks=spec("S_MOVE")),
    pytest.param("random", 80, id="random", marks=spec("S_RANDOM")),
    pytest.param("sweep", 80, id="sweep", marks=spec("S_POSITION")),
])
def test_timing_profile(uac2, rate, profile, prime):
    uac2([rate], seconds=1, order=profile, prime=prime)


@spec("S_LATE_IN")
def test_late_capture(uac2, rate):
    uac2([rate], seconds=1, order=FIXED, skip="IN:0:16", recovery=1)


@pytest.mark.parametrize("endpoint", [
    pytest.param("IN", marks=spec("S_IN_GAP")),
    pytest.param("OUT", marks=spec("S_OUT_GAP")),
])
def test_single_gap(uac2, rate, endpoint):
    uac2([rate], seconds=1, order=FIXED, skip=f"{endpoint}:4000:64", recovery=1)


@spec("S_IN_SWEEP")
def test_in_gap_sweep(uac2, rate):
    uac2([rate], seconds=5, order=FIXED, skip="IN:sweep", recovery=1)


@spec("S_IN_OVERFLOW")
def test_capture_overflow(uac2, rate):
    # Resumes are 301 microframes apart, so the 87-position token sweep
    # visits every offset before it repeats a resume position.
    uac2([rate], seconds=5, order="sweep", prime=80, skip="IN:overflow", recovery=1)


@spec("S_OUT_SWEEP")
def test_out_gap_sweep(uac2, rate):
    uac2([rate], seconds=5, order=FIXED, skip="OUT:sweep", recovery=1)


@pytest.mark.parametrize("endpoint", ["IN", "OUT"])
@spec("S_LATENCY")
def test_latency_after_recovery(uac2, rate, endpoint, latency_limit):
    uac2([rate], seconds=5, order=FIXED, skip=f"{endpoint}:sweep", recovery=1, latency_limit=latency_limit)


@spec("S_FB_SWEEP")
def test_feedback_gap_sweep(uac2, rate):
    uac2([rate], seconds=20, order=FIXED, skip="FB:sweep")


@pytest.mark.parametrize("gaps", [
    pytest.param("IN:4000:64+OUT:4000:64", id="same"),
    pytest.param("IN:4000:64+OUT:4024:16", id="out-inside"),
    pytest.param("OUT:4000:64+IN:4024:16", id="in-inside"),
    pytest.param("IN:4000:64+OUT:4032:64", id="out-later"),
    pytest.param("OUT:4000:64+IN:4032:64", id="in-later"),
    pytest.param("IN:4000:8+OUT:4008:8", id="adjacent"),
])
@spec("S_BOTH_GAPS")
def test_in_and_out_gaps(uac2, rate, gaps):
    uac2([rate], seconds=1, order=FIXED, skip=gaps, recovery=1)


# Each stream is 2000 microframes. Playback stops at microframe 1920.
@pytest.mark.parametrize("gap", [
    pytest.param("IN:1936:64", id="in-to-end"),
    pytest.param("IN:1928:64", id="in-before-end"),
    pytest.param("IN:1840:64", id="in-before-playback-end"),
    pytest.param("OUT:1848:64", id="out-before-end"),
])
@spec("S_AFTER_GAP")
def test_restart_after_gap(uac2, rate, gap):
    uac2([rate] * 4, seconds=0.25, order=FIXED, skip=gap, recovery=1, end=1)


# The device build with two channels: 16 kHz to 192 kHz, and the alternate
# settings of the format tests. The sample rates are not those of the
# reference build, thus these tests do not use the rate of the test plan.
STEREO_RATES = [16000, 32000, 44100, 48000, 96000, 192000]
stereo_rate = pytest.mark.parametrize("stereo_rate", STEREO_RATES)


@pytest.mark.parametrize("alternates", [
    pytest.param((1, 1), id="24-bit"),
    pytest.param((3, 3), id="packed-24-bit"),
    pytest.param((2, 2), id="16-bit"),
    pytest.param((3, 1), id="packed-playback"),
    pytest.param((1, 3), id="packed-capture"),
])
@stereo_rate
@spec("S_STEREO")
def test_stereo_loopback(uac2_stereo, stereo_rate, alternates):
    uac2_stereo([stereo_rate], seconds=1, formats=alternates)


@spec("S_STEREO_RESTART")
def test_stereo_restart(uac2_stereo):
    # Each rate two times: a restart at the same rate, then a new rate.
    uac2_stereo([16000, 16000, 32000, 32000, 44100, 48000, 96000, 192000, 16000], seconds=0.5)


@pytest.mark.parametrize("profile, prime", [
    pytest.param("extreme", 0, id="extreme"),
    pytest.param("random", 80, id="random"),
    pytest.param("sweep", 80, id="sweep"),
])
@stereo_rate
@spec("S_STEREO_TIMING")
def test_stereo_timing_profile(uac2_stereo, stereo_rate, profile, prime):
    uac2_stereo([stereo_rate], seconds=1, order=profile, prime=prime)


@pytest.mark.parametrize("skip", [
    pytest.param("IN:0:16", id="late-capture"),
    pytest.param("IN:4000:64", id="in-gap"),
    pytest.param("OUT:4000:64", id="out-gap"),
])
@stereo_rate
@spec("S_STEREO_GAPS")
def test_stereo_single_gap(uac2_stereo, stereo_rate, skip):
    uac2_stereo([stereo_rate], seconds=1, order=FIXED, skip=skip, recovery=1)


@pytest.mark.parametrize("endpoint", ["IN", "OUT"])
@stereo_rate
@spec("S_STEREO_GAPS")
def test_stereo_gap_sweep(uac2_stereo, stereo_rate, endpoint):
    uac2_stereo([stereo_rate], seconds=5, order=FIXED, skip=f"{endpoint}:sweep", recovery=1)


# Volume and mute requests while the stream has traffic, 125 ms apart. Channel
# 0 is the master channel. The stream has 16000 microframes.
CONTROLS = {
    "volume-and-mute": [
        Control(2000, "OUT", 1, "volume", -6),
        Control(3000, "OUT", 2, "volume", -20),
        Control(4000, "OUT", 0, "volume", -10),
        Control(5000, "OUT", 1, "mute", 1),
        Control(6000, "OUT", 0, "mute", 1),
        Control(7000, "OUT", 0, "mute", 0),
        Control(8000, "IN", 1, "volume", -12),
        Control(9000, "IN", 0, "mute", 1),
        Control(10000, "IN", 0, "mute", 0),
        Control(11000, "OUT", 1, "mute", 0),
        Control(12000, "OUT", 0, "volume", 0),
        Control(13000, "IN", 2, "volume", None),
    ],
    "playback-volume-steps": [
        Control(2000 + 1000 * i, "OUT", 0, "volume", db)
        for i, db in enumerate([-1, -2, -3, -6, -12, -18, -24, -36, -48, -60, -30, 0])
    ],
    "capture-volume-steps": [
        Control(2000 + 1000 * i, "IN", 0, "volume", db)
        for i, db in enumerate([-1, -2, -3, -6, -12, -18, -24, -36, -48, -60, -30, 0])
    ],
}
controls = pytest.mark.parametrize("requests", [pytest.param(v, id=k) for k, v in CONTROLS.items()])


@controls
@spec("S_VOLUME")
def test_volume_requests(uac2, rate, requests):
    uac2([rate], seconds=2, order=FIXED, controls=requests)


@controls
@pytest.mark.parametrize("stereo_rate", [16000, 48000])
@spec("S_STEREO_VOLUME")
def test_stereo_volume_requests(uac2_stereo, stereo_rate, requests):
    uac2_stereo([stereo_rate], seconds=2, order=FIXED, controls=requests)


# The device builds with one channel and with three channels. With an odd
# channel count a packet can have an odd number of samples: its length is
# then not a whole number of words in the 16-bit and packed 24-bit formats.
ODD_RATES = [16000, 44100, 48000, 96000, 192000]
odd = lambda test: pytest.mark.parametrize("channels", [1, 3])(pytest.mark.parametrize("odd_rate", ODD_RATES)(test))


@pytest.mark.parametrize("alternates", [
    pytest.param((1, 1), id="24-bit"),
    pytest.param((3, 3), id="packed-24-bit"),
    pytest.param((2, 2), id="16-bit"),
    pytest.param((3, 1), id="packed-playback"),
    pytest.param((1, 3), id="packed-capture"),
    pytest.param((2, 1), id="16-bit-playback"),
    pytest.param((1, 2), id="16-bit-capture"),
])
@odd
@spec("S_ODD")
def test_odd_loopback(uac2_odd, channels, odd_rate, alternates):
    uac2_odd(channels, [odd_rate], seconds=1, formats=alternates)


@pytest.mark.parametrize("channels", [1, 3])
@spec("S_ODD_RESTART")
def test_odd_format_change(uac2_odd, channels):
    # Each stream has a different format from the stream before it, at 44.1 kHz: packets of five and six frames.
    sequence = [(1, 1), (3, 3), (2, 2), (3, 1), (1, 3), (2, 3), (3, 2), (1, 1)]
    uac2_odd(channels, [44100] * len(sequence), seconds=0.25, formats=sequence)


@pytest.mark.parametrize("skip", [
    pytest.param("IN:4000:64", id="in-gap"),
    pytest.param("OUT:4000:64", id="out-gap"),
    pytest.param("IN:sweep", id="in-sweep"),
    pytest.param("OUT:sweep", id="out-sweep"),
])
@pytest.mark.parametrize("channels", [1, 3])
@pytest.mark.parametrize("odd_rate", [44100, 48000, 192000])
@spec("S_ODD_GAPS")
def test_odd_gaps(uac2_odd, channels, odd_rate, skip):
    uac2_odd(channels, [odd_rate], seconds=5 if "sweep" in skip else 1, order=FIXED, skip=skip, recovery=1)


# The host moves bytes for these channel counts. At 192 kHz it must still
# send each transaction in its microframe.
@pytest.mark.parametrize("profile, prime", [
    pytest.param("extreme", 0, id="extreme"),
    pytest.param("move-out", 0, id="move-out"),
    pytest.param("random", 80, id="random"),
    pytest.param("sweep", 80, id="sweep"),
])
@pytest.mark.parametrize("channels", [1, 3])
@spec("S_ODD_TIMING")
def test_odd_timing_profile(uac2_odd, channels, profile, prime):
    uac2_odd(channels, [192000], seconds=1, order=profile, prime=prime)


# MIDI traffic in the two directions while the audio streams run. The device
# build has MIDI through its serial port, and two MIDI cables connect the
# boards. The host sends each MIDI OUT packet and each first MIDI IN token at
# a position in the microframe that changes with each packet.
@spec("S_MIDI_LOOPBACK")
def test_midi_loopback(uac2_midi, rate):
    uac2_midi([rate])


@pytest.mark.parametrize("profile, prime", [
    pytest.param("extreme", 0, id="extreme"),
    pytest.param("move-in", 0, id="move-in"),
    pytest.param("move-out", 0, id="move-out"),
    pytest.param("move-fb", 0, id="move-fb"),
    pytest.param("random", 80, id="random"),
    pytest.param("sweep", 80, id="sweep"),
])
@spec("S_MIDI_TIMING")
def test_midi_timing_profile(uac2_midi, rate, profile, prime):
    uac2_midi([rate], seconds=1, order=profile, prime=prime)


@spec("S_MIDI_RESTART")
def test_midi_restart(uac2_midi):
    uac2_midi([44100, 44100, 48000, 48000, 88200, 96000, 176400, 192000, 44100])


@pytest.mark.parametrize("skip", [
    pytest.param("IN:4000:64", id="in-gap"),
    pytest.param("OUT:4000:64", id="out-gap"),
    pytest.param("IN:4000:64+OUT:4024:16", id="both-gaps"),
])
@spec("S_MIDI_GAPS")
def test_midi_gaps(uac2_midi, rate, skip):
    uac2_midi([rate], seconds=1, order=FIXED, skip=skip, recovery=1)


@pytest.mark.parametrize("split", [
    pytest.param("IN:0-8000,OUT:800-7200", id="capture-first"),
    pytest.param("OUT:0-7200,IN:800-8000", id="playback-first"),
    pytest.param("IN:0-6000,OUT:2000-8000", id="capture-then-playback"),
])
@spec("S_MIDI_SPLIT")
def test_midi_independent_interfaces(uac2_midi, rate, split):
    uac2_midi([rate, rate], seconds=1, order=FIXED, split=split)


@spec("S_MIDI_VOLUME")
def test_midi_volume_requests(uac2_midi, rate):
    uac2_midi([rate], seconds=2, order=FIXED, controls=CONTROLS["volume-and-mute"])


# More MIDI OUT data than the serial output of the device can take: packets
# of 128 events with no time between them. The device must answer NAK and
# must send each byte.
@pytest.mark.parametrize("events", [128, 37])
@spec("S_MIDI_OUT_FLOW")
def test_midi_out_flow_control(uac2_midi, rate, events):
    uac2_midi([rate], midi=dict(out_events=events, out_period=1))


@spec("S_MIDI_OUT_FLOW")
def test_midi_out_flow_control_restart(uac2_midi):
    uac2_midi([44100, 48000, 88200, 96000, 176400, 192000, 44100], seconds=1,
              midi=dict(out_events=128, out_period=1))


# Each type of MIDI message in the two directions.
@pytest.mark.parametrize("events", [1, 5])
@spec("S_MIDI_MESSAGES")
def test_midi_messages(uac2_midi, rate, events):
    uac2_midi([rate], midi=dict(pattern="messages", out_events=events))


@spec("S_MIDI_MESSAGES")
def test_midi_messages_flow_control_restart(uac2_midi):
    uac2_midi([44100, 48000, 88200, 96000, 176400, 192000, 44100], seconds=1,
              midi=dict(pattern="messages", out_events=128, out_period=1))


# One event for each byte on the serial input of the device.
@spec("S_MIDI_DENSE")
def test_midi_dense_events(uac2_midi, rate):
    uac2_midi([rate], midi=dict(pattern="dense", in_period=3))


@pytest.mark.parametrize("profile, prime", [
    pytest.param("extreme", 0, id="extreme"),
    pytest.param("random", 80, id="random"),
])
@spec("S_MIDI_DENSE")
def test_midi_dense_events_timing(uac2_midi, rate, profile, prime):
    uac2_midi([rate], seconds=1, order=profile, prime=prime, midi=dict(pattern="dense", in_period=3))


@spec("S_MIDI_DENSE")
def test_midi_dense_events_restart(uac2_midi):
    uac2_midi([44100, 44100, 48000, 48000, 88200, 96000, 176400, 192000, 44100], seconds=1,
              midi=dict(pattern="dense", in_period=3))


# The host sends no MIDI IN token for a time. The device cannot keep all
# events, but the audio must not change and the events after must be correct.
@pytest.mark.parametrize("hold", [(500, 20), (500, 100), (500, 1000)], ids=["20ms", "100ms", "1s"])
@spec("S_MIDI_IN_HOLD")
def test_midi_in_hold(uac2_midi, rate, hold):
    uac2_midi([rate], seconds=2, midi=dict(hold=hold))


@spec("S_MIDI_IN_HOLD")
def test_midi_in_hold_with_out_flow_control(uac2_midi, rate):
    uac2_midi([rate], seconds=2, midi=dict(hold=(500, 300), out_events=128, out_period=1))
