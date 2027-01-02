"""Run one host enumeration against the device and publish its session report."""
import os
from pathlib import Path
import re

from common.session import run_pair
from .latency import check_recovery
from .midi import PATTERNS, MidiTraffic
from .report import BUILDS, configuration, publish
from .trace import FORMATS, Schedule, check_trace, microframes


def bench(build):
    """The variables that a session with this device build requires."""
    return ("XUH_HOST_ADAPTER", "XUH_DEVICE_ADAPTER", BUILDS[build][0], "BEAGLE_SERIAL")

# One entry per published session, for the test report.
history = []


def run(tmp_path, mode, rates, seconds=2, order=None, jitter=0, skip=None, seed=1,
        recovery=0, prime=0, keep_trace=True, repeat=1, end=0, split=None, formats=None, build=None,
        mixer=False, latency_limit=None, channels=8, controls=None, midi=False):
    """The caller reserves both adapters and supplies the two images.

    The host runs the list of rates ``repeat`` times in one enumeration.
    ``formats`` gives the alternate settings of playback and capture: one
    pair for all streams, or one pair for each rate. With ``mixer`` the host
    sets the mixer loop of the device and measures it across the streams.
    ``channels`` is the channel count of the device build, in each direction.
    ``controls`` is a list of ``trace.Control``: volume and mute requests that
    the host sends in the stream, in the order of their microframes.
    With ``midi`` the host application also has MIDI traffic in the two
    directions, from before the first stream to after the last one. It can
    be a dictionary with values of the MIDI plan of midi_link.h:
    ``out_events``, ``out_period``, ``in_period``, ``hold`` (the time in ms
    at which the host stops its MIDI IN tokens, and for how many ms) and
    ``pattern``.
    """
    assert 1 <= len(rates) <= 32 and 1 <= repeat and len(rates) * repeat <= 1024 and 0.1 <= seconds <= 600
    assert set(rates) <= {16000, 32000, 44100, 48000, 88200, 96000, 176400, 192000}
    assert order or not (jitter or skip or split), "Set a schedule for jitter, missed transactions or split interfaces"
    assert recovery in (0, 1) and (not recovery or (skip and mode == "loopback" and "BEAGLE_SERIAL" in os.environ))
    assert order or not prime
    schedule = Schedule(order, jitter, skip, seconds, seed, recovery, prime, end, split) if order else None
    args = schedule.arguments() if schedule else []
    ms = microframes(seconds) // 8
    if formats and isinstance(formats[0], int):
        formats = [formats] * len(rates)
    assert not formats or (len(formats) == len(rates) and all(
        len(pair) == 2 and set(pair) <= FORMATS.keys() for pair in formats))
    base = [f"{rate}:{playback}:{capture}" for rate, (playback, capture) in zip(rates, formats)] if formats else rates
    rates, formats = rates * repeat, formats and [tuple(pair) for pair in formats] * repeat
    timeout = 15 + len(rates) * (seconds + 1)
    assert mode in ("duplex", "loopback", "analogue")
    assert mode == "analogue" or not schedule or all(schedule.last[ep] for ep in schedule.last), (
        "Only the analogue test can check a stream with one interface")
    assert not mixer or (mode == "analogue" and len(set(rates)) == 1), (
        "The mixer loop requires the analogue test and one sample rate")
    assert not midi or mode == "loopback", "The MIDI host application has the loopback check"
    app = "app_xuh_uac2_analogue" if mode == "analogue" else "app_xuh_uac2_midi" if midi else "app_xuh_uac2"
    host_xe = Path(__file__).resolve().parents[2] / app / "bin" / f"{app}.xe"
    build = build or ("analogue" if mode == "analogue" else "midi" if midi else "reference")
    device_xe = Path(os.environ[BUILDS[build][0]])
    marker = f"PASS: UAC2 {mode} {rates[0]} Hz, {len(rates)} streams, {ms} ms each"
    assert not controls or (schedule and mode == "loopback" and len(rates) == 1 and not formats), (
        "Control requests require a schedule and one loopback stream in the default format")
    assert not controls or [c.at for c in controls] == sorted(c.at for c in controls)
    arguments = [ms, repeat, *(["mixer"] if mixer else []), *args, *base, *(c.argument() for c in controls or [])]
    traffic = None
    if midi:
        plan = dict(out_events=1, out_period=9, in_period=11, hold=(0, 0), pattern="notes")
        if midi is not True:
            assert midi.keys() <= plan.keys(), midi
            plan.update(midi)
        hold_at, hold_length = plan["hold"]
        arguments.append(f"midi={plan['out_events']}:{plan['out_period']}:{plan['in_period']}:{hold_at}:"
                         f"{hold_length}:{PATTERNS[plan['pattern']]}")
        # The serial input of the device has 1010 messages in each second.
        traffic = MidiTraffic(pattern=plan["pattern"], out_events=plan["out_events"],
                              max_lost=hold_length + hold_length // 64 + 2 if hold_length else 0)
        # The device sends the bytes that it has after the last stream.
        timeout += 4

    root = Path(os.getenv("XUH_REPORT_DIR", "reports"))
    config = configuration(rates, seconds, mode, order, jitter, seed, skip, (host_xe, device_xe), split,
                           formats, build, mixer, channels)
    trace = tmp_path / "beagle.tsv"
    error = None
    try:
        try:
            run_pair(tmp_path, host_xe, device_xe, arguments, marker, timeout,
                     lambda path: check_trace(path, mode, rates, seconds, schedule, formats, mixer, config["latency"],
                                              channels, controls, traffic))
        finally:
            if traffic:
                config["midi"] = traffic.summary()
        if latency_limit is not None:
            config["latencyLimit"] = latency_limit
            assert len(config["latency"]) == 1
            check_recovery(config["latency"][0], latency_limit)
    except BaseException as exc:
        error = str(exc) or type(exc).__name__
        raise
    finally:
        summary = publish(tmp_path, root, config, schedule, error)
        test = os.getenv("PYTEST_CURRENT_TEST", "").split(" (")[0].split("::", 1)[-1]
        history.append(dict(summary, test=test))
        if not keep_trace:
            trace.unlink(missing_ok=True)  # The report keeps a compressed copy.


def evidence(sessions, url=None):
    """reStructuredText for the test report: the run, then one row per session.

    The report includes the text before and after the marker in two places.
    """
    marker = "\n.. hardware-sessions\n\n"
    if not sessions:
        return ("No hardware session ran in this build. The test cases that require the\n"
                "test bench are reported as skipped.\n" + marker + "There are no hardware sessions.\n")

    def total(pattern, log):
        found = re.findall(pattern, log)
        return f"{sum(map(int, found)):,}" if found else "—"

    def literal(text):
        return f"``{str(text).replace('`', chr(39)).strip() or 'unknown'}``"

    def firmware(build):
        # Each device build is a different image.
        return ", ".join(literal(name) for name in dict.fromkeys(
            s["firmware"] for s in sessions if s.get("build", "reference") == build))

    first = sessions[0]
    lines = [f":{title}: {firmware(build)}" for build, (_, _, title) in BUILDS.items() if firmware(build)]
    lines += [f":Host firmware: {literal(first['revision'])}",
             f":XTC Tools: {literal(first['toolchain'])}",
             f":Sessions: {len(sessions)}, from {first['date']} to {sessions[-1]['date']} (UTC)",
             "",
             marker.strip("\n"),
             "",
             ".. list-table:: Hardware sessions",
             "   :header-rows: 1",
             "   :widths: 34 8 22 12 12 12",
             "",
             "   * - Test case",
             "     - Result",
             "     - Session report",
             "     - Frames verified",
             "     - Frames lost",
             "     - Silent frames"]
    for s in sessions:
        log = s.get("host", "")
        link = f"`{s['id']} <{url.rstrip('/')}/{s['id']}/index.html>`__" if url else literal(s["id"])
        lines += [f"   * - ``{s['test']}``",
                  f"     - {s['result']}",
                  f"     - {link}",
                  # The host counts all returned frames. Only a pass shows that they are correct.
                  f"     - {total(r'Loopback frames (\d+)', log) if s['result'] == 'PASS' else '—'}",
                  f"     - {total(r'Recovery: (\d+) lost', log)}",
                  f"     - {total(r'Recovery: \d+ lost frames, (\d+) silent', log)}"]
    return "\n".join(lines) + "\n"
