#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <syscall.h>
#include "uac2.h"

enum { UNITY = 65536, MAX_STREAMS = 32 };

static uint32_t playback[MAX_FRAMES * CHANNELS];
static uint32_t capture[XUH_ISO_IN_BUFFER_BYTES / 4];
static uint32_t feedback[XUH_ISO_IN_BUFFER_BYTES / 4];

typedef struct {
    unsigned count, first, last, gaps, errors;
    int first_error;
    unsigned target;
} Statistics;

/* Zero offsets select the normal host scheduler. With a program, each
 * endpoint can prepare its next service independently of the other two. */
enum { PLAYBACK = 1, CAPTURE, FEEDBACK };
static struct {
    unsigned offset[4], jitter, skip, at, start;
} plan;

static int submit(Statistics *s, unsigned endpoint, XUH_Ep ep, uint32_t *data, unsigned length)
{
    if (!plan.offset[endpoint])
        return endpoint == PLAYBACK ? XUH_SubmitOut(ep, (uint8_t *)data, length)
                                    : XUH_SubmitIn(ep, (uint8_t *)data);

    unsigned period = endpoint == FEEDBACK ? FB_PERIOD : 1;
    unsigned index = s->count * period;
    if (endpoint == plan.skip && index >= plan.at) index += period;
    /* The data endpoints start on the next SOF. Only feedback has to wait
     * for the frame boundary; delaying capture can overflow the DUT FIFO. */
    if (endpoint == FEEDBACK) index += -plan.start & (FB_PERIOD - 1u);
    s->target = plan.start + index;
    /* Alternate early and late, reversing phase each USB frame so the
     * once-per-frame feedback endpoint also sees both extremes. */
    unsigned us = plan.offset[endpoint] - plan.jitter;
    if ((index ^ (index >> 3)) & 1) us += 2 * plan.jitter;
    return XUH_SubmitIsoAt(ep, (uint8_t *)data, length, s->target, us * 100);
}

#ifdef UAC2_LOOPBACK
/* Preserve the channel tag when the 17-bit frame counter wraps. */
static uint32_t sample(unsigned frame, unsigned channel)
{
    return ((channel + 1) << 25) | ((frame & 0x1ffff) << 8);
}

static unsigned checked, mismatches, silence;
static unsigned first_frame, first_channel;
static uint32_t first_expected, first_received;

static void compare(unsigned ch, uint32_t expected, uint32_t received)
{
    if (expected == received) return;
    if (!mismatches) {
        first_frame = silence + checked;
        first_channel = ch;
        first_expected = expected;
        first_received = received;
    }
    ++mismatches;
}

static void check_frame(const uint32_t *data)
{
    /* Allow silence while the playback FIFO and I2S path fill. */
    if (!checked && !data[0]) {
        for (unsigned ch = 1; ch < CHANNELS; ++ch) compare(ch, 0, data[ch]);
        ++silence;
        return;
    }
    for (unsigned ch = 0; ch < CHANNELS; ++ch)
        compare(ch, sample(checked, ch), data[ch]);
    ++checked;
}

static void reset_signal(unsigned rate)
{
    (void)rate;
    checked = mismatches = silence = 0;
}

static int check_signal(unsigned rate)
{
    printf("Loopback frames %u startup silence %u mismatched samples %u\n",
           checked, silence, mismatches);
    if (mismatches)
        printf("First mismatch at capture frame %u channel %u: expected %08x got %08x\n",
               first_frame, first_channel + 1, (unsigned)first_expected, (unsigned)first_received);
    return mismatches || silence > rate / 100 || !checked; /* Allow 10 ms to prime. */
}
#else
/* Resample the 48-point sine table at 1 kHz. */
static unsigned tone_rate;
static uint32_t sample(unsigned frame, unsigned channel)
{
    static const int16_t sine[48] = {
            0,  267,  530,  784, 1024, 1247, 1448, 1625, 1774, 1892, 1978, 2030,
         2048, 2030, 1978, 1892, 1774, 1625, 1448, 1247, 1024,  784,  530,  267,
            0, -267, -530, -784,-1024,-1247,-1448,-1625,-1774,-1892,-1978,-2030,
        -2048,-2030,-1978,-1892,-1774,-1625,-1448,-1247,-1024, -784, -530, -267
    };
    if (channel >= 2) return 0;
    unsigned index = ((frame % (tone_rate / 100)) * 48000 / tone_rate) % 48;
    return (uint32_t)sine[index] << 16;
}

static unsigned peak[2], crossings[2], negative[2];

static void check_frame(const uint32_t *data)
{
    for (unsigned ch = 0; ch < 2; ++ch) {
        int value = (int32_t)data[ch] >> 16;
        unsigned magnitude = (unsigned)abs(value);
        if (magnitude > peak[ch]) peak[ch] = magnitude;
        if (value < -64) negative[ch] = 1;
        if (value > 64 && negative[ch]) {
            ++crossings[ch];
            negative[ch] = 0;
        }
    }
}

