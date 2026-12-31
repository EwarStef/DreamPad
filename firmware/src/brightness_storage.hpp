#pragma once

#include "esp_err.h"
#include "nvs.h"

#include <cstdint>

namespace brightness_storage {
inline esp_err_t load(unsigned& value)
{
    nvs_handle_t handle;
    auto result = nvs_open("dreampad_ui", NVS_READONLY, &handle);
    if (result != ESP_OK) return result;
    uint8_t stored = 0;
    result = nvs_get_u8(handle, "brightness", &stored);
    nvs_close(handle);
    if (result != ESP_OK) return result;
    if (stored < 20 || stored > 100) return ESP_ERR_INVALID_RESPONSE;
    value = stored;
    return ESP_OK;
}

inline esp_err_t save(unsigned value)
{
    if (value < 20 || value > 100) return ESP_ERR_INVALID_ARG;
    nvs_handle_t handle;
    auto result = nvs_open("dreampad_ui", NVS_READWRITE, &handle);
    if (result != ESP_OK) return result;
    uint8_t stored = 0;
    result = nvs_get_u8(handle, "brightness", &stored);
    if (result == ESP_OK && stored == value) {
        nvs_close(handle);
        return ESP_OK;
    }
    if (result != ESP_OK && result != ESP_ERR_NVS_NOT_FOUND) {
        nvs_close(handle);
        return result;
    }
    result = nvs_set_u8(handle, "brightness", static_cast<uint8_t>(value));
    if (result == ESP_OK) result = nvs_commit(handle);
    nvs_close(handle);
    return result;
}
}
