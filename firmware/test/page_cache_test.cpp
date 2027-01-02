#include "../src/page_cache.hpp"
#include "../src/cache_pin_protocol.hpp"
#include "../src/footer_press_guard.hpp"
#include "../src/footer_revision_mode.hpp"

#include <cassert>
#include <string>

constexpr bool adaptive_cache_protocol()
{
    constexpr std::string_view nonce = "0123456789abcdef0123456789abcdef";
    constexpr std::string_view transfer = "abcdef0123456789abcdef0123456789";
    constexpr std::string_view key = "aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa";
    PageCache::Request request{};
    if (!PageCache::parse_request(
            "DREAMPAD/1 PAGE_PREFETCH 0123456789abcdef0123456789abcdef "
            "abcdef0123456789abcdef0123456789 aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa",
            nonce, request, true) ||
        request.transfer != transfer || request.key != key) return false;
    if (PageCache::parse_request(
            "DREAMPAD/1 PAGE_PREFETCH 0123456789abcdef0123456789abcdef "
            "abcdef0123456789abcdef0123456789 aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa",
            nonce, request)) return false;

    ProfilePageProtocol page;
    if (page.consume("DREAMPAD/1 PAGE_BEGIN 0123456789abcdef0123456789abcdef "
                     "abcdef0123456789abcdef0123456789 0 1 434144 G", nonce).type !=
        ProfilePageProtocol::Type::begin) return false;
    if (page.consume("DREAMPAD/1 PAGE_COMMIT 0123456789abcdef0123456789abcdef "
                     "abcdef0123456789abcdef0123456789", nonce).type !=
        ProfilePageProtocol::Type::commit) return false;
    if (!page.set_cached_position(2, 4) || page.page_index() != 2 || page.page_count() != 4 ||
        page.set_cached_position(4, 4) || page.set_cached_position(0, 0) ||
        page.set_cached_position(0, 10001) || page.page_index() != 2 || page.page_count() != 4)
        return false;
    PageCache cache;
    std::array<std::array<char, 64>, PageCache::capacity> keys{};
    std::array<std::string_view, PageCache::capacity> pins{};
    for (std::size_t i = 0; i < keys.size(); ++i) {
        keys[i].fill('0');
        keys[i][0] = "0123456789ab"[i];
        pins[i] = {keys[i].data(), keys[i].size()};
        if (!cache.remember(pins[i], page)) return false;
    }
    if (!cache.set_pinned(pins, pins.size()) || cache.remember(key, page)) return false;
    auto invalid_pins = pins;
    invalid_pins[1] = invalid_pins[0];
    if (cache.set_pinned(invalid_pins, invalid_pins.size()) || cache.remember(key, page)) return false;
    if (!cache.remember(pins[0], page) || !cache.set_pinned(pins, 0) || !cache.remember(key, page)) return false;

    cache_pin_protocol::Protocol protocol;
    if (protocol.consume(
            "DREAMPAD/1 CACHE_PIN_BEGIN 0123456789abcdef0123456789abcdef "
            "abcdef0123456789abcdef0123456789 abcdef0123456789abcdef0123456789 1 1",
            nonce, transfer, cache).type != cache_pin_protocol::Type::next) return false;
    if (protocol.consume(
            "DREAMPAD/1 CACHE_PIN_KEY 0123456789abcdef0123456789abcdef "
            "abcdef0123456789abcdef0123456789 0 aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa",
            nonce, transfer, cache).type != cache_pin_protocol::Type::next) return false;
    constexpr std::string_view commit =
        "DREAMPAD/1 CACHE_PIN_COMMIT 0123456789abcdef0123456789abcdef abcdef0123456789abcdef0123456789 1";
    if (protocol.consume(commit, nonce, transfer, cache).type != cache_pin_protocol::Type::committed) return false;
    if (protocol.consume(commit, nonce, transfer, cache).type != cache_pin_protocol::Type::committed) return false;
    if (!protocol.clear_pins(cache) ||
        protocol.consume(commit, nonce, transfer, cache).type != cache_pin_protocol::Type::ignored) return false;
    if (protocol.consume(
            "DREAMPAD/1 CACHE_PIN_BEGIN 0123456789abcdef0123456789abcdef "
            "abcdef0123456789abcdef0123456789 abcdef0123456789abcdef0123456789 1 1",
            nonce, transfer, cache).type != cache_pin_protocol::Type::invalid) return false;
    if (!protocol.reset_session(cache)) return false;

    cache_pin_protocol::Protocol hinted;
    constexpr std::string_view target_key =
        "bbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbb";
    constexpr std::string_view footer_revision = "dddddddddddddddddddddddddddddddd";
    if (hinted.consume(
            "DREAMPAD/1 CACHE_PIN_BEGIN 0123456789abcdef0123456789abcdef "
            "abcdef0123456789abcdef0123456789 abcdef0123456789abcdef0123456789 2 2 2 "
            "aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa",
            nonce, transfer, cache).type != cache_pin_protocol::Type::next) return false;
    if (hinted.consume(
            "DREAMPAD/1 CACHE_PIN_KEY 0123456789abcdef0123456789abcdef "
            "abcdef0123456789abcdef0123456789 0 "
            "aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa",
            nonce, transfer, cache).type != cache_pin_protocol::Type::next) return false;
    if (hinted.consume(
            "DREAMPAD/1 CACHE_PIN_KEY 0123456789abcdef0123456789abcdef "
            "abcdef0123456789abcdef0123456789 1 "
            "bbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbb",
            nonce, transfer, cache).type != cache_pin_protocol::Type::next) return false;
    if (hinted.consume(
            "DREAMPAD/1 CACHE_PIN_ROUTE 0123456789abcdef0123456789abcdef "
            "abcdef0123456789abcdef0123456789 2 next - "
            "bbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbb",
            nonce, transfer, cache).type != cache_pin_protocol::Type::next) return false;
    if (hinted.consume(
            "DREAMPAD/1 CACHE_PIN_ROUTE 0123456789abcdef0123456789abcdef "
            "abcdef0123456789abcdef0123456789 3 footer0 dddddddddddddddddddddddddddddddd "
            "bbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbb",
            nonce, transfer, cache).type != cache_pin_protocol::Type::next) return false;
    if (hinted.consume(
            "DREAMPAD/1 CACHE_PIN_COMMIT 0123456789abcdef0123456789abcdef "
            "abcdef0123456789abcdef0123456789 2",
            nonce, transfer, cache).sequence != 4) return false;
    if (hinted.hint(transfer, "next", "-") != target_key ||
        hinted.hint(transfer, "footer0", footer_revision) != target_key ||
        !hinted.hint(transfer, "footer0", "eeeeeeeeeeeeeeeeeeeeeeeeeeeeeeee").empty() ||
        !hinted.hint("ffffffffffffffffffffffffffffffff", "next", "-").empty()) return false;
    hinted.invalidate_hints();
    if (!hinted.hint(transfer, "next", "-").empty()) return false;

    footer_revision_mode::Negotiation mode;
    if (!mode.negotiate("DREAMPAD/1 FOOTER_MODE 0123456789abcdef0123456789abcdef 2", nonce) ||
        !mode.enabled()) return false;
    mode.reset();
    if (mode.negotiate("DREAMPAD/1 FOOTER_MODE ffffffffffffffffffffffffffffffff 2", nonce) ||
        mode.enabled()) return false;
    footer_press_guard::Guard guard;
    footer_press_guard::Press press{};
    if (!guard.press(transfer, nonce, 0) || guard.release(nonce, nonce, 0, press)) return false;
    if (!guard.press(transfer, nonce, 0) || guard.release(transfer, transfer, 0, press)) return false;
    if (!guard.press(transfer, nonce, 0)) return false;
    guard.cancel();
    if (guard.release(transfer, nonce, 0, press)) return false;
    if (!guard.press(transfer, nonce, 1) || !guard.release(transfer, nonce, 1, press) ||
        press.slot != 1 || guard.release(transfer, nonce, 1, press)) return false;
    return true;
}

