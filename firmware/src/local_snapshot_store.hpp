#pragma once

#include "local_page_files.hpp"
#include "local_page_manifest.hpp"
#include "local_page_object.hpp"
#include "local_page_reachability.hpp"
#include "local_pending_journal.hpp"
#include "revision_file_storage.hpp"

#include <algorithm>
#include <array>
#include <cstddef>
#include <cstdint>
#include <string_view>

namespace local_snapshot_store {

enum class Presence { present, missing, invalid, error };

struct IndexedPage {
    std::string_view profile_id;
    std::string_view page_id;
    std::size_t page_count = 0;
    std::array<uint8_t, 32> key{};
};

// The store and its buffers are externally allocated and all access is serialized.
template <typename Hash>
class Store {
public:
    Store(const char* directory, uint8_t* scratch, std::size_t scratch_size,
          uint8_t* icons, std::size_t icons_size)
        : scratch_(scratch),
          scratch_size_(scratch_size),
          icons_(icons),
          icons_size_(icons_size),
          files_(directory),
          incoming_(files_, scratch, scratch_size, icons, icons_size),
          loader_(files_, scratch, scratch_size),
          validator_(loader_),
          storage_(directory),
          slots_(storage_, validator_)
    {
        loader_.set_icon_buffer(icons, icons_size);
    }

    Store(const Store&) = delete;
    Store& operator=(const Store&) = delete;
    Store(Store&&) = delete;
    Store& operator=(Store&&) = delete;

    Presence has_icon(const std::array<uint8_t, 32>& key)
    {
        if (!scratch_ || scratch_size_ < ProfilePageProtocol::icon_bytes) return Presence::error;
        std::size_t size = 0;
        const auto result = files_.read_icon(key, scratch_, scratch_size_, size);
        if (result == revision_slots::IoResult::missing) return Presence::missing;
        if (result == revision_slots::IoResult::too_large) return Presence::invalid;
        if (result != revision_slots::IoResult::ok) return Presence::error;
        if (size != ProfilePageProtocol::grid_icon_width * ProfilePageProtocol::grid_icon_height * 2 &&
            size != ProfilePageProtocol::home_icon_width * ProfilePageProtocol::home_icon_height * 2)
            return Presence::invalid;
        std::array<uint8_t, 32> actual{};
        if (!Hash::digest(scratch_, size, actual)) return Presence::error;
        return actual == key ? Presence::present : Presence::invalid;
    }

    Presence has_page(const std::array<uint8_t, 32>& key)
    {
        std::size_t size = 0;
        const auto result = files_.read_page(key, descriptor_.data(), descriptor_.size(), size);
        if (result == revision_slots::IoResult::missing) return Presence::missing;
        if (result == revision_slots::IoResult::too_large) return Presence::invalid;
        if (result != revision_slots::IoResult::ok) return Presence::error;
        const auto validation = incoming_.validate(key, descriptor_.data(), size);
        return validation == revision_slots::Validation::valid ? Presence::present
            : validation == revision_slots::Validation::invalid ? Presence::invalid : Presence::error;
    }

    revision_slots::IoResult put_icon(const std::array<uint8_t, 32>& key, const uint8_t* data,
                                      std::size_t size, std::string_view transaction)
    {
        return files_.put_icon(key, data, size, transaction);
    }

    revision_slots::IoResult put_page(const std::array<uint8_t, 32>& key, const uint8_t* data,
                                      std::size_t size, std::string_view transaction)
    {
        return files_.put_page(key, data, size, transaction, incoming_);
    }

    revision_slots::IoResult discard_stage(char kind, const std::array<uint8_t, 32>& key,
                                            std::string_view transaction)
    {
        return files_.discard_stage(kind, key, transaction);
    }

    revision_slots::IoResult cleanup_stages(std::size_t limit, std::size_t& removed)
    {
        return files_.cleanup_stages(limit, removed);
    }

