/* MIDI transfers on the USB tile while the audio streams run. See midi_link.h. */
#include <stdint.h>
#include <stdio.h>
#include <xcore/channel.h>
#include <xcore/hwtimer.h>
#include "midi_link.h"

enum
{
    AUDIO = 1, MIDISTREAMING = 3,
    IN_BYTES = 512,
    /* Microframes between two OUT packets and between two IN requests. The
     * device sends 3125 bytes in each second at most, which is one event of
     * three bytes each 7.7 microframes. midi_wire() sends one message each
     * 7.9 microframes, so the device has an event for each first IN token,
     * and the data packet is at the position of that token. The periods are
     * not a multiple of the 8 microframes of the feedback endpoint. */
    OUT_PERIOD = 9, IN_PERIOD = 11,
    /* The position in the microframe, in timer ticks of 10 ns: from 5 us to
     * 90 us after the tick, with a different step for each direction. Later
     * than this, the host controller keeps the packet for the next tick. */
    FIRST_POSITION = 500, POSITIONS = 8500, OUT_STEP = 700, IN_STEP = 1100,
    SETTLE_TICKS = 2000000,     /* 20 ms without an event */
    MAX_BEFORE_FIRST = 8
};

enum { IDLE, RUN, STOP, DONE };

static XUH_Ep ep_out, ep_in;
static volatile unsigned state = IDLE;
static uint32_t out_buffer[1], in_buffer[(IN_BYTES + 8) / 4];

static struct
{
    unsigned sent, out_errors, out_pending;
    unsigned received, packets, longest, before_first, in_errors, odd;
    unsigned bad, first_bad, expected, got;
    unsigned wire_sent, wire[WIRE_WORDS];
} result;

static uint32_t event(unsigned cin, unsigned status, unsigned k)
{
    return cin | (uint32_t)MIDI_BYTE(status, k, 0) << 8 | (uint32_t)MIDI_BYTE(status, k, 1) << 16 |
           (uint32_t)MIDI_BYTE(status, k, 2) << 24;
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
        const uint32_t want = event(8, MIDI_STATUS_FROM_DEVICE, result.received);

        if (!in_sequence)
        {
            if (in_buffer[i] != want)
            {
                ++result.before_first;
                continue;
            }
            in_sequence = 1;
        }
        if (in_buffer[i] != want && !result.bad++)
        {
            result.first_bad = result.received;
            result.expected = want;
            result.got = in_buffer[i];
        }
        ++result.received;
    }
}

void midi_usb(chanend_t c_wire)
{
    hwtimer_t timer = hwtimer_alloc();
    int active_out = 0, active_in = 0;

    while (state == IDLE);
    chan_out_word(c_wire, WIRE_START);

    unsigned tick = XUH_GetNextTick(), tick_time = hwtimer_get_time(timer);
    unsigned next_out = tick + OUT_PERIOD, next_in = tick + IN_PERIOD;
    unsigned out_position = 0, in_position = 0;
    /* The host controller sends the packets that are ready before it waits
     * for the next audio packet. With three MIDI transactions at the start
     * of a microframe it is too late for an audio packet at 8 us. Thus do
     * not start a transfer in the microframe in which the transfer before
     * it ended: there are then two MIDI transactions at most. */
    unsigned out_done = tick, in_done = tick;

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
                out_done = tick;
                if (n) ++result.out_errors;
                else ++result.sent;
            }
        }
        else if ((int)(tick - next_out) >= 0 && tick != out_done && position >= FIRST_POSITION + out_position)
        {
            out_buffer[0] = event(9, MIDI_STATUS_TO_DEVICE, result.sent);
            if (XUH_SubmitOut(ep_out, (unsigned char *)out_buffer, 4)) ++result.out_errors;
            else active_out = 1;
            next_out = tick + OUT_PERIOD;
            out_position = (out_position + OUT_STEP) % POSITIONS;
        }

        if (active_in)
        {
            int n = XUH_PollTransfer(ep_in);
            if (n != XUH_XFER_PENDING)
            {
                active_in = 0;
                in_done = tick;
                if (n < 0) ++result.in_errors;
                else check_packet(n);
            }
        }
        else if ((int)(tick - next_in) >= 0 && tick != in_done && position >= FIRST_POSITION + in_position)
        {
            if (XUH_SubmitIn(ep_in, (unsigned char *)in_buffer)) ++result.in_errors;
            else active_in = 1;
            next_in = tick + IN_PERIOD;
            in_position = (in_position + IN_STEP) % POSITIONS;
        }
    }

    /* The last OUT packet, then the events that the device still has */
    unsigned start = hwtimer_get_time(timer);
    while (active_out && hwtimer_get_time(timer) - start < SETTLE_TICKS)
    {
        int n = XUH_PollTransfer(ep_out);
        if (n != XUH_XFER_PENDING)
        {
            active_out = 0;
            if (n) ++result.out_errors;
            else ++result.sent;
        }
    }
    result.out_pending = (unsigned)active_out;
    chan_out_word(c_wire, WIRE_STOP);
    result.wire_sent = chan_in_word(c_wire);
    start = hwtimer_get_time(timer);
    while (hwtimer_get_time(timer) - start < SETTLE_TICKS)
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
            start = hwtimer_get_time(timer);
        }
    }
    chan_out_word(c_wire, WIRE_READ);
    for (unsigned i = 0; i < WIRE_WORDS; ++i) result.wire[i] = chan_in_word(c_wire);
    state = DONE;
    for (;;) hwtimer_delay(timer, SETTLE_TICKS);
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
    XUH_Status status = XUH_Host_ClaimEndpoint(host, out->address, &ep_out);
    if (status == XUH_OK) status = XUH_Host_ClaimEndpoint(host, in->address, &ep_in);
    if (status != XUH_OK) return status;
    printf("MIDI: interface %u, OUT %02x, IN %02x\n", itf->number, out->address, in->address);
    state = RUN;
    return XUH_OK;
}

int midi_finish(void)
{
    state = STOP;
    while (state != DONE);
    printf("MIDI to device: %u events, %u errors, %u without ACK; serial output of the device %u bytes, %u different\n",
           result.sent, result.out_errors, result.out_pending, result.wire[0], result.wire[1]);
    if (result.wire[1])
        printf("MIDI to device: byte %u of the serial output is %02x, expected %02x\n",
               result.wire[2], result.wire[4], result.wire[3]);
    printf("MIDI from device: %u messages on the serial input of the device; %u events in %u packets, "
           "longest %u bytes, %u different, %u before the first, %u errors\n",
           result.wire_sent, result.received, result.packets, result.longest, result.bad,
           result.before_first, result.in_errors + result.odd);
    if (result.bad)
        printf("MIDI from device: event %u is %08x, expected %08x\n", result.first_bad,
               (unsigned)__builtin_bswap32(result.got), (unsigned)__builtin_bswap32(result.expected));
    return !result.sent || !result.wire_sent || result.out_errors || result.out_pending ||
           result.wire[0] != result.sent * 3 || result.wire[1] ||
           result.received != result.wire_sent || result.bad || result.in_errors || result.odd ||
           result.before_first > MAX_BEFORE_FIRST;
}
