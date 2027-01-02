#include "../src/bounce_frame_source.hpp"

#include <array>
constexpr bool switches_only_on_frame_boundaries()
{
    std::array<uint8_t, 16> first{};
    std::array<uint8_t, 16> second{};
    std::array<uint8_t, 16> third{};
    BounceFrameSource source;
    source.initialize(first.data());
    if (source.sources().active != first.data() || source.sources().requested != first.data()) return false;
    const auto initial = source.acquire(0);
    if (initial.pixels != first.data() || initial.slot >= BounceFrameSource::reader_capacity) return false;
    source.request(second.data());
    if (source.sources().active != first.data() || source.sources().requested != second.data()) return false;
    const auto old = source.acquire(3);
    if (old.pixels != first.data() + 6) return false;
    const auto current = source.acquire(0);
    if (current.pixels != second.data()) return false;
    if (source.sources().active != second.data() || source.sources().requested != second.data()) return false;
    if (source.sources().reading[0] != first.data() || source.sources().reading[1] != first.data() ||
        source.sources().reading[2] != second.data()) return false;
    source.release(initial);
    if (source.sources().reading[1] != first.data()) return false;
    source.release(old);
    if (source.sources().reading[1] != nullptr) return false;
    source.release(current);
    source.request(first.data());
    source.request(third.data());
    const auto before = source.acquire(4);
    const auto switched = source.acquire(0);
    const auto after = source.acquire(1);
    return before.pixels == second.data() + 8 && switched.pixels == third.data() &&
           after.pixels == third.data() + 2 && !source.sources().tracking_failed;
}

constexpr bool tracking_failure_prevents_reuse()
{
    std::array<std::array<uint8_t, 4>, 5> frames{};
    BounceFrameSource source;
    source.initialize(frames[0].data());
    std::array<BounceFrameSource::Read, 5> reads{};
    for (std::size_t i = 0; i < frames.size(); ++i) {
        source.request(frames[i].data());
        reads[i] = source.acquire(0);
    }
    if (!source.sources().tracking_failed || reads.back().slot != BounceFrameSource::reader_capacity) return false;
    for (const auto& read : reads) source.release(read);
    return source.sources().tracking_failed;
}

constexpr bool invalid_release_is_detected()
{
    std::array<uint8_t, 4> frame{};
    BounceFrameSource source;
    source.initialize(frame.data());
    const auto read = source.acquire(0);
    source.release(read);
    const auto current = source.acquire(0);
    source.release(read);
    if (!source.sources().tracking_failed || source.sources().reading[current.slot] != frame.data()) return false;
    source.release(current);
    return source.sources().reading[current.slot] == nullptr;
}

static_assert(switches_only_on_frame_boundaries());
static_assert(tracking_failure_prevents_reuse());
static_assert(invalid_release_is_detected());
