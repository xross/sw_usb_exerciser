/* MIDI transfers on the USB tile while the audio streams run. See midi_link.h. */
#include <stdint.h>
#include <stdio.h>
#include <xcore/channel.h>
#include <xcore/hwtimer.h>
#include "midi_link.h"
#define MIDI_TABLE_USB
#include "midi_tables.h"

enum
{
    AUDIO = 1, MIDISTREAMING = 3,
    IN_BYTES = 512, MAX_OUT_EVENTS = 128,
    /* The position in the microframe, in timer ticks of 10 ns: from 5 us to
     * 90 us after the tick, with a different step for each direction. Later
     * than this, the host controller keeps the packet for the next tick. */
    FIRST_POSITION = 500, POSITIONS = 8500, OUT_STEP = 700, IN_STEP = 1100,
    SETTLE_TICKS = 2000000,     /* 20 ms without an event */
    /* After the last stream: the time for the device to take the OUT packet
     * that waits and to send the bytes that it has. Its serial output can
     * have 1024 bytes, which is 360 ms. */
    FLUSH_TICKS = 300000000, POLL_TICKS = 1000000, POLLS_WITHOUT_CHANGE = 10,
    MAX_BEFORE_FIRST = 8
};

enum { IDLE, RUN, STOP, DONE };

/* Microframes between two OUT packets and between two IN requests, by
 * default. The serial input of the device can have 3125 bytes in each
 * second, and midi_wire() sends one message of three bytes each 7.9
 * microframes. The device thus has an event for each first IN token, and the
 * data packet is at the position of that token. The periods are not a
 * multiple of the 8 microframes of the feedback endpoint. */
static MidiPlan plan = {1, 9, 11, 0, 0, PATTERN_NOTES};

static XUH_Ep ep_out, ep_in;
static volatile unsigned state = IDLE;
static uint32_t out_buffer[MAX_OUT_EVENTS], in_buffer[(IN_BYTES + 8) / 4];

static struct
{
    unsigned sent, out_bytes, out_errors, out_pending;
    /* next is the index in the sequence of the next event from the device */
    unsigned received, next, packets, longest, before_first, in_errors, odd;
    unsigned lost, gaps, first_gap;
    unsigned bad, first_bad, expected, got;
    unsigned wire_sent, wire[WIRE_WORDS];
} result;

static uint32_t event(unsigned cin, unsigned status, unsigned k)
{
    return cin | (uint32_t)MIDI_BYTE(status, k, 0) << 8 | (uint32_t)MIDI_BYTE(status, k, 1) << 16 |
           (uint32_t)MIDI_BYTE(status, k, 2) << 24;
}

/* Event k to the device */
static uint32_t to_device(unsigned k)
{
    if (plan.pattern == PATTERN_MESSAGES) return MIDI_TABLE_EVENTS[k % MIDI_TABLE_EVENT_COUNT];
    return event(9, MIDI_STATUS_TO_DEVICE, k);
}

/* Event k from the device */
static uint32_t from_device(unsigned k)
{
    if (plan.pattern == PATTERN_MESSAGES) return MIDI_TABLE_EVENTS[k % MIDI_TABLE_EVENT_COUNT];
    if (plan.pattern == PATTERN_DENSE) return 0x0d | 0xd0 << 8 | (k & 127) << 16;
    return event(8, MIDI_STATUS_FROM_DEVICE, k);
}

/* The MIDI bytes of an event, from its code index number */
static unsigned event_bytes(uint32_t e)
{
    static const uint8_t bytes[16] = {0, 0, 2, 3, 3, 1, 2, 3, 3, 3, 3, 3, 2, 2, 3, 1};

    return bytes[e & 15];
}

/* The events that the device must make from the bytes that midi_wire() sent */
static unsigned wire_events(void)
{
    if (plan.pattern == PATTERN_MESSAGES)
        return result.wire_sent / MIDI_TABLE_WIRE_TX_BYTES * MIDI_TABLE_EVENT_COUNT;
    if (plan.pattern == PATTERN_DENSE) return result.wire_sent ? result.wire_sent - 1 : 0;
    return result.wire_sent / 3;
}

