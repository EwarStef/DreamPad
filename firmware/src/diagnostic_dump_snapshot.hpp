#pragma once

#include "memory_trace.hpp"
#include "navigation_timing.hpp"
#include "touch_irq_history.hpp"

#include <cinttypes>
#include <cstddef>
#include <cstdint>
#include <cstdio>
#include <span>

namespace diagnostic_dump {

enum class RecordKind {
    invalid, touch_header, touch, touch_read, irq_header, irq, navigation_header,
    navigation, navigation_source, navigation_end, memory_header, memory, touch_end,
};

struct RecordLocation {
    RecordKind kind = RecordKind::invalid;
    std::size_t index = 0;
    unsigned region = 0;
};

// Touch and navigation spans must remain append-only until this snapshot is released.
template <typename TouchRecord, std::size_t IrqCapacity>
class TimingSnapshot {
public:
    using IrqHistory = touch_irq_diagnostic::History<IrqCapacity>;

    constexpr void capture(std::span<const TouchRecord> touches, uint32_t touch_dropped,
                           std::span<const navigation_timing::Trace> navigation, uint32_t navigation_dropped,
                           const IrqHistory& irq, const MemoryTrace& memory,
                           const MemoryTrace::Sample& dump_memory, int reset_reason)
    {
        touches_ = touches;
        navigation_ = navigation;
        touch_dropped_ = touch_dropped;
        navigation_dropped_ = navigation_dropped;
        irq_ = irq;
        memory_ = memory;
        dump_memory_ = dump_memory;
        reset_reason_ = reset_reason;
    }

    constexpr std::size_t count() const
    {
        std::size_t result = 6 + touches_.size() * 2 + irq_.count() + navigation_.size() * 2;
        for (std::size_t i = 0; i < sample_count(); ++i) {
            const auto& sample = memory_sample(i);
            if (sample.stage) result += sample.lvgl.measured ? 3 : 2;
        }
        return result;
    }

    constexpr RecordLocation locate(std::size_t index) const
    {
        if (index-- == 0) return {RecordKind::touch_header};
        if (index < touches_.size() * 2)
            return {index % 2 ? RecordKind::touch_read : RecordKind::touch, index / 2};
        index -= touches_.size() * 2;
        if (index-- == 0) return {RecordKind::irq_header};
        if (index < irq_.count()) return {RecordKind::irq, index};
        index -= irq_.count();
        if (index-- == 0) return {RecordKind::navigation_header};
        if (index < navigation_.size() * 2)
            return {index % 2 ? RecordKind::navigation_source : RecordKind::navigation, index / 2};
        index -= navigation_.size() * 2;
        if (index-- == 0) return {RecordKind::navigation_end};
        if (index-- == 0) return {RecordKind::memory_header};
        for (std::size_t i = 0; i < sample_count(); ++i) {
            const auto& sample = memory_sample(i);
            if (!sample.stage) continue;
            const unsigned regions = sample.lvgl.measured ? 3 : 2;
            if (index < regions) return {RecordKind::memory, i, static_cast<unsigned>(index)};
            index -= regions;
        }
        if (index == 0) return {RecordKind::touch_end};
        return {};
    }