    revision_slots::Result publish(const uint8_t* manifest, std::size_t size, uint64_t& generation)
    {
        invalidate_cached();
        return slots_.publish(manifest, size, generation);
    }

    revision_slots::Result load_manifest(uint8_t* output, std::size_t capacity,
                                         std::size_t& size, uint64_t& generation)
    {
        if (cached_internal_ || overlaps(output, capacity, cached_manifest_, cached_manifest_size_))
            invalidate_cached();
        return slots_.load(output, capacity, size, generation);
    }

    // Keep this buffer alive and unchanged until the next open or publish.
    revision_slots::Result open_snapshot(uint8_t* buffer, std::size_t capacity, uint64_t& generation,
                                         const ProfilePageProtocol* page = nullptr)
    {
        invalidate_cached();
        generation = 0;
        if (overlaps(buffer, capacity, scratch_, scratch_size_) ||
            overlaps(buffer, capacity, icons_, icons_size_) ||
            (page && overlaps(buffer, capacity, page->icon_buffer(), page->icon_buffer_capacity())))
            return revision_slots::Result::invalid;
        std::size_t size = 0;
        const auto result = slots_.load(buffer, capacity, size, generation);
        if (result == revision_slots::Result::ok) {
            cached_manifest_ = buffer;
            cached_generation_ = generation;
            cached_manifest_size_ = size;
        }
        return result;
    }

    revision_slots::Result open_snapshot_borrowed(uint64_t& generation,
                                                  const ProfilePageProtocol* page = nullptr)
    {
        invalidate_cached();
        generation = 0;
        return slots_.visit_current([&](const uint8_t* data, std::size_t size, uint64_t selected) {
            if (page && overlaps(data, size, page->icon_buffer(), page->icon_buffer_capacity()))
                return revision_slots::Result::invalid;
            cached_manifest_ = data;
            cached_manifest_size_ = size;
            cached_generation_ = selected;
            cached_internal_ = true;
            generation = selected;
            return revision_slots::Result::ok;
        });
    }

    revision_slots::Result load_cached_page(std::string_view profile_id, std::string_view page_id,
                                            uint64_t expected_generation,
                                            const std::array<uint8_t, 16>& expected_revision,
                                            ProfilePageProtocol& page)
    {
        page.abort();
        if (!cached_identity(expected_generation, expected_revision))
            return revision_slots::Result::stale;
        if (overlaps(cached_manifest_, cached_manifest_size_, page.icon_buffer(), page.icon_buffer_capacity()))
            return revision_slots::Result::invalid;
        return load_validated_page(profile_id, page_id, cached_manifest_, page);
    }

    // Borrowed identifiers also expire when a slot operation invalidates the open manifest.
    revision_slots::Result load_cached_index(std::size_t profile_ordinal, std::size_t page_index,
                                              uint64_t expected_generation,
                                              const std::array<uint8_t, 16>& expected_revision,
                                              ProfilePageProtocol& page,
                                              IndexedPage& identity)
    {
        using revision_slots::Result;
        page.abort();
        identity = {};
        if (!cached_identity(expected_generation, expected_revision))
            return Result::stale;
        if (overlaps(cached_manifest_, cached_manifest_size_, page.icon_buffer(), page.icon_buffer_capacity()))
            return Result::invalid;
        const auto count = read32(cached_manifest_ + 24);
        std::size_t offset = 28;
        std::size_t ordinal = 0;
        std::string_view previous_profile;
        for (uint32_t item = 0; item < count; ++item) {
            const auto entry = next_entry(cached_manifest_, offset);
            if (!previous_profile.empty() && entry.profile != previous_profile) ++ordinal;
            previous_profile = entry.profile;
            if (ordinal == profile_ordinal && entry.index == page_index) {
                const auto result = load_entry(entry, page);
                if (result == Result::ok)
                    identity = {entry.profile, entry.page, entry.count, entry.key};
                return result;
            }
        }
        return Result::not_found;
    }

