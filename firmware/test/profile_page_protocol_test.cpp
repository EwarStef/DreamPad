#include "../src/profile_page_protocol.hpp"
#include "../src/icon_crc32.hpp"

constexpr uint8_t crc_test_input[] = {'1','2','3','4','5','6','7','8','9'};
static_assert(icon_crc32(crc_test_input, sizeof(crc_test_input)) == 0xcbf43926);
static_assert(icon_crc32(crc_test_input, 0) == 0);

constexpr bool health_page_commits_and_rejects_tiles()
{
    constexpr auto nonce = "0123456789abcdef0123456789abcdef";
    constexpr auto begin = "DREAMPAD/1 PAGE_BEGIN 0123456789abcdef0123456789abcdef "
                           "abcdef0123456789abcdef0123456789 0 2 4865616c7468 M";
    ProfilePageProtocol protocol;
    if (protocol.consume(begin, nonce).type != ProfilePageProtocol::Type::begin ||
        !protocol.health() || protocol.page_index() != 0) return false;
    if (protocol.consume("DREAMPAD/1 PAGE_COMMIT 0123456789abcdef0123456789abcdef "
                         "abcdef0123456789abcdef0123456789", nonce).type !=
        ProfilePageProtocol::Type::commit) return false;
    if (protocol.consume(begin, nonce).type != ProfilePageProtocol::Type::begin) return false;
    return protocol.consume("DREAMPAD/1 TILE 0123456789abcdef0123456789abcdef "
                            "abcdef0123456789abcdef0123456789 0 FFFFFF 41", nonce).type ==
           ProfilePageProtocol::Type::invalid;
}
static_assert(health_page_commits_and_rejects_tiles());

constexpr bool legacy_grid_requires_layout_marker()
{
    constexpr std::string_view nonce = "0123456789abcdef0123456789abcdef";
    ProfilePageProtocol protocol;
    return protocol.consume("DREAMPAD/1 PAGE_BEGIN 0123456789abcdef0123456789abcdef "
                            "abcdef0123456789abcdef0123456789 0 1 434144", nonce).type ==
           ProfilePageProtocol::Type::invalid && !protocol.active() &&
           protocol.consume("DREAMPAD/1 PAGE_BEGIN 0123456789abcdef0123456789abcdef "
                            "abcdef0123456789abcdef0123456789 0 1 434144 G", nonce).type ==
           ProfilePageProtocol::Type::begin;
}
static_assert(legacy_grid_requires_layout_marker());

constexpr bool page_transfer_is_bounded_and_transactional()
{
    constexpr std::string_view transfer = "abcdef0123456789abcdef0123456789";
    ProfilePageProtocol protocol;
    if (protocol.consume("DREAMPAD/1 PAGE_BEGIN 0123456789abcdef0123456789abcdef "
                         "abcdef0123456789abcdef0123456789 1 2 434144 G",
                         "0123456789abcdef0123456789abcdef").type !=
        ProfilePageProtocol::Type::begin) {
        return false;
    }
    const auto tile = protocol.consume("DREAMPAD/1 TILE 0123456789abcdef0123456789abcdef "
                                       "abcdef0123456789abcdef0123456789 17 ABC123 466974",
                                       "0123456789abcdef0123456789abcdef");
    if (tile.type != ProfilePageProtocol::Type::tile || tile.sequence != 1) {
        return false;
    }
    if (protocol.consume("DREAMPAD/1 TILE 0123456789abcdef0123456789abcdef "
                         "abcdef0123456789abcdef0123456789 18 ABC123 c0af",
                         "0123456789abcdef0123456789abcdef").type !=
        ProfilePageProtocol::Type::invalid) {
        return false;
    }
    if (protocol.consume("DREAMPAD/1 PAGE_COMMIT 0123456789abcdef0123456789abcdef "
                         "abcdef0123456789abcdef0123456789",
                         "0123456789abcdef0123456789abcdef").type !=
        ProfilePageProtocol::Type::ignored) {
        return false;
    }
    if (protocol.consume("DREAMPAD/1 PAGE_BEGIN 0123456789abcdef0123456789abcdef "
                         "abcdef0123456789abcdef0123456789 1 2 434144 G",
                         "0123456789abcdef0123456789abcdef").type !=
        ProfilePageProtocol::Type::begin) {
        return false;
    }
    if (protocol.consume("DREAMPAD/1 TILE 0123456789abcdef0123456789abcdef "
                         "abcdef0123456789abcdef0123456789 17 ABC123 466974",
                         "0123456789abcdef0123456789abcdef").type !=
        ProfilePageProtocol::Type::tile) {
        return false;
    }
    const auto committed = protocol.consume(
        "DREAMPAD/1 PAGE_COMMIT 0123456789abcdef0123456789abcdef "
        "abcdef0123456789abcdef0123456789", "0123456789abcdef0123456789abcdef");
    return committed.type == ProfilePageProtocol::Type::commit && committed.page_index == 1 &&
        protocol.page_count() == 2 &&
        committed.transfer_id == transfer && std::string_view(protocol.title()) == "CAD" &&
        std::string_view(protocol.label(17)) == "Fit" && protocol.color(17) == 0xabc123 &&
        protocol.label(0)[0] == '\0';
}

