"""Archive a run, including failed and partial captures. No web service required."""
import argparse
import base64
from collections import Counter
from datetime import datetime, timezone
import gzip
from hashlib import sha256
from html import escape
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
from struct import iter_unpack, unpack
import sys
from uuid import uuid4

from uac2_trace import (ACK, CAPTURE, CHANNELS, DATA0, DATA1, FEEDBACK, FORMATS, IN, NAK, OUT, PERIOD,
                        PLAYBACK, SETUP, SOF, TAIL, Schedule, check_trace, microframes)

HERE = Path(__file__).resolve().parent
# Each device build: the variable with its image, the variable that identifies
# it in the reports, and its name in the test report.
BUILDS = {
    "reference": ("XUH_DEVICE_XE", "XUH_DEVICE_REV", "Device firmware"),
    # The analogue test uses a second host application and a device image without the digital return.
    "analogue": ("XUH_ANALOGUE_DEVICE_XE", "XUH_ANALOGUE_DEVICE_REV", "Device firmware, analogue check"),
    # The reference configuration with three alternate settings of each streaming interface.
    "formats": ("XUH_FORMAT_DEVICE_XE", "XUH_FORMAT_DEVICE_REV", "Device firmware, stream formats"),
    # The reference configuration with eight mixes, without the digital return.
    "mixer": ("XUH_MIXER_DEVICE_XE", "XUH_MIXER_DEVICE_REV", "Device firmware, mixer"),
}
LABEL = {CAPTURE: "IN", PLAYBACK: "OUT", FEEDBACK: "FB", 0: "Control"}
PID = {ACK: "ACK", DATA0: "DATA0", DATA1: "DATA1", SOF: "SOF", NAK: "NAK",
       SETUP: "SETUP", IN: "IN", OUT: "OUT", 0x1e: "STALL"}


def transactions(trace):
    """Group by token, retaining packet boundaries and analyser timestamps."""
    group = []
    with trace.open() as f:
        for line, row in enumerate(f, 1):
            try:
                time, _, status, events, raw = row.rstrip("\n").split("\t")
                pid = bytes.fromhex(raw)[0] if raw else None
                entry = (int(time), pid, raw, int(status), int(events))
            except (ValueError, IndexError):
                if group:
                    yield group
                raise ValueError(f"Incomplete trace at line {line}") from None
            if pid in (None, SOF, IN, OUT, SETUP) and group:
                yield group
                group = []
            group.append(entry)
    if group:
        yield group


def setup(data):
    if len(data) != 8:
        return "Malformed SETUP"
    kind, request, value, index, length = unpack("<BBHHH", data)
    if kind == 0x80 and request == 6:
        descriptor = {1: "device", 2: "configuration", 3: "string"}.get(value >> 8, hex(value))
        return f"GET_DESCRIPTOR · {descriptor} · {length} B"
    if kind in (0x21, 0xa1) and request == 1:
        # Units of the reference configuration.
        unit = {41: "clock 41", 51: "output channel map", 60: "mixer"}.get(index >> 8, f"unit {index >> 8}")
        return f"{'GET' if kind == 0xa1 else 'SET'} CUR · {unit}{f' · {value & 255}' if index >> 8 != 41 else ''}"
    if kind == 1 and request == 11:
        return f"SET_INTERFACE · {index} · alt {value}"
    name = {5: "SET_ADDRESS", 9: "SET_CONFIGURATION"}.get(request, f"Request {request:#x}")
    return f"{name} · {value}"


