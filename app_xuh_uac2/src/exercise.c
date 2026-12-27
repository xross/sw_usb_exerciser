#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <syscall.h>
#include "uac2.h"

/* Stop playback TAIL microframes before capture, as an application does.
 * The device can then return every frame before its interfaces are cleared. */
enum { UNITY = 65536, MAX_RATES = 32, MAX_STREAMS = 1024, TAIL = 80 };

static uint32_t playback[MAX_FRAMES * CHANNELS];
static uint32_t capture[2][XUH_ISO_IN_BUFFER_BYTES / 4];
static uint32_t feedback[XUH_ISO_IN_BUFFER_BYTES / 4];

typedef struct {
    unsigned count, first, last, gaps, errors;
    int first_error;
    unsigned target;
} Statistics;

/* Zero offsets select the normal host scheduler. With a program, each
 * endpoint can prepare its next service independently of the other two. */
enum { PLAYBACK = 1, CAPTURE, FEEDBACK };
enum { FIXED, EXTREME, MOVE_IN, MOVE_OUT, MOVE_FB, RANDOM, SWEEP };
/* Keep the stream running. Each 300-microframe window contains one
 * omission of 1..128 consecutive IN or OUT transactions, starting at
 * index 160. A feedback sweep omits 1..128 polls (1..128 ms) and uses
 * 1200-microframe windows. */
enum { GAP_SWEEP = 129, GAP_PERIOD = 300, GAP_START = 160, GAP_TOTAL = 128 * 129 / 2 };
enum { FB_GAP_PERIOD = 1200, FB_SWEEP_SECONDS = 20, SWEEP_SECONDS = 5 };
/* skip, at and count give the sweep or the first omission. gap_at and
 * gap_count give the omission of each endpoint. With end set, an omission
 * can continue to the end of the stream. */
static struct {
    unsigned offset[4], jitter, skip, at, start, profile, seed, count, recover, prime, end;
    unsigned gap_at[4], gap_count[4];
    /* The stream microframes in which each endpoint has transactions. With
     * split set, the host sets and clears the two interfaces independently. */
    unsigned split, first[4], last[4];
} plan;

/* Set an interface this number of microframes before its first transaction,
 * and clear it this number after its last one. */
enum { SPLIT_LEAD = 24, SPLIT_LAG = 8 };

static unsigned omitted(unsigned ep)
{
    return plan.gap_count[ep] == GAP_SWEEP ? GAP_TOTAL : plan.gap_count[ep];
}

/* Derive each position from the service index. Completion order and missed
 * polls must not change the sequence for any of the other slots. */
static unsigned position(unsigned ep, unsigned index)
{
    if (index < plan.prime) return ep == CAPTURE ? 8 : ep == PLAYBACK ? 49 : 90;
    index -= plan.prime;
    unsigned early = index & 1 ? 90 : 8;
    switch (plan.profile) {
    case EXTREME:
        return ep == FEEDBACK ? 49 : ep == CAPTURE ? early : 98 - early;
    case MOVE_IN:
    case MOVE_OUT:
        if (ep == (plan.profile == MOVE_IN ? PLAYBACK : CAPTURE)) return 49;
        return ep == FEEDBACK ? 98 - early : early;
    case MOVE_FB:
        return ep == FEEDBACK ? ((index & 8) ? 112 : 8) : ep == PLAYBACK ? 75 : 35;
    case RANDOM: {
        unsigned x = (index + plan.seed) * 0x9e3779b9u;
        x ^= x >> 16;
        x *= 0x85ebca6bu;
        x ^= x >> 13;
        unsigned slot = (ep + (x & 1 ? 1 : 2) * ((x >> 1) % 3)) % 3;
        if (x & 1) slot = 2 - slot;
        return 8 + 36 * slot + ((x >> (slot * 8)) & 255) % 13;
    }
    case SWEEP: {
        unsigned slot = (index + ep * 29) % 87;
        return 8 + slot;
    }
    default:
        return plan.offset[ep] + (((index ^ (index >> 3)) & 1) ? plan.jitter : -plan.jitter);
    }
}

