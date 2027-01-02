#include "../src/cached_page_restore.hpp"
#include "../src/page_cache.hpp"

constexpr bool restores_only_complete_cached_pages()
{
    constexpr std::string_view nonce = "0123456789abcdef0123456789abcdef";
    constexpr std::string_view source = "abcdef0123456789abcdef0123456789";
    constexpr std::string_view target = "fedcba9876543210fedcba9876543210";
    constexpr std::string_view key = "dddddddddddddddddddddddddddddddddddddddddddddddddddddddddddddddd";
    constexpr std::size_t grid_bytes = ProfilePageProtocol::grid_icon_width *
        ProfilePageProtocol::grid_icon_height * 2;
    std::array<uint8_t, ProfilePageProtocol::icon_buffer_bytes> staging_buffer{};
    std::array<uint8_t, grid_bytes> pixels{};
    std::array<uint8_t, grid_bytes> cache_storage{};
    pixels[0] = 0x31;
    pixels[grid_bytes - 1] = 0x73;
    ProfilePageProtocol staging(staging_buffer.data(), staging_buffer.size());
    if (staging.consume("DREAMPAD/1 PAGE_BEGIN 0123456789abcdef0123456789abcdef "
                        "abcdef0123456789abcdef0123456789 0 2 434144 G", nonce).type !=
            ProfilePageProtocol::Type::begin ||
        staging.consume("DREAMPAD/1 ICON_TILE 0123456789abcdef0123456789abcdef "
                        "abcdef0123456789abcdef0123456789 0 ABC123 417B4100 "
                        "0123456789abcdef0123456789abcdef0123456789abcdef0123456789abcdef", nonce).type !=
            ProfilePageProtocol::Type::reference)
        return false;
    const auto digest = staging.digest(0);
    staging.use_cached_icon(0, pixels.data());
    if (staging.consume("DREAMPAD/1 PAGE_COMMIT 0123456789abcdef0123456789abcdef "
                        "abcdef0123456789abcdef0123456789", nonce).type != ProfilePageProtocol::Type::commit)
        return false;
    PageCache pages;
    IconCache icons;
    icons.initialize(cache_storage.data(), 1, grid_bytes);
    if (!pages.remember(key, staging) || !icons.put(digest, 0x417b4100, pixels.data(), pixels.size()))
        return false;
    const auto find = [&](const ProfilePageProtocol& page, std::size_t slot) {
        return icons.find(page.digest(slot), page.expected_crc(slot), page.current_icon_bytes());
    };
    if (restore_cached_page_data(nullptr, staging, target, find) ||
        !restore_cached_page_data(pages.find(key), staging, target, find) ||
        staging.transfer_id() != target || staging.icon(0)[0] != 0x31 ||
        staging.icon(0)[grid_bytes - 1] != 0x73) return false;
    auto other = digest;
    other[0] ^= 0xff;
    if (!icons.put(other, 1, pixels.data(), pixels.size()) || icons.find(digest, 0x417b4100, grid_bytes))
        return false;
    if (restore_cached_page_data(pages.find(key), staging, target, find) || staging.transfer_id() != source)
        return false;
    const auto sd_fallback = [&](const ProfilePageProtocol&, std::size_t) { return pixels.data(); };
    return restore_cached_page_data(pages.find(key), staging, target, sd_fallback) &&
        staging.transfer_id() == target && staging.icon(0)[grid_bytes - 1] == 0x73;
}

static_assert(restores_only_complete_cached_pages());

constexpr bool page_cache_eviction_and_pins()
{
    constexpr char hex[] = "0123456789abcdef";
    std::array<std::array<char, 64>, PageCache::capacity + 1> keys{};
    for (std::size_t i = 0; i < keys.size(); ++i) {
        keys[i].fill('0');
        keys[i][63] = hex[i];
    }
    ProfilePageProtocol page;
    PageCache cache;
    for (std::size_t i = 0; i < PageCache::capacity; ++i) {
        if (!cache.remember({keys[i].data(), keys[i].size()}, page)) return false;
    }
    std::array<std::string_view, PageCache::capacity> pins{};
    pins[0] = {keys[0].data(), keys[0].size()};
    if (!cache.set_pinned(pins, 1) ||
        !cache.remember({keys[PageCache::capacity].data(), keys[0].size()}, page)) return false;
    return cache.find(pins[0]) &&
        !cache.find({keys[1].data(), keys[1].size()}) &&
        cache.find({keys[PageCache::capacity].data(), keys[0].size()});
}

static_assert(page_cache_eviction_and_pins());