    revision_slots::Result load_page(std::string_view profile_id, std::string_view page_id,
                                     uint8_t* manifest, std::size_t capacity,
                                     ProfilePageProtocol& page, uint64_t& generation)
    {
        using revision_slots::Result;
        page.abort();
        generation = 0;
        if (overlaps(manifest, capacity, scratch_, scratch_size_) ||
            overlaps(manifest, capacity, icons_, icons_size_) ||
            overlaps(manifest, capacity, page.icon_buffer(), page.icon_buffer_capacity()))
            return Result::invalid;
        std::size_t size = 0;
        const auto result = load_manifest(manifest, capacity, size, generation);
        if (result != Result::ok) return result;
        const auto loaded = load_validated_page(profile_id, page_id, manifest, page);
        if (loaded != Result::ok) generation = 0;
        return loaded;
    }

    // Both revision slots must be readable and valid before unreferenced objects can be removed.
    revision_slots::Result mark_reachable(local_page_reachability::Set& reachable)
    {
        using revision_slots::Result;
        if (cached_internal_) invalidate_cached();
        return slots_.visit_all([&](const uint8_t* manifest, std::size_t) {
            const auto count = read32(manifest + 24);
            std::size_t offset = 28;
            ProfilePageProtocol page(icons_, icons_size_,
                icons_ ? ProfilePageProtocol::IconMode::render : ProfilePageProtocol::IconMode::verify_only);
            for (uint32_t item = 0; item < count; ++item) {
                const auto entry = next_entry(manifest, offset);
                if (!reachable.insert('p', entry.key)) return Result::too_large;
                const auto result = load_entry(entry, page);
                if (result != Result::ok) return result;
                for (std::size_t slot = 0; slot < ProfilePageProtocol::page_slots; ++slot) {
                    if (page.has_icon(slot) &&
                        (!page.has_digest(slot) || !reachable.insert('i', page.digest(slot))))
                        return Result::too_large;
                }
            }
            return Result::ok;
        });
    }

    template <typename Contains>
    revision_slots::Validation validate_plan(const uint8_t* manifest, std::size_t size, Contains&& contains)
    {
        using revision_slots::Validation;
        const auto valid = validator_.validate(manifest, size);
        if (valid != Validation::valid) return valid;
        const auto count = read32(manifest + 24);
        std::size_t offset = 28;
        ProfilePageProtocol page(icons_, icons_size_,
            icons_ ? ProfilePageProtocol::IconMode::render : ProfilePageProtocol::IconMode::verify_only);
        for (uint32_t item = 0; item < count; ++item) {
            const auto entry = next_entry(manifest, offset);
            if (!contains('P', entry.key)) return Validation::invalid;
            const auto result = load_entry(entry, page);
            if (result == revision_slots::Result::io_error) return Validation::error;
            if (result != revision_slots::Result::ok) return Validation::invalid;
            for (std::size_t slot = 0; slot < ProfilePageProtocol::page_slots; ++slot) {
                if (page.has_icon(slot) &&
                    (!page.has_digest(slot) || !contains('I', page.digest(slot))))
                    return Validation::invalid;
            }
        }
        return Validation::valid;
    }

    // Both stores and all object writes must be serialized for the entire mark-and-sweep operation.
    revision_slots::Result collect_unreferenced(local_pending_journal::Journal& pending,
                                                  local_page_reachability::Set& reachable,
                                                  std::size_t limit, std::size_t& removed)
    {
        using revision_slots::Result;
        removed = 0;
        if (!reachable.clear()) return Result::invalid;
        const auto marked = mark_reachable(reachable);
        if (marked != Result::ok) return marked;
        bool upload_pending = false;
        const auto pinned = pending.mark_pending(reachable, upload_pending);
        if (pinned != Result::ok) return pinned;
        if (upload_pending) return Result::stale;
        return files_.remove_unreferenced(reachable, limit, removed) == revision_slots::IoResult::ok
            ? Result::ok : Result::io_error;
    }

private:
    void invalidate_cached()
    {
        cached_manifest_ = nullptr;
        cached_generation_ = 0;
        cached_manifest_size_ = 0;
        cached_internal_ = false;
    }

