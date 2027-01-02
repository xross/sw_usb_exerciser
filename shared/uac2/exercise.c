#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <syscall.h>
#include "uac2.h"
#include "schedule.h"
#ifdef UAC2_ANALOGUE
#include <xcore/channel.h>
#include "meter.h"
static chanend_t meter_chan;
#endif
#ifdef UAC2_MIDI
#include "midi_link.h"
#endif

/* Stop playback TAIL microframes before capture, as an application does.
 * The device can then return every frame before its interfaces are cleared. */
enum { UNITY = 65536, MAX_RATES = 32, MAX_STREAMS = 1024, TAIL = 80 };
/* The mixer loop: microframes for the device to settle after the clock and
 * the mixer change, microframes without a stream before and after each
 * stream, and the tolerance in samples of the interval between two rising
 * zero crossings of the tone. */
enum { MIXER_SETTLE = 4000, MIXER_IDLE = 800, MIXER_JITTER = 3 };

static uint32_t playback[MAX_FRAMES * MAX_CHANNELS];
static uint32_t capture[2][XUH_ISO_IN_BUFFER_BYTES / 4];
static uint32_t feedback[XUH_ISO_IN_BUFFER_BYTES / 4];

/* A sample is the most significant bytes of a 32-bit word. On the bus it
 * has the subslot size of its stream, in little-endian order. A frame has
 * one sample for each channel. With four or eight channels a frame uses a
 * whole number of words, and the functions below move words. With other
 * channel counts they move bytes. */
static unsigned channels = MAX_CHANNELS;
static unsigned out_subslot = 4, in_subslot = 4;

/* The loops over the channels of a frame are in the time-critical part of a
 * microframe: at 192 kHz the host makes and checks 25 frames of eight
 * channels. The functions take the channel count as an argument, and their
 * callers give the constant MAX_CHANNELS for a device with eight channels,
 * so that the compiler unrolls these loops. */
#define FRAME_INLINE static inline __attribute__((always_inline))

FRAME_INLINE void pack(uint8_t *bytes, const uint32_t *s, unsigned subslot, const unsigned channels)
{
    if (subslot == 4) {
        /* A frame is a whole number of words for each channel count. Copy
         * words: with a byte pointer the compiler calls memcpy(), which is
         * too slow for eight channels at 192 kHz. */
        uint32_t *to = (uint32_t *)bytes;
        for (unsigned i = 0; i < channels; ++i) to[i] = s[i];
        return;
    }
    if (channels % 4) {
        for (unsigned i = 0; i < channels; ++i)
            for (unsigned b = 4 - subslot; b < 4; ++b) *bytes++ = s[i] >> (8 * b);
        return;
    }
    uint32_t *to = (uint32_t *)bytes;
    if (subslot == 3) {
        for (unsigned i = 0; i < channels; i += 4, to += 3, s += 4) {
            to[0] = s[0] >> 8 | (s[1] >> 8) << 24;
            to[1] = s[1] >> 16 | (s[2] >> 8) << 16;
            to[2] = s[2] >> 24 | (s[3] >> 8) << 8;
        }
    } else if (subslot == 2) {
        for (unsigned i = 0; i < channels; i += 2) *to++ = s[i] >> 16 | (s[i + 1] >> 16) << 16;
    } else memcpy(to, s, channels * 4);
}

FRAME_INLINE void unpack(uint32_t *s, const uint8_t *bytes, unsigned subslot, const unsigned channels)
{
    if (channels % 4 || subslot == 4) {
        for (unsigned i = 0; i < channels; ++i) {
            uint32_t sample = 0;
            for (unsigned b = 4 - subslot; b < 4; ++b) sample |= (uint32_t)*bytes++ << (8 * b);
            s[i] = sample;
        }
        return;
    }
    const uint32_t *from = (const uint32_t *)bytes;
    if (subslot == 3) {
        for (unsigned i = 0; i < channels; i += 4, from += 3, s += 4) {
            s[0] = from[0] << 8;
            s[1] = (from[0] >> 24) << 8 | from[1] << 16;
            s[2] = (from[1] >> 16) << 8 | from[2] << 24;
            s[3] = from[2] & ~0xffu;
        }
    } else {
        for (unsigned i = 0; i < channels; i += 2, ++from) {
            s[i] = *from << 16;
            s[i + 1] = *from & ~0xffffu;
        }
    }
}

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
enum { GAP_PERIOD = 300 };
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

