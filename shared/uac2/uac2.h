#ifndef UAC2_H_
#define UAC2_H_

#include "xuh_host.h"

/* XK-AUDIO-316-MC, such as 2AMi8o8xxxxxx: one to eight channels of Type I
 * PCM, with the same number for playback and for capture. Each alternate
 * setting has its own subslot size of two, three or four bytes. */
enum {
    MAX_CHANNELS = 8, MAX_ALTERNATES = 3,
    MICROFRAMES = 8000, MAX_FRAMES = 192000 / MICROFRAMES + 1,
    FB_INTERVAL = 4, FB_PERIOD = 1 << (FB_INTERVAL - 1)
};

/* One alternate setting. An alternate that the device does not have, or
 * that is not PCM with the channel count of the device, has a subslot of
 * zero. */
typedef struct {
    unsigned subslot, bits; /* Bytes for each sample, and bits that it uses */
    unsigned capacity;      /* wMaxPacketSize */
} Format;

enum { OUT_STREAM, IN_STREAM };

typedef struct {
    XUH_Ep out, in, feedback;
    unsigned playback, capture; /* AudioStreaming interface numbers */
    unsigned clockIndex, rate;
    unsigned channels;          /* Of each frame, in the two directions */
    Format formats[2][MAX_ALTERNATES + 1]; /* By direction and alternate setting */
    unsigned alternate[2];                 /* Alternate setting of each stream */
} Audio;

/* Selects alternate setting 1 of each interface. */
XUH_Status audio_init(Audio *audio, XUH_Host *host, const XUH_Device *device);
/* The alternate settings that audio_start() and the next streams use. */
XUH_Status audio_select(Audio *audio, unsigned playback, unsigned capture);
static inline const Format *audio_format(const Audio *audio, unsigned direction)
{
    return &audio->formats[direction][audio->alternate[direction]];
}
/* Interfaces to set or clear: bits of AUDIO_CAPTURE and AUDIO_PLAYBACK. */
enum { AUDIO_CAPTURE = 1, AUDIO_PLAYBACK = 2, AUDIO_BOTH = 3 };

/* Set the clock to this rate, if it has a different rate, and read it back. */
XUH_Status audio_clock(Audio *audio, XUH_Host *host, unsigned rate);
/* Set the mixer of the device: the first analogue output has only the
 * first analogue input, through mix 1. The other channels do not change. */
XUH_Status audio_mixer_loop(const Audio *audio, XUH_Host *host);
XUH_Status audio_start(Audio *audio, XUH_Host *host, unsigned rate, unsigned interfaces);
XUH_Status audio_stop(const Audio *audio, XUH_Host *host, unsigned interfaces);

#endif
