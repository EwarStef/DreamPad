#define DREAMPAD_EXPERIMENTAL_LOCAL_CACHE 1
#include "../src/cache_pin_protocol.hpp"
#include "../src/local_cache_status.hpp"

constexpr bool local_cache_routes_test()
{
    using cache_pin_protocol::Type;
    constexpr std::string_view nonce = "aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa";
    constexpr std::string_view displayed = "cccccccccccccccccccccccccccccccc";
    constexpr std::string_view key = "dddddddddddddddddddddddddddddddddddddddddddddddddddddddddddddddd";
    PageCache cache;
    cache_pin_protocol::Protocol protocol;
    if (protocol.consume(
            "DREAMPAD/1 CACHE_PIN_BEGIN aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa bbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbb "
            "cccccccccccccccccccccccccccccccc 1 1 3 "
            "dddddddddddddddddddddddddddddddddddddddddddddddddddddddddddddddd",
            nonce, displayed, cache, key).type != Type::next) return false;
    if (protocol.consume(
            "DREAMPAD/1 CACHE_PIN_KEY aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa bbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbb 0 "
            "dddddddddddddddddddddddddddddddddddddddddddddddddddddddddddddddd",
            nonce, displayed, cache).type != Type::next) return false;
    if (protocol.consume(
            "DREAMPAD/1 CACHE_PIN_ROUTE aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa bbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbb "
            "1 tile19 - dddddddddddddddddddddddddddddddddddddddddddddddddddddddddddddddd",
            nonce, displayed, cache).type != Type::next) return false;
    if (protocol.consume(
            "DREAMPAD/1 CACHE_PIN_ROUTE aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa bbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbb "
            "2 page9999 eeeeeeeeeeeeeeeeeeeeeeeeeeeeeeee dddddddddddddddddddddddddddddddddddddddddddddddddddddddddddddddd",
            nonce, displayed, cache).type != Type::next) return false;
    if (protocol.consume(
            "DREAMPAD/1 CACHE_PIN_ROUTE aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa bbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbb "
            "3 prof9999 eeeeeeeeeeeeeeeeeeeeeeeeeeeeeeee dddddddddddddddddddddddddddddddddddddddddddddddddddddddddddddddd",
            nonce, displayed, cache).type != Type::next) return false;
    if (protocol.consume(
            "DREAMPAD/1 CACHE_PIN_COMMIT aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa bbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbb 1",
        nonce, displayed, cache).type != Type::committed) return false;
    local_cache_status::History history;
    history.record(protocol, key, 2);
    history.record(protocol, key, 2);
    if (history.entry(0).list() != "tile19,page9999,prof9999" || history.entry(0).page_index != 2 ||
        history.entry(1).key() != "-") return false;
    history.record(protocol, "eeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeee", 3);
    if (history.entry(1).key() != key) return false;
    if (protocol.hint(displayed, "tile19", "-") != key ||
        protocol.hint(displayed, "page9999", "eeeeeeeeeeeeeeeeeeeeeeeeeeeeeeee") != key ||
        protocol.hint(displayed, "prof9999", "eeeeeeeeeeeeeeeeeeeeeeeeeeeeeeee") != key ||
        !protocol.hint(displayed, "page9999", "-").empty() ||
        !protocol.hint(displayed, "page9999", "ffffffffffffffffffffffffffffffff").empty() ||
        !protocol.hint(displayed, "tile20", "-").empty() ||
        !protocol.hint(nonce, "tile19", "-").empty()) return false;
    return protocol.consume(
               "DREAMPAD/1 CACHE_PIN_BEGIN aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa bbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbb "
               "cccccccccccccccccccccccccccccccc 2 1 0 "
               "dddddddddddddddddddddddddddddddddddddddddddddddddddddddddddddddd",
               nonce, displayed, cache,
               "eeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeee").type == Type::invalid &&
           protocol.hint(displayed, "tile19", "-").empty();
}

static_assert(local_cache_routes_test());

