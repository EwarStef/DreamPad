#include "esp_heap_caps.h"
#include "esp_app_desc.h"
#include "esp_display_panel.hpp"
#include "esp_log.h"
#include "esp_psram.h"
#include "esp_random.h"
#include "esp_system.h"
#include "esp_timer.h"
#include "esp_vfs_fat.h"
#include "freertos/FreeRTOS.h"
#include "freertos/semphr.h"
#include "freertos/task.h"
#include "lvgl.h"
#include "demo_ui.hpp"
#if DREAMPAD_BUFFERED_TOUCH
#include "buffered_touch.hpp"
#endif
#include "host_clock.hpp"
#include "header_clock.hpp"
#include "host_connection.hpp"
#include "home_protocol.hpp"
#include "navigation_timing.hpp"
#include "tile_state_protocol.hpp"
#include "sd_icon_cache.hpp"
#include "page_cache.hpp"
#include "cached_page_restore.hpp"
#include "page_frame_cache.hpp"
#include "bitmap_boot_cache.hpp"
#include "bitmap_boot_protocol.hpp"
#include "bitmap_local_navigation.hpp"
#include "cache_pin_protocol.hpp"
#include "local_navigation_session.hpp"
#include "local_cache_status.hpp"
#include "draw_profile.hpp"
#include "footer_revision_mode.hpp"
#include "display_brightness.hpp"
#include "brightness_storage.hpp"
#include "nvs_flash.h"
#include "usb_probe.hpp"
#include "driver/usb_serial_jtag.h"
#include "driver/temperature_sensor.h"
#include "mbedtls/sha256.h"
#include "src/core/lv_refr_private.h"

#include <algorithm>
#include <array>
#include <atomic>
#include <cinttypes>
#include <cmath>
#include <cstdio>
#include <cstdlib>
#include <cstring>
#include <new>
#include <span>
#include <string>
#include <string_view>
#include <utility>

#ifndef DREAMPAD_DRAW_BUFFER_LINES
#define DREAMPAD_DRAW_BUFFER_LINES 60
#endif

#ifndef DREAMPAD_RENDER_DIAGNOSTICS
#define DREAMPAD_RENDER_DIAGNOSTICS 0
#endif

#ifndef DREAMPAD_DOUBLE_BUFFER
#define DREAMPAD_DOUBLE_BUFFER 1
#endif

#ifndef DREAMPAD_CPU_DIAGNOSTICS
#define DREAMPAD_CPU_DIAGNOSTICS 0
#endif

#ifndef DREAMPAD_PAGE_DIAGNOSTICS
#define DREAMPAD_PAGE_DIAGNOSTICS 0
#endif

#ifndef DREAMPAD_TOUCH_DIAGNOSTICS
#define DREAMPAD_TOUCH_DIAGNOSTICS 0
#endif

#ifndef DREAMPAD_INPUT_LATENCY_DIAGNOSTICS
#define DREAMPAD_INPUT_LATENCY_DIAGNOSTICS 0
#endif

#ifndef DREAMPAD_EXPERIMENTAL_NAV_PAUSE
#define DREAMPAD_EXPERIMENTAL_NAV_PAUSE 0
#endif

#ifndef DREAMPAD_EXPERIMENTAL_SINGLE_REFRESH_WAIT
#define DREAMPAD_EXPERIMENTAL_SINGLE_REFRESH_WAIT 0
#endif

#ifndef DREAMPAD_EXPERIMENTAL_BOUNCE_SOURCE
#define DREAMPAD_EXPERIMENTAL_BOUNCE_SOURCE 0
#endif

#ifndef DREAMPAD_EXPERIMENTAL_LOCAL_CACHE
#define DREAMPAD_EXPERIMENTAL_LOCAL_CACHE 0
#endif

#ifndef DREAMPAD_EXPERIMENTAL_LCD_CORE1
#define DREAMPAD_EXPERIMENTAL_LCD_CORE1 0
#endif

#ifndef DREAMPAD_BOUNCE_TIMING_DIAGNOSTICS
#define DREAMPAD_BOUNCE_TIMING_DIAGNOSTICS 0
#endif

#ifndef DREAMPAD_LCD_BOUNCE_LINES
#define DREAMPAD_LCD_BOUNCE_LINES 0
#endif

#ifndef DREAMPAD_LCD_PCLK_HZ
#define DREAMPAD_LCD_PCLK_HZ (21 * 1000 * 1000)
#endif

#ifndef DREAMPAD_BOUNCE_STAGE_DIAGNOSTICS
#define DREAMPAD_BOUNCE_STAGE_DIAGNOSTICS 0
#endif

#ifndef DREAMPAD_EXPERIMENTAL_BOUNCE_PREFETCH
#define DREAMPAD_EXPERIMENTAL_BOUNCE_PREFETCH 0
#endif

#ifndef DREAMPAD_EXPERIMENTAL_SRAM_RENDER
#define DREAMPAD_EXPERIMENTAL_SRAM_RENDER 0
#endif

#ifndef DREAMPAD_FOLLOWUP_DIAGNOSTICS
#define DREAMPAD_FOLLOWUP_DIAGNOSTICS 0
#endif

#if DREAMPAD_FOLLOWUP_DIAGNOSTICS && !DREAMPAD_RENDER_DIAGNOSTICS
#error Follow-up diagnostics require render diagnostics
#endif

#if DREAMPAD_EXPERIMENTAL_SRAM_RENDER
#if !DREAMPAD_DOUBLE_BUFFER || !DREAMPAD_EXPERIMENTAL_BOUNCE_SOURCE
#error SRAM rendering requires protected double-buffered bounce sources
#endif
#include "partial_frame_buffer.hpp"
#endif

#ifndef DREAMPAD_DIAGNOSTIC_DUMP_V2
#define DREAMPAD_DIAGNOSTIC_DUMP_V2 0
#endif

#if DREAMPAD_BOUNCE_TIMING_DIAGNOSTICS && \
    (!DREAMPAD_RENDER_DIAGNOSTICS || !DREAMPAD_EXPERIMENTAL_BOUNCE_SOURCE || !DREAMPAD_DIAGNOSTIC_DUMP_V2)
#error Bounce timing requires render diagnostics, bounce source, and diagnostic dump v2
#endif

#if DREAMPAD_BOUNCE_TIMING_DIAGNOSTICS && !DREAMPAD_LCD_BOUNCE_LINES
#error Bounce timing requires an explicit bounce line count
#endif

#if DREAMPAD_LCD_BOUNCE_LINES && !DREAMPAD_EXPERIMENTAL_BOUNCE_SOURCE
#error LCD bounce line override requires bounce-source tracking
#endif

#if DREAMPAD_BOUNCE_TIMING_DIAGNOSTICS
#include "bounce_timing_window.hpp"
#endif

#if DREAMPAD_BOUNCE_STAGE_DIAGNOSTICS
#if !DREAMPAD_BOUNCE_TIMING_DIAGNOSTICS || !DREAMPAD_EXPERIMENTAL_LOCAL_CACHE
#error Bounce stage timing requires bounce timing and local cache
#endif
#include "bounce_stage_timing.hpp"
#endif

#if DREAMPAD_EXPERIMENTAL_BOUNCE_PREFETCH
#if !DREAMPAD_EXPERIMENTAL_LOCAL_CACHE || !DREAMPAD_LCD_BOUNCE_LINES || !DREAMPAD_EXPERIMENTAL_LCD_CORE1 || !CONFIG_IDF_TARGET_ESP32S3
#error Bounce prefetch requires local cache, explicit bounce lines, LCD core 1 and ESP32-S3
#endif
#include "bounce_prefetch.hpp"
#include "esp32s3/rom/cache.h"
#include "esp_idf_version.h"
#if ESP_IDF_VERSION_MAJOR != 5 || ESP_IDF_VERSION_MINOR != 4
#error Bounce prefetch uses private ESP-IDF 5.4 cache APIs
#endif
#endif

#if DREAMPAD_DIAGNOSTIC_DUMP_V2 && \
    (!DREAMPAD_INPUT_LATENCY_DIAGNOSTICS || !DREAMPAD_TOUCH_DIAGNOSTICS || !DREAMPAD_EXPERIMENTAL_LOCAL_CACHE)
#error Chunked diagnostic dump requires touch, input latency, and local cache diagnostics
#endif

#if DREAMPAD_DIAGNOSTIC_DUMP_V2
#include "diagnostic_dump_protocol.hpp"
#include "diagnostic_dump_snapshot.hpp"
#endif

#if DREAMPAD_EXPERIMENTAL_LOCAL_CACHE && !DREAMPAD_EXPERIMENTAL_BOUNCE_SOURCE
#error Experimental local cache requires bounce-source tracking
#endif

#if DREAMPAD_EXPERIMENTAL_LCD_CORE1 && (!DREAMPAD_EXPERIMENTAL_LOCAL_CACHE || CONFIG_FREERTOS_UNICORE)
#error LCD core 1 experiment requires local cache and a dual-core configuration
#endif

#if DREAMPAD_EXPERIMENTAL_BOUNCE_SOURCE
#include "bounce_frame_source.hpp"
#include "esp_lcd_panel_rgb.h"
#if !DREAMPAD_DOUBLE_BUFFER || DREAMPAD_EXPERIMENTAL_SINGLE_REFRESH_WAIT
#error Experimental bounce source requires double buffering and two refresh completions
#endif
#if !CONFIG_ESP_PANEL_DRIVERS_BUS_USE_RGB || !CONFIG_ESP_PANEL_DRIVERS_BUS_USE_I2C || \
    !CONFIG_ESP_PANEL_DRIVERS_LCD_USE_ST7262 || !CONFIG_ESP_PANEL_DRIVERS_TOUCH_USE_GT911 || \
    !CONFIG_ESP_PANEL_DRIVERS_BACKLIGHT_USE_SWITCH_EXPANDER || !CONFIG_ESP_PANEL_DRIVERS_EXPANDER_USE_CH422G
#error Experimental bounce source requires the configured board factory drivers
#endif
#endif

#if DREAMPAD_INPUT_LATENCY_DIAGNOSTICS
#include "touch_latency_diagnostic.hpp"
#endif
#if DREAMPAD_EXPERIMENTAL_LOCAL_CACHE
#include "memory_trace.hpp"
#endif
#if DREAMPAD_TOUCH_DIAGNOSTICS
#include "touch_irq_history.hpp"
#endif
#if CONFIG_APPTRACE_SV_ENABLE
#include "SEGGER_SYSVIEW.h"
#endif

#if DREAMPAD_TOUCH_DIAGNOSTICS && !DREAMPAD_RENDER_DIAGNOSTICS
#error Touch diagnostics require render diagnostics
#endif

#if DREAMPAD_RENDER_DIAGNOSTICS || DREAMPAD_EXPERIMENTAL_SRAM_RENDER
#include "src/display/lv_display_private.h"
#include "src/misc/lv_area_private.h"
#endif

namespace {
constexpr const char* kTag = "dreampad";
constexpr int kWidth = 1024;
constexpr int kHeight = 600;
constexpr std::size_t kUsbTxBufferBytes = 1024;
constexpr std::size_t kProbeReplyBytes = 1024;
static_assert(kProbeReplyBytes <= kUsbTxBufferBytes);
static_assert(DREAMPAD_DRAW_BUFFER_LINES > 0 && DREAMPAD_DRAW_BUFFER_LINES <= kHeight);
#if DREAMPAD_LCD_BOUNCE_LINES
static_assert(DREAMPAD_LCD_BOUNCE_LINES > 0 && kHeight % (2 * DREAMPAD_LCD_BOUNCE_LINES) == 0);
#endif
constexpr size_t kBufferBytes = kWidth * DREAMPAD_DRAW_BUFFER_LINES * 2;
constexpr size_t kScreenBytes = kWidth * kHeight * 2;
#if DREAMPAD_DOUBLE_BUFFER
constexpr int kRefreshWaitCount = DREAMPAD_EXPERIMENTAL_SINGLE_REFRESH_WAIT ? 1 : 2;
#endif

std::atomic<bool> device_cpu_enabled{false};
std::atomic<uint32_t> touch_irq_timestamp_us{0};
TaskHandle_t touch_task_handle = nullptr;
#if DREAMPAD_BUFFERED_TOUCH
TaskHandle_t input_ui_task = nullptr;
buffered_touch::Buffer<32> touch_buffer;
portMUX_TYPE touch_buffer_lock = portMUX_INITIALIZER_UNLOCKED;
#if DREAMPAD_INPUT_LATENCY_DIAGNOSTICS
uint32_t input_stale = 0;
std::atomic<bool> input_refresh_active{false};
std::atomic<uint32_t> presses_in_refresh{0}, releases_in_refresh{0};
#endif
#endif
uint8_t* speculative_buffer = nullptr;
uint8_t* speculative_frame = nullptr;

// Tags LVGL invalidations so an unexpected extra render can be attributed.
const char* invalidation_source = "loop";
#if DREAMPAD_STATIC_HOME
struct StaticHome {
    int64_t started = -1, ended = -1, eligible_since = -1;
    uint32_t start_fills{}, fills{}, skipped{}, view{};
    bool active{}, attempted{}, redraw{};
    const char* result = "not_run";
} static_home;

void report_static_home()
{
    const auto& s = static_home;
    ESP_LOGI(kTag, "PAGE_DIAG static_home result=%s start_us=%" PRId64 " end_us=%" PRId64
             " lcd_fills=%" PRIu32 " suppressed_frames=%" PRIu32, s.result, s.started, s.ended, s.fills, s.skipped);
}
#endif
#if DREAMPAD_IDLE_REDRAW && DREAMPAD_RENDER_DIAGNOSTICS
DemoUI* idle_ui = nullptr;
struct ClockHit {
    const char* source;
    lv_area_t area;
    int minute;
    int64_t first, last;
    unsigned count;
};
std::array<ClockHit, 16> clock_hits{};
uint32_t clock_groups = 0;

void record_clock_hit(const lv_area_t& area)
{
    lv_area_t clock;
    int minute;
    if (!idle_ui || !idle_ui->home_clock_area(clock, minute) ||
        area.x2 < clock.x1 || area.x1 > clock.x2 || area.y2 < clock.y1 || area.y1 > clock.y2) return;
    const auto now = esp_timer_get_time();
    if (clock_groups) {
        auto& prev = clock_hits[(clock_groups - 1) % clock_hits.size()];
        if (prev.minute == minute && std::strcmp(prev.source, invalidation_source) == 0 &&
            lv_area_is_equal(&area, &prev.area)) {
            ++prev.count;
            prev.last = now;
            return;
        }
    }
    clock_hits[clock_groups++ % clock_hits.size()] = {invalidation_source, area, minute, now, now, 1};
}
#endif
#if DREAMPAD_RENDER_DIAGNOSTICS && DREAMPAD_EXPERIMENTAL_BOUNCE_SOURCE
uint32_t bounce_fill_cycles = 0;
uint32_t bounce_fill_calls = 0;
int bounce_fill_core = -1;
#endif

#if DREAMPAD_EXPERIMENTAL_LOCAL_CACHE && DREAMPAD_INPUT_LATENCY_DIAGNOSTICS
MemoryTrace memory_trace;

MemoryTrace::Region read_memory_region(uint32_t caps)
{
    return {heap_caps_get_total_size(caps), heap_caps_get_free_size(caps),
            heap_caps_get_minimum_free_size(caps), heap_caps_get_largest_free_block(caps)};
}

MemoryTrace::Sample memory_sample(const char* stage, bool measure_lvgl = false)
{
    MemoryTrace::Sample sample{stage, static_cast<uint64_t>(esp_timer_get_time()),
                               read_memory_region(MALLOC_CAP_SPIRAM | MALLOC_CAP_8BIT),
                               read_memory_region(MALLOC_CAP_INTERNAL | MALLOC_CAP_8BIT)};
    if (measure_lvgl) {
        lv_mem_monitor_t monitor{};
        lv_mem_monitor(&monitor);
        sample.lvgl = {true, monitor.total_size, monitor.free_size, monitor.free_biggest_size,
                       monitor.max_used, monitor.frag_pct};
    }
    return sample;
}

#if DREAMPAD_INPUT_LATENCY_DIAGNOSTICS
void log_memory_sample(const MemoryTrace::Sample& sample)
{
    if (!sample.stage) return;
    for (const auto& region : std::array{
             std::pair{"psram", sample.psram}, std::pair{"internal", sample.internal},
         }) {
        ESP_LOGI(kTag, "MEMORY_STATUS region=%s total=%u free=%u minimum_free=%u largest_free=%u"
                 " stage=%s time_us=%" PRIu64,
                 region.first, static_cast<unsigned>(region.second.total),
                 static_cast<unsigned>(region.second.free), static_cast<unsigned>(region.second.minimum_free),
                 static_cast<unsigned>(region.second.largest_free), sample.stage, sample.time_us);
    }
    if (sample.lvgl.measured) {
        ESP_LOGI(kTag, "MEMORY_STATUS region=lvgl total=%u free=%u largest_free=%u"
                 " maximum_used=%u fragmentation_pct=%u stage=%s time_us=%" PRIu64,
                 static_cast<unsigned>(sample.lvgl.total), static_cast<unsigned>(sample.lvgl.free),
                 static_cast<unsigned>(sample.lvgl.largest_free), static_cast<unsigned>(sample.lvgl.maximum_used),
                 sample.lvgl.fragmentation_percent, sample.stage, sample.time_us);
    }
}
#endif
#endif

#if DREAMPAD_EXPERIMENTAL_BOUNCE_SOURCE
portMUX_TYPE bounce_source_lock = portMUX_INITIALIZER_UNLOCKED;
#endif
#if DREAMPAD_BOUNCE_TIMING_DIAGNOSTICS
bounce_timing::Window bounce_timing_window;
#endif
#if DREAMPAD_BOUNCE_STAGE_DIAGNOSTICS
bounce_stage::Window bounce_stage_window;
uint32_t bounce_fills_since_vsync = 0;
bool bounce_seen_vsync = false;
#endif
#if DREAMPAD_EXPERIMENTAL_BOUNCE_PREFETCH
static_assert(kScreenBytes >= kWidth * DREAMPAD_LCD_BOUNCE_LINES * 2);
static_assert(kWidth * DREAMPAD_LCD_BOUNCE_LINES * 2 <= CONFIG_ESP32S3_DATA_CACHE_SIZE);
struct DcachePreload {
    __attribute__((always_inline)) bool done() const { return Cache_DCache_Preload_Done() != 0; }
    __attribute__((always_inline)) uint32_t start(uintptr_t address, std::size_t bytes) const
    {
        return Cache_Start_DCache_Preload(static_cast<uint32_t>(address), static_cast<uint32_t>(bytes), 0);
    }
    __attribute__((always_inline)) void finish(uint32_t autoload) const { Cache_End_DCache_Preload(autoload); }
};
DcachePreload dcache_preload;
bounce_prefetch::Controller<(DREAMPAD_BOUNCE_STAGE_DIAGNOSTICS != 0)> bounce_prefetch_controller(
    kScreenBytes, CONFIG_ESP32S3_DATA_CACHE_LINE_SIZE, CONFIG_ESP32S3_DATA_CACHE_SIZE);
#endif
#if DREAMPAD_RENDER_DIAGNOSTICS && DREAMPAD_EXPERIMENTAL_BOUNCE_SOURCE
struct BounceFillSnapshot {
    uint32_t cycles;
    uint32_t calls;
    int core;
};

BounceFillSnapshot bounce_fill_snapshot()
{
    portENTER_CRITICAL(&bounce_source_lock);
    const BounceFillSnapshot snapshot{bounce_fill_cycles, bounce_fill_calls, bounce_fill_core};
    portEXIT_CRITICAL(&bounce_source_lock);
    return snapshot;
}
#endif
#if DREAMPAD_EXPERIMENTAL_LOCAL_CACHE && DREAMPAD_TOUCH_DIAGNOSTICS
navigation_timing::BounceSwitch bounce_switch_timing;
#endif

#if DREAMPAD_TOUCH_DIAGNOSTICS
navigation_timing::Trace navigation_trace;
std::array<navigation_timing::Trace, 32> navigation_records{};
std::size_t navigation_record_count = 0;
uint32_t navigation_record_dropped = 0;

void store_navigation_trace()
{
    if (!navigation_trace.active) return;
#if DREAMPAD_EXPERIMENTAL_LOCAL_CACHE
    portENTER_CRITICAL(&bounce_source_lock);
    const auto source_timing = bounce_switch_timing;
    portEXIT_CRITICAL(&bounce_source_lock);
    if (navigation_trace.commit >= 0 && source_timing.requested() >= 0 &&
        (source_timing.requested() >= navigation_trace.commit || navigation_trace.frame_preview_requested)) {
        navigation_trace.source_requested = source_timing.requested();
        navigation_trace.source_active = source_timing.activation();
        navigation_trace.source_copied = source_timing.copied();
        navigation_trace.source_vsync = source_timing.vsync();
    }
#endif
    if (navigation_record_count < navigation_records.size()) {
        navigation_records[navigation_record_count++] = navigation_trace;
    } else {
        ++navigation_record_dropped;
    }
    navigation_trace.active = false;
}

constexpr std::size_t kTouchIrqHistoryCapacity = 128;
touch_irq_diagnostic::History<kTouchIrqHistoryCapacity> touch_irq_history;
portMUX_TYPE touch_irq_history_lock = portMUX_INITIALIZER_UNLOCKED;

uint32_t touch_irq_sequence_snapshot()
{
    portENTER_CRITICAL(&touch_irq_history_lock);
    const uint32_t sequence = touch_irq_history.sequence();
    portEXIT_CRITICAL(&touch_irq_history_lock);
    return sequence;
}

struct TouchReadContext {
    int64_t read_start = -1;
    int64_t read_end = -1;
    int64_t previous_unpressed = -1;
    int64_t handler_start = -1;
    int64_t previous_handler_end = -1;
    int64_t notify_wake = -1;
    int64_t previous_wait_start = -1;
    int64_t previous_wait_end = -1;
    int64_t latched_irq = -1;
    int64_t irq_consumed_at = -1;
    uint32_t previous_unpressed_irq_seq = 0;
    uint32_t read_start_irq_seq = 0;
    uint32_t read_end_irq_seq = 0;
    uint32_t irq_consumed_seq = 0;
};
TouchReadContext touch_read_context;
int64_t last_unpressed_read = -1;
uint32_t last_unpressed_irq_seq = 0;
int64_t touch_handler_start = -1;
int64_t last_handler_end = -1;
int64_t last_notify_wake = -1;
int64_t last_display_wait_start = -1;
int64_t last_display_wait_end = -1;

void navigation_click(void*, const char* kind)
{
    navigation_trace.clicked_at(esp_timer_get_time());
    navigation_trace.kind = kind;
#if DREAMPAD_EXPERIMENTAL_LOCAL_CACHE
    portENTER_CRITICAL(&bounce_source_lock);
    bounce_switch_timing = {};
    portEXIT_CRITICAL(&bounce_source_lock);
#endif
}
#endif

bool on_touch_interrupt(void*)
{
#if DREAMPAD_TOUCH_DIAGNOSTICS
    const auto now = static_cast<uint32_t>(esp_timer_get_time());
    uint32_t expected = 0;
    touch_irq_timestamp_us.compare_exchange_strong(expected, now, std::memory_order_relaxed);
    portENTER_CRITICAL_ISR(&touch_irq_history_lock);
    touch_irq_history.push(now);
    portEXIT_CRITICAL_ISR(&touch_irq_history_lock);
#endif
    if (!touch_task_handle) {
        return false;
    }
    BaseType_t higher_priority_task_woken = pdFALSE;
    vTaskNotifyGiveFromISR(touch_task_handle, &higher_priority_task_woken);
    return higher_priority_task_woken == pdTRUE;
}

#if DREAMPAD_INPUT_LATENCY_DIAGNOSTICS
touch_latency_diagnostic::Monitor touch_latency;
bool touch_report_ready = false;
struct TouchLatencyRecord {
    touch_latency_diagnostic::Measurement measurement{};
    bool refresh_ready = false;
#if DREAMPAD_TOUCH_DIAGNOSTICS
    TouchReadContext read_context{};
#endif
};
constexpr std::size_t kTouchLatencyRecordCapacity = 32;
std::array<TouchLatencyRecord, kTouchLatencyRecordCapacity> touch_latency_records{};
std::size_t touch_latency_record_count = 0;
uint32_t touch_latency_dropped = 0;

void touch_latency_event(lv_event_t*)
{
    touch_latency.press_event(esp_timer_get_time());
#if DREAMPAD_TOUCH_DIAGNOSTICS
    navigation_trace.lvgl_pressed_at(esp_timer_get_time());
#endif
}

void touch_latency_refresh(lv_event_t* event)
{
    const auto now = esp_timer_get_time();
#if DREAMPAD_BUFFERED_TOUCH
    if (lv_event_get_code(event) == LV_EVENT_REFR_START) input_refresh_active = true;
    if (lv_event_get_code(event) == LV_EVENT_REFR_READY) input_refresh_active = false;
#endif
    if (lv_event_get_code(event) == LV_EVENT_REFR_START) {
        touch_latency.refresh_start(now);
    } else if (lv_event_get_code(event) == LV_EVENT_REFR_READY && touch_latency.refresh_ready(now)) {
        touch_report_ready = true;
    }
}

void store_touch_latency(bool refresh_ready)
{
    if (touch_latency_record_count == touch_latency_records.size()) {
        ++touch_latency_dropped;
        return;
    }
    auto& record = touch_latency_records[touch_latency_record_count++];
    record.measurement = touch_latency.measurement();
    record.refresh_ready = refresh_ready;
#if DREAMPAD_TOUCH_DIAGNOSTICS
    record.read_context = touch_read_context;
#endif
}

void dump_touch_latency()
{
    ESP_LOGI(kTag, "TOUCH_LATENCY_BUFFER count=%u dropped=%" PRIu32 " reset_reason=%d",
             static_cast<unsigned>(touch_latency_record_count), touch_latency_dropped,
             static_cast<int>(esp_reset_reason()));
    for (std::size_t i = 0; i < touch_latency_record_count; ++i) {
        const auto& record = touch_latency_records[i];
        const auto& m = record.measurement;
        ESP_LOGI(kTag, "TOUCH_LATENCY index=%u status=%s read_us=%" PRId64
                 " sample_gap_us=%" PRId64 " max_sample_gap_us=%" PRId64
                 " max_handler_us=%" PRId64 " detected_us=%" PRId64 " event_us=%" PRId64
                 " refresh_us=%" PRId64 " flush_us=%" PRId64 " ready_us=%" PRId64
                 " first_flush_us=%" PRId64 " flush_total_us=%" PRId64
                 " wait_start_us=%" PRId64 " wait_first_us=%" PRId64 " wait_second_us=%" PRId64
                 " flush_count=%" PRIu32 " flush_pixels=%" PRIu64,
                 static_cast<unsigned>(i), record.refresh_ready ? "refresh_ready" : "no_refresh",
                 m.read_duration, m.sample_gap, m.max_sample_gap, m.max_handler,
                 m.detected, m.event, m.refresh, m.flush, m.ready, m.first_flush, m.flush_total,
                 m.wait_start, m.wait_first, m.wait_second, m.flush_count, m.flush_pixels);
#if DREAMPAD_TOUCH_DIAGNOSTICS
        const auto& c = record.read_context;
        ESP_LOGI(kTag, "TOUCH_READ_TRACE index=%u read_start=%" PRId64 " read_end=%" PRId64
                 " previous_unpressed=%" PRId64 " previous_unpressed_irq_seq=%" PRIu32
                 " read_start_irq_seq=%" PRIu32 " read_end_irq_seq=%" PRIu32
                 " handler_start=%" PRId64 " previous_handler_end=%" PRId64
                 " notify_wake=%" PRId64 " previous_wait_start=%" PRId64 " previous_wait_end=%" PRId64
                 " latched_irq=%" PRId64 " irq_consumed_at=%" PRId64 " irq_consumed_seq=%" PRIu32,
                 static_cast<unsigned>(i), c.read_start, c.read_end, c.previous_unpressed,
                 c.previous_unpressed_irq_seq, c.read_start_irq_seq, c.read_end_irq_seq,
                 c.handler_start, c.previous_handler_end, c.notify_wake,
                 c.previous_wait_start, c.previous_wait_end, c.latched_irq, c.irq_consumed_at,
                 c.irq_consumed_seq);
#endif
    }
#if DREAMPAD_TOUCH_DIAGNOSTICS
    static touch_irq_diagnostic::History<kTouchIrqHistoryCapacity> irq_snapshot;
    portENTER_CRITICAL(&touch_irq_history_lock);
    irq_snapshot = touch_irq_history;
    portEXIT_CRITICAL(&touch_irq_history_lock);
    ESP_LOGI(kTag, "TOUCH_IRQ_BUFFER count=%u overwritten=%" PRIu32 " clock=us32",
             static_cast<unsigned>(irq_snapshot.count()), irq_snapshot.overwritten());
    for (std::size_t i = 0; i < irq_snapshot.count(); ++i) {
        const auto event = irq_snapshot.at(i);
        ESP_LOGI(kTag, "TOUCH_IRQ sequence=%" PRIu32 " time_us32=%" PRIu32,
                 event.sequence, event.time_us32);
    }
    ESP_LOGI(kTag, "NAV_TIMING_BUFFER count=%u dropped=%" PRIu32,
             static_cast<unsigned>(navigation_record_count), navigation_record_dropped);
    for (std::size_t i = 0; i < navigation_record_count; ++i) {
        const auto& t = navigation_records[i];
        ESP_LOGI(kTag, "NAV_TIMING index=%u kind=%s page=%d request_transfer=%s page_transfer=%s"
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
                 static_cast<unsigned>(i), t.kind ? t.kind : "unknown", t.committed_page,
                 t.request_transfer.data(), t.page_transfer.data(),
                 t.irq, t.press, t.lvgl_pressed, t.release, t.clicked, t.request, t.tx_start, t.sent,
                 t.response, t.cache_lookup_start, t.cache_lookup_end,
                 t.cache_decided ? (t.cache_hit ? "hit" : "miss") : "unknown",
                 t.first_page_frame, t.commit, t.setup, t.refresh, t.first_flush, t.swap,
                 t.wait_start, t.vsync1, t.vsync2, t.ready,
                 t.path, t.staged_prepared, t.staged_presented,
                 t.local_handler_return, t.local_wait_us, t.local_wait_count,
                 t.bitmap_pixels_start, t.bitmap_pixels_end, t.bitmap_switch_start);
#if DREAMPAD_EXPERIMENTAL_LOCAL_CACHE
        ESP_LOGI(kTag, "NAV_SOURCE_TIMING index=%u requested=%" PRId64 " active=%" PRId64
                 " copied=%" PRId64 " vsync=%" PRId64
                 " local_restore_start=%" PRId64 " local_restore_end=%" PRId64
                 " local_event_sent=%" PRId64 " local_ack=%" PRId64
                 " local_reject=%" PRId64 " local_timeout=%" PRId64,
                 static_cast<unsigned>(i), t.source_requested, t.source_active, t.source_copied, t.source_vsync,
                 t.local_restore_start, t.local_restore_end, t.local_event_sent,
                 t.local_ack, t.local_reject, t.local_timeout);
#endif
    }
    ESP_LOGI(kTag, "NAV_TIMING_DUMP_DONE count=%u",
             static_cast<unsigned>(navigation_record_count));
#endif
#if DREAMPAD_EXPERIMENTAL_LOCAL_CACHE
    ESP_LOGI(kTag, "MEMORY_STATUS_BUFFER startup=%u activity=%u overwritten=%" PRIu32 " icon_cache_blocks=%u",
             static_cast<unsigned>(MemoryTrace::startup_capacity),
             static_cast<unsigned>(memory_trace.activity_count()), memory_trace.overwritten(),
             static_cast<unsigned>(memory_trace.icon_cache_blocks()));
    for (std::size_t i = 0; i < MemoryTrace::startup_capacity; ++i)
        log_memory_sample(memory_trace.startup_at(i));
    for (std::size_t i = 0; i < memory_trace.activity_count(); ++i)
        log_memory_sample(memory_trace.activity_at(i));
    log_memory_sample(memory_sample("dump", true));
#endif
    ESP_LOGI(kTag, "TOUCH_LATENCY_DUMP_DONE count=%u",
             static_cast<unsigned>(touch_latency_record_count));
}
#endif

#if DREAMPAD_DIAGNOSTIC_DUMP_V2
class LiveDiagnosticSnapshot {
public:
    bool capture()
    {
#if DREAMPAD_STATIC_HOME
        report_static_home();
#endif
#if DREAMPAD_IDLE_REDRAW
        const auto retained = std::min<std::size_t>(clock_groups, clock_hits.size());
        ESP_LOGI(kTag, "PAGE_DIAG home_clock_groups total=%" PRIu32 " retained=%u",
                 clock_groups, static_cast<unsigned>(retained));
        for (auto i = clock_groups - retained; i < clock_groups; ++i) {
            const auto& h = clock_hits[i % clock_hits.size()];
            ESP_LOGI(kTag, "PAGE_DIAG home_clock_hit source=%s minute=%d first_us=%" PRId64
                     " last_us=%" PRId64 " count=%u rect=%d,%d,%d,%d", h.source, h.minute,
                     h.first, h.last, h.count, int(h.area.x1), int(h.area.y1), int(h.area.x2), int(h.area.y2));
        }
#endif
#if DREAMPAD_BUFFERED_TOUCH
        portENTER_CRITICAL(&touch_buffer_lock);
        const auto overflow = touch_buffer.overflows;
        portEXIT_CRITICAL(&touch_buffer_lock);
        ESP_LOGI(kTag, "TOUCH_BUFFER overflow=%" PRIu32 " stale_samples=%" PRIu32
                 " presses_in_refresh=%" PRIu32 " releases_in_refresh=%" PRIu32,
                 overflow, input_stale, presses_in_refresh.load(), releases_in_refresh.load());
#endif
        portENTER_CRITICAL(&touch_irq_history_lock);
        irq_copy_ = touch_irq_history;
        portEXIT_CRITICAL(&touch_irq_history_lock);
        // These arrays are append-only and all writes occur in the LVGL/main task.
        snapshot_.capture(std::span(touch_latency_records).first(touch_latency_record_count),
                          touch_latency_dropped,
                          std::span(navigation_records).first(navigation_record_count),
                          navigation_record_dropped, irq_copy_, memory_trace,
                          memory_sample("dump", true), static_cast<int>(esp_reset_reason()));
#if DREAMPAD_BOUNCE_TIMING_DIAGNOSTICS
        portENTER_CRITICAL(&bounce_source_lock);
        bounce_snapshot_ = bounce_timing_window.take();
#if DREAMPAD_BOUNCE_STAGE_DIAGNOSTICS
        bounce_stage_snapshot_ = bounce_stage_window.take();
#endif
#if DREAMPAD_EXPERIMENTAL_BOUNCE_PREFETCH
        bounce_prefetch_snapshot_ = bounce_prefetch_controller.take();
#endif
        portEXIT_CRITICAL(&bounce_source_lock);
#endif
        return true;
    }

