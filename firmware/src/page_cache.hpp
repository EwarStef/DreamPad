#pragma once

#include "profile_page_protocol.hpp"

#include <array>
#include <cstddef>
#include <string_view>

class PageCache {
public:
    static constexpr std::size_t capacity = 12;

    struct Request {
        std::string_view transfer;
        std::string_view key;
    };

    static constexpr bool valid_key(std::string_view value)
    {
        if (value.size() != 64) return false;
        for (char ch : value) {
            if (!((ch >= '0' && ch <= '9') || (ch >= 'a' && ch <= 'f'))) return false;
        }
        return true;
    }

    static constexpr bool valid_token(std::string_view value)
    {
        if (value.size() != 32) return false;
        for (char ch : value) {
            if (!((ch >= '0' && ch <= '9') || (ch >= 'a' && ch <= 'f'))) return false;
        }
        return true;
    }

    static constexpr bool parse_request(std::string_view line, std::string_view nonce, Request& result,
                                        bool prefetch = false)
    {
        const std::string_view prefix = prefetch ? "DREAMPAD/1 PAGE_PREFETCH " : "DREAMPAD/1 PAGE_LOAD ";
        if (!line.starts_with(prefix) || !valid_token(nonce)) return false;
        line.remove_prefix(prefix.size());
        if (!line.starts_with(nonce) || line.size() != nonce.size() + 1 + 32 + 1 + 64 ||
            line[nonce.size()] != ' ' || line[nonce.size() + 33] != ' ') return false;
        const auto transfer = line.substr(nonce.size() + 1, 32);
        const auto key = line.substr(nonce.size() + 34);
        if (!valid_token(transfer) || !valid_key(key)) return false;
        result = {transfer, key};
        return true;
    }

    bool set_pinned(const std::array<std::string_view, capacity>& keys, std::size_t count)
    {
        return set_pinned_in_namespace(keys, count, false);
    }

    bool set_pinned_local(const std::array<std::string_view, capacity>& keys, std::size_t count)
    {
        return set_pinned_in_namespace(keys, count, true);
    }

    void clear_local_pins()
    {
        if (pinned_local_) pinned_count_ = 0;
    }

    bool remember(std::string_view key, const ProfilePageProtocol& page)
    {
        return remember_in_namespace(key, page, false);
    }

    bool remember_local(std::string_view key, const ProfilePageProtocol& page)
    {
        return remember_in_namespace(key, page, true);
    }

    const ProfilePageProtocol* find(std::string_view key) const
    {
        return find_in_namespace(key, false);
    }

    const ProfilePageProtocol* find_local(std::string_view key) const
    {
        return find_in_namespace(key, true);
    }

    std::size_t local_count() const
    {
        std::size_t result = 0;
        for (const auto& entry : entries_) result += entry.used && entry.local ? 1 : 0;
        return result;
    }

private:
    bool set_pinned_in_namespace(const std::array<std::string_view, capacity>& keys, std::size_t count, bool local)
    {
        if (count > capacity) return false;
        for (std::size_t i = 0; i < count; ++i) {
            if (!valid_key(keys[i])) return false;
            for (std::size_t j = 0; j < i; ++j) {
                if (keys[i] == keys[j]) return false;
            }
        }
        for (std::size_t i = 0; i < count; ++i) {
            std::copy(keys[i].begin(), keys[i].end(), pinned_[i].begin());
        }
        pinned_count_ = count;
        pinned_local_ = local;
        return true;
    }

    bool remember_in_namespace(std::string_view key, const ProfilePageProtocol& page, bool local)
    {
        if (!valid_key(key) || page.active() || !page.renderable()) return false;
        for (std::size_t i = 0; i < ProfilePageProtocol::page_slots; ++i) {
            if (page.has_icon(i) && (!page.has_digest(i) || !page.icon_verified(i))) return false;
        }
        std::size_t slot = capacity;
        for (std::size_t i = 0; i < capacity; ++i) {
            if (entries_[i].used && entries_[i].local == local &&
                std::string_view(entries_[i].key.data(), 64) == key) {
                slot = i;
                break;
            }
        }
        if (slot == capacity) {
            for (std::size_t i = 0; i < capacity; ++i) {
                const auto candidate = (next_ + i) % capacity;
                if (!entries_[candidate].used) {
                    slot = candidate;
                    break;
                }
            }
            if (slot == capacity) {
                for (std::size_t i = 0; i < capacity; ++i) {
                    const auto candidate = (next_ + i) % capacity;
                    const auto& entry = entries_[candidate];
                    if (!is_pinned(std::string_view(entry.key.data(), entry.key.size()), entry.local)) {
                        slot = candidate;
                        break;
                    }
                }
            }
            if (slot == capacity) return false;
        }
        auto& entry = entries_[slot];
        for (std::size_t i = 0; i < key.size(); ++i) entry.key[i] = key[i];
        entry.page = page;
        entry.local = local;
        entry.used = true;
        next_ = (slot + 1) % capacity;
        return true;
    }

    const ProfilePageProtocol* find_in_namespace(std::string_view key, bool local) const
    {
        if (!valid_key(key)) return nullptr;
        for (const auto& entry : entries_) {
            if (entry.used && entry.local == local && std::string_view(entry.key.data(), 64) == key)
                return &entry.page;
        }
        return nullptr;
    }

    bool is_pinned(std::string_view key, bool local) const
    {
        if (local != pinned_local_) return false;
        for (std::size_t i = 0; i < pinned_count_; ++i) {
            if (std::string_view(pinned_[i].data(), pinned_[i].size()) == key) return true;
        }
        return false;
    }

    struct Entry {
        std::array<char, 64> key{};
        ProfilePageProtocol page{};
        bool used = false;
        bool local = false;
    };
    std::array<Entry, capacity> entries_{};
    std::array<std::array<char, 64>, capacity> pinned_{};
    std::size_t pinned_count_ = 0;
    std::size_t next_ = 0;
    bool pinned_local_ = false;
};