static void reset_signal(unsigned rate)
{
    tone_rate = rate;
    for (unsigned ch = 0; ch < 2; ++ch)
        peak[ch] = crossings[ch] = negative[ch] = 0;
}

static int check_signal(unsigned rate)
{
    (void)rate;
    printf("Capture peaks %u %u, rising crossings %u %u\n",
           peak[0], peak[1], crossings[0], crossings[1]);
    return 0; /* No external signal required for the USB test. */
}
#endif

static void record(Statistics *s, XUH_Ep ep, unsigned period, int result)
{
    unsigned tick = XUH_GetTransferTick(ep);
    if (!s->count) s->first = tick;
    if (plan.offset[PLAYBACK] ? tick != s->target :
        (s->count && tick - s->last != period)) ++s->gaps;
    s->last = tick;
    ++s->count;
    if (result < 0) {
        if (!s->errors) s->first_error = result;
        ++s->errors;
    }
}

static void report(const char *name, const Statistics *s)
{
    printf("%s: %u packets ticks %u..%u gaps %u errors %u first %d\n",
           name, s->count, s->first, s->last, s->gaps, s->errors, s->first_error);
}

static int stream(const Audio *audio, unsigned seconds)
{
    static const Statistics empty = {0, 0, 0, 0, 0, 0, 0};
    Statistics out = empty, in = empty, fb = empty;
    const unsigned packets = MICROFRAMES * seconds;
    const unsigned rate = audio->rate;
    const unsigned min_frames = (rate - 1) / MICROFRAMES;
    const unsigned max_frames = rate / MICROFRAMES + 1;
    /* Round rate * 65536 / 8000 without overflowing a 32-bit word. */
    const unsigned nominal = (rate * 1024 + 62) / 125;
    unsigned speed = nominal, fraction = 0;
    unsigned min_speed = ~0u, max_speed = 0, bad_fb = 0, bad_in = 0;
    unsigned sent = 0, received = 0;
    int active_out = 0, active_in = 0, active_fb = 0;
    int status = 0;
    reset_signal(rate);
    if (plan.offset[PLAYBACK])
        plan.start = XUH_GetNextTick();

    /* Each slot has its own lifetime. On submission failure drain any other
     * packets before switching the interfaces back to zero bandwidth. */
    do {
        if (active_fb) {
            int n = XUH_PollTransfer(audio->feedback);
            if (n != XUH_XFER_PENDING) {
                active_fb = 0;
                record(&fb, audio->feedback, FB_PERIOD, n);
                if (n == 4 && feedback[0] >= nominal - UNITY / 100 &&
                    feedback[0] <= nominal + UNITY / 100) {
                    speed = feedback[0];
                    if (speed < min_speed) min_speed = speed;
                    if (speed > max_speed) max_speed = speed;
                } else ++bad_fb;
            }
        }
        if (active_out) {
            int n = XUH_PollTransfer(audio->out);
            if (n != XUH_XFER_PENDING) {
                active_out = 0;
                record(&out, audio->out, 1, n);
            }
        }
        if (active_in) {
            int n = XUH_PollTransfer(audio->in);
            if (n != XUH_XFER_PENDING) {
                active_in = 0;
                record(&in, audio->in, 1, n);
                if (n < (int)(min_frames * FRAME_BYTES) || n > (int)(max_frames * FRAME_BYTES) ||
                    n % FRAME_BYTES) {
                    ++bad_in;
                } else {
                    received += (unsigned)n / FRAME_BYTES;
                    for (unsigned i = 0; i < (unsigned)n / 4; i += CHANNELS)
                        check_frame(capture + i);
                }
            }
        }
        if (!status && !active_out && out.count < packets - (plan.skip == PLAYBACK)) {
            /* HS explicit feedback is 16.16 sample frames per microframe. */
            fraction += speed;
            unsigned frames = fraction >> 16;
            fraction &= UNITY - 1;
            for (unsigned i = 0; i < frames; ++i)
                for (unsigned ch = 0; ch < CHANNELS; ++ch)
                    playback[i * CHANNELS + ch] = sample(sent + i, ch);
            status = submit(&out, PLAYBACK, audio->out, playback, frames * FRAME_BYTES);
            active_out = !status;
            if (active_out) sent += frames;
        }
        if (!status && !active_in && in.count < packets - (plan.skip == CAPTURE)) {
            status = submit(&in, CAPTURE, audio->in, capture, 0);
            active_in = !status;
        }
        if (!status && !active_fb && fb.count < packets / FB_PERIOD - (plan.skip == FEEDBACK)) {
            status = submit(&fb, FEEDBACK, audio->feedback, feedback, 0);
            active_fb = !status;
        }
    } while (active_in || active_out || active_fb);

    report("OUT", &out);
    report("IN", &in);
    report("Feedback", &fb);
    printf("Frames OUT %u IN %u, invalid IN %u feedback %u, feedback Q16 %u..%u\n",
           sent, received, bad_in, bad_fb, min_speed, max_speed);
    if (status) return status;
    return check_signal(rate) || out.gaps || in.gaps || fb.gaps ||
            out.errors || in.errors || fb.errors || bad_in || bad_fb ||
           abs((int)received - (int)(seconds * rate)) > (int)(packets / 100) ||
           abs((int)sent - (int)(seconds * rate)) > (int)(packets / 100);
}

