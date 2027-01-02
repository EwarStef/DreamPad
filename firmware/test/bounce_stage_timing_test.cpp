#include "../src/bounce_stage_timing.hpp"
#include "../src/diagnostic_dump_protocol.hpp"

#include <algorithm>
#include <array>
#include <cassert>
#include <cstring>
#include <limits>
#include <string>
#include <string_view>

constexpr bool aggregation_test()
{
    bounce_stage::Window live;
    live.record({100, {10, 240, 20, 400}, 0, 30720, 2, 2}, 1, 1, true);
    live.record({300, {40, 120, 50, 500}, 15360, 30720, 2, 10}, 1, 1, true);
    live.record({500, {5, 180, 4, 300}, 30720, 30720, 4, 4}, 0, 0, false);
    live.vsync(12, false);
    live.vsync(40, true);
    live.vsync(38, true);
    live.increment(live.completes);
    live.ownership(500, 0);
    live.ownership(600, 6);
    const auto saved = live.take();
    return saved.calls == 3 && !saved.overflow &&
        saved.stages[0].min == 5 && saved.stages[0].max == 40 && saved.stages[0].sum == 55 &&
        saved.stages[1].min == 120 && saved.stages[1].max == 240 && saved.stages[1].sum == 540 &&
        saved.phases[2].calls == 1 && saved.phases[7].calls == 1 && saved.phases[4].calls == 1 &&
        saved.worst[0].start_us == 300 && saved.worst[1].start_us == 100 &&
        saved.worst[2].start_us == 300 && saved.vsyncs == 3 && saved.completes == 1 &&
        saved.intervals == 2 && saved.min_fills == 38 && saved.max_fills == 40 &&
        saved.core_mask == 3 && saved.entry_level_mask == 3 && saved.task_calls == 1 &&
        saved.ownership_checks == 2 && saved.ownership_conflicts == 1 &&
        saved.last_conflict_us == 600 && saved.last_conflict_flags == 6 &&
        live.calls == 0 && live.worst[0].start_us == -1 && live.ownership_conflicts == 0 &&
        live.stages[1].min == std::numeric_limits<uint32_t>::max();
}

constexpr bool overflow_test()
{
    bounce_stage::Window window;
    window.calls = std::numeric_limits<uint32_t>::max();
    window.record({100, {1, 2, 3, 10}}, 1, 1, true);
    if (!window.overflow || window.calls != std::numeric_limits<uint32_t>::max() ||
        window.stages[1].sum != 0) return false;
    window = {};
    window.vsyncs = std::numeric_limits<uint32_t>::max();
    window.vsync(40, true);
    return window.overflow && window.vsyncs == std::numeric_limits<uint32_t>::max();
}

static_assert(aggregation_test());
static_assert(overflow_test());

struct TestSnapshot {
    bounce_stage::Window live;
    bounce_stage::Window saved;
    bool capture() { saved = live.take(); return true; }
    void release() {}
    std::size_t count() const { return bounce_stage::Window::record_count; }
    bool read(unsigned index, std::span<uint8_t> output, std::size_t& length) const
    {
        return bounce_stage::format(saved, index, 240, output, length);
    }
};

int main()
{
    using namespace bounce_stage;
    set_phase(Phase::render);
    const auto before = activity.load();
    {
        Scope sd(Phase::sd_read);
        assert(current_phase() == Phase::sd_read);
    }
    const auto after = activity.load();
    assert(current_phase() == Phase::render);
    assert((Sample{0, {}, 0, 0, before, after}.phase() == Phase::mixed));
    activity.store(std::numeric_limits<uint32_t>::max() - 7);
    set_phase(Phase::flush);
    assert(current_phase() == Phase::flush);

    Window window;
    std::array<uint8_t, 2048> output{};
    std::size_t length = 0;
    assert(format(window, 2, 240, output, length));
    constexpr auto empty = "PAGE_DIAG bounce_stage name=copy calls=0 min_cycles=0"
                           " sum_cycles=0 max_cycles=0 cpu_mhz=240";
    assert(std::strcmp(reinterpret_cast<const char*>(output.data()), empty) == 0);
    window.record({100, {10, 240, 20, 400}, 0, 30720, 2, 2}, 1, 1, true);
    assert(format(window, 2, 240, output, length));
    constexpr auto expected = "PAGE_DIAG bounce_stage name=copy calls=1 min_cycles=240"
                              " sum_cycles=240 max_cycles=240 cpu_mhz=240";
    assert(std::strcmp(reinterpret_cast<const char*>(output.data()), expected) == 0);
    assert(!format(window, 2, 240, std::span(output).first(10), length));
    assert(!format(window, Window::record_count, 240, output, length));

    TestSnapshot snapshot;
    snapshot.live.record({100, {10, 240, 20, 400}, 0, 30720, 2, 2}, 1, 1, true);
    snapshot.live.calls = std::numeric_limits<uint32_t>::max();
    snapshot.live.vsyncs = std::numeric_limits<uint32_t>::max();
    snapshot.live.last_conflict_us = std::numeric_limits<int64_t>::max();
    for (auto& stats : snapshot.live.stages) {
        stats = {std::numeric_limits<uint64_t>::max(), std::numeric_limits<uint32_t>::max(),
                 std::numeric_limits<uint32_t>::max()};
    }
    diagnostic_dump::Server server(snapshot);
    diagnostic_dump::Frame actual{}, expected_frame{};
    constexpr std::string_view id = "aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa";
    assert(server.handle("DREAMPAD/1 DUMP_OPEN aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa", 0, actual) ==
           diagnostic_dump::Reply::ready);
    assert(snapshot.live.calls == 0);
    snapshot.live.record({200, {1, 2, 3, 10}}, 1, 1, true);
    for (unsigned index = 0; index < snapshot.count(); ++index) {
        assert(snapshot.read(index, output, length));
        assert(length < output.size());
        const auto parts = (length + diagnostic_dump::max_part_bytes - 1) / diagnostic_dump::max_part_bytes;
        for (unsigned part = 0; part < parts; ++part) {
            const auto payload = std::span(output).first(length).subspan(
                part * diagnostic_dump::max_part_bytes,
                std::min(diagnostic_dump::max_part_bytes, length - part * diagnostic_dump::max_part_bytes));
            assert(diagnostic_dump::encode_part(expected_frame, id, index, part,
                                               static_cast<unsigned>(parts), payload));
            const auto request = "DREAMPAD/1 DUMP_GET " + std::string(id) + " " +
                std::to_string(index) + " " + std::to_string(part);
            assert(server.handle(request, 1, actual) == diagnostic_dump::Reply::ready);
            assert(actual.size == expected_frame.size);
            assert(std::equal(actual.bytes.begin(), actual.bytes.begin() + actual.size, expected_frame.bytes.begin()));
            assert(server.handle(request, 2, actual) == diagnostic_dump::Reply::ready);
            assert(actual.size == expected_frame.size);
            assert(std::equal(actual.bytes.begin(), actual.bytes.begin() + actual.size, expected_frame.bytes.begin()));
        }
    }
    assert(snapshot.live.calls == 1);
}