constexpr bool malformed_or_foreign_frames_do_not_commit()
{
    ProfilePageProtocol protocol;
    if (protocol.consume("DREAMPAD/1 PAGE_BEGIN 0123456789abcdef0123456789abcdef "
                         "abcdef0123456789abcdef0123456789 2 2 434144 G",
                         "0123456789abcdef0123456789abcdef").type !=
        ProfilePageProtocol::Type::invalid) {
        return false;
    }
    if (protocol.consume("DREAMPAD/1 PAGE_BEGIN 0123456789abcdef0123456789abcdef "
                         "abcdef0123456789abcdef0123456789 0 1 00 G",
                         "0123456789abcdef0123456789abcdef").type !=
        ProfilePageProtocol::Type::invalid) {
        return false;
    }
    if (protocol.consume("DREAMPAD/1 PAGE_BEGIN 0123456789abcdef0123456789abcdef "
                         "abcdef0123456789abcdef0123456789 0 1 434144 G",
                         "0123456789abcdef0123456789abcdef").type !=
        ProfilePageProtocol::Type::begin) {
        return false;
    }
    if (protocol.consume("DREAMPAD/1 TILE 0123456789abcdef0123456789abcdef "
                         "abcdef0123456789abcdef0123456789 32 FFFFFF 466974",
                         "0123456789abcdef0123456789abcdef").type !=
        ProfilePageProtocol::Type::invalid) {
        return false;
    }
    return protocol.consume("DREAMPAD/1 PAGE_COMMIT 0123456789abcdef0123456789abcdef "
                            "abcdef0123456789abcdef0123456789",
                            "0123456789abcdef0123456789abcdef").type ==
        ProfilePageProtocol::Type::ignored;
}

static_assert(page_transfer_is_bounded_and_transactional());
static_assert(malformed_or_foreign_frames_do_not_commit());

constexpr bool home_page_accepts_only_first_ten_slots()
{
    constexpr std::string_view nonce = "0123456789abcdef0123456789abcdef";
    ProfilePageProtocol protocol;
    if (protocol.consume("DREAMPAD/1 PAGE_BEGIN 0123456789abcdef0123456789abcdef "
                         "abcdef0123456789abcdef0123456789 1 2 486f6d65 H", nonce).type !=
        ProfilePageProtocol::Type::begin || !protocol.home() || protocol.page_index() != 1) return false;
    if (protocol.consume("DREAMPAD/1 PAGE_BEGIN 0123456789abcdef0123456789abcdef "
                         "abcdef0123456789abcdef0123456789 0 2 486f6d65 H", nonce).type !=
        ProfilePageProtocol::Type::begin || !protocol.home() ||
        protocol.icon_width() != 204 || protocol.icon_height() != 74 ||
        protocol.current_icon_bytes() != 204 * 74 * 2) return false;
    if (protocol.consume("DREAMPAD/1 TILE 0123456789abcdef0123456789abcdef "
                         "abcdef0123456789abcdef0123456789 9 ABC123 466974", nonce).type !=
        ProfilePageProtocol::Type::tile) return false;
    return protocol.consume("DREAMPAD/1 TILE 0123456789abcdef0123456789abcdef "
                            "abcdef0123456789abcdef0123456789 10 ABC123 466974", nonce).type ==
        ProfilePageProtocol::Type::invalid && !protocol.active();
}
static_assert(home_page_accepts_only_first_ten_slots());

