"""Check a Beagle USB 480 trace of the reference profile offline."""
from bisect import bisect_right
from collections import Counter
from struct import iter_unpack

from common.usb import ACK, DATA0, DATA1, IN, NAK, OUT, SETUP, SOF, ack_gap_ns, microframes, packets
from .midi import MIDI_IN, MIDI_OUT
from .latency import Latency

PLAYBACK, CAPTURE, FEEDBACK = 0x01, 0x81, 0x82
PERIOD = {PLAYBACK: 1, CAPTURE: 1, FEEDBACK: 8}
CHANNELS = 8  # Of the reference build. A session can have a different number.
TAIL = 80  # The host stops playback this many microframes before capture.
# Alternate settings of the streaming interfaces: subslot bytes and sample
# bits. The reference build has alternate setting 1 of capture, and 1 and 2
# of playback. The build for the format tests has all of them in each direction.
FORMATS = {1: (4, 24), 2: (2, 16), 3: (3, 24)}
DEFAULT = (1, 1)  # Alternate settings of playback and capture.
# The SET CUR requests of the mixer loop: unit, wValue and value. Mixer unit
# 60 removes playback channel 1 from mix 1 and adds analogue input 1 at 0 dB.
# Output channel map 51 gives mix 1 to analogue output 1.
MIXER_LOOP = [(60, 0x0100, 0x8000), (60, 0x0140, 0), (51, 0, 16)]


def frames(payload, subslot=4, channels=CHANNELS):
    """The frames of a packet. Each sample is the most significant bits of a 32-bit word."""
    if subslot == 4:
        return iter_unpack(f"<{channels}I", payload)
    if subslot == 2:
        return (tuple(sample << 16 for sample in frame) for frame in iter_unpack(f"<{channels}H", payload))
    size, shift = channels * subslot, 32 - 8 * subslot
    return (tuple(int.from_bytes(payload[i:i + subslot], "little") << shift
                  for i in range(at, at + size, subslot)) for at in range(0, len(payload), size))


class Signal:
    """The channel number above a frame counter, in the most significant bits of each sample.

    A 24-bit sample has a counter of 17 bits. If playback or capture has
    16-bit samples, the counter has 12 bits.
    """

    def __init__(self, bits=24):
        self.shift, self.mask, self.tag = (8, 0x1ffff, 25) if bits >= 24 else (16, 0xfff, 28)

    def sample(self, channel, frame):
        return channel << self.tag | (frame & self.mask) << self.shift

    def frame(self, sample):
        return (sample >> self.shift) & self.mask


FEATURE_UNITS = {"OUT": 10, "IN": 11}  # Volume and mute of playback and of capture.
MUTE, VOLUME = 1, 2                     # Control selectors of a feature unit.


class Control:
    """One SET CUR request to a feature unit in a stream.

    ``at`` is the stream microframe. ``channel`` 0 is the master channel.
    ``value`` is the volume in dB (None for minus infinity), or the mute state.
    """

    def __init__(self, at, direction, channel, kind, value):
        assert kind in ("volume", "mute") and direction in FEATURE_UNITS and at % 8 == 0
        self.at, self.unit, self.channel = at, FEATURE_UNITS[direction], channel
        self.selector = VOLUME if kind == "volume" else MUTE
        if kind == "mute":
            self.raw = int(bool(value))
        else:
            self.raw = 0x8000 if value is None else round(value * 256) & 0xffff
            assert value is None or -127 <= value <= 0

    def argument(self):
        return f"set={self.at}:{self.unit}:{self.selector}:{self.channel}:{self.raw}"

    def request(self):
        """As the trace has it: unit, wValue and the value."""
        return self.unit, self.selector << 8 | self.channel, self.raw


