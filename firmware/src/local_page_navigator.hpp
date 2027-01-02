#pragma once

#include "local_page_activation.hpp"
#include "local_activation_wire.hpp"
#include "local_snapshot_worker.hpp"
#include "local_snapshot_wire.hpp"
#include "page_cache.hpp"

#include <algorithm>
#include <array>
#include <cstddef>
#include <cstdint>
#include <string_view>

namespace local_page_navigator {

enum class Result { ok, waiting, ready, stale, busy, invalid, io_error, incomplete };

using PrefetchTarget = local_activation_wire::PrefetchTarget;

inline void remote_page_committed(bool& local_view, bool prefetched)
{
    if (!prefetched) local_view = false;
}

inline bool actions_allowed(bool local_view, bool requested, bool acknowledged)
{
    return !requested && (!local_view || acknowledged);
}

// All calls belong to the UI task. A requested page and its icon buffer must
// remain alive and untouched until poll() or discard() releases the response.
class Navigator {
public:
    Navigator(LocalSnapshotWorker& worker, ProfilePageProtocol& page,
              PageCache* cache = nullptr, IconCache* icons = nullptr)
        : worker_(worker), page_(page), cache_(cache), icons_(icons) {}

    Result connect(std::string_view session)
    {
        invalidate();
        if (faulted_) return Result::io_error;
        const auto result = activation_.connect(session);
        if (result != local_page_activation::Result::ok) {
            if (result != local_page_activation::Result::busy) connected_ = false;
            return map(result);
        }
        std::copy(session.begin(), session.end(), session_.begin());
        connected_ = true;
        displayed_sequence_ = 0;
        return Result::ok;
    }

    Result authorize(std::string_view revision, uint64_t generation, std::size_t profile_ordinal,
                     std::string_view profile, std::size_t page_count)
    {
        invalidate();
        if (faulted_) return Result::io_error;
        if (!connected_ || !page_count || page_count > 10000 ||
            !local_snapshot_wire::hex_token(revision, 32))
            return Result::invalid;
        const auto result = activation_.authorize(session_view(), revision, generation, profile, profile_ordinal);
        if (result != local_page_activation::Result::ok) return map(result);
        std::copy(revision.begin(), revision.end(), revision_.begin());
        for (std::size_t i = 0; i < revision_bytes_.size(); ++i)
            revision_bytes_[i] = static_cast<uint8_t>(
                (local_snapshot_wire::hex_digit(revision[2 * i]) << 4) |
                 local_snapshot_wire::hex_digit(revision[2 * i + 1]));
        profile_.assign(profile);
        generation_ = generation;
        profile_ordinal_ = profile_ordinal;
        page_count_ = page_count;
        authorized_ = true;
        return Result::ok;
    }

    bool disconnect()
    {
        invalidate();
        connected_ = false;
        activation_.disconnect();
        return !faulted_;
    }

    bool pause()
    {
        invalidate();
        return !faulted_;
    }

    Result pause_session(std::string_view session)
    {
        if (!connected_ || session != session_view()) return Result::stale;
        if (!pause()) return Result::io_error;
        return pending() ? Result::busy : Result::ok;
    }

    bool armed() const { return connected_ && authorized_ && !faulted_; }
    bool busy() const { return outstanding_ || ready_ || prefetch_outstanding_; }
    bool prefetching() const { return prefetch_outstanding_; }

    std::size_t complete_cached_pages() const
    {
        if (!cache_ || !icons_) return 0;
        std::size_t complete = 0;
        for (const auto& identity : cached_identities_) {
            if (!identity.used) continue;
            const auto* cached = cache_->find_local(std::string_view(identity.key.data(), identity.key.size()));
            if (!cached) continue;
            bool available = true;
            for (std::size_t slot = 0; slot < ProfilePageProtocol::page_slots && available; ++slot)
                if (cached->has_icon(slot))
                    available = cached->has_digest(slot) && cached->icon_verified(slot) &&
                        icons_->contains(cached->digest(slot), cached->expected_crc(slot));
            complete += available ? 1 : 0;
        }
        return complete;
    }