    void release() {}
    std::size_t count() const
    {
        return snapshot_.count() + DREAMPAD_BOUNCE_TIMING_DIAGNOSTICS
#if DREAMPAD_BOUNCE_STAGE_DIAGNOSTICS
            + bounce_stage::Window::record_count
#endif
            + DREAMPAD_EXPERIMENTAL_BOUNCE_PREFETCH
            ;
    }
    bool read(unsigned index, std::span<uint8_t> output, std::size_t& length) const
    {
#if DREAMPAD_EXPERIMENTAL_BOUNCE_PREFETCH
        if (index == snapshot_.count() + 1 + bounce_stage::Window::record_count) {
            return bounce_prefetch::format(bounce_prefetch_snapshot_, CONFIG_ESP_DEFAULT_CPU_FREQ_MHZ,
                                           output, length);
        }
#endif
#if DREAMPAD_BOUNCE_STAGE_DIAGNOSTICS
        if (index > snapshot_.count()) {
            return bounce_stage::format(bounce_stage_snapshot_, index - snapshot_.count() - 1,
                                        CONFIG_ESP_DEFAULT_CPU_FREQ_MHZ, output, length);
        }
#endif
#if DREAMPAD_BOUNCE_TIMING_DIAGNOSTICS
        if (index == snapshot_.count()) {
            return bounce_timing::format(bounce_snapshot_, DREAMPAD_LCD_BOUNCE_LINES,
                                         CONFIG_ESP_DEFAULT_CPU_FREQ_MHZ, output, length);
        }
#endif
        return snapshot_.read(index, output, length);
    }

private:
    touch_irq_diagnostic::History<kTouchIrqHistoryCapacity> irq_copy_{};
    diagnostic_dump::TimingSnapshot<TouchLatencyRecord, kTouchIrqHistoryCapacity> snapshot_{};
#if DREAMPAD_BOUNCE_TIMING_DIAGNOSTICS
    bounce_timing::Window bounce_snapshot_{};
#endif
#if DREAMPAD_BOUNCE_STAGE_DIAGNOSTICS
    bounce_stage::Window bounce_stage_snapshot_{};
#endif
#if DREAMPAD_EXPERIMENTAL_BOUNCE_PREFETCH
    bounce_prefetch::Stats bounce_prefetch_snapshot_{};
#endif
};

LiveDiagnosticSnapshot diagnostic_snapshot;
diagnostic_dump::Server diagnostic_server(diagnostic_snapshot);
diagnostic_dump::PendingRequest diagnostic_pending;
diagnostic_dump::Frame diagnostic_frame;
std::array<uint8_t, kUsbTxBufferBytes + 1> diagnostic_wire{};
static_assert(sizeof(diagnostic_snapshot) + sizeof(diagnostic_server) + sizeof(diagnostic_pending) +
              sizeof(diagnostic_frame) + sizeof(diagnostic_wire) <=
              8192 + DREAMPAD_BOUNCE_STAGE_DIAGNOSTICS * 1024);
#endif

#if DREAMPAD_EXPERIMENTAL_NAV_PAUSE
lv_timer_t* navigation_refresh_timer = nullptr;
int64_t navigation_refresh_deadline = 0;

void pause_navigation_refresh()
{
    lv_timer_pause(navigation_refresh_timer);
    navigation_refresh_deadline = esp_timer_get_time() + 500000;
}

void resume_navigation_refresh()
{
    if (!navigation_refresh_deadline) return;
    navigation_refresh_deadline = 0;
    lv_timer_resume(navigation_refresh_timer);
}
#endif

#if DREAMPAD_PAGE_DIAGNOSTICS
struct PageMeasurement {
    int64_t started = 0;
    int64_t sd_read_us = 0;
    int64_t sd_write_us = 0;
    unsigned ram_hits = 0;
    unsigned sd_hits = 0;
};
PageMeasurement page_measurement;
#endif

#if CONFIG_FREERTOS_GENERATE_RUN_TIME_STATS
void idle_sampler_task(void*)
{
    for (;;) {
        ulTaskNotifyTake(pdTRUE, portMAX_DELAY);
        while (DREAMPAD_CPU_DIAGNOSTICS || device_cpu_enabled.load(std::memory_order_relaxed)) {
            vTaskDelay(pdMS_TO_TICKS(DREAMPAD_CPU_DIAGNOSTICS ? 50 : 250));
        }
    }
}
#endif

#if DREAMPAD_DOUBLE_BUFFER
StaticSemaphore_t refresh_semaphore_storage;
SemaphoreHandle_t refresh_semaphore = nullptr;
uint8_t* framebuffer_a = nullptr;
uint8_t* framebuffer_b = nullptr;
uint8_t* lcd_front_buffer = nullptr;
uint8_t* lcd_back_buffer = nullptr;
bool speculative_render = false;

#if DREAMPAD_EXPERIMENTAL_SRAM_RENDER
uint8_t* sram_draw_buffer = nullptr;
uint8_t* partial_render_target = nullptr;
PartialFrameBuffer<kWidth, kHeight> partial_frame;
#endif

#if DREAMPAD_EXPERIMENTAL_BOUNCE_SOURCE
BounceFrameSource bounce_frame_source;

#if DREAMPAD_STATIC_HOME
void finish_static_home(const char* reason)
{
    auto& s = static_home;
    s.active = false;
    s.redraw = true;
    s.ended = esp_timer_get_time();
    s.result = reason;
    s.fills = bounce_fill_snapshot().calls - s.start_fills;
    report_static_home();
}

void service_static_home(DemoUI& ui, lv_display_t* display, bool connected)
{
    auto& s = static_home;
    const auto now = esp_timer_get_time();
    const auto view = buffered_touch::view.load();
    lv_area_t area;
    int minute;
    const bool eligible = connected && ui.theme_dark() && !(view & 1) &&
        display->render_mode == LV_DISPLAY_RENDER_MODE_PARTIAL && ui.home_clock_area(area, minute) && minute >= 0;
    if (s.active && (!eligible || view != s.view)) finish_static_home("view_changed");
    if (s.active && now - s.started >= 15000000) finish_static_home("completed");
    if (s.redraw) {
        s.redraw = false;
        lv_obj_invalidate(lv_screen_active());
    }
    if (!eligible || view != s.view) {
        s.eligible_since = -1;
        s.attempted = false;
        s.view = view;
    }
    if (!eligible || s.attempted) return;
    if (s.eligible_since < 0) s.eligible_since = now;
    if (now - s.eligible_since < 5000000) return;
    portENTER_CRITICAL(&bounce_source_lock);
    const auto sources = bounce_frame_source.sources();
    portEXIT_CRITICAL(&bounce_source_lock);
    if (sources.tracking_failed || sources.active != lcd_front_buffer || sources.requested != lcd_front_buffer) return;
    s.attempted = s.active = true;
    s.result = "holding";
    s.started = now;
    s.ended = -1;
    s.fills = s.skipped = 0;
    s.start_fills = bounce_fill_snapshot().calls;
    report_static_home();
}
#endif

bool request_bounce_frame(const uint8_t* pixels)
{
#if DREAMPAD_STATIC_HOME
    if (static_home.active) finish_static_home("direct_publication");
#endif
    portENTER_CRITICAL(&bounce_source_lock);
#if DREAMPAD_EXPERIMENTAL_LOCAL_CACHE
    const bool allowed = pixels && (pixels == framebuffer_a || pixels == framebuffer_b);
#else
    const bool allowed = pixels != nullptr;
#endif
    if (allowed) {
#if DREAMPAD_EXPERIMENTAL_LOCAL_CACHE && DREAMPAD_TOUCH_DIAGNOSTICS
        if (navigation_trace.active && navigation_trace.commit >= 0 &&
            bounce_switch_timing.requested() < 0)
            bounce_switch_timing.request(pixels, esp_timer_get_time());
#endif
        bounce_frame_source.request(pixels);
    }
    portEXIT_CRITICAL(&bounce_source_lock);
    return allowed;
}

bool IRAM_ATTR fill_bounce_buffer(esp_lcd_panel_handle_t, void* buffer, int pixel_offset, int bytes, void*)
{
#if DREAMPAD_RENDER_DIAGNOSTICS
    const uint32_t fill_started = esp_cpu_get_cycle_count();
#endif
#if DREAMPAD_BOUNCE_TIMING_DIAGNOSTICS
    const int64_t fill_started_us = esp_timer_get_time();
#endif
#if DREAMPAD_BOUNCE_STAGE_DIAGNOSTICS
    uint32_t entry_ps;
    __asm__ __volatile__("rsr.ps %0" : "=a"(entry_ps));
    const bool in_isr = xPortInIsrContext();
    const uint32_t lock1_started = esp_cpu_get_cycle_count();
#endif
    portENTER_CRITICAL_ISR(&bounce_source_lock);
#if DREAMPAD_BOUNCE_STAGE_DIAGNOSTICS
    const uint32_t lock1_cycles = esp_cpu_get_cycle_count() - lock1_started;
#endif
#if DREAMPAD_EXPERIMENTAL_BOUNCE_PREFETCH
#if DREAMPAD_BOUNCE_STAGE_DIAGNOSTICS
    const uint32_t poll_started = esp_cpu_get_cycle_count();
#endif
    bounce_prefetch_controller.poll(bounce_frame_source, dcache_preload);
#if DREAMPAD_BOUNCE_STAGE_DIAGNOSTICS
    const uint32_t poll_cycles = esp_cpu_get_cycle_count() - poll_started;
#endif
#endif
#if DREAMPAD_EXPERIMENTAL_LOCAL_CACHE
    const auto read = bounce_frame_source.acquire(static_cast<std::size_t>(pixel_offset));
#if DREAMPAD_TOUCH_DIAGNOSTICS
    if (pixel_offset == 0 && bounce_switch_timing.awaiting_activation())
        bounce_switch_timing.entered(read.source, read.generation, esp_timer_get_time());
#endif
#else
    const auto* source = bounce_frame_source.segment(static_cast<std::size_t>(pixel_offset));
#endif
    portEXIT_CRITICAL_ISR(&bounce_source_lock);
#if DREAMPAD_BOUNCE_STAGE_DIAGNOSTICS
    const auto phase_before = bounce_stage::activity.load(std::memory_order_relaxed);
    const uint32_t copy_started = esp_cpu_get_cycle_count();
#endif
#if DREAMPAD_EXPERIMENTAL_LOCAL_CACHE
    std::memcpy(buffer, read.pixels, static_cast<std::size_t>(bytes));
#else
    std::memcpy(buffer, source, static_cast<std::size_t>(bytes));
#endif
#if DREAMPAD_BOUNCE_STAGE_DIAGNOSTICS
    const uint32_t copy_cycles = esp_cpu_get_cycle_count() - copy_started;
    const auto phase_after = bounce_stage::activity.load(std::memory_order_relaxed);
    const uint32_t lock2_started = esp_cpu_get_cycle_count();
#endif
#if DREAMPAD_EXPERIMENTAL_LOCAL_CACHE || DREAMPAD_RENDER_DIAGNOSTICS
    portENTER_CRITICAL_ISR(&bounce_source_lock);
#endif
#if DREAMPAD_BOUNCE_STAGE_DIAGNOSTICS
    const uint32_t lock2_cycles = esp_cpu_get_cycle_count() - lock2_started;
#endif
#if DREAMPAD_EXPERIMENTAL_LOCAL_CACHE
#if DREAMPAD_TOUCH_DIAGNOSTICS
    if (pixel_offset >= 0 && bytes > 0 &&
        static_cast<std::size_t>(pixel_offset) + static_cast<std::size_t>(bytes) / 2 >= kWidth * kHeight &&
        bounce_switch_timing.awaiting_copy())
        bounce_switch_timing.copied_at(read.source, read.generation, esp_timer_get_time());
#endif
#if DREAMPAD_EXPERIMENTAL_BOUNCE_PREFETCH
#if DREAMPAD_BOUNCE_STAGE_DIAGNOSTICS
    const uint32_t prefetch_started = esp_cpu_get_cycle_count();
#endif
    bounce_prefetch_controller.finish_copy(bounce_frame_source, read,
        static_cast<std::size_t>(pixel_offset), static_cast<std::size_t>(bytes), dcache_preload);
#if DREAMPAD_BOUNCE_STAGE_DIAGNOSTICS
    bounce_prefetch_controller.service(poll_cycles + esp_cpu_get_cycle_count() - prefetch_started);
#endif
#else
    bounce_frame_source.release(read);
#endif
#endif
#if DREAMPAD_RENDER_DIAGNOSTICS
    const uint32_t fill_cycles = esp_cpu_get_cycle_count() - fill_started;
    bounce_fill_cycles = bounce_fill_cycles + fill_cycles;
    bounce_fill_calls = bounce_fill_calls + 1;
    bounce_fill_core = xPortGetCoreID();
#if DREAMPAD_BOUNCE_TIMING_DIAGNOSTICS
    bounce_timing_window.record(fill_started_us, fill_cycles);
#endif
#if DREAMPAD_BOUNCE_STAGE_DIAGNOSTICS
    bounce_stage_window.record({fill_started_us, {lock1_cycles, copy_cycles, lock2_cycles, fill_cycles},
                                pixel_offset, bytes, phase_before, phase_after},
                               xPortGetCoreID(), entry_ps & 0xFU, in_isr);
    bounce_stage_window.increment(bounce_fills_since_vsync);
#endif
#endif
#if DREAMPAD_EXPERIMENTAL_LOCAL_CACHE || DREAMPAD_RENDER_DIAGNOSTICS
    portEXIT_CRITICAL_ISR(&bounce_source_lock);
#endif
    return false;
}

bool IRAM_ATTR bounce_frame_finished(esp_lcd_panel_handle_t, const esp_lcd_rgb_panel_event_data_t*, void*)
{
#if DREAMPAD_BOUNCE_STAGE_DIAGNOSTICS || DREAMPAD_EXPERIMENTAL_BOUNCE_PREFETCH
    portENTER_CRITICAL_ISR(&bounce_source_lock);
#if DREAMPAD_BOUNCE_STAGE_DIAGNOSTICS
    bounce_stage_window.increment(bounce_stage_window.completes);
#endif
#if DREAMPAD_EXPERIMENTAL_BOUNCE_PREFETCH
    bounce_prefetch_controller.poll(bounce_frame_source, dcache_preload);
    const bool allow_completion = bounce_prefetch_controller.allow_completion();
#endif
    portEXIT_CRITICAL_ISR(&bounce_source_lock);
#endif
#if DREAMPAD_EXPERIMENTAL_BOUNCE_PREFETCH
    if (!allow_completion) return false;
#endif
    BaseType_t woken = pdFALSE;
    xSemaphoreGiveFromISR(refresh_semaphore, &woken);
    return woken == pdTRUE;
}

#if DREAMPAD_EXPERIMENTAL_LOCAL_CACHE && DREAMPAD_TOUCH_DIAGNOSTICS
bool IRAM_ATTR bounce_vsync(esp_lcd_panel_handle_t, const esp_lcd_rgb_panel_event_data_t*, void*)
{
    portENTER_CRITICAL_ISR(&bounce_source_lock);
#if DREAMPAD_BOUNCE_STAGE_DIAGNOSTICS
    bounce_stage_window.vsync(bounce_fills_since_vsync, bounce_seen_vsync);
    bounce_seen_vsync = true;
    bounce_fills_since_vsync = 0;
#endif
    if (bounce_switch_timing.awaiting_vsync()) bounce_switch_timing.vsync_at(esp_timer_get_time());
    portEXIT_CRITICAL_ISR(&bounce_source_lock);
    return false;
}
#endif
#endif

#if DREAMPAD_BOUNCE_STAGE_DIAGNOSTICS
void measure_bounce_refresh(lv_event_t* event)
{
    static auto previous_phase = bounce_stage::Phase::other;
    const auto code = lv_event_get_code(event);
    if (code == LV_EVENT_REFR_START) {
        previous_phase = bounce_stage::current_phase();
        bounce_stage::set_phase(bounce_stage::Phase::refresh);
        const auto* display = static_cast<const lv_display_t*>(lv_event_get_target(event));
        const auto* target = display->buf_act ? display->buf_act->data : nullptr;
#if DREAMPAD_EXPERIMENTAL_SRAM_RENDER
        if (display->render_mode == LV_DISPLAY_RENDER_MODE_PARTIAL) target = partial_render_target;
#endif
        portENTER_CRITICAL(&bounce_source_lock);
        const auto sources = bounce_frame_source.sources();
        const uint32_t flags = (!target ? 1U : 0U) |
            (target && target == sources.active ? 2U : 0U) |
            (target && target == sources.requested ? 4U : 0U) |
            (target && std::find(sources.reading.begin(), sources.reading.end(), target) != sources.reading.end() ? 8U : 0U) |
            (sources.tracking_failed ? 16U : 0U);
        bounce_stage_window.ownership(esp_timer_get_time(), flags);
        portEXIT_CRITICAL(&bounce_source_lock);
    } else if (code == LV_EVENT_RENDER_START) {
        bounce_stage::set_phase(bounce_stage::Phase::render);
    } else if (code == LV_EVENT_REFR_READY) {
        bounce_stage::set_phase(previous_phase);
    }
}
#endif

#if !DREAMPAD_EXPERIMENTAL_BOUNCE_SOURCE
bool IRAM_ATTR on_refresh_finished(void*)
{
    BaseType_t woken = pdFALSE;
    xSemaphoreGiveFromISR(refresh_semaphore, &woken);
    return woken == pdTRUE;
}
#endif

bool switch_frame_buffer(esp_panel::drivers::LCD* lcd, uint8_t* pixels)
{
#if DREAMPAD_EXPERIMENTAL_BOUNCE_SOURCE
    (void)lcd;
    return request_bounce_frame(pixels);
#else
    return lcd->switchFrameBufferTo(pixels);
#endif
}
#endif

#if DREAMPAD_RENDER_DIAGNOSTICS
struct RenderMeasurement {
    bool pending = false;
    int64_t commit_started = 0;
    int64_t setup_us = 0;
    int64_t refresh_started = 0;
    int64_t flush_us = 0;
    uint32_t flushes = 0;
    uint64_t pixels = 0;
    uint32_t invalidations = 0;
    uint32_t full_screen_invalidations = 0;
    uint32_t invalidation_overflows = 0;
    int64_t render_started = -1;
    int64_t draw_end = -1;
#if DREAMPAD_EXPERIMENTAL_BOUNCE_SOURCE
    uint32_t isr_cycles_start = 0;
    uint32_t isr_calls_start = 0;
    uint32_t isr_cycles_end = 0;
    uint32_t isr_calls_end = 0;
    int isr_core = -1;
#endif
    int64_t watch_since = -1;
    uint32_t extra_invalidations = 0;
};

RenderMeasurement render_measurement;

#if DREAMPAD_FOLLOWUP_DIAGNOSTICS
RenderMeasurement followup_measurement;
uint32_t protocol_invalidations = 0;
unsigned protocol_update_records = 0;
unsigned followup_render_records = 0;
#endif

void watch_extra_render(lv_event_t* event)
{
    auto& m = render_measurement;
    if (m.watch_since < 0) return;
    const auto now = esp_timer_get_time();
    const auto since = now - m.watch_since;
    if (since > 2000000) {
        m.watch_since = -1;
        return;
    }
    const auto code = lv_event_get_code(event);
    if (code == LV_EVENT_INVALIDATE_AREA) {
        const auto* display = static_cast<const lv_display_t*>(lv_event_get_target(event));
        const auto* area = static_cast<const lv_area_t*>(lv_event_get_param(event));
        if (!area || display->rendering_in_progress || ++m.extra_invalidations > 6) return;
        ESP_LOGI(kTag, "PAGE_DIAG extra_invalidation source=%s since_ready_us=%" PRId64
#if DREAMPAD_FOLLOWUP_DIAGNOSTICS
                 " event_us=%" PRId64
#endif
                 " x1=%" PRId32 " y1=%" PRId32 " x2=%" PRId32 " y2=%" PRId32,
                 invalidation_source, since,
#if DREAMPAD_FOLLOWUP_DIAGNOSTICS
                 now,
#endif
                 area->x1, area->y1, area->x2, area->y2);
    } else if (code == LV_EVENT_REFR_READY && m.extra_invalidations > 0
#if DREAMPAD_FOLLOWUP_DIAGNOSTICS
               && followup_measurement.flushes > 0
#endif
    ) {
        ESP_LOGI(kTag, "PAGE_DIAG extra_render_ready since_ready_us=%" PRId64, since);
#if !DREAMPAD_FOLLOWUP_DIAGNOSTICS
        m.watch_since = -1;
#endif
    }
}

void log_render_breakdown(const RenderMeasurement& m, int64_t refresh_us)
{
    const auto& t = draw_profile::totals;
    ESP_LOGI(kTag, "PAGE_DIAG render_breakdown refresh_us=%" PRId64 " sync_layout_us=%" PRId64
             " draw_window_us=%" PRId64 " flush_us=%" PRId64
             " fill=%" PRId64 "/%" PRIu32 " image=%" PRId64 "/%" PRIu32 " label=%" PRId64 "/%" PRIu32
             " border=%" PRId64 "/%" PRIu32 " shadow=%" PRId64 "/%" PRIu32 " layer=%" PRId64 "/%" PRIu32,
             refresh_us, m.render_started >= 0 ? m.render_started - m.refresh_started : -1,
             m.render_started >= 0 && m.draw_end >= 0 ? m.draw_end - m.render_started : -1, m.flush_us,
             t.us[draw_profile::fill], t.calls[draw_profile::fill],
             t.us[draw_profile::image], t.calls[draw_profile::image],
             t.us[draw_profile::label], t.calls[draw_profile::label],
             t.us[draw_profile::border], t.calls[draw_profile::border],
             t.us[draw_profile::shadow], t.calls[draw_profile::shadow],
             t.us[draw_profile::layer], t.calls[draw_profile::layer]);
#if DREAMPAD_EXPERIMENTAL_BOUNCE_SOURCE
    ESP_LOGI(kTag, "PAGE_DIAG render_isr draw_isr_us=%" PRIu32 " draw_isr_calls=%" PRIu32
             " isr_core=%d render_core=%d",
             (m.isr_cycles_end - m.isr_cycles_start) / CONFIG_ESP_DEFAULT_CPU_FREQ_MHZ,
             m.isr_calls_end - m.isr_calls_start, m.isr_core, xPortGetCoreID());
#endif
}

#if DREAMPAD_FOLLOWUP_DIAGNOSTICS
const char* protocol_invalidation_source(std::string_view line)
{
    if (line.starts_with("DREAMPAD/1 PROFILE_META ")) return "profile_meta";
    if (line.starts_with("DREAMPAD/1 FOOTER_")) return "footer";
    if (line.starts_with("DREAMPAD/1 LOCAL_CACHE_ACK ")) return "local_ack";
    if (line.starts_with("DREAMPAD/1 LOCAL_CACHE_RESYNC_ACK ")) return "local_resync_ack";
    if (line.starts_with("DREAMPAD/1 LOCAL_CACHE_")) return "local_control";
    if (line.starts_with("DREAMPAD/1 PAGE_DISPLAY ")) return "page_display";
    if (line.starts_with("DREAMPAD/1 HEADER_CLOCK_SIZE ")) return "header_clock_size";
    if (line.starts_with("DREAMPAD/1 TILE_")) return "tile";
    if (line.starts_with("DREAMPAD/1 VOLUME")) return "volume";
    if (line.starts_with("DREAMPAD/1 HEALTH")) return "health";
    if (line.starts_with("DREAMPAD/1 TIME ")) return "time_sync";
    if (line.starts_with("DREAMPAD/1 DATE ")) return "date";
    if (line.starts_with("DREAMPAD/1 PAGE_")) return "page_transfer";
    return "protocol";
}

class InvalidationScope {
public:
    explicit InvalidationScope(const char* source)
        : previous_(invalidation_source), source_(source), started_(esp_timer_get_time()),
          invalidations_(protocol_invalidations)
    {
        invalidation_source = source;
    }