class Gains:
    """The gain of each channel from the requests that the device received.

    A sample that goes from USB OUT to USB IN has the playback gain and the
    capture gain. After a request, the device can use the gain before it for
    WINDOW microframes. A channel that has the new gain must not go back.
    """

    WINDOW = 80
    RELATIVE, ABSOLUTE = 0.002, 256  # Tolerance of a sample: 0.2 %, or one step of a 24-bit sample.

    def __init__(self, channels):
        self.channels = channels
        # Volume in 1/256 dB and mute of the master channel and of each channel.
        self.volume = {unit: [0] * (channels + 1) for unit in FEATURE_UNITS.values()}
        self.mute = {unit: [0] * (channels + 1) for unit in FEATURE_UNITS.values()}
        self.now = self.before = [1.0] * channels
        self.changed = None
        self.pending = set()   # Channels that do not yet have the gain of the last request.
        self.log = []          # For each request: its tick, and the tick at which each channel changed.
        self.worst = 0.0

    def gains(self):
        def one(unit, channel):
            if self.mute[unit][0] or self.mute[unit][channel]:
                return 0.0
            parts = [self.volume[unit][0], self.volume[unit][channel]]
            if 0x8000 in parts:
                return 0.0
            return 10 ** (sum(v - 65536 if v & 0x8000 else v for v in parts) / 256 / 20)
        return [one(10, ch) * one(11, ch) for ch in range(1, self.channels + 1)]

    def request(self, tick, unit, value, data):
        selector, channel = value >> 8, value & 255
        assert unit in self.volume and selector in (MUTE, VOLUME) and channel <= self.channels, (unit, value)
        assert not self.pending, f"Channels {sorted(self.pending)} did not get the gain of the request before {tick}"
        (self.volume if selector == VOLUME else self.mute)[unit][channel] = data
        self.before, self.now, self.changed = self.now, self.gains(), tick
        # Only a change that is more than the tolerance of the smallest sample can be seen.
        visible = 4 * self.ABSOLUTE / (1 << 25)
        self.pending = {ch for ch in range(self.channels) if abs(self.before[ch] - self.now[ch]) > visible}
        self.log.append([tick, {}])

    def check(self, tick, channel, unscaled, sample):
        """``channel`` from 0. Give None, or the text of the error."""
        def near(gain):
            expected = unscaled * gain
            error = abs(sample - expected)
            return error <= max(self.RELATIVE * expected, self.ABSOLUTE), error

        new, error = near(self.now[channel])
        if channel in self.pending:
            old, _ = near(self.before[channel])
            if new and not old:
                self.pending.discard(channel)
                self.log[-1][1][channel] = tick
            elif old and tick - self.changed <= self.WINDOW:
                return None
            elif not new:
                return (f"gain {sample / unscaled:.5f}, expected {self.before[channel]:.5f} before the request "
                        f"at {self.changed} or {self.now[channel]:.5f} after it")
            else:
                return None
        if not new:
            return f"gain {sample / unscaled:.5f}, expected {self.now[channel]:.5f}"
        self.worst = max(self.worst, error)
        return None

    def finish(self):
        assert not self.pending, f"Channels {sorted(self.pending)} did not get the gain of the last request"
        delays = [tick - at for at, seen in self.log for tick in seen.values()]
        spread = [max(seen.values()) - min(seen.values()) for _, seen in self.log if seen]
        if delays:
            print(f"Beagle: {len(self.log)} control requests, new gain in capture after {min(delays)}..{max(delays)} "
                  f"microframes, channels of one request up to {max(spread)} microframes apart, "
                  f"largest sample error {self.worst:.0f}")


