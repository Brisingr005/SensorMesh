#pragma once
// Calibrate using raw GPIO2 readings with no stimulus, then with a stimulus.
// true: DO HIGH=no flame, DO LOW=flame; false: DO LOW=no flame, DO HIGH=flame.
// GPIO2 must connect to digital DO, not analog AO. Sensor output must be 3.3 V.
constexpr bool SENSOR_FLAME_ACTIVE_LOW = true;
