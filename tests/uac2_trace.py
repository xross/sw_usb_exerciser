"""Check a Beagle USB 480 trace of the eight-channel reference profile offline."""
from bisect import bisect_right
from collections import Counter
from struct import iter_unpack

SOF, SETUP, IN, OUT = 0xa5, 0x2d, 0x69, 0xe1
DATA0, DATA1, ACK, NAK = 0xc3, 0x4b, 0xd2, 0x5a
PLAYBACK, CAPTURE, FEEDBACK = 0x01, 0x81, 0x82
PERIOD = {PLAYBACK: 1, CAPTURE: 1, FEEDBACK: 8}
FRAME_BYTES = 32
TAIL = 80  # The host stops playback this many microframes before capture.


class Schedule:
    """Token offsets in microseconds. The optional omission uses a stream-relative tick."""

    endpoints = {"OUT": PLAYBACK, "IN": CAPTURE, "FB": FEEDBACK}

    profiles = ("fixed", "extreme", "move-in", "move-out", "move-fb", "random", "sweep")

    def __init__(self, order, jitter, skip, seconds, seed=1, recovery=False, prime=0):
        assert prime in (0, 80)
        self.prime = prime
        self.profile = order.lower() if order.lower() in self.profiles[1:] else "fixed"
        self.seed = seed
        assert 0 <= seed <= 1000000
        if self.profile != "fixed":
            assert not jitter, "Use jitter with explicit offsets only"
            order = "IN:8,FB:49,OUT:90"
        self.offsets = {}
        self.jitter = jitter
        self.skip = None
        self.count = 0
        self.recovery = recovery
        self.at = 0
        self.seconds = seconds
        for item in order.split(","):
            name, us = item.split(":")
            ep = self.endpoints[name.strip().upper()]
            assert ep not in self.offsets, f"Duplicate {name}"
            self.offsets[ep] = int(us)
        assert self.offsets.keys() == PERIOD.keys(), "Specify OUT, IN and FB"
        times = sorted(self.offsets.values())
        assert 0 <= jitter and 8 <= times[0] - jitter
        assert all(t + jitter <= (112 if ep == FEEDBACK else 96) for ep, t in self.offsets.items())
        assert all(b - a >= 24 for a, b in zip(times, times[1:])), "Allow 24 us between tokens"
        self.sweep = skip in ("IN:sweep", "OUT:sweep", "FB:sweep")
        if self.sweep:
            self.skip, self.at, self.count = self.endpoints[skip[:-6]], 160, 129
            if self.skip == FEEDBACK:
                # 1 to 128 ms without feedback. The audio must not change.
                assert seconds == 20 and not recovery, (
                    "A feedback sweep requires twenty seconds and strict checking")
                self.window_length = 1200
            else:
                assert seconds == 5 and recovery, "A sweep requires five seconds and recovery checking"
                self.window_length = 300
            # Gap lengths in transactions, by microframe index.
            self.gaps = {160 + self.window_length * i: i + 1 for i in range(128)}
            # Transaction counts immediately before each gap, excluding all
            # prior omissions. Independent of the host's running target tick.
            self.before = [at // PERIOD[self.skip] - i * (i + 1) // 2 for i, at in enumerate(self.gaps)]
        elif skip:
            name, tick, *length = skip.split(":")
            assert len(length) <= 1
            self.count = int(length[0]) if length else 1
            assert 1 <= self.count <= 128
            self.skip = self.endpoints[name.strip().upper()]
            self.at = int(tick)
            assert self.at >= 80 or (self.at == 0 and self.skip == CAPTURE)
            assert self.at + self.count * PERIOD[self.skip] <= seconds * 8000 - 80 - TAIL
            assert self.at % PERIOD[self.skip] == 0, "Feedback is due every eighth microframe"
            self.gaps = {self.at: self.count}
        assert not recovery or self.skip in (CAPTURE, PLAYBACK)

    def omitted(self, ep):
        return sum(self.gaps.values()) if self.skip == ep else 0

    def planned(self, ep, start, first, missing):
        return ep == self.skip and self.gaps.get(first - start - (-start % PERIOD[ep])) == missing

    def window(self, index):
        if self.sweep:
            at = self.at + ((index - self.at) // self.window_length) * self.window_length
            return at, self.gaps.get(at, 0)
        return self.at, self.count

    def arguments(self):
        return ["timed", *(self.offsets[ep] for ep in PERIOD), self.jitter,
                list(PERIOD).index(self.skip) + 1 if self.skip else 0, self.at,
                self.profiles.index(self.profile), self.seed, self.count, int(self.recovery), self.prime]

    def position(self, ep, index):
        if index < self.prime:
            return {CAPTURE: 8, PLAYBACK: 49, FEEDBACK: 90}[ep]
        index -= self.prime
        early, late = (90, 8) if index % 2 else (8, 90)
        if self.profile == "extreme":
            return {CAPTURE: early, PLAYBACK: late, FEEDBACK: 49}[ep]
        if self.profile in ("move-in", "move-out"):
            moving = CAPTURE if self.profile == "move-in" else PLAYBACK
            return {moving: early, FEEDBACK: late}.get(ep, 49)
        if self.profile == "move-fb":
            return {CAPTURE: 35, PLAYBACK: 75, FEEDBACK: (8, 112)[index // 8 % 2]}[ep]
        if self.profile == "random":
            x = (index + self.seed) * 0x9e3779b9 & 0xffffffff
            x = (x ^ (x >> 16)) * 0x85ebca6b & 0xffffffff
            x ^= x >> 13
            order = [FEEDBACK, PLAYBACK, CAPTURE]
            rotation = (x >> 1) % 3
            if x & 1:
                rotation = -rotation
            order = order[rotation:] + order[:rotation]
            if x & 1:
                order.reverse()
            slot = order.index(ep)
            return 8 + 36 * slot + ((x >> (slot * 8)) & 255) % 13
        if self.profile == "sweep":
            return 8 + (index + {FEEDBACK: 0, PLAYBACK: 29, CAPTURE: 58}[ep]) % 87
        early = index % 2 == (index // 8) % 2
        return self.offsets[ep] + (-self.jitter if early else self.jitter)

    def check(self, ep, count, start, tick, offset):
        index = tick - start
        due = count * PERIOD[ep]
        if self.sweep and ep == self.skip:
            n = bisect_right(self.before, count)
            due += n * (n + 1) // 2 * PERIOD[ep]
        elif ep == self.skip and due >= self.at:
            due += self.count * PERIOD[ep]
        due += -start % PERIOD[ep]
        assert index == due, f"EP {ep:02x}: expected microframe {due}, got {index}"
        target = self.position(ep, index)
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

    def __init__(self, rate, loopback, schedule=None, seconds=None):
        self.rate = rate
        # Number of OUT packets in a complete stream, if known.
        self.playback_packets = seconds and (
            seconds * 8000 - TAIL - (schedule.omitted(PLAYBACK) if schedule else 0))
        self.tail = 0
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
        self.lost = self.muted = self.recovered = 0
        self.gap_loss = Counter()
        self.gap_muted = Counter()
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
        plan = self.schedule
        recover = False
        if ep == CAPTURE and plan and plan.recovery:
            at, length = plan.window(tick - self.start)
            recover = length and at <= tick - self.start < at + length + 40
        if self.loopback:
            # Check both directions against the same sequence, independent of
            # packet boundaries. Only the first IN frames can be silent.
            for index, samples in enumerate(iter_unpack("<8I", payload), self.frames[ep]):
                frame = index
                if ep == CAPTURE:
                    frame -= self.silence + self.muted + self.tail
                    if not frame and not any(samples):
                        self.silence += 1
                        continue
                    frame += self.lost
                    # After the last playback frame only silence can follow.
                    if (self.count[PLAYBACK] == self.playback_packets
                            and frame == self.frames[PLAYBACK] and not any(samples)):
                        self.tail += 1
                        continue
                    if recover:
                        if plan.skip == PLAYBACK and not any(samples):
                            self.muted += 1
                            self.gap_muted[at] += 1
                            assert self.gap_muted[at] <= (length + 32) * (self.rate // 8000 + 1), (
                                f"Excessive silence at {tick} after {length} missed OUT")
                            self.recovered = tick - self.start + 1
                            continue
                        if plan.skip == CAPTURE:
                            gap = ((samples[0] >> 8) - frame) % 131072
                            if gap:
                                self.lost += gap
                                self.gap_loss[at] += gap
                                assert self.gap_loss[at] <= (length + 32) * (self.rate // 8000 + 1), (
                                    f"Repeated frame or excessive loss at {tick}: delta "
                                    f"{gap if gap < 65536 else gap - 131072} after {length} missed IN")
                                frame += gap
                                self.recovered = tick - self.start
                    assert frame < self.frames[PLAYBACK], (tick, "IN ahead of OUT")
                for channel, sample in enumerate(samples, 1):
                    expected = channel << 25 | (frame & 0x1ffff) << 8
                    assert sample == expected, (
                        f"{self.rate} Hz microframe {tick}, EP {ep:02x} frame {index} "
                        f"channel {channel}: expected {expected:08x}, got {sample:08x}")
        self.frames[ep] += size

    def finish(self, seconds):
        for ep, period in PERIOD.items():
            omitted = self.schedule.omitted(ep) if self.schedule else 0
            assert self.count[ep] == (seconds * 8000 - (TAIL if ep == PLAYBACK else 0)) // period - omitted, (
                ep, self.count[ep])
            offsets = self.offsets[ep]
            print(f"Beagle: {ep:02x} {self.count[ep]} packets, offset from SOF "
                  f"{min(offsets)/60:.3f}..{max(offsets)/60:.3f} us")
        self.order[" ".join(self.tokens)] += 1
        print(f"Beagle: {self.rate} Hz feedback Q16 {min(self.feedback)}..{max(self.feedback)}, "
              f"token order {dict(self.order)}")
        for ep, sizes in self.sizes.items():
            print(f"Beagle: {ep:02x} frames per packet {dict(sizes)}")
            missing = (self.schedule.omitted(ep) if self.schedule else 0) + (TAIL if ep == PLAYBACK else 0)
            assert abs(self.frames[ep] - int(self.rate * seconds - missing * self.rate // 8000)) <= 80 * seconds
        if self.loopback:
            assert self.silence <= self.rate // 100 and self.silence < self.frames[CAPTURE]
            returned = self.frames[CAPTURE] - self.silence - self.muted - self.tail
            assert returned + self.lost == self.frames[PLAYBACK], (
                f"Returned {returned + self.lost} of {self.frames[PLAYBACK]} playback frames")
            matched = returned * 8
            if self.schedule and self.schedule.recovery:
                print(f"Beagle recovery: lost {self.lost}, muted {self.muted}, end tick {self.recovered}")
            print(f"Beagle: {self.silence} silent frames, {matched} matching samples, "
                  f"{self.tail} silent frames after the last playback frame")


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
                    current = AudioStream(rates[completed], mode == "loopback", schedule, seconds)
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
        try:
            current.record(tick, start - sof, ep, data[1:-2])
        except AssertionError as exc:
            raise AssertionError(f"Microframe {tick}, EP {ep:02x}: {exc}") from exc

    assert not expected and control is None and completed == len(rates), (completed, expected)
    print(f"Beagle: SOF {min(intervals)/60:.3f}..{max(intervals)/60:.3f} us, EP0 NAKs {naks}")
    assert ack_gaps, "Missing control IN transactions"
    print(f"Beagle: estimated EP0 host ACK gap {min(ack_gaps):.1f}..{max(ack_gaps):.1f} ns")
