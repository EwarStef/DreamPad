#include "../src/diagnostic_dump_snapshot.hpp"
#include "../src/diagnostic_dump_protocol.hpp"
#include "../src/touch_latency_diagnostic.hpp"

#include <array>
#include <cassert>
#include <cstring>
#include <limits>

struct TestReadContext {
    int64_t read_start = -1, read_end = -1, previous_unpressed = -1, handler_start = -1;
    int64_t previous_handler_end = -1, notify_wake = -1, previous_wait_start = -1;
    int64_t previous_wait_end = -1, latched_irq = -1, irq_consumed_at = -1;
    uint32_t previous_unpressed_irq_seq = 0, read_start_irq_seq = 0, read_end_irq_seq = 0;
    uint32_t irq_consumed_seq = 0;
};

struct TestTouchRecord {
    touch_latency_diagnostic::Measurement measurement{};
    bool refresh_ready = false;
    TestReadContext read_context{};
};

constexpr bool snapshot_layout_test()
{
    using namespace diagnostic_dump;
    std::array<TestTouchRecord, 2> touches{};
    std::array<navigation_timing::Trace, 2> navigation{};
    touch_irq_diagnostic::History<2> irq;
    irq.push(10);
    irq.push(20);
    MemoryTrace memory;
    memory.startup(0, {"startup"});
    MemoryTrace::Sample activity{"activity"};
    activity.lvgl.measured = true;
    memory.activity(activity);
    MemoryTrace::Sample dump{"dump"};
    dump.lvgl.measured = true;
    TimingSnapshot<TestTouchRecord, 2> snapshot;
    snapshot.capture(std::span(touches).first(1), 0, std::span(navigation).first(1),
                     0, irq, memory, dump, 1);
    irq.push(30);
    memory.activity({"later"});
    return snapshot.count() == 20 &&
           snapshot.locate(0).kind == RecordKind::touch_header &&
           snapshot.locate(1).kind == RecordKind::touch &&
           snapshot.locate(2).kind == RecordKind::touch_read &&
           snapshot.locate(3).kind == RecordKind::irq_header &&
           snapshot.locate(5).kind == RecordKind::irq &&
           snapshot.locate(6).kind == RecordKind::navigation_header &&
           snapshot.locate(7).kind == RecordKind::navigation &&
           snapshot.locate(8).kind == RecordKind::navigation_source &&
           snapshot.locate(9).kind == RecordKind::navigation_end &&
           snapshot.locate(10).kind == RecordKind::memory_header &&
           snapshot.locate(11).kind == RecordKind::memory &&
           snapshot.locate(11).index == 0 &&
           snapshot.locate(13).index == 4 &&
           snapshot.locate(15).region == 2 &&
           snapshot.locate(16).index == 5 &&
           snapshot.locate(19).kind == RecordKind::touch_end &&
           snapshot.locate(20).kind == RecordKind::invalid;
}

constexpr bool maximum_snapshot_test()
{
    using namespace diagnostic_dump;
    std::array<TestTouchRecord, 32> touches{};
    std::array<navigation_timing::Trace, 32> navigation{};
    touch_irq_diagnostic::History<128> irq;
    for (unsigned i = 0; i < 128; ++i) irq.push(i);
    MemoryTrace memory;
    MemoryTrace::Sample sample{"full"};
    sample.lvgl.measured = true;
    for (std::size_t i = 0; i < MemoryTrace::startup_capacity; ++i) memory.startup(i, sample);
    for (std::size_t i = 0; i < MemoryTrace::activity_capacity; ++i) memory.activity(sample);
    TimingSnapshot<TestTouchRecord, 128> snapshot;
    snapshot.capture(touches, 0, navigation, 0, irq, memory, sample, 0);
    return snapshot.count() == 325 && snapshot.locate(324).kind == RecordKind::touch_end &&
           snapshot.locate(325).kind == RecordKind::invalid;
}

