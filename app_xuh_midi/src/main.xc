#include <platform.h>
#include <xs1.h>
#include "uart.h"
#include "xk_audio_316_mc_ab/board.h"
#include "xuh.h"
#include "midi_link.h"

void midi(chanend c_out[2], chanend c_in[2]);
void midi_usb(chanend c_wire);
void midi_wire(chanend c_command, streaming chanend c_tx, streaming chanend c_rx);
void midi_wire_tx(out port p, streaming chanend c);

on tile[1]: out port p_midi_out = PORT_MIDI_OUT;
on tile[1]: in port p_midi_in = PORT_MIDI_IN;

/* The application uses only the 3V3 supply of the board, for the MIDI
 * circuit of the traffic step. */
static const xk_audio_316_mc_ab_config_t hw_config =
{
    CLK_FIXED, 0, 24576000, 0, AUD_316_PCM_FORMAT_I2S, 32, 2
};

int main(void)
{
    chan c_out[2], c_in[2], c_wire;
    streaming chan c_tx, c_rx;
    par
    {
        on tile[0]:
        {
            xk_audio_316_mc_ab_board_setup(hw_config);
            par
            {
                XUH_Manager(c_out, 2, c_in, 2);
                midi(c_out, c_in);
                midi_usb(c_wire);
            }
        }
        on tile[1]: midi_wire(c_wire, c_tx, c_rx);
        on tile[1]: midi_wire_tx(p_midi_out, c_tx);
        on tile[1]: uart_rx_streaming(p_midi_in, c_rx, MIDI_BIT_TICKS);
    }
    return 0;
}
