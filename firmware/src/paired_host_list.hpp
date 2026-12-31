#pragma once

#include "display_text.hpp"

#include <array>
#include <cstddef>
#include <cstdint>
#include <string_view>

class PairedHostList {
public:
    static constexpr std::size_t capacity = 8;
    static constexpr std::size_t max_name_bytes = 64;
    using Fingerprint = std::array<uint8_t, 32>;

    struct Host {
        Fingerprint fingerprint{};
        std::array<char, max_name_bytes + 1> name{};
    };

    enum class Result { ok, invalid_name, duplicate, full, not_found };

    constexpr Result add(const Fingerprint& fingerprint, std::string_view name)
    {
        if (name.size() > max_name_bytes || !dreampad::valid_display_text(name)) {
            return Result::invalid_name;
        }
        if (find(fingerprint)) return Result::duplicate;
        if (size_ == capacity) return Result::full;

        Host host{};
        host.fingerprint = fingerprint;
        for (std::size_t i = 0; i < name.size(); ++i) host.name[i] = name[i];
        hosts_[size_++] = host;
        return Result::ok;
    }

    constexpr Result remove(const Fingerprint& fingerprint)
    {
        for (std::size_t i = 0; i < size_; ++i) {
            if (hosts_[i].fingerprint == fingerprint) {
                for (std::size_t j = i + 1; j < size_; ++j) hosts_[j - 1] = hosts_[j];
                hosts_[--size_] = Host{};
                return Result::ok;
            }
        }
        return Result::not_found;
    }

    constexpr void clear()
    {
        hosts_.fill(Host{});
        size_ = 0;
    }

    constexpr const Host* find(const Fingerprint& fingerprint) const
    {
        for (std::size_t i = 0; i < size_; ++i) {
            if (hosts_[i].fingerprint == fingerprint) return &hosts_[i];
        }
        return nullptr;
    }

    constexpr std::size_t size() const { return size_; }
    constexpr const Host* at(std::size_t index) const
    {
        return index < size_ ? &hosts_[index] : nullptr;
    }

private:
    std::array<Host, capacity> hosts_{};
    std::size_t size_ = 0;
};
