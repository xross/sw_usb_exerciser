"""High-speed USB packet checks and transaction decoding for Beagle traces."""

SOF, SETUP, IN, OUT = 0xa5, 0x2d, 0x69, 0xe1
DATA0, DATA1, ACK, NAK = 0xc3, 0x4b, 0xd2, 0x5a
DATA2, MDATA = 0x87, 0x0f  # Only in the microframes of a high-bandwidth endpoint
PID = {ACK: "ACK", DATA0: "DATA0", DATA1: "DATA1", DATA2: "DATA2", MDATA: "MDATA", SOF: "SOF", NAK: "NAK",
       SETUP: "SETUP", IN: "IN", OUT: "OUT", 0x1e: "STALL"}


def microframes(seconds):
    total = round(seconds * 8000)
    assert abs(seconds * 8000 - total) < 1e-6 and total % 8 == 0, "Use a whole number of milliseconds"
    return total


def packets(path):
    # Keep reset/chirp and shutdown events in the trace. Check the complete
    # packet sequence, including any bus events between packets.
    high_speed = False
    seen_packet = False
    event = None
    with path.open() as trace:
        for line, row in enumerate(trace, 1):
            start, _, status, events, raw = row.rstrip("\n").split("\t")
            if not raw:
                if int(events) & 0x40000:  # BG_EVENT_USB_HIGH_SPEED
                    high_speed = True
                if seen_packet and (int(events) or int(status)):
                    event = line
                elif not seen_packet and int(status) & ~0x100:  # Ignore read timeouts
                    print(f"Beagle before traffic: status {int(status):#x}, events {int(events):#x}")
                continue
            assert high_speed, f"Line {line}: missing high-speed negotiation"
            assert not int(status), f"Line {line}: Beagle status {int(status):#x}"
            assert event is None, f"Bus event during traffic at line {event}"
            seen_packet = True
            yield int(start), bytes.fromhex(raw)


def ack_gap_ns(data, ticks):
    # Direct high-speed link: 32 SYNC bits, stuffed PID/data/CRC, 8 EOP bits.
    bits = "".join(f"{byte:08b}"[::-1] for byte in data)
    stuffed = sum(len(run) // 6 for run in bits.split("0"))
    return (ticks * 8 - 32 - len(bits) - stuffed - 8) / 0.48


def transactions(trace):
    """Group by token. Retain invalid transactions for the report."""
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
