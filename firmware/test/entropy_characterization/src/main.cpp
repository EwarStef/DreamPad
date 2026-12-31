#include "bootloader_random.h"
#include "esp_adc/adc_oneshot.h"
#include "esp_event.h"
#include "esp_random.h"
#include "esp_timer.h"
#include "esp_wifi.h"
#include "freertos/FreeRTOS.h"
#include "freertos/event_groups.h"
#include "freertos/task.h"
#include "mbedtls/platform_util.h"

#include <array>
#include <cstdint>
#include <cstdio>
#include <cstdlib>

#if CONFIG_ESP_PHY_CALIBRATION_AND_DATA_STORAGE || CONFIG_ESP_WIFI_NVS_ENABLED
#error "This test must not use Wi-Fi or PHY NVS storage"
#endif

namespace {
constexpr std::size_t kBlockSize = 32768;
constexpr std::size_t kBlocks = 32;
constexpr EventBits_t kWifiStarted = BIT0;
constexpr EventBits_t kWifiStopped = BIT1;
std::array<unsigned char, kBlockSize> buffer;

struct Statistics {
    uint32_t ones = 0;
    uint32_t runs = 0;
    int previous = -1;
    int64_t max_window_us = 0;
};

[[noreturn]] void fail(const char* stage, int error)
{
    std::printf("ENTROPY TEST FAIL stage=%s error=%d\n", stage, error);
    std::fflush(stdout);
    std::abort();
}

void check(esp_err_t error, const char* stage)
{
    if (error != ESP_OK) fail(stage, error);
}

Statistics collect_statistics()
{
    Statistics stats;
    for (std::size_t block = 0; block < kBlocks; ++block) {
        const int64_t start = esp_timer_get_time();
        bootloader_random_enable();
        esp_fill_random(buffer.data(), buffer.size());
        bootloader_random_disable();
        const int64_t duration = esp_timer_get_time() - start;
        if (duration < 0) fail("clock", -1);
        if (duration > stats.max_window_us) stats.max_window_us = duration;
        for (unsigned char byte : buffer) {
            for (int bit = 7; bit >= 0; --bit) {
                const int value = (byte >> bit) & 1;
                stats.ones += static_cast<uint32_t>(value);
                if (value != stats.previous) ++stats.runs;
                stats.previous = value;
            }
        }
        mbedtls_platform_zeroize(buffer.data(), buffer.size());
        vTaskDelay(pdMS_TO_TICKS(1) ? pdMS_TO_TICKS(1) : 1);
    }
    return stats;
}

int test_adc_after_entropy()
{
    adc_oneshot_unit_handle_t adc = nullptr;
    adc_oneshot_unit_init_cfg_t unit{};
    unit.unit_id = ADC_UNIT_1;
    check(adc_oneshot_new_unit(&unit, &adc), "adc_init");
    adc_oneshot_chan_cfg_t channel{};
    channel.atten = ADC_ATTEN_DB_12;
    channel.bitwidth = ADC_BITWIDTH_DEFAULT;
    check(adc_oneshot_config_channel(adc, ADC_CHANNEL_5, &channel), "adc_config");
    int value = -1;
    check(adc_oneshot_read(adc, ADC_CHANNEL_5, &value), "adc_read");
    check(adc_oneshot_del_unit(adc), "adc_deinit");
    if (value < 0 || value > 4095) fail("adc_range", value);
    return value;
}

void wifi_event(void* context, esp_event_base_t, int32_t event_id, void*)
{
    auto group = static_cast<EventGroupHandle_t>(context);
    if (event_id == WIFI_EVENT_STA_START) xEventGroupSetBits(group, kWifiStarted);
    if (event_id == WIFI_EVENT_STA_STOP) xEventGroupSetBits(group, kWifiStopped);
}

void test_wifi_after_entropy()
{
    check(esp_event_loop_create_default(), "event_loop_create");
    auto group = xEventGroupCreate();
    if (!group) fail("wifi_event_group", -1);
    esp_event_handler_instance_t handler = nullptr;
    check(esp_event_handler_instance_register(WIFI_EVENT, ESP_EVENT_ANY_ID, wifi_event, group, &handler),
          "wifi_event_register");
    wifi_init_config_t config = WIFI_INIT_CONFIG_DEFAULT();
    config.nvs_enable = 0;
    check(esp_wifi_init(&config), "wifi_init");
    check(esp_wifi_set_storage(WIFI_STORAGE_RAM), "wifi_storage");
    check(esp_wifi_set_mode(WIFI_MODE_STA), "wifi_mode");
    check(esp_wifi_start(), "wifi_start");
    if ((xEventGroupWaitBits(group, kWifiStarted, pdFALSE, pdTRUE, pdMS_TO_TICKS(10000)) & kWifiStarted) == 0) {
        fail("wifi_start_event", -1);
    }
    check(esp_wifi_stop(), "wifi_stop");
    if ((xEventGroupWaitBits(group, kWifiStopped, pdFALSE, pdTRUE, pdMS_TO_TICKS(10000)) & kWifiStopped) == 0) {
        fail("wifi_stop_event", -1);
    }
    check(esp_wifi_deinit(), "wifi_deinit");
    check(esp_event_handler_instance_unregister(WIFI_EVENT, ESP_EVENT_ANY_ID, handler), "wifi_event_unregister");
    check(esp_event_loop_delete_default(), "event_loop_delete");
    vEventGroupDelete(group);
}
}

extern "C" void app_main()
{
    const Statistics stats = collect_statistics();
    const int adc = test_adc_after_entropy();
    test_wifi_after_entropy();
    while (true) {
        std::printf("ENTROPY TEST RESULT bytes=%u ones=%u runs=%u windows=%u max_window_us=%lld adc_raw=%d wifi=started_stopped\n",
                    static_cast<unsigned int>(kBlockSize * kBlocks),
                    static_cast<unsigned int>(stats.ones), static_cast<unsigned int>(stats.runs),
                    static_cast<unsigned int>(kBlocks), static_cast<long long>(stats.max_window_us), adc);
        std::fflush(stdout);
        vTaskDelay(pdMS_TO_TICKS(3000));
    }
}
