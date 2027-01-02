#include "../src/page_frame_cache.hpp"

constexpr BounceFrameSource::Sources sources(
    const uint8_t* active = nullptr, const uint8_t* requested = nullptr, const uint8_t* reading = nullptr)
{
    return {active, requested, {reading}, false};
}

constexpr PageFrameCache four_frames(std::array<uint8_t, 16>& storage)
{
    return PageFrameCache{{std::span(storage).subspan(0, 4), std::span(storage).subspan(4, 4),
                           std::span(storage).subspan(8, 4), std::span(storage).subspan(12, 4)}, 4};
}

constexpr std::array<const uint8_t*, 2> lvgl_buffers(std::array<uint8_t, 16>& storage)
{
    return {storage.data() + 8, storage.data() + 12};
}

constexpr bool page_frames_respect_display_ownership()
{
    constexpr std::string_view first = "aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa";
    constexpr std::string_view second = "bbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbb";
    constexpr std::string_view third = "cccccccccccccccccccccccccccccccccccccccccccccccccccccccccccccccc";
    std::array<uint8_t, 16> storage{};
    auto cache = four_frames(storage);
    const auto lvgl = lvgl_buffers(storage);
    if (!cache.bind_lvgl(lvgl[0], lvgl[1], sources())) return false;
    if (!cache.available() || cache.find(first) != PageFrameCache::none) return false;
    const auto first_slot = cache.begin(first, sources());
    auto* first_frame = cache.writing(first_slot);
    if (!first_frame || cache.begin(second, sources()) != PageFrameCache::none ||
        cache.finish(first_slot, nullptr)) return false;
    first_frame[0] = 42;
    if (!cache.finish(first_slot, first_frame) || cache.find(first) != first_slot ||
        cache.writing(first_slot) || cache.pixels(first_slot)[0] != 42) return false;
    const auto second_slot = cache.begin(second, sources(first_frame));
    auto* second_frame = cache.writing(second_slot);
    if (!second_frame || second_frame == first_frame || !cache.finish(second_slot, second_frame)) return false;
    if (cache.begin(third, sources(first_frame, second_frame)) != PageFrameCache::none ||
        cache.begin(third, sources(second_frame, second_frame, first_frame)) != PageFrameCache::none ||
        cache.begin(third, {nullptr, nullptr, {}, true}) != PageFrameCache::none) return false;
    const auto replacement = cache.begin(third, sources(first_frame));
    if (replacement != second_slot || cache.find(second) != PageFrameCache::none ||
        cache.find(first) != first_slot || !cache.abort(replacement) ||
        cache.pixels(replacement)) return false;
    return cache.begin(first, sources()) == PageFrameCache::none &&
           cache.begin("invalid", sources()) == PageFrameCache::none;
}

constexpr bool page_frames_reject_invalid_storage()
{
    std::array<uint8_t, 16> storage{};
    PageFrameCache missing{{std::span<uint8_t>{}, std::span(storage).subspan(4, 4), std::span(storage).subspan(8, 4),
                            std::span(storage).subspan(12, 4)}, 4};
    PageFrameCache small{{std::span(storage).first(2), std::span(storage).subspan(4, 4),
                          std::span(storage).subspan(8, 4), std::span(storage).subspan(12, 4)}, 4};
    PageFrameCache empty{{std::span(storage).first(4), std::span(storage).subspan(4, 4),
                          std::span(storage).subspan(8, 4), std::span(storage).subspan(12, 4)}, 0};
    PageFrameCache overlapping{{std::span(storage).first(4), std::span(storage).subspan(4, 4),
                                std::span(storage).subspan(8, 4), std::span(storage).subspan(9, 4)}, 4};
    return !missing.available() && !small.available() && !empty.available() && !overlapping.available() &&
           !missing.writing(0) && !small.pixels(0) && !empty.abort(0);
}