    Result request(std::size_t index)
    {
        if (faulted_) return Result::io_error;
        if (!authorized_ || !connected_) return Result::stale;
        if (index >= page_count_) return Result::invalid;
        prefetch_count_ = 0;
        prefetch_next_ = 0;
        if (cache_) cache_->clear_local_pins();
        if (icons_) icons_->clear_pins();
        if (prefetch_outstanding_) {
            prefetch_cancelled_ = true;
            return Result::busy;
        }
        if (outstanding_ || ready_) return Result::busy;
        const auto cached = request_cached(index);
        if (cached != Result::stale) return cached;
        LocalSnapshotWorker::PageRequest request{};
        request.session = session_;
        request.revision = revision_bytes_;
        request.generation = generation_;
        request.profile_ordinal = profile_ordinal_;
        request.page_index = index;
        request.page = &page_;
        if (!worker_.request_page(request)) return Result::busy;
        outstanding_ = true;
        expected_ = request;
        expected_epoch_ = epoch_;
        return Result::ok;
    }

    Result poll()
    {
        if (faulted_) return Result::io_error;
        if (ready_) return Result::ready;
        if (!outstanding_) return Result::stale;
        LocalSnapshotWorker::PageResponse response{};
        if (!worker_.receive_page(response)) return Result::waiting;
        outstanding_ = false;
        const auto& request = response.request;
        if (!authorized_ || !connected_ || expected_epoch_ != epoch_ || request.session != session_ ||
            request.revision != revision_bytes_ || request.generation != generation_ ||
            request.profile_ordinal != profile_ordinal_ || request.page_index != expected_.page_index ||
            request.page != &page_ || expected_.session != request.session ||
            expected_.revision != request.revision || expected_.generation != request.generation) {
            return release() ? Result::stale : Result::io_error;
        }
        if (response.result != revision_slots::Result::ok) {
            release();
            return Result::io_error;
        }
        if (!response.profile_id_size || response.profile_id_size > local_page_activation::max_id_bytes ||
            !response.page_id_size || response.page_id_size > local_page_activation::max_id_bytes)
            return release() ? Result::stale : Result::io_error;
        const std::string_view profile(response.profile_id.data(), response.profile_id_size);
        const std::string_view page(response.page_id.data(), response.page_id_size);
        if (profile != profile_.view() || page.empty() || response.page_count != page_count_ ||
            page_.page_index() != request.page_index || page_.page_count() != page_count_) {
            return release() ? Result::stale : Result::io_error;
        }
        const auto result = activation_.next_transfer(session_view(), revision_view(), generation_,
                                                       profile, page, request.page_index, transfer_);
        if (result != local_page_activation::Result::ok) {
            return release() ? map(result) : Result::io_error;
        }
        pending_page_.assign(page);
        pending_index_ = request.page_index;
        remember_cached(profile, request.profile_ordinal, page, request.page_index);
        ready_worker_owned_ = true;
        ready_ = true;
        return Result::ready;
    }

    Result prefetch(std::size_t profile_ordinal, std::size_t index)
    {
        if (faulted_) return Result::io_error;
        if (!authorized_ || !connected_) return Result::stale;
        if (!cache_ || !icons_ || profile_ordinal >= 4096 || index >= 10000) return Result::invalid;
        if (outstanding_ || ready_ || prefetch_outstanding_) return Result::busy;
        LocalSnapshotWorker::PageRequest request{};
        request.session = session_;
        request.revision = revision_bytes_;
        request.generation = generation_;
        request.profile_ordinal = profile_ordinal;
        request.page_index = index;
        request.page = &page_;
        if (!worker_.request_page(request)) return Result::busy;
        prefetch_expected_ = request;
        prefetch_epoch_ = epoch_;
        prefetch_cancelled_ = false;
        prefetch_outstanding_ = true;
        return Result::ok;
    }

