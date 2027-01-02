#pragma once

#include "local_snapshot_store.hpp"

#include <algorithm>
#include <array>
#include <cstddef>
#include <cstdint>
#include <cstring>
#include <string_view>

namespace local_snapshot_sync {

enum class Kind { icon, page, manifest, journal };
enum class Status { ready, present, missing, invalid, io_error, no_space, session_error, busy, order_error, stored, published, clear, pending };

// Transport owns timeouts and schedules these serialized operations outside the GUI task.
template <typename Store, typename Hash>
class Session {
public:
    Session(Store& store, uint8_t* buffer, std::size_t capacity)
        : store_(store), buffer_(buffer), capacity_(capacity) {}

    Session(const Session&) = delete;
    Session& operator=(const Session&) = delete;
    Session(Session&&) = delete;
    Session& operator=(Session&&) = delete;

    bool enable_journal(local_pending_journal::Journal& journal, uint8_t* plan, std::size_t capacity)
    {
        if (!plan || capacity < local_pending_manifest::max_bytes) return false;
        std::size_t size = 0;
        bool pending = false;
        const auto result = journal.load_current(plan, capacity, size, pending);
        if (result != revision_slots::Result::ok && result != revision_slots::Result::empty) return false;
        journal_ = &journal;
        plan_ = plan;
        plan_capacity_ = capacity;
        plan_size_ = pending ? size : 0;
        return true;
    }

    bool reset(std::string_view nonce)
    {
        active_ = false;
        if (!token(nonce)) {
            connected_ = false;
            return false;
        }
        std::copy(nonce.begin(), nonce.end(), nonce_.begin());
        connected_ = true;
        return true;
    }

    Status query(std::string_view nonce, Kind kind, const std::array<uint8_t, 32>& key)
    {
        if (!authorized(nonce)) return Status::session_error;
        if (active_) return Status::busy;
        if (kind != Kind::icon && kind != Kind::page) return Status::invalid;
        if (journal_ && !planned(kind, key)) return Status::invalid;
        const auto presence = kind == Kind::icon ? store_.has_icon(key) : store_.has_page(key);
        switch (presence) {
            case local_snapshot_store::Presence::present: return Status::present;
            case local_snapshot_store::Presence::missing: return Status::missing;
            case local_snapshot_store::Presence::invalid: return Status::invalid;
            case local_snapshot_store::Presence::error: return Status::io_error;
        }
        return Status::io_error;
    }

    Status begin(std::string_view nonce, std::string_view transaction, Kind kind,
                 const std::array<uint8_t, 32>& key, std::size_t size)
    {
        if (!authorized(nonce)) return Status::session_error;
        if (active_) return Status::busy;
        if (!token(transaction) || !buffer_ || !size || size > capacity_) return Status::invalid;
        if (kind == Kind::icon && size != ProfilePageProtocol::grid_icon_width * ProfilePageProtocol::grid_icon_height * 2 &&
            size != ProfilePageProtocol::home_icon_width * ProfilePageProtocol::home_icon_height * 2) return Status::invalid;
        if (kind == Kind::page && size > local_page_object::max_descriptor_bytes) return Status::invalid;
        if (kind == Kind::manifest && size > local_page_manifest::max_bytes) return Status::invalid;
        if (kind == Kind::journal && (!journal_ || size > plan_capacity_)) return Status::invalid;
        if (kind != Kind::icon && kind != Kind::page && kind != Kind::manifest && kind != Kind::journal)
            return Status::invalid;
        if (journal_ && kind == Kind::manifest && !plan_size_) return Status::invalid;
        if (journal_ && (kind == Kind::icon || kind == Kind::page) && !planned(kind, key)) return Status::invalid;
        std::copy(transaction.begin(), transaction.end(), transaction_.begin());
        kind_ = kind;
        key_ = key;
        expected_ = size;
        received_ = 0;
        active_ = true;
        return Status::ready;
    }

    Status append(std::string_view nonce, std::string_view transaction, std::size_t offset,
                  const uint8_t* data, std::size_t size)
    {
        if (!authorized(nonce)) return Status::session_error;
        if (!current(transaction)) return Status::invalid;
        if (!size || !data || offset != received_ || size > expected_ - received_) return Status::order_error;
        std::memmove(buffer_ + received_, data, size);
        received_ += size;
        return Status::ready;
    }

    Status abort(std::string_view nonce, std::string_view transaction)
    {
        if (!authorized(nonce)) return Status::session_error;
        if (!current(transaction)) return Status::invalid;
        active_ = false;
        return Status::ready;
    }

    Status pending(std::string_view nonce, std::array<uint8_t, 16>& revision) const
    {
        if (!authorized(nonce)) return Status::session_error;
        if (!journal_) return Status::invalid;
        if (active_) return Status::busy;
        if (!plan_size_) return Status::clear;
        std::copy_n(plan_ + 8, revision.size(), revision.begin());
        return Status::pending;
    }