def descriptors(data):
    while len(data) >= 2 and 2 <= data[0] <= len(data):
        d, data = data[:data[0]], data[data[0]:]
        if d[1] == 1 and len(d) >= 18:
            yield f"USB {d[3]:x}.{d[2]:02x} · {d[9]:02x}{d[8]:02x}:{d[11]:02x}{d[10]:02x} · bcdDevice {d[13]:02x}{d[12]:02x}"
        if d[1] == 2 and len(d) >= 9:
            yield f"Configuration {d[5]} · {d[4]} interfaces · {int.from_bytes(d[2:4], 'little')} B"
        if d[1] == 4 and len(d) >= 9:
            yield f"Interface {d[2]} · alt {d[3]} · class {d[5]:02x}/{d[6]:02x} · {d[4]} endpoints"
        if d[1] == 5 and len(d) >= 7:
            yield f"EP {d[2]:02x} · attributes {d[3]:02x} · max {int.from_bytes(d[4:6], 'little')} B · bInterval {d[6]}"


class GapMeasurements:
    """Measure every recovery even if the strict checker stopped at the first error."""

    def __init__(self, stream, schedule):
        self.stream = stream
        self.schedule = schedule
        self.expected = None
        self.case = None
        self.out = schedule.skip == PLAYBACK
        self.feedback = schedule.skip == FEEDBACK
        self.held = None
        stream["sweep"] = []
        stream["sweepEndpoint"] = LABEL[schedule.skip]

    def observe(self, tick, data):
        index = tick - self.stream["start"]
        at, length = self.schedule.window(index)
        if length and (not self.case or self.case["missed"] != length):
            self.case = dict(missed=length, tick=tick, lost=0, backward=0, corrupt=0, late=0, silent=0, events=[])
            if self.feedback:
                # The value the host uses during the gap, then the first two after it.
                self.case.update(held=self.held, values=[])
            self.stream["sweep"].append(self.case)
        if len(data) % 32 or not data:
            if self.case:
                self.case["corrupt"] += 1
            return
        for words in iter_unpack("<8I", data):
            if not any(words) and index >= self.schedule.seconds * 8000 - TAIL:
                continue  # Playback has stopped. The strict check covers the end of the stream.
            if not any(words) and (self.expected is None or self.out):
                # Startup silence, or underflow after missed OUT transactions.
                case = self.case
                if case and self.expected is not None:
                    case["silent"] += 1
                    case["mute"] = [case.get("mute", [tick])[0], tick]
                    if tick - case["tick"] >= case["missed"] + 40:
                        case["late"] += 1
                continue
            frame = (words[0] >> 8) & 0x1ffff
            if self.case:
                if any(word != (ch << 25 | frame << 8) for ch, word in enumerate(words, 1)):
                    self.case["corrupt"] += 1
                    continue
                delta = (frame - self.expected + 65536) % 131072 - 65536 if self.expected is not None else 0
                if delta:
                    self.case["lost"] += max(0, delta)
                    self.case["backward"] += max(0, -delta)
                    if tick - self.case["tick"] >= 40:
                        self.case["late"] += 1
                    if len(self.case["events"]) < 12:
                        self.case["events"].append([tick, delta])
            self.expected = (frame + 1) & 0x1ffff

    def poll(self, tick, value):
        if self.case and len(self.case["values"]) < 2:
            self.case["values"].append([tick, value])
        self.held = value


