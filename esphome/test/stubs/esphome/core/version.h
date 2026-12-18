#pragma once
// Host stand-in: an ESPHome older than 2026.11.0, so the host build keeps the std::vector microphone callback.
#define VERSION_CODE(major, minor, patch) ((major) << 16 | (minor) << 8 | (patch))
#define ESPHOME_VERSION_CODE VERSION_CODE(2026, 10, 0)