    static bool overlaps(const uint8_t* first, std::size_t first_size,
                         const uint8_t* second, std::size_t second_size)
    {
        if (!first || !second || !first_size || !second_size) return false;
        const auto a = reinterpret_cast<std::uintptr_t>(first);
        const auto b = reinterpret_cast<std::uintptr_t>(second);
        return a <= b ? b - a < first_size : a - b < second_size;
    }

    bool cached_identity(uint64_t generation, const std::array<uint8_t, 16>& revision) const
    {
        return cached_manifest_ && generation && generation == cached_generation_ &&
               std::equal(revision.begin(), revision.end(), cached_manifest_ + 8);
    }

    struct Entry {
        std::string_view profile;
        std::string_view page;
        std::size_t index;
        std::size_t count;
        std::array<uint8_t, 32> key;
    };

    static std::size_t read16(const uint8_t* p) { return uint16_t(p[0]) | (uint16_t(p[1]) << 8); }
    static uint32_t read32(const uint8_t* p)
    {
        return uint32_t(p[0]) | (uint32_t(p[1]) << 8) | (uint32_t(p[2]) << 16) | (uint32_t(p[3]) << 24);
    }

    // The manifest was fully validated before its buffer was opened.
    static Entry next_entry(const uint8_t* manifest, std::size_t& offset)
    {
        const auto profile_size = read16(manifest + offset);
        const auto page_size = read16(manifest + offset + 2);
        const auto index = read16(manifest + offset + 4);
        const auto count = read16(manifest + offset + 6);
        offset += 8;
        const std::string_view profile(reinterpret_cast<const char*>(manifest + offset), profile_size);
        offset += profile_size;
        const std::string_view page(reinterpret_cast<const char*>(manifest + offset), page_size);
        offset += page_size;
        Entry entry{profile, page, index, count, {}};
        std::copy_n(manifest + offset, entry.key.size(), entry.key.begin());
        offset += entry.key.size();
        return entry;
    }

    revision_slots::Result load_entry(const Entry& entry, ProfilePageProtocol& page)
    {
        using revision_slots::Result;
        const auto loaded = loader_.load(entry.key, page);
        if (loaded == revision_slots::Validation::error) return Result::io_error;
        if (loaded != revision_slots::Validation::valid || page.page_index() != entry.index ||
            page.page_count() != entry.count) {
            page.abort();
            return Result::corrupt;
        }
        return Result::ok;
    }

    revision_slots::Result load_validated_page(std::string_view profile_id, std::string_view page_id,
                                                const uint8_t* manifest, ProfilePageProtocol& page)
    {
        using revision_slots::Result;
        const auto count = read32(manifest + 24);
        std::size_t offset = 28;
        for (uint32_t item = 0; item < count; ++item) {
            const auto entry = next_entry(manifest, offset);
            if (entry.profile == profile_id && entry.page == page_id) return load_entry(entry, page);
        }
        return Result::not_found;
    }

    using Files = local_page_files::Files<Hash>;
    using Loader = local_page_object::Loader<Files, Hash>;
    using Validator = local_page_manifest::Validator<Loader>;
    uint8_t* scratch_;
    std::size_t scratch_size_;
    uint8_t* icons_;
    std::size_t icons_size_;
    const uint8_t* cached_manifest_ = nullptr;
    uint64_t cached_generation_ = 0;
    std::size_t cached_manifest_size_ = 0;
    bool cached_internal_ = false;
    std::array<uint8_t, local_page_object::max_descriptor_bytes> descriptor_{};
    Files files_;
    local_page_object::IncomingVerifier<Files, Hash> incoming_;
    Loader loader_;
    Validator validator_;
    revision_slots::FileStorage storage_;
    revision_slots::Slots<local_page_manifest::max_bytes, revision_slots::FileStorage, Validator> slots_;
};
}
