# I2S audio master: 1 kHz triangle tone, 48 kHz, on header J4

Shows why the board has a 24.576 MHz oscillator (512 x 48 kHz): every audio clock is an exact
division, no PLL needed.  MCLK 12.288 MHz (J4.2), BCLK 3.072 MHz (J4.3), LRCLK 48 kHz (J4.4),
SDATA (J4.5): I2S format, 32-bit slots, 16-bit samples, same tone on both channels at -12 dBFS.
Connect an I2S DAC / amplifier board (3.3 V) to these pins and GND (J4.10).
