#ifndef UAC2_H_
#define UAC2_H_

#include "xuh_host.h"

/* XK-AUDIO-316-MC, 2AMi8o8xxxxxx: Type I PCM in four-byte subslots. */
enum {
    CHANNELS = 8, FRAME_BYTES = CHANNELS * 4,
    MICROFRAMES = 8000, MAX_FRAMES = 192000 / MICROFRAMES + 1,
    FB_INTERVAL = 4, FB_PERIOD = 1 << (FB_INTERVAL - 1)
};

typedef struct {
    XUH_Ep out, in, feedback;
    unsigned playback, capture; /* AudioStreaming interface numbers */
    unsigned clockIndex, capacity, rate;
} Audio;

XUH_Status audio_init(Audio *audio, XUH_Host *host, const XUH_Device *device);
/* Interfaces to set or clear: bits of AUDIO_CAPTURE and AUDIO_PLAYBACK. */
enum { AUDIO_CAPTURE = 1, AUDIO_PLAYBACK = 2, AUDIO_BOTH = 3 };

XUH_Status audio_start(Audio *audio, XUH_Host *host, unsigned rate, unsigned interfaces);
XUH_Status audio_stop(const Audio *audio, XUH_Host *host, unsigned interfaces);

#endif
