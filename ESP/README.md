# Final ESP32 firmware

- Open `secure/secure.ino` in Arduino IDE and select COM5.
- Open `bait/bait.ino` in Arduino IDE and select COM7.
- Board: ESP32 Dev Module; upload speed: 115200.
- Libraries: ArduinoJson, DHT sensor library by Adafruit, Adafruit Unified Sensor.

Both boards: DHT22 DATA -> GPIO15; flame DO -> GPIO2; sensor VCC -> 3V3;
sensor GND -> GND. Flame AO stays disconnected. Both sensors share power in parallel.
The corrected flame input uses active-LOW sensing, a pull-up and debounce.
No GPIO16 LED is driven. An external LED requires a series resistor.

Each sketch is self-contained: retain node.h, flame_config.h and secrets.h beside it.
The private secrets.h files contain Wi-Fi/device credentials and the Pi certificate.
Do not share them publicly. These are the previously verified firmware sources;
reorganization does not upload or modify the boards.
