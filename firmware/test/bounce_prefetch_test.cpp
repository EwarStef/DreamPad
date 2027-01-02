#include "../src/bounce_prefetch.hpp"
#include "../src/diagnostic_dump_protocol.hpp"

#include <algorithm>
#include <array>
#include <cassert>
#include <limits>
#include <string>
#include <string_view>

constexpr bool range_test()
{
    using namespace bounce_prefetch;
    const auto aligned = next_range(0x1000, 1228800, 0, 30720, 64, 32768);
    const auto unaligned = next_range(0x1010, 1228800, 0, 30720, 64, 32768);
    return aligned.outcome == Outcome::ready && aligned.address == 0x8800 && aligned.bytes == 30720 &&
        unaligned.outcome == Outcome::ready && unaligned.address == 0x8840 && unaligned.bytes == 30656 &&
        next_range(0x1000, 1228800, 599040, 30720, 64, 32768).outcome == Outcome::boundary &&
        next_range(0x1000, 1228800, 614400, 30720, 64, 32768).outcome == Outcome::invalid &&
        next_range(0x1000, 1228800, 0, 30719, 64, 32768).outcome == Outcome::invalid &&
        next_range(0x1000, 1228800, 0, 30720, 64, 16384).outcome == Outcome::invalid &&
        next_range(std::numeric_limits<uintptr_t>::max() - 3, 512, 0, 128, 64, 32768).outcome ==
            Outcome::invalid;
}

static_assert(range_test());

struct FakeHardware {
    bool ready = true;
    unsigned starts = 0;
    unsigned finishes = 0;
    uintptr_t address = 0;
    bool done() const { return ready; }
    uint32_t start(uintptr_t next, std::size_t bytes)
    {
        assert(ready && next % 64 == 0 && bytes && bytes % 64 == 0);
        ready = false;
        ++starts;
        address = next;
        return 0xA5;
    }
    void finish(uint32_t autoload)
    {
        assert(ready && autoload == 0xA5);
        ++finishes;
    }
};

struct TestSnapshot {
    bounce_prefetch::Controller<>& controller;
    bounce_prefetch::Stats saved{};
    bool capture() { saved = controller.take(); return true; }
    void release() {}
    std::size_t count() const { return 1; }
    bool read(unsigned index, std::span<uint8_t> output, std::size_t& length) const
    {
        return index == 0 && bounce_prefetch::format(saved, 240, output, length);
    }
};