static int submit(Statistics *s, unsigned endpoint, XUH_Ep ep, uint32_t *data, unsigned length)
{
    if (!plan.offset[endpoint])
        return endpoint == PLAYBACK ? XUH_SubmitOut(ep, (uint8_t *)data, length)
                                    : XUH_SubmitIn(ep, (uint8_t *)data);

    unsigned period = endpoint == FEEDBACK ? FB_PERIOD : 1;
    /* The data endpoints start on the next SOF. Only feedback has to wait
     * for the frame boundary; delaying capture can overflow the DUT FIFO. */
    unsigned align = endpoint == FEEDBACK ? -(plan.start + plan.first[endpoint]) & (FB_PERIOD - 1u) : 0;
    unsigned index = plan.first[endpoint] + s->count * period;
    if (plan.gap_count[endpoint] == GAP_SWEEP) {
        unsigned window = endpoint == FEEDBACK ? FB_GAP_PERIOD : GAP_PERIOD;
        index = s->count ? s->target - plan.start - align + period : 0;
        if (index % window == GAP_START && index / window < 128)
            index += period * (index / window + 1);
    } else if (index >= plan.gap_at[endpoint]) index += period * plan.gap_count[endpoint];
    index += align;
    s->target = plan.start + index;
    unsigned us = position(endpoint, index);
    return XUH_SubmitIsoAt(ep, (uint8_t *)data, length, s->target, us * 100);
}

#ifdef UAC2_LOOPBACK
/* Preserve the channel tag when the 17-bit frame counter wraps. */
static uint32_t sample(unsigned frame, unsigned channel)
{
    return ((channel + 1) << 25) | ((frame & 0x1ffff) << 8);
}

static unsigned checked, mismatches, silence;
static unsigned final_frame, trailing; /* Set after the last OUT submission. */
static unsigned lost, muted, recovery_tick, gap_lost, gap_index, gap_length;
/* Capture that starts after playback begins at a later frame. Capture that
 * stops before playback does not return the last frames. */
static unsigned first_free, open_end, silence_limit;
static unsigned first_frame, first_channel;
static uint32_t first_expected, first_received;

static void compare(unsigned ch, uint32_t expected, uint32_t received)
{
    if (expected == received) return;
    if (!mismatches) {
        first_frame = silence + checked + muted;
        first_channel = ch;
        first_expected = expected;
        first_received = received;
    }
    ++mismatches;
}

static void check_frame(const uint32_t *data, unsigned tick)
{
    /* Allow silence while the playback FIFO and I2S path fill. */
    if (!checked && !data[0]) {
        for (unsigned ch = 1; ch < CHANNELS; ++ch) compare(ch, 0, data[ch]);
        ++silence;
        return;
    }
    /* After the last playback frame only silence can follow. */
    if (final_frame && checked + lost == final_frame) {
        for (unsigned ch = 0; ch < CHANNELS; ++ch) compare(ch, 0, data[ch]);
        ++trailing;
        return;
    }
    /* Only the named fault may break continuity, and only for 5 ms after
     * polling resumes. All eight channel tags and frame numbers must agree.
     * An omission at the end of a stream has no limit: the device can keep
     * frames that it did not play or send. */
    if (plan.recover && tick >= gap_index && (plan.end || tick < gap_index + gap_length + 40)) {
        if ((plan.gap_count[PLAYBACK] || plan.end) && !data[0]) {
            for (unsigned ch = 1; ch < CHANNELS; ++ch) compare(ch, 0, data[ch]);
            ++muted;
            recovery_tick = tick + 1;
            return;
        }
        if ((plan.gap_count[CAPTURE] || plan.end) && data[0]) {
            unsigned gap = ((data[0] >> 8) - checked - lost) & 0x1ffff;
            if (gap && (plan.end ? gap < 65536 : gap + gap_lost <= (gap_length + 32) * MAX_FRAMES)) {
                lost += gap;
                gap_lost += gap;
                recovery_tick = tick;
            }
        }
    }
    if (first_free) {
        /* The frames before this one played while capture was not active. */
        lost = (data[0] >> 8) & 0x1ffff;
        first_free = 0;
    }
    for (unsigned ch = 0; ch < CHANNELS; ++ch)
        compare(ch, sample(checked + lost, ch), data[ch]);
    ++checked;
}

