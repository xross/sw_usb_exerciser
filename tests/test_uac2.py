"""One session with settings from the environment. See doc/rst/manual.rst."""
import os

from uac2 import session as uac2_session


def test_uac2(tmp_path):
    env = os.environ
    # One pair of alternate settings for all streams, or one pair for each rate.
    formats = [tuple(map(int, pair.split(":"))) for pair in env.get("XUH_AUDIO_FORMATS", "").split(",") if pair]
    uac2_session.run(tmp_path, env["XUH_AUDIO_MODE"],
                     [int(r) for r in env.get("XUH_AUDIO_RATES", "48000").split(",")],
                     float(env.get("XUH_AUDIO_SECONDS", "2")),
                     order=env.get("XUH_AUDIO_SCHEDULE"),
                     jitter=int(env.get("XUH_AUDIO_JITTER_US", "0")),
                     skip=env.get("XUH_AUDIO_SKIP"),
                     seed=int(env.get("XUH_AUDIO_SEED", "1")),
                     recovery=int(env.get("XUH_AUDIO_RECOVERY", "0")),
                     prime=int(env.get("XUH_AUDIO_PRIME", "0")),
                     repeat=int(env.get("XUH_AUDIO_REPEAT", "1")),
                     end=int(env.get("XUH_AUDIO_END", "0")),
                     split=env.get("XUH_AUDIO_SPLIT"),
                     formats=(formats[0] if len(formats) == 1 else formats) or None,
                     build=env.get("XUH_AUDIO_BUILD") or
                     ("formats" if formats else "mixer" if env.get("XUH_AUDIO_MIXER") else None),
                     mixer=bool(env.get("XUH_AUDIO_MIXER")))