/* SET CUR requests that the host sends in each stream, while the two
 * interfaces have traffic: the stream microframe, the feature unit, the
 * control selector (1 mute, 2 volume), the channel (0 is the master channel)
 * and the value. After the stream the host reads each control back. */
enum { MAX_CONTROLS = 32, FU_MUTE = 1, FU_VOLUME = 2 };
static struct Control { unsigned at, unit, selector, channel, value; } controls[MAX_CONTROLS];
static unsigned n_controls;

static unsigned omitted(unsigned ep)
{
    return plan.gap_count[ep] == GAP_SWEEP ? GAP_TOTAL : plan.gap_count[ep];
}

/* Derive each position from the service index. Completion order and missed
 * polls must not change the sequence for any of the other slots. */
static unsigned position(unsigned ep, unsigned index)
{
    if (index < plan.prime)
    {
        return ep == CAPTURE ? 8 : ep == PLAYBACK ? 49 : 90;
    }
    index -= plan.prime;
    unsigned early = index & 1 ? 90 : 8;
    switch (plan.profile)
    {
    case EXTREME:
        return ep == FEEDBACK ? 49 : ep == CAPTURE ? early : 98 - early;
    case MOVE_IN:
    case MOVE_OUT:
        if (ep == (plan.profile == MOVE_IN ? PLAYBACK : CAPTURE))
        {
            return 49;
        }
        return ep == FEEDBACK ? 98 - early : early;
    case MOVE_FB:
        return ep == FEEDBACK ? ((index & 8) ? 112 : 8) : ep == PLAYBACK ? 75 : 35;
    case RANDOM:
        return random_offset(ep, index, plan.seed);
    case SWEEP:
        return 8 + (index + ep * 29) % 87;
    default:
        return jittered_offset(index, plan.offset[ep], plan.jitter);
    }
}

static int submit(Statistics *s, unsigned endpoint, XUH_Ep ep, uint32_t *data, unsigned length)
{
    if (!plan.offset[endpoint])
    {
        return endpoint == PLAYBACK ? XUH_SubmitOut(ep, (uint8_t *)data, length)
                                    : XUH_SubmitIn(ep, (uint8_t *)data);
    }

    unsigned period = endpoint == FEEDBACK ? FB_PERIOD : 1;
    /* The data endpoints start on the next SOF. Only feedback has to wait
     * for the frame boundary; delaying capture can overflow the DUT FIFO. */
    unsigned window = endpoint == FEEDBACK ? FB_GAP_PERIOD : GAP_PERIOD;
    unsigned index = service_index(plan.start, plan.first[endpoint], period, s->count, s->target,
                                   plan.gap_at[endpoint], plan.gap_count[endpoint], window);
    s->target = plan.start + index;
    unsigned us = position(endpoint, index);
    return XUH_SubmitIsoAt(ep, (uint8_t *)data, length, s->target, us * 100);
}

#ifdef UAC2_LOOPBACK
/* The channel number is above a frame counter of 17 bits in a 24-bit sample,
 * or of 12 bits in a 16-bit sample. Preserve the channel tag when the
 * counter wraps. */
static unsigned count_shift = 8, count_mask = 0x1ffff, tag_shift = 25;

static uint32_t sample(unsigned frame, unsigned channel)
{
    return ((channel + 1) << tag_shift) | ((frame & count_mask) << count_shift);
}