static void reset_signal(unsigned rate)
{
    checked = mismatches = silence = final_frame = trailing = 0;
    lost = muted = recovery_tick = gap_lost = 0;
    /* Allow 10 ms to prime, and the time that capture is active alone. */
    silence_limit = rate / 100;
    first_free = plan.first[CAPTURE] > plan.first[PLAYBACK];
    open_end = plan.split && plan.last[CAPTURE] < plan.last[PLAYBACK] + TAIL;
    if (plan.first[PLAYBACK] > plan.first[CAPTURE])
        silence_limit += (plan.first[PLAYBACK] - plan.first[CAPTURE]) * MAX_FRAMES;
    gap_index = plan.at;
    gap_length = plan.count == GAP_SWEEP ? 1 : plan.count;
    if (plan.count != GAP_SWEEP && plan.gap_count[PLAYBACK] && plan.gap_count[CAPTURE]) {
        /* One window, from the first start to the last end. */
        unsigned out_end = plan.gap_at[PLAYBACK] + plan.gap_count[PLAYBACK];
        unsigned in_end = plan.gap_at[CAPTURE] + plan.gap_count[CAPTURE];
        gap_index = plan.gap_at[plan.gap_at[PLAYBACK] < plan.gap_at[CAPTURE] ? PLAYBACK : CAPTURE];
        gap_length = (out_end > in_end ? out_end : in_end) - gap_index;
    }
}

static int check_signal(unsigned rate)
{
    printf("Loopback frames %u startup silence %u trailing silence %u mismatched samples %u\n",
           checked, silence, trailing, mismatches);
    /* With an omission at the end, the last frames need not return. */
    int incomplete = plan.end || open_end ? checked + lost > final_frame : checked + lost != final_frame;
    if (checked + lost != final_frame)
        printf("Returned %u of %u playback frames\n", checked + lost, final_frame);
    if (plan.recover)
        printf("Recovery: %u lost frames, %u silent frames, last disturbance ends at tick %u\n",
               lost, muted, recovery_tick);
    if (mismatches)
        printf("First mismatch at capture frame %u channel %u: expected %08x got %08x\n",
               first_frame, first_channel + 1, (unsigned)first_expected, (unsigned)first_received);
    (void)rate;
    /* Every transmitted frame must return. */
    return mismatches || silence > silence_limit || !checked || incomplete;
}

