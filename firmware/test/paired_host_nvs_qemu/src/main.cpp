#include "paired_host_storage.hpp"
#include "brightness_storage.hpp"

#include "nvs.h"
#include "nvs_flash.h"
#include "esp_system.h"

#include <array>
#include <cstdio>
#include <cstdlib>
#include <string_view>

namespace {

[[noreturn]] void fail(const char* stage, int result)
{
    std::printf("PAIRED_HOST_NVS_FAIL %s %d\n", stage, result);
    std::fflush(stdout);
    std::abort();
}

void require(bool condition, const char* stage)
{
    if (!condition) fail(stage, 0);
}

void check(esp_err_t actual, esp_err_t expected, const char* stage)
{
    if (actual != expected) fail(stage, actual);
}

PairedHostList::Fingerprint fingerprint(uint8_t value)
{
    PairedHostList::Fingerprint result{};
    result[0] = value;
    return result;
}

void write_raw(const uint8_t* data, std::size_t size)
{
    nvs_handle_t handle;
    check(nvs_open("dreampad_pairs", NVS_READWRITE, &handle), ESP_OK, "raw_open");
    check(nvs_set_blob(handle, "hosts", data, size), ESP_OK, "raw_set");
    check(nvs_commit(handle), ESP_OK, "raw_commit");
    nvs_close(handle);
}

}  // namespace