/* The events that can be absent: those of the time without an IN token.
 * The device has no flow control on its serial input. */
static unsigned max_lost(void)
{
    return plan.hold_length ? plan.hold_length + plan.hold_length / 64 + 2 : 0;
}

/* The events of one IN packet. Before the first event of the sequence the
 * device can have events from the time when a board had no supply. */
static void check_packet(int length)
{
    static int in_sequence;

    ++result.packets;
    if ((unsigned)length > result.longest) result.longest = (unsigned)length;
    if (length % 4) ++result.odd;
    for (int i = 0; i < length / 4; ++i)
    {
        const uint32_t got = in_buffer[i], want = from_device(result.next);

        if (!in_sequence)
        {
            if (got != want)
            {
                ++result.before_first;
                continue;
            }
            in_sequence = 1;
        }
        if (got != want)
        {
            /* A later event of the sequence: the device did not keep the events between */
            const unsigned k = ((got >> 8) & 15) << 14 | ((got >> 24) & 127) << 7 | ((got >> 16) & 127);

            if (plan.pattern == PATTERN_NOTES && got == event(8, MIDI_STATUS_FROM_DEVICE, k) &&
                k > result.next && k - result.next <= max_lost() + 64)
            {
                if (!result.gaps++) result.first_gap = result.next;
                result.lost += k - result.next;
                result.next = k;
            }
            else if (!result.bad++)
            {
                result.first_bad = result.next;
                result.expected = want;
                result.got = got;
            }
        }
        ++result.next;
        ++result.received;
    }
}

static void out_done(int n)
{
    if (n)
    {
        ++result.out_errors;
        return;
    }
    for (unsigned i = 0; i < plan.out_events; ++i) result.out_bytes += event_bytes(out_buffer[i]);
    result.sent += plan.out_events;
}

static void read_wire(chanend_t c_wire)
{
    chan_out_word(c_wire, WIRE_READ);
    for (unsigned i = 0; i < WIRE_WORDS; ++i) result.wire[i] = chan_in_word(c_wire);
}

