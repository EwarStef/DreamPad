#include "local_page_mount.hpp"
#include "esp_littlefs.h"

#include <cassert>
#include <cstring>

namespace {
esp_partition_t partition{LocalPageMount::partition_bytes};
bool exists = false;
int registrations = 0;
int unregistrations = 0;
esp_err_t register_result = ESP_OK;
esp_err_t unregister_result = ESP_OK;
}

const esp_partition_t* esp_partition_find_first(int type, int subtype, const char* label)
{
    assert(type == ESP_PARTITION_TYPE_DATA);
    assert(subtype == ESP_PARTITION_SUBTYPE_DATA_LITTLEFS);
    assert(std::strcmp(label, LocalPageMount::partition_label) == 0);
    return exists ? &partition : nullptr;
}

esp_err_t esp_vfs_littlefs_register(const esp_vfs_littlefs_conf_t* config)
{
    ++registrations;
    assert(config->partition == &partition);
    assert(config->partition_label == nullptr);
    assert(std::strcmp(config->base_path, LocalPageMount::base_path) == 0);
    assert(!config->format_if_mount_failed && !config->grow_on_mount);
    assert(!config->read_only && !config->dont_mount);
    return register_result;
}

esp_err_t esp_vfs_littlefs_unregister_partition(const esp_partition_t* selected)
{
    ++unregistrations;
    assert(selected == &partition);
    return unregister_result;
}

int main()
{
    LocalPageMount mount;
    assert(mount.mount() == ESP_ERR_NOT_FOUND && !mount.mounted());
    assert(registrations == 0);
    exists = true;
    partition.size -= 4096;
    assert(mount.mount() == ESP_ERR_INVALID_SIZE && registrations == 0);
    partition.size = LocalPageMount::partition_bytes;
    register_result = ESP_FAIL;
    assert(mount.mount() == ESP_FAIL && !mount.mounted());
    register_result = ESP_OK;
    assert(mount.mount() == ESP_OK && mount.mounted());
    assert(mount.mount() == ESP_ERR_INVALID_STATE);
    unregister_result = ESP_FAIL;
    assert(mount.unmount() == ESP_FAIL && mount.mounted());
    unregister_result = ESP_OK;
    assert(mount.unmount() == ESP_OK && !mount.mounted());
    assert(mount.unmount() == ESP_ERR_INVALID_STATE);
    assert(registrations == 2 && unregistrations == 2);
}