/* A stream with 16-bit samples in one direction returns only 16 bits. */
static void set_signal(unsigned bits)
{
    count_shift = bits < 24 ? 16 : 8;
    count_mask = bits < 24 ? 0xfff : 0x1ffff;
    tag_shift = bits < 24 ? 28 : 25;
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
    /* A volume or mute request changes the samples. The trace checker
     * knows the gain of each channel, and does the check of the samples. */
    if (n_controls) {
        ++checked;
        return;
    }
    /* Allow silence while the playback FIFO and I2S path fill. */
    if (!checked && !data[0]) {
        for (unsigned ch = 1; ch < channels; ++ch) compare(ch, 0, data[ch]);
        ++silence;
        return;
    }
    /* After the last playback frame only silence can follow. */
    if (final_frame && checked + lost == final_frame) {
        for (unsigned ch = 0; ch < channels; ++ch) compare(ch, 0, data[ch]);
        ++trailing;
        return;
    }
    /* Only the named fault may break continuity, and only for 5 ms after
     * polling resumes. All channel tags and frame numbers must agree.
     * An omission at the end of a stream has no limit: the device can keep
     * frames that it did not play or send. */
    if (plan.recover && tick >= gap_index && (plan.end || tick < gap_index + gap_length + 40)) {
        if ((plan.gap_count[PLAYBACK] || plan.end) && !data[0]) {
            for (unsigned ch = 1; ch < channels; ++ch) compare(ch, 0, data[ch]);
            ++muted;
            recovery_tick = tick + 1;
            return;
        }
        if ((plan.gap_count[CAPTURE] || plan.end) && data[0]) {
            unsigned gap = ((data[0] >> count_shift) - checked - lost) & count_mask;
            if (gap && (plan.end ? gap <= count_mask / 2 : gap + gap_lost <= (gap_length + 32) * MAX_FRAMES)) {
                lost += gap;
                gap_lost += gap;
                recovery_tick = tick;
            }
        }
    }
    if (first_free) {
        /* The frames before this one played while capture was not active. */
        lost = (data[0] >> count_shift) & count_mask;
        first_free = 0;
    }
    if (channels == MAX_CHANNELS)
        for (unsigned ch = 0; ch < MAX_CHANNELS; ++ch) compare(ch, sample(checked + lost, ch), data[ch]);
    else
        for (unsigned ch = 0; ch < channels; ++ch) compare(ch, sample(checked + lost, ch), data[ch]);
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
    if (n_controls) return !checked;
    /* Every transmitted frame must return. */
    return mismatches || silence > silence_limit || !checked || incomplete;
}

static void playback_complete(unsigned frames)
{
    final_frame = frames;
}
#else
/* Resample the 48-point sine table: 1 kHz on the first channel and 2 kHz
 * on the second, at -12 dB relative to full scale. */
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
    unsigned index = (frame % (tone_rate / 100)) * 48000 / tone_rate * (channel + 1) % 48;
    return (uint32_t)sine[index] << 18;
}

/* A tone on two channels, in blocks of 10 ms: the least and the greatest
 * number of rising zero crossings and the least and the greatest peak. */
typedef struct {
    unsigned blocks, least[2], most[2], low[2], high[2];
} Tone;
enum { TONE_THRESHOLD = 1 << 24, TONE_SETTLE = 400, TONE_GUARD = 160 };

static Tone captured;
static unsigned block_frames, crossings[2], peak[2], below[2];

static void check_frame(const uint32_t *data, unsigned tick)
{
#ifdef UAC2_ANALOGUE
    /* Measure after the analogue path settles, up to 20 ms before the end. */
    if (tick < plan.first[CAPTURE] + TONE_SETTLE || tick >= plan.last[CAPTURE] - TONE_GUARD) return;
#else
    (void)tick;
#endif
    for (unsigned ch = 0; ch < 2; ++ch) {
        int32_t value = (int32_t)data[ch];
        unsigned magnitude = value < 0 ? -(value + 1) : value;
        if (magnitude > peak[ch]) peak[ch] = magnitude;
        if (value < -TONE_THRESHOLD) below[ch] = 1;
        else if (value > TONE_THRESHOLD && below[ch]) {
            below[ch] = 0;
            ++crossings[ch];
        }
    }
    if (++block_frames < tone_rate / 100) return;
    for (unsigned ch = 0; ch < 2; ++ch) {
        if (!captured.blocks || crossings[ch] < captured.least[ch]) captured.least[ch] = crossings[ch];
        if (!captured.blocks || crossings[ch] > captured.most[ch]) captured.most[ch] = crossings[ch];
        if (!captured.blocks || peak[ch] < captured.low[ch]) captured.low[ch] = peak[ch];
        if (!captured.blocks || peak[ch] > captured.high[ch]) captured.high[ch] = peak[ch];
        crossings[ch] = peak[ch] = 0;
    }
    block_frames = 0;
    ++captured.blocks;
}

static void reset_signal(unsigned rate)
{
    static const Tone none;
    tone_rate = rate;
    captured = none;
    block_frames = 0;
    for (unsigned ch = 0; ch < 2; ++ch)
        crossings[ch] = peak[ch] = below[ch] = 0;
}

/* Each block must have the crossings of its tone, within one, and a peak
 * that is not less than half of the greatest peak. */