static_assert(snapshot_layout_test());
static_assert(maximum_snapshot_test());
static_assert(sizeof(diagnostic_dump::TimingSnapshot<TestTouchRecord, 128>) +
              sizeof(touch_irq_diagnostic::History<128>) +
              sizeof(diagnostic_dump::Server<diagnostic_dump::TimingSnapshot<TestTouchRecord, 128>>) +
              sizeof(diagnostic_dump::PendingRequest) + sizeof(diagnostic_dump::Frame) + 1025 <= 8192);

int main()
{
    using namespace diagnostic_dump;
    std::array<TestTouchRecord, 1> touches{};
    std::array<navigation_timing::Trace, 1> navigation{};
    navigation[0].kind = "next";
    navigation[0].path = "cache-local";
    navigation[0].local_restore_start = 100;
    navigation[0].local_restore_end = 200;
    navigation[0].local_event_sent = 300;
    navigation[0].local_ack = 400;
    touch_irq_diagnostic::History<2> irq;
    irq.push(42);
    MemoryTrace memory;
    memory.set_icon_cache_blocks(123);
    MemoryTrace::Sample dump{"dump"};
    TimingSnapshot<TestTouchRecord, 2> snapshot;
    snapshot.capture(touches, 2, navigation, 3, irq, memory, dump, 1);
    std::array<uint8_t, 2048> output{};
    std::size_t length = 0;
    assert(snapshot.read(0, output, length));
    assert(std::strcmp(reinterpret_cast<const char*>(output.data()),
                       "TOUCH_LATENCY_BUFFER count=1 dropped=2 reset_reason=1") == 0);
    assert(snapshot.read(4, output, length));
    assert(std::strcmp(reinterpret_cast<const char*>(output.data()),
                       "TOUCH_IRQ sequence=1 time_us32=42") == 0);
    for (std::size_t i = 0; i < snapshot.count(); ++i) {
        if (snapshot.locate(i).kind == RecordKind::memory_header) {
            assert(snapshot.read(i, output, length));
            assert(std::strstr(reinterpret_cast<const char*>(output.data()), "icon_cache_blocks=123"));
        } else if (snapshot.locate(i).kind == RecordKind::navigation) {
            assert(snapshot.read(i, output, length));
            assert(std::strstr(reinterpret_cast<const char*>(output.data()), "path=cache-local"));
        } else if (snapshot.locate(i).kind == RecordKind::navigation_source) {
            assert(snapshot.read(i, output, length));
            assert(std::strstr(reinterpret_cast<const char*>(output.data()),
                               "local_restore_start=100 local_restore_end=200 local_event_sent=300 local_ack=400"));
            assert(std::strstr(reinterpret_cast<const char*>(output.data()), "local_reject=-1 local_timeout=-1"));
        }
    }
    for (std::size_t i = 0; i < snapshot.count(); ++i)
        assert(snapshot.read(i, output, length) && length > 0 && length < output.size());
    const auto maximum = std::numeric_limits<int64_t>::max();
    navigation[0].source_requested = navigation[0].source_active = maximum;
    navigation[0].source_copied = navigation[0].source_vsync = maximum;
    navigation[0].local_restore_start = navigation[0].local_restore_end = maximum;
    navigation[0].local_event_sent = navigation[0].local_ack = maximum;
    navigation[0].local_reject = navigation[0].local_timeout = maximum;
    snapshot.capture(touches, 2, navigation, 3, irq, memory, dump, 1);
    std::array<uint8_t, 1024> legacy_output{};
    for (std::size_t i = 0; i < snapshot.count(); ++i) {
        if (snapshot.locate(i).kind == RecordKind::navigation_source) {
            assert(snapshot.read(i, legacy_output, length));
            assert(length < legacy_output.size());
        }
    }
    std::array<uint8_t, 1> too_small{};
    assert(!snapshot.read(0, too_small, length));
    assert(!snapshot.read(snapshot.count(), output, length));
}