    ~InvalidationScope()
    {
        invalidation_source = previous_;
        const auto anchor = render_measurement.watch_since;
        const auto count = protocol_invalidations - invalidations_;
        if (anchor < 0 || started_ < anchor || started_ - anchor > 2000000 ||
            count == 0 || protocol_update_records >= 12) return;
        ++protocol_update_records;
        ESP_LOGI(kTag, "PAGE_DIAG protocol_update source=%s event_us=%" PRId64
                 " since_ready_us=%" PRId64 " duration_us=%" PRId64 " invalidations=%" PRIu32
                 " record=%u record_limit=12",
                 source_, started_, started_ - anchor, esp_timer_get_time() - started_, count,
                 protocol_update_records);
    }

    InvalidationScope(const InvalidationScope&) = delete;
    InvalidationScope& operator=(const InvalidationScope&) = delete;

private:
    const char* previous_;
    const char* source_;
    int64_t started_;
    uint32_t invalidations_;
};

void measure_followup_refresh(lv_event_t* event)
{
    const auto code = lv_event_get_code(event);
    auto& m = followup_measurement;
    if (code == LV_EVENT_REFR_START) {
        const auto now = esp_timer_get_time();
        const auto anchor = render_measurement.watch_since;
        m = {};
        if (anchor < 0 || now - anchor > 2000000 || followup_render_records >= 8) return;
        m.pending = true;
        m.watch_since = anchor;
        m.refresh_started = now;
        draw_profile::totals = {};
    } else if (m.pending && code == LV_EVENT_RENDER_START) {
        m.render_started = esp_timer_get_time();
        draw_profile::active = true;
#if DREAMPAD_EXPERIMENTAL_BOUNCE_SOURCE
        const auto snapshot = bounce_fill_snapshot();
        m.isr_cycles_start = m.isr_cycles_end = snapshot.cycles;
        m.isr_calls_start = m.isr_calls_end = snapshot.calls;
        m.isr_core = snapshot.core;
#endif
    } else if (m.pending && code == LV_EVENT_REFR_READY) {
        const auto now = esp_timer_get_time();
        m.pending = false;
        draw_profile::active = false;
        if (!m.flushes) return;
        ++followup_render_records;
        ESP_LOGI(kTag, "PAGE_DIAG followup_render start_us=%" PRId64 " render_start_us=%" PRId64
                 " ready_us=%" PRId64 " since_ready_us=%" PRId64 " refresh_us=%" PRId64
                 " flush_us=%" PRId64 " flushes=%" PRIu32 " pixels=%" PRIu64
                 " render_mode=%d speculative=%d record=%u record_limit=8",
                 m.refresh_started, m.render_started, now, now - m.watch_since,
                 now - m.refresh_started, m.flush_us, m.flushes, m.pixels,
                 static_cast<int>(static_cast<const lv_display_t*>(lv_event_get_target(event))->render_mode),
#if DREAMPAD_DOUBLE_BUFFER
                 speculative_render,
#else
                 0,
#endif
                 followup_render_records);
        log_render_breakdown(m, now - m.refresh_started);
    }
}
#endif

void measure_refresh(lv_event_t* event)
{
#if DREAMPAD_FOLLOWUP_DIAGNOSTICS
    if (lv_event_get_code(event) == LV_EVENT_INVALIDATE_AREA) {
        const auto* display = static_cast<const lv_display_t*>(lv_event_get_target(event));
        if (lv_event_get_param(event) && !display->rendering_in_progress) ++protocol_invalidations;
#if DREAMPAD_IDLE_REDRAW
        if (lv_event_get_param(event) && !display->rendering_in_progress)
            record_clock_hit(*static_cast<const lv_area_t*>(lv_event_get_param(event)));
#endif
    }
#endif
    auto& m = render_measurement;
    if (!m.pending) {
#if DREAMPAD_FOLLOWUP_DIAGNOSTICS
        measure_followup_refresh(event);
#endif
        watch_extra_render(event);
        return;
    }
    const auto code = lv_event_get_code(event);
    if (code == LV_EVENT_INVALIDATE_AREA) {
        const auto* display = static_cast<const lv_display_t*>(lv_event_get_target(event));
        const auto* area = static_cast<const lv_area_t*>(lv_event_get_param(event));
        if (!area || display->rendering_in_progress) return;
        ++m.invalidations;
        if (area->x1 == 0 && area->y1 == 0 && area->x2 == kWidth - 1 && area->y2 == kHeight - 1) {
            ++m.full_screen_invalidations;
        }
        bool contained = false;
        for (uint16_t i = 0; i < display->inv_p; ++i) {
            if (lv_area_is_in(area, &display->inv_areas[i], 0)) {
                contained = true;
                break;
            }
        }
        if (!contained && display->inv_p >= LV_INV_BUF_SIZE) ++m.invalidation_overflows;
    } else if (code == LV_EVENT_REFR_START) {
        m.refresh_started = esp_timer_get_time();
        m.render_started = m.draw_end = -1;
        draw_profile::totals = {};
#if DREAMPAD_TOUCH_DIAGNOSTICS
        if (navigation_trace.commit >= 0 && navigation_trace.setup >= 0)
            navigation_trace.refresh = m.refresh_started;
#endif
    } else if (code == LV_EVENT_RENDER_START) {
        m.render_started = esp_timer_get_time();
        draw_profile::active = true;
#if DREAMPAD_EXPERIMENTAL_BOUNCE_SOURCE
        const auto snapshot = bounce_fill_snapshot();
        m.isr_cycles_start = m.isr_cycles_end = snapshot.cycles;
        m.isr_calls_start = m.isr_calls_end = snapshot.calls;
        m.isr_core = snapshot.core;
#endif
    } else if (code == LV_EVENT_REFR_READY && m.flushes > 0) {
        const auto finished = esp_timer_get_time();
        m.pending = false;
        draw_profile::active = false;
        ESP_LOGI(kTag, "Page render: buffer_lines=%d double_buffer=%d setup_us=%" PRId64
                 " refresh_us=%" PRId64 " flush_us=%" PRId64
                 " flushes=%" PRIu32 " pixels=%" PRIu64 " commit_to_refresh_us=%" PRId64,
#if DREAMPAD_EXPERIMENTAL_SRAM_RENDER
                 static_cast<const lv_display_t*>(lv_event_get_target(event))->render_mode ==
                         LV_DISPLAY_RENDER_MODE_PARTIAL ? DREAMPAD_DRAW_BUFFER_LINES : kHeight,
                 lv_display_is_double_buffered(static_cast<lv_display_t*>(lv_event_get_target(event))),
#else
                 DREAMPAD_DOUBLE_BUFFER ? kHeight : DREAMPAD_DRAW_BUFFER_LINES, DREAMPAD_DOUBLE_BUFFER,
#endif
                 m.setup_us, finished - m.refresh_started,
                 m.flush_us, m.flushes, m.pixels, finished - m.commit_started);
        ESP_LOGI(kTag, "Page invalidations: requests=%" PRIu32 " full_screen=%" PRIu32
                 " overflows=%" PRIu32, m.invalidations, m.full_screen_invalidations,
                 m.invalidation_overflows);
        log_render_breakdown(m, finished - m.refresh_started);
        m.watch_since = finished;
        m.extra_invalidations = 0;
#if DREAMPAD_FOLLOWUP_DIAGNOSTICS
        protocol_update_records = 0;
        followup_render_records = 0;
#endif
#if DREAMPAD_TOUCH_DIAGNOSTICS
        auto& t = navigation_trace;
        t.ready_at(finished);
        if (t.active && !t.local_cache_requested && t.commit >= 0 && t.setup >= 0 &&
            t.refresh >= 0 && t.swap >= 0) {
            store_navigation_trace();
        }
#endif
    }
}
#endif

struct PageRequestContext {
    const std::array<char, UsbProbe::token_size>* nonce;
    const bool* has_nonce;
    const footer_revision_mode::Negotiation* footer_mode;
    PageCache* page_cache;
    cache_pin_protocol::Protocol* cache_pins;
    struct StagedPageRequest* staged;
    bool prepare_available;
    BitmapLocalNavigation* bitmap_navigation;
    const std::size_t* displayed_bitmap_slot;
    std::size_t* pending_bitmap_slot;
    LocalNavigationSession* local_session;
    struct LocalCacheRequest* local_request;
    const std::array<char, 64>* displayed_key;
    const ProfilePageProtocol* page_protocol;
    lv_async_cb_t local_ready = nullptr;
    void* local_ready_context = nullptr;
};

struct LocalCacheRequest {
    std::array<char, 33> source{};
    std::array<char, 65> source_key{};
    std::array<char, 65> target_key{};
    std::array<char, 9> action{};
    std::array<char, 33> context{};
    std::size_t index = SIZE_MAX;
    bool pending = false;
};

struct StagedPageRequest {
    std::array<char, 33> source_transfer{};
    std::array<char, 65> key{};
    std::size_t page_index = SIZE_MAX;
    int64_t rendered_at = -1;
    bool pending = false;
    bool active = false;
    bool invalidated = false;
};

enum class ActiveTransport { none, usb };
ActiveTransport active_transport = ActiveTransport::none;

bool send_frame(const char* frame, int length, std::size_t capacity)
{
    if (length <= 0 || static_cast<std::size_t>(length) >= capacity) return false;
    if (active_transport == ActiveTransport::usb) {
        return usb_serial_jtag_write_bytes(frame, static_cast<std::size_t>(length),
                                           std::max<TickType_t>(1, pdMS_TO_TICKS(20))) == length;
    }
    return false;
}

bool local_navigation_busy(const PageRequestContext& request)
{
    return (request.local_request && request.local_request->pending) ||
        (request.local_session && (request.local_session->state() == LocalNavigationSession::State::pending ||
                                   request.local_session->state() == LocalNavigationSession::State::resync));
}

bool queue_local_page(PageRequestContext& request, std::string_view source, std::string_view action,
                      std::string_view context, std::size_t index = SIZE_MAX)
{
#if DREAMPAD_EXPERIMENTAL_LOCAL_CACHE
    if (!*request.has_nonce || !request.page_cache || !request.cache_pins || !request.local_session ||
        !request.local_request || !request.displayed_key || !request.page_protocol ||
        request.page_protocol->active() || request.local_request->pending ||
        !request.local_session->accepts_source(source, {request.displayed_key->data(), 64})) return false;
    const auto key = request.cache_pins->hint(source, action, context);
    const auto* cached = request.page_cache->find(key);
    if (!cached || (index != SIZE_MAX && cached->page_index() != index) ||
        !cache_pin_protocol::Protocol::valid_action(action) || action.size() >= request.local_request->action.size() ||
        context.size() >= request.local_request->context.size()) return false;
    auto& local = *request.local_request;
    local = {};
    std::copy(source.begin(), source.end(), local.source.begin());
    std::copy(request.displayed_key->begin(), request.displayed_key->end(), local.source_key.begin());
    std::copy(key.begin(), key.end(), local.target_key.begin());
    std::copy(action.begin(), action.end(), local.action.begin());
    std::copy(context.begin(), context.end(), local.context.begin());
    local.index = index;
#if DREAMPAD_TOUCH_DIAGNOSTICS
    const char* kind = action == "next" ? "next" : action == "previous" ? "previous" :
        action == "home" ? "home" : action.starts_with("footer") ?
        (action == "footer0" ? "footer0" : "footer1") : action.starts_with("page") ? "page-select" :
        action.starts_with("prof") ? "profile-select" : "tile";
    navigation_trace.begin_local_cache(kind, esp_timer_get_time(),
                                       index == SIZE_MAX ? -1 : static_cast<int>(index));
    navigation_trace.set_id(navigation_trace.request_transfer, source);
#endif
    local.pending = true;
    // Runs before the refresh timer, so the released button is not rendered first.
    // The main loop remains a fallback if the timer cannot be allocated.
    if (request.local_ready) lv_async_call(request.local_ready, request.local_ready_context);
    return true;
#else
    (void)request;
    (void)source;
    (void)action;
    (void)context;
    (void)index;
    return false;
#endif
}

void queue_staged_page(
    PageRequestContext& request, const char* source_transfer, std::string_view action,
    std::string_view footer_revision, std::size_t expected_index = SIZE_MAX)
{
    if (!request.prepare_available || !request.page_cache || !request.cache_pins || !request.staged ||
        request.staged->pending || request.staged->active) return;
    const auto key = request.cache_pins->hint(source_transfer, action, footer_revision);
    const auto* cached = request.page_cache->find(key);
    if (!cached || (expected_index != SIZE_MAX && cached->page_index() != expected_index)) return;
    std::copy_n(source_transfer, 32, request.staged->source_transfer.begin());
    std::copy(key.begin(), key.end(), request.staged->key.begin());
    request.staged->page_index = cached->page_index();
    request.staged->invalidated = false;
    request.staged->pending = true;
}

bool request_profile_page(void* context, const char* transfer_id, std::size_t page_index, const char* action)
{
    auto& request = *static_cast<PageRequestContext*>(context);
    if (local_navigation_busy(request)) return false;
    if (*request.pending_bitmap_slot == SIZE_MAX) {
        const auto target = request.bitmap_navigation->target(*request.displayed_bitmap_slot, page_index, action);
        if (target != SIZE_MAX) {
            *request.pending_bitmap_slot = target;
#if DREAMPAD_TOUCH_DIAGNOSTICS
            navigation_trace.begin_local_bitmap(esp_timer_get_time(), static_cast<int>(page_index));
            navigation_trace.set_id(navigation_trace.request_transfer, transfer_id);
#endif
            return true;
        }
    } else {
        return false;
    }
    if (!*request.has_nonce) {
        return false;
    }
    if (queue_local_page(request, transfer_id, action, "-", page_index)) return true;
    char frame[128];
    const int length = std::snprintf(frame, sizeof(frame), "DREAMPAD/1 PAGE_REQUEST %.*s %s %u\n",
                                     static_cast<int>(request.nonce->size()), request.nonce->data(), transfer_id,
                                     static_cast<unsigned int>(page_index));
#if DREAMPAD_TOUCH_DIAGNOSTICS
    navigation_trace.begin("page", esp_timer_get_time(), static_cast<int>(page_index));
    navigation_trace.set_id(navigation_trace.request_transfer, transfer_id);
    navigation_trace.tx_started_at(esp_timer_get_time());
#endif
    const bool sent = send_frame(frame, length, sizeof(frame));
#if DREAMPAD_EXPERIMENTAL_NAV_PAUSE
    if (sent) pause_navigation_refresh();
#endif
#if DREAMPAD_TOUCH_DIAGNOSTICS
    navigation_trace.sent_at(sent, esp_timer_get_time());
#endif
    if (!sent) {
        if (request.staged) request.staged->pending = false;
        ESP_LOGW(kTag, "Page request could not be sent");
        return false;
    }
    queue_staged_page(request, transfer_id, action, "-", page_index);
    return true;
}

bool request_profile_list(void* context, const char* transfer_id, std::size_t offset)
{
    const auto& request = *static_cast<PageRequestContext*>(context);
    if (!*request.has_nonce || local_navigation_busy(request)) return false;
    char frame[160];
    const int length = std::snprintf(frame, sizeof(frame), "DREAMPAD/1 PROFILE_LIST_REQUEST %.*s %s %u\n",
                                     static_cast<int>(request.nonce->size()), request.nonce->data(), transfer_id,
                                     static_cast<unsigned>(offset));
    return send_frame(frame, length, sizeof(frame));
}

bool request_page_list(void* context, const char* transfer_id, std::size_t offset)
{
    const auto& request = *static_cast<PageRequestContext*>(context);
    if (!*request.has_nonce || local_navigation_busy(request)) return false;
    char frame[160];
    const int length = std::snprintf(frame, sizeof(frame), "DREAMPAD/1 PAGE_LIST_REQUEST %.*s %s %u\n",
                                     static_cast<int>(request.nonce->size()), request.nonce->data(), transfer_id,
                                     static_cast<unsigned>(offset));
    return send_frame(frame, length, sizeof(frame));
}

#if DREAMPAD_EXPERIMENTAL_LOCAL_CACHE
bool report_page_menu_close(void* context, const char* transfer_id)
{
    const auto& request = *static_cast<PageRequestContext*>(context);
    if (!*request.has_nonce) return false;
    char frame[128];
    const int length = std::snprintf(frame, sizeof(frame), "DREAMPAD/1 PAGE_MENU_CLOSED %.*s %s\n",
                                     static_cast<int>(request.nonce->size()), request.nonce->data(), transfer_id);
    return send_frame(frame, length, sizeof(frame));
}
#endif

bool request_home(void* context, const char* transfer_id)
{
    auto& request = *static_cast<PageRequestContext*>(context);
    if (!*request.has_nonce || local_navigation_busy(request)) return false;
    if (queue_local_page(request, transfer_id, "home", "-")) return true;
    char frame[128];
    const int length = std::snprintf(frame, sizeof(frame), "DREAMPAD/1 HOME_REQUEST %.*s %s\n",
                                     static_cast<int>(request.nonce->size()), request.nonce->data(), transfer_id);
#if DREAMPAD_TOUCH_DIAGNOSTICS
    navigation_trace.begin("home", esp_timer_get_time());
    navigation_trace.set_id(navigation_trace.request_transfer, transfer_id);
    navigation_trace.tx_started_at(esp_timer_get_time());
#endif
    const bool sent = send_frame(frame, length, sizeof(frame));
#if DREAMPAD_EXPERIMENTAL_NAV_PAUSE
    if (sent) pause_navigation_refresh();
#endif
#if DREAMPAD_TOUCH_DIAGNOSTICS
    navigation_trace.sent_at(sent, esp_timer_get_time());
#endif
    if (sent) queue_staged_page(request, transfer_id, "home", "-");
    return sent;
}

bool select_profile(void* context, const char* transfer_id, const char* revision, std::size_t index)
{
    auto& request = *static_cast<PageRequestContext*>(context);
    if (!*request.has_nonce || local_navigation_busy(request)) return false;
#if DREAMPAD_EXPERIMENTAL_LOCAL_CACHE
    char action[9];
    const int action_length = std::snprintf(action, sizeof(action), "prof%u", static_cast<unsigned>(index));
    if (action_length > 0 && static_cast<std::size_t>(action_length) < sizeof(action) &&
        queue_local_page(request, transfer_id, action, revision)) return true;
#endif
    char frame[192];
    const int length = std::snprintf(frame, sizeof(frame), "DREAMPAD/1 PROFILE_SELECT %.*s %s %s %u\n",
                                     static_cast<int>(request.nonce->size()), request.nonce->data(), transfer_id,
                                     revision, static_cast<unsigned>(index));
    return send_frame(frame, length, sizeof(frame));
}

bool select_page(void* context, const char* transfer_id, const char* revision, std::size_t index)
{
    auto& request = *static_cast<PageRequestContext*>(context);
    if (!*request.has_nonce || local_navigation_busy(request)) return false;
#if DREAMPAD_EXPERIMENTAL_LOCAL_CACHE
    char local_action[9];
    const int local_length = std::snprintf(local_action, sizeof(local_action), "page%u", static_cast<unsigned>(index));
    if (local_length > 0 && static_cast<std::size_t>(local_length) < sizeof(local_action) &&
        queue_local_page(request, transfer_id, local_action, revision, index)) return true;
#endif
    char frame[192];
    const int length = std::snprintf(frame, sizeof(frame), "DREAMPAD/1 PAGE_SELECT %.*s %s %s %u\n",
                                     static_cast<int>(request.nonce->size()), request.nonce->data(), transfer_id,
                                     revision, static_cast<unsigned>(index));
    const bool sent = send_frame(frame, length, sizeof(frame));
#if DREAMPAD_EXPERIMENTAL_LOCAL_CACHE
    if (sent && index < 10000) {
        char action[9];
        const int action_length = std::snprintf(action, sizeof(action), "page%u", static_cast<unsigned>(index));
        if (action_length > 0 && static_cast<std::size_t>(action_length) < sizeof(action))
            queue_staged_page(request, transfer_id, action, revision, index);
    }
#endif
    return sent;
}

bool report_button_press(void* context, const char* transfer_id, std::size_t slot)
{
    auto& request = *static_cast<PageRequestContext*>(context);
    if (!*request.has_nonce || local_navigation_busy(request)) {
        return false;
    }
#if DREAMPAD_EXPERIMENTAL_LOCAL_CACHE
    char action[9];
    const int action_length = std::snprintf(action, sizeof(action), "tile%u", static_cast<unsigned>(slot));
    if (action_length > 0 && static_cast<std::size_t>(action_length) < sizeof(action) &&
        queue_local_page(request, transfer_id, action, "-")) return true;
#endif
    char frame[128];
    const int length = std::snprintf(frame, sizeof(frame), "DREAMPAD/1 TILE_PRESS %.*s %s %u\n",
                                     static_cast<int>(request.nonce->size()), request.nonce->data(), transfer_id,
                                     static_cast<unsigned int>(slot));
    if (!send_frame(frame, length, sizeof(frame))) {
        ESP_LOGW(kTag, "Button press could not be sent");
        return false;
    }
    return true;
}

bool report_footer_press(void* context, const char* transfer_id, const char* revision, std::size_t slot)
{
    auto& request = *static_cast<PageRequestContext*>(context);
    if (!*request.has_nonce || local_navigation_busy(request) ||
        slot >= footer_navigation_protocol::button_count) return false;
    if (request.footer_mode->enabled() &&
        queue_local_page(request, transfer_id, slot == 0 ? "footer0" : "footer1", revision)) return true;
    char frame[256];
    const int length = (request.footer_mode->enabled() ||
                        *request.displayed_bitmap_slot < BitmapBootCache::capacity)
        ? std::snprintf(frame, sizeof(frame), "DREAMPAD/1 FOOTER_PRESS_V2 %.*s %s %s %u\n",
                        static_cast<int>(request.nonce->size()), request.nonce->data(), transfer_id, revision,
                        static_cast<unsigned>(slot))
        : std::snprintf(frame, sizeof(frame),
                        "DREAMPAD/1 FOOTER_PRESS %.*s %s %u\n"
                        "DREAMPAD/1 FOOTER_PRESS_V2 %.*s %s %s %u\n",
                        static_cast<int>(request.nonce->size()), request.nonce->data(), transfer_id,
                        static_cast<unsigned>(slot),
                        static_cast<int>(request.nonce->size()), request.nonce->data(), transfer_id, revision,
                        static_cast<unsigned>(slot));
#if DREAMPAD_TOUCH_DIAGNOSTICS
    navigation_trace.begin(slot == 0 ? "footer0" : "footer1", esp_timer_get_time());
    navigation_trace.set_id(navigation_trace.request_transfer, transfer_id);
    navigation_trace.tx_started_at(esp_timer_get_time());
#endif
    const bool sent = send_frame(frame, length, sizeof(frame));
#if DREAMPAD_EXPERIMENTAL_NAV_PAUSE
    if (sent) pause_navigation_refresh();
#endif
#if DREAMPAD_TOUCH_DIAGNOSTICS
    navigation_trace.sent_at(sent, esp_timer_get_time());
#endif
    if (sent && request.footer_mode->enabled())
        queue_staged_page(request, transfer_id, slot == 0 ? "footer0" : "footer1", revision);
    return sent;
}

bool report_button_long_press(void* context, const char* transfer_id, std::size_t slot)
{
    const auto& request = *static_cast<PageRequestContext*>(context);
    if (!*request.has_nonce || local_navigation_busy(request)) return false;
    char frame[128];
    const int length = std::snprintf(frame, sizeof(frame), "DREAMPAD/1 TILE_LONG %.*s %s %u\n",
                                     static_cast<int>(request.nonce->size()), request.nonce->data(), transfer_id,
                                     static_cast<unsigned int>(slot));
    if (!send_frame(frame, length, sizeof(frame))) {
        ESP_LOGW(kTag, "Long button press could not be sent");
        return false;
    }
    return true;
}

bool report_volume_change(void* context, const char* transfer_id, unsigned int value)
{
    const auto& request = *static_cast<PageRequestContext*>(context);
    if (!*request.has_nonce || local_navigation_busy(request) || value > 100) return false;
    char frame[128];
    const int length = std::snprintf(frame, sizeof(frame), "DREAMPAD/1 VOLUME_SET %.*s %s %u\n",
                                     static_cast<int>(request.nonce->size()), request.nonce->data(), transfer_id, value);
    return send_frame(frame, length, sizeof(frame));
}

void report_brightness_change(void* context, unsigned value)
{
    const auto& request = *static_cast<PageRequestContext*>(context);
    if (!*request.has_nonce) return;
    char frame[100];
    const int length = std::snprintf(frame, sizeof(frame), "DREAMPAD/1 DISPLAY_BRIGHTNESS_STATE %.*s %u\n",
                                     static_cast<int>(request.nonce->size()), request.nonce->data(), value);
    if (!send_frame(frame, length, sizeof(frame))) ESP_LOGW(kTag, "Display brightness state could not be sent");
}

void save_and_report_brightness(void* context, unsigned value)
{
    const auto error = brightness_storage::save(value);
    if (error != ESP_OK) ESP_LOGE(kTag, "Cannot save brightness: %s", esp_err_to_name(error));
    report_brightness_change(context, value);
}

bool report_volume_mute(void* context, const char* transfer_id, bool muted)
{
    const auto& request = *static_cast<PageRequestContext*>(context);
    if (!*request.has_nonce || local_navigation_busy(request)) return false;
    char frame[128];
    const int length = std::snprintf(frame, sizeof(frame), "DREAMPAD/1 VOLUME_MUTE %.*s %s %u\n",
                                     static_cast<int>(request.nonce->size()), request.nonce->data(), transfer_id,
                                     static_cast<unsigned int>(muted));
    return send_frame(frame, length, sizeof(frame));
}

[[noreturn]] void fail(const char* message)
{
    ESP_LOGE(kTag, "%s", message);
    std::abort();
}

uint32_t tick_ms()
{
    return static_cast<uint32_t>(esp_timer_get_time() / 1000);
}

#if DREAMPAD_EXPERIMENTAL_SRAM_RENDER
void require_writable_frame(const uint8_t* pixels)
{
    portENTER_CRITICAL(&bounce_source_lock);
    const auto sources = bounce_frame_source.sources();
    portEXIT_CRITICAL(&bounce_source_lock);
    if (!pixels || sources.tracking_failed || pixels == sources.active || pixels == sources.requested ||
        std::find(sources.reading.begin(), sources.reading.end(), pixels) != sources.reading.end())
        fail("SRAM render destination is still owned by the LCD");
}
#endif

#if DREAMPAD_DOUBLE_BUFFER
void set_render_buffers(lv_display_t* display, uint8_t* first, uint8_t* second)
{
#if DREAMPAD_EXPERIMENTAL_SRAM_RENDER
    partial_frame.reset();
    partial_render_target = nullptr;
    if (second) {
        if (!sram_draw_buffer || first != lcd_back_buffer || second != lcd_front_buffer)
            fail("Unexpected SRAM render frame binding");
        require_writable_frame(first);
        // Direct captures may have changed the off-screen frame independently.
        std::memcpy(first, second, kScreenBytes);
        partial_render_target = first;
        lv_display_set_buffers(display, sram_draw_buffer, nullptr, kBufferBytes, LV_DISPLAY_RENDER_MODE_PARTIAL);
        return;
    }
    require_writable_frame(first);
#endif
    lv_display_set_buffers(display, first, second, kScreenBytes, LV_DISPLAY_RENDER_MODE_DIRECT);
}
#endif

void flush(lv_display_t* display, const lv_area_t* area, uint8_t* pixels)
{
#if DREAMPAD_STATIC_HOME
    if (static_home.active && buffered_touch::view.load() != static_home.view)
        finish_static_home("view_changed");
    if (static_home.active && display->render_mode == LV_DISPLAY_RENDER_MODE_PARTIAL) {
        if (lv_display_flush_is_last(display)) ++static_home.skipped;
        lv_display_flush_ready(display);
        return;
    }
#endif
#if DREAMPAD_BOUNCE_STAGE_DIAGNOSTICS
    bounce_stage::Scope phase(bounce_stage::Phase::flush);
#endif
    auto* lcd = static_cast<esp_panel::drivers::LCD*>(lv_display_get_user_data(display));
#if DREAMPAD_RENDER_DIAGNOSTICS
#if DREAMPAD_FOLLOWUP_DIAGNOSTICS
    auto& measurement = followup_measurement.pending ? followup_measurement : render_measurement;
#else
    auto& measurement = render_measurement;
#endif
#endif
#if DREAMPAD_TOUCH_DIAGNOSTICS
    if (navigation_trace.active && navigation_trace.refresh >= 0 && navigation_trace.first_flush < 0)
        navigation_trace.first_flush = esp_timer_get_time();
#endif
#if DREAMPAD_INPUT_LATENCY_DIAGNOSTICS
    touch_latency.flush_start(esp_timer_get_time(), static_cast<uint32_t>(area->x2 - area->x1 + 1),
                              static_cast<uint32_t>(area->y2 - area->y1 + 1));
#endif
#if DREAMPAD_RENDER_DIAGNOSTICS
    const auto flush_started = esp_timer_get_time();
    if (measurement.pending && lv_display_flush_is_last(display)) {
        measurement.draw_end = flush_started;
#if DREAMPAD_EXPERIMENTAL_BOUNCE_SOURCE
        const auto snapshot = bounce_fill_snapshot();
        measurement.isr_cycles_end = snapshot.cycles;
        measurement.isr_calls_end = snapshot.calls;
        measurement.isr_core = snapshot.core;
#endif
    }
#endif
#if DREAMPAD_DOUBLE_BUFFER
#if DREAMPAD_EXPERIMENTAL_SRAM_RENDER
    const bool partial = display->render_mode == LV_DISPLAY_RENDER_MODE_PARTIAL;
    if (partial) {
        if (!display->buf_act || pixels != display->buf_act->data ||
            partial_render_target != lcd_back_buffer || speculative_render)
            fail("Unexpected SRAM partial flush");
        require_writable_frame(partial_render_target);
        if (!partial_frame.write({partial_render_target, kScreenBytes},
                {area->x1, area->y1, area->x2, area->y2},
                {pixels, display->buf_act->data_size}, display->buf_act->header.stride))
            fail("Invalid SRAM partial flush area or stride");
        pixels = partial_render_target;
    }
#endif
    if (lv_display_flush_is_last(display)) {
        if (speculative_render) {
            speculative_frame = pixels;
        } else {
            if (!PageFrameCache::swap_lvgl(lcd_front_buffer, lcd_back_buffer, pixels))
                fail("Unexpected LVGL frame buffer");
            if (!switch_frame_buffer(lcd, pixels)) {
                fail("LCD frame buffer switch failed");
            }
#if DREAMPAD_TOUCH_DIAGNOSTICS
            if (navigation_trace.active && navigation_trace.refresh >= 0 && navigation_trace.swap < 0)
                navigation_trace.swap = esp_timer_get_time();
#endif
            // The normal two-completion wait covers an ISR race and DMA prefetch.
            xSemaphoreTake(refresh_semaphore, 0);
#if DREAMPAD_TOUCH_DIAGNOSTICS
            if (navigation_trace.active && navigation_trace.swap >= 0 && navigation_trace.wait_start < 0)
                navigation_trace.wait_start = esp_timer_get_time();
#endif
#if DREAMPAD_INPUT_LATENCY_DIAGNOSTICS
            touch_latency.wait_start(esp_timer_get_time());
#endif
#if DREAMPAD_TOUCH_DIAGNOSTICS
            last_display_wait_start = esp_timer_get_time();
            last_display_wait_end = -1;
            navigation_trace.local_wait_started_at(last_display_wait_start);
#endif
#if CONFIG_APPTRACE_SV_ENABLE
            SEGGER_SYSVIEW_OnUserStart(2);
#endif
            for (int i = 0; i < kRefreshWaitCount; ++i) {
                if (xSemaphoreTake(refresh_semaphore, pdMS_TO_TICKS(1000)) != pdTRUE) {
                    fail("LCD frame buffer refresh timed out");
                }
#if DREAMPAD_TOUCH_DIAGNOSTICS
                last_display_wait_end = esp_timer_get_time();
#endif
#if DREAMPAD_INPUT_LATENCY_DIAGNOSTICS
                touch_latency.wait_complete(esp_timer_get_time(), i == 1);
#endif
#if DREAMPAD_TOUCH_DIAGNOSTICS
                if (navigation_trace.active && navigation_trace.swap >= 0) {
                    if (i == 0) navigation_trace.vsync1 = esp_timer_get_time();
                    else navigation_trace.vsync2 = esp_timer_get_time();
                }
#endif
            }
#if DREAMPAD_TOUCH_DIAGNOSTICS
            navigation_trace.local_wait_finished_at(last_display_wait_end);
#endif
#if DREAMPAD_BUFFERED_TOUCH
            buffered_touch::frame_presented();
#endif
#if CONFIG_APPTRACE_SV_ENABLE
            SEGGER_SYSVIEW_OnUserStop(2);
#endif
#if DREAMPAD_EXPERIMENTAL_SRAM_RENDER
            if (partial) {
                require_writable_frame(lcd_back_buffer);
                if (!partial_frame.synchronize({lcd_back_buffer, kScreenBytes}, {lcd_front_buffer, kScreenBytes}))
                    fail("SRAM render frame synchronization failed");
                partial_render_target = lcd_back_buffer;
            }
#endif
        }
    }
#else
#if DREAMPAD_TOUCH_DIAGNOSTICS
    if (navigation_trace.active && navigation_trace.refresh >= 0)
        navigation_trace.first_flush = navigation_trace.swap = esp_timer_get_time();
#endif
    if (!lcd->drawBitmap(area->x1, area->y1, area->x2 - area->x1 + 1,
                         area->y2 - area->y1 + 1, pixels)) {
        fail("LCD draw failed");
    }
#endif
#if DREAMPAD_RENDER_DIAGNOSTICS
    if (measurement.pending) {
        measurement.flush_us += esp_timer_get_time() - flush_started;
        ++measurement.flushes;
        measurement.pixels += static_cast<uint64_t>(area->x2 - area->x1 + 1) *
                              static_cast<uint64_t>(area->y2 - area->y1 + 1);
    }
#endif
#if DREAMPAD_INPUT_LATENCY_DIAGNOSTICS
    touch_latency.flush_complete(esp_timer_get_time(), lv_display_flush_is_last(display));
#endif
    lv_display_flush_ready(display);
}

#if DREAMPAD_BUFFERED_TOUCH
void capture_touch(void* arg)
{
    auto* device = static_cast<esp_panel::drivers::Touch*>(arg);
    const auto io = device->getBus()->getControlPanelHandle();
    bool down = false, failed = false;
    int x = 0, y = 0;
    for (;;) {
        ulTaskNotifyTake(pdTRUE, (down || failed) ? pdMS_TO_TICKS(20) : portMAX_DELAY);
        buffered_touch::Sample s{};
        s.view_id = buffered_touch::view.load();
#if DREAMPAD_INPUT_LATENCY_DIAGNOSTICS || DREAMPAD_TOUCH_DIAGNOSTICS
        s.start = esp_timer_get_time();
#endif
#if DREAMPAD_TOUCH_DIAGNOSTICS
        s.seq_start = touch_irq_sequence_snapshot();
        s.irq = touch_irq_timestamp_us.exchange(0, std::memory_order_relaxed);
#endif
        uint8_t status{};
        esp_panel::drivers::TouchPoint point{};
        // The GT911 driver returns zero both for "no new report" and for release.
        // Only consume a fresh coordinate report, including its explicit zero contacts.
        if (esp_lcd_panel_io_rx_param(io, 0x814e, &status, 1) != ESP_OK) s.count = -1;
        else if (!(status & 0x80)) continue;
        else s.count = device->readPoints(&point, 1, 0);
#if DREAMPAD_INPUT_LATENCY_DIAGNOSTICS || DREAMPAD_TOUCH_DIAGNOSTICS
        s.end = esp_timer_get_time();
#endif
#if DREAMPAD_TOUCH_DIAGNOSTICS
        s.seq_end = touch_irq_sequence_snapshot();
#endif
        if (s.count < 0) {
            if (failed) continue;
            ESP_LOGE(kTag, "Buffered touch read failed; cancelling contact");
            failed = true;
        } else if (failed) {
            ESP_LOGI(kTag, "Buffered touch recovered");
            failed = false;
        }
        if (s.count > 0) {
            s.x = point.x;
            s.y = point.y;
            if (down && x == s.x && y == s.y) continue;
            x = s.x;
            y = s.y;
        }
#if DREAMPAD_INPUT_LATENCY_DIAGNOSTICS
        if (input_refresh_active.load() && s.count >= 0) {
            if (!down && s.count) ++presses_in_refresh;
            if (down && !s.count) ++releases_in_refresh;
        }
#endif
        down = s.count > 0;
        portENTER_CRITICAL(&touch_buffer_lock);
        const bool queued = touch_buffer.push(s);
        portEXIT_CRITICAL(&touch_buffer_lock);
        if (queued) xTaskNotifyGive(input_ui_task);
    }
}
#endif

void read_touch(lv_indev_t* input, lv_indev_data_t* data)
{
#if DREAMPAD_BUFFERED_TOUCH
    static buffered_touch::Sample held{};
    buffered_touch::Sample sample{};
    portENTER_CRITICAL(&touch_buffer_lock);
    const bool fresh = touch_buffer.pop(sample);
    data->continue_reading = touch_buffer.pending();
    portEXIT_CRITICAL(&touch_buffer_lock);
    if (!fresh) sample = held;
#if DREAMPAD_STATIC_HOME
    if (static_home.active && sample.count > 0) finish_static_home("touch");
#endif
    const bool stale = (sample.count > 0 || held.count > 0) &&
        ((sample.view_id & 1) || sample.view_id != buffered_touch::view.load());
    if (sample.cancel || stale) {
#if DREAMPAD_INPUT_LATENCY_DIAGNOSTICS
        if (stale && fresh) ++input_stale;
#endif
        lv_indev_wait_release(input);
        data->state = LV_INDEV_STATE_RELEASED;
        held = {};
#if DREAMPAD_INPUT_LATENCY_DIAGNOSTICS
        if (touch_latency.down()) touch_latency.sample(esp_timer_get_time(), false, 0);
#endif
#if DREAMPAD_TOUCH_DIAGNOSTICS
        if (navigation_trace.down) navigation_trace.touch(false, esp_timer_get_time(), -1);
#endif
        return;
    }
    data->state = sample.count ? LV_INDEV_STATE_PRESSED : LV_INDEV_STATE_RELEASED;
    if (sample.count) { data->point.x = sample.x; data->point.y = sample.y; }
    if (!fresh) return;
    held = sample;
#if DREAMPAD_INPUT_LATENCY_DIAGNOSTICS || DREAMPAD_TOUCH_DIAGNOSTICS
    const int count = sample.count;
    const auto read_started = sample.start, read_finished = sample.end;
#endif
#if DREAMPAD_TOUCH_DIAGNOSTICS
    const auto read_start_irq_seq = sample.seq_start, read_end_irq_seq = sample.seq_end;
#endif
#else
    esp_panel::drivers::TouchPoint point;
    auto* touch = static_cast<esp_panel::drivers::Touch*>(lv_indev_get_user_data(input));
#if DREAMPAD_TOUCH_DIAGNOSTICS
    const auto read_start_irq_seq = touch_irq_sequence_snapshot();
#endif
#if DREAMPAD_INPUT_LATENCY_DIAGNOSTICS || DREAMPAD_TOUCH_DIAGNOSTICS
    const auto read_started = esp_timer_get_time();
#endif
#if CONFIG_APPTRACE_SV_ENABLE
    SEGGER_SYSVIEW_OnUserStart(1);
#endif
    const int count = touch->readPoints(&point, 1, 0);
#if CONFIG_APPTRACE_SV_ENABLE
    SEGGER_SYSVIEW_OnUserStop(1);
#endif
#if DREAMPAD_INPUT_LATENCY_DIAGNOSTICS || DREAMPAD_TOUCH_DIAGNOSTICS
    const auto read_finished = esp_timer_get_time();
#endif
#endif
#if DREAMPAD_INPUT_LATENCY_DIAGNOSTICS
    if (count > 0 && !touch_latency.down()) {
        if (touch_report_ready) {
            store_touch_latency(true);
            touch_report_ready = false;
        } else if (touch_latency.active()) {
            store_touch_latency(false);
        }
    }
    touch_latency.sample(read_finished, count > 0, read_finished - read_started);
#endif
#if !DREAMPAD_BUFFERED_TOUCH
#if DREAMPAD_TOUCH_DIAGNOSTICS
    const auto read_end_irq_seq = touch_irq_sequence_snapshot();
#endif
    static bool failed = false;
    if (count < 0) {
#if DREAMPAD_TOUCH_DIAGNOSTICS
        navigation_trace = {};
        touch_irq_timestamp_us.store(0, std::memory_order_relaxed);
#endif
        if (!failed) {
            ESP_LOGE(kTag, "Touch read failed");
            failed = true;
        }
        data->state = LV_INDEV_STATE_RELEASED;
        return;
    }
    if (failed) {
        ESP_LOGI(kTag, "Touch read recovered");
        failed = false;
    }
    data->state = count ? LV_INDEV_STATE_PRESSED : LV_INDEV_STATE_RELEASED;
#endif
#if DREAMPAD_TOUCH_DIAGNOSTICS
#if DREAMPAD_BUFFERED_TOUCH
    const uint32_t irq_us = sample.irq;
#else
    uint32_t irq_us = 0;
    if (count > 0) irq_us = touch_irq_timestamp_us.exchange(0, std::memory_order_relaxed);
    else touch_irq_timestamp_us.store(0, std::memory_order_relaxed);
#endif
    const auto irq_consumed_at = esp_timer_get_time();
    const auto irq_consumed_seq = touch_irq_sequence_snapshot();
#if DREAMPAD_INPUT_LATENCY_DIAGNOSTICS
    const auto detected_at = read_finished;
#else
    const auto detected_at = esp_timer_get_time();
#endif
    const auto irq_delta = static_cast<uint32_t>(static_cast<uint32_t>(detected_at) - irq_us);
    const auto irq_time = irq_us ? detected_at - irq_delta : -1;
    if (count > 0 && !navigation_trace.down) {
        if (navigation_trace.active) {
            navigation_trace.path = navigation_trace.local_cache_requested ? "cache-local-interrupted" : "interrupted";
            store_navigation_trace();
        }
        touch_read_context = {read_started, read_finished, last_unpressed_read, touch_handler_start,
                              last_handler_end, last_notify_wake, last_display_wait_start,
                              last_display_wait_end, irq_time, irq_consumed_at,
                              last_unpressed_irq_seq, read_start_irq_seq, read_end_irq_seq,
                              irq_consumed_seq};
    } else if (count == 0) {
        last_unpressed_read = detected_at;
        last_unpressed_irq_seq = read_end_irq_seq;
    }
    navigation_trace.touch(count > 0, detected_at, irq_time);
#endif
#if !DREAMPAD_BUFFERED_TOUCH
    if (count) {
        data->point.x = point.x;
        data->point.y = point.y;
    }
#endif
}

#if DREAMPAD_EXPERIMENTAL_LCD_CORE1
struct LcdInitTaskContext {
    esp_panel::drivers::LCD* lcd;
    SemaphoreHandle_t done;
    bool success;
};

void lcd_init_on_core1(void* argument)
{
    auto* context = static_cast<LcdInitTaskContext*>(argument);
    ESP_LOGI(kTag, "Initializing LCD on core %d", xPortGetCoreID());
    context->success = xPortGetCoreID() == 1 && context->lcd->init();
    xSemaphoreGive(context->done);
    vTaskDelete(nullptr);
}

bool initialize_lcd_on_core1(esp_panel::drivers::LCD* lcd)
{
    static StaticSemaphore_t done_storage;
    static LcdInitTaskContext context{};
    context = {lcd, xSemaphoreCreateBinaryStatic(&done_storage), false};
    if (!context.lcd || !context.done) return false;
    if (xTaskCreatePinnedToCore(lcd_init_on_core1, "lcd_init", 8192, &context, 2, nullptr, 1) != pdPASS)
        return false;
    if (xSemaphoreTake(context.done, portMAX_DELAY) != pdTRUE) return false;
    return context.success;
}

esp_panel::board::BoardConfig::FunctionStageCallback previous_lcd_pre_begin = nullptr;

bool prepare_lcd_on_core1(void* argument)
{
    if (previous_lcd_pre_begin && !previous_lcd_pre_begin(argument)) return false;
    auto* board = static_cast<esp_panel::board::Board*>(argument);
    return board && initialize_lcd_on_core1(board->getLCD());
}
#endif

}