def index_trace(trace, out, summary, schedule):
    # Bound both the number of records in a browser page and the points per graph.
    folder = out / "trace"
    folder.mkdir()
    pages, rows, controls, streams = [], [], [], []
    summary.update(pages=pages, controls=controls, streams=streams, packets=0, naks=0,
                   descriptors=[], issues=[], sof=0)
    current = None
    alternates = {}  # Alternate setting of each interface.
    measurement = None
    request, descriptor = "", bytearray()
    tick, origin, sof = -1, None, 0
    last = {}
    pending_event = None
    step = max(1, microframes(summary["seconds"]) // 320)

    def flush():
        if not rows:
            return
        # Script chunks also work on file:// where fetch is often disabled.
        raw = json.dumps(rows, separators=(",", ":")).encode()
        encoded = base64.b64encode(gzip.compress(raw, compresslevel=1)).decode()
        (folder / f"{len(pages)}.js").write_text(f'loadPage("{encoded}")')
        pages.append([rows[0][0], rows[-1][0], rows[0][1], rows[-1][1],
                      sorted({row[2] for row in rows}), any(row[6] for row in rows)])
        rows.clear()

    def issue(at, text):
        if len(summary["issues"]) < 100:
            summary["issues"].append([at, text])

    try:
        for group in transactions(trace):
            start, pid, raw, status, events = group[0]
            if pid is None:
                if tick >= 0 and (events or status & ~0x100):
                    pending_event = f"Bus event {events:#x} · status {status:#x}"
                continue
            # A disconnect after the last transfer is normal teardown.
            if pending_event:
                issue(tick, pending_event)
                pending_event = None
            if len(rows) >= 1024 and (pid == SOF or len(rows) >= 2048):
                flush()
            if origin is None:
                origin = start
            summary["packets"] += len(group)
            data = bytes.fromhex(group[1][2])[1:-2] if len(group) > 1 and group[1][1] in (DATA0, DATA1) else b""
            label, text, flag = "SOF", "", ""
            if pid == SOF:
                tick += 1
                summary["sof"] += 1
                if tick and not 7490 <= start - sof <= 7510:
                    flag = "SOF spacing"
                sof = start
            elif pid in (IN, OUT, SETUP) and len(raw) == 6:
                ep = int.from_bytes(bytes.fromhex(raw[2:]), "little") >> 7 & 15
                if ep and pid == IN:
                    ep |= 128
                label = LABEL.get(ep, f"EP {ep:02x}")
                if not ep:
                    text = PID[pid]
                    if pid == SETUP:
                        request = text = setup(data)
                        descriptor.clear()
                        if len(controls) < 2000:
                            controls.append([tick, text])
                        if data[:2] == b"\x01\x0b":  # SET_INTERFACE
                            alternates[data[4]] = data[2]
                            if not any(alternates.values()):
                                current = None
                    elif group[-1][1] == NAK:
                        summary["naks"] += 1
                        text += " · NAK"
                    elif "clock" in request and len(data) == 4:
                        text = f"{request} · {int.from_bytes(data, 'little')} Hz"
                        if len(controls) < 2000:
                            controls.append([tick, text])
                    elif request.startswith("GET_DESCRIPTOR") and pid == IN:
                        descriptor.extend(data)
                        if len(descriptor) <= 4096:
                            for d in descriptors(descriptor):
                                if d not in summary["descriptors"]:
                                    summary["descriptors"].append(d)
                elif ep in PERIOD:
                    if current is None:
                        rates = summary["rates"]
                        current = dict(start=tick, rate=rates[len(streams)] if len(streams) < len(rates) else 0,
                                       endpoints={}, gaps=[], series=[])
                        streams.append(current)
                        if schedule and schedule.sweep:
                            measurement = GapMeasurements(current, schedule)
                        last.clear()
                    current["end"] = tick
                    offset = start - sof
                    stats = current["endpoints"].setdefault(label, dict(count=0, low=offset, high=offset,
                                                              sizes=Counter(), shortest=None, longest=None))
                    stats["count"] += 1
                    stats["sizes"][len(data)] += 1
                    stats["low"] = min(stats["low"], offset)
                    stats["high"] = max(stats["high"], offset)
                    if ep in last:
                        prev, time = last[ep]
                        diff = start - time
                        stats["shortest"] = min(stats["shortest"] or diff, diff)
                        stats["longest"] = max(stats["longest"] or diff, diff)
                    else:
                        prev = current["start"] + (-current["start"] % PERIOD[ep]) - PERIOD[ep]
                    if tick - prev != PERIOD[ep] and (schedule or ep in last):
                        missing = (tick - prev) // PERIOD[ep] - 1
                        planned = schedule and schedule.planned(ep, current["start"], prev + PERIOD[ep], missing)
                        flag = f"{'Planned' if planned else 'Unexpected'} gap · {missing} {label}"
                        if len(current["gaps"]) < 256:
                            current["gaps"].append([tick, flag])
                    last[ep] = tick, start
                    if ep == CAPTURE and measurement:
                        measurement.observe(tick, data)
                    elif ep == FEEDBACK and measurement and measurement.feedback and len(data) == 4:
                        measurement.poll(tick, int.from_bytes(data, "little"))
                    if len(group) != 2 or group[1][1] != DATA0:
                        flag = "Missing or invalid DATA0"
                    value = int.from_bytes(data, "little") * 8000 / 65536 if ep == FEEDBACK else len(data)
                    # Interface 1 is playback and interface 2 is capture.
                    subslot = FORMATS.get(alternates.get(2 if ep == CAPTURE else 1), FORMATS[1])[0]
                    text = f"{value:.3f} Hz" if ep == FEEDBACK else f"{len(data) // (CHANNELS * subslot)} PCM frames"
                    bucket = (tick - current["start"]) // step
                    if not current["series"] or current["series"][-1][0] != bucket:
                        current["series"].append([bucket, tick, {}])
                    series = current["series"][-1][2]
                    for key, v in [(label, value), (label + " offset", offset / 60)]:
                        low, high = series.get(key, (v, v))
                        series[key] = [min(v, low), max(v, high)]
            else:
                label, flag = "Other", "Unexpected packet"
            if any(p[3] or p[1] == 0x1e for p in group):
                flag = "Analyser error or STALL"
            if flag and not flag.startswith("Planned"):
                issue(tick, flag)
            rows.append([tick, start - origin, label, start - sof, len(data), text, flag,
                         [[t - start, PID.get(p, "?"), packet] for t, p, packet, _, _ in group]])
    finally:
        flush()


def revision():
    try:
        return subprocess.check_output(["git", "-C", HERE, "describe", "--always", "--dirty"],
                                       stderr=subprocess.DEVNULL, text=True).strip()
    except (OSError, subprocess.CalledProcessError):
        return "unknown"


def publish(source, root, config, schedule, error=None):
    now = datetime.now(timezone.utc)
    name = now.strftime("%Y%m%d-%H%M%S-") + uuid4().hex[:6]
    root.mkdir(parents=True, exist_ok=True)
    out = root / ("." + name)
    out.mkdir()
    trace, log = source / "beagle.tsv", source / "host.log"
    captured = datetime.fromtimestamp(trace.stat().st_mtime, timezone.utc) if trace.exists() else now
    summary = dict(config, id=name, date=now.isoformat(timespec="seconds"),
                   captured=captured.isoformat(timespec="seconds"), recovery=bool(schedule and schedule.recovery),
                   prime=schedule.prime if schedule else 0, end=bool(schedule and schedule.end),
                   result="FAIL" if error else "PASS", error=str(error or ""), streams=[], pages=[])
    if log.exists():
        shutil.copyfile(log, out / "host.log")
        summary["host"] = log.read_text(errors="replace")[-64000:]
    if trace.exists():
        with trace.open("rb") as src, gzip.open(out / "beagle.tsv.gz", "wb", compresslevel=1) as dst:
            shutil.copyfileobj(src, dst, 1024 * 1024)
        try:
            index_trace(trace, out, summary, schedule)
        except ValueError as exc:
            summary["result"] = "FAIL"
            summary["error"] += f" {exc}"
    match = re.search(r"microframe (\d+)", summary["error"], re.I)
    summary["failureTick"] = int(match[1]) if match else None
    if match:
        for page in summary["pages"]:
            if page[0] <= summary["failureTick"] <= page[1]:
                page[5] = True
    (out / "summary.json").write_text(json.dumps(summary, ensure_ascii=False))
    render(out, summary)
    out.rename(root / name)
    print(f"USB report: {root / name / 'index.html'}")
    return summary


def render(out, summary):
    data = json.dumps(summary, ensure_ascii=False)
    html = (HERE / "report.html").read_text()
    fields = {"RESULT": summary["result"], "DATE": summary["date"],
              "HOST": escape(summary.get("host", "No host log")), "DATA": data.replace("<", "\\u003c")}
    temp = out / ".index.tmp"
    temp.write_text(re.sub(r"@(RESULT|DATE|HOST|DATA)@", lambda m: fields[m[1]], html))
    temp.replace(out / "index.html")


def configuration(rates, seconds, mode, order, jitter, seed, skip, images=(), split=None, formats=None,
                  build=None, mixer=False):
    build = build or ("analogue" if mode == "analogue" else "reference")
    # The subslot sizes of each direction, in the order of their first use.
    used = [list(dict.fromkeys(FORMATS[pair[i]][0] for pair in formats or [(1, 1)])) for i in (0, 1)]
    subslots = " · ".join(f"{name} {', '.join(f'{size * 8}-bit' for size in sizes)} subslots"
                          for name, sizes in zip(("OUT", "IN"), used))
    return dict(rates=rates, seconds=seconds, mode=mode, schedule=order or "normal", jitter=jitter,
                seed=seed, skip=skip, split=split, formats=formats, build=build, mixer=mixer,
                subslots=subslots if formats else "32-bit subslots",
                firmware=os.getenv(BUILDS[build][1], "unknown"),
                revision=os.getenv("XUH_HOST_REV") or (revision() if images else "unknown"),
                toolchain=os.getenv("XMOS_TOOL_PATH", "unknown"),
                images={p.name: sha256(p.read_bytes()).hexdigest() for p in images},
                adapters={k: os.getenv(k, "") for k in ("XUH_HOST_ADAPTER", "XUH_DEVICE_ADAPTER", "BEAGLE_SERIAL")})


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description="Recheck a saved Beagle capture and host.log")
    parser.add_argument("source", type=Path)
    parser.add_argument("--root", type=Path, default=Path("reports"))
    parser.add_argument("--rates", default="48000")
    parser.add_argument("--seconds", type=float, default=1)
    parser.add_argument("--repeat", type=int, default=1)
    parser.add_argument("--end", action="store_true")
    parser.add_argument("--split")
    parser.add_argument("--formats", help="Alternate settings of playback and capture, such as 3:3. "
                        "Give one pair, or one pair for each rate")
    parser.add_argument("--mixer", action="store_true", help="The session used the mixer loop of the device")
    parser.add_argument("--mode", choices=["loopback", "duplex", "analogue"], default="loopback")
    parser.add_argument("--order")
    parser.add_argument("--skip")
    parser.add_argument("--jitter", type=int, default=0)
    parser.add_argument("--seed", type=int, default=1)
    parser.add_argument("--recovery", action="store_true")
    parser.add_argument("--prime", type=int, default=0)
    a = parser.parse_args()
    rates = list(map(int, a.rates.split(",")))
    formats = a.formats and [tuple(map(int, pair.split(":"))) for pair in a.formats.split(",")]
    if formats and len(formats) == 1:
        formats *= len(rates)
    rates, formats = rates * a.repeat, formats and formats * a.repeat
    config = configuration(rates, a.seconds, a.mode, a.order, a.jitter, a.seed, a.skip, split=a.split,
                           formats=formats, build="formats" if formats else "mixer" if a.mixer else None,
                           mixer=a.mixer)
    if (a.recovery or a.skip or a.jitter or a.prime or a.split) and not a.order:
        parser.error("--order is required for fault injection or jitter")
    plan = Schedule(a.order, a.jitter, a.skip, a.seconds, a.seed, a.recovery, a.prime, a.end, a.split) if a.order else None
    failure = None
    try:
        check_trace(a.source / "beagle.tsv", a.mode, rates, a.seconds, plan, formats, a.mixer)
        marker = f"PASS: UAC2 {a.mode} {rates[0]} Hz, {len(rates)} streams, {microframes(a.seconds) // 8} ms each"
        assert marker in (a.source / "host.log").read_text(), "Missing host PASS"
    except Exception as exc:
        failure = str(exc) or type(exc).__name__
        print(failure, file=sys.stderr)
    publish(a.source, a.root, config, plan, failure)
    sys.exit(int(bool(failure)))
