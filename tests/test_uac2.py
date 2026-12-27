"""One session with settings from the environment. See README.rst."""
import os

import uac2_session


def test_uac2(tmp_path):
    env = os.environ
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
                     split=env.get("XUH_AUDIO_SPLIT"))