extern "C" void app_main()
{
    PairedHostList uninitialized;
    check(load_paired_hosts(uninitialized), ESP_ERR_NVS_NOT_INITIALIZED, "load_uninitialized");
    check(save_paired_hosts(uninitialized), ESP_ERR_NVS_NOT_INITIALIZED, "save_uninitialized");
    check(nvs_flash_init(), ESP_OK, "init");
    nvs_handle_t test_handle;
    check(nvs_open("dp_nvs_test", NVS_READWRITE, &test_handle), ESP_OK, "test_open");
    uint8_t phase = 0;
    const auto phase_result = nvs_get_u8(test_handle, "phase", &phase);
    if (phase_result != ESP_OK && phase_result != ESP_ERR_NVS_NOT_FOUND) {
        fail("read_phase", phase_result);
    }
    if (phase == 2) {
        PairedHostList recovered;
        check(load_paired_hosts(recovered), ESP_OK, "revocation_restart_load");
        require(recovered.size() == 7 && !recovered.find(fingerprint(3)) &&
                recovered.find(fingerprint(4)), "revocation_restart_contents");
        nvs_close(test_handle);
        std::puts("PAIRED_HOST_NVS_REVOCATION_PASS");
        std::fflush(stdout);
        esp_restart();
    }
    if (phase == 1) {
        unsigned brightness = 100;
        check(brightness_storage::load(brightness), ESP_OK, "brightness_restart_load");
        require(brightness == 45, "brightness_restart_value");
        PairedHostList recovered;
        check(load_paired_hosts(recovered), ESP_OK, "restart_load");
        require(recovered.size() == PairedHostList::capacity &&
                recovered.find(fingerprint(0)) && recovered.find(fingerprint(7)),
                "restart_contents");
        require(recovered.remove(fingerprint(3)) == PairedHostList::Result::ok, "restart_remove");
        check(save_paired_hosts(recovered), ESP_OK, "restart_save");
        phase = 2;
        check(nvs_set_u8(test_handle, "phase", phase), ESP_OK, "set_final_phase");
        check(nvs_commit(test_handle), ESP_OK, "commit_final_phase");
        nvs_close(test_handle);
        std::puts("PAIRED_HOST_NVS_RESTART_PASS");
        std::fflush(stdout);
        esp_restart();
    }
    require(phase == 0, "unexpected_test_phase");
    unsigned brightness = 77;
    check(brightness_storage::load(brightness), ESP_ERR_NVS_NOT_FOUND, "brightness_missing");
    require(brightness == 77, "brightness_missing_changed_output");
    check(brightness_storage::save(19), ESP_ERR_INVALID_ARG, "brightness_low");
    check(brightness_storage::save(101), ESP_ERR_INVALID_ARG, "brightness_high");
    check(brightness_storage::save(45), ESP_OK, "brightness_save");
    check(brightness_storage::save(45), ESP_OK, "brightness_same");
    check(brightness_storage::load(brightness), ESP_OK, "brightness_load");
    require(brightness == 45, "brightness_value");
    nvs_handle_t brightness_handle;
    check(nvs_open("dreampad_ui", NVS_READWRITE, &brightness_handle), ESP_OK, "brightness_raw_open");
    check(nvs_set_u8(brightness_handle, "brightness", 101), ESP_OK, "brightness_raw_set");
    check(nvs_commit(brightness_handle), ESP_OK, "brightness_raw_commit");
    nvs_close(brightness_handle);
    check(brightness_storage::load(brightness), ESP_ERR_INVALID_RESPONSE, "brightness_corrupt");
    require(brightness == 45, "brightness_corrupt_changed_output");
    check(brightness_storage::save(45), ESP_OK, "brightness_repair");
    PairedHostList hosts;
    require(hosts.add(fingerprint(99), "sentinel") == PairedHostList::Result::ok, "sentinel");
    check(load_paired_hosts(hosts), ESP_ERR_NVS_NOT_FOUND, "missing");
    require(hosts.find(fingerprint(99)) != nullptr, "missing_changed_output");

    PairedHostList saved;
    constexpr char max_name[] =
        "1234567890123456789012345678901234567890123456789012345678901234";
    for (uint8_t i = 0; i < PairedHostList::capacity; ++i) {
        const char* name = i == 0 ? max_name : i == 1 ? "Komputer \xc5\x81" : "Computer";
        require(saved.add(fingerprint(i), name) == PairedHostList::Result::ok, "add");
    }
    check(save_paired_hosts(saved), ESP_OK, "save");
    check(load_paired_hosts(hosts), ESP_OK, "load");
    require(hosts.size() == PairedHostList::capacity && hosts.find(fingerprint(99)) == nullptr,
            "roundtrip_count");
    for (uint8_t i = 0; i < PairedHostList::capacity; ++i) {
        const auto* host = hosts.find(fingerprint(i));
        const char* name = i == 0 ? max_name : i == 1 ? "Komputer \xc5\x81" : "Computer";
        require(host && std::string_view(host->name.data()) == name, "roundtrip_entry");
    }
    require(hosts.remove(fingerprint(3)) == PairedHostList::Result::ok, "remove");
    check(save_paired_hosts(hosts), ESP_OK, "save_removal");
    PairedHostList reloaded;
    check(load_paired_hosts(reloaded), ESP_OK, "load_removal");
    require(reloaded.size() == 7 && !reloaded.find(fingerprint(3)) &&
            reloaded.find(fingerprint(4)), "removal");

    const std::array<uint8_t, 5> bad_version{'D', 'P', 'H', 2, 0};
    write_raw(bad_version.data(), bad_version.size());
    check(load_paired_hosts(reloaded), ESP_ERR_INVALID_RESPONSE, "bad_version");
    require(reloaded.size() == 7 && reloaded.find(fingerprint(4)), "corruption_changed_output");

    const std::array<uint8_t, 5> truncated{'D', 'P', 'H', 1, 1};
    write_raw(truncated.data(), truncated.size());
    check(load_paired_hosts(reloaded), ESP_ERR_INVALID_RESPONSE, "truncated");

    const std::array<uint8_t, 5> excessive_count{'D', 'P', 'H', 1, 9};
    write_raw(excessive_count.data(), excessive_count.size());
    check(load_paired_hosts(reloaded), ESP_ERR_INVALID_RESPONSE, "excessive_count");

    const std::array<uint8_t, 6> trailing{'D', 'P', 'H', 1, 0, 0};
    write_raw(trailing.data(), trailing.size());
    check(load_paired_hosts(reloaded), ESP_ERR_INVALID_RESPONSE, "trailing");

    std::array<uint8_t, 73> duplicate{'D', 'P', 'H', 1, 2};
    duplicate[37] = 1;
    duplicate[38] = 'A';
    duplicate[71] = 1;
    duplicate[72] = 'B';
    write_raw(duplicate.data(), duplicate.size());
    check(load_paired_hosts(reloaded), ESP_ERR_INVALID_RESPONSE, "duplicate");

    std::array<uint8_t, 39> invalid_name{'D', 'P', 'H', 1, 1};
    invalid_name[37] = 1;
    invalid_name[38] = '\n';
    write_raw(invalid_name.data(), invalid_name.size());
    check(load_paired_hosts(reloaded), ESP_ERR_INVALID_RESPONSE, "invalid_name");
    invalid_name[38] = 0xff;
    write_raw(invalid_name.data(), invalid_name.size());
    check(load_paired_hosts(reloaded), ESP_ERR_INVALID_RESPONSE, "invalid_utf8");
    require(reloaded.size() == 7 && reloaded.find(fingerprint(4)),
            "invalid_data_changed_output");

    std::array<uint8_t, 1024> oversized{};
    write_raw(oversized.data(), oversized.size());
    check(load_paired_hosts(reloaded), ESP_ERR_NVS_INVALID_LENGTH, "oversized");

    nvs_handle_t handle;
    check(nvs_open("dreampad_pairs", NVS_READWRITE, &handle), ESP_OK, "type_open");
    check(nvs_erase_key(handle, "hosts"), ESP_OK, "type_erase");
    check(nvs_set_u8(handle, "hosts", 1), ESP_OK, "type_set");
    check(nvs_commit(handle), ESP_OK, "type_commit");
    nvs_close(handle);
    check(load_paired_hosts(reloaded), ESP_ERR_NVS_TYPE_MISMATCH, "wrong_type");
    check(nvs_open("dreampad_pairs", NVS_READWRITE, &handle), ESP_OK, "restore_open");
    check(nvs_erase_key(handle, "hosts"), ESP_OK, "restore_erase");
    check(nvs_commit(handle), ESP_OK, "restore_commit");
    nvs_close(handle);

    reloaded.clear();
    check(save_paired_hosts(reloaded), ESP_OK, "save_empty");
    check(load_paired_hosts(hosts), ESP_OK, "load_empty");
    require(hosts.size() == 0, "empty");

    check(save_paired_hosts(saved), ESP_OK, "save_before_restart");
    check(nvs_set_u8(test_handle, "phase", 1), ESP_OK, "set_restart_phase");
    check(nvs_commit(test_handle), ESP_OK, "commit_restart_phase");
    nvs_close(test_handle);
    std::puts("PAIRED_HOST_NVS_FIRST_BOOT_PASS");
    std::fflush(stdout);
    esp_restart();
}
