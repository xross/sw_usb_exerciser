"""Round-trip timing for frames that passed the digital loopback check."""
from collections import Counter, deque


def median(histogram):
    """Median in analyser ticks. Do not expand the histogram for long runs."""
    size = sum(histogram.values())
    middle = iter(((size - 1) // 2, size // 2))
    target = next(middle)
    total = result = 0
    for ticks, count in sorted(histogram.items()):
        total += count
        while target < total:
            result += ticks
            target = next(middle, None)
            if target is None:
                return result / 2


class Latency:
    """Match absolute frame numbers, including across sample counter wraps.

    The trace checker has already validated each channel and any permitted
    loss. This observer cannot change the checker's expected frame.
    """

    def __init__(self, rate, duration, schedule):
        self.rate = rate
        self.sent = deque()
        self.elapsed = Counter()
        self.step = max(1, duration // 320)
        self.bins = {}
        self.gaps = schedule.gaps if schedule and schedule.sweep and schedule.recovery else {}
        self.by_tick = {}
        self.total_delay = 0
        self.delays = Counter()  # Frames with each delay.

    def send(self, first, count, tick, timestamp):
        self.sent.append((first, first + count, tick, timestamp))

    def receive(self, frame, tick, timestamp):
        while self.sent and frame >= self.sent[0][1]:
            self.sent.popleft()
        assert self.sent and self.sent[0][0] <= frame, f"No OUT transaction for frame {frame}"
        _, _, sent_tick, sent_time = self.sent[0]
        elapsed = timestamp - sent_time
        assert elapsed > 0, f"Frame {frame} returned before OUT"
        self.elapsed[elapsed] += 1
        # Count SOFs between the two tokens. Moving a token within its
        # microframe changes the raw time but not this measurement.
        delay = tick - sent_tick
        self.total_delay += delay
        self.delays[delay] += 1
        bucket = tick // self.step
        # Each time bin: first microframe, minimum, maximum, sum and count.
        if bucket not in self.bins:
            self.bins[bucket] = [tick, delay, delay, delay, 1]
        else:
            point = self.bins[bucket]
            if delay < point[1]:
                point[1] = delay
            if delay > point[2]:
                point[2] = delay
            point[3] += delay
            point[4] += 1
        if self.gaps:
            total, count = self.by_tick.get(tick, (0, 0))
            self.by_tick[tick] = total + delay, count + 1

    def window(self, start):
        """Frame-weighted mean delay over 10 ms of uninterrupted capture."""
        total = count = 0
        for tick in range(start, start + 80):
            assert tick in self.by_tick, f"No matched frames at stream microframe {tick}"
            value, size = self.by_tick[tick]
            total += value
            count += size
        return total * self.rate / (8000 * count)

    def summary(self):
        assert self.elapsed, "No matched audio frames for latency measurement"
        low, high = min(self.elapsed), max(self.elapsed)
        frames = sum(self.elapsed.values())
        result = dict(frames=frames, mean_frames=self.total_delay * self.rate / (8000 * frames),
                      min_us=low / 60, max_us=high / 60,
                      median_us=median(self.elapsed) / 60, peak_to_peak_us=(high - low) / 60,
                      spread=dict(self.delays),
                      series=[[at, least, most, total / count]
                              for at, least, most, total, count in self.bins.values()])
        if self.gaps:
            baseline = self.window(min(self.gaps) - 80)
            result.update(baseline=baseline, recovery=[])
            for at, length in self.gaps.items():
                before = self.window(at - 80)
                after = self.window(at + length + 40)
                result["recovery"].append(dict(at=at, missed=length, before=before, after=after,
                                               drift=after - baseline))
        return result


def check_recovery(measurement, tolerance):
    """Check every gap against the first baseline, not a moving reference."""
    assert len(measurement.get("recovery", [])) == 128, "Incomplete latency sweep"
    for reference in ("baseline", "before"):
        def change(gap):
            prior = measurement["baseline"] if reference == "baseline" else gap["before"]
            return abs(gap["after"] - prior)

        worst = max(measurement["recovery"], key=change)
        assert change(worst) <= tolerance, (
            f"Gap {worst['missed']}: {change(worst):.3f} frames from {reference} "
            f"(tolerance {tolerance:g} frames)")