    Result poll_prefetch()
    {
        if (!prefetch_outstanding_) return Result::stale;
        LocalSnapshotWorker::PageResponse response{};
        if (!worker_.receive_page(response)) return Result::waiting;
        prefetch_outstanding_ = false;
        const auto& request = response.request;
        Result result = Result::stale;
        if (!prefetch_cancelled_ && authorized_ && connected_ && prefetch_epoch_ == epoch_ &&
            request.session == session_ && request.session == prefetch_expected_.session &&
            request.revision == revision_bytes_ && request.revision == prefetch_expected_.revision &&
            request.generation == generation_ && request.generation == prefetch_expected_.generation &&
            request.profile_ordinal == prefetch_expected_.profile_ordinal &&
            request.page_index == prefetch_expected_.page_index && request.page == &page_) {
            if (response.result != revision_slots::Result::ok) {
                result = Result::io_error;
            } else if (response.profile_id_size && response.profile_id_size <= local_page_activation::max_id_bytes &&
                       response.page_id_size && response.page_id_size <= local_page_activation::max_id_bytes &&
                       response.page_count && response.page_count <= 10000 &&
                       page_.page_index() == request.page_index && page_.page_count() == response.page_count) {
                const std::string_view profile(response.profile_id.data(), response.profile_id_size);
                const std::string_view page(response.page_id.data(), response.page_id_size);
                result = remember_cached(profile, request.profile_ordinal, page, request.page_index)
                    && pin_page_icons(page_) ? Result::ok : Result::incomplete;
            }
        }
        return release() ? result : Result::io_error;
    }

    Result set_prefetch_plan(std::string_view session, std::string_view revision, uint64_t generation,
                             const std::array<PrefetchTarget, PageCache::capacity>& targets, std::size_t count)
    {
        if (faulted_) return Result::io_error;
        if (!authorized_ || !connected_ || session != session_view() || revision != revision_view() ||
            generation != generation_) return Result::stale;
        if (!cache_ || !icons_ || count > targets.size()) return Result::invalid;
        if (outstanding_ || ready_) return Result::busy;
        std::array<std::array<char, 64>, PageCache::capacity> keys{};
        std::array<std::string_view, PageCache::capacity> views{};
        for (std::size_t i = 0; i < count; ++i) {
            if (targets[i].profile_ordinal >= 4096 || targets[i].page_index >= 10000) return Result::invalid;
            keys[i] = cache_key(targets[i].profile_ordinal, targets[i].page_index);
            views[i] = std::string_view(keys[i].data(), keys[i].size());
        }
        if (!cache_->set_pinned_local(views, count)) return Result::invalid;
        if (prefetch_outstanding_) prefetch_cancelled_ = true;
        icons_->clear_pins();
        prefetch_targets_ = targets;
        prefetch_count_ = count;
        prefetch_next_ = 0;
        return Result::ok;
    }

    Result advance_prefetch()
    {
        if (prefetch_outstanding_) {
            const auto result = poll_prefetch();
            if (result != Result::ok) return result;
        }
        if (!authorized_ || !connected_) return Result::stale;
        if (outstanding_ || ready_) return Result::busy;
        while (prefetch_next_ < prefetch_count_) {
            const auto target = prefetch_targets_[prefetch_next_];
            if (cached_complete(target.profile_ordinal, target.page_index)) {
                ++prefetch_next_;
                continue;
            }
            const auto result = prefetch(target.profile_ordinal, target.page_index);
            if (result == Result::ok) ++prefetch_next_;
            return result;
        }
        return Result::ok;
    }

    const ProfilePageProtocol& page() const { return page_; }
    std::string_view transfer() const { return ready_ ? std::string_view(transfer_.data(), transfer_.size()) : ""; }

    // Call immediately after rendering the prepared page, without processing
    // other events in between. Until commit succeeds all actions stay blocked.
    Result commit()
    {
        if (!ready_ || !authorized_) return Result::stale;
        const auto result = activation_.presented(session_view(), revision_view(), generation_,
                                                   profile_.view(), pending_page_.view(), pending_index_);
        ready_ = false;
        if (!release_ready()) {
            invalidate();
            return Result::io_error;
        }
        if (result != local_page_activation::Result::ok) {
            invalidate();
            return map(result);
        }
        ++displayed_sequence_;
        return Result::ok;
    }

    bool discard()
    {
        if (ready_) {
            ready_ = false;
            return release_ready();
        }
        return true;
    }

