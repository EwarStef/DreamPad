#include "../src/bounce_timing_window.hpp"
#include "../src/diagnostic_dump_protocol.hpp"

#include <algorithm>
#include <array>
#include <cassert>
#include <cstring>
#include <limits>
#include <string_view>

constexpr bool timing_window_test()
{
    bounce_timing::Window window;
    window.record(100, 240);
    window.record(350, 720);
    window.record(500, 480);
    const auto first = window.take();
    if (first.first_us != 100 || first.last_us != 500 || first.max_gap_us != 250 ||
        first.max_cycles != 720 || first.calls != 3 || first.out_of_order != 0 ||
        window.calls != 0 || window.first_us != -1) return false;
    window.record(900, 120);
    window.record(800, 360);
    const auto second = window.take();
    return second.first_us == 900 && second.last_us == 800 && second.max_gap_us == 0 &&
           second.max_cycles == 360 && second.calls == 2 && second.out_of_order == 1;
}

constexpr bool timing_window_overflow_test()
{
    bounce_timing::Window window;
    window.calls = std::numeric_limits<uint32_t>::max();
    window.record(100, 10);
    return window.overflow && window.calls == std::numeric_limits<uint32_t>::max();
}

static_assert(timing_window_test());
static_assert(timing_window_overflow_test());

struct TestSnapshot {
    bounce_timing::Window live;
    bounce_timing::Window saved;

    bool capture() { saved = live.take(); return true; }
    void release() {}
    std::size_t count() const { return 1; }
    bool read(unsigned index, std::span<uint8_t> output, std::size_t& length) const
    {
        return index == 0 && bounce_timing::format(saved, 15, 240, output, length);
    }
};

int main()
{
    bounce_timing::Window window;
    window.record(100, 240);
    window.record(350, 720);
    std::array<uint8_t, 256> output{};
    std::size_t length = 0;
    assert(bounce_timing::format(window, 15, 240, output, length));
    const char* expected = "PAGE_DIAG bounce_window lines=15 calls=2 first_us=100 last_us=350"
                           " max_fill_cycles=720 cpu_mhz=240 max_gap_us=250 out_of_order=0 overflow=0";
    assert(length == std::strlen(expected));
    assert(std::strcmp(reinterpret_cast<const char*>(output.data()), expected) == 0);
    assert(!bounce_timing::format(window, 15, 240, std::span(output).first(10), length));
    window.first_us = std::numeric_limits<int64_t>::max();
    window.last_us = std::numeric_limits<int64_t>::max();
    window.max_gap_us = std::numeric_limits<uint64_t>::max();
    window.max_cycles = std::numeric_limits<uint32_t>::max();
    window.calls = std::numeric_limits<uint32_t>::max();
    window.out_of_order = std::numeric_limits<uint32_t>::max();
    window.overflow = true;
    assert(bounce_timing::format(window, 15, 240, output, length));
    assert(length < output.size());

    TestSnapshot snapshot;
    snapshot.live.record(100, 240);
    diagnostic_dump::Server server(snapshot);
    diagnostic_dump::Frame actual{}, expected_frame{};
    constexpr std::string_view id = "aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa";
    assert(server.handle("DREAMPAD/1 DUMP_OPEN aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa", 0, actual) ==
           diagnostic_dump::Reply::ready);
    assert(snapshot.live.calls == 0);
    snapshot.live.record(200, 480);
    assert(bounce_timing::format(snapshot.saved, 15, 240, output, length));
    assert(diagnostic_dump::encode_part(expected_frame, id, 0, 0, 1, std::span(output).first(length)));
    assert(server.handle("DREAMPAD/1 DUMP_GET aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa 0 0", 1, actual) ==
           diagnostic_dump::Reply::ready);
    assert(actual.size == expected_frame.size);
    assert(std::equal(actual.bytes.begin(), actual.bytes.begin() + actual.size, expected_frame.bytes.begin()));
    assert(snapshot.live.calls == 1);
}
