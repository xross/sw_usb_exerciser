#include <stdio.h>
#include "uac2.h"

enum {
    AUDIO = 1, CONTROL = 1, STREAMING = 2, UAC2 = 0x20,
    INTERFACE = 4, CS_INTERFACE = 0x24,
    CLOCK_SOURCE = 10, AS_GENERAL = 1, FORMAT_TYPE = 2,
    ISO_ASYNC = 0x05, ISO_FEEDBACK = 0x11,
    CUR = 1, SAM_FREQ = 0x0100, SET_INTERFACE = 11
};

/* The host records standard descriptors. Read configuration zero again for
 * the clock source and the PCM format of each alternate setting. */
static XUH_Status check_format(XUH_Host *host, Audio *audio, unsigned control,
                               unsigned *clockIndex)
{
    uint8_t config[XUH_CONFIG_DESC_MAX];
    unsigned size;
    XUH_Status status = XUH_Host_ControlIn(host, 0x80, 6, 0x0200, 0, config,
                                           sizeof(config), &size);
    if (status != XUH_OK) return status;
    if (size < 9 || config[0] != 9 || config[1] != 2 ||
        size != (config[2] | (unsigned)config[3] << 8))
        return XUH_ERR_PROTOCOL;

    Format *format = NULL;
    int ac = 0, pcm = 0;
    *clockIndex = 0;
    for (unsigned i = 0; i < size; i += config[i]) {
        const uint8_t *d = config + i;
        if (d[0] < 2 || d[0] > size - i) return XUH_ERR_PROTOCOL;
        if (d[1] == INTERFACE) {
            if (d[0] < 9) return XUH_ERR_PROTOCOL;
            ac = d[2] == control && d[3] == 0;
            format = NULL;
            pcm = 0;
            if (d[3] >= 1 && d[3] <= MAX_ALTERNATES) {
                if (d[2] == audio->playback) format = &audio->formats[OUT_STREAM][d[3]];
                if (d[2] == audio->capture) format = &audio->formats[IN_STREAM][d[3]];
            }
        } else if (d[1] == CS_INTERFACE) {
            if (d[0] < 3) return XUH_ERR_PROTOCOL;
            if (ac && d[2] == CLOCK_SOURCE) {
                if (d[0] < 8 || !d[3]) return XUH_ERR_PROTOCOL;
                /* Only the single programmable internal clock profile. */
                if (*clockIndex || (d[4] & 3) != 3 || (d[5] & 3) != 3)
                    return XUH_ERR_UNSUPPORTED;
                *clockIndex = ((unsigned)d[3] << 8) | control;
            } else if (format && d[2] == AS_GENERAL) {
                if (d[0] < 16) return XUH_ERR_PROTOCOL;
                pcm = d[5] == 1 && (d[6] & 1) && d[10] == CHANNELS;
            } else if (format && d[2] == FORMAT_TYPE) {
                if (d[0] < 6) return XUH_ERR_PROTOCOL;
                /* The sample uses all of its subslot, or 24 bits of four bytes. */
                if (pcm && d[3] == 1 && d[4] >= 2 && d[4] <= 4 &&
                        (d[5] == d[4] * 8 || (d[4] == 4 && d[5] == 24))) {
                    format->subslot = d[4];
                    format->bits = d[5];
                }
            }
        }
    }
    return *clockIndex && audio->formats[OUT_STREAM][1].subslot &&
           audio->formats[IN_STREAM][1].subslot ? XUH_OK : XUH_ERR_UNSUPPORTED;
}

/* The bytes of an endpoint in a microframe. A high-bandwidth endpoint has
 * two or three transactions: bits 12 and 11 of wMaxPacketSize give their
 * number after the first, and bits 10 to 0 the bytes of one. */
static unsigned interval_bytes(unsigned maxPacketSize)
{
    return (maxPacketSize & 0x7ffu) * (((maxPacketSize >> 11) & 3u) + 1);
}

/* An endpoint has one configuration for all alternate settings: the
 * wMaxPacketSize of the one with the most bytes. */
static XUH_Status bind_iso(XUH_Host *host, const XUH_EndpointInfo *ep, unsigned maxPacketSize, XUH_Ep *slot)
{
    XUH_Status status = XUH_Host_ClaimEndpoint(host, ep->address, slot);
    if (status != XUH_OK) return status;
    if (XUH_ConfigureIsoEndpoint(*slot, maxPacketSize, ep->interval))
        return XUH_ERR_UNSUPPORTED;
    return XUH_OK;
}

static XUH_Status set_alt(XUH_Host *host, unsigned interface, unsigned alt)
{
    return XUH_Host_ControlNoData(host, 0x01, SET_INTERFACE, alt, interface);
}

