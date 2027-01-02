"""Run one list of MIDI steps on the bench and give the results of the host and of the trace."""
from collections import namedtuple
import os
from pathlib import Path
import re

from common.archive import archive, revision
from common.session import run_pair
from .trace import bulk

HERE = Path(__file__).resolve().parent
# Each device build: the variable with its image and the variable that
# identifies it in the reports.
BUILDS = {
    "serial": ("XUH_MIDI_DEVICE_XE", "XUH_MIDI_DEVICE_REV"),
    "loop": ("XUH_MIDI_LOOP_DEVICE_XE", "XUH_MIDI_LOOP_DEVICE_REV"),
    "loop_fs": ("XUH_MIDI_LOOP_FS_DEVICE_XE", "XUH_MIDI_LOOP_FS_DEVICE_REV"),
    "serial_fs": ("XUH_MIDI_FS_DEVICE_XE", "XUH_MIDI_FS_DEVICE_REV"),
    "uac1": ("XUH_MIDI_UAC1_DEVICE_XE", "XUH_MIDI_UAC1_DEVICE_REV"),
    "uac1_sync": ("XUH_MIDI_UAC1_SYNC_DEVICE_XE", "XUH_MIDI_UAC1_SYNC_DEVICE_REV"),
}

Result = namedtuple("Result", "lines speed out_address in_address out_size in_size bus")
history = []


def bench(build):
    """The variables that a session with this device build requires."""
    return ("XUH_HOST_ADAPTER", "XUH_DEVICE_ADAPTER", BUILDS[build][0], "BEAGLE_SERIAL")


def packet(*events):
    """The out step for these USB MIDI events or other bytes."""
    return "out:" + b"".join(bytes(e) for e in events).hex()


def run(tmp_path, build, steps, verdict=None, timeout=60):
    """Do the steps in one enumeration, then call ``verdict`` with the result.

    ``lines`` has the result of each step from the host. ``bus`` has the
    transactions of the two MIDI endpoints from the analyser. ``verdict``
    raises AssertionError for a failure, which the session report records.
    """
    app = "app_xuh_midi"
    host_xe = Path(__file__).resolve().parents[2] / app / "bin" / f"{app}.xe"
    device_xe = Path(os.environ[BUILDS[build][0]])
    found = {}
    error = None
    config = dict(build=build, steps=steps, firmware=os.getenv(BUILDS[build][1], "unknown"),
                  revision=os.getenv("XUH_HOST_REV") or revision(),
                  toolchain=os.getenv("XMOS_TOOL_PATH", "unknown"))

    def check(trace):
        log = (tmp_path / "host.log").read_text(errors="replace")
        ends = re.search(r"MIDI: interface \d+, OUT ([0-9a-f]{2}) of (\d+) bytes, IN ([0-9a-f]{2}) of (\d+) bytes", log)
        assert ends, "The host did not find the MIDI endpoints"
        speed = re.search(r"speed (high|full)", log)[1]
        out_address, in_address = int(ends[1], 16), int(ends[3], 16)
        lines = [line for line in log.splitlines()
                 if line.startswith(("OUT ", "IN ", "ECHO ", "CTL ", "WAIT ", "MIDI ", "TRAFFIC "))]
        found["result"] = Result(lines, speed, out_address, in_address, int(ends[2]), int(ends[4]),
                                 bulk(trace, out_address, in_address))

    try:
        run_pair(tmp_path, host_xe, device_xe, steps, "DONE: MIDI", timeout, check)
        result = found["result"]
        print("\n".join(result.lines))
        if verdict:
            verdict(result)
        return result
    except BaseException as exc:
        error = str(exc) or type(exc).__name__
        raise
    finally:
        publish(tmp_path, config, error, found.get("result"))


def publish(tmp_path, config, error, result):
    root = Path(os.getenv("XUH_REPORT_DIR", "reports"))

    def index(trace, out, summary):
        if result:
            summary["bus"] = [[t.time, t.direction, t.data.hex() if t.data is not None else None, t.pid, t.handshake]
                              for t in result.bus[:4000]]

    summary = archive(tmp_path, root, config, error, HERE / "report.html", index)
    test = os.getenv("PYTEST_CURRENT_TEST", "").split(" (")[0].split("::", 1)[-1]
    history.append(dict(summary, test=test))
    return summary