constexpr bool page_frames_use_lru_and_invalidate()
{
    constexpr std::string_view first = "aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa";
    constexpr std::string_view second = "bbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbb";
    constexpr std::string_view third = "cccccccccccccccccccccccccccccccccccccccccccccccccccccccccccccccc";
    std::array<uint8_t, 16> storage{};
    auto cache = four_frames(storage);
    const auto lvgl = lvgl_buffers(storage);
    if (!cache.bind_lvgl(lvgl[0], lvgl[1], sources())) return false;
    const auto a = cache.begin(first, sources());
    if (!cache.finish(a, cache.writing(a))) return false;
    const auto b = cache.begin(second, sources());
    if (!cache.finish(b, cache.writing(b)) || cache.find(first) != a) return false;
    if (cache.begin(third, sources()) != b || !cache.abort(b)) return false;
    cache.invalidate(first);
    if (cache.find(first) != PageFrameCache::none || cache.pixels(a) != nullptr) return false;
    return cache.begin(third, sources(storage.data() + a * 4)) == b &&
           cache.writing(b) != storage.data() + a * 4;
}

constexpr bool invalidated_preparation_cannot_be_published_or_reused()
{
    constexpr std::string_view first = "aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa";
    constexpr std::string_view second = "bbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbb";
    std::array<uint8_t, 16> storage{};
    auto cache = four_frames(storage);
    const auto lvgl = lvgl_buffers(storage);
    if (!cache.bind_lvgl(lvgl[0], lvgl[1], sources())) return false;
    const auto slot = cache.begin(first, sources());
    auto* rendered = cache.writing(slot);
    if (!rendered) return false;
    cache.invalidate(first);
    if (cache.finish(slot, rendered) || cache.find(first) != PageFrameCache::none ||
        cache.begin(second, sources()) != PageFrameCache::none) return false;
    return cache.abort(slot) && cache.begin(second, sources()) != PageFrameCache::none;
}

constexpr bool in_flight_copy_keeps_old_source_protected()
{
    constexpr std::string_view key = "aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa";
    std::array<uint8_t, 16> storage{};
    auto cache = four_frames(storage);
    const auto lvgl = lvgl_buffers(storage);
    if (!cache.bind_lvgl(lvgl[0], lvgl[1], sources())) return false;
    BounceFrameSource source;
    source.initialize(storage.data());
    const auto old_read = source.acquire(0);
    source.request(storage.data() + 4);
    const auto new_read = source.acquire(0);
    if (cache.begin(key, source.sources()) != PageFrameCache::none) return false;
    source.release(old_read);
    const auto slot = cache.begin(key, source.sources());
    source.release(new_read);
    return slot == 0 && cache.writing(slot) == storage.data();
}

constexpr bool scene_invalidation_blocks_publication_and_reuse_of_readers()
{
    constexpr std::string_view first = "aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa";
    constexpr std::string_view second = "bbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbb";
    constexpr std::string_view third = "cccccccccccccccccccccccccccccccccccccccccccccccccccccccccccccccc";
    std::array<uint8_t, 16> storage{};
    auto cache = four_frames(storage);
    const auto lvgl = lvgl_buffers(storage);
    if (!cache.bind_lvgl(lvgl[0], lvgl[1], sources())) return false;
    const auto first_slot = cache.begin(first, sources());
    auto* active = cache.writing(first_slot);
    if (!active || !cache.finish(first_slot, active)) return false;
    const auto second_slot = cache.begin(second, sources(active));
    auto* preparing = cache.writing(second_slot);
    if (!preparing) return false;
    BounceFrameSource source;
    source.initialize(active);
    if (cache.invalidate_all(source)) return false;
    if (cache.find(first) != PageFrameCache::none || cache.can_present(active) ||
        cache.finish(second_slot, preparing) ||
        cache.begin(third, sources(nullptr, nullptr, active)) != PageFrameCache::none) return false;
    if (!cache.abort(second_slot)) return false;
    const auto replacement = cache.begin(third, sources(nullptr, nullptr, active));
    return replacement == second_slot && cache.writing(replacement) == preparing;
}

constexpr bool scene_invalidation_cancels_only_pending_cache_source()
{
    constexpr std::string_view key = "aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa";
    std::array<uint8_t, 16> storage{};
    auto cache = four_frames(storage);
    const auto lvgl = lvgl_buffers(storage);
    BounceFrameSource source;
    source.initialize(lvgl[0]);
    if (!cache.bind_lvgl(lvgl[0], lvgl[1], source.sources())) return false;
    const auto slot = cache.begin(key, source.sources());
    auto* prepared = cache.writing(slot);
    if (!prepared || !cache.finish(slot, prepared)) return false;
    source.request(prepared);
    if (!cache.invalidate_all(source) || source.sources().requested != lvgl[0] ||
        source.acquire(0).source != lvgl[0] || cache.can_present(prepared)) return false;
    source.request(lvgl[1]);
    return !cache.invalidate_all(source) && source.sources().requested == lvgl[1];
}