static void playback_complete(unsigned frames)
{
    final_frame = frames;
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

static void check_frame(const uint32_t *data, unsigned tick)
{
    (void)tick;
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

static void playback_complete(unsigned frames)
{
    (void)frames;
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

/* Interfaces that the host sets before the stream and clears after it. The
 * others change during the stream, while the other interface has traffic. */
static unsigned before_stream(void)
{
    return (plan.first[CAPTURE] ? 0 : AUDIO_CAPTURE) | (plan.first[PLAYBACK] ? 0 : AUDIO_PLAYBACK);
}

static unsigned after_stream(void)
{
    if (!plan.split) return AUDIO_BOTH;
    unsigned in = plan.last[CAPTURE], out = plan.last[PLAYBACK];
    return (in + 2 * SPLIT_LAG < out ? 0 : AUDIO_CAPTURE) | (out + 2 * SPLIT_LAG < in ? 0 : AUDIO_PLAYBACK);
}

typedef struct { unsigned at, endpoint, alt; } Event;

static int stream(const Audio *audio, XUH_Host *host, unsigned packets)
{
    static const Statistics empty = {0, 0, 0, 0, 0, 0, 0};
    static uint32_t setup[2], reply[(64 + 8) / 4];
    Statistics out = empty, in = empty, fb = empty;
    if (!plan.split) {
        plan.first[CAPTURE] = plan.first[PLAYBACK] = plan.first[FEEDBACK] = 0;
        plan.last[CAPTURE] = plan.last[FEEDBACK] = packets;
        plan.last[PLAYBACK] = packets - TAIL;
    }
    const unsigned in_packets = plan.last[CAPTURE] - plan.first[CAPTURE] - omitted(CAPTURE);
    const unsigned out_packets = plan.last[PLAYBACK] - plan.first[PLAYBACK] - omitted(PLAYBACK);
    const unsigned fb_packets = (plan.last[FEEDBACK] - plan.first[FEEDBACK]) / FB_PERIOD - omitted(FEEDBACK);
    /* SET_INTERFACE requests during the stream, in time order. */
    Event events[4];
    unsigned n_events = 0, next_event = 0;
    enum { IDLE, SETUP, STATUS } control = IDLE;
    unsigned ready = before_stream();
    for (unsigned ep = PLAYBACK; ep <= CAPTURE; ++ep) {
        unsigned bit = ep == CAPTURE ? AUDIO_CAPTURE : AUDIO_PLAYBACK;
        if (!(before_stream() & bit))
            events[n_events++] = (Event){plan.first[ep] - SPLIT_LEAD, ep, 1};
        if (!(after_stream() & bit))
            events[n_events++] = (Event){plan.last[ep] + SPLIT_LAG, ep, 0};
    }
    for (unsigned i = 1; i < n_events; ++i)
        for (unsigned j = i; j && events[j].at < events[j - 1].at; --j) {
            Event swap = events[j];
            events[j] = events[j - 1];
            events[j - 1] = swap;
        }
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
        /* The other interface continues to stream during this request. */
        if (control == IDLE && !status && next_event < n_events &&
                (int)(XUH_GetNextTick() - plan.start - events[next_event].at) >= 0) {
            const Event *e = &events[next_event];
            unsigned interface = e->endpoint == CAPTURE ? audio->capture : audio->playback;
            setup[0] = 0x01 | 11 << 8 | e->alt << 16;  /* SET_INTERFACE */
            setup[1] = interface;
            status = XUH_SubmitSetup(host->ep0Out, (uint8_t *)setup);
            if (!status) control = SETUP;
        } else if (control == SETUP) {
            int n = XUH_PollTransfer(host->ep0Out);
            if (n != XUH_XFER_PENDING) {
                control = IDLE;
                if (n < 0) status = n;
                else if (!(status = XUH_SubmitIn(host->ep0In, (uint8_t *)reply))) control = STATUS;
            }
        } else if (control == STATUS) {
            int n = XUH_PollTransfer(host->ep0In);
            if (n != XUH_XFER_PENDING) {
                const Event *e = &events[next_event++];
                unsigned bit = e->endpoint == CAPTURE ? AUDIO_CAPTURE : AUDIO_PLAYBACK;
                control = IDLE;
                if (n) status = n < 0 ? n : XUH_XFER_ERR_PROTOCOL;
                ready = e->alt ? ready | bit : ready & ~bit;
            }
        }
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
                const uint32_t *completed = capture[in.count & 1];
                record(&in, audio->in, 1, n);
                /* Arm the other buffer before comparing up to 200 samples.
                 * A late IN can be followed immediately by an early IN. */
                if (!status && in.count < in_packets) {
                    status = submit(&in, CAPTURE, audio->in, capture[in.count & 1], 0);
                    active_in = !status;
                }
                if (n < (int)(min_frames * FRAME_BYTES) || n > (int)(max_frames * FRAME_BYTES) ||
                    n % FRAME_BYTES) {
                    ++bad_in;
                } else {
                    received += (unsigned)n / FRAME_BYTES;
#ifdef UAC2_LOOPBACK
                    if (plan.recover && plan.count == GAP_SWEEP && gap_length < 128 &&
                            in.last - plan.start >= gap_index + GAP_PERIOD) {
                        gap_index += GAP_PERIOD;
                        ++gap_length;
                        gap_lost = 0;
                    }
#endif
                    for (unsigned i = 0; i < (unsigned)n / 4; i += CHANNELS)
                        check_frame(completed + i, in.last - plan.start);
                }
            }
        }
        if (!status && !active_out && out.count < out_packets && (ready & AUDIO_PLAYBACK)) {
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
            if (active_out && out.count + 1 == out_packets) playback_complete(sent);
        }
        if (!status && !active_in && !in.count && (ready & AUDIO_CAPTURE)) {
            status = submit(&in, CAPTURE, audio->in, capture[0], 0);
            active_in = !status;
        }
        if (!status && !active_fb && fb.count < fb_packets && (ready & AUDIO_PLAYBACK)) {
            status = submit(&fb, FEEDBACK, audio->feedback, feedback, 0);
            active_fb = !status;
        }
    } while (active_in || active_out || active_fb || control != IDLE || (!status && next_event < n_events));

    report("OUT", &out);
    report("IN", &in);
    report("Feedback", &fb);
    printf("Frames OUT %u IN %u, invalid IN %u feedback %u, feedback Q16 %u..%u\n",
           sent, received, bad_in, bad_fb, min_speed, max_speed);
    if (status) return status;
    return check_signal(rate) || out.gaps || in.gaps || fb.gaps ||
            out.errors || in.errors || fb.errors || bad_in || bad_fb ||
           abs((int)received - (int)((unsigned long long)in_packets * rate / MICROFRAMES)) > (int)(packets / 100) ||
           abs((int)sent - (int)((unsigned long long)out_packets * rate / MICROFRAMES)) > (int)(packets / 100);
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

/* An omission ends 10 ms before playback stops, or with end set it can
 * continue until its endpoint stops. */
static int valid_gap(unsigned ep, unsigned at, unsigned count, unsigned packets)
{
    unsigned period = ep == FEEDBACK ? FB_PERIOD : 1;
    unsigned limit = packets - 80 - TAIL;
    if (plan.end) limit = packets - (ep == PLAYBACK ? TAIL : 0);
    return ep >= PLAYBACK && ep <= FEEDBACK && count >= 1 && count <= 128 &&
           (at >= 80 || (!at && ep == CAPTURE)) && at % period == 0 &&
           at <= packets && at + count * period <= limit && !(plan.end && ep == FEEDBACK);
}

void exercise(chanend c_out[2], chanend c_in[3])
{
    /* Multi-tile XC main takes no arguments. Read xrun's argv on the USB tile.
     * Arguments: stream length in ms, repeats of the rate list, an optional
     * schedule ("timed" and 19 values), then up to 32 sample rates. */
    static char *argv[256];
    int argc = _get_cmdline(argv, sizeof(argv));
    unsigned ms = 2000, repeat = 1, count = 1;
    unsigned rates[MAX_RATES] = {48000};
    int first_rate = 3;
    if (argc > 3 && !strcmp(argv[3], "timed")) first_rate = 23;
    if (argc < 0 || (argc > 1 && argc <= first_rate) || argc > MAX_RATES + first_rate) {
        puts("FAIL: expected stream length, repeats and up to 32 sample rates");
        exit(1);
    }
    if (argc > first_rate) {
        ms = argument(argv[1]);
        repeat = argument(argv[2]);
        count = argc - first_rate;
        for (unsigned i = 0; i < count; ++i) rates[i] = argument(argv[i + first_rate]);
    }
    if (ms < 100 || ms > 600000 || !repeat || repeat > MAX_STREAMS || count * repeat > MAX_STREAMS) {
        puts("FAIL: unsupported stream length or number of streams");
        exit(1);
    }
    const unsigned packets = ms * (MICROFRAMES / 1000);
    if (first_rate == 23) {
        for (unsigned ep = PLAYBACK; ep <= FEEDBACK; ++ep)
            plan.offset[ep] = argument(argv[ep + 3]);
        plan.jitter = argument(argv[7]);
        plan.skip = argument(argv[8]);
        plan.at = argument(argv[9]);
        plan.profile = argument(argv[10]);
        plan.seed = argument(argv[11]);
        plan.count = argument(argv[12]);
        plan.recover = argument(argv[13]);
        plan.prime = argument(argv[14]);
        unsigned skip2 = argument(argv[15]), at2 = argument(argv[16]), count2 = argument(argv[17]);
        plan.end = argument(argv[18]);
        plan.first[CAPTURE] = argument(argv[19]);
        plan.last[CAPTURE] = argument(argv[20]);
        plan.first[PLAYBACK] = plan.first[FEEDBACK] = argument(argv[21]);
        plan.last[PLAYBACK] = plan.last[FEEDBACK] = argument(argv[22]);
        plan.split = plan.last[CAPTURE] || plan.last[PLAYBACK];
        int sweep = plan.count == GAP_SWEEP;
        int valid = plan.profile <= SWEEP && plan.seed <= 1000000 &&
                    (plan.prime == 0 || plan.prime == 80) &&
                    (!plan.profile || !plan.jitter) && plan.jitter <= 40 && plan.skip <= FEEDBACK &&
                    plan.recover <= 1 && plan.end <= 1 && !!plan.count == !!plan.skip &&
                    !!count2 == !!skip2 && (!skip2 || (plan.skip && skip2 != plan.skip && !sweep)) &&
                    (!plan.end || (plan.recover && plan.skip && !sweep));
        if (valid && sweep)
            /* Feedback omission must not disturb the audio at all. */
            valid = plan.at == GAP_START &&
                    (plan.skip == FEEDBACK ? !plan.recover && ms == FB_SWEEP_SECONDS * 1000
                                           : plan.recover && ms == SWEEP_SECONDS * 1000);
        else if (valid && plan.skip)
            valid = valid_gap(plan.skip, plan.at, plan.count, packets) &&
                    (!skip2 || valid_gap(skip2, at2, count2, packets));
        if (valid && plan.recover)
            valid = (plan.skip == CAPTURE || plan.skip == PLAYBACK) &&
                    (!skip2 || skip2 == CAPTURE || skip2 == PLAYBACK);
        if (valid && plan.split) {
            /* One interface starts with the stream. The two have 20 ms or more
             * together, and no omission. All limits are whole USB frames. */
            unsigned a = plan.first[CAPTURE], b = plan.last[CAPTURE];
            unsigned c = plan.first[PLAYBACK], d = plan.last[PLAYBACK];
            valid = !plan.skip && !(a && c) && !((a | b | c | d) & (FB_PERIOD - 1)) &&
                    b <= packets && d <= packets && (!a || a >= 80) && (!c || c >= 80) &&
                    (a > c ? a : c) + 160 <= (b < d ? b : d);
        }
        for (unsigned ep = PLAYBACK; ep <= FEEDBACK; ++ep) {
            unsigned us = plan.offset[ep];
            if (us < 8 + plan.jitter || us > (ep == FEEDBACK ? 112u : 96u) - plan.jitter) valid = 0;
            for (unsigned other = PLAYBACK; other < ep; ++other) {
                unsigned prev = plan.offset[other];
                if ((us > prev ? us - prev : prev - us) < 24) valid = 0;
            }
        }
        if (!valid) {
            puts("FAIL: invalid ISO schedule");
            exit(1);
        }
        /* Endpoints without an omission keep a count of zero. */
        for (unsigned ep = PLAYBACK; ep <= FEEDBACK; ++ep) plan.gap_at[ep] = ~0u;
        if (plan.skip) {
            plan.gap_at[plan.skip] = plan.at;
            plan.gap_count[plan.skip] = plan.count;
        }
        if (skip2) {
            plan.gap_at[skip2] = at2;
            plan.gap_count[skip2] = count2;
        }
    }
    for (unsigned i = 0; i < count; ++i) {
        unsigned r = rates[i];
        if (r != 44100 && r != 48000 && r != 88200 && r != 96000 && r != 176400 && r != 192000) {
            puts("FAIL: unsupported sample rate");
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
    for (unsigned i = 0; i < count * repeat; ++i) {
        unsigned rate = rates[i % count];
        printf("Stream %u: %u Hz for %u ms\n", i + 1, rate, ms);
        status = audio_start(&audio, &host, rate, before_stream());
        if (status != XUH_OK) {
            printf("FAIL: UAC2 start %d\n", status);
            exit(1);
        }
        int result = stream(&audio, &host, packets);
        status = audio_stop(&audio, &host, after_stream());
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
    printf("PASS: UAC2 %s %u Hz, %u streams, %u ms each\n", mode, rates[0], count * repeat, ms);
    exit(0);
}
