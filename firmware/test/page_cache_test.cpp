#include "../src/page_cache.hpp"

#include <cassert>
#include <string>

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
