#pragma once

#include "local_pending_manifest.hpp"
#include "revision_file_storage.hpp"

#include <algorithm>
#include <array>
#include <cstddef>
#include <cstdint>

namespace local_pending_journal {

class Journal {
public:
    explicit Journal(const char* directory)
        : storage_(directory, revision_slots::FileStorage::Kind::pending), slots_(storage_, validator_) {}

    Journal(const Journal&) = delete;
    Journal& operator=(const Journal&) = delete;

    revision_slots::Result begin(const uint8_t* plan, std::size_t size, uint64_t& generation)
    {
        using revision_slots::Result;
        generation = 0;
        if (validator_.validate(plan, size) != revision_slots::Validation::valid || is_tombstone(plan))
            return Result::invalid;
        const auto safe = validate_slots();
        if (safe != Result::ok && safe != Result::empty) return safe;
        if (safe == Result::ok) {
            const auto checked = slots_.visit_current([&](const uint8_t* current, std::size_t current_size,
                                                           uint64_t) {
                if (is_tombstone(current)) return Result::ok;
                return current_size == size && std::equal(current, current + current_size, plan)
                    ? Result::ok : Result::stale;
            });
            if (checked != Result::ok) return checked;
        }
        return slots_.publish(plan, size, generation);
    }

    revision_slots::Result release(const std::array<uint8_t, 16>& revision, uint64_t& generation)
    {
        using revision_slots::Result;
        generation = 0;
        if (std::all_of(revision.begin(), revision.end(), [](uint8_t value) { return value == 0; }))
            return Result::invalid;
        const auto safe = validate_slots();
        if (safe != Result::ok) return safe;
        bool already_clear = false;
        const auto checked = slots_.visit_current([&](const uint8_t* current, std::size_t, uint64_t current_gen) {
            if (is_tombstone(current)) {
                generation = current_gen;
                already_clear = true;
                return Result::ok;
            }
            return std::equal(revision.begin(), revision.end(), current + 8) ? Result::ok : Result::stale;
        });
        if (checked != Result::ok || already_clear) return checked;
        std::array<uint8_t, local_pending_manifest::header_size> tombstone{};
        std::copy(local_pending_manifest::magic.begin(), local_pending_manifest::magic.end(), tombstone.begin());
        return slots_.publish(tombstone.data(), tombstone.size(), generation);
    }

    revision_slots::Result load_current(uint8_t* output, std::size_t capacity, std::size_t& size,
                                        bool& pending)
    {
        using revision_slots::Result;
        size = 0;
        pending = false;
        const auto safe = validate_slots();
        if (safe != Result::ok) return safe;
        uint64_t generation = 0;
        const auto result = slots_.load(output, capacity, size, generation);
        if (result == Result::ok) pending = !is_tombstone(output);
        return result;
    }

    revision_slots::Result mark_pending(local_page_reachability::Set& reachable, bool& pending)
    {
        using revision_slots::Result;
        pending = false;
        const auto safe = validate_slots();
        if (safe != Result::ok) return safe;
        return slots_.visit_current([&](const uint8_t* data, std::size_t size, uint64_t) {
            pending = !is_tombstone(data);
            return local_pending_manifest::mark(data, size, reachable) ? Result::ok : Result::too_large;
        });
    }

private:
    static bool is_tombstone(const uint8_t* data)
    {
        return std::all_of(data + 8, data + 24, [](uint8_t value) { return value == 0; });
    }

    revision_slots::Result validate_slots()
    {
        return slots_.visit_all([](const uint8_t*, std::size_t) { return revision_slots::Result::ok; });
    }

    revision_slots::FileStorage storage_;
    local_pending_manifest::Validator validator_;
    revision_slots::Slots<local_pending_manifest::max_bytes, revision_slots::FileStorage,
                          local_pending_manifest::Validator> slots_;
};
}
