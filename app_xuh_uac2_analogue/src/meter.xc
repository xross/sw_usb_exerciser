#include <platform.h>
#include <xs1.h>
#include <stdint.h>
#include "i2s.h"
#include "xk_audio_316_mc_ab/board.h"
#include "meter.h"

/* The analogue side of the host always runs at 48 kHz. The sample rate of
 * the USB device does not change the analogue signals. */
#define SAMPLE_RATE  48000
#define MCLK         24576000
#define DATA_BITS    32
#define BLOCK        (SAMPLE_RATE / 100)

const xk_audio_316_mc_ab_config_t meter_hw_config = {
    CLK_FIXED, 0, MCLK, 0, AUD_316_PCM_FORMAT_I2S, DATA_BITS, 2
};

/* One period of each tone at 48 kHz. */
static const int32_t tone0[16] = {
              0,   205451603,   379625062,   496004047,
      536870912,   496004047,   379625062,   205451603,
              0,  -205451603,  -379625062,  -496004047,
     -536870912,  -496004047,  -379625062,  -205451603
};
static const int32_t tone1[12] = {
              0,   268435456,   464943848,   536870912,
      464943848,   268435456,           0,  -268435456,
     -464943848,  -536870912,  -464943848,  -268435456
};

void meter(server i2s_frame_callback_if i2s, client i2c_master_if i_i2c, chanend c_meter)
{
    unsigned phase0 = 0, phase1 = 0;
    unsigned frames = 0, blocks = 0;
    unsigned crossings[METER_CHANNELS] = {0, 0}, peak[METER_CHANNELS] = {0, 0};
    unsigned below[METER_CHANNELS] = {0, 0};
    unsigned least[METER_CHANNELS], most[METER_CHANNELS], low[METER_CHANNELS], high[METER_CHANNELS];
    /* The measurement of the first input across the streams. */
    unsigned loop_frames = 0, loop_blocks = 0, loop_crossings = 0, loop_peak = 0, loop_below = 0;
    unsigned loop_least = 0, loop_most = 0, loop_low = 0, loop_high = 0;
    unsigned loop_interval = 0, loop_longest = 0;

    xk_audio_316_mc_ab_AudioHwInit(i_i2c, meter_hw_config);
    while (1) {
        select {
        case i2s.init(i2s_config_t &?i2s_config, tdm_config_t &?tdm_config):
            i2s_config.mode = I2S_MODE_I2S;
            i2s_config.mclk_bclk_ratio = MCLK / (SAMPLE_RATE * 2 * DATA_BITS);
            xk_audio_316_mc_ab_AudioHwConfig(i_i2c, meter_hw_config, SAMPLE_RATE, MCLK, 0, DATA_BITS, DATA_BITS);
            break;

        case i2s.receive(size_t n, int32_t sample[n]):
            for (unsigned ch = 0; ch < METER_CHANNELS && ch < n; ++ch) {
                int32_t s = sample[ch];
                unsigned magnitude = s < 0 ? -(s + 1) : s;
                if (magnitude > peak[ch]) peak[ch] = magnitude;
                if (s < -METER_THRESHOLD) below[ch] = 1;
                else if (s > METER_THRESHOLD && below[ch]) {
                    below[ch] = 0;
                    ++crossings[ch];
                }
            }
            if (n) {
                int32_t s = sample[0];
                unsigned magnitude = s < 0 ? -(s + 1) : s;
                if (magnitude > loop_peak) loop_peak = magnitude;
                /* An interval that has no end also counts. */
                if (++loop_interval > loop_longest) loop_longest = loop_interval;
                if (s < -METER_THRESHOLD) loop_below = 1;
                else if (s > METER_THRESHOLD && loop_below) {
                    loop_below = 0;
                    ++loop_crossings;
                    loop_interval = 0;
                }
                if (++loop_frames == BLOCK) {
                    if (!loop_blocks || loop_crossings < loop_least) loop_least = loop_crossings;
                    if (!loop_blocks || loop_crossings > loop_most) loop_most = loop_crossings;
                    if (!loop_blocks || loop_peak < loop_low) loop_low = loop_peak;
                    if (!loop_blocks || loop_peak > loop_high) loop_high = loop_peak;
                    loop_crossings = loop_peak = loop_frames = 0;
                    ++loop_blocks;
                }
            }
            if (++frames == BLOCK) {
                for (unsigned ch = 0; ch < METER_CHANNELS; ++ch) {
                    if (!blocks || crossings[ch] < least[ch]) least[ch] = crossings[ch];
                    if (!blocks || crossings[ch] > most[ch]) most[ch] = crossings[ch];
                    if (!blocks || peak[ch] < low[ch]) low[ch] = peak[ch];
                    if (!blocks || peak[ch] > high[ch]) high[ch] = peak[ch];
                    crossings[ch] = peak[ch] = 0;
                }
                frames = 0;
                ++blocks;
            }
            break;

        case i2s.send(size_t n, int32_t sample[n]):
            for (unsigned ch = 0; ch < n; ++ch) sample[ch] = 0;
            sample[0] = tone0[phase0];
            sample[1] = tone1[phase1];
            phase0 = (phase0 + 1) & 15;
            phase1 = phase1 == 11 ? 0 : phase1 + 1;
            break;

        case i2s.restart_check() -> i2s_restart_t restart:
            restart = I2S_NO_RESTART;
            break;

        case c_meter :> int command:
            if (command == METER_LOOP_READ) {
                c_meter <: loop_blocks;
                c_meter <: loop_least;
                c_meter <: loop_most;
                c_meter <: loop_low;
                c_meter <: loop_high;
                c_meter <: loop_longest;
            } else if (command == METER_LOOP_RESET) {
                loop_frames = loop_blocks = loop_crossings = loop_peak = loop_below = 0;
                loop_least = loop_most = loop_low = loop_high = 0;
                /* The first interval is from this reset to the first crossing. */
                loop_interval = loop_longest = 0;
            } else if (command == METER_READ) {
                c_meter <: blocks;
                for (unsigned ch = 0; ch < METER_CHANNELS; ++ch) {
                    c_meter <: blocks ? least[ch] : 0;
                    c_meter <: blocks ? most[ch] : 0;
                    c_meter <: blocks ? low[ch] : 0;
                    c_meter <: blocks ? high[ch] : 0;
                }
            } else {
                /* Start a new measurement at the next sample. */
                frames = blocks = 0;
                for (unsigned ch = 0; ch < METER_CHANNELS; ++ch)
                    crossings[ch] = peak[ch] = below[ch] = 0;
            }
            break;
        }
    }
}
