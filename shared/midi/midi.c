/* USB MIDI exerciser.
 *
 * The arguments are a list of steps on the two bulk endpoints of the
 * MIDIStreaming interface. The host does each step, prints its result and
 * continues. It makes no verdict: the test on the PC compares the results
 * and the bus trace with the behaviour that it expects.
 *
 *   out:HEX[:MS]        One OUT packet with these bytes. HEX can be empty.
 *   in[:MS]             One IN packet.
 *   drain[:MS]          IN packets until the device has no more data.
 *   wait:MS             No traffic on the two endpoints.
 *   echo:N:BYTES:WINDOW Send N events in OUT packets of BYTES and compare
 *                       the events that the device returns. Do not send a
 *                       packet while more than WINDOW events are in the
 *                       device.
 *   ctl:TYPE:REQUEST:VALUE:INDEX[:HEX]   Control request (hexadecimal
 *                       fields). An IN request gives its length as HEX.
 *   traffic:E:P:Q:H:L:W Start the MIDI traffic of ../uac2/midi_link.h on
 *                       the two endpoints and on the serial MIDI connection
 *                       to the device, with this MIDI plan. Only ctl and
 *                       wait steps can follow: the traffic continues through
 *                       them. After the last step the host stops the
 *                       traffic and prints its results.
 *
 * MS is the time to wait for the handshake of the device, 20 ms if it is
 * not given. lib_xuh cannot stop a transfer: a packet that the device
 * continues to answer with NAK stays active, and a later step of the same
 * direction waits for it first. The host sends such a packet again one time
 * in each microframe.
 */
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <syscall.h>
#include <xcore/hwtimer.h>
#include "xuh_host.h"
#include "midi_link.h"

enum
{
    AUDIO = 1, MIDISTREAMING = 3,
    PACKET_MAX = 1024, CONTROL_MAX = 1024,
    TICKS_PER_MS = 100000,
    DEFAULT_MS = 20,
    DRAIN_MS = 10,
    ECHO_IDLE_MS = 50
};

static XUH_Ep ep_out, ep_in;
static uint32_t out_buffer[PACKET_MAX / 4 + 1], in_buffer[PACKET_MAX / 4 + 2];
static unsigned out_length;
static int out_active, in_active;
static hwtimer_t stopwatch;

static unsigned now(void)
{
    return hwtimer_get_time(stopwatch);
}

static unsigned elapsed_us(unsigned start)
{
    return (now() - start) / (TICKS_PER_MS / 1000);
}

static int hex_digit(char c)
{
    if (c >= '0' && c <= '9') return c - '0';
    if (c >= 'a' && c <= 'f') return c - 'a' + 10;
    if (c >= 'A' && c <= 'F') return c - 'A' + 10;
    return -1;
}

/* The bytes of a hexadecimal field. Returns the count and the text after it. */
static int hex_bytes(const char **text, uint8_t *bytes, unsigned limit)
{
    unsigned n = 0;
    const char *c = *text;
    while (hex_digit(c[0]) >= 0 && hex_digit(c[1]) >= 0)
    {
        if (n == limit) return -1;
        bytes[n++] = (uint8_t)(hex_digit(c[0]) << 4 | hex_digit(c[1]));
        c += 2;
    }
    *text = c;
    return (int)n;
}

/* A number after an optional colon. */
static unsigned number(const char **text, unsigned base, unsigned missing)
{
    const char *c = *text;
    if (*c == ':') ++c;
    if (hex_digit(*c) < 0) return missing;
    unsigned value = 0;
    while (hex_digit(*c) >= 0 && (unsigned)hex_digit(*c) < base) value = value * base + (unsigned)hex_digit(*c++);
    *text = c;
    return value;
}

static void print_hex(const uint8_t *bytes, unsigned count)
{
    for (unsigned i = 0; i < count; ++i) printf("%02x", bytes[i]);
}

/* Wait for the result of the active packet. PENDING after the time limit. */
static int wait_transfer(XUH_Ep ep, unsigned ms)
{
    unsigned start = now();
    for (;;)
    {
        int result = XUH_PollTransfer(ep);
        if (result != XUH_XFER_PENDING) return result;
        if (now() - start > ms * TICKS_PER_MS) return XUH_XFER_PENDING;
    }
}

/* An OUT packet from an earlier step is still active. */
static int finish_out(unsigned ms)
{
    if (!out_active) return 1;
    unsigned start = now();
    int result = wait_transfer(ep_out, ms);
    if (result == XUH_XFER_PENDING)
    {
        printf("OUT %u BLOCKED: the packet before has no ACK\n", out_length);
        return 0;
    }
    out_active = 0;
    printf("OUT %u LATE %d after %u us more\n", out_length, result, elapsed_us(start));
    return 1;
}

