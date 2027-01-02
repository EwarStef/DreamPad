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
    constexpr Result consume(std::string_view line, std::string_view nonce, std::string_view displayed,
                             PageCache& cache, std::string_view displayed_key = {})
    {
        constexpr std::string_view prefix = "DREAMPAD/1 CACHE_PIN_";
        if (!line.starts_with(prefix)) return {};
        const auto end = line.find(' ', prefix.size());
        if (end == std::string_view::npos) return invalid();
        const auto command = line.substr(prefix.size(), end - prefix.size());
        if (command == "BEGIN") {
            std::array<std::string_view, 9> extended{};
            std::array<std::string_view, 7> legacy{};
            const bool has_route_fields = health_protocol::split(line, extended);
            if ((!has_route_fields && !health_protocol::split(line, legacy)) ||
                (has_route_fields ? extended[1] : legacy[1]) != "CACHE_PIN_BEGIN") return invalid();
            const auto fields_nonce = has_route_fields ? extended[2] : legacy[2];
            if (fields_nonce != nonce) return {};
            const auto transfer = has_route_fields ? extended[3] : legacy[3];
            const auto source = has_route_fields ? extended[8] : std::string_view{};
            const auto displayed_token = has_route_fields ? extended[4] : legacy[4];
            const auto revision_text = has_route_fields ? extended[5] : legacy[5];
            const auto count_text = has_route_fields ? extended[6] : legacy[6];
            const auto route_count_text = has_route_fields ? extended[7] : std::string_view("0");
#if DREAMPAD_EXPERIMENTAL_LOCAL_CACHE
            invalidate_hints();
            if (has_route_fields && source != displayed_key) return invalid();
#else
            (void)displayed_key;
#endif
            uint32_t revision = 0, count = 0, route_count = 0;
            const bool same_nonce = last_revision_ &&
                nonce == std::string_view(last_nonce_.data(), last_nonce_.size());
            if (!PageCache::valid_token(nonce) || !PageCache::valid_token(transfer) ||
                !PageCache::valid_token(displayed) || displayed_token != displayed ||
                !health_protocol::decimal(revision_text, revision) || revision == 0 ||
                (same_nonce && revision <= last_revision_) ||
                !health_protocol::decimal(count_text, count) || count > PageCache::capacity ||
                !health_protocol::decimal(route_count_text, route_count) || route_count > route_capacity ||
                (has_route_fields && (!PageCache::valid_key(source) || count == 0))) return invalid();
            std::copy(nonce.begin(), nonce.end(), nonce_.begin());
            std::copy(transfer.begin(), transfer.end(), transfer_.begin());
            std::copy(displayed.begin(), displayed.end(), displayed_.begin());
            source_key_.fill('\0');
            if (has_route_fields) std::copy(source.begin(), source.end(), source_key_.begin());
            revision_ = revision;
            expected_ = count;
            received_ = 0;
            expected_routes_ = route_count;
            received_routes_ = 0;
            staging_routes_ = {};
            invalidate_hints();
            active_ = true;
            return {Type::next, transfer, 0};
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
            return {Type::committed, fields[3], last_ack_count_};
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
        if (command == "ROUTE") {
            std::array<std::string_view, 8> fields{};
            if (!health_protocol::split(line, fields) || fields[0] != "DREAMPAD/1" ||
                fields[1] != "CACHE_PIN_ROUTE") return invalid();
            if (fields[2] != nonce || fields[3] != std::string_view(transfer_.data(), transfer_.size())) return {};
            uint32_t sequence = 0;
            if (!health_protocol::decimal(fields[4], sequence) || received_ != expected_ ||
                sequence != received_ + received_routes_ || received_routes_ >= expected_routes_ ||
                !valid_action(fields[5]) || !PageCache::valid_key(fields[7]) ||
                !contains_key(fields[7])) return invalid();
            const bool footer = fields[5] == "footer0" || fields[5] == "footer1";
            const bool menu = fields[5].starts_with("page") || fields[5].starts_with("prof");
            if (((footer || menu) && !PageCache::valid_token(fields[6])) ||
                (!footer && !menu && fields[6] != "-"))
                return invalid();
            for (std::size_t index = 0; index < received_routes_; ++index) {
                if (fields[5] == std::string_view(staging_routes_[index].action.data())) return invalid();
            }
            auto& route = staging_routes_[received_routes_++];
            std::copy(fields[5].begin(), fields[5].end(), route.action.begin());
            std::copy(fields[6].begin(), fields[6].end(), route.context_revision.begin());
            std::copy(fields[7].begin(), fields[7].end(), route.key.begin());
            return {Type::next, fields[3], received_ + received_routes_};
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
                (same_nonce && revision <= last_revision_) || received_ != expected_ ||
                received_routes_ != expected_routes_ ||
                (expected_routes_ && !contains_key(std::string_view(source_key_.data(), 64)))) return invalid();
            std::array<std::string_view, PageCache::capacity> keys{};
            for (std::size_t i = 0; i < received_; ++i) keys[i] = {keys_[i].data(), keys_[i].size()};
            if (!cache.set_pinned(keys, received_)) return invalid();
            committed_routes_ = staging_routes_;
            committed_route_count_ = received_routes_;
            last_revision_ = revision;
            last_ack_count_ = received_ + received_routes_;
            last_nonce_ = nonce_;
            last_transfer_ = transfer_;
            last_displayed_ = displayed_;
            last_source_key_ = source_key_;
            last_route_count_ = committed_route_count_;
            last_pins_current_ = true;
            last_hints_current_ = true;
            active_ = false;
            return {Type::committed, fields[3], last_ack_count_};
        }
        return {};
    }

    constexpr std::string_view hint(std::string_view displayed, std::string_view action,
                                    std::string_view context_revision) const
    {
        if (!last_hints_current_ || displayed != std::string_view(last_displayed_.data(), 32) ||
            !PageCache::valid_key(std::string_view(last_source_key_.data(), 64))) return {};
        for (std::size_t index = 0; index < last_route_count_; ++index) {
            const auto& route = committed_routes_[index];
            if (action != std::string_view(route.action.data()) ||
                context_revision != std::string_view(route.context_revision.data())) continue;
            return {route.key.data(), route.key.size()};
        }
        return {};
    }

    constexpr std::size_t route_count() const { return last_hints_current_ ? last_route_count_ : 0; }

    constexpr std::string_view route_action(std::size_t index) const
    {
        if (index >= route_count()) return {};
        return std::string_view(committed_routes_[index].action.data());
    }

    constexpr void invalidate_hints()
    {
        committed_route_count_ = 0;
        last_route_count_ = 0;
        last_hints_current_ = false;
    }

    constexpr bool clear_pins(PageCache& cache)
    {
        active_ = false;
        std::array<std::string_view, PageCache::capacity> empty{};
        if (!cache.set_pinned(empty, 0)) return false;
        invalidate_hints();
        last_pins_current_ = false;
        return true;
    }

    constexpr bool reset_session(PageCache& cache)
    {
        last_revision_ = 0;
        return clear_pins(cache);
    }