static unsigned argument(const char *arg)
{
    unsigned value = 0;
    while (*arg) {
        if (*arg < '0' || *arg > '9' || value > 480000) return ~0u;
        value = value * 10 + (*arg++ - '0');
    }
    return value;
}

void exercise(chanend c_out[2], chanend c_in[3])
{
    /* Multi-tile XC main takes no arguments. Read xrun's argv on the USB tile. */
    static char *argv[256];
    int argc = _get_cmdline(argv, sizeof(argv));
    unsigned seconds = 2, count = 1;
    unsigned rates[MAX_STREAMS] = {48000};
    int first_rate = 2;
    if (argc > 2 && !strcmp(argv[2], "timed")) first_rate = 9;
    if (argc < 0 || (argc > 1 && argc <= first_rate) || argc > MAX_STREAMS + first_rate) {
        puts("FAIL: expected seconds and up to 32 sample rates");
        exit(1);
    }
    if (argc >= 3) {
        seconds = argument(argv[1]);
        count = argc - first_rate;
        for (unsigned i = 0; i < count; ++i) rates[i] = argument(argv[i + first_rate]);
    }
    if (first_rate == 9) {
        for (unsigned ep = PLAYBACK; ep <= FEEDBACK; ++ep)
            plan.offset[ep] = argument(argv[ep + 2]);
        plan.jitter = argument(argv[6]);
        plan.skip = argument(argv[7]);
        plan.at = argument(argv[8]);
        int valid = plan.jitter <= 40 && plan.skip <= FEEDBACK &&
                    (!plan.skip || (plan.at >= 80 && plan.at < seconds * MICROFRAMES - 80)) &&
                    (plan.skip != FEEDBACK || plan.at % FB_PERIOD == 0);
        for (unsigned ep = PLAYBACK; ep <= FEEDBACK; ++ep) {
            unsigned us = plan.offset[ep];
            if (us < 8 + plan.jitter || us > 90 - plan.jitter) valid = 0;
            for (unsigned other = PLAYBACK; other < ep; ++other) {
                unsigned prev = plan.offset[other];
                if ((us > prev ? us - prev : prev - us) < 24) valid = 0;
            }
        }
        if (!valid) {
            puts("FAIL: invalid ISO schedule");
            exit(1);
        }
    }
    for (unsigned i = 0; i < count; ++i) {
        unsigned r = rates[i];
        if (!seconds || seconds > 600 ||
            (r != 44100 && r != 48000 && r != 88200 && r != 96000 && r != 176400 && r != 192000)) {
            puts("FAIL: unsupported duration or sample rate");
            exit(1);
        }
    }
    XUH_Host host;
    XUH_Device device;
    Audio audio;
    XUH_Host_Init(&host, c_out[0], c_in[0], c_out + 1, 1, c_in + 1, 2);
    XUH_Status status = XUH_Host_WaitForDevice(&host, &device);
    if (status != XUH_OK) {
        printf("FAIL: enumeration %d\n", status);
        exit(1);
    }
    printf("USB %04x:%04x, speed %u, %u interfaces including alternates\n",
           device.vendorId, device.productId, device.speed, device.interfaceCount);
    status = audio_init(&audio, &host, &device);
    if (status != XUH_OK) {
        printf("FAIL: UAC2 init %d\n", status);
        exit(1);
    }
    for (unsigned i = 0; i < count; ++i) {
        printf("Stream %u: %u Hz for %u s\n", i + 1, rates[i], seconds);
        status = audio_start(&audio, &host, rates[i]);
        if (status != XUH_OK) {
            printf("FAIL: UAC2 start %d\n", status);
            exit(1);
        }
        int result = stream(&audio, seconds);
        status = audio_stop(&audio, &host);
        if (result || status != XUH_OK) {
            printf("FAIL: UAC2 stream %d stop %d\n", result, status);
            exit(1);
        }
    }
#ifdef UAC2_LOOPBACK
    const char *mode = "loopback";
#else
    const char *mode = "duplex";
#endif
    printf("PASS: UAC2 %s %u Hz, %u streams, %u s each\n", mode, rates[0], count, seconds);
    exit(0);
}