    const local_page_activation::Event* pending() const { return activation_.pending(); }
    local_page_activation::Result acknowledge(std::string_view session, uint64_t sequence)
    {
        return activation_.acknowledge(session, sequence);
    }
    local_page_activation::Result acknowledge_frame(std::string_view line, std::string_view transport_nonce)
    {
        return local_activation_wire::acknowledge(activation_, line, transport_nonce);
    }
    bool actions_allowed() const
    {
        return !faulted_ && authorized_ && !outstanding_ && !ready_ &&
            activation_.actions_allowed(session_view(), revision_view(), generation_,
                                        profile_.view(), displayed_sequence_);
    }

private:
    struct CachedIdentity {
        std::array<char, 64> key{};
        local_page_activation::Identifier profile{};
        local_page_activation::Identifier page{};
        bool used = false;
    };

    std::array<char, 64> cache_key(std::size_t profile_ordinal, std::size_t index) const
    {
        std::array<char, 64> key{};
        std::copy(revision_.begin(), revision_.end(), key.begin());
        constexpr char hex[] = "0123456789abcdef";
        const auto write_hex = [&](std::size_t offset, std::size_t length, uint64_t value) {
            for (std::size_t i = 0; i < length; ++i) {
                key[offset + length - 1 - i] = hex[value & 15];
                value >>= 4;
            }
        };
        write_hex(32, 16, generation_);
        write_hex(48, 8, profile_ordinal);
        write_hex(56, 8, index);
        return key;
    }

    Result request_cached(std::size_t index)
    {
        if (!cache_ || !icons_ || profile_ordinal_ > UINT32_MAX || index > UINT32_MAX)
            return Result::stale;
        const auto key = cache_key(profile_ordinal_, index);
        const auto key_view = std::string_view(key.data(), key.size());
        for (auto& identity : cached_identities_) {
            if (!identity.used || identity.key != key || identity.profile.view() != profile_.view()) continue;
            const auto* cached = cache_->find_local(key_view);
            if (!cached) {
                identity.used = false;
                return Result::stale;
            }
            if (cached->icon_buffer() != page_.icon_buffer() ||
                cached->icon_buffer_capacity() != page_.icon_buffer_capacity() ||
                cached->page_index() != index || cached->page_count() != page_count_)
                return Result::stale;
            std::array<const uint8_t*, ProfilePageProtocol::page_slots> images{};
            for (std::size_t slot = 0; slot < images.size(); ++slot) {
                if (cached->has_icon(slot)) {
                    if (!cached->has_digest(slot) || !cached->icon_verified(slot)) return Result::stale;
                    images[slot] = icons_->find(cached->digest(slot), cached->expected_crc(slot));
                    if (!images[slot]) return Result::stale;
                }
            }
            const auto result = activation_.next_transfer(session_view(), revision_view(), generation_,
                                                           profile_.view(), identity.page.view(), index, transfer_);
            if (result != local_page_activation::Result::ok) return map(result);
            page_ = *cached;
            for (std::size_t slot = 0; slot < images.size(); ++slot)
                if (images[slot]) page_.use_cached_icon(slot, images[slot]);
            pending_page_.assign(identity.page.view());
            pending_index_ = index;
            ready_worker_owned_ = false;
            ready_ = true;
            return Result::ok;
        }
        return Result::stale;
    }

    bool cached_complete(std::size_t profile_ordinal, std::size_t index)
    {
        const auto key = cache_key(profile_ordinal, index);
        for (const auto& identity : cached_identities_) {
            if (!identity.used || identity.key != key) continue;
            const auto* cached = cache_->find_local(std::string_view(key.data(), key.size()));
            if (!cached || cached->icon_buffer() != page_.icon_buffer() ||
                cached->icon_buffer_capacity() != page_.icon_buffer_capacity()) return false;
            for (std::size_t slot = 0; slot < ProfilePageProtocol::page_slots; ++slot) {
                if (cached->has_icon(slot) &&
                    (!cached->has_digest(slot) || !cached->icon_verified(slot) ||
                     !icons_->find(cached->digest(slot), cached->expected_crc(slot)))) return false;
            }
            return pin_page_icons(*cached);
        }
        return false;
    }