constexpr bool icon_transfer_checks_offsets_completeness_and_crc(bool wrong_crc)
{
    constexpr std::string_view nonce = "0123456789abcdef0123456789abcdef";
    constexpr std::string_view begin =
        "DREAMPAD/1 PAGE_BEGIN 0123456789abcdef0123456789abcdef abcdef0123456789abcdef0123456789 0 1 434144 G";
    constexpr std::string_view tile =
        "DREAMPAD/1 TILE 0123456789abcdef0123456789abcdef abcdef0123456789abcdef0123456789 0 ABC123 IA60AB863";
    constexpr std::string_view bad_crc_tile =
        "DREAMPAD/1 TILE 0123456789abcdef0123456789abcdef abcdef0123456789abcdef0123456789 0 ABC123 IA60AB862";
    constexpr std::string_view commit =
        "DREAMPAD/1 PAGE_COMMIT 0123456789abcdef0123456789abcdef abcdef0123456789abcdef0123456789";
    std::array<uint8_t, ProfilePageProtocol::icon_buffer_bytes> buffer{};
    ProfilePageProtocol protocol(buffer.data(), buffer.size());
    if (protocol.consume(begin, nonce).type != ProfilePageProtocol::Type::begin ||
        protocol.consume(tile, nonce).type != ProfilePageProtocol::Type::tile ||
        protocol.consume(commit, nonce).type != ProfilePageProtocol::Type::invalid) return false;
    if (protocol.consume(begin, nonce).type != ProfilePageProtocol::Type::begin ||
        protocol.consume(wrong_crc ? bad_crc_tile : tile, nonce).type != ProfilePageProtocol::Type::tile) return false;
    const auto send_icon = [&]() constexpr {
        for (std::size_t offset = 0; offset < protocol.current_icon_bytes(); offset += 64) {
            std::array<char, 256> frame{};
            constexpr std::string_view prefix =
                "DREAMPAD/1 ICON_DATA 0123456789abcdef0123456789abcdef abcdef0123456789abcdef0123456789 0 ";
            std::size_t length = 0;
            for (char ch : prefix) frame[length++] = ch;
            std::array<char, 5> digits{};
            std::size_t count = 0, number = offset;
            do {
                digits[count++] = static_cast<char>('0' + number % 10);
                number /= 10;
            } while (number);
            while (count) frame[length++] = digits[--count];
            frame[length++] = ' ';
            for (std::size_t i = 0; i < 128; ++i) frame[length++] = '0';
            const auto result = protocol.consume(std::string_view(frame.data(), length), nonce);
            if (result.type != ProfilePageProtocol::Type::tile || result.sequence != offset / 64 + 2) return false;
        }
        return true;
    };
    if (!send_icon()) return false;
    const auto committed = protocol.consume(commit, nonce);
    if (wrong_crc) {
        return committed.type == ProfilePageProtocol::Type::invalid;
    }
    if (committed.type != ProfilePageProtocol::Type::commit || !protocol.occupied(0) || !protocol.has_icon(0) ||
        protocol.icon(0) != buffer.data() || protocol.occupied(1)) return false;

    if (protocol.consume(begin, nonce).type != ProfilePageProtocol::Type::begin ||
        protocol.consume(
            "DREAMPAD/1 TILE 0123456789abcdef0123456789abcdef abcdef0123456789abcdef0123456789 19 ABC123 IA60AB863",
            nonce).type != ProfilePageProtocol::Type::tile ||
        protocol.consume(
            "DREAMPAD/1 ICON_DATA 0123456789abcdef0123456789abcdef abcdef0123456789abcdef0123456789 19 0 ff",
            nonce).type != ProfilePageProtocol::Type::tile ||
        buffer[19 * ProfilePageProtocol::icon_bytes] != 0xff ||
        protocol.consume(commit, nonce).type != ProfilePageProtocol::Type::invalid) return false;

    if (protocol.consume(begin, nonce).type != ProfilePageProtocol::Type::begin ||
        protocol.consume(tile, nonce).type != ProfilePageProtocol::Type::tile) return false;
    return protocol.consume(
        "DREAMPAD/1 ICON_DATA 0123456789abcdef0123456789abcdef abcdef0123456789abcdef0123456789 0 1 00",
        nonce).type == ProfilePageProtocol::Type::invalid &&
        protocol.consume(commit, nonce).type == ProfilePageProtocol::Type::ignored;
}

