#pragma once

#include "esp_err.h"
#include "esp_partition.h"

#include <cstddef>

class LocalPageMount {
public:
    static constexpr const char* partition_label = "dp_pages";
    static constexpr const char* base_path = "/dp_pages";
    static constexpr std::size_t partition_bytes = 8 * 1024 * 1024;

    esp_err_t mount();
    esp_err_t unmount();
    bool mounted() const { return partition_ != nullptr; }

private:
    const esp_partition_t* partition_ = nullptr;
};