    bool read(std::size_t index, std::span<uint8_t> output, std::size_t& length) const
    {
        if (output.empty()) return false;
        char* buffer = reinterpret_cast<char*>(output.data());
        const auto capacity = output.size();
        const auto record = locate(index);
        int written = -1;
        switch (record.kind) {
        case RecordKind::touch_header:
            written = std::snprintf(buffer, capacity, "TOUCH_LATENCY_BUFFER count=%u dropped=%" PRIu32
                                    " reset_reason=%d", static_cast<unsigned>(touches_.size()),
                                    touch_dropped_, reset_reason_);
            break;
        case RecordKind::touch: {
            const auto& entry = touches_[record.index];
            const auto& m = entry.measurement;
            written = std::snprintf(buffer, capacity, "TOUCH_LATENCY index=%u status=%s read_us=%" PRId64
                " sample_gap_us=%" PRId64 " max_sample_gap_us=%" PRId64
                " max_handler_us=%" PRId64 " detected_us=%" PRId64 " event_us=%" PRId64
                " refresh_us=%" PRId64 " flush_us=%" PRId64 " ready_us=%" PRId64
                " first_flush_us=%" PRId64 " flush_total_us=%" PRId64
                " wait_start_us=%" PRId64 " wait_first_us=%" PRId64 " wait_second_us=%" PRId64
                " flush_count=%" PRIu32 " flush_pixels=%" PRIu64,
                static_cast<unsigned>(record.index), entry.refresh_ready ? "refresh_ready" : "no_refresh",
                m.read_duration, m.sample_gap, m.max_sample_gap, m.max_handler,
                m.detected, m.event, m.refresh, m.flush, m.ready, m.first_flush, m.flush_total,
                m.wait_start, m.wait_first, m.wait_second, m.flush_count, m.flush_pixels);
            break;
        }
        case RecordKind::touch_read: {
            const auto& c = touches_[record.index].read_context;
            written = std::snprintf(buffer, capacity, "TOUCH_READ_TRACE index=%u read_start=%" PRId64
                " read_end=%" PRId64 " previous_unpressed=%" PRId64 " previous_unpressed_irq_seq=%" PRIu32
                " read_start_irq_seq=%" PRIu32 " read_end_irq_seq=%" PRIu32
                " handler_start=%" PRId64 " previous_handler_end=%" PRId64
                " notify_wake=%" PRId64 " previous_wait_start=%" PRId64 " previous_wait_end=%" PRId64
                " latched_irq=%" PRId64 " irq_consumed_at=%" PRId64 " irq_consumed_seq=%" PRIu32,
                static_cast<unsigned>(record.index), c.read_start, c.read_end, c.previous_unpressed,
                c.previous_unpressed_irq_seq, c.read_start_irq_seq, c.read_end_irq_seq,
                c.handler_start, c.previous_handler_end, c.notify_wake,
                c.previous_wait_start, c.previous_wait_end, c.latched_irq, c.irq_consumed_at,
                c.irq_consumed_seq);
            break;
        }
        case RecordKind::irq_header:
            written = std::snprintf(buffer, capacity, "TOUCH_IRQ_BUFFER count=%u overwritten=%" PRIu32
                                    " clock=us32", static_cast<unsigned>(irq_.count()), irq_.overwritten());
            break;
        case RecordKind::irq: {
            const auto event = irq_.at(record.index);
            written = std::snprintf(buffer, capacity, "TOUCH_IRQ sequence=%" PRIu32 " time_us32=%" PRIu32,
                                    event.sequence, event.time_us32);
            break;
        }
        case RecordKind::navigation_header:
            written = std::snprintf(buffer, capacity, "NAV_TIMING_BUFFER count=%u dropped=%" PRIu32,
                                    static_cast<unsigned>(navigation_.size()), navigation_dropped_);
            break;
        case RecordKind::navigation: {
            const auto& t = navigation_[record.index];
            written = std::snprintf(buffer, capacity, "NAV_TIMING index=%u kind=%s page=%d request_transfer=%s page_transfer=%s"
                " irq=%" PRId64 " press=%" PRId64 " lvgl_pressed=%" PRId64 " release=%" PRId64
                " clicked=%" PRId64 " request=%" PRId64 " tx_start=%" PRId64 " sent=%" PRId64
                " response=%" PRId64 " cache_lookup_start=%" PRId64 " cache_lookup_end=%" PRId64
                " cache=%s first_page_frame=%" PRId64 " commit=%" PRId64 " setup=%" PRId64
                " refresh=%" PRId64 " first_flush=%" PRId64 " swap=%" PRId64
                " wait_start=%" PRId64 " vsync1=%" PRId64 " vsync2=%" PRId64 " ready=%" PRId64
                " path=%s staged_prepared=%" PRId64 " staged_presented=%" PRId64
                " local_handler_return=%" PRId64 " local_wait_us=%" PRId64
                " local_wait_count=%" PRIu32 " bitmap_pixels_start=%" PRId64
                " bitmap_pixels_end=%" PRId64 " bitmap_switch_start=%" PRId64,
                static_cast<unsigned>(record.index), t.kind ? t.kind : "unknown", t.committed_page,
                t.request_transfer.data(), t.page_transfer.data(),
                t.irq, t.press, t.lvgl_pressed, t.release, t.clicked, t.request, t.tx_start, t.sent,
                t.response, t.cache_lookup_start, t.cache_lookup_end,
                t.cache_decided ? (t.cache_hit ? "hit" : "miss") : "unknown",
                t.first_page_frame, t.commit, t.setup, t.refresh, t.first_flush, t.swap,
                t.wait_start, t.vsync1, t.vsync2, t.ready, t.path, t.staged_prepared, t.staged_presented,
                t.local_handler_return, t.local_wait_us, t.local_wait_count,
                t.bitmap_pixels_start, t.bitmap_pixels_end, t.bitmap_switch_start);
            break;
        }
        case RecordKind::navigation_source: {
            const auto& t = navigation_[record.index];
            written = std::snprintf(buffer, capacity, "NAV_SOURCE_TIMING index=%u requested=%" PRId64
                " active=%" PRId64 " copied=%" PRId64 " vsync=%" PRId64
                " local_restore_start=%" PRId64 " local_restore_end=%" PRId64
                " local_event_sent=%" PRId64 " local_ack=%" PRId64
                " local_reject=%" PRId64 " local_timeout=%" PRId64,
                static_cast<unsigned>(record.index), t.source_requested, t.source_active,
                t.source_copied, t.source_vsync, t.local_restore_start, t.local_restore_end,
                t.local_event_sent, t.local_ack, t.local_reject, t.local_timeout);
            break;
        }
        case RecordKind::navigation_end:
            written = std::snprintf(buffer, capacity, "NAV_TIMING_DUMP_DONE count=%u",
                                    static_cast<unsigned>(navigation_.size()));
            break;
        case RecordKind::memory_header:
            written = std::snprintf(buffer, capacity, "MEMORY_STATUS_BUFFER startup=%u activity=%u overwritten=%" PRIu32
                                    " icon_cache_blocks=%u",
                                    static_cast<unsigned>(MemoryTrace::startup_capacity),
                                    static_cast<unsigned>(memory_.activity_count()), memory_.overwritten(),
                                    static_cast<unsigned>(memory_.icon_cache_blocks()));
            break;
        case RecordKind::memory: {
            const auto& sample = memory_sample(record.index);
            if (record.region == 2) {
                written = std::snprintf(buffer, capacity, "MEMORY_STATUS region=lvgl total=%u free=%u largest_free=%u"
                    " maximum_used=%u fragmentation_pct=%u stage=%s time_us=%" PRIu64,
                    static_cast<unsigned>(sample.lvgl.total), static_cast<unsigned>(sample.lvgl.free),
                    static_cast<unsigned>(sample.lvgl.largest_free), static_cast<unsigned>(sample.lvgl.maximum_used),
                    sample.lvgl.fragmentation_percent, sample.stage, sample.time_us);
            } else {
                const auto& region = record.region == 0 ? sample.psram : sample.internal;
                written = std::snprintf(buffer, capacity, "MEMORY_STATUS region=%s total=%u free=%u minimum_free=%u"
                    " largest_free=%u stage=%s time_us=%" PRIu64,
                    record.region == 0 ? "psram" : "internal", static_cast<unsigned>(region.total),
                    static_cast<unsigned>(region.free), static_cast<unsigned>(region.minimum_free),
                    static_cast<unsigned>(region.largest_free), sample.stage, sample.time_us);
            }
            break;
        }
        case RecordKind::touch_end:
            written = std::snprintf(buffer, capacity, "TOUCH_LATENCY_DUMP_DONE count=%u",
                                    static_cast<unsigned>(touches_.size()));
            break;
        case RecordKind::invalid:
            return false;
        }
        if (written <= 0 || static_cast<std::size_t>(written) >= capacity) return false;
        length = static_cast<std::size_t>(written);
        return true;
    }

private:
    constexpr std::size_t sample_count() const
    {
        return MemoryTrace::startup_capacity + memory_.activity_count() + 1;
    }

    constexpr const MemoryTrace::Sample& memory_sample(std::size_t index) const
    {
        if (index < MemoryTrace::startup_capacity) return memory_.startup_at(index);
        index -= MemoryTrace::startup_capacity;
        return index < memory_.activity_count() ? memory_.activity_at(index) : dump_memory_;
    }

    std::span<const TouchRecord> touches_{};
    std::span<const navigation_timing::Trace> navigation_{};
    IrqHistory irq_{};
    MemoryTrace memory_{};
    MemoryTrace::Sample dump_memory_{};
    uint32_t touch_dropped_ = 0;
    uint32_t navigation_dropped_ = 0;
    int reset_reason_ = 0;
};
}