static void step_out(const char *text)
{
    uint8_t bytes[PACKET_MAX];
    int count = hex_bytes(&text, bytes, sizeof(bytes));
    unsigned ms = number(&text, 10, DEFAULT_MS);
    if (count < 0 || *text)
    {
        puts("FAIL: invalid out step");
        exit(1);
    }
    if (!finish_out(ms)) return;
    out_buffer[0] = 0;
    memcpy(out_buffer, bytes, (size_t)count);
    out_length = (unsigned)count;
    unsigned start = now();
    int result = XUH_SubmitOut(ep_out, (unsigned char *)out_buffer, out_length);
    if (result)
    {
        printf("OUT %u SUBMIT %d\n", out_length, result);
        return;
    }
    out_active = 1;
    result = wait_transfer(ep_out, ms);
    if (result == XUH_XFER_PENDING)
    {
        printf("OUT %u PENDING after %u ms\n", out_length, ms);
        return;
    }
    out_active = 0;
    if (result) printf("OUT %u ERROR %d\n", out_length, result);
    else printf("OUT %u ACK after %u us\n", out_length, elapsed_us(start));
}

/* Returns 1 for a packet. */
static int step_in(const char *text, unsigned missing)
{
    unsigned ms = number(&text, 10, missing);
    if (*text)
    {
        puts("FAIL: invalid in step");
        exit(1);
    }
    if (!in_active)
    {
        int result = XUH_SubmitIn(ep_in, (unsigned char *)in_buffer);
        if (result)
        {
            printf("IN SUBMIT %d\n", result);
            return 0;
        }
        in_active = 1;
    }
    int result = wait_transfer(ep_in, ms);
    if (result == XUH_XFER_PENDING)
    {
        printf("IN PENDING after %u ms\n", ms);
        return 0;
    }
    in_active = 0;
    if (result < 0)
    {
        printf("IN ERROR %d\n", result);
        return 0;
    }
    printf("IN %d ", result);
    print_hex((const uint8_t *)in_buffer, (unsigned)result);
    printf("\n");
    return 1;
}

static void step_wait(const char *text)
{
    unsigned ms = number(&text, 10, 0);
    if (*text || !ms || ms > 60000)
    {
        puts("FAIL: invalid wait step");
        exit(1);
    }
    hwtimer_delay(stopwatch, ms * TICKS_PER_MS);
    printf("WAIT %u ms\n", ms);
}

/* Event k of the echo sequence: note on, with k in the channel, the note
 * and the velocity. Each of the first 262144 events is different. */
static uint32_t event(unsigned k)
{
    uint8_t bytes[4] = {0x09, (uint8_t)(0x90 | ((k >> 14) & 15)), (uint8_t)(k & 127), (uint8_t)((k >> 7) & 127)};
    uint32_t word;
    memcpy(&word, bytes, 4);
    return word;
}

static void step_echo(const char *text)
{
    unsigned events = number(&text, 10, 0), bytes = number(&text, 10, 0), window = number(&text, 10, 0);
    if (*text || !events || !bytes || bytes % 4 || bytes > PACKET_MAX || !window || out_active)
    {
        puts("FAIL: invalid echo step");
        exit(1);
    }
    unsigned sent = 0, queued = 0, received = 0, mismatches = 0, packets = 0, longest = 0, odd = 0;
    unsigned first = 0, first_expected = 0, first_got = 0;
    unsigned start = now(), progress = start;
    int error = 0;
    while (received < events && !error)
    {
        if (!out_active && sent < events && sent - received < window)
        {
            queued = events - sent < bytes / 4 ? events - sent : bytes / 4;
            for (unsigned i = 0; i < queued; ++i) out_buffer[i] = event(sent + i);
            error = XUH_SubmitOut(ep_out, (unsigned char *)out_buffer, queued * 4);
            out_active = !error;
        }
        if (out_active)
        {
            int result = XUH_PollTransfer(ep_out);
            if (result != XUH_XFER_PENDING)
            {
                out_active = 0;
                error = result;
                if (!error) sent += queued;
                progress = now();
            }
        }
        if (!in_active && !error)
        {
            error = XUH_SubmitIn(ep_in, (unsigned char *)in_buffer);
            in_active = !error;
        }
        if (in_active)
        {
            int result = XUH_PollTransfer(ep_in);
            if (result != XUH_XFER_PENDING)
            {
                in_active = 0;
                if (result < 0) error = result;
                else
                {
                    ++packets;
                    if ((unsigned)result > longest) longest = (unsigned)result;
                    if (result % 4) ++odd;
                    for (unsigned i = 0; i < (unsigned)result / 4; ++i, ++received)
                    {
                        if (in_buffer[i] == event(received)) continue;
                        if (!mismatches++)
                        {
                            first = received;
                            first_expected = event(received);
                            first_got = in_buffer[i];
                        }
                    }
                    progress = now();
                }
            }
        }
        if (now() - progress > ECHO_IDLE_MS * TICKS_PER_MS) break;
    }
    printf("ECHO sent %u received %u mismatches %u packets %u longest %u odd %u error %d in %u ms\n",
           sent, received, mismatches, packets, longest, odd, error, elapsed_us(start) / 1000);
    if (mismatches) printf("ECHO first mismatch at event %u: expected %08x got %08x\n",
                           first, (unsigned)__builtin_bswap32(first_expected), (unsigned)__builtin_bswap32(first_got));
}