    bool pin_page_icons(const ProfilePageProtocol& page)
    {
        for (std::size_t slot = 0; slot < ProfilePageProtocol::page_slots; ++slot)
            if (page.has_icon(slot) && !icons_->pin(page.digest(slot), page.expected_crc(slot))) return false;
        return true;
    }

    bool remember_cached(std::string_view profile_id, std::size_t profile_ordinal,
                         std::string_view page_id, std::size_t index)
    {
        if (!cache_ || !icons_ || profile_ordinal > UINT32_MAX || index > UINT32_MAX) return false;
        const auto key = cache_key(profile_ordinal, index);
        if (!cache_->remember_local(std::string_view(key.data(), key.size()), page_)) return false;
        for (std::size_t slot = 0; slot < ProfilePageProtocol::page_slots; ++slot) {
            if (page_.has_icon(slot))
                icons_->put(page_.digest(slot), page_.expected_crc(slot), page_.icon(slot));
        }
        for (std::size_t slot = 0; slot < ProfilePageProtocol::page_slots; ++slot) {
            if (page_.has_icon(slot) && !icons_->find(page_.digest(slot), page_.expected_crc(slot))) return false;
        }
        auto* identity = &cached_identities_[next_identity_];
        for (auto& saved : cached_identities_) {
            if (saved.used && saved.key == key) {
                identity = &saved;
                break;
            }
        }
        identity->key = key;
        identity->profile.assign(profile_id);
        identity->page.assign(page_id);
        identity->used = true;
        if (identity == &cached_identities_[next_identity_])
            next_identity_ = (next_identity_ + 1) % cached_identities_.size();
        return true;
    }

    static Result map(local_page_activation::Result value)
    {
        using local_page_activation::Result;
        switch (value) {
            case Result::ok: return local_page_navigator::Result::ok;
            case Result::stale: return local_page_navigator::Result::stale;
            case Result::busy: return local_page_navigator::Result::busy;
            default: return local_page_navigator::Result::invalid;
        }
    }
    std::string_view session_view() const { return {session_.data(), session_.size()}; }
    std::string_view revision_view() const { return {revision_.data(), revision_.size()}; }
    void invalidate()
    {
        authorized_ = false;
        ++epoch_;
        if (prefetch_outstanding_) prefetch_cancelled_ = true;
        prefetch_count_ = 0;
        prefetch_next_ = 0;
        if (cache_) cache_->clear_local_pins();
        if (icons_) icons_->clear_pins();
        if (ready_ && !discard()) faulted_ = true;
    }
    bool release()
    {
        if (worker_.release_page()) return true;
        faulted_ = true;
        return false;
    }
    bool release_ready()
    {
        if (!ready_worker_owned_) return true;
        ready_worker_owned_ = false;
        return release();
    }

    LocalSnapshotWorker& worker_;
    ProfilePageProtocol& page_;
    PageCache* cache_;
    IconCache* icons_;
    std::array<CachedIdentity, PageCache::capacity> cached_identities_{};
    std::array<PrefetchTarget, PageCache::capacity> prefetch_targets_{};
    local_page_activation::Coordinator activation_{};
    local_page_activation::Identifier profile_{};
    local_page_activation::Identifier pending_page_{};
    LocalSnapshotWorker::PageRequest expected_{};
    LocalSnapshotWorker::PageRequest prefetch_expected_{};
    std::array<char, 32> session_{};
    std::array<char, 32> revision_{};
    std::array<uint8_t, 16> revision_bytes_{};
    std::array<char, 32> transfer_{};
    uint64_t generation_ = 0;
    uint64_t displayed_sequence_ = 0;
    uint64_t epoch_ = 0;
    uint64_t expected_epoch_ = 0;
    uint64_t prefetch_epoch_ = 0;
    std::size_t profile_ordinal_ = 0;
    std::size_t page_count_ = 0;
    std::size_t pending_index_ = 0;
    std::size_t next_identity_ = 0;
    std::size_t prefetch_count_ = 0;
    std::size_t prefetch_next_ = 0;
    bool connected_ = false;
    bool authorized_ = false;
    bool outstanding_ = false;
    bool prefetch_outstanding_ = false;
    bool prefetch_cancelled_ = false;
    bool ready_ = false;
    bool ready_worker_owned_ = false;
    bool faulted_ = false;
};
}