void midi_usb(chanend_t c_wire)
{
    hwtimer_t timer = hwtimer_alloc();
    int active_out = 0, active_in = 0;

    while (state == IDLE);
    chan_out_word(c_wire, WIRE_START | plan.pattern << 8);

    unsigned tick = XUH_GetNextTick(), tick_time = hwtimer_get_time(timer);
    const unsigned hold_first = tick + 8 * plan.hold_at, hold_ticks = 8 * plan.hold_length;
    unsigned next_out = tick + plan.out_period, next_in = tick + plan.in_period;
    unsigned out_position = 0, in_position = 0;
    /* The host controller sends the packets that are ready before it waits
     * for the next audio packet. With three MIDI transactions at the start
     * of a microframe it is too late for an audio packet at 8 us. Thus do
     * not start a transfer in the microframe in which the transfer before
     * it ended: there are then two MIDI transactions at most. */
    unsigned out_tick = tick, in_tick = tick;

    while (state == RUN)
    {
        const unsigned now = hwtimer_get_time(timer), current = XUH_GetNextTick();

        if (current != tick)
        {
            tick = current;
            tick_time = now;
        }
        const unsigned position = now - tick_time;

        if (active_out)
        {
            int n = XUH_PollTransfer(ep_out);
            if (n != XUH_XFER_PENDING)
            {
                active_out = 0;
                out_tick = tick;
                out_done(n);
            }
        }
        else if ((int)(tick - next_out) >= 0 && tick != out_tick && position >= FIRST_POSITION + out_position)
        {
            for (unsigned i = 0; i < plan.out_events; ++i) out_buffer[i] = to_device(result.sent + i);
            if (XUH_SubmitOut(ep_out, (unsigned char *)out_buffer, 4 * plan.out_events)) ++result.out_errors;
            else active_out = 1;
            next_out = tick + plan.out_period;
            out_position = (out_position + OUT_STEP) % POSITIONS;
        }

        if (active_in)
        {
            int n = XUH_PollTransfer(ep_in);
            if (n != XUH_XFER_PENDING)
            {
                active_in = 0;
                in_tick = tick;
                if (n < 0) ++result.in_errors;
                else check_packet(n);
            }
        }
        else if ((int)(tick - next_in) >= 0 && tick != in_tick && position >= FIRST_POSITION + in_position &&
                 tick - hold_first >= hold_ticks)
        {
            if (XUH_SubmitIn(ep_in, (unsigned char *)in_buffer)) ++result.in_errors;
            else active_in = 1;
            next_in = tick + plan.in_period;
            in_position = (in_position + IN_STEP) % POSITIONS;
        }
    }

    /* No new OUT packet. Take the IN packets until the device has the OUT
     * packet that waits and its serial output has all the bytes. */
    unsigned start = hwtimer_get_time(timer), poll = start, same = 0, before = 0;
    while (hwtimer_get_time(timer) - start < FLUSH_TICKS)
    {
        if (!active_in)
        {
            if (XUH_SubmitIn(ep_in, (unsigned char *)in_buffer))
            {
                ++result.in_errors;
                break;
            }
            active_in = 1;
        }
        int n = XUH_PollTransfer(ep_in);
        if (n != XUH_XFER_PENDING)
        {
            active_in = 0;
            if (n < 0) ++result.in_errors;
            else check_packet(n);
        }
        if (active_out)
        {
            n = XUH_PollTransfer(ep_out);
            if (n != XUH_XFER_PENDING)
            {
                active_out = 0;
                out_done(n);
            }
        }
        else if (hwtimer_get_time(timer) - poll >= POLL_TICKS)
        {
            poll = hwtimer_get_time(timer);
            read_wire(c_wire);
            same = result.wire[0] == before ? same + 1 : 0;
            before = result.wire[0];
            if (result.wire[0] >= result.out_bytes || same >= POLLS_WITHOUT_CHANGE) break;
        }
    }
    result.out_pending = (unsigned)active_out;

    /* The end of the bytes to the device, then the events that it still
     * has. midi_wire() completes its message or its table first: continue
     * to take the IN packets in that time. */
    chan_out_word(c_wire, WIRE_STOP);
    result.wire[WIRE_RUNNING] = 1;
    start = poll = hwtimer_get_time(timer);
    while (result.wire[WIRE_RUNNING] || hwtimer_get_time(timer) - start < SETTLE_TICKS)
    {
        if (result.wire[WIRE_RUNNING] && hwtimer_get_time(timer) - poll >= POLL_TICKS / 10)
        {
            poll = hwtimer_get_time(timer);
            read_wire(c_wire);
            start = poll;
        }
        if (!active_in)
        {
            if (XUH_SubmitIn(ep_in, (unsigned char *)in_buffer))
            {
                ++result.in_errors;
                break;
            }
            active_in = 1;
        }
        int n = XUH_PollTransfer(ep_in);
        if (n != XUH_XFER_PENDING)
        {
            active_in = 0;
            if (n < 0) ++result.in_errors;
            else check_packet(n);
            start = hwtimer_get_time(timer);
        }
    }
    read_wire(c_wire);
    result.wire_sent = result.wire[WIRE_SENT];
    state = DONE;
    for (;;) hwtimer_delay(timer, SETTLE_TICKS);
}

