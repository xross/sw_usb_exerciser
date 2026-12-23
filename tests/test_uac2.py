"""The caller reserves both adapters and supplies the two images."""
import os
from pathlib import Path

import Pyxrun

from uac2_trace import Schedule, check_trace
from report import configuration, publish


def test_uac2(tmp_path):
    host = os.environ["XUH_HOST_ADAPTER"]
    device = os.environ["XUH_DEVICE_ADAPTER"]
    mode = os.environ["XUH_AUDIO_MODE"]
    rates = [int(r) for r in os.getenv("XUH_AUDIO_RATES", "48000").split(",")]
    seconds = int(os.getenv("XUH_AUDIO_SECONDS", "2"))
    assert 1 <= len(rates) <= 32 and 1 <= seconds <= 600
    assert set(rates) <= {44100, 48000, 88200, 96000, 176400, 192000}
    order = os.getenv("XUH_AUDIO_SCHEDULE")
    jitter = int(os.getenv("XUH_AUDIO_JITTER_US", "0"))
    skip = os.getenv("XUH_AUDIO_SKIP")
    assert order or not (jitter or skip), "Set XUH_AUDIO_SCHEDULE for jitter or missed transactions"
    seed = int(os.getenv("XUH_AUDIO_SEED", "1"))
    recovery = int(os.getenv("XUH_AUDIO_RECOVERY", "0"))
    assert recovery in (0, 1) and (not recovery or (skip and mode == "loopback" and "BEAGLE_SERIAL" in os.environ))
    prime = int(os.getenv("XUH_AUDIO_PRIME", "0"))
    assert order or not prime
    schedule = Schedule(order, jitter, skip, seconds, seed, recovery, prime) if order else None
    args = schedule.arguments() if schedule else []
    timeout = 15 + len(rates) * (seconds + 1)
    assert host and device and host != device
    assert mode in ("duplex", "loopback")
    host_xe = Path(__file__).resolve().parents[1] / "app_xuh_uac2/bin/app_xuh_uac2.xe"
    device_xe = Path(os.environ["XUH_DEVICE_XE"])
    assert host_xe.is_file() and device_xe.is_file()

    def run_host():
        marker = f"PASS: UAC2 {mode} {rates[0]} Hz, {len(rates)} streams, {seconds} s each"
        return Pyxrun.run(host_xe, adapter_id=host, timeout=timeout,
                          appargs=[seconds, *args, *rates],
                          log_path=tmp_path / "host.log",
                          until=marker)

    root = Path(os.getenv("XUH_REPORT_DIR", "reports"))
    config = configuration(rates, seconds, mode, order, jitter, seed, skip, (host_xe, device_xe))
    error = None
    try:
        with Pyxrun.Session(device_xe, device, timeout=timeout):
            if "BEAGLE_SERIAL" not in os.environ:
                assert run_host(), "Host did not report PASS"
                return
            from beagle_capture import capture

            trace = tmp_path / "beagle.tsv"
            print(f"Beagle trace: {trace}")
            serial = int(os.environ["BEAGLE_SERIAL"].replace("-", ""))
            passed = capture(serial, trace, run_host)
        check_trace(trace, mode, rates, seconds, schedule)
        assert passed, "Host did not report PASS"
    except BaseException as exc:
        error = str(exc) or type(exc).__name__
        raise
    finally:
        publish(tmp_path, root, config, schedule, error)
