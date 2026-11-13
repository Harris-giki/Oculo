#pragma once
// Your private settings. This file is a template. Copy it to secrets.h and fill it in; secrets.h is not committed to git.

// Wi-Fi (the ESP32-S3 only supports 2.4 GHz networks)
#define WIFI_SSID      "YOUR_WIFI_NAME"
#define WIFI_PASSWORD  "YOUR_WIFI_PASSWORD"

// Your laptop's local IP address — server.py prints it when it starts.
// The laptop and the XIAO must be on the same Wi-Fi network.
#define SERVER_HOST    "192.168.1.100"

// Must match DEVICE_TOKEN in server/.env (leave both empty to disable)
#define DEVICE_TOKEN   ""