int midi_plan(const char *argument)
{
    unsigned field[6] = {0, 0, 0, 0, 0, 0}, n = 0;

    for (const char *c = argument; *c && n < 6; ++c)
    {
        if (*c == ':') ++n;
        else if (*c >= '0' && *c <= '9') field[n] = field[n] * 10 + (unsigned)(*c - '0');
        else n = 9;
    }
    if (n != 5 || !field[0] || field[0] > MAX_OUT_EVENTS || !field[1] || !field[2] || field[5] >= PATTERNS ||
        field[3] > 600000 || field[4] > 10000 || (field[4] && field[5] != PATTERN_NOTES))
        return 0;
    plan = (MidiPlan){field[0], field[1], field[2], field[3], field[4], field[5]};
    return 1;
}

XUH_Status midi_start(XUH_Host *host, const XUH_Device *device)
{
    int ms = XUH_Device_FindInterface(device, AUDIO, MIDISTREAMING, -1);
    const XUH_EndpointInfo *out = NULL, *in = NULL;

    if (ms < 0) return XUH_ERR_UNSUPPORTED;
    const XUH_InterfaceInfo *itf = &device->interfaces[ms];
    for (unsigned i = 0; i < itf->endpointCount; ++i)
    {
        const XUH_EndpointInfo *ep = &itf->endpoints[i];
        if ((ep->attributes & XUH_EP_TYPE_MASK) != XUH_EP_TYPE_BULK) continue;
        if (ep->address & XUH_DIR_IN) in = ep;
        else out = ep;
    }
    if (!out || !in || in->maxPacketSize > IN_BYTES) return XUH_ERR_UNSUPPORTED;
    XUH_Ep claimed_out, claimed_in;
    XUH_Status status = XUH_Host_ClaimEndpoint(host, out->address, &claimed_out);
    if (status == XUH_OK) status = XUH_Host_ClaimEndpoint(host, in->address, &claimed_in);
    if (status != XUH_OK) return status;
    printf("MIDI: interface %u, OUT %02x, IN %02x\n", itf->number, out->address, in->address);
    return midi_start_on(claimed_out, claimed_in, out->maxPacketSize);
}

XUH_Status midi_start_on(XUH_Ep out, XUH_Ep in, unsigned out_size)
{
    if (state != IDLE || out_size < 4 * plan.out_events) return XUH_ERR_UNSUPPORTED;
    ep_out = out;
    ep_in = in;
    printf("MIDI plan: %u events in an OUT packet each %u ticks, IN each %u ticks, no IN for %u ms at %u ms, "
           "pattern %u\n",
           plan.out_events, plan.out_period, plan.in_period, plan.hold_length, plan.hold_at, plan.pattern);
    state = RUN;
    return XUH_OK;
}

int midi_finish(void)
{
    state = STOP;
    while (state != DONE);
    printf("MIDI to device: %u events, %u errors, %u without ACK; serial output of the device %u bytes of %u, "
           "%u different\n",
           result.sent, result.out_errors, result.out_pending, result.wire[0], result.out_bytes, result.wire[1]);
    if (result.wire[1])
        printf("MIDI to device: byte %u of the serial output is %02x, expected %02x\n",
               result.wire[2], result.wire[4], result.wire[3]);
    printf("MIDI from device: %u bytes on the serial input of the device; %u events of %u in %u packets, "
           "longest %u bytes, %u different, %u absent at %u positions, %u before the first, %u errors\n",
           result.wire_sent, result.received, wire_events(), result.packets, result.longest, result.bad,
           result.lost, result.gaps, result.before_first, result.in_errors + result.odd);
    if (result.gaps) printf("MIDI from device: the first absent event is %u\n", result.first_gap);
    if (result.bad)
        printf("MIDI from device: event %u is %08x, expected %08x\n", result.first_bad,
               (unsigned)__builtin_bswap32(result.got), (unsigned)__builtin_bswap32(result.expected));
    return !result.sent || !result.wire_sent || result.out_errors || result.out_pending ||
           result.wire[0] != result.out_bytes || result.wire[1] ||
           result.next != wire_events() || result.bad || result.in_errors || result.odd ||
           result.before_first > MAX_BEFORE_FIRST || result.lost > max_lost() ||
           result.gaps > (plan.hold_length ? 1u : 0u);
}
