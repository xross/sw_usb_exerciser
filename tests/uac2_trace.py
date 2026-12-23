"""Check a Beagle USB 480 trace of the eight-channel reference profile offline."""
from collections import Counter
from struct import iter_unpack

SOF, SETUP, IN, OUT = 0xa5, 0x2d, 0x69, 0xe1
DATA0, DATA1, ACK, NAK = 0xc3, 0x4b, 0xd2, 0x5a
PLAYBACK, CAPTURE, FEEDBACK = 0x01, 0x81, 0x82
PERIOD = {PLAYBACK: 1, CAPTURE: 1, FEEDBACK: 8}
FRAME_BYTES = 32


class Schedule:
    """Token offsets in microseconds. The optional omission uses a stream-relative tick."""

    endpoints = {"OUT": PLAYBACK, "IN": CAPTURE, "FB": FEEDBACK}

    def __init__(self, order, jitter, skip, seconds):
        self.offsets = {}
        self.jitter = jitter
        self.skip = None
        self.at = 0
        for item in order.split(","):
            name, us = item.split(":")
            ep = self.endpoints[name.strip().upper()]
            assert ep not in self.offsets, f"Duplicate {name}"
            self.offsets[ep] = int(us)
        assert self.offsets.keys() == PERIOD.keys(), "Specify OUT, IN and FB"
        times = sorted(self.offsets.values())
        assert 0 <= jitter and 8 <= times[0] - jitter and times[-1] + jitter <= 90
        assert all(b - a >= 24 for a, b in zip(times, times[1:])), "Allow 24 us between tokens"
        if skip:
            name, tick = skip.split(":")
            self.skip = self.endpoints[name.strip().upper()]
            self.at = int(tick)
            assert 80 <= self.at < seconds * 8000 - 80, "Allow 10 ms before and after the omission"
            assert self.at % PERIOD[self.skip] == 0, "Feedback is due every eighth microframe"

    def arguments(self):
        return ["timed", *(self.offsets[ep] for ep in PERIOD), self.jitter,
                list(PERIOD).index(self.skip) + 1 if self.skip else 0, self.at]

    def check(self, ep, count, start, tick, offset):
        index = tick - start
        due = count * PERIOD[ep]
        if ep == self.skip and due >= self.at:
            due += PERIOD[ep]
        due += -start % PERIOD[ep]
        assert index == due, f"EP {ep:02x}: expected microframe {due}, got {index}"
        early = index % 2 == (index // 8) % 2
        target = self.offsets[ep] + (-self.jitter if early else self.jitter)
        assert abs(offset - target * 60) <= 30, (
            f"EP {ep:02x} microframe {index}: expected {target} us, got {offset/60:.3f} us")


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


class AudioStream:
    """Keep only counters and extrema, even for a long trace."""

    def __init__(self, rate, loopback, schedule=None):
        self.rate = rate
        self.loopback = loopback
        self.schedule = schedule
        self.start = None
        self.nominal = round(rate * 65536 / 8000)
        self.last = {}
        self.count = Counter()
        self.offsets = {ep: Counter() for ep in PERIOD}
        self.sizes = {PLAYBACK: Counter(), CAPTURE: Counter()}
        self.feedback = Counter()
        self.frames = Counter()
        self.silence = 0
        self.order = Counter()
        self.tick = None
        self.tokens = []

    def record(self, tick, offset, ep, payload):
        if self.schedule:
            if self.start is None:
                self.start = tick
            self.schedule.check(ep, self.count[ep], self.start, tick, offset)
        elif ep in self.last:
            assert tick - self.last[ep] == PERIOD[ep], (ep, self.last[ep], tick)
        self.last[ep] = tick
        self.count[ep] += 1
        self.offsets[ep][offset] += 1
        if self.tokens and tick != self.tick:
            self.order[" ".join(self.tokens)] += 1
            self.tokens.clear()
        self.tick = tick
        self.tokens.append(f"{ep:02x}")
        if ep == FEEDBACK:
            assert len(payload) == 4, tick
            value = int.from_bytes(payload, "little")
            assert abs(value - self.nominal) <= 65536 // 100, (tick, value)
            self.feedback[value] += 1
            return

        size, remainder = divmod(len(payload), FRAME_BYTES)
        assert not remainder and (self.rate - 1) // 8000 <= size <= self.rate // 8000 + 1, (
            tick, ep, len(payload))
        self.sizes[ep][size] += 1
        if self.loopback:
            # Check both directions against the same sequence, independent of
            # packet boundaries. Only the first IN frames can be silent.
            for index, samples in enumerate(iter_unpack("<8I", payload), self.frames[ep]):
                frame = index
                if ep == CAPTURE:
                    frame -= self.silence
                    if not frame and not any(samples):
                        self.silence += 1
                        continue
                    assert frame < self.frames[PLAYBACK], (tick, "IN ahead of OUT")
                for channel, sample in enumerate(samples, 1):
                    expected = channel << 25 | (frame & 0x1ffff) << 8
                    assert sample == expected, (
                        f"{self.rate} Hz microframe {tick}, EP {ep:02x} frame {index} "
                        f"channel {channel}: expected {expected:08x}, got {sample:08x}")
        self.frames[ep] += size

    def finish(self, seconds):
        for ep, period in PERIOD.items():
            omitted = int(self.schedule is not None and self.schedule.skip == ep)
            assert self.count[ep] == seconds * 8000 // period - omitted, (ep, self.count[ep])
            offsets = self.offsets[ep]
            print(f"Beagle: {ep:02x} {self.count[ep]} packets, offset from SOF "
                  f"{min(offsets)/60:.3f}..{max(offsets)/60:.3f} us")
        self.order[" ".join(self.tokens)] += 1
        print(f"Beagle: {self.rate} Hz feedback Q16 {min(self.feedback)}..{max(self.feedback)}, "
              f"token order {dict(self.order)}")
        for ep, sizes in self.sizes.items():
            print(f"Beagle: {ep:02x} frames per packet {dict(sizes)}")
            assert abs(self.frames[ep] - self.rate * seconds) <= 80 * seconds
        if self.loopback:
            assert self.silence <= self.rate // 100 and self.silence < self.frames[CAPTURE]
            matched = (self.frames[CAPTURE] - self.silence) * 8
            print(f"Beagle: {self.silence} silent frames, {matched} matching samples")