extern "C" void app_main()
{
    ESP_LOGI(kTag, "Firmware %s reset_reason=%d", esp_app_get_description()->version,
             static_cast<int>(esp_reset_reason()));
#if DREAMPAD_DOUBLE_BUFFER && DREAMPAD_EXPERIMENTAL_SINGLE_REFRESH_WAIT
    ESP_LOGW(kTag, "Experimental LCD synchronization: waiting for one frame completion");
#endif
    if (!esp_psram_is_initialized()) {
        fail("PSRAM is not initialized");
    }
    ESP_LOGI(kTag, "PSRAM available to heap: %u bytes",
             static_cast<unsigned int>(heap_caps_get_total_size(MALLOC_CAP_SPIRAM)));
#if DREAMPAD_EXPERIMENTAL_LOCAL_CACHE && DREAMPAD_INPUT_LATENCY_DIAGNOSTICS
    memory_trace.startup(0, memory_sample("before_buffers"));
#endif
#if DREAMPAD_EXPERIMENTAL_BOUNCE_SOURCE
    ESP_LOGW(kTag, "Experimental LCD bounce source: frame changes take effect at a frame boundary");
    esp_panel::board::Board default_board;
    auto board_config = default_board.getConfig();
    if (!board_config.lcd) fail("LCD configuration unavailable");
    auto* rgb_config = std::get_if<esp_panel::drivers::BusRGB::Config>(&board_config.lcd->bus_config);
    if (!rgb_config) fail("Expected RGB LCD configuration");
    rgb_config->convertPartialToFull();
#if DREAMPAD_EXPERIMENTAL_LCD_CORE1
    if (rgb_config->isControlPanelValid()) fail("LCD core 1 experiment requires a direct RGB panel");
    constexpr auto pre_lcd = esp_panel::board::BoardConfig::STAGE_CALLBACK_PRE_LCD_BEGIN;
    previous_lcd_pre_begin = board_config.stage_callbacks[pre_lcd];
    board_config.stage_callbacks[pre_lcd] = prepare_lcd_on_core1;
#endif
    auto* panel_config = std::get_if<esp_panel::drivers::BusRGB::RefreshPanelFullConfig>(
        &rgb_config->refresh_panel);
    if (!panel_config || panel_config->bounce_buffer_size_px == 0)
        fail("LCD bounce buffer configuration unavailable");
    const uint32_t board_pclk_hz = panel_config->timings.pclk_hz;
    panel_config->timings.pclk_hz = DREAMPAD_LCD_PCLK_HZ;
    ESP_LOGI(kTag, "LCD PCLK: %" PRIu32 " Hz (board default %" PRIu32 " Hz)",
             panel_config->timings.pclk_hz, board_pclk_hz);
#if DREAMPAD_LCD_BOUNCE_LINES
    panel_config->bounce_buffer_size_px = kWidth * DREAMPAD_LCD_BOUNCE_LINES;
#endif
    panel_config->flags.no_fb = 1;
    panel_config->flags.double_fb = 0;
    panel_config->num_fbs = 0;
    esp_panel::board::Board board(board_config);
    framebuffer_a = static_cast<uint8_t*>(heap_caps_calloc(1, kScreenBytes, MALLOC_CAP_SPIRAM | MALLOC_CAP_8BIT));
    framebuffer_b = static_cast<uint8_t*>(heap_caps_calloc(1, kScreenBytes, MALLOC_CAP_SPIRAM | MALLOC_CAP_8BIT));
    refresh_semaphore = xSemaphoreCreateBinaryStatic(&refresh_semaphore_storage);
    if (!framebuffer_a || !framebuffer_b || !refresh_semaphore)
        fail("Experimental LCD buffers unavailable");
    bounce_frame_source.initialize(framebuffer_a);
#else
    esp_panel::board::Board board;
#endif
    if (!board.init()) {
        fail("Board initialization failed");
    }
#if DREAMPAD_LCD_BOUNCE_LINES
    constexpr auto bounce_caps = MALLOC_CAP_INTERNAL | MALLOC_CAP_DMA | MALLOC_CAP_8BIT;
    ESP_LOGI(kTag, "LCD bounce buffers: lines=%d bytes_each=%d dma_free=%u dma_largest=%u",
             DREAMPAD_LCD_BOUNCE_LINES, kWidth * DREAMPAD_LCD_BOUNCE_LINES * 2,
             static_cast<unsigned>(heap_caps_get_free_size(bounce_caps)),
             static_cast<unsigned>(heap_caps_get_largest_free_block(bounce_caps)));
#endif
#if DREAMPAD_DOUBLE_BUFFER && !DREAMPAD_EXPERIMENTAL_BOUNCE_SOURCE
    if (!board.getLCD() || !board.getLCD()->configFrameBufferNumber(2)) {
        fail("LCD double buffer configuration failed");
    }
#endif
    if (!board.begin()) {
        fail("Board initialization failed");
    }
    if (!board.getLCD() || !board.getTouch() ||
        board.getLCD()->getFrameWidth() != kWidth || board.getLCD()->getFrameHeight() != kHeight) {
        fail("Expected 1024x600 LCD and touch are unavailable");
    }

#if DREAMPAD_EXPERIMENTAL_BOUNCE_SOURCE
    esp_lcd_rgb_panel_event_callbacks_t callbacks{};
    callbacks.on_bounce_empty = fill_bounce_buffer;
    callbacks.on_frame_buf_complete = bounce_frame_finished;
#if DREAMPAD_EXPERIMENTAL_LOCAL_CACHE && DREAMPAD_TOUCH_DIAGNOSTICS
    callbacks.on_vsync = bounce_vsync;
#endif
    if (esp_lcd_rgb_panel_register_event_callbacks(board.getLCD()->getRefreshPanelHandle(), &callbacks, nullptr) != ESP_OK)
        fail("Experimental LCD callbacks unavailable");
#endif
    lv_init();
    lv_tick_set_cb(tick_ms);
    auto* display = lv_display_create(kWidth, kHeight);
#if DREAMPAD_DOUBLE_BUFFER
#if !DREAMPAD_EXPERIMENTAL_BOUNCE_SOURCE
    framebuffer_a = static_cast<uint8_t*>(board.getLCD()->getFrameBufferByIndex(0));
    framebuffer_b = static_cast<uint8_t*>(board.getLCD()->getFrameBufferByIndex(1));
#endif
    auto* draw_buffer = framebuffer_b;
    auto* second_buffer = framebuffer_a;
    lcd_front_buffer = framebuffer_a;
    lcd_back_buffer = framebuffer_b;
#if !DREAMPAD_EXPERIMENTAL_BOUNCE_SOURCE
    refresh_semaphore = xSemaphoreCreateBinaryStatic(&refresh_semaphore_storage);
#endif
    if (!display || !draw_buffer || !second_buffer || !refresh_semaphore) {
        fail("LCD double buffer initialization failed");
    }
#if !DREAMPAD_EXPERIMENTAL_BOUNCE_SOURCE
    if (!board.getLCD()->attachRefreshFinishCallback(on_refresh_finished))
        fail("LCD refresh callback initialization failed");
#endif
#else
    auto* draw_buffer = heap_caps_malloc(kBufferBytes, MALLOC_CAP_SPIRAM | MALLOC_CAP_8BIT);
    if (!display || !draw_buffer) {
        fail("LVGL display or draw buffer allocation failed");
    }
#endif
    lv_display_set_color_format(display, LV_COLOR_FORMAT_RGB565);
    lv_display_set_user_data(display, board.getLCD());
#if DREAMPAD_DOUBLE_BUFFER
#if DREAMPAD_EXPERIMENTAL_SRAM_RENDER
    sram_draw_buffer = static_cast<uint8_t*>(
        heap_caps_aligned_alloc(64, kBufferBytes, MALLOC_CAP_INTERNAL | MALLOC_CAP_8BIT));
    if (!sram_draw_buffer) fail("Internal SRAM draw buffer allocation failed");
    ESP_LOGI(kTag, "LVGL SRAM render buffer: bytes=%u full_width_lines=%d",
             static_cast<unsigned>(kBufferBytes), DREAMPAD_DRAW_BUFFER_LINES);
#endif
    set_render_buffers(display, draw_buffer, second_buffer);
#else
    lv_display_set_buffers(display, draw_buffer, nullptr, kBufferBytes, LV_DISPLAY_RENDER_MODE_PARTIAL);
#endif
    lv_display_set_flush_cb(display, flush);
#if DREAMPAD_BOUNCE_STAGE_DIAGNOSTICS
    lv_display_add_event_cb(display, measure_bounce_refresh, LV_EVENT_ALL, nullptr);
#endif
    auto* refresh_timer = lv_display_get_refr_timer(display);
    if (!refresh_timer) fail("LVGL refresh timer unavailable");
#if DREAMPAD_EXPERIMENTAL_NAV_PAUSE
    navigation_refresh_timer = refresh_timer;
#endif
#if DREAMPAD_RENDER_DIAGNOSTICS
    lv_display_add_event_cb(display, measure_refresh, LV_EVENT_ALL, nullptr);
#endif
#if DREAMPAD_INPUT_LATENCY_DIAGNOSTICS
    lv_display_add_event_cb(display, touch_latency_refresh, LV_EVENT_ALL, nullptr);
#endif

    auto* touch = lv_indev_create();
    if (!touch) {
        fail("LVGL touch input allocation failed");
    }
    lv_indev_set_type(touch, LV_INDEV_TYPE_POINTER);
    lv_indev_set_long_press_time(touch, 1000);
    lv_indev_set_user_data(touch, board.getTouch());
    lv_indev_set_display(touch, display);
    lv_indev_set_read_cb(touch, read_touch);
    auto* touch_read_timer = lv_indev_get_read_timer(touch);
    if (!touch_read_timer) {
        fail("LVGL touch read timer unavailable");
    }
    if (board.getTouch()->isInterruptEnabled()) {
#if DREAMPAD_BUFFERED_TOUCH
        input_ui_task = xTaskGetCurrentTaskHandle();
        if (xTaskCreatePinnedToCore(capture_touch, "gt911", 4096, board.getTouch(),
                uxTaskPriorityGet(nullptr) + 1, &touch_task_handle, 0) != pdPASS)
            fail("Buffered touch task allocation failed");
#else
        touch_task_handle = xTaskGetCurrentTaskHandle();
#endif
        if (!board.getTouch()->attachInterruptCallback(on_touch_interrupt)) {
            fail("Touch interrupt callback initialization failed");
        }
#if DREAMPAD_BUFFERED_TOUCH
        xTaskNotifyGive(touch_task_handle);
#endif
    } else {
#if DREAMPAD_BUFFERED_TOUCH
        fail("Buffered touch requires GT911 interrupt");
#else
        ESP_LOGW(kTag, "Touch interrupt unavailable; using periodic input reads");
#endif
    }
#if DREAMPAD_INPUT_LATENCY_DIAGNOSTICS
    lv_indev_add_event_cb(touch, touch_latency_event, LV_EVENT_PRESSED, nullptr);
#endif

    auto* staging_icons = static_cast<uint8_t*>(
        heap_caps_malloc(ProfilePageProtocol::icon_buffer_bytes, MALLOC_CAP_SPIRAM | MALLOC_CAP_8BIT));
    auto* displayed_icons = static_cast<uint8_t*>(
        heap_caps_malloc(ProfilePageProtocol::icon_buffer_bytes, MALLOC_CAP_SPIRAM | MALLOC_CAP_8BIT));
    if (!staging_icons || !displayed_icons) {
        fail("Profile icon buffer allocation failed");
    }
    const auto cache_caps = MALLOC_CAP_SPIRAM | MALLOC_CAP_8BIT;
#if DREAMPAD_EXPERIMENTAL_LOCAL_CACHE
    uint8_t* bitmap_storage = nullptr;
#elif DREAMPAD_DOUBLE_BUFFER
    auto* bitmap_storage = static_cast<uint8_t*>(
        heap_caps_malloc(BitmapBootCache::capacity * kScreenBytes, cache_caps));
#else
    uint8_t* bitmap_storage = nullptr;
#endif
    BitmapBootCache bitmap_cache(bitmap_storage, bitmap_storage ? BitmapBootCache::capacity * kScreenBytes : 0,
                                 kScreenBytes);
#if DREAMPAD_EXPERIMENTAL_LOCAL_CACHE
    portENTER_CRITICAL(&bounce_source_lock);
    const auto sources = bounce_frame_source.sources();
    const bool display_buffers_available = lcd_front_buffer && lcd_back_buffer &&
        lcd_front_buffer != lcd_back_buffer && !sources.tracking_failed &&
        lcd_back_buffer != sources.active && lcd_back_buffer != sources.requested &&
        std::find(sources.reading.begin(), sources.reading.end(), lcd_back_buffer) == sources.reading.end();
    portEXIT_CRITICAL(&bounce_source_lock);
    if (!display_buffers_available) fail("LCD buffer ownership initialization failed");
#if DREAMPAD_INPUT_LATENCY_DIAGNOSTICS
    memory_trace.startup(1, memory_sample("after_buffers"));
#endif
#endif
    PageCache* page_cache = nullptr;
    if (DREAMPAD_EXPERIMENTAL_LOCAL_CACHE || bitmap_cache.available()) {
        auto* memory = heap_caps_malloc(sizeof(PageCache), cache_caps);
        if (memory) page_cache = new (memory) PageCache{};
    }
    constexpr std::size_t cache_reserve = DREAMPAD_EXPERIMENTAL_LOCAL_CACHE
        ? 512 * 1024 : 1024 * 1024;
    const auto free_psram = heap_caps_get_free_size(cache_caps);
    const auto largest = heap_caps_get_largest_free_block(cache_caps);
    constexpr std::size_t icon_block_bytes =
        ProfilePageProtocol::grid_icon_width * ProfilePageProtocol::grid_icon_height * 2;
    const std::size_t cache_count = free_psram > cache_reserve
        ? std::min({IconCache::max_slots, (free_psram - cache_reserve) / icon_block_bytes,
                    largest / icon_block_bytes})
        : 0;
    auto* cached_icons = cache_count ? static_cast<uint8_t*>(
        heap_caps_malloc(cache_count * icon_block_bytes, cache_caps)) : nullptr;
    static IconCache icon_cache;
    icon_cache.initialize(cached_icons, cached_icons ? cache_count : 0, icon_block_bytes);
#if DREAMPAD_EXPERIMENTAL_LOCAL_CACHE && DREAMPAD_INPUT_LATENCY_DIAGNOSTICS
    memory_trace.set_icon_cache_blocks(cached_icons ? cache_count : 0);
#endif
    if (!cached_icons) {
        ESP_LOGW(kTag, "Icon cache unavailable; using uncached transfers");
    } else {
        ESP_LOGI(kTag, "Icon cache capacity: %u blocks, %u bytes per block, %u metadata bytes",
                 static_cast<unsigned int>(cache_count), static_cast<unsigned int>(icon_block_bytes),
                 static_cast<unsigned int>(sizeof(icon_cache)));
    }
    const auto cache_icon = [&](const IconCache::Digest& digest, uint32_t crc, const uint8_t* pixels,
                                std::size_t size) {
        if (!icon_cache.put(digest, crc, pixels, size) && cached_icons)
            ESP_LOGW(kTag, "Icon cache cannot store %u-byte icon", static_cast<unsigned int>(size));
    };
#if DREAMPAD_EXPERIMENTAL_LOCAL_CACHE && DREAMPAD_INPUT_LATENCY_DIAGNOSTICS
    memory_trace.startup(2, memory_sample("after_caches", true));
#endif
    // These long-lived objects are too large for the main task's stack.
    static DemoUI ui(displayed_icons);
    ui.create(lv_screen_active());
#if DREAMPAD_IDLE_REDRAW && DREAMPAD_RENDER_DIAGNOSTICS
    idle_ui = &ui;
#endif
    ui.set_boot_message((DREAMPAD_EXPERIMENTAL_LOCAL_CACHE || bitmap_cache.available()) && page_cache
                        ? (DREAMPAD_EXPERIMENTAL_LOCAL_CACHE ? "Your workspace, at a touch"
                           : "Preparing cached pages - waiting for computer")
                        : "Cannot prepare cached pages - insufficient memory");
#if DREAMPAD_TOUCH_DIAGNOSTICS
    ui.set_navigation_click_handler(navigation_click, nullptr);
#endif
    const auto nvs_error = nvs_flash_init();
    if (nvs_error != ESP_OK) {
        ESP_LOGE(kTag, "Cannot initialize NVS: %s", esp_err_to_name(nvs_error));
    }
    unsigned stored_brightness = 100;
    const auto brightness_error = brightness_storage::load(stored_brightness);
    if (brightness_error == ESP_OK) {
        ui.set_display_brightness(stored_brightness);
    } else if (brightness_error != ESP_ERR_NVS_NOT_FOUND) {
        ESP_LOGE(kTag, "Cannot restore brightness: %s", esp_err_to_name(brightness_error));
    }

    SdIconCache sd_cache;
    auto* sd_scratch = sd_cache.initialize(board) ? static_cast<uint8_t*>(
        heap_caps_malloc(ProfilePageProtocol::icon_bytes, MALLOC_CAP_SPIRAM | MALLOC_CAP_8BIT)) : nullptr;
    if (sd_cache.available() && !sd_scratch) {
        ESP_LOGW(kTag, "SD cache unavailable: cannot allocate icon buffer");
    }
    if (!page_cache) ESP_LOGE(kTag, "Required page cache unavailable");
#if DREAMPAD_DOUBLE_BUFFER && !DREAMPAD_EXPERIMENTAL_LOCAL_CACHE
    if (page_cache) {
        speculative_buffer = static_cast<uint8_t*>(
            heap_caps_malloc(kScreenBytes, MALLOC_CAP_SPIRAM | MALLOC_CAP_8BIT));
        if (!speculative_buffer) ESP_LOGW(kTag, "Speculative page buffer unavailable");
    }
#endif

    temperature_sensor_handle_t temperature_sensor = nullptr;
    temperature_sensor_config_t temperature_config = TEMPERATURE_SENSOR_CONFIG_DEFAULT(-10, 80);
    auto temperature_error = temperature_sensor_install(&temperature_config, &temperature_sensor);
    if (temperature_error == ESP_OK) {
        temperature_error = temperature_sensor_enable(temperature_sensor);
        if (temperature_error != ESP_OK) {
            const auto cleanup_error = temperature_sensor_uninstall(temperature_sensor);
            if (cleanup_error != ESP_OK) {
                ESP_LOGE(kTag, "Temperature sensor cleanup failed: %s", esp_err_to_name(cleanup_error));
            }
            temperature_sensor = nullptr;
        }
    }
    if (temperature_error != ESP_OK) {
        ESP_LOGE(kTag, "Temperature sensor unavailable: %s", esp_err_to_name(temperature_error));
    }
    bool temperature_failed = false;
    static ProfilePageProtocol page_protocol(staging_icons, ProfilePageProtocol::icon_buffer_bytes);
    static footer_navigation_protocol::Protocol footer_protocol;
    const auto restore_cached_page = [&](const ProfilePageProtocol* cached, std::string_view transfer,
                                         bool measure) {
#if !DREAMPAD_PAGE_DIAGNOSTICS
        (void)measure;
#endif
        return restore_cached_page_data(cached, page_protocol, transfer,
                [&](const ProfilePageProtocol& page, std::size_t slot) -> const uint8_t* {
            const auto* pixels = icon_cache.find(page.digest(slot), page.expected_crc(slot),
                                                 page.current_icon_bytes());
#if DREAMPAD_PAGE_DIAGNOSTICS
            if (measure && pixels) ++page_measurement.ram_hits;
            const auto sd_read_started = measure ? esp_timer_get_time() : 0;
#endif
            if (!pixels && sd_scratch &&
                sd_cache.read(page.digest(slot), page.expected_crc(slot),
                              sd_scratch, page.current_icon_bytes())) {
                pixels = sd_scratch;
                cache_icon(page.digest(slot), page.expected_crc(slot), pixels, page.current_icon_bytes());
#if DREAMPAD_PAGE_DIAGNOSTICS
                if (measure) ++page_measurement.sd_hits;
#endif
            }
#if DREAMPAD_PAGE_DIAGNOSTICS
            if (measure && (!pixels || pixels == sd_scratch))
                page_measurement.sd_read_us += esp_timer_get_time() - sd_read_started;
#endif
            return pixels;
        });
    };
    struct BitmapPage {
        ProfilePageProtocol page{};
        std::array<footer_navigation_protocol::Button, footer_navigation_protocol::button_count> footer{};
        std::array<char, 33> footer_revision{};
    };
    static std::array<BitmapPage, BitmapBootCache::capacity> bitmap_pages{};
    std::array<uint8_t, 16> boot_random{};
    esp_fill_random(boot_random.data(), boot_random.size());
    std::array<char, 33> boot_id{};
    constexpr char hex_digits[] = "0123456789abcdef";
    for (std::size_t i = 0; i < boot_random.size(); ++i) {
        boot_id[i * 2] = hex_digits[boot_random[i] >> 4];
        boot_id[i * 2 + 1] = hex_digits[boot_random[i] & 15];
    }
    std::size_t boot_slot = SIZE_MAX;
    std::size_t displayed_bitmap_slot = SIZE_MAX;
    std::size_t pending_bitmap_slot = SIZE_MAX;
    BitmapLocalNavigation bitmap_navigation;
    std::array<char, 33> visible_bitmap_transfer{};
    std::size_t visible_bitmap_index = 0;
    std::size_t visible_bitmap_count = 0;
    bool bitmap_local_sync_pending = false;
    std::array<char, 512> input_line{};
    std::size_t input_line_size = 0;
    bool input_line_overflow = false;
    std::array<char, UsbProbe::token_size> active_nonce{};
    std::array<char, 64> pending_page_key{};
#if DREAMPAD_EXPERIMENTAL_LOCAL_CACHE
    std::array<char, 64> displayed_page_key{};
#endif
    std::array<char, 32> pending_page_transfer{};
    std::array<char, 33> superseded_page_transfer{};
    bool pending_page_cache = false;
    bool pending_page_prefetch = false;
    bool has_active_nonce = false;
    footer_revision_mode::Negotiation footer_mode;
    static cache_pin_protocol::Protocol cache_pins;
    StagedPageRequest staged_page;
    LocalNavigationSession local_session;
    LocalCacheRequest local_request;
#if DREAMPAD_EXPERIMENTAL_LOCAL_CACHE
    static local_cache_status::History status_history;
#endif
    int64_t local_retry_at = 0;
    int64_t local_deadline = 0;

    usb_serial_jtag_driver_config_t usb_config{kUsbTxBufferBytes, 4096};
    ESP_ERROR_CHECK(usb_serial_jtag_driver_install(&usb_config));
    const bool page_prepare_available = page_cache && speculative_buffer;
    PageRequestContext page_request{
        &active_nonce, &has_active_nonce, &footer_mode, page_cache, &cache_pins, &staged_page,
        page_prepare_available, &bitmap_navigation, &displayed_bitmap_slot, &pending_bitmap_slot,
        &local_session, &local_request,
#if DREAMPAD_EXPERIMENTAL_LOCAL_CACHE
        &displayed_page_key,
#else
        nullptr,
#endif
        &page_protocol,
    };
    ui.set_page_request_handler(request_profile_page, &page_request);
    ui.set_profile_handlers(request_profile_list, select_profile, &page_request);
    ui.set_page_menu_handlers(request_page_list, select_page,
#if DREAMPAD_EXPERIMENTAL_LOCAL_CACHE
                              report_page_menu_close
#else
                              nullptr
#endif
    );
    ui.set_home_handler(request_home, &page_request);
    ui.set_footer_navigation_handler(report_footer_press, &page_request);
    ui.set_button_press_handler(report_button_press, &page_request);
    ui.set_button_long_press_handler(report_button_long_press);
    ui.set_volume_handler(report_volume_change, &page_request);
    ui.set_brightness_handler(save_and_report_brightness, &page_request);
#if DREAMPAD_EXPERIMENTAL_LOCAL_CACHE && DREAMPAD_INPUT_LATENCY_DIAGNOSTICS
    memory_trace.startup(3, memory_sample("ready", true));
#endif
    ui.set_volume_mute_handler(report_volume_mute);
    UsbProbe probe;
    HostClock host_clock;
    HostConnection host_connection;
    ESP_LOGI(kTag, "LVGL touch diagnostic started");
    const uint32_t started = tick_ms();
    uint32_t page_activity = started;
    unsigned int active_batches = 0;
    bool reported_stack = false;
    std::array<TaskHandle_t, 2> cpu_samplers{};
#if CONFIG_FREERTOS_GENERATE_RUN_TIME_STATS
    bool cpu_sampling_available = true;
    for (int core = 0; core < 2; ++core) {
        if (xTaskCreatePinnedToCore(idle_sampler_task, "cpu_sample", 2048, nullptr, 1,
                                    &cpu_samplers[core], core) != pdPASS) {
            cpu_sampling_available = false;
            ESP_LOGE(kTag, "Cannot start CPU sampling on core %d", core);
        }
    }
#if DREAMPAD_CPU_DIAGNOSTICS
    if (cpu_sampling_available) {
        for (auto handle : cpu_samplers) xTaskNotifyGive(handle);
    }
#endif
#else
    const bool cpu_sampling_available = false;
    ESP_LOGW(kTag, "CPU sampling requires FreeRTOS runtime statistics");
#endif
    uint32_t device_health_time = 0;
    uint32_t cpu_last_time = 0;
    std::array<uint32_t, 2> idle_previous{};
#if DREAMPAD_CPU_DIAGNOSTICS && CONFIG_FREERTOS_GENERATE_RUN_TIME_STATS
    int64_t diagnostic_previous_time = esp_timer_get_time();
    std::array<uint32_t, 2> diagnostic_idle_previous{
        static_cast<uint32_t>(ulTaskGetIdleRunTimeCounterForCore(0)),
        static_cast<uint32_t>(ulTaskGetIdleRunTimeCounterForCore(1)),
    };
#endif
    uint32_t sd_health_time = 0;
    bool sd_health_valid = false;
    uint64_t sd_total = 0, sd_free = 0;
    const auto abort_bitmap_boot = [&] {
        if (boot_slot < BitmapBootCache::capacity) {
            if (!bitmap_cache.abort(boot_slot))
                ESP_LOGW(kTag, "Cannot abort bitmap preparation");
            boot_slot = SIZE_MAX;
        }
    };
    const auto send_bitmap_status = [&](std::string_view nonce) {
        char reply[320];
        const auto key0 = bitmap_cache.slot_key(0);
        const auto key1 = bitmap_cache.slot_key(1);
        const auto revision0 = bitmap_cache.slot_ready(0)
            ? std::string_view(bitmap_pages[0].footer_revision.data()) : std::string_view("-");
        const auto revision1 = bitmap_cache.slot_ready(1)
            ? std::string_view(bitmap_pages[1].footer_revision.data()) : std::string_view("-");
        const auto visible_key0 = key0.empty() ? std::string_view("-") : key0;
        const auto visible_key1 = key1.empty() ? std::string_view("-") : key1;
        char current[512];
        char position[64];
        if (displayed_bitmap_slot < BitmapBootCache::capacity) {
            std::snprintf(position, sizeof(position), "%u %s %u %u",
                static_cast<unsigned>(displayed_bitmap_slot), visible_bitmap_transfer.data(),
                static_cast<unsigned>(visible_bitmap_index), static_cast<unsigned>(visible_bitmap_count));
        } else {
            std::snprintf(position, sizeof(position), "- - 0 0");
        }
        const int current_length = std::snprintf(
            current, sizeof(current), "DREAMPAD/1 BITMAP_CURRENT %.*s %s %.*s %.*s %.*s %.*s %u %s\n",
            static_cast<int>(nonce.size()), nonce.data(), boot_id.data(),
            static_cast<int>(visible_key0.size()), visible_key0.data(),
            static_cast<int>(revision0.size()), revision0.data(),
            static_cast<int>(visible_key1.size()), visible_key1.data(),
            static_cast<int>(revision1.size()), revision1.data(),
            bitmap_cache.available() && page_cache ? 1U : 0U, position);
        if (!send_frame(current, current_length, sizeof(current)))
            ESP_LOGW(kTag, "Bitmap current state reply failed");
        const int length = std::snprintf(
            reply, sizeof(reply), "DREAMPAD/1 BITMAP_STATE %.*s %s %.*s %.*s %.*s %.*s %u\n",
            static_cast<int>(nonce.size()), nonce.data(), boot_id.data(),
            static_cast<int>(visible_key0.size()), visible_key0.data(),
            static_cast<int>(revision0.size()), revision0.data(),
            static_cast<int>(visible_key1.size()), visible_key1.data(),
            static_cast<int>(revision1.size()), revision1.data(),
            bitmap_cache.available() && page_cache ? 1U : 0U);
        if (!send_frame(reply, length, sizeof(reply))) ESP_LOGW(kTag, "Bitmap status reply failed");
    };
    const auto leave_bitmap = [&] {
        if (displayed_bitmap_slot >= BitmapBootCache::capacity) return;
        displayed_bitmap_slot = SIZE_MAX;
        visible_bitmap_transfer = {};
        bitmap_local_sync_pending = false;
        page_request.prepare_available = page_prepare_available;
        ui.hide_bitmap();
        ui.set_footer_navigation(footer_protocol.buttons(), footer_protocol.committed_transfer());
        if (has_active_nonce)
            send_bitmap_status(std::string_view(active_nonce.data(), active_nonce.size()));
    };
    const auto restore_staged_buffers = [&](bool present, std::string_view transfer) {
#if DREAMPAD_BOUNCE_STAGE_DIAGNOSTICS
        bounce_stage::Scope phase(bounce_stage::Phase::bitmap);
#endif
        if (!staged_page.active) return false;
#if DREAMPAD_DOUBLE_BUFFER
        const bool staged_frame_ready = present && speculative_frame == speculative_buffer;
        if (staged_frame_ready) {
            std::memcpy(lcd_back_buffer, speculative_frame, kScreenBytes);
#if !DREAMPAD_EXPERIMENTAL_SRAM_RENDER
            set_render_buffers(display, lcd_front_buffer, lcd_back_buffer);
#endif
            if (!switch_frame_buffer(board.getLCD(), lcd_back_buffer))
                fail("Staged LCD frame buffer switch failed");
#if DREAMPAD_TOUCH_DIAGNOSTICS
            if (navigation_trace.active && navigation_trace.commit >= 0)
                navigation_trace.swap = esp_timer_get_time();
#endif
            xSemaphoreTake(refresh_semaphore, 0);
#if DREAMPAD_TOUCH_DIAGNOSTICS
            if (navigation_trace.active && navigation_trace.commit >= 0)
                navigation_trace.wait_start = esp_timer_get_time();
#endif
            for (int index = 0; index < kRefreshWaitCount; ++index) {
                if (xSemaphoreTake(refresh_semaphore, pdMS_TO_TICKS(1000)) != pdTRUE)
                    fail("Staged LCD frame buffer refresh timed out");
#if DREAMPAD_TOUCH_DIAGNOSTICS
                if (navigation_trace.active && navigation_trace.commit >= 0) {
                    if (index == 0) navigation_trace.vsync1 = esp_timer_get_time();
                    else navigation_trace.vsync2 = esp_timer_get_time();
                }
#endif
            }
            std::swap(lcd_front_buffer, lcd_back_buffer);
#if DREAMPAD_EXPERIMENTAL_SRAM_RENDER
            set_render_buffers(display, lcd_back_buffer, lcd_front_buffer);
#endif
            ui.confirm_staged_profile_page(transfer);
        } else {
            set_render_buffers(display, lcd_back_buffer, lcd_front_buffer);
        }
        lv_obj_invalidate(lv_screen_active());
#else
        (void)present;
        (void)transfer;
        const bool staged_frame_ready = false;
#endif
        staged_page.active = false;
        speculative_frame = nullptr;
        lv_indev_enable(touch, true);
        return staged_frame_ready;
    };
    const auto resume_staged_refresh = [&] {
        lv_timer_resume(refresh_timer);
#if DREAMPAD_EXPERIMENTAL_NAV_PAUSE
        resume_navigation_refresh();
#endif
    };
    const auto mark_staged_page_stale = [&] {
        if (staged_page.active) staged_page.invalidated = true;
    };
    const auto invalidate_staged_page = [&] {
        mark_staged_page_stale();
    };
    const auto prepare_staged_page = [&] {
        if (!staged_page.pending) return;
        staged_page.pending = false;
#if DREAMPAD_DOUBLE_BUFFER
        if (!page_prepare_available || !page_cache || page_protocol.active()) return;
        const auto key = std::string_view(staged_page.key.data(), 64);
        const auto* cached = page_cache->find(key);
        if (!cached) return;
        page_protocol.abort();
        if (!restore_cached_page(cached, staged_page.source_transfer.data(), false)) return;
        lv_timer_pause(refresh_timer);
        lv_indev_enable(touch, false);
        set_render_buffers(display, speculative_buffer, nullptr);
        speculative_frame = nullptr;
        ui.set_profile_page(page_protocol, staged_page.source_transfer.data(), true);
        lv_obj_invalidate(lv_screen_active());
        speculative_render = true;
        lv_refr_now(display);
        speculative_render = false;
        if (speculative_frame != speculative_buffer) {
            set_render_buffers(display, lcd_back_buffer, lcd_front_buffer);
            ui.set_disconnected();
            lv_obj_invalidate(lv_screen_active());
            lv_indev_enable(touch, true);
            lv_timer_resume(refresh_timer);
            ESP_LOGW(kTag, "Speculative page render did not complete; using normal navigation");
            return;
        }
        staged_page.active = true;
        staged_page.rendered_at = esp_timer_get_time();
#if DREAMPAD_TOUCH_DIAGNOSTICS
        if (navigation_trace.active) navigation_trace.staged_prepared = staged_page.rendered_at;
#endif
        ESP_LOGI(kTag, "Prepared speculative page in the inactive render buffer");
#endif
    };
    const auto prepare_bitmap = [&](std::string_view transfer) {
#if DREAMPAD_DOUBLE_BUFFER
        if (boot_slot >= BitmapBootCache::capacity || !bitmap_cache.slot_preparing(boot_slot) ||
            !profile_menu_protocol::token(footer_protocol.committed_transfer())) return false;
        const auto slot = boot_slot;
        lv_timer_pause(refresh_timer);
        lv_indev_enable(touch, false);
        set_render_buffers(display, lcd_back_buffer, nullptr);
        ui.set_bitmap_capture(true);
        ui.set_footer_navigation(footer_protocol.buttons(), footer_protocol.committed_transfer());
        ui.set_profile_page(page_protocol, transfer);
        profile_menu_protocol::Text meta{};
        meta.transfer = transfer;
        std::copy_n("Home", 5, meta.name.begin());
        meta.enabled = 1;
        ui.set_profile_meta(meta);
        lv_obj_invalidate(lv_screen_active());
        speculative_frame = nullptr;
        speculative_render = true;
        lv_refr_now(display);
        speculative_render = false;
        const bool rendered = speculative_frame == lcd_back_buffer;
        if (rendered) {
            bitmap_pages[slot].page = page_protocol;
            bitmap_pages[slot].footer = footer_protocol.buttons();
            std::copy_n(footer_protocol.committed_transfer().begin(), 32,
                        bitmap_pages[slot].footer_revision.begin());
        }
        const bool saved = rendered && bitmap_cache.finish(slot, lcd_back_buffer, kScreenBytes);
        if (saved) boot_slot = SIZE_MAX;
        else abort_bitmap_boot();
        speculative_frame = nullptr;
        set_render_buffers(display, lcd_back_buffer, lcd_front_buffer);
        ui.set_disconnected();
        ui.set_boot_message(saved ? "Preparing cached pages - waiting for computer"
                                  : "Cannot prepare cached page - retry");
        ui.set_bitmap_capture(false);
        lv_obj_invalidate(lv_screen_active());
        lv_indev_enable(touch, true);
        lv_timer_resume(refresh_timer);
        return saved;
#else
        (void)transfer;
        return false;
#endif
    };
    const auto present_bitmap = [&](const bitmap_boot_protocol::Show& request) {
#if DREAMPAD_BOUNCE_STAGE_DIAGNOSTICS
        bounce_stage::Scope phase(bounce_stage::Phase::bitmap);
#endif
#if DREAMPAD_DOUBLE_BUFFER
        if (!bitmap_cache.ready() || request.slot >= BitmapBootCache::capacity ||
            bitmap_cache.slot_key(request.slot) != request.key || staged_page.active) return false;
        const auto* pixels = bitmap_cache.find(request.key);
        if (!pixels) return false;
        auto& snapshot = bitmap_pages[request.slot];
        if (!snapshot.page.set_cached_transfer(request.transfer) ||
            !snapshot.page.set_cached_position(request.index, request.count)) return false;
        lv_timer_pause(refresh_timer);
        lv_indev_enable(touch, false);
        ui.set_profile_page(snapshot.page, request.transfer, false, true);
        ui.set_footer_navigation(snapshot.footer, snapshot.footer_revision.data());
        profile_menu_protocol::Text meta{};
        meta.transfer = request.transfer;
        std::copy_n("Home", 5, meta.name.begin());
        meta.enabled = 1;
        ui.set_profile_meta(meta);
        ui.show_bitmap(pixels);
        lv_obj_update_layout(lv_screen_active());
        lv_obj_update_layout(lv_layer_top());
        lv_inv_area(display, nullptr);
#if DREAMPAD_TOUCH_DIAGNOSTICS
        if (navigation_trace.commit >= 0) navigation_trace.setup = esp_timer_get_time();
#endif
        const auto opacity = display_brightness::opacity(ui.display_brightness());
#if DREAMPAD_TOUCH_DIAGNOSTICS
        if (navigation_trace.active && navigation_trace.local_bitmap_requested && navigation_trace.commit >= 0)
            navigation_trace.bitmap_pixels_start = esp_timer_get_time();
#endif
        const bool direct_bitmap = DREAMPAD_EXPERIMENTAL_BOUNCE_SOURCE && opacity == 0;
        if (!direct_bitmap && opacity == 0) {
            std::memcpy(lcd_back_buffer, pixels, kScreenBytes);
        } else if (!direct_bitmap) {
            std::array<uint16_t, 32> red{}, blue{};
            std::array<uint16_t, 64> green{};
            for (std::size_t value = 0; value < red.size(); ++value) {
                red[value] = lv_color_16_16_mix(0, static_cast<uint16_t>(value << 11), opacity);
                blue[value] = lv_color_16_16_mix(0, static_cast<uint16_t>(value), opacity);
            }
            for (std::size_t value = 0; value < green.size(); ++value)
                green[value] = lv_color_16_16_mix(0, static_cast<uint16_t>(value << 5), opacity);
            const auto* source = reinterpret_cast<const uint16_t*>(pixels);
            auto* target = reinterpret_cast<uint16_t*>(lcd_back_buffer);
            for (std::size_t i = 0; i < kWidth * kHeight; ++i) {
                const uint16_t color = source[i];
                target[i] = red[color >> 11] | green[(color >> 5) & 63] | blue[color & 31];
            }
        }
#if DREAMPAD_TOUCH_DIAGNOSTICS
        if (navigation_trace.active && navigation_trace.local_bitmap_requested && navigation_trace.commit >= 0) {
            navigation_trace.bitmap_pixels_end = esp_timer_get_time();
            navigation_trace.bitmap_switch_start = esp_timer_get_time();
        }
#endif
#if DREAMPAD_EXPERIMENTAL_BOUNCE_SOURCE
        if (direct_bitmap) {
            if (!request_bounce_frame(pixels)) fail("Bitmap LCD frame buffer switch failed");
        } else
#endif
        if (!switch_frame_buffer(board.getLCD(), lcd_back_buffer))
            fail("Bitmap LCD frame buffer switch failed");
#if DREAMPAD_TOUCH_DIAGNOSTICS
        if (navigation_trace.commit >= 0) navigation_trace.swap = esp_timer_get_time();
#endif
        xSemaphoreTake(refresh_semaphore, 0);
#if DREAMPAD_TOUCH_DIAGNOSTICS
        if (navigation_trace.commit >= 0) navigation_trace.wait_start = esp_timer_get_time();
#endif
        for (int index = 0; index < kRefreshWaitCount; ++index) {
            if (xSemaphoreTake(refresh_semaphore, pdMS_TO_TICKS(1000)) != pdTRUE)
                fail("Bitmap LCD frame buffer refresh timed out");
#if DREAMPAD_TOUCH_DIAGNOSTICS
            if (navigation_trace.commit >= 0) {
                if (index == 0) navigation_trace.vsync1 = esp_timer_get_time();
                else navigation_trace.vsync2 = esp_timer_get_time();
            }
#endif
        }
        if (direct_bitmap) {
            std::memcpy(lcd_front_buffer, pixels, kScreenBytes);
            std::memcpy(lcd_back_buffer, pixels, kScreenBytes);
        } else {
            std::swap(lcd_front_buffer, lcd_back_buffer);
            std::memcpy(lcd_back_buffer, lcd_front_buffer, kScreenBytes);
        }
        set_render_buffers(display, lcd_back_buffer, lcd_front_buffer);
        lv_inv_area(display, nullptr);
        displayed_bitmap_slot = request.slot;
        std::copy(request.transfer.begin(), request.transfer.end(), visible_bitmap_transfer.begin());
        visible_bitmap_transfer[request.transfer.size()] = '\0';
        visible_bitmap_index = request.index;
        visible_bitmap_count = request.count;
        page_request.prepare_available = false;
        lv_indev_enable(touch, true);
        lv_timer_resume(refresh_timer);
        return true;
#else
        (void)request;
        return false;
#endif
    };
    const auto clear_session = [&] {
#if DREAMPAD_TOUCH_DIAGNOSTICS
        if (navigation_trace.active && navigation_trace.local_cache_requested && navigation_trace.commit >= 0) {
            navigation_trace.path = "cache-local-disconnected";
            store_navigation_trace();
        }
#endif
        has_active_nonce = false;
        local_session.disconnect();
        local_request.pending = false;
        local_retry_at = 0;
        local_deadline = 0;
        lv_indev_enable(touch, true);
        ui.set_local_navigation_pending(false);
#if DREAMPAD_DIAGNOSTIC_DUMP_V2
        diagnostic_pending.clear();
        diagnostic_server.reset();
#endif
#if DREAMPAD_EXPERIMENTAL_LOCAL_CACHE
        displayed_page_key = {};
        invalidate_staged_page();
#endif
        abort_bitmap_boot();
        const bool keep_bitmap = !DREAMPAD_EXPERIMENTAL_LOCAL_CACHE &&
            displayed_bitmap_slot < BitmapBootCache::capacity && bitmap_cache.ready();
        if (!keep_bitmap) {
            displayed_bitmap_slot = SIZE_MAX;
            page_request.prepare_available = page_prepare_available;
        }
        footer_mode.reset();
#if DREAMPAD_DOUBLE_BUFFER
        if (staged_page.active) {
            restore_staged_buffers(false, {});
            resume_staged_refresh();
        } else {
            staged_page.pending = false;
        }
#endif
#if DREAMPAD_EXPERIMENTAL_NAV_PAUSE
        resume_navigation_refresh();
#endif
#if DREAMPAD_TOUCH_DIAGNOSTICS
        navigation_trace = {};
#endif
        pending_page_cache = false;
        pending_page_prefetch = false;
        superseded_page_transfer = {};
        if (page_cache && !cache_pins.reset_session(*page_cache))
            ESP_LOGW(kTag, "Cannot clear cache pins after disconnect");
#if DREAMPAD_EXPERIMENTAL_LOCAL_CACHE
        status_history.clear();
#endif
        page_protocol.abort();
        host_clock.clear();
        input_line_size = 0;
        input_line_overflow = false;
        probe = UsbProbe{};
        if (!keep_bitmap) {
            ui.set_disconnected();
            ui.set_boot_message((DREAMPAD_EXPERIMENTAL_LOCAL_CACHE && page_cache) ||
                                bitmap_cache.ready() ? "Your workspace, at a touch"
                                : (bitmap_cache.available() && page_cache
                                   ? "Preparing cached pages - waiting for computer"
                                   : "Cannot prepare cached pages - insufficient memory"));
        }
        device_cpu_enabled.store(false, std::memory_order_relaxed);
        cpu_last_time = 0;
    };
    const auto complete_local_resync = [&] {
        if (local_session.state() != LocalNavigationSession::State::resync) return;
#if DREAMPAD_EXPERIMENTAL_LOCAL_CACHE
        lv_indev_enable(touch, false);
        ui.set_local_navigation_pending(true);
        if (local_session.resync_presented(
                ui.current_profile_transfer(), {displayed_page_key.data(), displayed_page_key.size()}))
            local_deadline = esp_timer_get_time() + 5000000;
        else
            ESP_LOGE(kTag, "Cannot confirm the resynchronized page identity");
#endif
    };
    const auto process_page_result = [&](const ProfilePageProtocol::Result& result, std::string_view nonce) {
        if (result.type == ProfilePageProtocol::Type::begin &&
            local_session.state() == LocalNavigationSession::State::ready && !local_session.disarm())
            ESP_LOGW(kTag, "Cannot disarm local navigation for a page transfer");
        if (result.type == ProfilePageProtocol::Type::begin && bitmap_local_sync_pending &&
            !pending_page_prefetch && result.transfer_id.size() == 32) {
            std::copy(result.transfer_id.begin(), result.transfer_id.end(), superseded_page_transfer.begin());
            superseded_page_transfer[32] = '\0';
        }
        if (!DREAMPAD_EXPERIMENTAL_LOCAL_CACHE &&
            result.type == ProfilePageProtocol::Type::begin && !bitmap_cache.ready() &&
            !(boot_slot < BitmapBootCache::capacity && pending_page_prefetch)) {
            page_protocol.abort();
            char reply[128];
            const int length = std::snprintf(reply, sizeof(reply), "DREAMPAD/1 PAGE_ERROR %.*s %.*s invalid-page\n",
                                             static_cast<int>(nonce.size()), nonce.data(),
                                             static_cast<int>(result.transfer_id.size()), result.transfer_id.data());
            if (!send_frame(reply, length, sizeof(reply))) ESP_LOGW(kTag, "Boot gate reply failed");
            return;
        }
        if (result.type == ProfilePageProtocol::Type::begin && pending_page_prefetch &&
            result.transfer_id != std::string_view(pending_page_transfer.data(), pending_page_transfer.size())) {
            page_protocol.abort();
            pending_page_cache = false;
            pending_page_prefetch = false;
            char reply[128];
            const int length = std::snprintf(reply, sizeof(reply), "DREAMPAD/1 PAGE_ERROR %.*s %.*s invalid-page\n",
                                             static_cast<int>(nonce.size()), nonce.data(),
                                             static_cast<int>(result.transfer_id.size()), result.transfer_id.data());
            if (!send_frame(reply, length, sizeof(reply))) ESP_LOGW(kTag, "Page error reply could not be sent");
            ESP_LOGW(kTag, "Unexpected page transfer during prefetch");
            return;
        }
#if DREAMPAD_TOUCH_DIAGNOSTICS
        if (result.type == ProfilePageProtocol::Type::begin && !pending_page_prefetch) {
            navigation_trace.response_at(esp_timer_get_time());
            navigation_trace.first_page_frame_at(esp_timer_get_time());
            navigation_trace.set_id(navigation_trace.page_transfer, result.transfer_id);
        }
#endif
#if DREAMPAD_PAGE_DIAGNOSTICS
        if (result.type == ProfilePageProtocol::Type::begin && !pending_page_cache) {
            page_measurement = {};
            page_measurement.started = esp_timer_get_time();
        }
#endif
        if (result.type == ProfilePageProtocol::Type::blob || result.type == ProfilePageProtocol::Type::ignored) {
            return;
        }
        if (result.type == ProfilePageProtocol::Type::invalid) {
            abort_bitmap_boot();
            pending_page_cache = false;
            pending_page_prefetch = false;
            if (staged_page.active) {
                restore_staged_buffers(false, {});
                ui.set_disconnected();
                lv_obj_invalidate(lv_screen_active());
                resume_staged_refresh();
            } else {
                staged_page.pending = false;
            }
            if (!result.transfer_id.empty()) {
                char reply[128];
                const int length = std::snprintf(reply, sizeof(reply), "DREAMPAD/1 PAGE_ERROR %.*s %.*s invalid-page\n",
                                                 static_cast<int>(nonce.size()), nonce.data(),
                                                 static_cast<int>(result.transfer_id.size()), result.transfer_id.data());
                if (!send_frame(reply, length, sizeof(reply))) ESP_LOGW(kTag, "Page error reply could not be sent");
            }
            ESP_LOGW(kTag, "Invalid profile page frame");
            return;
        }
        if (result.type == ProfilePageProtocol::Type::reference) {
            page_activity = tick_ms();
            const auto* cached = icon_cache.find(page_protocol.digest(result.slot),
                                                 page_protocol.expected_crc(result.slot),
                                                 page_protocol.current_icon_bytes());
#if DREAMPAD_PAGE_DIAGNOSTICS
            if (cached) ++page_measurement.ram_hits;
            const auto sd_read_started = esp_timer_get_time();
#endif
            if (!cached && sd_scratch &&
                sd_cache.read(page_protocol.digest(result.slot), page_protocol.expected_crc(result.slot),
                              sd_scratch, page_protocol.current_icon_bytes())) {
                cached = sd_scratch;
                cache_icon(page_protocol.digest(result.slot), page_protocol.expected_crc(result.slot), cached,
                           page_protocol.current_icon_bytes());
#if DREAMPAD_PAGE_DIAGNOSTICS
                ++page_measurement.sd_hits;
#endif
            }
#if DREAMPAD_PAGE_DIAGNOSTICS
            if (!cached || cached == sd_scratch) page_measurement.sd_read_us += esp_timer_get_time() - sd_read_started;
#endif
            if (cached) page_protocol.use_cached_icon(result.slot, cached);
            char reply[128];
            const int length = std::snprintf(reply, sizeof(reply), "DREAMPAD/1 PAGE_NEXT %.*s %.*s %u %s\n",
                                             static_cast<int>(nonce.size()), nonce.data(),
                                             static_cast<int>(result.transfer_id.size()), result.transfer_id.data(),
                                             static_cast<unsigned int>(result.sequence), cached ? "HIT" : "MISS");
            if (!send_frame(reply, length, sizeof(reply))) ESP_LOGW(kTag, "Icon cache reply could not be sent");
            return;
        }
        if (result.type == ProfilePageProtocol::Type::tile && page_protocol.has_digest(result.slot) &&
            page_protocol.icon_complete(result.slot) && !page_protocol.icon_verified(result.slot)) {
            IconCache::Digest actual{};
            const bool valid = page_protocol.icon_crc_ok(result.slot) &&
                mbedtls_sha256(page_protocol.icon(result.slot), page_protocol.current_icon_bytes(), actual.data(), 0) == 0 &&
                page_protocol.verify_icon(result.slot, actual);
            if (!valid) {
                char reply[128];
                const int length = std::snprintf(reply, sizeof(reply), "DREAMPAD/1 PAGE_ERROR %.*s %.*s icon-checksum\n",
                                                 static_cast<int>(nonce.size()), nonce.data(),
                                                 static_cast<int>(result.transfer_id.size()), result.transfer_id.data());
                page_protocol.abort();
                pending_page_cache = false;
                pending_page_prefetch = false;
                if (!send_frame(reply, length, sizeof(reply))) ESP_LOGW(kTag, "Icon error reply could not be sent");
                ESP_LOGW(kTag, "Icon checksum mismatch");
                return;
            }
            cache_icon(actual, page_protocol.expected_crc(result.slot), page_protocol.icon(result.slot),
                       page_protocol.current_icon_bytes());
            if (sd_scratch) {
#if DREAMPAD_PAGE_DIAGNOSTICS
                const auto sd_write_started = esp_timer_get_time();
#endif
                sd_cache.put(actual, page_protocol.icon(result.slot), page_protocol.current_icon_bytes());
#if DREAMPAD_PAGE_DIAGNOSTICS
                page_measurement.sd_write_us += esp_timer_get_time() - sd_write_started;
#endif
            }
        }
        if (result.type == ProfilePageProtocol::Type::begin || result.type == ProfilePageProtocol::Type::tile) {
            page_activity = tick_ms();
            char acknowledgement[128];
            const int length = std::snprintf(acknowledgement, sizeof(acknowledgement),
                                             "DREAMPAD/1 PAGE_NEXT %.*s %.*s %u\n",
                                             static_cast<int>(nonce.size()), nonce.data(),
                                             static_cast<int>(result.transfer_id.size()), result.transfer_id.data(),
                                             static_cast<unsigned int>(result.sequence));
            if (!send_frame(acknowledgement, length, sizeof(acknowledgement))) {
                ESP_LOGW(kTag, "Page frame acknowledgement could not be sent");
            }
        } else if (result.type == ProfilePageProtocol::Type::commit) {
            const bool page_cache_miss = pending_page_cache &&
                result.transfer_id == std::string_view(pending_page_transfer.data(), pending_page_transfer.size());
            const bool prefetched = page_cache_miss && pending_page_prefetch;
            const bool bitmap_prefetch = prefetched && boot_slot < BitmapBootCache::capacity;
            bool cache_stored = false;
            if (page_cache && page_cache_miss) {
                cache_stored = page_cache->remember(
                    std::string_view(pending_page_key.data(), pending_page_key.size()), page_protocol);
                if (!cache_stored) {
                    ESP_LOGW(kTag, "Committed page is not eligible for caching");
                }
            }
            pending_page_cache = false;
            pending_page_prefetch = false;
            if (prefetched) {
                if (bitmap_prefetch) cache_stored = prepare_bitmap(result.transfer_id);
                char reply[128];
                const int length = cache_stored
                    ? std::snprintf(reply, sizeof(reply), "DREAMPAD/1 PAGE_OK %.*s %.*s %u\n",
                                    static_cast<int>(nonce.size()), nonce.data(),
                                    static_cast<int>(result.transfer_id.size()), result.transfer_id.data(),
                                    static_cast<unsigned>(result.page_index))
                    : std::snprintf(reply, sizeof(reply), "DREAMPAD/1 PAGE_ERROR %.*s %.*s cache-unavailable\n",
                                    static_cast<int>(nonce.size()), nonce.data(),
                                    static_cast<int>(result.transfer_id.size()), result.transfer_id.data());
                if (!send_frame(reply, length, sizeof(reply))) ESP_LOGW(kTag, "Prefetch reply could not be sent");
#if DREAMPAD_EXPERIMENTAL_LOCAL_CACHE && DREAMPAD_INPUT_LATENCY_DIAGNOSTICS
                memory_trace.activity(memory_sample("prefetch"));
#endif
                return;
            }
            if (result.transfer_id == std::string_view(superseded_page_transfer.data(), 32)) {
                superseded_page_transfer = {};
                char reply[128];
                const int length = std::snprintf(reply, sizeof(reply),
                    "DREAMPAD/1 PAGE_ERROR %.*s %.*s superseded\n",
                    static_cast<int>(nonce.size()), nonce.data(),
                    static_cast<int>(result.transfer_id.size()), result.transfer_id.data());
                if (!send_frame(reply, length, sizeof(reply))) ESP_LOGW(kTag, "Superseded page reply failed");
                send_bitmap_status(nonce);
                return;
            }
            const bool was_staged = staged_page.active;
            if (was_staged) restore_staged_buffers(false, {});
            leave_bitmap();
#if DREAMPAD_RENDER_DIAGNOSTICS
            render_measurement = {};
            render_measurement.pending = true;
            render_measurement.commit_started = esp_timer_get_time();
#endif
#if DREAMPAD_TOUCH_DIAGNOSTICS
            navigation_trace.commit_at(esp_timer_get_time(), static_cast<int>(page_protocol.page_index()));
#endif
            ui.set_profile_page(page_protocol, result.transfer_id);
#if DREAMPAD_EXPERIMENTAL_LOCAL_CACHE
            displayed_page_key = page_cache_miss ? pending_page_key : std::array<char, 64>{};
#endif
            complete_local_resync();
            if (was_staged) resume_staged_refresh();
#if DREAMPAD_EXPERIMENTAL_NAV_PAUSE
            resume_navigation_refresh();
#endif
#if DREAMPAD_RENDER_DIAGNOSTICS
            render_measurement.setup_us = esp_timer_get_time() - render_measurement.commit_started;
#endif
#if DREAMPAD_TOUCH_DIAGNOSTICS
            if (navigation_trace.commit >= 0) navigation_trace.setup = esp_timer_get_time();
#endif
#if DREAMPAD_PAGE_DIAGNOSTICS
            ESP_LOGI(kTag, "PAGE_DIAG cache=%s transfer_us=%" PRId64 " sd_read_us=%" PRId64
                     " sd_write_us=%" PRId64 " ram_hits=%u sd_hits=%u",
                     page_cache_miss ? "miss" : "bypass",
                     esp_timer_get_time() - page_measurement.started, page_measurement.sd_read_us,
                     page_measurement.sd_write_us, page_measurement.ram_hits, page_measurement.sd_hits);
#endif
#if DREAMPAD_EXPERIMENTAL_LOCAL_CACHE
            lv_refr_now(display);
#endif
            char acknowledgement[128];
            const int length = std::snprintf(acknowledgement, sizeof(acknowledgement),
                                             "DREAMPAD/1 PAGE_OK %.*s %.*s %u\n",
                                             static_cast<int>(nonce.size()), nonce.data(),
                                             static_cast<int>(result.transfer_id.size()), result.transfer_id.data(),
                                             static_cast<unsigned int>(result.page_index));
            if (!send_frame(acknowledgement, length, sizeof(acknowledgement))) {
                ESP_LOGW(kTag, "Page acknowledgement could not be sent");
            }
#if DREAMPAD_EXPERIMENTAL_LOCAL_CACHE && DREAMPAD_INPUT_LATENCY_DIAGNOSTICS
            memory_trace.activity(memory_sample("page_commit"));
#endif
        }
    };
#if DREAMPAD_EXPERIMENTAL_LOCAL_CACHE
    auto process_local_request = [&] {
        if (local_request.pending) {
            const auto request = local_request;
            local_request = {};
            std::array<char, 33> transfer{};
#if DREAMPAD_TOUCH_DIAGNOSTICS
            navigation_trace.local_restore_started_at(esp_timer_get_time());
#endif
            const std::string_view source_key(displayed_page_key.data(), displayed_page_key.size());
            const auto target_key = cache_pins.hint(request.source.data(), request.action.data(), request.context.data());
            const auto* cached = page_cache ? page_cache->find(target_key) : nullptr;
            const bool valid_route = has_active_nonce &&
                ui.current_profile_transfer() == std::string_view(request.source.data()) &&
                source_key == std::string_view(request.source_key.data()) &&
                local_session.accepts_source(request.source.data(), source_key) &&
                target_key == std::string_view(request.target_key.data()) &&
                cached && (request.index == SIZE_MAX || cached->page_index() == request.index);
            const bool restored_page = valid_route && local_session.next_transfer(transfer) &&
                restore_cached_page(cached, transfer.data(), false);
#if DREAMPAD_TOUCH_DIAGNOSTICS
            navigation_trace.local_restore_finished_at(esp_timer_get_time());
#endif
            const bool restored = restored_page && local_session.begin(
                request.source.data(), source_key, transfer.data(), target_key,
                request.action.data(), request.context.data());
            if (restored) {
                leave_bitmap();
                staged_page.pending = false;
                lv_indev_enable(touch, false);
#if DREAMPAD_TOUCH_DIAGNOSTICS
                const auto local_commit = esp_timer_get_time();
                navigation_trace.set_id(navigation_trace.page_transfer, transfer.data());
                navigation_trace.local_cache_commit_at(local_commit, static_cast<int>(page_protocol.page_index()));
#if DREAMPAD_RENDER_DIAGNOSTICS
                if (navigation_trace.active && navigation_trace.commit >= 0) {
                    render_measurement = {};
                    render_measurement.pending = true;
                    render_measurement.commit_started = local_commit;
                }
#endif
#endif
                ui.set_profile_page(page_protocol, transfer.data());
#if DREAMPAD_TOUCH_DIAGNOSTICS
                if (navigation_trace.active && navigation_trace.commit >= 0) {
                    navigation_trace.setup = esp_timer_get_time();
#if DREAMPAD_RENDER_DIAGNOSTICS
                    render_measurement.setup_us = navigation_trace.setup - navigation_trace.commit;
#endif
                }
#endif
                std::copy_n(request.target_key.begin(), displayed_page_key.size(), displayed_page_key.begin());
                ui.set_local_navigation_pending(true);
                const auto now = esp_timer_get_time();
                local_deadline = now + 15000000;
                local_retry_at = now + 500000;
                std::array<char, 512> event{};
                const auto length = local_session.event({active_nonce.data(), active_nonce.size()}, event);
                const bool sent = length && send_frame(event.data(), static_cast<int>(length), event.size());
#if DREAMPAD_TOUCH_DIAGNOSTICS
                navigation_trace.local_event_sent_at(sent, esp_timer_get_time());
#endif
                if (!sent)
                    ESP_LOGW(kTag, "Local navigation event could not be sent; retrying");
                lv_refr_now(display);
            } else {
#if DREAMPAD_TOUCH_DIAGNOSTICS
                navigation_trace.cancel_local_cache();
#endif
                cache_pins.invalidate_hints();
                const std::string_view action(request.action.data());
                bool sent = false;
                if (action == "next" || action == "previous")
                    sent = request_profile_page(&page_request, request.source.data(), request.index,
                                                request.action.data());
                else if (action == "home")
                    sent = request_home(&page_request, request.source.data());
                else if (action.starts_with("page"))
                    sent = select_page(&page_request, request.source.data(), request.context.data(), request.index);
                else if (action.starts_with("prof")) {
                    uint32_t index = 0;
                    if (health_protocol::decimal(action.substr(4), index))
                        sent = select_profile(&page_request, request.source.data(), request.context.data(), index);
                }
                else if (action.starts_with("tile")) {
                    uint32_t slot = 0;
                    if (health_protocol::decimal(action.substr(4), slot))
                        sent = report_button_press(&page_request, request.source.data(), slot);
                } else if (action == "footer0" || action == "footer1")
                    sent = report_footer_press(&page_request, request.source.data(), request.context.data(),
                                               action == "footer0" ? 0 : 1);
                if (!sent) {
                    ESP_LOGW(kTag, "Local page unavailable and fallback request failed");
                    ui.set_disconnected();
                }
            }
        }
    };
    page_request.local_ready_context = &process_local_request;
    page_request.local_ready = [](void* context) {
        (*static_cast<decltype(process_local_request)*>(context))();
    };
    bool bounce_tracking_error_reported = false;
#endif
    while (true) {
#if DREAMPAD_EXPERIMENTAL_LOCAL_CACHE
        if (!bounce_tracking_error_reported) {
            portENTER_CRITICAL(&bounce_source_lock);
            const bool failed = bounce_frame_source.sources().tracking_failed;
            portEXIT_CRITICAL(&bounce_source_lock);
            if (failed) {
                bounce_tracking_error_reported = true;
                ESP_LOGE(kTag, "Bounce source tracking failed; local frame cache is unavailable");
            }
        }
#endif
#if DREAMPAD_EXPERIMENTAL_NAV_PAUSE
        if (navigation_refresh_deadline && !staged_page.active &&
            esp_timer_get_time() >= navigation_refresh_deadline)
            resume_navigation_refresh();
#endif
        char input[1024];
        int received = usb_serial_jtag_read_bytes(input, sizeof(input), page_protocol.active() ? 1 : 0);
        if (received > 0 && active_transport != ActiveTransport::usb) {
            clear_session();
            active_transport = ActiveTransport::usb;
            host_connection.start(tick_ms());
        }
        if (received > 0 && has_active_nonce) host_connection.received(tick_ms());
        if (received > 0 && page_protocol.active()) page_activity = tick_ms();
        for (int i = 0; i < received; ++i) {
            const char ch = input[i];
            if (page_protocol.reading_blob()) {
                const auto result = page_protocol.consume_blob(static_cast<uint8_t>(ch));
                process_page_result(result, std::string_view(active_nonce.data(), active_nonce.size()));
                continue;
            }
            const auto token = probe.consume(ch);
            if (ch != '\n') {
                if (input_line_size < input_line.size()) {
                    input_line[input_line_size++] = ch;
                } else {
                    input_line_overflow = true;
                }
                continue;
            }
            if (input_line_size > 0 && input_line[input_line_size - 1] == '\r') {
                --input_line_size;
            }
            const std::string_view line(input_line.data(), input_line_size);
#if DREAMPAD_FOLLOWUP_DIAGNOSTICS
            const InvalidationScope source(protocol_invalidation_source(line));
#endif
#if DREAMPAD_INPUT_LATENCY_DIAGNOSTICS
            if (!input_line_overflow && line == "DREAMPAD/1 TOUCH_LATENCY_DUMP") {
                dump_touch_latency();
            } else
#endif
            if (input_line_overflow) {
                ESP_LOGW(kTag, "Oversized USB protocol line discarded");
            } else if (!token.empty()) {
                if (!has_active_nonce || token != std::string_view(active_nonce.data(), active_nonce.size())) {
                    if (boot_slot < BitmapBootCache::capacity && !page_protocol.active())
                        abort_bitmap_boot();
                    if (staged_page.active) {
                        restore_staged_buffers(false, {});
                        ui.set_disconnected();
                        resume_staged_refresh();
                    } else {
                        staged_page.pending = false;
                    }
                    footer_mode.reset();
                    pending_page_cache = false;
                    pending_page_prefetch = false;
                    page_protocol.abort();
                }
                std::copy(token.begin(), token.end(), active_nonce.begin());
                has_active_nonce = true;
                host_connection.start(tick_ms());
            } else if (has_active_nonce) {
                const std::string_view nonce(active_nonce.data(), active_nonce.size());
#if DREAMPAD_DIAGNOSTIC_DUMP_V2
                if (line.starts_with("DREAMPAD/1 DUMP_")) {
                    const auto queued = diagnostic_pending.add(line);
                    if (queued == diagnostic_dump::Enqueue::invalid)
                        ESP_LOGW(kTag, "Invalid diagnostic dump request");
                    else if (queued == diagnostic_dump::Enqueue::busy)
                        ESP_LOGW(kTag, "Diagnostic dump request discarded; queue is full");
                } else
#endif
#if DREAMPAD_EXPERIMENTAL_LOCAL_CACHE
                if (line.starts_with("DREAMPAD/1 BITMAP_")) {
                    ESP_LOGW(kTag, "Legacy bitmap command rejected in local-cache firmware");
                    char reply[96];
                    const int length = std::snprintf(reply, sizeof(reply), "DREAMPAD/1 BITMAP_ERROR %.*s 2\n",
                                                     static_cast<int>(nonce.size()), nonce.data());
                    if (!send_frame(reply, length, sizeof(reply))) ESP_LOGW(kTag, "Bitmap error reply failed");
                } else
#endif
                if (line.starts_with("DREAMPAD/1 BITMAP_LOCAL_ACK ")) {
                    if (displayed_bitmap_slot < BitmapBootCache::capacity &&
                        bitmap_boot_protocol::local_ack(line, nonce, boot_id.data(), visible_bitmap_transfer.data()))
                        bitmap_local_sync_pending = false;
                    else ESP_LOGW(kTag, "Invalid local bitmap acknowledgement");
                } else if (line.starts_with("DREAMPAD/1 BITMAP_LOCAL_MAP ")) {
                    bitmap_boot_protocol::LocalMap map{};
                    const bool valid = bitmap_boot_protocol::local_map(line, nonce, map) &&
                        bitmap_cache.ready() && bitmap_cache.slot_key(0) == map.key0 &&
                        bitmap_cache.slot_key(1) == map.key1 &&
                        bitmap_navigation.set_mapping(map.index0, map.index1, map.count);
                    char reply[128];
                    const int length = std::snprintf(reply, sizeof(reply), "DREAMPAD/1 %s %.*s %u %u %u\n",
                        valid ? "BITMAP_LOCAL_MAP_OK" : "BITMAP_LOCAL_MAP_ERROR",
                        static_cast<int>(nonce.size()), nonce.data(), static_cast<unsigned>(map.index0),
                        static_cast<unsigned>(map.index1), static_cast<unsigned>(map.count));
                    if (!send_frame(reply, length, sizeof(reply))) ESP_LOGW(kTag, "Bitmap local map reply failed");
                } else if (line.starts_with("DREAMPAD/1 BITMAP_STATUS ")) {
                    if (bitmap_boot_protocol::status(line, nonce)) send_bitmap_status(nonce);
                    else ESP_LOGW(kTag, "Invalid bitmap status request");
                } else if (line.starts_with("DREAMPAD/1 BITMAP_BEGIN ")) {
                    bitmap_boot_protocol::Begin request{};
                    const bool valid = bitmap_boot_protocol::begin(line, nonce, request) &&
                        !bitmap_cache.ready() && page_cache && !page_protocol.active() &&
                        profile_menu_protocol::token(footer_protocol.committed_transfer()) &&
                        ((boot_slot == request.slot && bitmap_cache.preparing_key(request.slot) == request.key) ||
                         (boot_slot == SIZE_MAX && bitmap_cache.begin(request.slot, request.key)));
                    if (valid) boot_slot = request.slot;
                    char reply[128];
                    const int length = std::snprintf(reply, sizeof(reply), "DREAMPAD/1 %s %.*s %u\n",
                        valid ? "BITMAP_BEGIN_OK" : "BITMAP_ERROR",
                        static_cast<int>(nonce.size()), nonce.data(),
                        static_cast<unsigned>(valid ? request.slot : 2));
                    if (!send_frame(reply, length, sizeof(reply))) ESP_LOGW(kTag, "Bitmap begin reply failed");
                } else if (line.starts_with("DREAMPAD/1 BITMAP_SHOW ")) {
                    bitmap_boot_protocol::Show request{};
                    if (bitmap_boot_protocol::show(line, nonce, request)) {
                        if (staged_page.active) {
                            restore_staged_buffers(false, {});
                            resume_staged_refresh();
                        } else {
                            staged_page.pending = false;
                        }
#if DREAMPAD_TOUCH_DIAGNOSTICS
                        const auto bitmap_lookup_started = esp_timer_get_time();
                        navigation_trace.response_at(bitmap_lookup_started);
                        navigation_trace.cache_lookup_started_at(bitmap_lookup_started);
                        navigation_trace.set_id(navigation_trace.page_transfer, request.transfer);
                        const bool bitmap_hit = bitmap_cache.ready() &&
                            bitmap_cache.slot_key(request.slot) == request.key;
                        navigation_trace.cache_decided_at(bitmap_hit, esp_timer_get_time());
                        if (bitmap_hit) navigation_trace.commit_at(esp_timer_get_time(), static_cast<int>(request.index));
#endif
                        const bool presented = !bitmap_local_sync_pending && present_bitmap(request);
#if DREAMPAD_TOUCH_DIAGNOSTICS
                        if (presented && navigation_trace.active) {
                            navigation_trace.bitmap_presented_at(esp_timer_get_time());
                            store_navigation_trace();
                        }
#endif
                        char reply[256];
                        const int length = presented
                            ? std::snprintf(reply, sizeof(reply),
                                "DREAMPAD/1 PAGE_HIT %.*s %.*s\nDREAMPAD/1 PAGE_OK %.*s %.*s %u\n",
                                static_cast<int>(nonce.size()), nonce.data(),
                                static_cast<int>(request.transfer.size()), request.transfer.data(),
                                static_cast<int>(nonce.size()), nonce.data(),
                                static_cast<int>(request.transfer.size()), request.transfer.data(),
                                static_cast<unsigned>(request.index))
                            : std::snprintf(reply, sizeof(reply), "DREAMPAD/1 PAGE_ERROR %.*s %.*s %s\n",
                                static_cast<int>(nonce.size()), nonce.data(),
                                static_cast<int>(request.transfer.size()), request.transfer.data(),
                                bitmap_local_sync_pending ? "superseded" : "invalid-page");
                        if (!send_frame(reply, length, sizeof(reply))) ESP_LOGW(kTag, "Bitmap show reply failed");
                        if (presented || bitmap_local_sync_pending) send_bitmap_status(nonce);
                    } else ESP_LOGW(kTag, "Invalid bitmap show request");
                } else if (line.starts_with("DREAMPAD/1 FOOTER_MODE ")) {
                    if (footer_mode.negotiate(line, nonce)) {
                        char reply[96];
                        const int length = std::snprintf(reply, sizeof(reply), "DREAMPAD/1 FOOTER_MODE_OK %.*s 2\n",
                                                        static_cast<int>(nonce.size()), nonce.data());
                        if (!send_frame(reply, length, sizeof(reply))) {
                            footer_mode.reset();
                            ESP_LOGW(kTag, "Footer mode acknowledgement could not be sent");
                        }
                    } else ESP_LOGW(kTag, "Invalid footer mode request");
                } else if (line.starts_with("DREAMPAD/1 LOCAL_CACHE_ARM ")) {
#if DREAMPAD_EXPERIMENTAL_LOCAL_CACHE
                    std::array<std::string_view, 6> fields{};
                    const bool valid = health_protocol::split(line, fields) &&
                        fields[0] == "DREAMPAD/1" && fields[1] == "LOCAL_CACHE_ARM" && fields[2] == nonce &&
                        page_cache && !page_protocol.active() && !pending_page_cache && !local_request.pending &&
                        fields[4] == ui.current_profile_transfer() &&
                        fields[5] == std::string_view(displayed_page_key.data(), displayed_page_key.size()) &&
                        local_session.arm(fields[3], fields[4], fields[5]);
                    if (valid) {
                        status_history.record(cache_pins, fields[5], page_protocol.page_index());
                        char reply[128];
                        const int length = std::snprintf(reply, sizeof(reply), "DREAMPAD/1 LOCAL_CACHE_ARM_OK %.*s %.*s\n",
                            static_cast<int>(nonce.size()), nonce.data(),
                            static_cast<int>(fields[3].size()), fields[3].data());
                        if (!send_frame(reply, length, sizeof(reply))) {
                            local_session.disconnect();
                            ESP_LOGW(kTag, "Local navigation arm acknowledgement failed");
                        }
                    } else ESP_LOGW(kTag, "Invalid local navigation arm request");
#else
                    ESP_LOGW(kTag, "Local navigation is unavailable");
#endif
                } else if (line.starts_with("DREAMPAD/1 LOCAL_CACHE_STATUS ")) {
#if DREAMPAD_EXPERIMENTAL_LOCAL_CACHE
                    // Read-only: must not touch the session, pins or routes.
                    std::array<std::string_view, 4> fields{};
                    if (health_protocol::split(line, fields) && fields[2] == nonce &&
                        PageCache::valid_token(fields[3])) {
                        const auto state = local_session.state();
                        const char* state_name = state == LocalNavigationSession::State::ready ? "ready" :
                            state == LocalNavigationSession::State::pending ? "pending" :
                            state == LocalNavigationSession::State::resync ? "resync" :
                            state == LocalNavigationSession::State::resynced ? "resynced" : "inactive";
                        char reply[640];
                        int length = std::snprintf(
                            reply, sizeof(reply), "DREAMPAD/1 LOCAL_STATUS %.*s %.*s %s %u %u %u %u\n",
                            static_cast<int>(nonce.size()), nonce.data(),
                            static_cast<int>(fields[3].size()), fields[3].data(), state_name,
                            static_cast<unsigned>(page_cache ? page_cache->size() : 0),
                            static_cast<unsigned>(cache_pins.route_count()),
                            static_cast<unsigned>(page_protocol.page_index()),
                            static_cast<unsigned>(page_protocol.page_count()));
                        bool sent = send_frame(reply, length, sizeof(reply));
                        for (std::size_t slot = 0; sent && slot < 2; ++slot) {
                            const auto& entry = status_history.entry(slot);
                            const auto key = entry.key();
                            const auto actions = entry.list();
                            length = std::snprintf(
                                reply, sizeof(reply),
                                "DREAMPAD/1 LOCAL_STATUS_ROUTES %.*s %.*s %u %.*s %u %.*s\n",
                                static_cast<int>(nonce.size()), nonce.data(),
                                static_cast<int>(fields[3].size()), fields[3].data(),
                                static_cast<unsigned>(slot), static_cast<int>(key.size()), key.data(),
                                static_cast<unsigned>(entry.page_index),
                                static_cast<int>(actions.size()), actions.data());
                            sent = send_frame(reply, length, sizeof(reply));
                        }
                        if (!sent) ESP_LOGW(kTag, "Local navigation status reply failed");
                    } else ESP_LOGW(kTag, "Invalid local navigation status request");
#else
                    ESP_LOGW(kTag, "Local navigation is unavailable");
#endif
                } else if (line.starts_with("DREAMPAD/1 LOCAL_CACHE_DISARM ")) {
#if DREAMPAD_EXPERIMENTAL_LOCAL_CACHE
                    std::array<std::string_view, 4> fields{};
                    const auto result = local_session.disarm_frame(line, nonce, local_request.pending);
                    if (result != LocalNavigationSession::DisarmResult::invalid &&
                        health_protocol::split(line, fields) && fields[2] == nonce) {
                        if (result == LocalNavigationSession::DisarmResult::done &&
                            (!page_cache || !cache_pins.clear_pins(*page_cache)))
                            ESP_LOGW(kTag, "Cannot clear pins after local navigation");
                        char reply[160];
                        const int length = std::snprintf(
                            reply, sizeof(reply), "DREAMPAD/1 LOCAL_CACHE_DISARM_%s %.*s %.*s\n",
                            result == LocalNavigationSession::DisarmResult::done ? "OK" : "BUSY",
                            static_cast<int>(nonce.size()), nonce.data(),
                            static_cast<int>(fields[3].size()), fields[3].data());
                        if (!send_frame(reply, length, sizeof(reply))) ESP_LOGW(kTag, "Local disarm reply failed");
                    } else ESP_LOGW(kTag, "Invalid local navigation disarm request");
#else
                    ESP_LOGW(kTag, "Local navigation is unavailable");
#endif
                } else if (line.starts_with("DREAMPAD/1 LOCAL_CACHE_ACK ")) {
#if DREAMPAD_EXPERIMENTAL_LOCAL_CACHE
                    std::array<std::string_view, 7> fields{};
                    const bool was_pending = local_session.state() == LocalNavigationSession::State::pending;
                    if (health_protocol::split(line, fields) && fields[5] == ui.current_profile_transfer() &&
                        fields[6] == std::string_view(displayed_page_key.data(), displayed_page_key.size()) &&
                        local_session.acknowledge(line, nonce)) {
                        if (was_pending) {
#if DREAMPAD_TOUCH_DIAGNOSTICS
                            if (navigation_trace.local_cache_requested &&
                                fields[5] == std::string_view(navigation_trace.page_transfer.data())) {
                                navigation_trace.local_acknowledged_at(esp_timer_get_time());
                                store_navigation_trace();
                            }
#endif
                            local_retry_at = 0;
                            local_deadline = 0;
                            ui.set_local_navigation_pending(false);
                            lv_indev_enable(touch, true);
                        }
                    } else ESP_LOGW(kTag, "Invalid local navigation acknowledgement");
#else
                    ESP_LOGW(kTag, "Local navigation is unavailable");
#endif
                } else if (line.starts_with("DREAMPAD/1 LOCAL_CACHE_REJECT ")) {
#if DREAMPAD_EXPERIMENTAL_LOCAL_CACHE
                    std::array<std::string_view, 6> fields{};
                    const bool was_pending = local_session.state() == LocalNavigationSession::State::pending;
                    if (health_protocol::split(line, fields) && local_session.reject_frame(line, nonce)) {
                        cache_pins.invalidate_hints();
                        local_retry_at = 0;
                        if (was_pending) {
#if DREAMPAD_TOUCH_DIAGNOSTICS
                            if (navigation_trace.local_cache_requested &&
                                fields[5] == std::string_view(navigation_trace.page_transfer.data())) {
                                navigation_trace.local_rejected_at(esp_timer_get_time());
                                store_navigation_trace();
                            }
#endif
                            local_deadline = esp_timer_get_time() + 15000000;
                            ESP_LOGW(kTag, "Local page rejected; awaiting host resynchronization");
                        }
                        char reply[160];
                        const int length = std::snprintf(
                            reply, sizeof(reply), "DREAMPAD/1 LOCAL_CACHE_REJECT_OK %.*s %.*s %.*s %.*s\n",
                            static_cast<int>(nonce.size()), nonce.data(),
                            static_cast<int>(fields[3].size()), fields[3].data(),
                            static_cast<int>(fields[4].size()), fields[4].data(),
                            static_cast<int>(fields[5].size()), fields[5].data());
                        if (!send_frame(reply, length, sizeof(reply))) ESP_LOGW(kTag, "Local reject reply failed");
                    } else ESP_LOGW(kTag, "Invalid local navigation rejection");
#else
                    ESP_LOGW(kTag, "Local navigation is unavailable");
#endif
                } else if (line.starts_with("DREAMPAD/1 LOCAL_CACHE_RESYNC_ACK ")) {
#if DREAMPAD_EXPERIMENTAL_LOCAL_CACHE
                    std::array<std::string_view, 7> fields{};
                    const bool was_resync = local_session.state() == LocalNavigationSession::State::resync;
                    if (!page_protocol.active() && !pending_page_cache && health_protocol::split(line, fields) &&
                        fields[5] == ui.current_profile_transfer() &&
                        fields[6] == std::string_view(displayed_page_key.data(), displayed_page_key.size()) &&
                        local_session.acknowledge_resync(line, nonce)) {
                        if (was_resync) {
                            local_deadline = 0;
                            local_retry_at = 0;
                            ui.set_local_navigation_pending(false);
                            lv_indev_enable(touch, true);
                        }
                        char reply[256];
                        const int length = std::snprintf(
                            reply, sizeof(reply), "DREAMPAD/1 LOCAL_CACHE_RESYNC_OK %.*s %.*s %.*s %.*s %.*s\n",
                            static_cast<int>(nonce.size()), nonce.data(),
                            static_cast<int>(fields[3].size()), fields[3].data(),
                            static_cast<int>(fields[4].size()), fields[4].data(),
                            static_cast<int>(fields[5].size()), fields[5].data(),
                            static_cast<int>(fields[6].size()), fields[6].data());
                        if (!send_frame(reply, length, sizeof(reply))) ESP_LOGW(kTag, "Local resync reply failed");
                    } else ESP_LOGW(kTag, "Invalid local resynchronization acknowledgement");
#else
                    ESP_LOGW(kTag, "Local navigation is unavailable");
#endif
                } else if (line.starts_with("DREAMPAD/1 CACHE_PIN_") &&
                           active_transport == ActiveTransport::usb && page_cache) {
                    if (page_protocol.active() || local_session.state() == LocalNavigationSession::State::pending) {
                        ESP_LOGW(kTag, "Cache pin request rejected during a page transfer");
                    } else {
#if DREAMPAD_EXPERIMENTAL_LOCAL_CACHE
                        const std::string_view displayed_key(displayed_page_key.data(), displayed_page_key.size());
#else
                        const std::string_view displayed_key;
#endif
                        const auto result = cache_pins.consume(
                            line, nonce, ui.current_profile_transfer(), *page_cache, displayed_key);
                        if (result.type == cache_pin_protocol::Type::next ||
                            result.type == cache_pin_protocol::Type::committed) {
                            char reply[160];
                            const char* status = result.type == cache_pin_protocol::Type::next
                                ? "CACHE_PIN_NEXT" : "CACHE_PIN_OK";
                            const int length = std::snprintf(reply, sizeof(reply), "DREAMPAD/1 %s %.*s %.*s %u\n",
                                status, static_cast<int>(nonce.size()), nonce.data(),
                                static_cast<int>(result.transfer.size()), result.transfer.data(),
                                static_cast<unsigned>(result.sequence));
                            if (!send_frame(reply, length, sizeof(reply))) ESP_LOGW(kTag, "Cache pin reply failed");
                        } else if (result.type == cache_pin_protocol::Type::invalid) {
                            char reply[96];
                            const int length = std::snprintf(reply, sizeof(reply),
                                "DREAMPAD/1 CACHE_PIN_ERROR %.*s invalid-transaction\n",
                                static_cast<int>(nonce.size()), nonce.data());
                            if (!send_frame(reply, length, sizeof(reply))) ESP_LOGW(kTag, "Cache pin error reply failed");
                        }
                    }
                } else if (line.starts_with("DREAMPAD/1 PAGE_ABORT ") &&
                           active_transport == ActiveTransport::usb) {
                    char expected[128];
                    const int length = std::snprintf(expected, sizeof(expected), "DREAMPAD/1 PAGE_ABORT %.*s %.*s",
                        static_cast<int>(nonce.size()), nonce.data(),
                        static_cast<int>(pending_page_transfer.size()), pending_page_transfer.data());
                    if (pending_page_prefetch && length > 0 && static_cast<std::size_t>(length) < sizeof(expected) &&
                        line == std::string_view(expected, static_cast<std::size_t>(length))) {
                        page_protocol.abort();
                        pending_page_cache = false;
                        pending_page_prefetch = false;
                        abort_bitmap_boot();
                        char reply[128];
                        const int reply_length = std::snprintf(reply, sizeof(reply), "DREAMPAD/1 PAGE_ABORTED %.*s %.*s\n",
                            static_cast<int>(nonce.size()), nonce.data(),
                            static_cast<int>(pending_page_transfer.size()), pending_page_transfer.data());
                        if (!send_frame(reply, reply_length, sizeof(reply))) ESP_LOGW(kTag, "Prefetch abort reply failed");
                    } else ESP_LOGW(kTag, "Invalid prefetch abort");
                } else if ((line.starts_with("DREAMPAD/1 PAGE_LOAD ") ||
                            line.starts_with("DREAMPAD/1 PAGE_PREFETCH ")) &&
                    active_transport == ActiveTransport::usb && page_cache) {
                    PageCache::Request request{};
                    const bool prefetch = line.starts_with("DREAMPAD/1 PAGE_PREFETCH ");
                    if (!PageCache::parse_request(line, nonce, request, prefetch)) {
                        ESP_LOGW(kTag, "Invalid page cache request");
                    } else if (local_session.state() == LocalNavigationSession::State::pending ||
                               (prefetch && local_session.state() == LocalNavigationSession::State::resync)) {
                        char reply[160];
                        const int length = std::snprintf(reply, sizeof(reply),
                            "DREAMPAD/1 PAGE_ERROR %.*s %.*s local-pending\n",
                            static_cast<int>(nonce.size()), nonce.data(),
                            static_cast<int>(request.transfer.size()), request.transfer.data());
                        if (!send_frame(reply, length, sizeof(reply))) ESP_LOGW(kTag, "Local pending reply failed");
                    } else if (bitmap_local_sync_pending && !prefetch) {
                        char reply[128];
                        const int length = std::snprintf(reply, sizeof(reply),
                            "DREAMPAD/1 PAGE_ERROR %.*s %.*s superseded\n",
                            static_cast<int>(nonce.size()), nonce.data(),
                            static_cast<int>(request.transfer.size()), request.transfer.data());
                        if (!send_frame(reply, length, sizeof(reply))) ESP_LOGW(kTag, "Superseded page reply failed");
                        send_bitmap_status(nonce);
                    } else if (!DREAMPAD_EXPERIMENTAL_LOCAL_CACHE && !bitmap_cache.ready() &&
                               (!prefetch || boot_slot >= BitmapBootCache::capacity)) {
                        char reply[128];
                        const int length = std::snprintf(reply, sizeof(reply),
                            "DREAMPAD/1 PAGE_ERROR %.*s %.*s cache-unavailable\n",
                            static_cast<int>(nonce.size()), nonce.data(),
                            static_cast<int>(request.transfer.size()), request.transfer.data());
                        if (!send_frame(reply, length, sizeof(reply))) ESP_LOGW(kTag, "Boot gate reply failed");
                    } else {
                        if (!prefetch && local_session.state() == LocalNavigationSession::State::resync)
                            local_session.resync_started();
                        if (!prefetch && local_session.state() == LocalNavigationSession::State::ready &&
                            !local_session.disarm()) ESP_LOGW(kTag, "Cannot disarm local navigation for PAGE_LOAD");
                        const bool staged_match = !prefetch && staged_page.active && !staged_page.invalidated &&
                            request.key == std::string_view(staged_page.key.data(), 64);
                        if (!prefetch && !cache_pins.clear_pins(*page_cache))
                            ESP_LOGW(kTag, "Cannot clear cache pins after navigation");
#if DREAMPAD_TOUCH_DIAGNOSTICS
                        const auto nav_cache_lookup_started = esp_timer_get_time();
                        if (!prefetch) {
                            navigation_trace.response_at(nav_cache_lookup_started);
                            navigation_trace.cache_lookup_started_at(nav_cache_lookup_started);
                            navigation_trace.set_id(navigation_trace.page_transfer, request.transfer);
                        }
#endif
#if DREAMPAD_PAGE_DIAGNOSTICS
                        page_measurement = {};
                        page_measurement.started = esp_timer_get_time();
                        const auto cache_lookup_started = page_measurement.started;
#endif
                        page_protocol.abort();
                        pending_page_cache = false;
                        pending_page_prefetch = false;
                        const auto* cached = boot_slot < BitmapBootCache::capacity ? nullptr : page_cache->find(request.key);
                        const bool hit = restore_cached_page(cached, request.transfer, true);
#if DREAMPAD_TOUCH_DIAGNOSTICS
                        if (!prefetch) navigation_trace.cache_decided_at(hit, esp_timer_get_time());
#endif
#if DREAMPAD_PAGE_DIAGNOSTICS
                        ESP_LOGI(kTag, "PAGE_DIAG cache=%s lookup_us=%" PRId64
                                 " ram_hits=%u sd_hits=%u sd_read_us=%" PRId64,
                                 hit ? "hit" : "miss",
                                 esp_timer_get_time() - cache_lookup_started,
                                 page_measurement.ram_hits, page_measurement.sd_hits,
                                 page_measurement.sd_read_us);
#endif
                        char reply[256];
                        if (hit) {
                            if (!prefetch) {
                                const bool was_staged = staged_page.active;
                                leave_bitmap();
#if DREAMPAD_RENDER_DIAGNOSTICS
                                if (!staged_match) {
                                    render_measurement = {};
                                    render_measurement.pending = true;
                                    render_measurement.commit_started = esp_timer_get_time();
                                }
#endif
#if DREAMPAD_TOUCH_DIAGNOSTICS
                                navigation_trace.commit_at(esp_timer_get_time(),
                                                           static_cast<int>(page_protocol.page_index()));
#endif
                                if (was_staged) {
                                    const bool presented = restore_staged_buffers(staged_match, request.transfer);
                                    if (!presented) ui.set_profile_page(page_protocol, request.transfer);
#if DREAMPAD_TOUCH_DIAGNOSTICS
                                    if (presented) navigation_trace.staged_presented_at(esp_timer_get_time());
#endif
                                    resume_staged_refresh();
                                } else {
                                    ui.set_profile_page(page_protocol, request.transfer);
                                }
#if DREAMPAD_EXPERIMENTAL_LOCAL_CACHE
                                std::copy(request.key.begin(), request.key.end(), displayed_page_key.begin());
#endif
                                complete_local_resync();
#if DREAMPAD_EXPERIMENTAL_NAV_PAUSE
                                resume_navigation_refresh();
#endif
#if DREAMPAD_RENDER_DIAGNOSTICS
                                render_measurement.setup_us = esp_timer_get_time() - render_measurement.commit_started;
#endif
#if DREAMPAD_TOUCH_DIAGNOSTICS
                                if (navigation_trace.commit >= 0) navigation_trace.setup = esp_timer_get_time();
                                if (navigation_trace.staged_presented >= 0) store_navigation_trace();
#endif
#if DREAMPAD_PAGE_DIAGNOSTICS
                                ESP_LOGI(kTag, "PAGE_DIAG cache_hit_us=%" PRId64 " sd_read_us=%" PRId64
                                         " ram_hits=%u sd_hits=%u",
                                         esp_timer_get_time() - page_measurement.started,
                                         page_measurement.sd_read_us, page_measurement.ram_hits, page_measurement.sd_hits);
#endif
                            }
#if DREAMPAD_EXPERIMENTAL_LOCAL_CACHE
                            if (!prefetch) {
                                lv_refr_now(display);
                            }
#endif
                            const int length = std::snprintf(reply, sizeof(reply),
                                "DREAMPAD/1 PAGE_HIT %.*s %.*s\nDREAMPAD/1 PAGE_OK %.*s %.*s %u\n",
                                static_cast<int>(nonce.size()), nonce.data(),
                                static_cast<int>(request.transfer.size()), request.transfer.data(),
                                static_cast<int>(nonce.size()), nonce.data(),
                                static_cast<int>(request.transfer.size()), request.transfer.data(),
                                static_cast<unsigned int>(page_protocol.page_index()));
                            if (!send_frame(reply, length, sizeof(reply))) ESP_LOGW(kTag, "Cached page reply failed");
#if DREAMPAD_EXPERIMENTAL_LOCAL_CACHE && DREAMPAD_INPUT_LATENCY_DIAGNOSTICS
                            memory_trace.activity(memory_sample(prefetch ? "prefetch_hit" : "page_hit"));
#endif
                        } else {
                            std::copy(request.key.begin(), request.key.end(), pending_page_key.begin());
                            std::copy(request.transfer.begin(), request.transfer.end(), pending_page_transfer.begin());
                            pending_page_cache = true;
                            pending_page_prefetch = prefetch;
                            const int length = std::snprintf(reply, sizeof(reply), "DREAMPAD/1 PAGE_MISS %.*s %.*s\n",
                                static_cast<int>(nonce.size()), nonce.data(),
                                static_cast<int>(request.transfer.size()), request.transfer.data());
                            if (!send_frame(reply, length, sizeof(reply))) ESP_LOGW(kTag, "Page cache miss reply failed");
                        }
                    }
                } else if (line.starts_with("DREAMPAD/1 FOOTER_")) {
                    const auto result = footer_protocol.consume(line, nonce);
                    if (result.type == footer_navigation_protocol::Type::next) {
                        char reply[128];
                        const int length = std::snprintf(reply, sizeof(reply),
                            "DREAMPAD/1 FOOTER_NEXT %.*s %.*s %u\n",
                            static_cast<int>(nonce.size()), nonce.data(),
                            static_cast<int>(result.transfer.size()), result.transfer.data(),
                            static_cast<unsigned>(result.sequence));
                        if (!send_frame(reply, length, sizeof(reply))) ESP_LOGW(kTag, "Footer ack could not be sent");
                    } else if (result.type == footer_navigation_protocol::Type::commit) {
                        cache_pins.invalidate_hints();
                        mark_staged_page_stale();
                        if (displayed_bitmap_slot >= BitmapBootCache::capacity)
                            ui.set_footer_navigation(footer_protocol.buttons(), footer_protocol.committed_transfer());
                        char reply[128];
                        const int length = std::snprintf(reply, sizeof(reply),
                            "DREAMPAD/1 FOOTER_OK %.*s %.*s\n",
                            static_cast<int>(nonce.size()), nonce.data(),
                            static_cast<int>(result.transfer.size()), result.transfer.data());
                        if (!send_frame(reply, length, sizeof(reply))) ESP_LOGW(kTag, "Footer commit reply failed");
                    } else if (result.type == footer_navigation_protocol::Type::invalid) {
                        char reply[128];
                        const int length = std::snprintf(reply, sizeof(reply),
                            "DREAMPAD/1 FOOTER_ERROR %.*s %.*s\n",
                            static_cast<int>(nonce.size()), nonce.data(),
                            static_cast<int>(result.transfer.size()), result.transfer.data());
                        if (!send_frame(reply, length, sizeof(reply))) ESP_LOGW(kTag, "Footer error reply failed");
                    }
                } else if (line.starts_with("DREAMPAD/1 PAGE_DISPLAY ")) {
                    page_display::Mode mode{};
                    if (page_display::parse(line, nonce, mode)) {
                        if (ui.page_display_mode() != mode) invalidate_staged_page();
                        ui.set_page_display(mode);
                        char reply[100];
                        const auto value = line.substr(line.find_last_of(' ') + 1);
                        const int length = std::snprintf(reply, sizeof(reply), "DREAMPAD/1 PAGE_DISPLAY_STATE %.*s %.*s\n",
                            static_cast<int>(nonce.size()), nonce.data(),
                            static_cast<int>(value.size()), value.data());
                        if (!send_frame(reply, length, sizeof(reply))) ESP_LOGW(kTag, "Page display reply failed");
                    } else ESP_LOGW(kTag, "Invalid page display request");
                } else if (line.starts_with("DREAMPAD/1 HEADER_CLOCK_SIZE ")) {
                    unsigned size = 0;
                    if (header_clock::parse(line, nonce, size)) {
                        if (ui.header_clock_size() != size) invalidate_staged_page();
                        ui.set_header_clock_size(size);
                        char reply[100];
                        const int length = std::snprintf(reply, sizeof(reply),
                            "DREAMPAD/1 HEADER_CLOCK_SIZE_STATE %.*s %u\n",
                            static_cast<int>(nonce.size()), nonce.data(), size);
                        if (!send_frame(reply, length, sizeof(reply))) ESP_LOGW(kTag, "Header clock size reply failed");
                    } else ESP_LOGW(kTag, "Invalid header clock size request");
                } else if (line.starts_with("DREAMPAD/1 DISPLAY_BRIGHTNESS ")) {
                    unsigned brightness = 0;
                    if (display_brightness::parse(line, nonce, brightness)) {
                        ui.set_display_brightness(brightness);
                        const auto error = brightness_storage::save(brightness);
                        if (error != ESP_OK) ESP_LOGE(kTag, "Cannot save brightness: %s", esp_err_to_name(error));
                        char reply[100];
                        const int length = std::snprintf(reply, sizeof(reply), "DREAMPAD/1 DISPLAY_BRIGHTNESS_STATE %.*s %u\n",
                            static_cast<int>(nonce.size()), nonce.data(), brightness);
                        if (!send_frame(reply, length, sizeof(reply))) ESP_LOGW(kTag, "Display brightness reply failed");
                    } else ESP_LOGW(kTag, "Invalid display brightness request");
                } else if (line.starts_with("DREAMPAD/1 TILE_STATE ")) {
                    tile_state_protocol::State state{};
                    if (tile_state_protocol::parse(line, nonce, state)) {
                        mark_staged_page_stale();
                        ui.set_tile_state(state.transfer, state.slot, state.value);
                    } else ESP_LOGW(kTag, "Invalid tile state");
                } else if (line.starts_with("DREAMPAD/1 TILE_EVENTS ")) {
                    const std::string expected = "DREAMPAD/1 TILE_EVENTS " + std::string(nonce) + " 1";
                    if (line == expected) ui.set_long_press_enabled(true);
                    else ESP_LOGW(kTag, "Invalid tile event subscription");
                } else if (line.starts_with("DREAMPAD/1 PROFILE_META ")) {
                    profile_menu_protocol::Text meta{};
                    if (profile_menu_protocol::meta(line, nonce, meta)) {
                        mark_staged_page_stale();
                        ui.set_profile_meta(meta);
                    }
                    else ESP_LOGW(kTag, "Invalid profile metadata");
                } else if (line.starts_with("DREAMPAD/1 PROFILE_LIST ")) {
                    profile_menu_protocol::List list{};
                    if (profile_menu_protocol::list(line, nonce, list)) ui.set_profile_list(list);
                    else ESP_LOGW(kTag, "Invalid profile list");
                } else if (line.starts_with("DREAMPAD/1 PROFILE_ITEM ")) {
                    profile_menu_protocol::Item item{};
                    if (profile_menu_protocol::item(line, nonce, item)) ui.set_profile_item(item);
                    else ESP_LOGW(kTag, "Invalid profile list item");
                } else if (line.starts_with("DREAMPAD/1 PAGE_LIST ")) {
                    profile_menu_protocol::List list{};
                    if (profile_menu_protocol::list(line, nonce, list, "PAGE_LIST")) ui.set_profile_list(list, true);
                    else ESP_LOGW(kTag, "Invalid page list");
                } else if (line.starts_with("DREAMPAD/1 PAGE_ITEM ")) {
                    profile_menu_protocol::Item item{};
                    if (profile_menu_protocol::item(line, nonce, item, "PAGE_ITEM")) ui.set_profile_item(item, true);
                    else ESP_LOGW(kTag, "Invalid page list item");
                } else if (line.substr(0, 16) == "DREAMPAD/1 TIME ") {
                    if (!host_clock.sync(line, nonce, tick_ms())) ESP_LOGW(kTag, "Invalid clock synchronization");
                } else if (line.substr(0, 16) == "DREAMPAD/1 DATE ") {
                    char date[11];
                    if (home_protocol::date(line, nonce, date)) {
                        mark_staged_page_stale();
                        ui.set_date(date);
                    }
                    else ESP_LOGW(kTag, "Invalid date synchronization");
                } else if (line.substr(0, 18) == "DREAMPAD/1 VOLUME ") {
                    home_protocol::Volume volume{};
                    if (home_protocol::volume(line, nonce, volume)) {
                        mark_staged_page_stale();
                        ui.set_volume(volume.transfer, volume.value, volume.enabled, volume.muted);
                    } else ESP_LOGW(kTag, "Invalid volume synchronization");
                } else if (line.starts_with("DREAMPAD/1 VOLUME_MUTE_READY ")) {
                    std::string_view transfer;
                    if (home_protocol::mute_ready(line, nonce, transfer)) {
                        mark_staged_page_stale();
                        ui.set_volume_mute_ready(transfer);
                    }
                    else ESP_LOGW(kTag, "Invalid volume mute readiness");
                } else if (line.substr(0, 18) == "DREAMPAD/1 HEALTH ") {
                    health_protocol::Sample sample{};
                    if (health_protocol::sample(line, nonce, sample)) {
                        mark_staged_page_stale();
                        ui.set_health(sample);
                    }
                    else ESP_LOGW(kTag, "Invalid computer health synchronization");
                 } else if (line.starts_with("DREAMPAD/1 DEVICE_HEALTH ")) {
                    health_protocol::DeviceOptions options{};
                    if (health_protocol::device_options(line, nonce, options)) {
                        const auto previous = ui.device_health_enabled();
                        if (ui.set_device_health_options(options)) {
                            if (previous != options.enabled) invalidate_staged_page();
                            const bool cpu_enabled = cpu_sampling_available && (options.enabled & 1);
                            const bool was_enabled = device_cpu_enabled.exchange(cpu_enabled, std::memory_order_relaxed);
                            if (cpu_enabled && !was_enabled) {
                                cpu_last_time = 0;
                                for (auto handle : cpu_samplers) xTaskNotifyGive(handle);
                            }
                            if (!(previous & 4) && (options.enabled & 4)) sd_health_time = 0;
                            if (previous != options.enabled) device_health_time = 0;
                        }
                    } else ESP_LOGW(kTag, "Invalid device health options");
                } else if (line.substr(0, 17) == "DREAMPAD/1 HDISK ") {
                    health_protocol::Disk disk{};
                    if (health_protocol::disk(line, nonce, disk)) {
                        mark_staged_page_stale();
                        ui.set_health_disk(disk);
                    }
                    else ESP_LOGW(kTag, "Invalid disk health synchronization");
                } else if (line.substr(0, 17) == "DREAMPAD/1 THEME ") {
                    constexpr std::string_view prefix = "DREAMPAD/1 THEME ";
                    if (line.substr(prefix.size(), nonce.size()) == nonce &&
                        line.substr(prefix.size() + nonce.size()) == " dark") {
                        if (!ui.theme_dark()) {
                            cache_pins.invalidate_hints();
                            invalidate_staged_page();
                        }
                        ui.set_theme(true);
                    } else if (line.substr(prefix.size(), nonce.size()) == nonce &&
                               line.substr(prefix.size() + nonce.size()) == " light") {
                        if (ui.theme_dark()) {
                            cache_pins.invalidate_hints();
                            invalidate_staged_page();
                        }
                        ui.set_theme(false);
                    } else {
                        ESP_LOGW(kTag, "Invalid theme synchronization");
                    }
                } else if (line.starts_with("DREAMPAD/1 PAGE_BEGIN ") &&
                           local_session.state() == LocalNavigationSession::State::pending) {
                    std::array<std::string_view, 8> fields{};
                    if (health_protocol::split(line, fields) && fields[2] == nonce &&
                        PageCache::valid_token(fields[3])) {
                        char reply[160];
                        const int length = std::snprintf(reply, sizeof(reply),
                            "DREAMPAD/1 PAGE_ERROR %.*s %.*s local-pending\n",
                            static_cast<int>(nonce.size()), nonce.data(),
                            static_cast<int>(fields[3].size()), fields[3].data());
                        if (!send_frame(reply, length, sizeof(reply))) ESP_LOGW(kTag, "Local pending reply failed");
                    } else ESP_LOGW(kTag, "Invalid page transfer while local navigation is pending");
                } else {
                    if (line.starts_with("DREAMPAD/1 PAGE_BEGIN ") &&
                        local_session.state() == LocalNavigationSession::State::resync)
                        local_session.resync_started();
                    const auto result = page_protocol.consume(line, nonce);
                    process_page_result(result, nonce);
                }
            } else {
                ESP_LOGW(kTag, "Invalid USB protocol request");
            }
            input_line_size = 0;
            input_line_overflow = false;
            if (!token.empty()) {
                char reply[kProbeReplyBytes];
                char temperature[12] = "-";
                if (temperature_sensor) {
                    float celsius = 0;
                    const auto error = temperature_sensor_get_celsius(temperature_sensor, &celsius);
                    if (error == ESP_OK && std::isfinite(celsius) && celsius >= -10 && celsius <= 80) {
                        snprintf(temperature, sizeof(temperature), "%ld", std::lround(celsius * 10));
                        if (temperature_failed) {
                            ESP_LOGI(kTag, "Temperature sensor recovered");
                            temperature_failed = false;
                        }
                    } else if (!temperature_failed) {
                        ESP_LOGW(kTag, "Temperature reading unavailable: %s",
                                 error == ESP_OK ? "invalid value" : esp_err_to_name(error));
                        temperature_failed = true;
                    }
                }
                const auto internal_caps = MALLOC_CAP_INTERNAL | MALLOC_CAP_8BIT;
                const auto psram_caps = MALLOC_CAP_SPIRAM | MALLOC_CAP_8BIT;
                const int length = snprintf(
                    reply, sizeof(reply),
                    "\nDREAMPAD/1 PONG %.*s\nDREAMPAD/1 STAT %.*s %" PRIu64 " %u %u %u %u\n"
                    "DREAMPAD/1 INFO %.*s %.31s %s\n"
                    "DREAMPAD/1 CAPS %.*s page-v1 page-nav-v1 page-flow-v1 tile-press-v1 icon-raw-v1 "
                    "icon-bulk-v1 icon-fit-v1 clock-v1 header-clock-size-v1 theme-v1 home-v1 health-v1 profile-menu-v1 "
                    "home-nav-v1 profile-grid-v1 grid-20-v1 page-menu-v1 page-display-v1 icon-background-v1 tile-long-v1 tile-state-v1 display-dim-v1 device-health-v1 footer-nav-v1 footer-state-v1 footer-revision-v1 footer-mode-v1%s%s%s%s%s%s%s%s%s%s%s\n",
                    static_cast<int>(token.size()), token.data(),
                    static_cast<int>(token.size()), token.data(),
                    static_cast<uint64_t>(esp_timer_get_time() / 1000000),
                    static_cast<unsigned int>(heap_caps_get_free_size(internal_caps)),
                    static_cast<unsigned int>(heap_caps_get_total_size(internal_caps)),
                    static_cast<unsigned int>(heap_caps_get_free_size(psram_caps)),
                    static_cast<unsigned int>(heap_caps_get_total_size(psram_caps)),
                    static_cast<int>(token.size()), token.data(),
                    esp_app_get_description()->version, temperature,
                    static_cast<int>(token.size()), token.data(),
                    DREAMPAD_EXPERIMENTAL_LOCAL_CACHE ? " cache-pages-free-v1"
                                                      : " bitmap-boot-v1 bitmap-local-v1",
                    (cached_icons || sd_scratch || (bitmap_cache.available() && page_cache))
                        ? " icon-cache-v1 icon-cache-v2" : "",
                    sd_scratch ? " icon-sd-v1" : "",
                    page_cache && active_transport == ActiveTransport::usb
                        ? " page-cache-v1 page-prefetch-v1 cache-pin-v1" : "",
                    DREAMPAD_EXPERIMENTAL_LOCAL_CACHE && page_cache &&
                            active_transport == ActiveTransport::usb ? " cache-routes-v1 page-menu-close-v1" : "",
                    DREAMPAD_EXPERIMENTAL_LOCAL_CACHE && page_cache &&
                            active_transport == ActiveTransport::usb ? " local-cache-nav-v1" : "",
                    DREAMPAD_EXPERIMENTAL_LOCAL_CACHE && page_cache &&
                            active_transport == ActiveTransport::usb ? " local-cache-page-menu-v1" : "",
                    DREAMPAD_EXPERIMENTAL_LOCAL_CACHE && page_cache &&
                            active_transport == ActiveTransport::usb ? " local-cache-extra-v1" : "",
                    DREAMPAD_EXPERIMENTAL_LOCAL_CACHE && page_cache &&
                            active_transport == ActiveTransport::usb
                        ? " local-cache-prof-menu-v1 local-cache-status-v1" : "",
                    page_prepare_available && active_transport == ActiveTransport::usb
                        ? " page-prepare-v1" : "",
                    DREAMPAD_DIAGNOSTIC_DUMP_V2 && active_transport == ActiveTransport::usb
                        ? " diagnostic-dump-v2" : "");
                if (!send_frame(reply, length, sizeof(reply))) {
                    ESP_LOGW(kTag, "Probe reply could not be sent");
                }
                const auto footer_transfer = footer_protocol.committed_transfer();
                char footer_state[128];
                const int footer_length = std::snprintf(
                    footer_state, sizeof(footer_state), "DREAMPAD/1 FOOTER_STATE %.*s %.*s\n",
                    static_cast<int>(token.size()), token.data(),
                    static_cast<int>(footer_transfer.size()), footer_transfer.data());
                if (!send_frame(footer_state, footer_length, sizeof(footer_state))) {
                    ESP_LOGW(kTag, "Footer state reply could not be sent");
                }
                if (!DREAMPAD_EXPERIMENTAL_LOCAL_CACHE) send_bitmap_status(token);
                report_brightness_change(&page_request, ui.display_brightness());
            }
        }
        if (page_protocol.active() && tick_ms() - page_activity >= 10000) {
            page_protocol.abort();
            abort_bitmap_boot();
            pending_page_cache = false;
            pending_page_prefetch = false;
            if (staged_page.active) {
                restore_staged_buffers(false, {});
                ui.set_disconnected();
                lv_obj_invalidate(lv_screen_active());
                resume_staged_refresh();
            }
            ESP_LOGW(kTag, "Profile page transfer timed out");
        }
        const uint32_t now = tick_ms();
#if DREAMPAD_CPU_DIAGNOSTICS && CONFIG_FREERTOS_GENERATE_RUN_TIME_STATS
        const int64_t diagnostic_time = esp_timer_get_time();
        if (cpu_sampling_available && diagnostic_time - diagnostic_previous_time >= 2000000) {
            const auto elapsed = static_cast<uint32_t>(diagnostic_time - diagnostic_previous_time);
            std::array<unsigned, 2> load{};
            for (int core = 0; core < 2; ++core) {
                const auto idle = static_cast<uint32_t>(ulTaskGetIdleRunTimeCounterForCore(core));
                const auto idle_elapsed = idle - diagnostic_idle_previous[core];
                load[core] = 100 - static_cast<unsigned>(std::min(idle_elapsed, elapsed) * uint64_t{100} / elapsed);
                diagnostic_idle_previous[core] = idle;
            }
            ESP_LOGI(kTag, "CPU_DIAG core0=%u%% core1=%u%% transfer=%u connected=%u",
                     load[0], load[1], page_protocol.active() ? 1U : 0U,
                     active_transport != ActiveTransport::none ? 1U : 0U);
            diagnostic_previous_time = diagnostic_time;
        }
#endif
        const unsigned device_metrics = ui.device_health_enabled();
        if (!(device_metrics & 1)) {
            device_cpu_enabled.store(false, std::memory_order_relaxed);
            cpu_last_time = 0;
        }
        if (device_metrics && !page_protocol.active() &&
            (device_health_time == 0 || now - device_health_time >= 2000)) {
            device_health_time = now;
            char cpu[40] = "Unavailable";
            char ram[64] = "Unavailable";
            char psram[64] = "Unavailable";
            char sd[72] = "Unavailable";
            if (device_metrics & 1) {
                if (cpu_sampling_available) {
                    std::array<uint32_t, 2> idle{};
#if CONFIG_FREERTOS_GENERATE_RUN_TIME_STATS
                    for (int core = 0; core < 2; ++core)
                        idle[core] = static_cast<uint32_t>(ulTaskGetIdleRunTimeCounterForCore(core));
#endif
                    if (cpu_last_time && now - cpu_last_time >= 1000) {
                        const uint64_t elapsed_us = uint64_t{now - cpu_last_time} * 2000;
                        const uint64_t idle_us = uint64_t{uint32_t(idle[0] - idle_previous[0])} +
                                                 uint32_t(idle[1] - idle_previous[1]);
                        const unsigned load = 100 - static_cast<unsigned>(std::min(idle_us, elapsed_us) * 100 / elapsed_us);
                        std::snprintf(cpu, sizeof(cpu), "~%u%%", load);
                    }
                    idle_previous = idle;
                    cpu_last_time = now;
                }
            }
            if (device_metrics & 2) {
                const auto ram_total = heap_caps_get_total_size(MALLOC_CAP_INTERNAL | MALLOC_CAP_8BIT);
                const auto ram_free = heap_caps_get_free_size(MALLOC_CAP_INTERNAL | MALLOC_CAP_8BIT);
                const auto psram_total = heap_caps_get_total_size(MALLOC_CAP_SPIRAM | MALLOC_CAP_8BIT);
                const auto psram_free = heap_caps_get_free_size(MALLOC_CAP_SPIRAM | MALLOC_CAP_8BIT);
                std::snprintf(ram, sizeof(ram), "%u / %u KiB",
                              static_cast<unsigned>((ram_total - ram_free) / 1024), static_cast<unsigned>(ram_total / 1024));
                std::snprintf(psram, sizeof(psram), "%u / %u KiB",
                              static_cast<unsigned>((psram_total - psram_free) / 1024), static_cast<unsigned>(psram_total / 1024));
            }
            if (device_metrics & 4) {
                if (!sd_health_time || now - sd_health_time >= 30000) {
                    sd_health_time = now;
                    sd_health_valid = sd_cache.available() &&
                        esp_vfs_fat_info("/sdcard", &sd_total, &sd_free) == ESP_OK && sd_total >= sd_free;
                }
                if (sd_health_valid)
                    std::snprintf(sd, sizeof(sd), "%" PRIu64 " / %" PRIu64 " MiB",
                                  (sd_total - sd_free) / 1048576, sd_total / 1048576);
            }
            mark_staged_page_stale();
            invalidation_source = "health";
            ui.set_device_health(cpu, ram, psram, sd);
            invalidation_source = "loop";
        }
        if (active_transport != ActiveTransport::none &&
            host_connection.expired(now, usb_serial_jtag_is_connected())) {
            clear_session();
            active_transport = ActiveTransport::none;
            ESP_LOGI(kTag, "Host connection timed out");
        }
        invalidation_source = "clock";
        if (ui.set_clock(host_clock.valid(), host_clock.seconds(tick_ms())))
            mark_staged_page_stale();
        invalidation_source = "loop";
#if DREAMPAD_INPUT_LATENCY_DIAGNOSTICS || DREAMPAD_TOUCH_DIAGNOSTICS
        const auto handler_started = esp_timer_get_time();
#endif
#if DREAMPAD_TOUCH_DIAGNOSTICS
        touch_handler_start = handler_started;
#endif
        invalidation_source = "lvgl";
#if DREAMPAD_STATIC_HOME
        service_static_home(ui, display, has_active_nonce && !page_protocol.active());
#endif
        const uint32_t delay_ms = std::clamp(lv_timer_handler(), uint32_t{5},
                                             page_protocol.active() ? uint32_t{5} : uint32_t{20});
        invalidation_source = "loop";
#if DREAMPAD_TOUCH_DIAGNOSTICS
        if (navigation_trace.active && navigation_trace.local_bitmap_requested)
            navigation_trace.local_handler_returned_at(esp_timer_get_time());
#endif
#if DREAMPAD_EXPERIMENTAL_LOCAL_CACHE
#if DREAMPAD_FOLLOWUP_DIAGNOSTICS
        {
            const InvalidationScope source("local_request");
            process_local_request();
        }
#else
        process_local_request();
#endif
        const auto local_now = esp_timer_get_time();
        if (local_session.state() == LocalNavigationSession::State::pending && local_retry_at != 0 &&
            local_now >= local_retry_at && local_now < local_deadline && has_active_nonce) {
            std::array<char, 512> event{};
            const auto length = local_session.event({active_nonce.data(), active_nonce.size()}, event);
            const bool sent = length && send_frame(event.data(), static_cast<int>(length), event.size());
#if DREAMPAD_TOUCH_DIAGNOSTICS
            navigation_trace.local_event_sent_at(sent, esp_timer_get_time());
#endif
            if (!sent)
                ESP_LOGW(kTag, "Local navigation event retry failed");
            local_retry_at = local_now + 500000;
        }
        if ((local_session.state() == LocalNavigationSession::State::pending ||
             local_session.state() == LocalNavigationSession::State::resync) &&
            local_deadline != 0 && local_now >= local_deadline && !page_protocol.active()) {
            ESP_LOGE(kTag, "Local navigation synchronization timed out");
#if DREAMPAD_TOUCH_DIAGNOSTICS
            if (navigation_trace.active && navigation_trace.local_cache_requested && navigation_trace.commit >= 0) {
                navigation_trace.local_timed_out_at(local_now);
                store_navigation_trace();
            }
#endif
            local_session.disconnect();
            cache_pins.invalidate_hints();
            displayed_page_key = {};
            local_deadline = 0;
            local_retry_at = 0;
            ui.set_local_navigation_pending(false);
            ui.set_disconnected();
            lv_indev_enable(touch, true);
        }
#endif
        if (pending_bitmap_slot < BitmapBootCache::capacity) {
            const auto slot = pending_bitmap_slot;
            pending_bitmap_slot = SIZE_MAX;
            if (!pending_page_prefetch) {
                const auto transfer = page_protocol.active() ? page_protocol.transfer_id()
                    : pending_page_cache ? std::string_view(pending_page_transfer.data(), 32) : std::string_view{};
                if (!transfer.empty()) {
                    std::copy(transfer.begin(), transfer.end(), superseded_page_transfer.begin());
                    superseded_page_transfer[32] = '\0';
                }
            }
            if (staged_page.active) {
                restore_staged_buffers(false, {});
                resume_staged_refresh();
            } else {
                staged_page.pending = false;
            }
            std::array<uint8_t, 16> random{};
            std::array<char, 33> transfer{};
            esp_fill_random(random.data(), random.size());
            for (std::size_t i = 0; i < random.size(); ++i) {
                transfer[i * 2] = hex_digits[random[i] >> 4];
                transfer[i * 2 + 1] = hex_digits[random[i] & 15];
            }
            const bitmap_boot_protocol::Show request{
                transfer.data(), bitmap_cache.slot_key(slot), slot,
                bitmap_navigation.index(slot), bitmap_navigation.count(),
            };
#if DREAMPAD_TOUCH_DIAGNOSTICS
            navigation_trace.set_id(navigation_trace.page_transfer, request.transfer);
            navigation_trace.local_bitmap_commit_at(esp_timer_get_time(), static_cast<int>(request.index));
#endif
            if (present_bitmap(request)) {
                bitmap_local_sync_pending = true;
#if DREAMPAD_TOUCH_DIAGNOSTICS
                navigation_trace.local_bitmap_presented_at(esp_timer_get_time());
                if (navigation_trace.active) store_navigation_trace();
#endif
                if (has_active_nonce)
                    send_bitmap_status(std::string_view(active_nonce.data(), active_nonce.size()));
            } else {
                ESP_LOGE(kTag, "Local bitmap presentation failed");
            }
        }
        prepare_staged_page();
#if DREAMPAD_INPUT_LATENCY_DIAGNOSTICS || DREAMPAD_TOUCH_DIAGNOSTICS
        const auto handler_finished = esp_timer_get_time();
#if DREAMPAD_TOUCH_DIAGNOSTICS
        last_handler_end = handler_finished;
#endif
#endif
#if DREAMPAD_INPUT_LATENCY_DIAGNOSTICS
        touch_latency.handler(handler_finished - handler_started);
        if (touch_report_ready) {
            touch_report_ready = false;
            store_touch_latency(true);
        } else if (touch_latency.expire(handler_finished)) {
            store_touch_latency(false);
        }
#endif
#if DREAMPAD_DIAGNOSTIC_DUMP_V2
        const auto diagnostic_now = static_cast<uint64_t>(esp_timer_get_time() / 1000);
        diagnostic_server.expire(diagnostic_now);
        if (has_active_nonce && !page_protocol.active() && !diagnostic_pending.value().empty()) {
            const auto response = diagnostic_server.handle(diagnostic_pending.value(), diagnostic_now, diagnostic_frame);
            diagnostic_pending.clear();
            if (response == diagnostic_dump::Reply::ready &&
                diagnostic_frame.size + 1 <= kUsbTxBufferBytes) {
                diagnostic_wire[0] = '\n';
                std::copy_n(diagnostic_frame.bytes.begin(), diagnostic_frame.size, diagnostic_wire.begin() + 1);
                const auto length = diagnostic_frame.size + 1;
                const auto written = usb_serial_jtag_write_bytes(
                    reinterpret_cast<const char*>(diagnostic_wire.data()), length, 0);
                if (written != static_cast<int>(length))
                    ESP_LOGW(kTag, "Diagnostic dump response was not fully queued");
            } else {
                ESP_LOGW(kTag, "Diagnostic dump response could not be encoded");
            }
        }
#endif
        if (!reported_stack && tick_ms() - started >= 5000) {
            ESP_LOGI(kTag, "Minimum free main stack: %u bytes",
                     static_cast<unsigned int>(uxTaskGetStackHighWaterMark(nullptr)));
            lv_mem_monitor_t memory{};
            lv_mem_monitor(&memory);
            ESP_LOGI(kTag, "LVGL memory: %u bytes free, largest block %u bytes, peak %u bytes",
                     static_cast<unsigned int>(memory.free_size),
                     static_cast<unsigned int>(memory.free_biggest_size),
                     static_cast<unsigned int>(memory.max_used));
            reported_stack = true;
        }
        if (page_protocol.active() && received == 0) {
            active_batches = 0;
            taskYIELD();
        } else if (page_protocol.active() && received > 0 && ++active_batches < 16) {
            taskYIELD();
        } else {
            active_batches = 0;
            if (ulTaskNotifyTake(pdTRUE, std::max<TickType_t>(1, pdMS_TO_TICKS(delay_ms))) > 0) {
#if DREAMPAD_TOUCH_DIAGNOSTICS
                last_notify_wake = esp_timer_get_time();
#endif
                lv_timer_ready(touch_read_timer);
            }
        }
    }
}