static void step_control(XUH_Host *host, const char *text)
{
    unsigned type = number(&text, 16, 0), request = number(&text, 16, 0);
    unsigned value = number(&text, 16, 0), index = number(&text, 16, 0);
    static uint8_t data[CONTROL_MAX];
    XUH_Status status;
    if (type & XUH_DIR_IN)
    {
        unsigned length = number(&text, 16, 0), received = 0;
        if (*text || length > sizeof(data))
        {
            puts("FAIL: invalid ctl step");
            exit(1);
        }
        status = length ? XUH_Host_ControlIn(host, type, request, value, index, data, length, &received)
                        : XUH_Host_ControlNoData(host, type, request, value, index);
        printf("CTL %02x %02x %04x %04x status %d ", type, request, value, index, status);
        print_hex(data, status == XUH_OK ? received : 0);
        printf("\n");
        return;
    }
    if (*text == ':') ++text;
    int count = hex_bytes(&text, data, sizeof(data));
    if (*text || count < 0)
    {
        puts("FAIL: invalid ctl step");
        exit(1);
    }
    status = count ? XUH_Host_ControlOut(host, type, request, value, index, data, (unsigned)count)
                   : XUH_Host_ControlNoData(host, type, request, value, index);
    printf("CTL %02x %02x %04x %04x status %d\n", type, request, value, index, status);
}

void midi(chanend c_out[2], chanend c_in[2])
{
    static char *arguments[256];
    int argc = _get_cmdline(arguments, sizeof(arguments));
    XUH_Host host;
    XUH_Device device;
    stopwatch = hwtimer_alloc();
    XUH_Host_Init(&host, c_out[0], c_in[0], c_out + 1, 1, c_in + 1, 1);
    XUH_Status status = XUH_Host_WaitForDevice(&host, &device);
    if (status != XUH_OK)
    {
        printf("FAIL: enumeration %d\n", status);
        exit(1);
    }
    printf("USB %04x:%04x, speed %s, %u interfaces including alternates\n", device.vendorId, device.productId,
           device.speed == XUH_SPEED_HIGH ? "high" : "full", device.interfaceCount);
    int ms = XUH_Device_FindInterface(&device, AUDIO, MIDISTREAMING, -1);
    const XUH_EndpointInfo *out = NULL, *in = NULL;
    if (ms >= 0)
    {
        const XUH_InterfaceInfo *itf = &device.interfaces[ms];
        for (unsigned i = 0; i < itf->endpointCount; ++i)
        {
            const XUH_EndpointInfo *ep = &itf->endpoints[i];
            if ((ep->attributes & XUH_EP_TYPE_MASK) != XUH_EP_TYPE_BULK) continue;
            if (ep->address & XUH_DIR_IN) in = ep;
            else out = ep;
        }
    }
    if (!out || !in)
    {
        puts("FAIL: no MIDIStreaming interface with two bulk endpoints");
        exit(1);
    }
    printf("MIDI: interface %u, OUT %02x of %u bytes, IN %02x of %u bytes\n", device.interfaces[ms].number,
           out->address, out->maxPacketSize, in->address, in->maxPacketSize);
    if (XUH_Host_ClaimEndpoint(&host, out->address, &ep_out) != XUH_OK ||
        XUH_Host_ClaimEndpoint(&host, in->address, &ep_in) != XUH_OK)
        {
        puts("FAIL: cannot claim the endpoints");
        exit(1);
    }
    int traffic = 0;
    for (int i = 1; i < argc; ++i)
    {
        const char *step = arguments[i];
        if (traffic && strncmp(step, "wait:", 5) && strncmp(step, "ctl:", 4))
        {
            printf("FAIL: the step %s cannot follow a traffic step\n", step);
            exit(1);
        }
        if (!strncmp(step, "traffic:", 8))
        {
            if (out_active || in_active || !midi_plan(step + 8) ||
                midi_start_on(ep_out, ep_in, out->maxPacketSize) != XUH_OK)
            {
                puts("FAIL: invalid traffic step");
                exit(1);
            }
            traffic = 1;
        }
        else if (!strncmp(step, "out:", 4)) step_out(step + 4);
        else if (!strncmp(step, "in", 2)) step_in(step + 2, DEFAULT_MS);
        else if (!strncmp(step, "drain", 5))
        {
            while (step_in(step + 5, DRAIN_MS));
        }
        else if (!strncmp(step, "wait:", 5)) step_wait(step + 5);
        else if (!strncmp(step, "echo:", 5)) step_echo(step + 5);
        else if (!strncmp(step, "ctl:", 4)) step_control(&host, step + 4);
        else
        {
            printf("FAIL: unknown step %s\n", step);
            exit(1);
        }
    }
    if (traffic) printf("TRAFFIC result %d\n", midi_finish());
    printf("DONE: MIDI %d steps\n", argc > 1 ? argc - 1 : 0);
    exit(0);
}