class Schedule:
    """Token offsets in microseconds. Each omission uses a stream-relative tick.

    ``skip`` names one omission, such as ``IN:4000:64``, a sweep, or two
    omissions on different endpoints joined by ``+``. ``IN:overflow`` adds
    packet retention checks to the IN sweep. With ``end`` an omission
    can continue to the end of the stream, and capture has no limit for
    silence or lost frames after the omission starts.

    ``split`` gives the microframes in which each interface is active, such
    as ``IN:0-8000,OUT:800-7200``. The host then sets and clears the two
    interfaces independently, each while the other has traffic.
    """

    # The host sets an interface this number of microframes before its first
    # transaction, and clears it this number after its last one.
    LEAD, LAG = 24, 8

    endpoints = {"OUT": PLAYBACK, "IN": CAPTURE, "FB": FEEDBACK}

    profiles = ("fixed", "extreme", "move-in", "move-out", "move-fb", "random", "sweep")

    def __init__(self, order, jitter, skip, seconds, seed=1, recovery=False, prime=0, end=False, split=None):
        assert prime in (0, 80)
        self.end = bool(end)
        self.total = microframes(seconds)
        # First microframe of each endpoint, and the one after its last.
        self.first = {ep: 0 for ep in PERIOD}
        self.last = {CAPTURE: self.total, PLAYBACK: self.total - TAIL, FEEDBACK: self.total}
        self.split = bool(split)
        if split:
            assert not skip and not recovery, "Use independent interfaces without an omission"
            # An interface that the list does not name is not set in the stream.
            self.last = {ep: 0 for ep in PERIOD}
            for item in split.split(","):
                name, window = item.split(":")
                ep = self.endpoints[name.strip().upper()]
                assert ep != FEEDBACK, "Feedback follows OUT"
                self.first[ep], self.last[ep] = map(int, window.split("-"))
                assert self.last[ep] > self.first[ep]
            self.first[FEEDBACK], self.last[FEEDBACK] = self.first[PLAYBACK], self.last[PLAYBACK]
            limits = [self.first[CAPTURE], self.last[CAPTURE], self.first[PLAYBACK], self.last[PLAYBACK]]
            assert all(x % 8 == 0 and 0 <= x <= self.total for x in limits), "Use whole USB frames in the stream"
            present = [ep for ep in (CAPTURE, PLAYBACK) if self.last[ep]]
            assert min(self.first[ep] for ep in present) == 0, "One interface starts with the stream"
            assert all(not self.first[ep] or self.first[ep] >= 80 for ep in present)
            if len(present) == 2:
                assert max(self.first.values()) + 160 <= min(self.last[ep] for ep in present), (
                    "Give the two interfaces 20 ms together")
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
        # Omissions that are not a sweep: endpoint -> (first microframe, transactions).
        self.omissions = {}
        self.retention = skip == "IN:overflow"
        if self.retention:
            skip = "IN:sweep"
        self.sweep = skip in ("IN:sweep", "OUT:sweep", "FB:sweep")
        assert not self.end or (recovery and skip and not self.sweep), (
            "An omission at the end of a stream requires recovery checking")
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
            items = skip.split("+")
            assert len(items) <= 2, "Specify one or two omissions"
            for item in items:
                name, tick, *length = item.split(":")
                assert len(length) <= 1
                count = int(length[0]) if length else 1
                assert 1 <= count <= 128
                ep = self.endpoints[name.strip().upper()]
                assert ep not in self.omissions, f"Duplicate omission on {name}"
                at = int(tick)
                assert at >= 80 or (at == 0 and ep == CAPTURE)
                # Normally the stream continues for 10 ms after the omission.
                limit = self.total - 80 - TAIL
                if self.end:
                    assert ep != FEEDBACK
                    limit = self.total - (TAIL if ep == PLAYBACK else 0)
                assert at + count * PERIOD[ep] <= limit
                assert at % PERIOD[ep] == 0, "Feedback is due every eighth microframe"
                self.omissions[ep] = (at, count)
            # The first omission, for the host arguments and the report.
            self.skip = self.endpoints[items[0].split(":")[0].strip().upper()]
            self.at, self.count = self.omissions[self.skip]
            self.gaps = {self.at: self.count}
        assert not recovery or (self.skip and all(ep in (CAPTURE, PLAYBACK) for ep in self.omissions))

    def omitted(self, ep):
        if self.sweep:
            return sum(self.gaps.values()) if self.skip == ep else 0
        return self.omissions.get(ep, (0, 0))[1]

    def before_stream(self):
        """The interfaces that the host sets before the first transaction."""
        return [ep for ep in (CAPTURE, PLAYBACK) if not self.first[ep] and self.last[ep]]

    def after_stream(self):
        """The interfaces that the host clears after the last transaction."""
        if not self.split:
            return [PLAYBACK, CAPTURE]
        other = {PLAYBACK: CAPTURE, CAPTURE: PLAYBACK}
        return [ep for ep in (PLAYBACK, CAPTURE)
                if self.last[ep] and self.last[ep] + 2 * self.LAG >= self.last[other[ep]]]

    def interface_events(self):
        """SET_INTERFACE requests in a stream, in order: (endpoint, alternate setting)."""
        present = [ep for ep in (PLAYBACK, CAPTURE) if self.last[ep]]
        during = [(self.first[ep] - self.LEAD, ep, 1) for ep in present if ep not in self.before_stream()]
        during += [(self.last[ep] + self.LAG, ep, 0) for ep in present if ep not in self.after_stream()]
        return ([(ep, 1) for ep in self.before_stream()] + [(ep, alt) for _, ep, alt in sorted(during)]
                + [(ep, 0) for ep in self.after_stream()])

    def planned(self, ep, start, first, missing):
        if self.first[ep] and first + missing * PERIOD[ep] - start == self.first[ep] + -(start + self.first[ep]) % PERIOD[ep]:
            return True  # The interface starts later than the stream.
        index = first - start - (-start % PERIOD[ep])
        if self.sweep:
            return ep == self.skip and self.gaps.get(index) == missing
        return self.omissions.get(ep) == (index, missing)

    def window(self, index):
        """The recovery window that contains or precedes this microframe: start and length."""
        if self.sweep:
            at = self.at + ((index - self.at) // self.window_length) * self.window_length
            return at, self.gaps.get(at, 0)
        if not self.omissions:
            return 0, 0
        # Omissions on two endpoints share one window, from the first start to the last end.
        at = min(at for at, _ in self.omissions.values())
        return at, max(at + count for at, count in self.omissions.values()) - at

    def missed(self, ep, at):
        """Transactions that this endpoint omits in the recovery window at ``at``."""
        if self.sweep:
            return self.gaps.get(at, 0) if ep == self.skip else 0
        return self.omissions.get(ep, (0, 0))[1]

    def arguments(self):
        number = lambda ep: list(PERIOD).index(ep) + 1 if ep else 0
        second = next((ep for ep in self.omissions if ep != self.skip), None)
        at2, count2 = self.omissions.get(second, (0, 0))
        return ["timed", *(self.offsets[ep] for ep in PERIOD), self.jitter,
                number(self.skip), self.at,
                self.profiles.index(self.profile), self.seed, self.count, int(self.recovery), self.prime,
                number(second), at2, count2, int(self.end),
                *([self.first[CAPTURE], self.last[CAPTURE], self.first[PLAYBACK], self.last[PLAYBACK]]
                  if self.split else [0, 0, 0, 0])]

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
        due = self.first[ep] + count * PERIOD[ep]
        if self.sweep and ep == self.skip:
            n = bisect_right(self.before, count)
            due += n * (n + 1) // 2 * PERIOD[ep]
        elif ep in self.omissions and due >= self.omissions[ep][0]:
            due += self.omissions[ep][1] * PERIOD[ep]
        due += -(start + self.first[ep]) % PERIOD[ep]
        assert index == due, f"EP {ep:02x}: expected microframe {due}, got {index}"
        target = self.position(ep, index)
        assert abs(offset - target * 60) <= 30, (
            f"EP {ep:02x} microframe {index}: expected {target} us, got {offset/60:.3f} us")


class Tone:
    """A tone on the first two channels, in blocks of 10 ms.

    The same measurement as the host and the meter on its tile 1: the number
    of rising zero crossings in each block, and the peak of each block.
    """

    THRESHOLD = 1 << 24
    SETTLE, GUARD = 400, 160  # Microframes without a check at the start and at the end.

    def __init__(self, rate, hz):
        self.block, self.hz = rate // 100, hz
        self.frames = self.blocks = 0
        self.crossings, self.peak, self.below = [0, 0], [0, 0], [False, False]
        self.least, self.most, self.low, self.high = [None] * 2, [None] * 2, [None] * 2, [None] * 2

    def frame(self, samples):
        for ch in (0, 1):
            value = samples[ch] - (1 << 32) if samples[ch] >> 31 else samples[ch]
            self.peak[ch] = max(self.peak[ch], -(value + 1) if value < 0 else value)
            if value < -self.THRESHOLD:
                self.below[ch] = True
            elif value > self.THRESHOLD and self.below[ch]:
                self.below[ch] = False
                self.crossings[ch] += 1
        self.frames += 1
        if self.frames == self.block:
            for ch in (0, 1):
                first = not self.blocks
                self.least[ch] = self.crossings[ch] if first else min(self.least[ch], self.crossings[ch])
                self.most[ch] = self.crossings[ch] if first else max(self.most[ch], self.crossings[ch])
                self.low[ch] = self.peak[ch] if first else min(self.low[ch], self.peak[ch])
                self.high[ch] = self.peak[ch] if first else max(self.high[ch], self.peak[ch])
            self.crossings, self.peak = [0, 0], [0, 0]
            self.frames = 0
            self.blocks += 1

    def check(self):
        """Each block has the crossings of its tone, within one, and a stable level."""
        assert self.blocks, "No complete block of the tone"
        for ch in (0, 1):
            expected = self.hz[ch] // 100
            assert expected - 1 <= self.least[ch] and self.most[ch] <= expected + 1, (
                f"Channel {ch}: {self.least[ch]}..{self.most[ch]} crossings in 10 ms, expected {expected}")
            assert self.low[ch] >= 1 << 25 and self.low[ch] >= self.high[ch] // 2, (
                f"Channel {ch}: peak {self.low[ch]}..{self.high[ch]}")