    Status abandon(std::string_view nonce, const std::array<uint8_t, 16>& revision)
    {
        if (!authorized(nonce)) return Status::session_error;
        if (!journal_ || !plan_size_ || !std::equal(revision.begin(), revision.end(), plan_ + 8))
            return Status::invalid;
        if (active_) return Status::busy;
        uint64_t generation = 0;
        const auto result = journal_->release(revision, generation);
        if (result != revision_slots::Result::ok) return result_status(result);
        plan_size_ = 0;
        return Status::ready;
    }

    Status finish(std::string_view nonce, std::string_view transaction, uint64_t& generation)
    {
        generation = 0;
        if (!authorized(nonce)) return Status::session_error;
        if (!current(transaction)) return Status::invalid;
        if (received_ != expected_) return Status::order_error;
        active_ = false;
        if (kind_ != Kind::page) {
            std::array<uint8_t, 32> actual{};
            if (!Hash::digest(buffer_, expected_, actual)) return Status::io_error;
            if (actual != key_) return Status::invalid;
        }
        if (kind_ == Kind::journal) {
            uint64_t journal_generation = 0;
            const auto result = journal_->begin(buffer_, expected_, journal_generation);
            if (result != revision_slots::Result::ok) return result_status(result);
            std::copy_n(buffer_, expected_, plan_);
            plan_size_ = expected_;
            return Status::stored;
        }
        if (kind_ == Kind::manifest) {
            if (journal_ && (expected_ < 24 || !plan_size_ ||
                             !std::equal(buffer_ + 8, buffer_ + 24, plan_ + 8)))
                return Status::invalid;
            if (journal_) {
                const auto valid = store_.validate_plan(buffer_, expected_, [&](char kind, const auto& key) {
                    return planned(kind == 'I' ? Kind::icon : Kind::page, key);
                });
                if (valid == revision_slots::Validation::error) return Status::io_error;
                if (valid != revision_slots::Validation::valid) return Status::invalid;
            }
            const auto result = store_.publish(buffer_, expected_, generation);
            if (result != revision_slots::Result::ok) return result_status(result);
            if (journal_) {
                std::array<uint8_t, 16> revision{};
                std::copy_n(plan_ + 8, revision.size(), revision.begin());
                uint64_t journal_generation = 0;
                const auto released = journal_->release(revision, journal_generation);
                if (released != revision_slots::Result::ok) return result_status(released);
                plan_size_ = 0;
            }
            return Status::published;
        }
        const auto result = kind_ == Kind::icon
            ? store_.put_icon(key_, buffer_, expected_, transaction)
            : store_.put_page(key_, buffer_, expected_, transaction);
        if (result == revision_slots::IoResult::ok) return Status::stored;
        return result == revision_slots::IoResult::no_space ? Status::no_space : Status::io_error;
    }

private:
    static Status result_status(revision_slots::Result result)
    {
        if (result == revision_slots::Result::no_space) return Status::no_space;
        if (result == revision_slots::Result::invalid || result == revision_slots::Result::stale)
            return Status::invalid;
        return Status::io_error;
    }

    bool planned(Kind kind, const std::array<uint8_t, 32>& key) const
    {
        if (!plan_size_) return false;
        std::array<uint8_t, local_pending_manifest::record_size> target{};
        target[0] = kind == Kind::icon ? 'I' : 'P';
        std::copy(key.begin(), key.end(), target.begin() + 1);
        std::size_t first = 0, last = local_pending_manifest::read32(plan_ + 24);
        while (first < last) {
            const auto middle = first + (last - first) / 2;
            const auto* record = plan_ + local_pending_manifest::header_size +
                                 middle * local_pending_manifest::record_size;
            if (std::lexicographical_compare(record, record + target.size(), target.begin(), target.end()))
                first = middle + 1;
            else
                last = middle;
        }
        if (first == local_pending_manifest::read32(plan_ + 24)) return false;
        return std::equal(target.begin(), target.end(),
                          plan_ + local_pending_manifest::header_size + first * target.size());
    }

    static bool token(std::string_view value)
    {
        if (value.size() != 32) return false;
        for (const char c : value)
            if (!((c >= '0' && c <= '9') || (c >= 'a' && c <= 'f'))) return false;
        return true;
    }
    bool authorized(std::string_view nonce) const
    {
        return connected_ && nonce == std::string_view(nonce_.data(), nonce_.size());
    }
    bool current(std::string_view transaction) const
    {
        return active_ && transaction == std::string_view(transaction_.data(), transaction_.size());
    }

    Store& store_;
    uint8_t* buffer_;
    std::size_t capacity_;
    std::array<char, 32> nonce_{};
    std::array<char, 32> transaction_{};
    std::array<uint8_t, 32> key_{};
    std::size_t expected_ = 0;
    std::size_t received_ = 0;
    local_pending_journal::Journal* journal_ = nullptr;
    uint8_t* plan_ = nullptr;
    std::size_t plan_capacity_ = 0;
    std::size_t plan_size_ = 0;
    Kind kind_ = Kind::icon;
    bool connected_ = false;
    bool active_ = false;
};
}