XUH_Status audio_init(Audio *audio, XUH_Host *host, const XUH_Device *device)
{
    int ac = XUH_Device_FindInterface(device, AUDIO, CONTROL, UAC2);
    if (ac < 0 || device->speed != XUH_SPEED_HIGH) return XUH_ERR_UNSUPPORTED;
    const XUH_EndpointInfo *out = NULL, *in = NULL, *fb = NULL;
    unsigned fbInterface = 0;
    static const Audio none;
    *audio = none;
    /* Alternate setting 1 gives the endpoints of the two interfaces. */
    for (unsigned i = 0; i < device->interfaceCount; ++i) {
        const XUH_InterfaceInfo *itf = &device->interfaces[i];
        if (itf->classCode != AUDIO || itf->subClass != STREAMING ||
            itf->protocol != UAC2 || itf->alternate != 1) continue;
        for (unsigned j = 0; j < itf->endpointCount; ++j) {
            const XUH_EndpointInfo *ep = &itf->endpoints[j];
            if (ep->attributes == ISO_FEEDBACK && (ep->address & XUH_DIR_IN)) {
                if (fb || ep->interval != FB_INTERVAL || ep->maxPacketSize != 4)
                    return XUH_ERR_UNSUPPORTED;
                fb = ep;
                fbInterface = itf->number;
            } else if (ep->attributes == ISO_ASYNC) {
                if (ep->interval != 1) return XUH_ERR_UNSUPPORTED;
                if (ep->address & XUH_DIR_IN) {
                    if (in) return XUH_ERR_UNSUPPORTED;
                    in = ep;
                    audio->capture = itf->number;
                } else {
                    if (out) return XUH_ERR_UNSUPPORTED;
                    out = ep;
                    audio->playback = itf->number;
                }
            }
        }
    }
    if (!in || !out || !fb || fbInterface != audio->playback ||
        audio->capture == audio->playback || in->address == fb->address)
        return XUH_ERR_UNSUPPORTED;

    XUH_Status status = check_format(host, audio, device->interfaces[ac].number, &audio->clockIndex);
    if (status != XUH_OK) return status;
    /* The packet size of the same endpoints in each alternate setting. */
    unsigned capacity[2] = {0, 0}, packet[2] = {0, 0};
    for (unsigned i = 0; i < device->interfaceCount; ++i) {
        const XUH_InterfaceInfo *itf = &device->interfaces[i];
        unsigned direction = itf->number == audio->capture ? IN_STREAM : OUT_STREAM;
        if ((itf->number != audio->playback && itf->number != audio->capture) ||
            itf->alternate < 1 || itf->alternate > MAX_ALTERNATES) continue;
        Format *format = &audio->formats[direction][itf->alternate];
        for (unsigned j = 0; j < itf->endpointCount; ++j) {
            const XUH_EndpointInfo *ep = &itf->endpoints[j];
            if (ep->address == (direction == IN_STREAM ? in : out)->address && ep->attributes == ISO_ASYNC) {
                format->packet = ep->maxPacketSize;
                format->capacity = interval_bytes(ep->maxPacketSize);
            }
        }
        /* An alternate setting without the data endpoint cannot stream. */
        if (!format->capacity) format->subslot = 0;
        if (format->subslot && format->capacity > capacity[direction]) {
            capacity[direction] = format->capacity;
            packet[direction] = format->packet;
        }
        if (format->subslot)
            printf("UAC2: %s alternate %u, %u-byte subslots, %u bits, %u-byte packets, %u in a microframe\n",
                   direction == IN_STREAM ? "IN" : "OUT", (unsigned)itf->alternate, format->subslot,
                   format->bits, format->packet & 0x7ffu, format->capacity / (format->packet & 0x7ffu));
    }
    status = audio_select(audio, 1, 1);
    if (status != XUH_OK) return status;
    status = bind_iso(host, out, packet[OUT_STREAM], &audio->out);
    if (status != XUH_OK) return status;
    status = bind_iso(host, in, packet[IN_STREAM], &audio->in);
    if (status != XUH_OK) return status;
    printf("UAC2: clock %u, OUT %02x IN %02x feedback %02x\n",
           audio->clockIndex >> 8, out->address, in->address, fb->address);
    return bind_iso(host, fb, fb->maxPacketSize, &audio->feedback);
}

XUH_Status audio_select(Audio *audio, unsigned playback, unsigned capture)
{
    if (playback < 1 || playback > MAX_ALTERNATES || capture < 1 || capture > MAX_ALTERNATES ||
        !audio->formats[OUT_STREAM][playback].subslot || !audio->formats[IN_STREAM][capture].subslot)
        return XUH_ERR_UNSUPPORTED;
    audio->alternate[OUT_STREAM] = playback;
    audio->alternate[IN_STREAM] = capture;
    return XUH_OK;
}

