#include "esp_heap_caps.h"
#include "esp_app_desc.h"
#include "esp_display_panel.hpp"
#include "esp_log.h"
#include "esp_psram.h"
#include "esp_timer.h"
#include "esp_vfs_fat.h"
#include "freertos/FreeRTOS.h"
#include "freertos/semphr.h"
#include "freertos/task.h"
#include "lvgl.h"
#include "demo_ui.hpp"
#include "host_clock.hpp"
#include "header_clock.hpp"
#include "host_connection.hpp"
#include "home_protocol.hpp"
#include "navigation_timing.hpp"
#include "tile_state_protocol.hpp"
#include "sd_icon_cache.hpp"
#include "page_cache.hpp"
#include "cache_pin_protocol.hpp"
#include "footer_revision_mode.hpp"
#include "display_brightness.hpp"
#include "brightness_storage.hpp"
#include "nvs_flash.h"
#include "usb_probe.hpp"
#include "driver/usb_serial_jtag.h"
#include "driver/temperature_sensor.h"
#include "mbedtls/sha256.h"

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

#if DREAMPAD_INPUT_LATENCY_DIAGNOSTICS
#include "touch_latency_diagnostic.hpp"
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

#if DREAMPAD_RENDER_DIAGNOSTICS
#include "src/display/lv_display_private.h"
#include "src/misc/lv_area_private.h"
#endif

namespace {
constexpr const char* kTag = "dreampad";
constexpr int kWidth = 1024;
constexpr int kHeight = 600;
constexpr std::size_t kUsbTxBufferBytes = 1024;
constexpr std::size_t kProbeReplyBytes = 768;
static_assert(kProbeReplyBytes <= kUsbTxBufferBytes);
static_assert(DREAMPAD_DRAW_BUFFER_LINES > 0 && DREAMPAD_DRAW_BUFFER_LINES <= kHeight);
constexpr size_t kBufferBytes = kWidth * DREAMPAD_DRAW_BUFFER_LINES * 2;

std::atomic<bool> device_cpu_enabled{false};
std::atomic<uint32_t> touch_irq_timestamp_us{0};
TaskHandle_t touch_task_handle = nullptr;

#if DREAMPAD_TOUCH_DIAGNOSTICS
navigation_timing::Trace navigation_trace;
std::array<navigation_timing::Trace, 32> navigation_records{};
std::size_t navigation_record_count = 0;
uint32_t navigation_record_dropped = 0;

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
    ESP_LOGI(kTag, "TOUCH_LATENCY_BUFFER count=%u dropped=%" PRIu32,
             static_cast<unsigned>(touch_latency_record_count), touch_latency_dropped);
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
                 " wait_start=%" PRId64 " vsync1=%" PRId64 " vsync2=%" PRId64 " ready=%" PRId64,
                 static_cast<unsigned>(i), t.kind ? t.kind : "unknown", t.committed_page,
                 t.request_transfer.data(), t.page_transfer.data(),
                 t.irq, t.press, t.lvgl_pressed, t.release, t.clicked, t.request, t.tx_start, t.sent,
                 t.response, t.cache_lookup_start, t.cache_lookup_end,
                 t.cache_decided ? (t.cache_hit ? "hit" : "miss") : "unknown",
                 t.first_page_frame, t.commit, t.setup, t.refresh, t.first_flush, t.swap,
                 t.wait_start, t.vsync1, t.vsync2, t.ready);
    }
    ESP_LOGI(kTag, "NAV_TIMING_DUMP_DONE count=%u",
             static_cast<unsigned>(navigation_record_count));
#endif
    ESP_LOGI(kTag, "TOUCH_LATENCY_DUMP_DONE count=%u",
             static_cast<unsigned>(touch_latency_record_count));
}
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

bool IRAM_ATTR on_refresh_finished(void*)
{
    BaseType_t woken = pdFALSE;
    xSemaphoreGiveFromISR(refresh_semaphore, &woken);
    return woken == pdTRUE;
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
};

RenderMeasurement render_measurement;

