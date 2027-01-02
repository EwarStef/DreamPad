#include "local_page_mount.hpp"
#include "local_page_files.hpp"

#include "esp_littlefs.h"

#if defined(ESP_PLATFORM)
#include "sdkconfig.h"
static_assert(CONFIG_LITTLEFS_OBJ_NAME_LEN > local_page_files::stage_name_bytes,
              "LittleFS object names must accommodate snapshot staging files");
#endif

esp_err_t LocalPageMount::mount()
{
    if (partition_) return ESP_ERR_INVALID_STATE;
    const auto* partition = esp_partition_find_first(
        ESP_PARTITION_TYPE_DATA, ESP_PARTITION_SUBTYPE_DATA_LITTLEFS, partition_label);
    if (!partition) return ESP_ERR_NOT_FOUND;
    if (partition->size != partition_bytes) return ESP_ERR_INVALID_SIZE;
    esp_vfs_littlefs_conf_t config{};
    config.base_path = base_path;
    config.partition = partition;
    config.format_if_mount_failed = false;
    config.grow_on_mount = false;
    const auto result = esp_vfs_littlefs_register(&config);
    if (result == ESP_OK) partition_ = partition;
    return result;
}

esp_err_t LocalPageMount::unmount()
{
    if (!partition_) return ESP_ERR_INVALID_STATE;
    const auto result = esp_vfs_littlefs_unregister_partition(partition_);
    if (result == ESP_OK) partition_ = nullptr;
    return result;
}