constexpr bool local_routes_require_displayed_key()
{
    using cache_pin_protocol::Type;
    constexpr std::string_view nonce = "aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa";
    constexpr std::string_view displayed = "cccccccccccccccccccccccccccccccc";
    constexpr std::string_view source = "dddddddddddddddddddddddddddddddddddddddddddddddddddddddddddddddd";
    constexpr std::string_view other = "eeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeee";
    constexpr std::string_view begin =
        "DREAMPAD/1 CACHE_PIN_BEGIN aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa bbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbb "
        "cccccccccccccccccccccccccccccccc 1 1 0 "
        "dddddddddddddddddddddddddddddddddddddddddddddddddddddddddddddddd";
    PageCache cache;
    cache_pin_protocol::Protocol protocol;
    return protocol.consume(begin, nonce, displayed, cache).type == Type::invalid &&
           protocol.consume(begin, nonce, displayed, cache, other).type == Type::invalid &&
           protocol.consume(begin, nonce, displayed, cache, source).type == Type::next;
}

static_assert(local_routes_require_displayed_key());

constexpr bool invalid_route_rejected(std::string_view route)
{
    constexpr std::string_view nonce = "aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa";
    constexpr std::string_view displayed = "cccccccccccccccccccccccccccccccc";
    constexpr std::string_view key = "dddddddddddddddddddddddddddddddddddddddddddddddddddddddddddddddd";
    PageCache cache;
    cache_pin_protocol::Protocol protocol;
    if (protocol.consume(
            "DREAMPAD/1 CACHE_PIN_BEGIN aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa bbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbb "
            "cccccccccccccccccccccccccccccccc 1 1 1 "
            "dddddddddddddddddddddddddddddddddddddddddddddddddddddddddddddddd",
            nonce, displayed, cache, key).type != cache_pin_protocol::Type::next) return false;
    if (protocol.consume(
            "DREAMPAD/1 CACHE_PIN_KEY aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa bbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbb 0 "
            "dddddddddddddddddddddddddddddddddddddddddddddddddddddddddddddddd",
            nonce, displayed, cache).type != cache_pin_protocol::Type::next) return false;
    return protocol.consume(route, nonce, displayed, cache).type == cache_pin_protocol::Type::invalid;
}

#define ROUTE(action) "DREAMPAD/1 CACHE_PIN_ROUTE aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa " \
    "bbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbb 1 " action " - " \
    "dddddddddddddddddddddddddddddddddddddddddddddddddddddddddddddddd"
static_assert(invalid_route_rejected(ROUTE("tile20")));
static_assert(invalid_route_rejected(ROUTE("tile00")));
static_assert(invalid_route_rejected(ROUTE("page10000")));
static_assert(invalid_route_rejected(ROUTE("page01")));
static_assert(invalid_route_rejected(ROUTE("page")));
static_assert(invalid_route_rejected(ROUTE("page1")));
static_assert(invalid_route_rejected(ROUTE("prof10000")));
static_assert(invalid_route_rejected(ROUTE("prof01")));
static_assert(invalid_route_rejected(ROUTE("prof1")));
#undef ROUTE

constexpr bool local_route_capacity_test()
{
    constexpr std::string_view nonce = "aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa";
    constexpr std::string_view displayed = "cccccccccccccccccccccccccccccccc";
    constexpr std::string_view key = "dddddddddddddddddddddddddddddddddddddddddddddddddddddddddddddddd";
    PageCache cache;
    cache_pin_protocol::Protocol protocol;
    if (protocol.consume(
            "DREAMPAD/1 CACHE_PIN_BEGIN aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa bbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbb "
            "cccccccccccccccccccccccccccccccc 1 1 38 "
            "dddddddddddddddddddddddddddddddddddddddddddddddddddddddddddddddd",
            nonce, displayed, cache, key).type != cache_pin_protocol::Type::invalid) return false;
    return protocol.consume(
            "DREAMPAD/1 CACHE_PIN_BEGIN aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa bbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbb "
            "cccccccccccccccccccccccccccccccc 1 1 37 "
            "dddddddddddddddddddddddddddddddddddddddddddddddddddddddddddddddd",
            nonce, displayed, cache, key).type == cache_pin_protocol::Type::next;
}

static_assert(local_route_capacity_test());