void measure_refresh(lv_event_t* event)
{
    auto& m = render_measurement;
    if (!m.pending) return;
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
#if DREAMPAD_TOUCH_DIAGNOSTICS
        if (navigation_trace.commit >= 0 && navigation_trace.setup >= 0)
            navigation_trace.refresh = m.refresh_started;
#endif
    } else if (code == LV_EVENT_REFR_READY && m.flushes > 0) {
        const auto finished = esp_timer_get_time();
        m.pending = false;
        ESP_LOGI(kTag, "Page render: buffer_lines=%d double_buffer=%d setup_us=%" PRId64
                 " refresh_us=%" PRId64 " flush_us=%" PRId64
                 " flushes=%" PRIu32 " pixels=%" PRIu64 " commit_to_refresh_us=%" PRId64,
                 DREAMPAD_DOUBLE_BUFFER ? kHeight : DREAMPAD_DRAW_BUFFER_LINES,
                 DREAMPAD_DOUBLE_BUFFER, m.setup_us, finished - m.refresh_started,
                 m.flush_us, m.flushes, m.pixels, finished - m.commit_started);
        ESP_LOGI(kTag, "Page invalidations: requests=%" PRIu32 " full_screen=%" PRIu32
                 " overflows=%" PRIu32, m.invalidations, m.full_screen_invalidations,
                 m.invalidation_overflows);
#if DREAMPAD_TOUCH_DIAGNOSTICS
        auto& t = navigation_trace;
        t.ready_at(finished);
        if (t.active && t.commit >= 0 && t.setup >= 0 && t.refresh >= 0 && t.swap >= 0) {
            if (navigation_record_count < navigation_records.size()) {
                navigation_records[navigation_record_count++] = t;
            } else {
                ++navigation_record_dropped;
            }
            t.active = false;
        }
#endif
    }
}
#endif

struct PageRequestContext {
    const std::array<char, UsbProbe::token_size>* nonce;
    const bool* has_nonce;
    const footer_revision_mode::Negotiation* footer_mode;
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

bool request_profile_page(void* context, const char* transfer_id, std::size_t page_index)
{
    const auto& request = *static_cast<PageRequestContext*>(context);
    if (!*request.has_nonce) {
        return false;
    }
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
        ESP_LOGW(kTag, "Page request could not be sent");
        return false;
    }
    return true;
}

bool request_profile_list(void* context, const char* transfer_id, std::size_t offset)
{
    const auto& request = *static_cast<PageRequestContext*>(context);
    if (!*request.has_nonce) return false;
    char frame[160];
    const int length = std::snprintf(frame, sizeof(frame), "DREAMPAD/1 PROFILE_LIST_REQUEST %.*s %s %u\n",
                                     static_cast<int>(request.nonce->size()), request.nonce->data(), transfer_id,
                                     static_cast<unsigned>(offset));
    return send_frame(frame, length, sizeof(frame));
}

bool request_page_list(void* context, const char* transfer_id, std::size_t offset)
{
    const auto& request = *static_cast<PageRequestContext*>(context);
    if (!*request.has_nonce) return false;
    char frame[160];
    const int length = std::snprintf(frame, sizeof(frame), "DREAMPAD/1 PAGE_LIST_REQUEST %.*s %s %u\n",
                                     static_cast<int>(request.nonce->size()), request.nonce->data(), transfer_id,
                                     static_cast<unsigned>(offset));
    return send_frame(frame, length, sizeof(frame));
}

bool request_home(void* context, const char* transfer_id)
{
    const auto& request = *static_cast<PageRequestContext*>(context);
    if (!*request.has_nonce) return false;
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
    return sent;
}

bool select_profile(void* context, const char* transfer_id, const char* revision, std::size_t index)
{
    const auto& request = *static_cast<PageRequestContext*>(context);
    if (!*request.has_nonce) return false;
    char frame[192];
    const int length = std::snprintf(frame, sizeof(frame), "DREAMPAD/1 PROFILE_SELECT %.*s %s %s %u\n",
                                     static_cast<int>(request.nonce->size()), request.nonce->data(), transfer_id,
                                     revision, static_cast<unsigned>(index));
    return send_frame(frame, length, sizeof(frame));
}

bool select_page(void* context, const char* transfer_id, const char* revision, std::size_t index)
{
    const auto& request = *static_cast<PageRequestContext*>(context);
    if (!*request.has_nonce) return false;
    char frame[192];
    const int length = std::snprintf(frame, sizeof(frame), "DREAMPAD/1 PAGE_SELECT %.*s %s %s %u\n",
                                     static_cast<int>(request.nonce->size()), request.nonce->data(), transfer_id,
                                     revision, static_cast<unsigned>(index));
    return send_frame(frame, length, sizeof(frame));
}

