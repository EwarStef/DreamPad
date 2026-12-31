#include "paired_host_storage.hpp"

#include "nvs.h"

#include <array>
#include <cstddef>
#include <cstdint>
#include <cstring>
#include <string_view>

namespace {

constexpr char kNamespace[] = "dreampad_pairs";
constexpr char kKey[] = "hosts";
constexpr std::array<uint8_t, 4> kMagic{'D', 'P', 'H', 1};
constexpr std::size_t kMaxSize = kMagic.size() + 1 +
    PairedHostList::capacity * (PairedHostList::Fingerprint{}.size() + 1 +
                                PairedHostList::max_name_bytes);
using Buffer = std::array<uint8_t, kMaxSize>;

std::size_t encode(const PairedHostList& hosts, Buffer& data)
{
    std::size_t pos = 0;
    for (auto byte : kMagic) data[pos++] = byte;
    data[pos++] = static_cast<uint8_t>(hosts.size());
    for (std::size_t i = 0; i < hosts.size(); ++i) {
        const auto& host = *hosts.at(i);
        for (auto byte : host.fingerprint) data[pos++] = byte;
        const auto name_length = std::strlen(host.name.data());
        data[pos++] = static_cast<uint8_t>(name_length);
        for (std::size_t j = 0; j < name_length; ++j) {
            data[pos++] = static_cast<uint8_t>(host.name[j]);
        }
    }
    return pos;
}

bool decode(const Buffer& data, std::size_t size, PairedHostList& output)
{
    if (size < kMagic.size() + 1 || size > data.size()) return false;
    std::size_t pos = 0;
    for (auto byte : kMagic) {
        if (data[pos++] != byte) return false;
    }
    const std::size_t count = data[pos++];
    if (count > PairedHostList::capacity) return false;

    PairedHostList decoded;
    for (std::size_t i = 0; i < count; ++i) {
        PairedHostList::Fingerprint fingerprint{};
        if (size - pos < fingerprint.size() + 1) return false;
        for (auto& byte : fingerprint) byte = data[pos++];
        const std::size_t name_length = data[pos++];
        if (name_length == 0 || name_length > PairedHostList::max_name_bytes ||
            name_length > size - pos) return false;
        const auto name = std::string_view(
            reinterpret_cast<const char*>(data.data() + pos), name_length);
        if (decoded.add(fingerprint, name) != PairedHostList::Result::ok) return false;
        pos += name_length;
    }
    if (pos != size) return false;
    output = decoded;
    return true;
}

}  // namespace

esp_err_t load_paired_hosts(PairedHostList& hosts)
{
    nvs_handle_t handle;
    esp_err_t result = nvs_open(kNamespace, NVS_READONLY, &handle);
    if (result != ESP_OK) return result;
    Buffer data{};
    std::size_t size = data.size();
    nvs_type_t type;
    result = nvs_find_key(handle, kKey, &type);
    if (result == ESP_OK && type != NVS_TYPE_BLOB) {
        result = ESP_ERR_NVS_TYPE_MISMATCH;
    }
    if (result == ESP_OK) result = nvs_get_blob(handle, kKey, data.data(), &size);
    nvs_close(handle);
    if (result != ESP_OK) return result;
    if (!decode(data, size, hosts)) return ESP_ERR_INVALID_RESPONSE;
    return ESP_OK;
}

esp_err_t save_paired_hosts(const PairedHostList& hosts)
{
    Buffer data{};
    const std::size_t size = encode(hosts, data);
    nvs_handle_t handle;
    esp_err_t result = nvs_open(kNamespace, NVS_READWRITE, &handle);
    if (result != ESP_OK) return result;
    result = nvs_set_blob(handle, kKey, data.data(), size);
    if (result == ESP_OK) result = nvs_commit(handle);
    nvs_close(handle);
    return result;
}
