#pragma once

#include "esp_err.h"
#include "paired_host_list.hpp"

// Requires initialized NVS. A missing registry is reported as ESP_ERR_NVS_NOT_FOUND.
// On any write error, callers must reload before using the registry.
esp_err_t load_paired_hosts(PairedHostList& hosts);
esp_err_t save_paired_hosts(const PairedHostList& hosts);