static_assert(icon_transfer_checks_offsets_completeness_and_crc(false));
static_assert(icon_transfer_checks_offsets_completeness_and_crc(true));

constexpr bool bulk_and_reference_frames_are_bounded()
{
    constexpr std::string_view nonce = "0123456789abcdef0123456789abcdef";
    constexpr std::string_view begin =
        "DREAMPAD/1 PAGE_BEGIN 0123456789abcdef0123456789abcdef abcdef0123456789abcdef0123456789 0 1 434144 G";
    constexpr std::string_view tile =
        "DREAMPAD/1 TILE 0123456789abcdef0123456789abcdef abcdef0123456789abcdef0123456789 0 ABC123 I417B4100";
    constexpr std::string_view ref =
        "DREAMPAD/1 ICON_REF 0123456789abcdef0123456789abcdef abcdef0123456789abcdef0123456789 "
        "0 0123456789abcdef0123456789abcdef0123456789abcdef0123456789abcdef";
    constexpr std::string_view commit =
        "DREAMPAD/1 PAGE_COMMIT 0123456789abcdef0123456789abcdef abcdef0123456789abcdef0123456789";
    std::array<uint8_t, ProfilePageProtocol::icon_buffer_bytes> buffer{};
    ProfilePageProtocol protocol(buffer.data(), buffer.size());
    if (protocol.consume(begin, nonce).type != ProfilePageProtocol::Type::begin ||
        protocol.consume(tile, nonce).type != ProfilePageProtocol::Type::tile ||
        protocol.consume(ref, nonce).type != ProfilePageProtocol::Type::reference ||
        protocol.consume("DREAMPAD/1 ICON_BLOB 0123456789abcdef0123456789abcdef "
                         "abcdef0123456789abcdef0123456789 0 0 3", nonce).type != ProfilePageProtocol::Type::blob ||
        protocol.consume_blob(0).type != ProfilePageProtocol::Type::ignored ||
        protocol.consume_blob('\n').type != ProfilePageProtocol::Type::ignored ||
        protocol.consume_blob(255).type != ProfilePageProtocol::Type::tile ||
        buffer[0] != 0 || buffer[1] != '\n' || buffer[2] != 255 || protocol.reading_blob() ||
        protocol.consume(commit, nonce).type != ProfilePageProtocol::Type::invalid) return false;
    if (protocol.consume(begin, nonce).type != ProfilePageProtocol::Type::begin ||
        protocol.consume(tile, nonce).type != ProfilePageProtocol::Type::tile ||
        protocol.consume(ref, nonce).type != ProfilePageProtocol::Type::reference ||
        protocol.consume("DREAMPAD/1 ICON_BLOB 0123456789abcdef0123456789abcdef "
                         "abcdef0123456789abcdef0123456789 0 1 1024", nonce).type != ProfilePageProtocol::Type::invalid ||
        protocol.consume(commit, nonce).type != ProfilePageProtocol::Type::ignored) return false;
    if (protocol.consume(begin, nonce).type != ProfilePageProtocol::Type::begin ||
        protocol.consume(tile, nonce).type != ProfilePageProtocol::Type::tile ||
        protocol.consume("DREAMPAD/1 ICON_BLOB 0123456789abcdef0123456789abcdef "
                         "abcdef0123456789abcdef0123456789 0 0 1025", nonce).type != ProfilePageProtocol::Type::invalid)
        return false;
    if (protocol.consume(begin, nonce).type != ProfilePageProtocol::Type::begin ||
        protocol.consume(tile, nonce).type != ProfilePageProtocol::Type::tile ||
        protocol.consume("DREAMPAD/1 ICON_BLOB 0123456789abcdef0123456789abcdef "
                         "abcdef0123456789abcdef0123456789 0 0 3", nonce).type != ProfilePageProtocol::Type::blob)
        return false;
    protocol.consume_blob(1);
    protocol.abort();
    return !protocol.reading_blob() && protocol.consume_blob(2).type == ProfilePageProtocol::Type::ignored &&
        protocol.consume(commit, nonce).type == ProfilePageProtocol::Type::ignored;
}

