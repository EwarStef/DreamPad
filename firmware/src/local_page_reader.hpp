#pragma once

#include "local_snapshot_store.hpp"

#include <array>
#include <cstddef>
#include <cstdint>

namespace local_page_reader {

template <typename Store>
class Reader {
public:
    explicit Reader(Store& store) : store_(store), use_borrowed_(true) {}

    Reader(Store& store, uint8_t* manifest, std::size_t capacity)
        : store_(store), manifest_(manifest), capacity_(capacity) {}

    revision_slots::Result load(std::size_t profile, std::size_t index, uint64_t generation,
                                const std::array<uint8_t, 16>& revision, ProfilePageProtocol& page,
                                local_snapshot_store::IndexedPage& identity)
    {
        using revision_slots::Result;
        if (!page.renderable()) return Result::invalid;
        auto result = store_.load_cached_index(profile, index, generation, revision, page, identity);
        if (result != Result::stale) return result;
        uint64_t opened_generation = 0;
        result = use_borrowed_
            ? store_.open_snapshot_borrowed(opened_generation, &page)
            : store_.open_snapshot(manifest_, capacity_, opened_generation, &page);
        if (result != Result::ok) return result;
        if (opened_generation != generation) return Result::stale;
        return store_.load_cached_index(profile, index, generation, revision, page, identity);
    }

private:
    Store& store_;
    uint8_t* manifest_ = nullptr;
    std::size_t capacity_ = 0;
    bool use_borrowed_ = false;
};

}
