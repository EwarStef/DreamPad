#include "../src/diagnostic_dump_protocol.hpp"

constexpr bool equal(const diagnostic_dump::Frame& a, const diagnostic_dump::Frame& b)
{
    if (a.size != b.size) return false;
    for (std::size_t i = 0; i < a.size; ++i)
        if (a.bytes[i] != b.bytes[i]) return false;
    return true;
}

struct TestSnapshot {
    unsigned captures = 0;
    unsigned releases = 0;
    bool fail = false;

    constexpr bool capture() { ++captures; return !fail; }
    constexpr void release() { ++releases; }
    constexpr std::size_t count() const { return 2; }
    constexpr bool read(unsigned index, std::span<uint8_t> buffer, std::size_t& size)
    {
        size = index ? 300 : 3;
        if (index >= count() || size > buffer.size()) return false;
        for (std::size_t i = 0; i < size; ++i) buffer[i] = index ? 'x' : 'a';
        return true;
    }
};

constexpr bool protocol_test()
{
    using namespace diagnostic_dump;
    constexpr std::string_view id = "aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa";
    constexpr std::string_view other = "bbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbb";
    constexpr std::string_view open = "DREAMPAD/1 DUMP_OPEN aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa";
    constexpr std::string_view get = "DREAMPAD/1 DUMP_GET aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa 1 1";
    constexpr std::string_view finish = "DREAMPAD/1 DUMP_FINISH aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa";
    constexpr std::string_view other_open = "DREAMPAD/1 DUMP_OPEN bbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbb";
    TestSnapshot snapshot{};
    Server server(snapshot);
    Frame actual{}, expected{};
    if (server.handle(open, 0, actual) != Reply::ready || snapshot.captures != 1 ||
        !encode_meta(expected, id, 2) || !equal(actual, expected)) return false;
    if (server.handle(open, 1, actual) != Reply::ready || snapshot.captures != 1) return false;
    if (server.handle(other_open, 2, actual) != Reply::ready ||
        !encode_error(expected, other, "open", "busy") || !equal(actual, expected)) return false;
    std::array<uint8_t, 44> tail{};
    for (auto& value : tail) value = 'x';
    if (server.handle(get, 3, actual) != Reply::ready ||
        !encode_part(expected, id, 1, 1, 2, tail) || !equal(actual, expected)) return false;
    if (server.handle(get, 4, actual) != Reply::ready || !equal(actual, expected)) return false;
    if (server.handle(finish, 5, actual) != Reply::ready ||
        !encode_end(expected, id) || !equal(actual, expected)) return false;
    if (server.handle(finish, 6, actual) != Reply::ready || !equal(actual, expected)) return false;
    if (server.handle(get, 7, actual) != Reply::ready ||
        !encode_part(expected, id, 1, 1, 2, tail) || !equal(actual, expected)) return false;
    if (server.handle(other_open, 8, actual) != Reply::ready || snapshot.captures != 2 ||
        snapshot.releases != 1) return false;
    server.expire(30008);
    if (snapshot.releases != 2 || server.handle(get, 30009, actual) != Reply::ready ||
        !encode_error(expected, id, "get", "expired", 1, 1) || !equal(actual, expected)) return false;
    snapshot.fail = true;
    if (server.handle(open, 30010, actual) != Reply::ready ||
        !encode_error(expected, id, "open", "no-memory") || !equal(actual, expected)) return false;
    return parse_request("DREAMPAD/1 DUMP_GET aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa 01 0").kind ==
               RequestKind::invalid &&
           parse_request("DREAMPAD/1 DUMP_GET aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa 512 0").kind ==
               RequestKind::invalid &&
           parse_request("DREAMPAD/1 PING anything").kind == RequestKind::other;
}

constexpr bool pending_request_test()
{
    using namespace diagnostic_dump;
    constexpr std::string_view open = "DREAMPAD/1 DUMP_OPEN aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa";
    constexpr std::string_view get = "DREAMPAD/1 DUMP_GET aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa 0 0";
    PendingRequest pending;
    if (pending.add("not a command") != Enqueue::invalid ||
        pending.add(open) != Enqueue::accepted || pending.value() != open ||
        pending.add(open) != Enqueue::duplicate || pending.add(get) != Enqueue::busy ||
        pending.value() != open) return false;
    pending.clear();
    return pending.value().empty() && pending.add(get) == Enqueue::accepted && pending.value() == get;
}

static_assert(protocol_test());
static_assert(pending_request_test());
