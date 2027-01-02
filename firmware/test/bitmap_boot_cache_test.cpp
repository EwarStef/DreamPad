#include "../src/bitmap_boot_cache.hpp"
#include "../src/bitmap_boot_protocol.hpp"

constexpr bool bitmap_cache_requires_two_immutable_slots()
{
    constexpr std::string_view first_key = "aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa";
    constexpr std::string_view second_key = "bbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbb";
    std::array<uint8_t, 8> frames{};
    std::array<uint8_t, 4> rendered{42, 0, 0, 0};
    BitmapBootCache cache(frames.data(), frames.size(), 4);
    if (!cache.available() || cache.ready() || cache.find(first_key) || cache.slot_ready(0) ||
        !cache.slot_key(0).empty() || cache.slot_ready(2) || !cache.slot_key(2).empty()) return false;
    if (!cache.begin(0, first_key) || cache.begin(1, second_key)) return false;
    if (cache.finish(0, nullptr, rendered.size()) || cache.finish(0, rendered.data(), 3)) return false;
    if (!cache.finish(0, rendered.data(), rendered.size()) || cache.ready() || cache.abort(0) ||
        !cache.slot_ready(0) || cache.slot_key(0) != first_key || cache.slot_ready(1)) return false;
    if (cache.begin(0, second_key) || cache.begin(1, first_key)) return false;
    rendered[0] = 99;
    if (!cache.begin(1, second_key) || !cache.abort(1) || cache.ready()) return false;
    if (!cache.begin(1, second_key) || !cache.finish(1, rendered.data(), rendered.size()) || !cache.ready())
        return false;
    return cache.slot_key(1) == second_key && cache.find(first_key) == frames.data() && cache.find(first_key)[0] == 42 &&
           cache.find(second_key) == frames.data() + 4 && cache.find(second_key)[0] == 99 &&
           !cache.finish(0, rendered.data(), rendered.size()) && !cache.begin(0, first_key) &&
           !cache.begin(1, second_key) && !cache.abort(1) && cache.find("invalid") == nullptr;
}

constexpr bool bitmap_cache_rejects_missing_storage_and_invalid_keys()
{
    std::array<uint8_t, 4> first{};
    BitmapBootCache missing(nullptr, first.size(), 2);
    BitmapBootCache undersized(first.data(), first.size(), 3);
    BitmapBootCache empty(first.data(), first.size(), 0);
    return !missing.available() && !undersized.available() && !empty.available() &&
           !missing.ready() && !missing.begin(0, "invalid") && !undersized.begin(0, "invalid");
}

constexpr bool bitmap_cache_handles_overlapping_source()
{
    constexpr std::string_view first_key = "aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa";
    constexpr std::string_view second_key = "bbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbb";
    std::array<uint8_t, 9> frames{1, 2, 3, 4, 5, 6, 7, 8, 9};
    BitmapBootCache cache(frames.data() + 1, 8, 4);
    if (!cache.begin(0, first_key) || !cache.finish(0, frames.data(), 4)) return false;
    if (!cache.begin(1, second_key) || !cache.finish(1, frames.data() + 5, 4)) return false;
    const auto* first = cache.find(first_key);
    const auto* second = cache.find(second_key);
    return first && second && first[0] == 1 && first[1] == 2 && first[2] == 3 && first[3] == 4 &&
           second[0] == 6 && second[1] == 7 && second[2] == 8 && second[3] == 9;
}

constexpr bool bitmap_cache_handles_source_above_destination()
{
    constexpr std::string_view first_key = "aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa";
    constexpr std::string_view second_key = "bbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbb";
    std::array<uint8_t, 9> frames{1, 2, 3, 4, 5, 6, 7, 8, 9};
    BitmapBootCache cache(frames.data(), 8, 4);
    if (!cache.begin(0, first_key) || !cache.finish(0, frames.data() + 1, 4)) return false;
    if (!cache.begin(1, second_key) || !cache.finish(1, frames.data() + 4, 4)) return false;
    const auto* first = cache.find(first_key);
    return first && first[0] == 2 && first[1] == 3 && first[2] == 4 && first[3] == 5;
}