constexpr bool cache_rejects_mismatches_and_evicts_least_recently_used()
{
    std::array<uint8_t, 4> storage{};
    IconCache cache;
    cache.initialize(storage.data(), 2, 2);
    IconCache::Digest a{}, b{}, c{};
    a[0] = 1;
    b[0] = 2;
    c[0] = 3;
    const uint8_t first[] = {1, 2}, second[] = {3, 4}, third[] = {5, 6};
    if (!cache.put(a, 10, first, sizeof(first)) || !cache.put(b, 20, second, sizeof(second))) return false;
    if (cache.find(a, 11, 2) || cache.find(a, 10, 1) || !cache.find(a, 10, 2) ||
        cache.find(a, 10, 2)[1] != 2) return false;
    if (!cache.put(c, 30, third, sizeof(third))) return false;
    if (cache.find(b, 20, 2) || !cache.find(a, 10, 2) || !cache.find(c, 30, 2) ||
        cache.find(c, 30, 2)[0] != 5) return false;
    return cache.put(b, 20, second, sizeof(second)) && !cache.find(a, 10, 2) &&
        cache.find(b, 20, 2)[1] == 4 && cache.find(c, 30, 2)[0] == 5;
}

constexpr bool cache_reuses_blocks_for_mixed_icon_sizes()
{
    std::array<uint8_t, 16> storage{};
    IconCache cache;
    cache.initialize(storage.data(), 4, 4);
    IconCache::Digest a{}, b{}, c{}, d{};
    a[0] = 1; b[0] = 2; c[0] = 3; d[0] = 4;
    const uint8_t small_a[] = {1, 2, 3, 4}, small_b[] = {5, 6, 7, 8};
    const uint8_t large[] = {9, 10, 11, 12, 13, 14, 15}, replacement[] = {16, 17, 18, 19};
    if (!cache.put(a, 1, small_a, sizeof(small_a)) || !cache.put(b, 2, small_b, sizeof(small_b)) ||
        !cache.put(c, 3, large, sizeof(large))) return false;
    if (!cache.find(a, 1, sizeof(small_a)) || !cache.find(c, 3, sizeof(large)) ||
        cache.find(c, 3, sizeof(large))[6] != 15) return false;
    if (!cache.put(d, 4, replacement, sizeof(replacement))) return false;
    return !cache.find(b, 2, sizeof(small_b)) && cache.find(a, 1, sizeof(small_a)) &&
        cache.find(c, 3, sizeof(large)) && cache.find(d, 4, sizeof(replacement))[3] == 19 &&
        !cache.put(a, 1, nullptr, 1) && !cache.put(a, 1, small_a, 0) &&
        !cache.put(a, 1, small_a, storage.size() + 1);
}

constexpr bool cache_reclaims_fragmented_lru_blocks()
{
    std::array<uint8_t, 16> storage{};
    IconCache cache;
    cache.initialize(storage.data(), 4, 4);
    IconCache::Digest a{}, b{}, c{}, d{}, e{};
    a[0] = 1; b[0] = 2; c[0] = 3; d[0] = 4; e[0] = 5;
    const uint8_t small[] = {1, 2, 3, 4}, large[] = {5, 6, 7, 8, 9};
    if (!cache.put(a, 1, small, sizeof(small)) || !cache.put(b, 2, small, sizeof(small)) ||
        !cache.put(c, 3, small, sizeof(small)) || !cache.put(d, 4, small, sizeof(small))) return false;
    if (!cache.find(b, 2, sizeof(small)) || !cache.find(d, 4, sizeof(small))) return false;
    if (!cache.put(e, 5, large, sizeof(large))) return false;
    return !cache.find(a, 1, sizeof(small)) && !cache.find(c, 3, sizeof(small)) &&
        !cache.find(b, 2, sizeof(small)) && cache.find(d, 4, sizeof(small)) &&
        cache.find(e, 5, sizeof(large))[4] == 9;
}

