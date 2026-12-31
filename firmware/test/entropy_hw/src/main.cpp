#include "../../../src/seed_once_drbg.hpp"

#include "bootloader_random.h"
#include "driver/temperature_sensor.h"
#include "esp_random.h"
#include "esp_timer.h"
#include "freertos/FreeRTOS.h"
#include "freertos/task.h"

#include <algorithm>
#include <array>
#include <cmath>
#include <cstddef>
#include <cstdio>
#include <optional>

#if defined(DREAMPAD_ENTROPY_EARLY_TEST)
#if CONFIG_FREERTOS_UNICORE || !CONFIG_MBEDTLS_HARDWARE_AES || CONFIG_MBEDTLS_THREADING_C
#error "Early entropy test requires dual-core FreeRTOS, hardware AES, and no mbedTLS threading"
#endif
extern "C" volatile unsigned port_xSchedulerRunning[portNUM_PROCESSORS];
#endif

namespace {
struct EntropyRequest {
    std::size_t calls = 0;
    std::size_t last_size = 0;
};

int hardware_entropy(void* context, unsigned char* output, std::size_t size)
{
    auto& request = *static_cast<EntropyRequest*>(context);
    ++request.calls;
    request.last_size = size;
    esp_fill_random(output, size);
    return 0;
}

class EntropyWindow {
public:
    EntropyWindow() { bootloader_random_enable(); }
    ~EntropyWindow() { bootloader_random_disable(); }
    EntropyWindow(const EntropyWindow&) = delete;
    EntropyWindow& operator=(const EntropyWindow&) = delete;
};

struct TestResult {
    bool passed = false;
    bool startup_ok = true;
    SeedOnceDrbg::Result seed_result{SeedOnceDrbg::Status::invalid_state, 0};
    SeedOnceDrbg::Result first_generate{SeedOnceDrbg::Status::invalid_state, 0};
    SeedOnceDrbg::Result second_generate{SeedOnceDrbg::Status::invalid_state, 0};
    EntropyRequest request{};
    esp_err_t temperature_install = ESP_ERR_INVALID_STATE;
    esp_err_t temperature_enable = ESP_ERR_INVALID_STATE;
    esp_err_t temperature_read = ESP_ERR_INVALID_STATE;
    esp_err_t temperature_disable = ESP_ERR_INVALID_STATE;
    esp_err_t temperature_uninstall = ESP_ERR_INVALID_STATE;
    float temperature = 0;
    bool temperature_finite = false;
    bool samples_differ = false;
    bool samples_nonzero = false;
    int64_t window_us = -1;
};

#if defined(DREAMPAD_ENTROPY_EARLY_TEST)
std::optional<SeedOnceDrbg> early_drbg;
TestResult early_result;
unsigned int hook_calls = 0;
#if defined(DREAMPAD_ENTROPY_QEMU_TEST)
constexpr const char* kPass = "QEMU RNG EARLY SMOKE PASS";
constexpr const char* kFail = "QEMU RNG EARLY SMOKE FAIL";
#else
constexpr const char* kPass = "HW RNG EARLY SMOKE PASS";
constexpr const char* kFail = "HW RNG EARLY SMOKE FAIL";
#endif
#elif defined(DREAMPAD_ENTROPY_QEMU_TEST)
constexpr const char* kPass = "QEMU RNG SMOKE PASS";
constexpr const char* kFail = "QEMU RNG SMOKE FAIL";
#else
constexpr const char* kPass = "HW RNG SMOKE PASS";
constexpr const char* kFail = "HW RNG SMOKE FAIL";
#endif

void seed_during_entropy_window(SeedOnceDrbg& drbg, TestResult& result)
{
    const int64_t start = esp_timer_get_time();
    {
        EntropyWindow entropy_window;
        result.seed_result = drbg.seed(hardware_entropy, &result.request);
    }
    result.window_us = esp_timer_get_time() - start;
}

#if !defined(DREAMPAD_ENTROPY_QEMU_TEST)
void test_temperature_after_entropy_window(TestResult& result)
{
    temperature_sensor_handle_t sensor = nullptr;
    temperature_sensor_config_t config{};
    config.range_min = -10;
    config.range_max = 80;
    config.clk_src = TEMPERATURE_SENSOR_CLK_SRC_DEFAULT;
    result.temperature_install = temperature_sensor_install(&config, &sensor);
    if (result.temperature_install != ESP_OK) return;
    result.temperature_enable = temperature_sensor_enable(sensor);
    if (result.temperature_enable == ESP_OK) {
        result.temperature_read = temperature_sensor_get_celsius(sensor, &result.temperature);
        result.temperature_disable = temperature_sensor_disable(sensor);
    }
    result.temperature_uninstall = temperature_sensor_uninstall(sensor);
}
#endif

TestResult complete_smoke_test(SeedOnceDrbg& drbg, TestResult result)
{
    std::array<unsigned char, 32> first{};
    std::array<unsigned char, 32> second{};
    if (result.startup_ok && result.seed_result.status == SeedOnceDrbg::Status::ok) {
#if !defined(DREAMPAD_ENTROPY_QEMU_TEST)
        test_temperature_after_entropy_window(result);
#endif
        result.first_generate = drbg.generate(first.data(), first.size());
        result.second_generate = drbg.generate(second.data(), second.size());
    }

    result.samples_differ = first != second;
    result.samples_nonzero =
        std::any_of(first.begin(), first.end(), [](unsigned char value) { return value != 0; }) &&
        std::any_of(second.begin(), second.end(), [](unsigned char value) { return value != 0; });
    result.temperature_finite = result.temperature_read == ESP_OK && std::isfinite(result.temperature);
    bool temperature_ok = result.temperature_install == ESP_OK && result.temperature_enable == ESP_OK &&
        result.temperature_finite && result.temperature_disable == ESP_OK && result.temperature_uninstall == ESP_OK;
#if defined(DREAMPAD_ENTROPY_QEMU_TEST)
    temperature_ok = true;
#endif
    result.passed = result.startup_ok && result.window_us >= 0 &&
        result.seed_result.status == SeedOnceDrbg::Status::ok &&
        result.request.calls == 1 &&
        result.request.last_size == MBEDTLS_CTR_DRBG_KEYSIZE * 3 / 2 &&
        result.first_generate.status == SeedOnceDrbg::Status::ok &&
        result.second_generate.status == SeedOnceDrbg::Status::ok &&
        temperature_ok && result.samples_differ && result.samples_nonzero;
    mbedtls_platform_zeroize(first.data(), first.size());
    mbedtls_platform_zeroize(second.data(), second.size());
    return result;
}

[[noreturn]] void report_result(const TestResult& result)
{
    while (true) {
        if (result.passed) {
#if defined(DREAMPAD_ENTROPY_QEMU_TEST)
            std::printf("%s: seed_bytes=%u entropy_calls=%u window_us=%lld; no key persisted\n",
                        kPass,
                        static_cast<unsigned int>(result.request.last_size),
                        static_cast<unsigned int>(result.request.calls),
                        static_cast<long long>(result.window_us));
#else
            std::printf("%s: seed_bytes=%u entropy_calls=%u temperature=%.1f window_us=%lld; no key persisted\n",
                        kPass,
                        static_cast<unsigned int>(result.request.last_size),
                        static_cast<unsigned int>(result.request.calls),
                        static_cast<double>(result.temperature),
                        static_cast<long long>(result.window_us));
#endif
        } else {
            std::printf("%s: startup_ok=%d window_us=%lld seed_status=%u seed_error=%d entropy_calls=%u seed_bytes=%u "
                        "generate_status=%u,%u generate_errors=%d,%d "
                        "temperature_errors=%d,%d,%d,%d,%d finite=%d differing=%d nonzero=%d\n",
                        kFail, result.startup_ok, static_cast<long long>(result.window_us),
                        static_cast<unsigned int>(result.seed_result.status),
                        result.seed_result.mbedtls_error,
                        static_cast<unsigned int>(result.request.calls),
                        static_cast<unsigned int>(result.request.last_size),
                        static_cast<unsigned int>(result.first_generate.status),
                        static_cast<unsigned int>(result.second_generate.status),
                        result.first_generate.mbedtls_error, result.second_generate.mbedtls_error,
                        result.temperature_install, result.temperature_enable, result.temperature_read,
                        result.temperature_disable, result.temperature_uninstall,
                        result.temperature_finite, result.samples_differ, result.samples_nonzero);
        }
        std::fflush(stdout);
        vTaskDelay(pdMS_TO_TICKS(3000));
    }
}
}