constexpr bool bitmap_protocol_checks_identity_and_bounds()
{
    constexpr std::string_view nonce = "0123456789abcdef0123456789abcdef";
    constexpr std::string_view key = "aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa";
    bitmap_boot_protocol::Begin begin{};
    bitmap_boot_protocol::Show show{};
    if (!bitmap_boot_protocol::status("DREAMPAD/1 BITMAP_STATUS 0123456789abcdef0123456789abcdef", nonce) ||
        bitmap_boot_protocol::status("DREAMPAD/1 BITMAP_STATUS 0123456789abcdef0123456789abcdee", nonce))
        return false;
    if (!bitmap_boot_protocol::begin(
            "DREAMPAD/1 BITMAP_BEGIN 0123456789abcdef0123456789abcdef 1 "
            "aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa", nonce, begin) ||
        begin.slot != 1 || begin.key != key) return false;
    if (bitmap_boot_protocol::begin(
            "DREAMPAD/1 BITMAP_BEGIN 0123456789abcdef0123456789abcdef 2 "
            "aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa", nonce, begin)) return false;
    if (!bitmap_boot_protocol::show(
            "DREAMPAD/1 BITMAP_SHOW 0123456789abcdef0123456789abcdef "
            "abcdef0123456789abcdef0123456789 0 "
            "aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa 3 4", nonce, show) ||
        show.slot != 0 || show.key != key || show.index != 3 || show.count != 4) return false;
    return !bitmap_boot_protocol::show(
        "DREAMPAD/1 BITMAP_SHOW 0123456789abcdef0123456789abcdef "
        "abcdef0123456789abcdef0123456789 0 "
        "aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa 4 4", nonce, show);
}

static_assert(bitmap_cache_requires_two_immutable_slots());
static_assert(bitmap_cache_rejects_missing_storage_and_invalid_keys());
static_assert(bitmap_cache_handles_overlapping_source());
static_assert(bitmap_cache_handles_source_above_destination());
static_assert(bitmap_protocol_checks_identity_and_bounds());

constexpr bool local_bitmap_map_checks_nonce_keys_and_bounds()
{
    constexpr std::string_view nonce = "0123456789abcdef0123456789abcdef";
    constexpr std::string_view good =
        "DREAMPAD/1 BITMAP_LOCAL_MAP 0123456789abcdef0123456789abcdef "
        "aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa 1 "
        "bbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbb 2 3";
    bitmap_boot_protocol::LocalMap map{};
    if (!bitmap_boot_protocol::local_map(good, nonce, map) ||
        map.index0 != 1 || map.index1 != 2 || map.count != 3 ||
        bitmap_boot_protocol::local_map(good, "0123456789abcdef0123456789abcdee", map)) return false;
    return !bitmap_boot_protocol::local_map(
        "DREAMPAD/1 BITMAP_LOCAL_MAP 0123456789abcdef0123456789abcdef "
        "aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa 1 "
        "bbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbb 1 3", nonce, map);
}

static_assert(local_bitmap_map_checks_nonce_keys_and_bounds());

constexpr bool local_bitmap_ack_checks_session_and_transfer()
{
    constexpr std::string_view nonce = "0123456789abcdef0123456789abcdef";
    constexpr std::string_view boot = "aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa";
    constexpr std::string_view transfer = "bbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbb";
    constexpr std::string_view line =
        "DREAMPAD/1 BITMAP_LOCAL_ACK 0123456789abcdef0123456789abcdef "
        "aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa bbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbb";
    return bitmap_boot_protocol::local_ack(line, nonce, boot, transfer) &&
           !bitmap_boot_protocol::local_ack(line, nonce, boot, "cccccccccccccccccccccccccccccccc") &&
           !bitmap_boot_protocol::local_ack(line, nonce, "cccccccccccccccccccccccccccccccc", transfer);
}

static_assert(local_bitmap_ack_checks_session_and_transfer());