constexpr bool cache_handles_disabled_pool_and_distinct_sizes()
{
    std::array<uint8_t, 12> storage{};
    const uint8_t small[] = {1, 2, 3, 4};
    const uint8_t large[] = {5, 6, 7, 8, 9};
    IconCache::Digest digest{};
    IconCache cache;
    if (cache.put(digest, 1, small, sizeof(small)) || cache.find(digest, 1, sizeof(small))) return false;
    cache.initialize(storage.data(), 3, 4);
    if (!cache.put(digest, 1, small, sizeof(small)) || !cache.put(digest, 1, large, sizeof(large)) ||
        !cache.put(digest, 1, small, sizeof(small))) return false;
    return cache.find(digest, 1, sizeof(small))[3] == 4 &&
        cache.find(digest, 1, sizeof(large))[4] == 9;
}

constexpr bool cache_fits_real_grid_and_home_sizes()
{
    constexpr std::size_t grid_bytes =
        ProfilePageProtocol::grid_icon_width * ProfilePageProtocol::grid_icon_height * 2;
    std::array<uint8_t, grid_bytes * 3> storage{};
    std::array<uint8_t, grid_bytes> grid{};
    std::array<uint8_t, ProfilePageProtocol::icon_bytes> home{};
    grid.back() = 0x37;
    home.back() = 0x73;
    IconCache::Digest a{}, b{};
    b[0] = 1;
    IconCache cache;
    cache.initialize(storage.data(), 3, grid_bytes);
    return cache.put(a, 1, grid.data(), grid.size()) && cache.put(b, 2, home.data(), home.size()) &&
        cache.find(a, 1, grid.size())[grid.size() - 1] == 0x37 &&
        cache.find(b, 2, home.size())[home.size() - 1] == 0x73;
}

static_assert(bulk_and_reference_frames_are_bounded());
static_assert(cache_rejects_mismatches_and_evicts_least_recently_used());
static_assert(cache_reuses_blocks_for_mixed_icon_sizes());
static_assert(cache_reclaims_fragmented_lru_blocks());
static_assert(cache_handles_disabled_pool_and_distinct_sizes());
static_assert(cache_fits_real_grid_and_home_sizes());

constexpr bool cached_icon_copy_stays_within_slot(bool home)
{
    constexpr std::string_view nonce = "0123456789abcdef0123456789abcdef";
    std::array<uint8_t, ProfilePageProtocol::icon_buffer_bytes> buffer{};
    std::array<uint8_t, ProfilePageProtocol::icon_bytes> pixels{};
    ProfilePageProtocol page(buffer.data(), buffer.size());
    const auto begin = home
        ? "DREAMPAD/1 PAGE_BEGIN 0123456789abcdef0123456789abcdef abcdef0123456789abcdef0123456789 0 1 434144 H"
        : "DREAMPAD/1 PAGE_BEGIN 0123456789abcdef0123456789abcdef abcdef0123456789abcdef0123456789 0 1 434144 G";
    const auto icon = home
        ? "DREAMPAD/1 ICON_TILE 0123456789abcdef0123456789abcdef abcdef0123456789abcdef0123456789 "
          "9 ABC123 417B4100 0123456789abcdef0123456789abcdef0123456789abcdef0123456789abcdef"
        : "DREAMPAD/1 ICON_TILE 0123456789abcdef0123456789abcdef abcdef0123456789abcdef0123456789 "
          "19 ABC123 417B4100 0123456789abcdef0123456789abcdef0123456789abcdef0123456789abcdef";
    const std::size_t slot = home ? 9 : 19;
    if (page.consume(begin, nonce).type != ProfilePageProtocol::Type::begin ||
        page.consume(icon, nonce).type != ProfilePageProtocol::Type::reference) return false;
    pixels[0] = 0x31;
    pixels[page.current_icon_bytes() - 1] = 0x73;
    buffer[slot * ProfilePageProtocol::icon_bytes - 1] = 0x5a;
    if (!home) buffer[slot * ProfilePageProtocol::icon_bytes + page.current_icon_bytes()] = 0x5a;
    page.use_cached_icon(slot, pixels.data());
    return page.icon(slot)[0] == 0x31 && page.icon(slot)[page.current_icon_bytes() - 1] == 0x73 &&
        buffer[slot * ProfilePageProtocol::icon_bytes - 1] == 0x5a &&
        (home || buffer[slot * ProfilePageProtocol::icon_bytes + page.current_icon_bytes()] == 0x5a) &&
        page.icon_complete(slot) && page.icon_verified(slot);
}