class CaptureRetention:
    """Check where the verified ramp can advance after an IN gap."""

    def __init__(self, rate):
        self.rate = rate
        self.resumes = set()
        self.steps = {}

    def resume(self, at, expected):
        assert expected > 0, f"No capture ramp before gap at {at}"
        self.resumes.add(at)

    def step(self, at, packet, frame_in_packet, lost):
        # Number the armed packet 0. With no new packet after overflow,
        # the FIFO returns A, B, C. With one new packet F it returns
        # A, C, F. With two or more it returns A and the newest pair.
        assert packet != 0, f"Armed packet changed: lost {lost} frames after gap at {at}"
        assert frame_in_packet == 0, f"Frame step inside packet {packet} after gap at {at}"
        steps = self.steps.setdefault(at, {})
        steps[packet] = lost
        assert tuple(steps) in ((1,), (3,), (1, 2)), f"Unexpected losses after gap at {at}: {steps}"
        if packet == 2:
            assert (self.rate - 1) // 8000 <= steps[1] <= self.rate // 8000 + 1, (
                f"Expected one skipped packet before the second loss at {at}: {steps}")

    def finish(self, gaps):
        assert self.resumes == gaps.keys(), "Missing IN resume"
        # Even at 44.1 kHz, 32 missed polls exceed the reference FIFO.
        for at, missed in gaps.items():
            if missed >= 32:
                assert at in self.steps, f"No overflow loss after {missed} missed IN at {at}"