#if defined(DREAMPAD_ENTROPY_EARLY_TEST)
extern "C" void port_start_app_hook()
{
    ++hook_calls;
    early_result.startup_ok = hook_calls == 1 &&
        xTaskGetSchedulerState() == taskSCHEDULER_NOT_STARTED &&
        port_xSchedulerRunning[0] == 0 && port_xSchedulerRunning[1] == 0;
    if (!early_result.startup_ok) return;
    early_drbg.emplace();
    seed_during_entropy_window(*early_drbg, early_result);
}
#endif

extern "C" void app_main()
{
    TestResult result;
#if defined(DREAMPAD_ENTROPY_EARLY_TEST)
    early_result.startup_ok = early_result.startup_ok && hook_calls == 1 &&
        xTaskGetSchedulerState() == taskSCHEDULER_RUNNING &&
        port_xSchedulerRunning[0] != 0 && port_xSchedulerRunning[1] != 0;
    if (early_drbg) {
        result = complete_smoke_test(*early_drbg, early_result);
        early_drbg.reset();
    } else {
        result = early_result;
        result.startup_ok = false;
    }
#else
    {
        SeedOnceDrbg drbg;
        seed_during_entropy_window(drbg, result);
        result = complete_smoke_test(drbg, result);
    }
#endif
    report_result(result);
}