bool report_button_press(void* context, const char* transfer_id, std::size_t slot)
{
    const auto& request = *static_cast<PageRequestContext*>(context);
    if (!*request.has_nonce) {
        return false;
    }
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
    const auto& request = *static_cast<PageRequestContext*>(context);
    if (!*request.has_nonce || slot >= footer_navigation_protocol::button_count) return false;
    char frame[256];
    const int length = request.footer_mode->enabled()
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
    return sent;
}

bool report_button_long_press(void* context, const char* transfer_id, std::size_t slot)
{
    const auto& request = *static_cast<PageRequestContext*>(context);
    if (!*request.has_nonce) return false;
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
    if (!*request.has_nonce || value > 100) return false;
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
    if (!*request.has_nonce) return false;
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

void flush(lv_display_t* display, const lv_area_t* area, uint8_t* pixels)
{
    auto* lcd = static_cast<esp_panel::drivers::LCD*>(lv_display_get_user_data(display));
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
#endif
#if DREAMPAD_DOUBLE_BUFFER
    if (lv_display_flush_is_last(display)) {
        if (!lcd->switchFrameBufferTo(pixels)) {
            fail("LCD frame buffer switch failed");
        }
#if DREAMPAD_TOUCH_DIAGNOSTICS
        if (navigation_trace.active && navigation_trace.refresh >= 0 && navigation_trace.swap < 0)
            navigation_trace.swap = esp_timer_get_time();
#endif
        // Two completions cover an ISR racing the switch and DMA prefetch.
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
#endif
#if CONFIG_APPTRACE_SV_ENABLE
        SEGGER_SYSVIEW_OnUserStart(2);
#endif
        for (int i = 0; i < 2; ++i) {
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
#if CONFIG_APPTRACE_SV_ENABLE
        SEGGER_SYSVIEW_OnUserStop(2);
#endif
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
    if (render_measurement.pending) {
        render_measurement.flush_us += esp_timer_get_time() - flush_started;
        ++render_measurement.flushes;
        render_measurement.pixels += static_cast<uint64_t>(area->x2 - area->x1 + 1) *
                                     static_cast<uint64_t>(area->y2 - area->y1 + 1);
    }
#endif
#if DREAMPAD_INPUT_LATENCY_DIAGNOSTICS
    touch_latency.flush_complete(esp_timer_get_time(), lv_display_flush_is_last(display));
#endif
    lv_display_flush_ready(display);
}

void read_touch(lv_indev_t* input, lv_indev_data_t* data)
{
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
#if DREAMPAD_TOUCH_DIAGNOSTICS
    uint32_t irq_us = 0;
    if (count > 0) irq_us = touch_irq_timestamp_us.exchange(0, std::memory_order_relaxed);
    else touch_irq_timestamp_us.store(0, std::memory_order_relaxed);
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
    if (count) {
        data->point.x = point.x;
        data->point.y = point.y;
    }
}

}

extern "C" void app_main()
{
    if (!esp_psram_is_initialized()) {
        fail("PSRAM is not initialized");
    }
    ESP_LOGI(kTag, "PSRAM available to heap: %u bytes",
             static_cast<unsigned int>(heap_caps_get_total_size(MALLOC_CAP_SPIRAM)));
    esp_panel::board::Board board;
    if (!board.init()) {
        fail("Board initialization failed");
    }
#if DREAMPAD_DOUBLE_BUFFER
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

    lv_init();
    lv_tick_set_cb(tick_ms);
    auto* display = lv_display_create(kWidth, kHeight);
#if DREAMPAD_DOUBLE_BUFFER
    auto* draw_buffer = board.getLCD()->getFrameBufferByIndex(1);
    auto* second_buffer = board.getLCD()->getFrameBufferByIndex(0);
    refresh_semaphore = xSemaphoreCreateBinaryStatic(&refresh_semaphore_storage);
    if (!display || !draw_buffer || !second_buffer || !refresh_semaphore ||
        !board.getLCD()->attachRefreshFinishCallback(on_refresh_finished)) {
        fail("LCD double buffer initialization failed");
    }
#else
    auto* draw_buffer = heap_caps_malloc(kBufferBytes, MALLOC_CAP_SPIRAM | MALLOC_CAP_8BIT);
    if (!display || !draw_buffer) {
        fail("LVGL display or draw buffer allocation failed");
    }
#endif
    lv_display_set_color_format(display, LV_COLOR_FORMAT_RGB565);
    lv_display_set_user_data(display, board.getLCD());
#if DREAMPAD_DOUBLE_BUFFER
    lv_display_set_buffers(display, draw_buffer, second_buffer, kWidth * kHeight * 2,
                           LV_DISPLAY_RENDER_MODE_DIRECT);
#else
    lv_display_set_buffers(display, draw_buffer, nullptr, kBufferBytes, LV_DISPLAY_RENDER_MODE_PARTIAL);
#endif
    lv_display_set_flush_cb(display, flush);
#if DREAMPAD_EXPERIMENTAL_NAV_PAUSE
    navigation_refresh_timer = lv_display_get_refr_timer(display);
    if (!navigation_refresh_timer) fail("LVGL refresh timer unavailable");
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
        touch_task_handle = xTaskGetCurrentTaskHandle();
        if (!board.getTouch()->attachInterruptCallback(on_touch_interrupt)) {
            fail("Touch interrupt callback initialization failed");
        }
    } else {
        ESP_LOGW(kTag, "Touch interrupt unavailable; using periodic input reads");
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
    constexpr std::size_t cache_reserve = 1024 * 1024;
    const auto cache_caps = MALLOC_CAP_SPIRAM | MALLOC_CAP_8BIT;
    const auto free_psram = heap_caps_get_free_size(cache_caps);
    const auto largest = heap_caps_get_largest_free_block(cache_caps);
    const std::size_t cache_count = free_psram > cache_reserve
        ? std::min({IconCache::max_slots, (free_psram - cache_reserve) / ProfilePageProtocol::icon_bytes,
                    largest / ProfilePageProtocol::icon_bytes})
        : 0;
    auto* cached_icons = cache_count ? static_cast<uint8_t*>(
        heap_caps_malloc(cache_count * ProfilePageProtocol::icon_bytes, cache_caps)) : nullptr;
    static IconCache icon_cache;
    icon_cache.initialize(cached_icons, cached_icons ? cache_count : 0, ProfilePageProtocol::icon_bytes);
    if (!cached_icons) {
        ESP_LOGW(kTag, "Icon cache unavailable; using uncached transfers");
    } else {
        ESP_LOGI(kTag, "Icon cache capacity: %u", static_cast<unsigned int>(cache_count));
    }
    // These long-lived objects are too large for the main task's stack.
    static DemoUI ui(displayed_icons);
    ui.create(lv_screen_active());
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
    PageCache* page_cache = nullptr;
    if (heap_caps_get_free_size(cache_caps) > sizeof(PageCache) + 512 * 1024) {
        auto* memory = heap_caps_malloc(sizeof(PageCache), cache_caps);
        if (memory) page_cache = new (memory) PageCache{};
    }
    if (!page_cache) ESP_LOGW(kTag, "Page cache unavailable; using full page transfers");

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
    std::array<char, 512> input_line{};
    std::size_t input_line_size = 0;
    bool input_line_overflow = false;
    std::array<char, UsbProbe::token_size> active_nonce{};
    std::array<char, 64> pending_page_key{};
    std::array<char, 32> pending_page_transfer{};
    bool pending_page_cache = false;
    bool pending_page_prefetch = false;
    bool has_active_nonce = false;
    footer_revision_mode::Negotiation footer_mode;
    static cache_pin_protocol::Protocol cache_pins;

    usb_serial_jtag_driver_config_t usb_config{kUsbTxBufferBytes, 4096};
    ESP_ERROR_CHECK(usb_serial_jtag_driver_install(&usb_config));
    PageRequestContext page_request{&active_nonce, &has_active_nonce, &footer_mode};
    ui.set_page_request_handler(request_profile_page, &page_request);
    ui.set_profile_handlers(request_profile_list, select_profile, &page_request);
    ui.set_page_menu_handlers(request_page_list, select_page);
    ui.set_home_handler(request_home, &page_request);
    ui.set_footer_navigation_handler(report_footer_press, &page_request);
    ui.set_button_press_handler(report_button_press, &page_request);
    ui.set_button_long_press_handler(report_button_long_press);
    ui.set_volume_handler(report_volume_change, &page_request);
    ui.set_brightness_handler(save_and_report_brightness, &page_request);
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
    const auto clear_session = [&] {
        has_active_nonce = false;
        footer_mode.reset();
#if DREAMPAD_EXPERIMENTAL_NAV_PAUSE
        resume_navigation_refresh();
#endif
#if DREAMPAD_TOUCH_DIAGNOSTICS
        navigation_trace = {};
#endif
        pending_page_cache = false;
        pending_page_prefetch = false;
        if (page_cache && !cache_pins.reset_session(*page_cache))
            ESP_LOGW(kTag, "Cannot clear cache pins after disconnect");
        page_protocol.abort();
        host_clock.clear();
        input_line_size = 0;
        input_line_overflow = false;
        probe = UsbProbe{};
        ui.set_disconnected();
        device_cpu_enabled.store(false, std::memory_order_relaxed);
        cpu_last_time = 0;
    };
    const auto process_page_result = [&](const ProfilePageProtocol::Result& result, std::string_view nonce) {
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
            pending_page_cache = false;
            pending_page_prefetch = false;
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
                                                 page_protocol.expected_crc(result.slot));
#if DREAMPAD_PAGE_DIAGNOSTICS
            if (cached) ++page_measurement.ram_hits;
            const auto sd_read_started = esp_timer_get_time();
#endif
            if (!cached && sd_scratch &&
                sd_cache.read(page_protocol.digest(result.slot), page_protocol.expected_crc(result.slot),
                              sd_scratch, page_protocol.current_icon_bytes())) {
                cached = sd_scratch;
                icon_cache.put(page_protocol.digest(result.slot), page_protocol.expected_crc(result.slot), cached);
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
            icon_cache.put(actual, page_protocol.expected_crc(result.slot), page_protocol.icon(result.slot));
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
                return;
            }
#if DREAMPAD_RENDER_DIAGNOSTICS
            render_measurement = {};
            render_measurement.pending = true;
            render_measurement.commit_started = esp_timer_get_time();
#endif
#if DREAMPAD_TOUCH_DIAGNOSTICS
            navigation_trace.commit_at(esp_timer_get_time(), static_cast<int>(page_protocol.page_index()));
#endif
            ui.set_profile_page(page_protocol, result.transfer_id);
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
            char acknowledgement[128];
            const int length = std::snprintf(acknowledgement, sizeof(acknowledgement),
                                             "DREAMPAD/1 PAGE_OK %.*s %.*s %u\n",
                                             static_cast<int>(nonce.size()), nonce.data(),
                                             static_cast<int>(result.transfer_id.size()), result.transfer_id.data(),
                                             static_cast<unsigned int>(result.page_index));
            if (!send_frame(acknowledgement, length, sizeof(acknowledgement))) {
                ESP_LOGW(kTag, "Page acknowledgement could not be sent");
            }
        }
    };
    while (true) {
#if DREAMPAD_EXPERIMENTAL_NAV_PAUSE
        if (navigation_refresh_deadline && esp_timer_get_time() >= navigation_refresh_deadline)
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
#if DREAMPAD_INPUT_LATENCY_DIAGNOSTICS
            if (!input_line_overflow && line == "DREAMPAD/1 TOUCH_LATENCY_DUMP") {
                dump_touch_latency();
            } else
#endif
            if (input_line_overflow) {
                ESP_LOGW(kTag, "Oversized USB protocol line discarded");
            } else if (!token.empty()) {
                if (!has_active_nonce || token != std::string_view(active_nonce.data(), active_nonce.size())) {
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
                if (line.starts_with("DREAMPAD/1 FOOTER_MODE ")) {
                    if (footer_mode.negotiate(line, nonce)) {
                        char reply[96];
                        const int length = std::snprintf(reply, sizeof(reply), "DREAMPAD/1 FOOTER_MODE_OK %.*s 2\n",
                                                        static_cast<int>(nonce.size()), nonce.data());
                        if (!send_frame(reply, length, sizeof(reply))) {
                            footer_mode.reset();
                            ESP_LOGW(kTag, "Footer mode acknowledgement could not be sent");
                        }
                    } else ESP_LOGW(kTag, "Invalid footer mode request");
                } else if (line.starts_with("DREAMPAD/1 CACHE_PIN_") &&
                           active_transport == ActiveTransport::usb && page_cache) {
                    if (page_protocol.active()) {
                        ESP_LOGW(kTag, "Cache pin request rejected during a page transfer");
                    } else {
                        const auto result = cache_pins.consume(line, nonce, ui.current_profile_transfer(), *page_cache);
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
                    } else {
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
                        const auto* cached = page_cache->find(request.key);
                        bool hit = cached != nullptr;
                        if (hit) {
                            page_protocol = *cached;
                            for (std::size_t slot = 0; slot < ProfilePageProtocol::page_slots && hit; ++slot) {
                                if (!page_protocol.has_icon(slot)) continue;
                                const auto* pixels = icon_cache.find(page_protocol.digest(slot),
                                                                     page_protocol.expected_crc(slot));
#if DREAMPAD_PAGE_DIAGNOSTICS
                                if (pixels) ++page_measurement.ram_hits;
                                const auto sd_read_started = esp_timer_get_time();
#endif
                                if (!pixels && sd_scratch &&
                                    sd_cache.read(page_protocol.digest(slot), page_protocol.expected_crc(slot),
                                                  sd_scratch, page_protocol.current_icon_bytes())) {
                                    pixels = sd_scratch;
                                    icon_cache.put(page_protocol.digest(slot), page_protocol.expected_crc(slot), pixels);
#if DREAMPAD_PAGE_DIAGNOSTICS
                                    ++page_measurement.sd_hits;
#endif
                                }
#if DREAMPAD_PAGE_DIAGNOSTICS
                                if (!pixels || pixels == sd_scratch)
                                    page_measurement.sd_read_us += esp_timer_get_time() - sd_read_started;
#endif
                                if (pixels) page_protocol.use_cached_icon(slot, pixels);
                                else hit = false;
                            }
                            hit = hit && page_protocol.set_cached_transfer(request.transfer);
                        }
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
#if DREAMPAD_RENDER_DIAGNOSTICS
                                render_measurement = {};
                                render_measurement.pending = true;
                                render_measurement.commit_started = esp_timer_get_time();
#endif
#if DREAMPAD_TOUCH_DIAGNOSTICS
                                navigation_trace.commit_at(esp_timer_get_time(),
                                                           static_cast<int>(page_protocol.page_index()));
#endif
                                ui.set_profile_page(page_protocol, request.transfer);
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
                                ESP_LOGI(kTag, "PAGE_DIAG cache_hit_us=%" PRId64 " sd_read_us=%" PRId64
                                         " ram_hits=%u sd_hits=%u",
                                         esp_timer_get_time() - page_measurement.started,
                                         page_measurement.sd_read_us, page_measurement.ram_hits, page_measurement.sd_hits);
#endif
                            }
                            const int length = std::snprintf(reply, sizeof(reply),
                                "DREAMPAD/1 PAGE_HIT %.*s %.*s\nDREAMPAD/1 PAGE_OK %.*s %.*s %u\n",
                                static_cast<int>(nonce.size()), nonce.data(),
                                static_cast<int>(request.transfer.size()), request.transfer.data(),
                                static_cast<int>(nonce.size()), nonce.data(),
                                static_cast<int>(request.transfer.size()), request.transfer.data(),
                                static_cast<unsigned int>(page_protocol.page_index()));
                            if (!send_frame(reply, length, sizeof(reply))) ESP_LOGW(kTag, "Cached page reply failed");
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
                        ui.set_tile_state(state.transfer, state.slot, state.value);
                    } else ESP_LOGW(kTag, "Invalid tile state");
                } else if (line.starts_with("DREAMPAD/1 TILE_EVENTS ")) {
                    const std::string expected = "DREAMPAD/1 TILE_EVENTS " + std::string(nonce) + " 1";
                    if (line == expected) ui.set_long_press_enabled(true);
                    else ESP_LOGW(kTag, "Invalid tile event subscription");
                } else if (line.starts_with("DREAMPAD/1 PROFILE_META ")) {
                    profile_menu_protocol::Text meta{};
                    if (profile_menu_protocol::meta(line, nonce, meta)) ui.set_profile_meta(meta);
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
                    if (home_protocol::date(line, nonce, date)) ui.set_date(date);
                    else ESP_LOGW(kTag, "Invalid date synchronization");
                } else if (line.substr(0, 18) == "DREAMPAD/1 VOLUME ") {
                    home_protocol::Volume volume{};
                    if (home_protocol::volume(line, nonce, volume)) {
                        ui.set_volume(volume.transfer, volume.value, volume.enabled, volume.muted);
                    } else ESP_LOGW(kTag, "Invalid volume synchronization");
                } else if (line.starts_with("DREAMPAD/1 VOLUME_MUTE_READY ")) {
                    std::string_view transfer;
                    if (home_protocol::mute_ready(line, nonce, transfer)) ui.set_volume_mute_ready(transfer);
                    else ESP_LOGW(kTag, "Invalid volume mute readiness");
                } else if (line.substr(0, 18) == "DREAMPAD/1 HEALTH ") {
                    health_protocol::Sample sample{};
                    if (health_protocol::sample(line, nonce, sample)) ui.set_health(sample);
                    else ESP_LOGW(kTag, "Invalid computer health synchronization");
                 } else if (line.starts_with("DREAMPAD/1 DEVICE_HEALTH ")) {
                    health_protocol::DeviceOptions options{};
                    if (health_protocol::device_options(line, nonce, options)) {
                        const auto previous = ui.device_health_enabled();
                        if (ui.set_device_health_options(options)) {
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
                    if (health_protocol::disk(line, nonce, disk)) ui.set_health_disk(disk);
                    else ESP_LOGW(kTag, "Invalid disk health synchronization");
                } else if (line.substr(0, 17) == "DREAMPAD/1 THEME ") {
                    constexpr std::string_view prefix = "DREAMPAD/1 THEME ";
                    if (line.substr(prefix.size(), nonce.size()) == nonce &&
                        line.substr(prefix.size() + nonce.size()) == " dark") {
                        ui.set_theme(true);
                    } else if (line.substr(prefix.size(), nonce.size()) == nonce &&
                               line.substr(prefix.size() + nonce.size()) == " light") {
                        ui.set_theme(false);
                    } else {
                        ESP_LOGW(kTag, "Invalid theme synchronization");
                    }
                } else {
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
                    "home-nav-v1 profile-grid-v1 grid-20-v1 page-menu-v1 page-display-v1 icon-background-v1 tile-long-v1 tile-state-v1 display-dim-v1 device-health-v1 footer-nav-v1 footer-state-v1 footer-revision-v1 footer-mode-v1%s%s%s\n",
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
                    (cached_icons || sd_scratch) ? " icon-cache-v1 icon-cache-v2" : "",
                    sd_scratch ? " icon-sd-v1" : "",
                    page_cache && active_transport == ActiveTransport::usb
                        ? " page-cache-v1 page-prefetch-v1 cache-pin-v1" : "");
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
                report_brightness_change(&page_request, ui.display_brightness());
            }
        }
        if (page_protocol.active() && tick_ms() - page_activity >= 10000) {
            page_protocol.abort();
            pending_page_cache = false;
            pending_page_prefetch = false;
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
            ui.set_device_health(cpu, ram, psram, sd);
        }
        if (active_transport != ActiveTransport::none &&
            host_connection.expired(now, usb_serial_jtag_is_connected())) {
            clear_session();
            active_transport = ActiveTransport::none;
            ESP_LOGI(kTag, "Host connection timed out");
        }
        ui.set_clock(host_clock.valid(), host_clock.seconds(tick_ms()));
#if DREAMPAD_INPUT_LATENCY_DIAGNOSTICS || DREAMPAD_TOUCH_DIAGNOSTICS
        const auto handler_started = esp_timer_get_time();
#endif
#if DREAMPAD_TOUCH_DIAGNOSTICS
        touch_handler_start = handler_started;
#endif
        const uint32_t delay_ms = std::clamp(lv_timer_handler(), uint32_t{5},
                                             page_protocol.active() ? uint32_t{5} : uint32_t{20});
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
