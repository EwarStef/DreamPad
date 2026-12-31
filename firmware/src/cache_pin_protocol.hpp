#pragma once

#include "health_protocol.hpp"
#include "page_cache.hpp"

#include <algorithm>
#include <array>
#include <cstddef>
#include <cstdint>
#include <string_view>

namespace cache_pin_protocol {
enum class Type { ignored, next, committed, invalid };
struct Result {
    Type type = Type::ignored;
    std::string_view transfer{};
    uint32_t sequence = 0;
};

class Protocol {
public:
    constexpr Result consume(std::string_view line, std::string_view nonce, std::string_view displayed, PageCache& cache)
    {
        constexpr std::string_view prefix = "DREAMPAD/1 CACHE_PIN_";
        if (!line.starts_with(prefix)) return {};
        const auto end = line.find(' ', prefix.size());
        if (end == std::string_view::npos) return invalid();
        const auto command = line.substr(prefix.size(), end - prefix.size());
        if (command == "BEGIN") {
            std::array<std::string_view, 7> fields{};
            if (!health_protocol::split(line, fields) || fields[0] != "DREAMPAD/1" ||
                fields[1] != "CACHE_PIN_BEGIN") return invalid();
            if (fields[2] != nonce) return {};
            uint32_t revision = 0, count = 0;
            const bool same_nonce = last_revision_ &&
                nonce == std::string_view(last_nonce_.data(), last_nonce_.size());
            if (!PageCache::valid_token(nonce) || !PageCache::valid_token(fields[3]) ||
                !PageCache::valid_token(displayed) || fields[4] != displayed ||
                !health_protocol::decimal(fields[5], revision) || revision == 0 ||
                (same_nonce && revision <= last_revision_) ||
                !health_protocol::decimal(fields[6], count) || count > PageCache::capacity) return invalid();
            std::copy(nonce.begin(), nonce.end(), nonce_.begin());
            std::copy(fields[3].begin(), fields[3].end(), transfer_.begin());
            std::copy(displayed.begin(), displayed.end(), displayed_.begin());
            revision_ = revision;
            expected_ = count;
            received_ = 0;
            active_ = true;
            return {Type::next, fields[3], 0};
        }
        if (!active_) {
            if (command != "COMMIT" || !last_revision_ || !last_pins_current_) return {};
            std::array<std::string_view, 5> fields{};
            uint32_t revision = 0;
            if (!health_protocol::split(line, fields) || fields[0] != "DREAMPAD/1" ||
                fields[1] != "CACHE_PIN_COMMIT" || fields[2] != nonce ||
                !PageCache::valid_token(nonce) ||
                nonce != std::string_view(last_nonce_.data(), last_nonce_.size()) ||
                fields[3] != std::string_view(last_transfer_.data(), last_transfer_.size()) ||
                displayed != std::string_view(last_displayed_.data(), last_displayed_.size()) ||
                !health_protocol::decimal(fields[4], revision) || revision != last_revision_) return {};
            return {Type::committed, fields[3], last_count_};
        }
        if (nonce != std::string_view(nonce_.data(), nonce_.size()) ||
            displayed != std::string_view(displayed_.data(), displayed_.size())) return invalid();
        if (command == "KEY") {
            std::array<std::string_view, 6> fields{};
            if (!health_protocol::split(line, fields) || fields[0] != "DREAMPAD/1" ||
                fields[1] != "CACHE_PIN_KEY") return invalid();
            if (fields[2] != nonce || fields[3] != std::string_view(transfer_.data(), transfer_.size())) return {};
            uint32_t index = 0;
            if (!health_protocol::decimal(fields[4], index) || index != received_ ||
                received_ >= expected_ || !PageCache::valid_key(fields[5])) return invalid();
            for (std::size_t i = 0; i < received_; ++i) {
                if (fields[5] == std::string_view(keys_[i].data(), keys_[i].size())) return invalid();
            }
            std::copy(fields[5].begin(), fields[5].end(), keys_[received_].begin());
            ++received_;
            return {Type::next, fields[3], received_};
        }
        if (command == "COMMIT") {
            std::array<std::string_view, 5> fields{};
            if (!health_protocol::split(line, fields) || fields[0] != "DREAMPAD/1" ||
                fields[1] != "CACHE_PIN_COMMIT") return invalid();
            if (fields[2] != nonce || fields[3] != std::string_view(transfer_.data(), transfer_.size())) return {};
            uint32_t revision = 0;
            const bool same_nonce = last_revision_ &&
                nonce == std::string_view(last_nonce_.data(), last_nonce_.size());
            if (!health_protocol::decimal(fields[4], revision) || revision != revision_ ||
                (same_nonce && revision <= last_revision_) || received_ != expected_) return invalid();
            std::array<std::string_view, PageCache::capacity> keys{};
            for (std::size_t i = 0; i < received_; ++i) keys[i] = {keys_[i].data(), keys_[i].size()};
            if (!cache.set_pinned(keys, received_)) return invalid();
            last_revision_ = revision;
            last_count_ = received_;
            last_nonce_ = nonce_;
            last_transfer_ = transfer_;
            last_displayed_ = displayed_;
            last_pins_current_ = true;
            active_ = false;
            return {Type::committed, fields[3], received_};
        }
        return {};
    }

    constexpr bool clear_pins(PageCache& cache)
    {
        active_ = false;
        std::array<std::string_view, PageCache::capacity> empty{};
        if (!cache.set_pinned(empty, 0)) return false;
        last_pins_current_ = false;
        return true;
    }

    constexpr bool reset_session(PageCache& cache)
    {
        last_revision_ = 0;
        return clear_pins(cache);
    }

private:
    constexpr Result invalid()
    {
        active_ = false;
        return {Type::invalid};
    }

    std::array<char, 32> nonce_{};
    std::array<char, 32> transfer_{};
    std::array<char, 32> displayed_{};
    std::array<char, 32> last_nonce_{};
    std::array<char, 32> last_transfer_{};
    std::array<char, 32> last_displayed_{};
    std::array<std::array<char, 64>, PageCache::capacity> keys_{};
    uint32_t last_revision_ = 0;
    uint32_t revision_ = 0;
    uint32_t expected_ = 0;
    uint32_t received_ = 0;
    uint32_t last_count_ = 0;
    bool last_pins_current_ = false;
    bool active_ = false;
};
}