def ack_gap_ns(data, ticks):
    # Estimate from start-to-start time, not the API's decoded byte duration.
    # Direct high-speed link: 32 SYNC bits, stuffed PID/data/CRC, 8 EOP bits.
    bits = "".join(f"{byte:08b}"[::-1] for byte in data)
    stuffed = sum(len(run) // 6 for run in bits.split("0"))
    return (ticks * 8 - 32 - len(bits) - stuffed - 8) / 0.48


def check_trace(path, mode, rates, seconds, schedule=None):
    # Expected controls for 2AMi8o8xxxxxx: clock 41, capture interface 2,
    # playback interface 1. Check completion of each status stage as well.
    expected = []
    previous = None
    for rate in rates:
        if rate != previous:
            expected.append(("set", rate))
        expected.extend([("get", rate), (2, 1), (1, 1), (1, 0), (2, 0)])
        previous = rate
    stream = iter(packets(path))

    def following(start, kind):
        packet = next(stream, None)
        assert packet is not None, f"Trace ended before {kind} for token at tick {start}"
        return packet

    intervals, ack_gaps = Counter(), []
    tick = -1
    sof = None
    naks = 0
    address = None
    current = None
    control = None
    completed = 0
    for start, token in stream:
        assert len(token) == 3, f"Unexpected packet at tick {start}: {token[:8].hex()}"
        pid, fields = token[0], int.from_bytes(token[1:], "little")
        if pid == SOF:
            tick += 1
            assert fields & 0x7ff == (tick // 8) % 2048, f"SOF sequence at tick {start}"
            if sof is not None:
                # 7500 ticks per microframe plus clock offset and quantisation.
                assert 7490 <= start - sof <= 7510, (tick, start - sof)
                intervals[start - sof] += 1
            sof = start
            continue
        assert pid in (IN, OUT, SETUP) and sof is not None, f"Invalid token at tick {start}"
        ep = (fields >> 7) & 15
        data_start, data = following(start, "data or response")
        if ep == 0:
            if pid == IN and data == bytes([NAK]):
                naks += 1
                continue
            assert data[0] in (DATA0, DATA1) and len(data) >= 3, start
            handshake_start, handshake = following(start, "handshake")
            if pid == OUT and handshake == bytes([NAK]):
                naks += 1
                continue
            assert handshake == bytes([ACK]), start
            if pid == IN:
                ack_gaps.append(ack_gap_ns(data, handshake_start - data_start))
            if pid == SETUP:
                assert control is None and len(data) == 11 and data[0] == DATA0, start
                if data[1:3] == b"\x00\x05":  # SET_ADDRESS
                    assert address is None, "Unexpected re-enumeration"
                    address = data[3]
                elif data[1:3] == b"\x01\x0b":  # SET_INTERFACE
                    control = (data[5], data[3])
                elif data[1:3] in (b"\x21\x01", b"\xa1\x01"):  # SAM_FREQ CUR
                    assert data[3:9] == b"\x00\x01\x00\x29\x04\x00", start
                    control = ("set" if data[1] == 0x21 else "get", None)
            elif control is not None:
                request, value = control
                if value is None:
                    assert pid == (IN if request == "get" else OUT) and len(data) == 7, start
                    control = (request, int.from_bytes(data[1:-2], "little"))
                    continue
                assert pid == (OUT if request == "get" else IN) and len(data) == 3, start
                assert expected and control == expected[0], (tick, control, expected[:1])
                expected.pop(0)
                if control == (1, 1):
                    current = AudioStream(rates[completed], mode == "loopback", schedule)
                elif control == (1, 0):
                    current.finish(seconds)
                    completed += 1
                    current = None
                control = None
            continue

        ep |= 0x80 if pid == IN else 0
        assert address and fields & 0x7f == address, f"Wrong device at tick {start}"
        assert ep in PERIOD and pid != SETUP and data[0] == DATA0, start
        assert current is not None, f"ISO outside active stream at tick {tick}"
        current.record(tick, start - sof, ep, data[1:-2])

    assert not expected and control is None and completed == len(rates), (completed, expected)
    print(f"Beagle: SOF {min(intervals)/60:.3f}..{max(intervals)/60:.3f} us, EP0 NAKs {naks}")
    assert ack_gaps, "Missing control IN transactions"
    print(f"Beagle: estimated EP0 host ACK gap {min(ack_gaps):.1f}..{max(ack_gaps):.1f} ns")