private:
#if DREAMPAD_EXPERIMENTAL_LOCAL_CACHE
    static constexpr std::size_t route_capacity = 37;
#else
    static constexpr std::size_t route_capacity = 5;
#endif
    struct StoredRoute {
        std::array<char, 9> action{};
        std::array<char, 33> context_revision{};
        std::array<char, 64> key{};
    };

public:
    static constexpr bool valid_action(std::string_view action)
    {
        if (action == "next" || action == "previous" || action == "home" ||
            action == "footer0" || action == "footer1") return true;
#if DREAMPAD_EXPERIMENTAL_LOCAL_CACHE
        std::string_view number;
        uint32_t limit = 0;
        if (action.starts_with("tile")) {
            number = action.substr(4);
            limit = ProfilePageProtocol::page_slots;
        } else if (action.starts_with("page") || action.starts_with("prof")) {
            number = action.substr(4);
            limit = 10000;
        } else {
            return false;
        }
        uint32_t index = 0;
        return !number.empty() && number.size() <= 4 && (number.size() == 1 || number.front() != '0') &&
               health_protocol::decimal(number, index) && index < limit;
#else
        return false;
#endif
    }

private:
    constexpr bool contains_key(std::string_view key) const
    {
        for (std::size_t index = 0; index < received_; ++index) {
            if (key == std::string_view(keys_[index].data(), keys_[index].size())) return true;
        }
        return false;
    }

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
    std::array<char, 64> source_key_{};
    std::array<char, 64> last_source_key_{};
    std::array<std::array<char, 64>, PageCache::capacity> keys_{};
    std::array<StoredRoute, route_capacity> staging_routes_{};
    std::array<StoredRoute, route_capacity> committed_routes_{};
    uint32_t last_revision_ = 0;
    uint32_t revision_ = 0;
    uint32_t expected_ = 0;
    uint32_t received_ = 0;
    uint32_t expected_routes_ = 0;
    uint32_t received_routes_ = 0;
    uint32_t last_ack_count_ = 0;
    std::size_t committed_route_count_ = 0;
    std::size_t last_route_count_ = 0;
    bool last_pins_current_ = false;
    bool last_hints_current_ = false;
    bool active_ = false;
};
}