static_assert(cached_icon_copy_stays_within_slot(false));
static_assert(cached_icon_copy_stays_within_slot(true));

constexpr bool compact_reference_validates_and_preserves_page_state()
{
    constexpr std::string_view nonce = "0123456789abcdef0123456789abcdef";
    constexpr std::string_view begin =
        "DREAMPAD/1 PAGE_BEGIN 0123456789abcdef0123456789abcdef abcdef0123456789abcdef0123456789 0 1 434144 G";
    constexpr std::string_view compact =
        "DREAMPAD/1 ICON_TILE 0123456789abcdef0123456789abcdef abcdef0123456789abcdef0123456789 "
        "0 ABC123 417B4100 0123456789abcdef0123456789abcdef0123456789abcdef0123456789abcdef";
    constexpr std::string_view invalid =
        "DREAMPAD/1 ICON_TILE 0123456789abcdef0123456789abcdef abcdef0123456789abcdef0123456789 "
        "0 ABC123 417B4100 0123456789abcdef0123456789abcdef0123456789abcdef0123456789abcdeg";
    std::array<uint8_t, ProfilePageProtocol::icon_buffer_bytes> buffer{};
    ProfilePageProtocol protocol(buffer.data(), buffer.size());
    if (protocol.consume(begin, nonce).type != ProfilePageProtocol::Type::begin ||
        protocol.consume(compact, "00000000000000000000000000000000").type != ProfilePageProtocol::Type::ignored)
        return false;
    const auto reference = protocol.consume(compact, nonce);
    if (reference.type != ProfilePageProtocol::Type::reference || reference.sequence != 1 ||
        reference.slot != 0 || !protocol.occupied(0) || !protocol.has_icon(0) ||
        !protocol.has_digest(0) || protocol.color(0) != 0xabc123 ||
        protocol.expected_crc(0) != 0x417b4100 || protocol.digest(0)[0] != 0x01 ||
        protocol.digest(0)[31] != 0xef) return false;
    if (protocol.consume(compact, nonce).type != ProfilePageProtocol::Type::invalid || protocol.active())
        return false;
    if (protocol.consume(begin, nonce).type != ProfilePageProtocol::Type::begin ||
        protocol.consume(invalid, nonce).type != ProfilePageProtocol::Type::invalid || protocol.active())
        return false;
    return protocol.consume("DREAMPAD/1 PAGE_COMMIT 0123456789abcdef0123456789abcdef "
                            "abcdef0123456789abcdef0123456789", nonce).type == ProfilePageProtocol::Type::ignored;
}
static_assert(compact_reference_validates_and_preserves_page_state());

constexpr bool clock_tile_is_distinct_from_text()
{
    constexpr std::string_view nonce = "0123456789abcdef0123456789abcdef";
    ProfilePageProtocol protocol;
    if (protocol.consume("DREAMPAD/1 PAGE_BEGIN 0123456789abcdef0123456789abcdef "
                         "abcdef0123456789abcdef0123456789 0 1 486f6d65 G", nonce).type !=
        ProfilePageProtocol::Type::begin ||
        protocol.consume("DREAMPAD/1 TILE 0123456789abcdef0123456789abcdef "
                         "abcdef0123456789abcdef0123456789 0 3E4C80 C", nonce).type !=
        ProfilePageProtocol::Type::tile ||
        protocol.consume("DREAMPAD/1 PAGE_COMMIT 0123456789abcdef0123456789abcdef "
                         "abcdef0123456789abcdef0123456789", nonce).type != ProfilePageProtocol::Type::commit)
        return false;
    return protocol.has_clock(0) && protocol.occupied(0) && !protocol.has_icon(0);
}

static_assert(clock_tile_is_distinct_from_text());

