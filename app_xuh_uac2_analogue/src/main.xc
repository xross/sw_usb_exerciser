#include <platform.h>
#include <xs1.h>
#include <stdint.h>
#include "i2s.h"
#include "xk_audio_316_mc_ab/board.h"
#include "xuh.h"

void exercise(chanend c_out[2], chanend c_in[3], chanend c_meter);
void meter(server i2s_frame_callback_if i2s, client i2c_master_if i_i2c, chanend c_meter);
extern const xk_audio_316_mc_ab_config_t meter_hw_config;

/* The first DAC and the first ADC carry analogue channels 0 and 1. */
on tile[1]: in port p_mclk = PORT_MCLK_IN;
on tile[1]: buffered out port:32 p_lrclk = PORT_I2S_LRCLK;
on tile[1]: out port p_bclk = PORT_I2S_BCLK;
on tile[1]: buffered out port:32 p_dac[1] = {PORT_I2S_DAC0};
on tile[1]: buffered in port:32 p_adc[1] = {PORT_I2S_ADC0};
on tile[1]: clock bclk = XS1_CLKBLK_1;

int main(void)
{
    chan c_out[2], c_in[3], c_meter;
    interface i2c_master_if i_i2c[1];
    par {
        on tile[0]: {
            xk_audio_316_mc_ab_board_setup(meter_hw_config);
            par {
                xk_audio_316_mc_ab_i2c_master(i_i2c);
                XUH_Manager(c_out, 2, c_in, 3);
                exercise(c_out, c_in, c_meter);
            }
        }
        on tile[1]: {
            interface i2s_frame_callback_if i_i2s;
            par {
                meter(i_i2s, i_i2c[0], c_meter);
                i2s_frame_master(i_i2s, p_dac, 1, p_adc, 1, 32, p_bclk, p_lrclk, p_mclk, bclk);
            }
        }
    }
    return 0;
}