static int report_tone(const char *name, const Tone *tone, unsigned hz0, unsigned hz1)
{
    const unsigned expected[2] = {hz0 / 100, hz1 / 100};
    int bad = !tone->blocks;
    printf("%s: %u blocks of 10 ms", name, tone->blocks);
    for (unsigned ch = 0; ch < 2; ++ch) {
        printf(", channel %u crossings %u..%u peak %u..%u", ch, tone->least[ch], tone->most[ch],
               tone->low[ch] >> 16, tone->high[ch] >> 16);
        if (tone->least[ch] + 1 < expected[ch] || tone->most[ch] > expected[ch] + 1 ||
            tone->low[ch] < (1u << 25) || tone->low[ch] < tone->high[ch] / 2) bad = 1;
    }
    printf("%s\n", bad ? " (not a continuous tone)" : "");
    return bad;
}

static int check_signal(unsigned rate)
{
    (void)rate;
#ifdef UAC2_ANALOGUE
    if (plan.last[CAPTURE])
        return report_tone("Analogue capture", &captured, METER_TONE_0_HZ, METER_TONE_1_HZ);
    return 0;
#else
    report_tone("Capture", &captured, 1000, 2000);
    return 0; /* No external signal required for the USB test. */
#endif
}

static void playback_complete(unsigned frames)
{
    (void)frames;
}

