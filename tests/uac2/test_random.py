"""Sessions with random parameters, for extended runs only.

``--random-sessions N`` selects these tests. Each session takes all of its
parameters from its seed, thus ``--random-seed`` repeats it. Make a directed
test for each failure. Do not use these tests in a PR run.
"""
import random

import pytest

spec = pytest.mark.testplan

# Device build: channels, sample rates, alternate settings of playback and of capture.
ALL = [44100, 48000, 88200, 96000, 176400, 192000]
LOW = [16000, 32000, 44100, 48000, 96000, 192000]
BUILDS = {
    "reference": (8, ALL, (1,), (1,)),
    "formats": (8, ALL, (1, 2, 3), (1, 2, 3)),
    "stereo": (2, LOW, (1, 2, 3), (1, 2, 3)),
    "mono": (1, LOW, (1, 2, 3), (1, 2, 3)),
    "three": (3, LOW, (1, 2, 3), (1, 2, 3)),
}
SPLITS = ["IN:0-8000,OUT:800-7200", "IN:0-8000,OUT:80-7200", "OUT:0-7200,IN:800-8000", "OUT:0-7200,IN:80-8000",
          "IN:0-4000,OUT:0-8000", "IN:0-8000,OUT:0-4000", "IN:0-6000,OUT:2000-8000", "OUT:0-6000,IN:2000-8000"]


def plan(seed):
    """The build and the arguments of one session."""
    r = random.Random(seed)
    build = r.choice(list(BUILDS))
    channels, rates, out_alts, in_alts = BUILDS[build]
    kind = r.choice(["streams", "streams", "timing", "gap", "gap", "two-gaps", "split"])
    count = r.randint(2, 6) if kind == "streams" else 2 if kind == "split" else r.randint(1, 3)
    seconds = 1 if kind == "split" else r.choice([0.25, 0.5, 1])
    total = int(seconds * 8000)
    chosen = [r.choice(rates) for _ in range(count)]
    if kind == "split":
        chosen = [chosen[0]] * 2
    schedule = {}
    if len(out_alts) > 1 and kind != "split":
        schedule["formats"] = [(r.choice(out_alts), r.choice(in_alts)) for _ in chosen]
    if kind == "split":
        schedule.update(order="IN:14,FB:42,OUT:70", split=r.choice(SPLITS))
    elif kind != "streams" or r.random() < 0.3:
        profile = r.choice(["fixed", "fixed", "extreme", "move-in", "move-out", "move-fb", "random", "sweep"])
        if profile == "fixed":
            order = r.sample(["IN", "FB", "OUT"], 3)
            schedule.update(order=",".join(f"{name}:{14 + 28 * i}" for i, name in enumerate(order)),
                            jitter=r.choice([0, 0, 2, 4]))
        else:
            schedule.update(order=profile, prime=80 if profile in ("random", "sweep") else 0, seed=r.randint(1, 1000000))
    if kind in ("gap", "two-gaps"):
        # An omission starts after 10 ms and ends 20 ms before the end of the stream.
        def gap(endpoint):
            length = r.choice([1, 2, 3, 4, 6, 8, 12, 16, 24, 32, 48, 64, 96, 128])
            length = min(length, total - 400)
            return f"{endpoint}:{r.randrange(80, total - 160 - length)}:{length}"

        endpoints = r.sample(["IN", "OUT"], 2) if kind == "two-gaps" else [r.choice(["IN", "OUT"])]
        schedule.update(skip="+".join(gap(endpoint) for endpoint in endpoints), recovery=1)
        if schedule.get("prime"):
            schedule["prime"] = 80
    if schedule.get("order") and "formats" in schedule:
        # With a token schedule at 176.4 kHz or 192 kHz, the host has time only for
        # the default format. With other formats it can send a transaction late.
        schedule["formats"] = [(1, 1) if rate >= 176400 else pair for rate, pair in zip(chosen, schedule["formats"])]
    return build, channels, chosen, seconds, schedule


@spec("S_RANDOM_SESSION")
def test_random_session(uac2_build, random_seed):
    build, channels, rates, seconds, schedule = plan(random_seed)
    print(f"Random session {random_seed}: {build}, {rates}, {seconds} s, {schedule}")
    uac2_build(build, channels, rates, seconds, **schedule)
