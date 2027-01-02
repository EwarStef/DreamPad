#pragma once

#include "bounce_frame_source.hpp"
#include "page_cache.hpp"

#include <algorithm>
#include <array>
#include <cstddef>
#include <cstdint>
#include <functional>
#include <span>
#include <string_view>

// Serialize state access with the bounce-source lock. Pixel writes may occur
// outside the lock only while the caller owns a reserved preparation.
class PageFrameCache {
public:
    static constexpr std::size_t capacity = 4;
    static constexpr std::size_t none = capacity;

    static constexpr bool swap_lvgl(uint8_t*& front, uint8_t*& back, uint8_t* rendered)
    {
        if (!front || !back || front == back || rendered != back) return false;
        std::swap(front, back);
        return true;
    }

    constexpr PageFrameCache(std::array<std::span<uint8_t>, capacity> storage, std::size_t frame_bytes)
        : storage_(storage), frame_bytes_(frame_bytes) {}

    constexpr bool available() const
    {
        if (!frame_bytes_) return false;
        const auto before = std::less_equal<const uint8_t*>{};
        for (std::size_t i = 0; i < capacity; ++i) {
            if (!storage_[i].data() || storage_[i].size() < frame_bytes_) return false;
            for (std::size_t j = 0; j < i; ++j) {
                if (!before(storage_[i].data() + frame_bytes_, storage_[j].data()) &&
                    !before(storage_[j].data() + frame_bytes_, storage_[i].data())) return false;
            }
        }
        return true;
    }

    constexpr std::size_t find(std::string_view key)
    {
        if (!available() || !PageCache::valid_key(key)) return none;
        for (std::size_t index = 0; index < capacity; ++index) {
            auto& entry = entries_[index];
            if (entry.state == State::ready && std::string_view(entry.key.data(), entry.key.size()) == key) {
                entry.age = ++age_;
                return index;
            }
        }
        return none;
    }

    // Call before assigning buffers to LVGL; back must not be read by the LCD.
    constexpr bool bind_lvgl(const uint8_t* front, const uint8_t* back,
                             const BounceFrameSource::Sources& sources)
    {
        if (!available() || !front || !back || front == back || sources.tracking_failed ||
            back == sources.active || back == sources.requested ||
            std::find(sources.reading.begin(), sources.reading.end(), back) != sources.reading.end())
            return false;
        std::size_t front_slot = none, back_slot = none;
        for (std::size_t index = 0; index < capacity; ++index) {
            if (storage_[index].data() == front) front_slot = index;
            if (storage_[index].data() == back) back_slot = index;
        }
        if (front_slot == none || back_slot == none) return false;
        for (const auto slot : {front_slot, back_slot}) {
            if (entries_[slot].state == State::preparing || entries_[slot].state == State::invalidated)
                return false;
        }
        entries_[front_slot] = {};
        entries_[back_slot] = {};
        lvgl_buffers_ = {front, back};
        lvgl_bound_ = true;
        return true;
    }

    // Reserve while holding the bounce-source lock used to obtain this snapshot.
    constexpr std::size_t begin(std::string_view key, const BounceFrameSource::Sources& sources)
    {
        if (!available() || !lvgl_bound_ || !PageCache::valid_key(key) || sources.tracking_failed) return none;
        std::size_t candidate = none;
        for (std::size_t index = 0; index < capacity; ++index) {
            auto& entry = entries_[index];
            if (entry.state == State::preparing || entry.state == State::invalidated ||
                (entry.state == State::ready && std::string_view(entry.key.data(), entry.key.size()) == key))
                return none;
            const auto* pixels = storage_[index].data();
            if (pixels == sources.active || pixels == sources.requested ||
                std::find(sources.reading.begin(), sources.reading.end(), pixels) != sources.reading.end() ||
                std::find(lvgl_buffers_.begin(), lvgl_buffers_.end(), pixels) != lvgl_buffers_.end())
                continue;
            if (candidate == none || entry.state == State::empty ||
                (entries_[candidate].state != State::empty && entry.age < entries_[candidate].age))
                candidate = index;
        }
        if (candidate == none) return none;
        auto& entry = entries_[candidate];
        std::copy(key.begin(), key.end(), entry.key.begin());
        entry.state = State::preparing;
        return candidate;
    }

    constexpr uint8_t* writing(std::size_t index)
    {
        return available() && index < capacity && entries_[index].state == State::preparing
            ? storage_[index].data() : nullptr;
    }

    constexpr bool finish(std::size_t index, const uint8_t* rendered)
    {
        if (!rendered || rendered != writing(index)) return false;
        entries_[index].state = State::ready;
        entries_[index].age = ++age_;
        return true;
    }

    constexpr bool abort(std::size_t index)
    {
        if (index >= capacity ||
            (entries_[index].state != State::preparing && entries_[index].state != State::invalidated)) return false;
        entries_[index] = {};
        return true;
    }

    constexpr const uint8_t* pixels(std::size_t index) const
    {
        return available() && index < capacity && entries_[index].state == State::ready
            ? storage_[index].data() : nullptr;
    }

    // Call while holding the same lock used for source requests and reservations.
    constexpr bool can_present(const uint8_t* pixels) const
    {
        if (!available() || !lvgl_bound_ || !pixels) return false;
        if (std::find(lvgl_buffers_.begin(), lvgl_buffers_.end(), pixels) != lvgl_buffers_.end()) return true;
        for (std::size_t index = 0; index < capacity; ++index) {
            if (storage_[index].data() == pixels) return entries_[index].state == State::ready;
        }
        return false;
    }

    constexpr void invalidate(std::string_view key)
    {
        for (auto& entry : entries_) {
            if (entry.state != State::empty && std::string_view(entry.key.data(), entry.key.size()) == key) {
                invalidate_entry(entry);
            }
        }
    }

    // Cancel a not-yet-active cache source while holding the bounce-source lock.
    constexpr bool invalidate_all(BounceFrameSource& source)
    {
        const auto sources = source.sources();
        bool cancelled = false;
        if (sources.active && sources.requested != sources.active &&
            std::find(lvgl_buffers_.begin(), lvgl_buffers_.end(), sources.requested) == lvgl_buffers_.end()) {
            for (std::size_t index = 0; index < capacity; ++index) {
                if (entries_[index].state == State::ready && storage_[index].data() == sources.requested) {
                    source.request(sources.active);
                    cancelled = true;
                    break;
                }
            }
        }
        for (auto& entry : entries_) invalidate_entry(entry);
        return cancelled;
    }

private:
    enum class State { empty, preparing, invalidated, ready };
    struct Entry {
        std::array<char, 64> key{};
        uint64_t age = 0;
        State state = State::empty;
    };

    static constexpr void invalidate_entry(Entry& entry)
    {
        if (entry.state == State::preparing) entry.state = State::invalidated;
        else if (entry.state == State::ready) entry = {};
    }

    std::array<std::span<uint8_t>, capacity> storage_{};
    std::size_t frame_bytes_ = 0;
    std::array<Entry, capacity> entries_{};
    std::array<const uint8_t*, 2> lvgl_buffers_{};
    bool lvgl_bound_ = false;
    uint64_t age_ = 0;
};