class AudioStream:
    """Keep only counters and extrema, even for a long trace."""

    def __init__(self, rate, loopback, schedule=None, seconds=None, analogue=False, alternates=DEFAULT,
                 channels=CHANNELS, controls=None):
        self.rate = rate
        self.channels = channels
        # With control requests in the stream, the samples have the gain of their channel.
        self.gains = Gains(channels) if controls else None
        self.subslot = {PLAYBACK: FORMATS[alternates[0]][0], CAPTURE: FORMATS[alternates[1]][0]}
        self.signal = Signal(min(FORMATS[alt][1] for alt in alternates))
        # The tones that the host plays on its analogue outputs, as the device captures them.
        self.tone = Tone(rate, (3000, 4000)) if analogue else None
        # Number of OUT packets in a complete stream, if known.
        self.packets = None
        if seconds:
            total = microframes(seconds)
            first = schedule.first if schedule else {ep: 0 for ep in PERIOD}
            last = schedule.last if schedule else {CAPTURE: total, PLAYBACK: total - TAIL, FEEDBACK: total}
            # Transactions of each endpoint in a complete stream.
            self.packets = {ep: (last[ep] - first[ep]) // PERIOD[ep] - (schedule.omitted(ep) if schedule else 0)
                            for ep in PERIOD}
        self.playback_packets = self.packets and self.packets[PLAYBACK]
        split = schedule and schedule.split
        # Capture that starts after playback begins at a later frame. Capture
        # that stops before playback does not return the last frames.
        self.first_free = bool(split and schedule.first[CAPTURE] > schedule.first[PLAYBACK])
        self.open_end = bool(split and schedule.last[CAPTURE] < schedule.last[PLAYBACK] + TAIL)
        # Allow 10 ms to prime, and the time that capture is active alone.
        self.silence_limit = rate // 100
        if split and schedule.first[PLAYBACK] > schedule.first[CAPTURE]:
            self.silence_limit += (schedule.first[PLAYBACK] - schedule.first[CAPTURE]) * (rate // 8000 + 1)
        self.tail = 0
        self.loopback = loopback
        self.latency = None
        self.schedule = schedule
        self.retention = CaptureRetention(rate) if schedule and schedule.retention else None
        if self.retention:
            assert loopback, "Capture retention requires a digital loopback stream"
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

    def record(self, tick, offset, ep, payload, timestamp=None):
        if self.start is None:
            self.start = tick
        if self.schedule:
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

        size, remainder = divmod(len(payload), self.channels * self.subslot[ep])
        assert not remainder and (self.rate - 1) // 8000 <= size <= self.rate // 8000 + 1, (
            tick, ep, len(payload))
        signal = self.signal
        self.sizes[ep][size] += 1
        plan = self.schedule
        recover = False
        if ep == CAPTURE and plan and plan.recovery:
            at, length = plan.window(tick - self.start)
            # Recovery must end 5 ms after the last omission, unless the stream ends first.
            recover = length and at <= tick - self.start and (plan.end or tick - self.start < at + length + 40)
            missed_out, missed_in = plan.missed(PLAYBACK, at), plan.missed(CAPTURE, at)
            if self.retention and length and tick - self.start == at + length:
                self.retention.resume(at, self.frames[CAPTURE] - self.silence)
        if self.tone and ep == CAPTURE:
            index = tick - self.start
            if plan.first[CAPTURE] + Tone.SETTLE <= index < plan.last[CAPTURE] - Tone.GUARD:
                for samples in frames(payload, self.subslot[ep], self.channels):
                    self.tone.frame(samples)
        if self.loopback:
            # Check both directions against the same sequence, independent of
            # packet boundaries. Only the first IN frames can be silent.
            for index, samples in enumerate(frames(payload, self.subslot[ep], self.channels), self.frames[ep]):
                frame = index
                if ep == CAPTURE:
                    frame -= self.silence + self.muted + self.tail
                    if not frame and not any(samples):
                        self.silence += 1
                        continue
                    if self.first_free and not frame and not self.lost:
                        # The frames before this one played while capture was not
                        # active. The device has not more than 5 ms of audio in it.
                        self.lost = signal.frame(samples[0])
                        assert self.frames[PLAYBACK] - 40 * (self.rate // 8000 + 1) <= self.lost, (
                            f"First frame {self.lost} at {tick}, after {self.frames[PLAYBACK]} playback frames")
                        self.first_free = False
                    frame += self.lost
                    # After the last playback frame only silence can follow.
                    if (self.count[PLAYBACK] == self.playback_packets
                            and frame == self.frames[PLAYBACK] and not any(samples)):
                        self.tail += 1
                        continue
                    if recover:
                        # At the end of a stream there is no limit: the device can
                        # keep frames that it did not play or send.
                        if (missed_out or plan.end) and not any(samples):
                            self.muted += 1
                            self.gap_muted[at] += 1
                            assert plan.end or self.gap_muted[at] <= (missed_out + 32) * (self.rate // 8000 + 1), (
                                f"Excessive silence at {tick} after {missed_out} missed OUT")
                            self.recovered = tick - self.start + 1
                            continue
                        if missed_in or plan.end:
                            gap = (signal.frame(samples[0]) - frame) % (signal.mask + 1)
                            if gap:
                                if self.retention:
                                    packet = tick - self.start - at - length
                                    self.retention.step(at, packet, index - self.frames[CAPTURE], gap)
                                self.lost += gap
                                self.gap_loss[at] += gap
                                limit = self.frames[PLAYBACK] if plan.end else (missed_in + 32) * (self.rate // 8000 + 1)
                                assert self.gap_loss[at] <= limit, (
                                    f"Repeated frame or excessive loss at {tick}: delta "
                                    f"{gap if gap <= signal.mask // 2 else gap - signal.mask - 1} after {missed_in} missed IN")
                                frame += gap
                                self.recovered = tick - self.start
                    assert frame < self.frames[PLAYBACK], (tick, "IN ahead of OUT")
                for channel, sample in enumerate(samples, 1):
                    expected = signal.sample(channel, frame)
                    if self.gains and ep == CAPTURE:
                        error = self.gains.check(tick - self.start, channel - 1, expected, sample)
                        assert not error, (
                            f"{self.rate} Hz microframe {tick}, EP {ep:02x} frame {index} channel {channel}: {error}")
                        continue
                    assert sample == expected, (
                        f"{self.rate} Hz microframe {tick}, EP {ep:02x} frame {index} "
                        f"channel {channel}: expected {expected:08x}, got {sample:08x}")
                if self.latency and ep == CAPTURE:
                    self.latency.receive(frame, tick - self.start, timestamp)
            if self.latency and ep == PLAYBACK:
                self.latency.send(self.frames[ep], size, tick - self.start, timestamp)
        self.frames[ep] += size

    def finish(self, seconds):
        for ep, period in PERIOD.items():
            assert self.count[ep] == self.packets[ep], (ep, self.count[ep])
            if not self.packets[ep]:
                continue  # This interface is not set in the stream.
            offsets = self.offsets[ep]
            print(f"Beagle: {ep:02x} {self.count[ep]} packets, offset from SOF "
                  f"{min(offsets)/60:.3f}..{max(offsets)/60:.3f} us")
        self.order[" ".join(self.tokens)] += 1
        if self.feedback:
            print(f"Beagle: {self.rate} Hz feedback Q16 {min(self.feedback)}..{max(self.feedback)}, "
                  f"token order {dict(self.order)}")
        for ep, sizes in self.sizes.items():
            print(f"Beagle: {ep:02x} frames per packet {dict(sizes)}")
            assert abs(self.frames[ep] - self.packets[ep] * self.rate // 8000) <= max(20, 80 * seconds)
        if self.tone and self.packets[CAPTURE]:
            self.tone.check()
            print(f"Beagle: captured tone in {self.tone.blocks} blocks of 10 ms, crossings "
                  f"{self.tone.least[0]}..{self.tone.most[0]} and {self.tone.least[1]}..{self.tone.most[1]}")
        if self.loopback:
            if self.gains:
                self.gains.finish()
            if self.retention:
                self.retention.finish(self.schedule.gaps)
            assert self.silence <= self.silence_limit and self.silence < self.frames[CAPTURE]
            returned = self.frames[CAPTURE] - self.silence - self.muted - self.tail
            # With an omission at the end, the last frames need not return.
            complete = returned + self.lost == self.frames[PLAYBACK]
            if self.open_end or (self.schedule and self.schedule.end):
                complete = 0 < returned and returned + self.lost <= self.frames[PLAYBACK]
            assert complete, (
                f"Returned {returned + self.lost} of {self.frames[PLAYBACK]} playback frames")
            matched = returned * self.channels
            if self.schedule and self.schedule.recovery:
                print(f"Beagle recovery: lost {self.lost}, muted {self.muted}, end tick {self.recovered}")
            print(f"Beagle: {self.silence} silent frames, {matched} matching samples, "
                  f"{self.tail} silent frames after the last playback frame")


def check_trace(path, mode, rates, seconds, schedule=None, formats=None, mixer=False, latency=None,
                channels=CHANNELS, controls=None, midi=None):
    """``formats`` has the alternate settings of playback and capture for each stream.

    ``controls`` has the feature unit requests that the host sends in each stream.

    ``midi`` is a ``midi.MidiTraffic`` for a device with MIDI endpoints. It
    checks the MIDI transactions between the audio transactions.

    With ``mixer`` the host sets the clock and the mixer loop before the first stream.
    """
    # Expected controls for 2AMi8o8xxxxxx: clock 41, capture interface 2,
    # playback interface 1. Check completion of each status stage as well.
    interface = {CAPTURE: 2, PLAYBACK: 1}
    events = (schedule.interface_events() if schedule else
              [(CAPTURE, 1), (PLAYBACK, 1), (PLAYBACK, 0), (CAPTURE, 0)])
    formats = formats or [DEFAULT] * len(rates)
    assert len(formats) == len(rates)
    expected = [("set", rates[0]), ("get", rates[0])] if mixer else []
    previous = rates[0] if mixer else None
    units, unit = [], None  # SET CUR requests to units other than the clock.
    for rate, (playback, capture) in zip(rates, formats):
        if rate != previous:
            expected.append(("set", rate))
        expected.append(("get", rate))
        expected.extend((interface[ep], alt and (capture if ep == CAPTURE else playback)) for ep, alt in events)
        previous = rate
    active = set()  # Interfaces with alternate setting 1.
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
    previous = None  # The transaction before this one in its microframe.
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
            previous = "SOF"
            continue
        assert pid in (IN, OUT, SETUP) and sof is not None, f"Invalid token at tick {start}"
        ep = (fields >> 7) & 15
        data_start, data = following(start, "data or response")
        if midi is not None and (pid, ep) in ((OUT, MIDI_OUT), (IN, MIDI_IN)):
            direction = "OUT" if pid == OUT else "IN"
            try:
                if pid == IN and data == bytes([NAK]):
                    midi.naks["IN"] += 1
                else:
                    _, handshake = following(start, "handshake")
                    (midi.out if pid == OUT else midi.into)(data, handshake, start - sof, previous, current is not None)
            except AssertionError as exc:
                raise AssertionError(f"Microframe {tick}: {exc}") from exc
            previous = f"MIDI {direction}"
            continue
        if ep == 0:
            previous = "control"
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
                    if not data[3]:
                        active.discard(data[5])  # No transaction can follow this request.
                elif data[1:3] in (b"\x21\x01", b"\xa1\x01") and data[6] == 0x29:  # CUR of the clock
                    assert data[3:9] == b"\x00\x01\x00\x29\x04\x00", start  # SAM_FREQ
                    control = ("set" if data[1] == 0x21 else "get", None)
                elif data[1:3] == b"\x21\x01":  # CUR of a different unit, such as the mixer
                    unit = (data[6], int.from_bytes(data[3:5], "little"))
            elif unit is not None:
                assert pid == OUT, start
                units.append((*unit, int.from_bytes(data[1:-2], "little")))
                if controls:
                    assert current is not None and current.start is not None, f"Control request outside a stream at {tick}"
                    current.gains.request(tick - current.start, *units[-1])
                unit = None
            elif control is not None:
                request, value = control
                if value is None:
                    assert pid == (IN if request == "get" else OUT) and len(data) == 7, start
                    control = (request, int.from_bytes(data[1:-2], "little"))
                    continue
                assert pid == (OUT if request == "get" else IN) and len(data) == 3, start
                assert expected and control == expected[0], (tick, control, expected[:1])
                expected.pop(0)
                if control[0] in interface.values():
                    if control[1]:
                        active.add(control[0])
                        if current is None:
                            current = AudioStream(rates[completed], mode == "loopback", schedule, seconds,
                                                  mode == "analogue", formats[completed], channels, controls)
                            if current.loopback and latency is not None:
                                current.latency = Latency(current.rate, microframes(seconds), schedule)
                    elif not active:
                        current.finish(seconds)
                        if current.latency:
                            latency.append(current.latency.summary())
                        completed += 1
                        current = None
                control = None
            continue

        ep |= 0x80 if pid == IN else 0
        assert address and fields & 0x7f == address, f"Wrong device at tick {start}"
        assert ep in PERIOD and pid != SETUP and data[0] == DATA0, start
        assert current is not None, f"ISO outside active stream at tick {tick}"
        assert interface[CAPTURE if ep == CAPTURE else PLAYBACK] in active, (
            f"EP {ep:02x} at tick {tick}: its interface is not active")
        try:
            current.record(tick, start - sof, ep, data[1:-2], start)
        except AssertionError as exc:
            raise AssertionError(f"Microframe {tick}, EP {ep:02x}: {exc}") from exc
        previous = {PLAYBACK: "audio OUT", CAPTURE: "audio IN", FEEDBACK: "feedback"}[ep]

    assert not expected and control is None and completed == len(rates), (completed, expected)
    if midi is not None:
        midi.finish()
    requests = [c.request() for c in controls or []] * len(rates)
    assert units == (MIXER_LOOP if mixer else requests), f"Requests to units {units}"
    print(f"Beagle: SOF {min(intervals)/60:.3f}..{max(intervals)/60:.3f} us, EP0 NAKs {naks}")
    assert ack_gaps, "Missing control IN transactions"
    print(f"Beagle: estimated EP0 host ACK gap {min(ack_gaps):.1f}..{max(ack_gaps):.1f} ns")