constexpr bool bulk_icon_requires_crc_and_digest_verification(bool verified, bool correct_crc, bool compact = false)
{
    constexpr std::string_view nonce = "0123456789abcdef0123456789abcdef";
    std::array<uint8_t, ProfilePageProtocol::icon_buffer_bytes> buffer{};
    ProfilePageProtocol protocol(buffer.data(), buffer.size());
    if (protocol.consume("DREAMPAD/1 PAGE_BEGIN 0123456789abcdef0123456789abcdef "
                         "abcdef0123456789abcdef0123456789 0 1 434144 G", nonce).type != ProfilePageProtocol::Type::begin)
        return false;
    if (compact) {
        if (protocol.consume(correct_crc
            ? "DREAMPAD/1 ICON_TILE 0123456789abcdef0123456789abcdef abcdef0123456789abcdef0123456789 "
              "0 ABC123 A60AB863 0000000000000000000000000000000000000000000000000000000000000000"
            : "DREAMPAD/1 ICON_TILE 0123456789abcdef0123456789abcdef abcdef0123456789abcdef0123456789 "
              "0 ABC123 A60AB862 0000000000000000000000000000000000000000000000000000000000000000",
            nonce).type != ProfilePageProtocol::Type::reference) return false;
    } else if (protocol.consume(correct_crc
            ? "DREAMPAD/1 TILE 0123456789abcdef0123456789abcdef abcdef0123456789abcdef0123456789 0 ABC123 IA60AB863"
            : "DREAMPAD/1 TILE 0123456789abcdef0123456789abcdef abcdef0123456789abcdef0123456789 0 ABC123 IA60AB862",
            nonce).type != ProfilePageProtocol::Type::tile ||
        protocol.consume("DREAMPAD/1 ICON_REF 0123456789abcdef0123456789abcdef abcdef0123456789abcdef0123456789 "
                         "0 0000000000000000000000000000000000000000000000000000000000000000", nonce).type !=
            ProfilePageProtocol::Type::reference) return false;
    for (std::size_t offset = 0; offset < protocol.current_icon_bytes(); offset += 1024) {
        std::array<char, 128> frame{};
        constexpr std::string_view prefix =
            "DREAMPAD/1 ICON_BLOB 0123456789abcdef0123456789abcdef abcdef0123456789abcdef0123456789 0 ";
        std::size_t length = 0;
        for (char ch : prefix) frame[length++] = ch;
        std::array<char, 5> digits{};
        std::size_t count = 0, number = offset;
        do {
            digits[count++] = static_cast<char>('0' + number % 10);
            number /= 10;
        } while (number);
        while (count) frame[length++] = digits[--count];
        const auto size = offset + 1024 <= protocol.current_icon_bytes() ? 1024u : 320u;
        for (char ch : size == 1024 ? std::string_view(" 1024") : std::string_view(" 320")) frame[length++] = ch;
        if (protocol.consume(std::string_view(frame.data(), length), nonce).type != ProfilePageProtocol::Type::blob)
            return false;
        for (std::size_t i = 0; i < size; ++i) {
            const auto result = protocol.consume_blob(0);
            if (result.type != (i + 1 == size ? ProfilePageProtocol::Type::tile : ProfilePageProtocol::Type::ignored))
                return false;
        }
    }
    if (!protocol.icon_complete(0) || protocol.icon_crc_ok(0) != correct_crc) return false;
    IconCache::Digest digest{};
    if (!verified) digest[0] = 1;
    if (protocol.verify_icon(0, digest) != (verified && correct_crc)) return false;
    const auto commit = protocol.consume("DREAMPAD/1 PAGE_COMMIT 0123456789abcdef0123456789abcdef "
                                         "abcdef0123456789abcdef0123456789", nonce);
    return commit.type == (verified && correct_crc ? ProfilePageProtocol::Type::commit : ProfilePageProtocol::Type::invalid);
}

static_assert(bulk_icon_requires_crc_and_digest_verification(true, true));
static_assert(bulk_icon_requires_crc_and_digest_verification(false, true));
static_assert(bulk_icon_requires_crc_and_digest_verification(true, false));
static_assert(bulk_icon_requires_crc_and_digest_verification(true, true, true));
static_assert(bulk_icon_requires_crc_and_digest_verification(false, true, true));
static_assert(bulk_icon_requires_crc_and_digest_verification(true, false, true));
