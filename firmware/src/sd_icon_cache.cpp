#include "sd_icon_cache.hpp"
#include "icon_crc32.hpp"

#include "driver/sdspi_host.h"
#include "driver/spi_common.h"
#include "esp_display_panel.hpp"
#include "esp_log.h"
#include "esp_vfs_fat.h"
#include "mbedtls/sha256.h"
#include "sdmmc_cmd.h"

#if DREAMPAD_BOUNCE_STAGE_DIAGNOSTICS
#include "bounce_stage_timing.hpp"
#endif

#include <array>
#include <cerrno>
#include <cstdio>
#include <cstring>
#include <dirent.h>
#include <fcntl.h>
#include <sys/stat.h>
#include <unistd.h>

namespace {
constexpr const char* tag = "sd_icon_cache";
constexpr const char* mount_point = "/sdcard";
constexpr const char* cache_dir = "/sdcard/DPCACHE";
constexpr std::size_t max_entries = 4096;

void cache_path(char (&path)[40], const IconCache::Digest& digest)
{
    std::snprintf(path, sizeof(path), "%s/%02X%02X%02X%02X.BIN", cache_dir,
                  digest[0], digest[1], digest[2], digest[3]);
}

}

bool SdIconCache::initialize(esp_panel::board::Board& board)
{
    auto* io = board.getIO_Expander();
    if (!io || !io->getBase() || !io->getBase()->digitalWrite(4, 0)) {
        ESP_LOGW(tag, "Cannot select SD card using CH422G");
        return false;
    }

    sdmmc_host_t host = SDSPI_HOST_DEFAULT();
    spi_bus_config_t bus{};
    bus.mosi_io_num = 11;
    bus.miso_io_num = 13;
    bus.sclk_io_num = 12;
    bus.quadwp_io_num = -1;
    bus.quadhd_io_num = -1;
    bus.max_transfer_sz = 4000;
    const auto bus_result = spi_bus_initialize(static_cast<spi_host_device_t>(host.slot), &bus, SDSPI_DEFAULT_DMA);
    if (bus_result != ESP_OK) {
        ESP_LOGW(tag, "SD SPI initialization failed: %s", esp_err_to_name(bus_result));
        return false;
    }
    sdspi_device_config_t slot = SDSPI_DEVICE_CONFIG_DEFAULT();
    slot.gpio_cs = SDSPI_SLOT_NO_CS;
    slot.host_id = static_cast<spi_host_device_t>(host.slot);
    esp_vfs_fat_sdmmc_mount_config_t config{};
    config.format_if_mount_failed = false;
    config.max_files = 4;
    sdmmc_card_t* card = nullptr;
    const auto result = esp_vfs_fat_sdspi_mount(mount_point, &host, &slot, &config, &card);
    if (result != ESP_OK) {
        ESP_LOGW(tag, "SD mount failed (card unchanged): %s", esp_err_to_name(result));
        const auto cleanup = spi_bus_free(static_cast<spi_host_device_t>(host.slot));
        if (cleanup != ESP_OK) ESP_LOGW(tag, "SD SPI cleanup failed: %s", esp_err_to_name(cleanup));
        return false;
    }
    const auto abandon_mount = [&]() {
        const auto unmount = esp_vfs_fat_sdcard_unmount(mount_point, card);
        if (unmount != ESP_OK) ESP_LOGW(tag, "SD unmount failed: %s", esp_err_to_name(unmount));
        const auto cleanup = spi_bus_free(static_cast<spi_host_device_t>(host.slot));
        if (cleanup != ESP_OK) ESP_LOGW(tag, "SD SPI cleanup failed: %s", esp_err_to_name(cleanup));
        return false;
    };
    if (mkdir(cache_dir, 0755) != 0 && errno != EEXIST) {
        ESP_LOGW(tag, "Cannot create SD cache directory: %s", std::strerror(errno));
        return abandon_mount();
    }
    struct stat info{};
    if (stat(cache_dir, &info) != 0 || !S_ISDIR(info.st_mode)) {
        ESP_LOGW(tag, "SD cache path is not a directory");
        return abandon_mount();
    }
    DIR* dir = opendir(cache_dir);
    if (!dir) {
        ESP_LOGW(tag, "Cannot inspect SD cache: %s", std::strerror(errno));
        return abandon_mount();
    }
    errno = 0;
    while (const auto* entry = readdir(dir)) {
        if (std::strcmp(entry->d_name, ".") != 0 && std::strcmp(entry->d_name, "..") != 0 &&
            ++entries_ == max_entries) break;
    }
    const int read_error = errno;
    const int close_error = closedir(dir);
    if (read_error != 0 || close_error != 0) {
        ESP_LOGW(tag, "Cannot inspect SD cache directory");
        return abandon_mount();
    }
    available_ = true;
    ESP_LOGI(tag, "SD icon cache available");
    return true;
}

bool SdIconCache::read(const IconCache::Digest& digest, uint32_t crc, uint8_t* output, std::size_t size)
{
#if DREAMPAD_BOUNCE_STAGE_DIAGNOSTICS
    bounce_stage::Scope phase(bounce_stage::Phase::sd_read);
#endif
    if (!available_) return false;
    char path[40];
    cache_path(path, digest);
    FILE* file = std::fopen(path, "rb");
    if (!file) {
        if (errno != ENOENT) ESP_LOGW(tag, "Cannot read SD icon: %s", std::strerror(errno));
        return false;
    }
    IconCache::Digest stored{};
    const bool complete = std::fread(stored.data(), 1, stored.size(), file) == stored.size() &&
        stored == digest && std::fread(output, 1, size, file) == size && std::fgetc(file) == EOF &&
        !std::ferror(file);
    const int close_result = std::fclose(file);
    IconCache::Digest actual{};
    if (!complete || close_result != 0 ||
        mbedtls_sha256(output, size, actual.data(), 0) != 0 || actual != digest ||
        icon_crc32(output, size) != crc) {
        ESP_LOGW(tag, "SD icon invalid or incomplete: %s", path);
        return false;
    }
    return true;
}

void SdIconCache::put(const IconCache::Digest& digest, const uint8_t* pixels, std::size_t size)
{
#if DREAMPAD_BOUNCE_STAGE_DIAGNOSTICS
    bounce_stage::Scope phase(bounce_stage::Phase::sd_write);
#endif
    if (!available_) return;
    if (entries_ >= max_entries) {
        if (!limit_reported_) {
            ESP_LOGW(tag, "SD icon cache has reached its %u-file limit", static_cast<unsigned>(max_entries));
            limit_reported_ = true;
        }
        return;
    }
    char path[40];
    cache_path(path, digest);
    const int fd = open(path, O_WRONLY | O_CREAT | O_EXCL, 0644);
    if (fd < 0) {
        if (errno != EEXIST) ESP_LOGW(tag, "Cannot create SD icon: %s", std::strerror(errno));
        return;
    }
    ++entries_;
    FILE* file = fdopen(fd, "wb");
    if (!file) {
        ESP_LOGW(tag, "Cannot open SD icon stream: %s", std::strerror(errno));
        close(fd);
        return;
    }
    const bool written = std::fwrite(digest.data(), 1, digest.size(), file) == digest.size() &&
        std::fwrite(pixels, 1, size, file) == size && std::fflush(file) == 0;
    const int close_result = std::fclose(file);
    if (!written || close_result != 0) ESP_LOGW(tag, "SD icon write incomplete: %s", path);
}