constexpr bool only_finished_or_lvgl_frames_can_be_requested()
{
    constexpr std::string_view key = "aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa";
    std::array<uint8_t, 16> storage{};
    auto cache = four_frames(storage);
    const auto lvgl = lvgl_buffers(storage);
    if (cache.can_present(lvgl[0]) || !cache.bind_lvgl(lvgl[0], lvgl[1], sources()) ||
        !cache.can_present(lvgl[0]) || !cache.can_present(lvgl[1]) ||
        cache.can_present(storage.data()) || cache.can_present(nullptr)) return false;
    const auto slot = cache.begin(key, sources());
    auto* frame = cache.writing(slot);
    if (!frame || cache.can_present(frame)) return false;
    if (!cache.finish(slot, frame) || !cache.can_present(frame)) return false;
    cache.invalidate(key);
    if (cache.can_present(frame)) return false;
    const auto second = cache.begin(key, sources());
    frame = cache.writing(second);
    cache.invalidate(key);
    return frame && !cache.can_present(frame) && cache.abort(second) && !cache.can_present(frame);
}

constexpr bool lvgl_swaps_only_its_current_back_buffer()
{
    std::array<uint8_t, 4> frames{};
    auto* front = frames.data() + 2;
    auto* back = frames.data() + 3;
    if (PageFrameCache::swap_lvgl(front, back, nullptr) ||
        PageFrameCache::swap_lvgl(front, back, frames.data()) ||
        front != frames.data() + 2 || back != frames.data() + 3) return false;
    if (!PageFrameCache::swap_lvgl(front, back, frames.data() + 3) ||
        front != frames.data() + 3 || back != frames.data() + 2) return false;
    if (!PageFrameCache::swap_lvgl(front, back, frames.data() + 2) ||
        front != frames.data() + 2 || back != frames.data() + 3) return false;
    back = front;
    return !PageFrameCache::swap_lvgl(front, back, front);
}

constexpr bool all_four_frames_are_available_when_not_owned_by_lvgl()
{
    constexpr std::string_view key = "aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa";
    std::array<uint8_t, 16> storage{};
    auto cache = four_frames(storage);
    if (cache.begin(key, sources()) != PageFrameCache::none) return false;
    if (cache.bind_lvgl(storage.data(), storage.data(), sources()) ||
        cache.bind_lvgl(storage.data(), storage.data() + 4, sources(nullptr, nullptr, storage.data() + 4)) ||
        cache.bind_lvgl(storage.data(), storage.data() + 4, {nullptr, nullptr, {}, true})) return false;
    for (std::size_t index = 0; index < PageFrameCache::capacity; ++index) {
        const auto* front = storage.data() + ((index + 1) % 4) * 4;
        const auto* back = storage.data() + ((index + 2) % 4) * 4;
        const auto* busy = storage.data() + ((index + 3) % 4) * 4;
        if (cache.bind_lvgl(front, back, sources(back))) return false;
        if (!cache.bind_lvgl(front, back, sources(busy))) return false;
        const auto slot = cache.begin(key, sources(busy));
        if (slot != index || cache.bind_lvgl(storage.data() + index * 4, back, sources()) ||
            !cache.finish(slot, cache.writing(slot)) || cache.find(key) != index) return false;
        if (!cache.bind_lvgl(storage.data() + index * 4, back, sources()) ||
            cache.find(key) != PageFrameCache::none) return false;
    }
    return true;
}

static_assert(page_frames_respect_display_ownership());
static_assert(page_frames_reject_invalid_storage());
static_assert(page_frames_use_lru_and_invalidate());
static_assert(invalidated_preparation_cannot_be_published_or_reused());
static_assert(in_flight_copy_keeps_old_source_protected());
static_assert(scene_invalidation_blocks_publication_and_reuse_of_readers());
static_assert(scene_invalidation_cancels_only_pending_cache_source());
static_assert(only_finished_or_lvgl_frames_can_be_requested());
static_assert(lvgl_swaps_only_its_current_back_buffer());
static_assert(all_four_frames_are_available_when_not_owned_by_lvgl());
