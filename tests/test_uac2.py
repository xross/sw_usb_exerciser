"""The caller reserves both adapters and supplies the two images."""
import os
from pathlib import Path

import Pyxrun

from uac2_trace import Schedule, check_trace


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
    schedule = Schedule(order, jitter, skip, seconds) if order else None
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

    # Run the device from RAM. Keep both reservations until the host has
    # checked all three streams and disabled both alternate settings.
    with Pyxrun.Session(device_xe, device, timeout=timeout):
        if "BEAGLE_SERIAL" not in os.environ:
            assert run_host()
            return
        from beagle_capture import capture

        trace = tmp_path / "beagle.tsv"
        print(f"Beagle trace: {trace}")
        serial = int(os.environ["BEAGLE_SERIAL"].replace("-", ""))
        passed = capture(serial, trace, run_host)
    # Even on a device failure, locate the first bad transaction on the bus.
    check_trace(trace, mode, rates, seconds, schedule)
    assert passed