static void set_signal(unsigned bits)
{
    (void)bits;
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
/* An interface with no microframes is not set in this stream. */
static unsigned before_stream(void)
{
    return (plan.first[CAPTURE] || !plan.last[CAPTURE] ? 0 : AUDIO_CAPTURE) |
           (plan.first[PLAYBACK] || !plan.last[PLAYBACK] ? 0 : AUDIO_PLAYBACK);
}

static unsigned after_stream(void)
{
    if (!plan.split) return AUDIO_BOTH;
    unsigned in = plan.last[CAPTURE], out = plan.last[PLAYBACK];
    return (in + 2 * SPLIT_LAG < out ? 0 : AUDIO_CAPTURE) | (out + 2 * SPLIT_LAG < in ? 0 : AUDIO_PLAYBACK);
}

/* A request in a stream: SET_INTERFACE for an endpoint, or SET CUR of a
 * feature unit control when control is set. */
typedef struct { unsigned at, endpoint, alt; const struct Control *control; } Event;

/* With the mixer loop, the first analogue output of the device has the tone
 * that the host plays on the first analogue input, not playback channel 1. */
static unsigned mixer_loop;

static void wait_microframes(unsigned count)
{
    unsigned end = XUH_GetNextTick() + count;
    while ((int)(XUH_GetNextTick() - end) < 0);
}

static int stream(const Audio *audio, XUH_Host *host, unsigned packets)
{
    static const Statistics empty = {0, 0, 0, 0, 0, 0, 0};
    static uint32_t setup[2], reply[(64 + 8) / 4];
    Statistics out = empty, in = empty, fb = empty;
    const unsigned in_packets = plan.last[CAPTURE] - plan.first[CAPTURE] - omitted(CAPTURE);
    const unsigned out_packets = plan.last[PLAYBACK] - plan.first[PLAYBACK] - omitted(PLAYBACK);
    const unsigned fb_packets = (plan.last[FEEDBACK] - plan.first[FEEDBACK]) / FB_PERIOD - omitted(FEEDBACK);
    /* SET_INTERFACE requests during the stream, in time order. */
    Event events[4 + MAX_CONTROLS];
    static uint32_t value[1];
    unsigned n_events = 0, next_event = 0;
    enum { IDLE, SETUP, DATA, STATUS } control = IDLE;
    unsigned ready = before_stream();
    for (unsigned ep = PLAYBACK; ep <= CAPTURE; ++ep) {
        unsigned bit = ep == CAPTURE ? AUDIO_CAPTURE : AUDIO_PLAYBACK;
        if (!plan.last[ep]) continue;
        if (!(before_stream() & bit))
            events[n_events++] = (Event){plan.first[ep] - SPLIT_LEAD, ep, 1, NULL};
        if (!(after_stream() & bit))
            events[n_events++] = (Event){plan.last[ep] + SPLIT_LAG, ep, 0, NULL};
    }
    for (unsigned i = 0; i < n_controls; ++i)
        events[n_events++] = (Event){controls[i].at, 0, 0, &controls[i]};
#ifdef UAC2_ANALOGUE
    /* The meter on tile 1 measures the analogue outputs of the device. */
    static const Tone none;
    Tone played = none;
    enum { BEFORE, MEASURE, DONE } metering = plan.last[PLAYBACK] ? BEFORE : DONE;
#endif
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
#ifdef UAC2_ANALOGUE
        if (metering != DONE) {
            unsigned now = XUH_GetNextTick() - plan.start;
            if (metering == BEFORE && (int)(now - plan.first[PLAYBACK] - TONE_SETTLE) >= 0) {
                chan_out_word(meter_chan, METER_RESET);
                metering = MEASURE;
            } else if (metering == MEASURE && (int)(now - plan.last[PLAYBACK] + TONE_GUARD) >= 0) {
                chan_out_word(meter_chan, METER_READ);
                played.blocks = chan_in_word(meter_chan);
                for (unsigned ch = 0; ch < 2; ++ch) {
                    played.least[ch] = chan_in_word(meter_chan);
                    played.most[ch] = chan_in_word(meter_chan);
                    played.low[ch] = chan_in_word(meter_chan);
                    played.high[ch] = chan_in_word(meter_chan);
                }
                metering = DONE;
            }
        }
#endif
        /* The other interface continues to stream during this request. */
        if (control == IDLE && !status && next_event < n_events &&
                (int)(XUH_GetNextTick() - plan.start - events[next_event].at) >= 0) {
            const Event *e = &events[next_event];
            if (e->control) {
                /* SET CUR to the feature unit, on the AudioControl interface */
                const unsigned length = e->control->selector == FU_MUTE ? 1 : 2;
                setup[0] = 0x21 | 1 << 8 | (e->control->selector << 8 | e->control->channel) << 16;
                setup[1] = (e->control->unit << 8 | (audio->clockIndex & 0xff)) | length << 16;
            } else {
                unsigned interface = e->endpoint == CAPTURE ? audio->capture : audio->playback;
                unsigned alt = e->alt ? audio->alternate[e->endpoint == CAPTURE ? IN_STREAM : OUT_STREAM] : 0;
                setup[0] = 0x01 | 11 << 8 | alt << 16;  /* SET_INTERFACE */
                setup[1] = interface;
            }
            status = XUH_SubmitSetup(host->ep0Out, (uint8_t *)setup);
            if (!status) control = SETUP;
        } else if (control == SETUP || control == DATA) {
            int n = XUH_PollTransfer(host->ep0Out);
            if (n != XUH_XFER_PENDING) {
                const struct Control *c = events[next_event].control;
                if (n < 0) {
                    control = IDLE;
                    status = n;
                } else if (control == SETUP && c) {
                    /* The data stage has the value */
                    value[0] = c->value;
                    status = XUH_SubmitOut(host->ep0Out, (uint8_t *)value, c->selector == FU_MUTE ? 1 : 2);
                    control = status ? IDLE : DATA;
                } else {
                    status = XUH_SubmitIn(host->ep0In, (uint8_t *)reply);
                    control = status ? IDLE : STATUS;
                }
            }
        } else if (control == STATUS) {
            int n = XUH_PollTransfer(host->ep0In);
            if (n != XUH_XFER_PENDING) {
                const Event *e = &events[next_event++];
                unsigned bit = e->endpoint == CAPTURE ? AUDIO_CAPTURE : AUDIO_PLAYBACK;
                control = IDLE;
                if (n) status = n < 0 ? n : XUH_XFER_ERR_PROTOCOL;
                if (!e->control) ready = e->alt ? ready | bit : ready & ~bit;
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
                const unsigned frame_bytes = channels * in_subslot;
                if (n < (int)(min_frames * frame_bytes) || n > (int)(max_frames * frame_bytes) ||
                    n % frame_bytes) {
                    ++bad_in;
                } else {
                    received += (unsigned)n / frame_bytes;
#ifdef UAC2_LOOPBACK
                    if (plan.recover && plan.count == GAP_SWEEP && gap_length < 128 &&
                            in.last - plan.start >= gap_index + GAP_PERIOD) {
                        gap_index += GAP_PERIOD;
                        ++gap_length;
                        gap_lost = 0;
                    }
#endif
                    for (unsigned i = 0; i < (unsigned)n; i += frame_bytes) {
                        uint32_t frame[MAX_CHANNELS];
                        if (in_subslot == 4) check_frame(completed + i / 4, in.last - plan.start);
                        else {
                            if (channels == MAX_CHANNELS)
                                unpack(frame, (const uint8_t *)completed + i, in_subslot, MAX_CHANNELS);
                            else
                                unpack(frame, (const uint8_t *)completed + i, in_subslot, channels);
                            check_frame(frame, in.last - plan.start);
                        }
                    }
                }
            }
        }
        if (!status && !active_out && out.count < out_packets && (ready & AUDIO_PLAYBACK)) {
            /* HS explicit feedback is 16.16 sample frames per microframe. */
            fraction += speed;
            unsigned frames = fraction >> 16;
            fraction &= UNITY - 1;
            const unsigned frame_bytes = channels * out_subslot;
            if (channels == MAX_CHANNELS) {
                for (unsigned i = 0; i < frames; ++i) {
                    uint32_t frame[MAX_CHANNELS];
                    for (unsigned ch = 0; ch < MAX_CHANNELS; ++ch) frame[ch] = sample(sent + i, ch);
                    pack((uint8_t *)playback + i * frame_bytes, frame, out_subslot, MAX_CHANNELS);
                }
            } else {
                for (unsigned i = 0; i < frames; ++i) {
                    uint32_t frame[MAX_CHANNELS];
                    for (unsigned ch = 0; ch < channels; ++ch) frame[ch] = sample(sent + i, ch);
                    pack((uint8_t *)playback + i * frame_bytes, frame, out_subslot, channels);
                }
            }
            status = submit(&out, PLAYBACK, audio->out, playback, frames * frame_bytes);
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
#ifdef UAC2_ANALOGUE
    if (plan.last[PLAYBACK] && report_tone("Analogue playback", &played,
                                           mixer_loop ? METER_TONE_0_HZ : 1000, 2000)) return 1;
#endif
    return check_signal(rate) || out.gaps || in.gaps || fb.gaps ||
            out.errors || in.errors || fb.errors || bad_in || bad_fb ||
           abs((int)received - (int)((unsigned long long)in_packets * rate / MICROFRAMES)) > (int)(packets / 100) ||
           abs((int)sent - (int)((unsigned long long)out_packets * rate / MICROFRAMES)) > (int)(packets / 100);
}

/* After a stream, each control must have the last value that the host gave it. */
static int read_controls(const Audio *audio, XUH_Host *host)
{
    int bad = 0;
    for (unsigned i = 0; i < n_controls; ++i) {
        const struct Control *c = &controls[i];
        int last = 1;
        for (unsigned j = i + 1; j < n_controls; ++j)
            if (controls[j].unit == c->unit && controls[j].selector == c->selector &&
                controls[j].channel == c->channel) last = 0;
        if (!last) continue;
        const unsigned length = c->selector == FU_MUTE ? 1 : 2;
        uint32_t reply = 0;
        unsigned received = 0;
        XUH_Status status = XUH_Host_ControlIn(host, 0xa1, 1, c->selector << 8 | c->channel,
                                               c->unit << 8 | (audio->clockIndex & 0xff),
                                               (uint8_t *)&reply, length, &received);
        if (status != XUH_OK || received != length || reply != c->value) {
            printf("Control unit %u selector %u channel %u: set %u, read %u (status %d, %u bytes)\n",
                   c->unit, c->selector, c->channel, c->value, (unsigned)reply, status, received);
            bad = 1;
        }
    }
    if (n_controls)
        printf("Controls: %u requests in the stream, read back %s\n", n_controls, bad ? "with errors" : "correctly");
    return bad;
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

/* A sample rate. The alternate settings of playback and capture can follow
 * it, as in 48000:3:3. Without them each interface uses alternate setting 1. */
static unsigned stream_argument(char *arg, unsigned alternates[2])
{
    alternates[OUT_STREAM] = alternates[IN_STREAM] = 1;
    char *out = strchr(arg, ':');
    if (out) {
        *out++ = 0;
        char *in = strchr(out, ':');
        if (!in) return ~0u;
        *in++ = 0;
        alternates[OUT_STREAM] = argument(out);
        alternates[IN_STREAM] = argument(in);
    }
    return argument(arg);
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

#ifdef UAC2_ANALOGUE
void exercise(chanend c_out[2], chanend c_in[3], chanend c_meter)
{
    meter_chan = (chanend_t)c_meter;
#else
void exercise(chanend c_out[2], chanend c_in[3])
{
#endif
    /* Multi-tile XC main takes no arguments. Read xrun's argv on the USB tile.
     * Arguments: stream length in ms, repeats of the rate list, an optional
     * schedule ("timed" and 19 values), then up to 32 sample rates. A rate
     * can have the alternate settings of its stream. */
    static char *arguments[256];
    char **argv = arguments;
    int argc = _get_cmdline(arguments, sizeof(arguments));
    /* "mixer" before the schedule selects the mixer loop of the device. */
    if (argc > 3 && !strcmp(argv[3], "mixer")) {
        mixer_loop = 1;
        argv[3] = argv[2];
        argv[2] = argv[1];
        ++argv;
        --argc;
    }
#ifdef UAC2_MIDI
    /* The last argument can be midi=E:P:Q:H:L:W. See midi_link.h. */
    if (argc > 3 && !strncmp(argv[argc - 1], "midi=", 5)) {
        if (!midi_plan(argv[argc - 1] + 5)) {
            puts("FAIL: invalid MIDI plan");
            exit(1);
        }
        --argc;
    }
#endif
    /* After the sample rates: set=AT:UNIT:SELECTOR:CHANNEL:VALUE for each
     * SET CUR request of a stream, in the order of AT. */
    const int all = argc;
    while (argc > 3 && !strncmp(argv[argc - 1], "set=", 4)) --argc;
    for (int i = argc; i < all && n_controls < MAX_CONTROLS; ++i) {
        unsigned field[5] = {0, 0, 0, 0, 0}, n = 0;
        for (const char *c = argv[i] + 4; *c && n < 5; ++c) {
            if (*c == ':') ++n;
            else if (*c >= '0' && *c <= '9') field[n] = field[n] * 10 + (unsigned)(*c - '0');
            else n = 9;
        }
        if (n != 4 || (field[2] != FU_MUTE && field[2] != FU_VOLUME) || field[3] > MAX_CHANNELS || field[4] > 0xffff) {
            puts("FAIL: invalid control request");
            exit(1);
        }
        controls[n_controls++] = (struct Control){field[0], field[1], field[2], field[3], field[4]};
    }
    unsigned ms = 2000, repeat = 1, count = 1;
    unsigned rates[MAX_RATES] = {48000};
    static unsigned alternates[MAX_RATES][2] = {{1, 1}};
    int first_rate = 3;
    if (argc > 3 && !strcmp(argv[3], "timed")) first_rate = 23;
    if (n_controls && first_rate != 23) {
        puts("FAIL: control requests in a stream require a schedule");
        exit(1);
    }
    if (argc < 0 || (argc > 1 && argc <= first_rate) || argc > MAX_RATES + first_rate) {
        puts("FAIL: expected stream length, repeats and up to 32 sample rates");
        exit(1);
    }
    if (argc > first_rate) {
        ms = argument(argv[1]);
        repeat = argument(argv[2]);
        count = argc - first_rate;
        for (unsigned i = 0; i < count; ++i) rates[i] = stream_argument(argv[i + first_rate], alternates[i]);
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
                    b <= packets && d <= packets && (!a || a >= 80) && (!c || c >= 80);
#ifdef UAC2_ANALOGUE
            /* One interface can be absent. Each one has 100 ms or more. */
            valid = valid && (!b || a + 800 <= b) && (!d || c + 800 <= d) && (b || d);
#else
            valid = valid && (a > c ? a : c) + 160 <= (b < d ? b : d);
#endif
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
    if (!plan.split) {
        plan.first[CAPTURE] = plan.first[PLAYBACK] = plan.first[FEEDBACK] = 0;
        plan.last[CAPTURE] = plan.last[FEEDBACK] = packets;
        plan.last[PLAYBACK] = packets - TAIL;
    }
    /* The device decides which rates it supports. The host has buffers for
     * the packets of 192 kHz. */
    for (unsigned i = 0; i < count; ++i) {
        if (rates[i] > 192000) {
            puts("FAIL: unsupported sample rate");
            exit(1);
        }
    }
    XUH_Host host;
    XUH_Device device;
    Audio audio;
#ifdef UAC2_MIDI
    /* One more slot in each direction for the MIDI endpoints */
    XUH_Host_Init(&host, c_out[0], c_in[0], c_out + 1, 2, c_in + 1, 3);
#else
    XUH_Host_Init(&host, c_out[0], c_in[0], c_out + 1, 1, c_in + 1, 2);
#endif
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
    channels = audio.channels;
#ifdef UAC2_MIDI
    /* The MIDI traffic starts here and continues through all streams,
     * including the requests between them. */
    status = midi_start(&host, &device);
    if (status != XUH_OK)
    {
        printf("FAIL: MIDI init %d\n", status);
        exit(1);
    }
#endif
#ifdef UAC2_ANALOGUE
    if (mixer_loop) {
        /* A new sample rate stops the audio of the device. Set the rate and
         * the mixer, then start the measurement of the loop. From here, no
         * request of the host is a reason for an interruption. */
        for (unsigned i = 1; i < count; ++i) {
            if (rates[i] != rates[0]) {
                puts("FAIL: the mixer loop requires one sample rate");
                exit(1);
            }
        }
        status = audio_clock(&audio, &host, rates[0]);
        if (status == XUH_OK) status = audio_mixer_loop(&audio, &host);
        if (status != XUH_OK) {
            printf("FAIL: mixer loop %d\n", status);
            exit(1);
        }
        wait_microframes(MIXER_SETTLE);
        chan_out_word(meter_chan, METER_LOOP_RESET);
        wait_microframes(MIXER_IDLE);
    }
#else
    if (mixer_loop) {
        puts("FAIL: the mixer loop requires the analogue application");
        exit(1);
    }
#endif
    for (unsigned i = 0; i < count * repeat; ++i) {
        unsigned rate = rates[i % count];
        printf("Stream %u: %u Hz for %u ms\n", i + 1, rate, ms);
        if (audio_select(&audio, alternates[i % count][OUT_STREAM], alternates[i % count][IN_STREAM]) != XUH_OK) {
            puts("FAIL: the device does not have these alternate settings");
            exit(1);
        }
        const Format *to = audio_format(&audio, OUT_STREAM), *from = audio_format(&audio, IN_STREAM);
        out_subslot = to->subslot;
        in_subslot = from->subslot;
        set_signal(to->bits < from->bits ? to->bits : from->bits);
        printf("Format: OUT alternate %u, %u bits in %u bytes; IN alternate %u, %u bits in %u bytes\n",
               audio.alternate[OUT_STREAM], to->bits, to->subslot,
               audio.alternate[IN_STREAM], from->bits, from->subslot);
        status = audio_start(&audio, &host, rate, before_stream());
        if (status != XUH_OK) {
            printf("FAIL: UAC2 start %d\n", status);
            exit(1);
        }
        int result = stream(&audio, &host, packets);
        status = audio_stop(&audio, &host, after_stream());
        if (!result && status == XUH_OK) result = read_controls(&audio, &host);
        if (result || status != XUH_OK) {
            printf("FAIL: UAC2 stream %d stop %d\n", result, status);
            exit(1);
        }
        /* The loop must continue while the two interfaces are idle. */
        if (mixer_loop) wait_microframes(MIXER_IDLE);
    }
#ifdef UAC2_ANALOGUE
    if (mixer_loop) {
        /* One tone through the mixer of the device, from before the first
         * stream to after the last one. */
        unsigned words[METER_LOOP_WORDS];
        chan_out_word(meter_chan, METER_LOOP_READ);
        for (unsigned i = 0; i < METER_LOOP_WORDS; ++i) words[i] = chan_in_word(meter_chan);
        const unsigned expected = METER_TONE_0_HZ / 100, period = 48000 / METER_TONE_0_HZ;
        int bad = !words[0] || words[1] + 1 < expected || words[2] > expected + 1 ||
                  words[3] < (1u << 25) || words[3] < words[4] / 2 || words[5] > period + MIXER_JITTER;
        printf("Mixer loop: %u blocks of 10 ms, crossings %u..%u peak %u..%u, longest interval %u samples%s\n",
               words[0], words[1], words[2], words[3] >> 16, words[4] >> 16, words[5],
               bad ? " (not a continuous tone)" : "");
        if (bad) {
            puts("FAIL: the mixer loop of the device was interrupted");
            exit(1);
        }
    }
#endif
#ifdef UAC2_MIDI
    if (midi_finish())
    {
        puts("FAIL: MIDI traffic in the audio streams");
        exit(1);
    }
#endif
#if defined(UAC2_LOOPBACK)
    const char *mode = "loopback";
#elif defined(UAC2_ANALOGUE)
    const char *mode = "analogue";
#else
    const char *mode = "duplex";
#endif
    printf("PASS: UAC2 %s %u Hz, %u streams, %u ms each\n", mode, rates[0], count * repeat, ms);
    exit(0);
}
