#include "esp_system.h"
#include "freertos/FreeRTOS.h"
#include "freertos/task.h"

#include "../../../src/seed_once_drbg.hpp"

#include <algorithm>
#include <array>
#include <cstdio>
#include <cstdlib>

#if CONFIG_FREERTOS_UNICORE || !CONFIG_MBEDTLS_HARDWARE_AES || CONFIG_MBEDTLS_THREADING_C
#error "Early-hook experiment requires dual-core FreeRTOS, hardware AES, and no mbedTLS threading"
#endif

extern "C" bool run_seed_once_drbg_tests();
extern "C" volatile unsigned port_xSchedulerRunning[portNUM_PROCESSORS];

namespace {
SeedOnceDrbg early_drbg;
unsigned int entropy_calls = 0;
unsigned int hook_calls = 0;
bool early_hook_passed = false;

int deterministic_entropy(void*, unsigned char* output, std::size_t size)
{
    // Insecure test input; never use for real keys.
    ++entropy_calls;
    std::fill_n(output, size, 0x42);
    return 0;
}
}

extern "C" void port_start_app_hook()
{
    ++hook_calls;
    const bool scheduler_stopped =
        xTaskGetSchedulerState() == taskSCHEDULER_NOT_STARTED &&
        port_xSchedulerRunning[0] == 0 && port_xSchedulerRunning[1] == 0;
    std::array<unsigned char, 32> output{};
    const auto seeded = early_drbg.seed(deterministic_entropy, nullptr);
    const auto generated = early_drbg.generate(output.data(), output.size());
    early_hook_passed = scheduler_stopped && hook_calls == 1 && entropy_calls == 1 &&
        seeded.status == SeedOnceDrbg::Status::ok &&
        generated.status == SeedOnceDrbg::Status::ok;
    mbedtls_platform_zeroize(output.data(), output.size());
}

extern "C" void app_main()
{
    std::array<unsigned char, 32> output{};
    const auto generated = early_drbg.generate(output.data(), output.size());
    mbedtls_platform_zeroize(output.data(), output.size());
    if (!early_hook_passed || hook_calls != 1 || entropy_calls != 1 ||
        xTaskGetSchedulerState() != taskSCHEDULER_RUNNING ||
        port_xSchedulerRunning[0] == 0 || port_xSchedulerRunning[1] == 0 ||
        generated.status != SeedOnceDrbg::Status::ok || !run_seed_once_drbg_tests()) {
        std::puts("DRBG TEST FAIL");
        std::fflush(stdout);
        std::abort();
    }
    std::puts("DRBG EARLY HOOK TEST PASS");
    std::puts("DRBG TEST PASS");
    std::fflush(stdout);
    esp_restart();
}