int main()
{
    using namespace bounce_prefetch;
    alignas(64) std::array<uint8_t, 512> first{}, second{};
    BounceFrameSource source;
    source.initialize(first.data());
    Controller controller(512, 64, 32768);
    FakeHardware hardware;
    Controller<false> release_controller(512, 64, 32768);
    FakeHardware release_hardware;
    const auto held = source.acquire(0);
    release_controller.finish_copy(source, held, 0, 128, release_hardware);
    assert(release_hardware.starts == 1 && !release_controller.allow_completion());
    assert(source.sources().reading[held.slot] == first.data());
    release_hardware.ready = true;
    release_controller.poll(source, release_hardware);
    assert(release_controller.allow_completion() && source.sources().reading[held.slot] == nullptr);
    assert(release_controller.take().started == 0);
    const auto first_read = source.acquire(0);
    controller.finish_copy(source, first_read, 0, 128, hardware);
    assert(hardware.starts == 1 && hardware.address == reinterpret_cast<uintptr_t>(first.data() + 128));
    assert(source.sources().reading[first_read.slot] == first.data());
    controller.poll(source, hardware);
    assert(source.sources().reading[first_read.slot] == first.data());

    const auto next = source.acquire(64);
    controller.finish_copy(source, next, 64, 128, hardware);
    assert(hardware.starts == 1 && source.sources().reading[next.slot] == nullptr);
    const auto last = source.acquire(192);
    controller.finish_copy(source, last, 192, 128, hardware);
    assert(hardware.starts == 1 && source.sources().reading[last.slot] == nullptr);

    source.request(second.data());
    assert(source.sources().active == first.data());
    const auto switched = source.acquire(0);
    assert(source.sources().active == second.data());
    assert(source.sources().reading[first_read.slot] == first.data());
    assert(!controller.allow_completion());
    controller.service(240);
    const auto pending = controller.take();
    assert(pending.started == 1 && pending.completed == 0 && pending.pending_end &&
           pending.busy == 1 && pending.boundary == 1 && pending.deferred_completes == 1);
    hardware.ready = true;
    controller.poll(source, hardware);
    assert(hardware.finishes == 1 && source.sources().reading[first_read.slot] == nullptr);
    assert(controller.allow_completion());
    controller.finish_copy(source, switched, 0, 128, hardware);
    assert(hardware.address == reinterpret_cast<uintptr_t>(second.data() + 128));
    hardware.ready = true;
    controller.poll(source, hardware);
    const auto finished = controller.take();
    assert(finished.pending_start && !finished.pending_end && finished.started == 1 && finished.completed == 2);
    assert(!source.sources().tracking_failed);
    for (const auto* reader : source.sources().reading) assert(reader == nullptr);

    source.initialize(first.data());
    const auto older = source.acquire(0);
    source.request(second.data());
    const auto newer = source.acquire(0);
    controller.finish_copy(source, older, 0, 128, hardware);
    assert(hardware.starts == 2 && source.sources().reading[older.slot] == nullptr);
    hardware.ready = false;
    controller.finish_copy(source, newer, 0, 128, hardware);
    assert(source.sources().reading[newer.slot] == nullptr);
    hardware.ready = true;
    const auto invalid = source.acquire(0);
    controller.finish_copy(source, invalid, 0, 514, hardware);
    assert(source.sources().reading[invalid.slot] == nullptr && !source.sources().tracking_failed);
    const auto skipped = controller.take();
    assert(skipped.stale_source == 1 && skipped.external_busy == 1 && skipped.invalid == 1);

    const auto read = source.acquire(0);
    controller.finish_copy(source, read, 0, 128, hardware);
    controller.service(120);
    controller.service(360);
    TestSnapshot snapshot{controller};
    diagnostic_dump::Server server(snapshot);
    diagnostic_dump::Frame actual{}, expected{};
    constexpr std::string_view id = "aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa";
    assert(server.handle("DREAMPAD/1 DUMP_OPEN aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa", 0, actual) ==
           diagnostic_dump::Reply::ready);
    assert(snapshot.saved.service_calls == 2 && snapshot.saved.min_service_cycles == 120 &&
           snapshot.saved.max_service_cycles == 360 && snapshot.saved.sum_service_cycles == 480);
    hardware.ready = true;
    controller.poll(source, hardware);
    std::array<uint8_t, 2048> output{};
    std::array<uint8_t, 10> short_output{};
    std::size_t length = 0;
    assert(snapshot.read(0, output, length));
    assert(!format(snapshot.saved, 240, short_output, length));
    const auto parts = (length + diagnostic_dump::max_part_bytes - 1) / diagnostic_dump::max_part_bytes;
    assert(parts > 1);
    for (unsigned part = 0; part < parts; ++part) {
        const auto offset = part * diagnostic_dump::max_part_bytes;
        const auto payload = std::span(output).subspan(offset, std::min(diagnostic_dump::max_part_bytes, length - offset));
        assert(diagnostic_dump::encode_part(expected, id, 0, part, static_cast<unsigned>(parts), payload));
        const auto request = "DREAMPAD/1 DUMP_GET " + std::string(id) + " 0 " + std::to_string(part);
        for (int retry = 0; retry < 2; ++retry) {
            assert(server.handle(request, 1 + retry, actual) == diagnostic_dump::Reply::ready);
            assert(actual.size == expected.size);
            assert(std::equal(actual.bytes.begin(), actual.bytes.begin() + actual.size, expected.bytes.begin()));
        }
    }
    Stats overflow;
    overflow.started = std::numeric_limits<uint32_t>::max();
    overflow.increment(overflow.started);
    assert(overflow.overflow && overflow.started == std::numeric_limits<uint32_t>::max());
    Stats maximum;
    for (auto* value : std::array{&maximum.started, &maximum.completed, &maximum.busy,
             &maximum.external_busy, &maximum.boundary, &maximum.invalid, &maximum.stale_source,
             &maximum.deferred_completes, &maximum.service_calls, &maximum.min_service_cycles,
             &maximum.max_service_cycles}) {
        *value = std::numeric_limits<uint32_t>::max();
    }
    maximum.sum_service_cycles = std::numeric_limits<uint64_t>::max();
    maximum.pending_start = maximum.pending_end = maximum.overflow = true;
    assert(format(maximum, 240, output, length));
    assert(length <= diagnostic_dump::Server<TestSnapshot>::max_record_bytes);
}