static_assert(adaptive_cache_protocol());

int main()
{
    constexpr std::string_view nonce = "0123456789abcdef0123456789abcdef";
    constexpr std::string_view transfer = "abcdef0123456789abcdef0123456789";
    const std::string key(64, 'a');
    PageCache::Request request{};
    const std::string line = "DREAMPAD/1 PAGE_LOAD " + std::string(nonce) + " " + std::string(transfer) + " " + key;
    assert(PageCache::parse_request(line, nonce, request));
    assert(request.transfer == transfer && request.key == key);
    assert(!PageCache::parse_request(line + "x", nonce, request));
    assert(!PageCache::parse_request(line, "aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa", request));

    ProfilePageProtocol page;
    assert(page.consume("DREAMPAD/1 PAGE_BEGIN 0123456789abcdef0123456789abcdef "
                        "abcdef0123456789abcdef0123456789 0 1 434144 G", nonce).type ==
           ProfilePageProtocol::Type::begin);
    assert(page.consume("DREAMPAD/1 TILE 0123456789abcdef0123456789abcdef "
                        "abcdef0123456789abcdef0123456789 0 FFFFFF 53617665", nonce).type ==
           ProfilePageProtocol::Type::tile);
    PageCache cache;
    assert(!cache.remember(key, page));
    assert(page.consume("DREAMPAD/1 PAGE_COMMIT 0123456789abcdef0123456789abcdef "
                        "abcdef0123456789abcdef0123456789", nonce).type ==
           ProfilePageProtocol::Type::commit);
    assert(cache.remember(key, page));
    auto* cached = cache.find(key);
    assert(cached && std::string_view(cached->label(0)) == "Save");
    auto restored = *cached;
    assert(!restored.set_cached_transfer("invalid"));
    assert(restored.set_cached_transfer("aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa"));
    for (std::size_t i = 0; i < PageCache::capacity; ++i) {
        std::string other(64, '0');
        other[0] = "0123456789ab"[i];
        assert(cache.remember(other, page));
    }
    assert(cache.find(key) == nullptr);
}
