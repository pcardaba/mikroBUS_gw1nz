# UART: send "Hello" every second on mikroBUS TX, echo what arrives on RX

115200 baud, 8 data bits, no parity, 1 stop bit.  mikroBUS TX is the add-on board's output: connect
it to the RX of a USB-serial adapter (or of the host board), and RX to its TX, with a common GND.
The Waveshare adapter's own UART works too (3.3 V levels).
