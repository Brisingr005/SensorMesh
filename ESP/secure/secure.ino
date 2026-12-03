// ESP32 on COM5. DHT22 data -> GPIO15; flame DO -> GPIO2.
constexpr bool SECURE_NODE = true;
constexpr char DEVICE_ID[] = "secure-01";
#include "node.h"
SensorMeshNode node;
void setup() { node.begin(); }
void loop() { node.tick(); }
