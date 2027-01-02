/* The serial MIDI connection to the device, on the tile with the MIDI
 * ports of the XK-AUDIO-316-MC. See midi_link.h. */
#include <xs1.h>
#include <stdint.h>
#include "uart.h"
#include "midi_link.h"
#define MIDI_TABLE_WIRE
#include "midi_tables.h"

/* The transmitter of lib_uart needs a 1-bit port: it gives all bits of the
 * remaining data to the port. The MIDI output of the board is bit 0 of a
 * 4-bit port, and the other three pins must not change. */
void midi_wire_tx(out port p, streaming chanend c)
{
    int t;
    uint8_t byte;

    p <: 1;
    while (1)
    {
        c :> byte;
        p <: 0 @ t;
        t += MIDI_BIT_TICKS;
        for (int i = 0; i < 8; i++)
        {
            p @ t <: (unsigned)((byte >> i) & 1);
            t += MIDI_BIT_TICKS;
        }
        p @ t <: 1;
        t += MIDI_BIT_TICKS;
        p @ t <: 1;
    }
}

/* Byte n of the serial input of the device */
static unsigned to_device(unsigned pattern, unsigned n)
{
    if (pattern == PATTERN_MESSAGES)
    {
        return MIDI_TABLE_WIRE_TX[n % MIDI_TABLE_WIRE_TX_BYTES];
    }
    if (pattern == PATTERN_DENSE)
    {
        return n ? (n - 1) & 127 : 0xd0;
    }
    return MIDI_BYTE(MIDI_STATUS_FROM_DEVICE, n / 3, n % 3);
}

/* A message ends before byte n: the bytes can stop here. */
static int boundary(unsigned pattern, unsigned n)
{
    if (pattern == PATTERN_MESSAGES)
    {
        return n % MIDI_TABLE_WIRE_TX_BYTES == 0;
    }
    return pattern == PATTERN_DENSE || n % 3 == 0;
}

/* Byte n of the serial output of the device */
static unsigned from_device(unsigned pattern, unsigned n)
{
    if (pattern == PATTERN_MESSAGES)
    {
        return MIDI_TABLE_WIRE_RX[n % MIDI_TABLE_WIRE_RX_BYTES];
    }
    return MIDI_BYTE(MIDI_STATUS_TO_DEVICE, n / 3, n % 3);
}

void midi_wire(chanend c_command, streaming chanend c_tx, streaming chanend c_rx)
{
    unsigned running = 0, stopping = 0, sent = 0, pattern = PATTERN_NOTES;
    unsigned checking = 0, received = 0, bad = 0, first = 0, expected = 0, got = 0;
    unsigned time;
    timer t;

    while (1)
    {
        uint8_t byte;
        unsigned command;

        select
        {
            case c_command :> command:
                if ((command & 0xff) == WIRE_START)
                {
                    pattern = command >> 8;
                    sent = received = bad = stopping = 0;
                    running = checking = 1;
                    t :> time;
                }
                else if (command == WIRE_STOP)
                {
                    if (!running || boundary(pattern, sent))
                    {
                        running = 0;
                        c_command <: sent;
                    }
                    else
                    {
                        /* The reply follows the last byte of the message */
                        stopping = 1;
                    }
                }
                else
                {
                    c_command <: received;
                    c_command <: bad;
                    c_command <: first;
                    c_command <: expected;
                    c_command <: got;
                }
                break;

            case uart_rx_streaming_read_byte(c_rx, byte):
                /* Before the start, the input can have bytes from the time
                 * when one of the boards had no supply. */
                if (checking)
                {
                    unsigned want = from_device(pattern, received);

                    if (byte != want && !bad++)
                    {
                        first = received;
                        expected = want;
                        got = byte;
                    }
                    ++received;
                }
                break;

            case running => t when timerafter(time) :> void:
                c_tx <: (uint8_t)to_device(pattern, sent);
                time += WIRE_BYTE_TICKS;
                ++sent;
                if (stopping && boundary(pattern, sent))
                {
                    running = stopping = 0;
                    c_command <: sent;
                }
                break;
        }
    }
}
