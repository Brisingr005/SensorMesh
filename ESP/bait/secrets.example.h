#pragma once
constexpr char WIFI_SSID[] = "<WIFI_SSID>";
constexpr char WIFI_PASSWORD[] = "<WIFI_PASSWORD>";
constexpr char PI_HOST[] = "10.74.24.111";
constexpr char DEVICE_TOKEN[] = "<UNIQUE_DEVICE_TOKEN>";
constexpr char CA_CERT[] = R"CERT(<PI_CERTIFICATE_PEM>)CERT";

// Generate a distinct random password of at least 32 characters for HTTP Digest.
constexpr char CONTROL_PASSWORD[] = "";