XUH_Status audio_clock(Audio *audio, XUH_Host *host, unsigned rate)
{
    /* XCORE and UAC2 both use little-endian sample rates. */
    uint32_t readback;
    unsigned received;
    XUH_Status status;
    /* A same-rate restart must not reinitialise the clock. */
    if (rate != audio->rate) {
        status = XUH_Host_ControlOut(host, 0x21, CUR, SAM_FREQ, audio->clockIndex,
                                     (const uint8_t *)&rate, sizeof(rate));
        if (status != XUH_OK) return status;
    }
    status = XUH_Host_ControlIn(host, 0xa1, CUR, SAM_FREQ, audio->clockIndex,
                                (uint8_t *)&readback, sizeof(readback), &received);
    if (status != XUH_OK) return status;
    if (received != sizeof(readback) || readback != rate) return XUH_ERR_PROTOCOL;
    audio->rate = rate;
    return XUH_OK;
}

XUH_Status audio_mixer_loop(const Audio *audio, XUH_Host *host)
{
    /* The mixer unit and the output channel map of lib_xua, with eight
     * mixes. The inputs of a mix are the playback channels, then the
     * analogue inputs. A mixer node is input * MIXES + mix. The sources of
     * an output are the same inputs, then the mixes. */
    enum { MIXER_UNIT = 60, OUTPUT_MAP = 51, MIXER_CONTROL = 1, MIXES = 8, SILENT = 0x8000 };
    static const struct { uint16_t unit, value, data; } requests[] = {
        {MIXER_UNIT, MIXER_CONTROL << 8 | (0 * MIXES + 0), SILENT},    /* No playback channel 1 in mix 1 */
        {MIXER_UNIT, MIXER_CONTROL << 8 | (CHANNELS * MIXES + 0), 0},  /* Analogue input 1 in mix 1, 0 dB */
        {OUTPUT_MAP, 0, 2 * CHANNELS},                                 /* Analogue output 1 from mix 1 */
    };
    for (unsigned i = 0; i < sizeof(requests) / sizeof(requests[0]); ++i) {
        XUH_Status status = XUH_Host_ControlOut(host, 0x21, CUR, requests[i].value,
                                                requests[i].unit << 8 | (audio->clockIndex & 0xff),
                                                (const uint8_t *)&requests[i].data, 2);
        if (status != XUH_OK) return status;
    }
    return XUH_OK;
}

XUH_Status audio_monitor_playback(const Audio *audio, XUH_Host *host)
{
    /* The capture channel map of lib_xua. The sources of a capture channel
     * are the playback channels, then the inputs of the device, then the
     * mixes. */
    enum { CAPTURE_MAP = 52 };
    for (unsigned channel = 0; channel < CHANNELS; ++channel) {
        const uint16_t source = (uint16_t)channel;
        XUH_Status status = XUH_Host_ControlOut(host, 0x21, CUR, channel,
                                                CAPTURE_MAP << 8 | (audio->clockIndex & 0xff),
                                                (const uint8_t *)&source, 2);
        if (status != XUH_OK) return status;
    }
    return XUH_OK;
}

XUH_Status audio_start(Audio *audio, XUH_Host *host, unsigned rate, unsigned interfaces)
{
    for (unsigned direction = OUT_STREAM; direction <= IN_STREAM; ++direction) {
        const Format *format = audio_format(audio, direction);
        if (format->capacity < (rate / MICROFRAMES + 1) * CHANNELS * format->subslot)
            return XUH_ERR_UNSUPPORTED;
    }
    XUH_Status status = audio_clock(audio, host, rate);
    if (status != XUH_OK) return status;
    if (interfaces & AUDIO_CAPTURE) {
        status = set_alt(host, audio->capture, audio->alternate[IN_STREAM]);
        if (status != XUH_OK) return status;
    }
    if (interfaces & AUDIO_PLAYBACK) {
        status = set_alt(host, audio->playback, audio->alternate[OUT_STREAM]);
        if (status != XUH_OK && (interfaces & AUDIO_CAPTURE)) set_alt(host, audio->capture, 0);
    }
    return status;
}

XUH_Status audio_stop(const Audio *audio, XUH_Host *host, unsigned interfaces)
{
    XUH_Status playback = XUH_OK, capture = XUH_OK;
    if (interfaces & AUDIO_PLAYBACK) playback = set_alt(host, audio->playback, 0);
    if (interfaces & AUDIO_CAPTURE) capture = set_alt(host, audio->capture, 0);
    return playback != XUH_OK ? playback : capture;
}
