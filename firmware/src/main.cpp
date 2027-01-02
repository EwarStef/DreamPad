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
#include "host_connection.hpp"
#include "header_clock.hpp"
#include "home_protocol.hpp"
#include "navigation_timing.hpp"
#include "tile_state_protocol.hpp"
#include "sd_icon_cache.hpp"
#include "page_cache.hpp"
#include "cache_pin_protocol.hpp"
#include "page_frame_marker.hpp"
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

#ifndef DREAMPAD_SNAPSHOT_EXPERIMENT
#define DREAMPAD_SNAPSHOT_EXPERIMENT 0
#endif

#ifndef DREAMPAD_LOCAL_NAV_EXPERIMENT
#define DREAMPAD_LOCAL_NAV_EXPERIMENT 0
#endif

#if DREAMPAD_SNAPSHOT_EXPERIMENT
#include "local_snapshot_wire.hpp"
#include "local_snapshot_worker.hpp"
#include "local_page_navigator.hpp"
#endif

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

#ifndef DREAMPAD_FRAME_DIAGNOSTICS
#define DREAMPAD_FRAME_DIAGNOSTICS 0
#endif

#ifndef DREAMPAD_EXPERIMENTAL_NAV_PAUSE
#define DREAMPAD_EXPERIMENTAL_NAV_PAUSE 0
#endif

#ifndef DREAMPAD_ADAPTIVE_CACHE_EXPERIMENT
#define DREAMPAD_ADAPTIVE_CACHE_EXPERIMENT 0
#endif

#if DREAMPAD_TOUCH_DIAGNOSTICS && !DREAMPAD_RENDER_DIAGNOSTICS
#error Touch diagnostics require render diagnostics
#endif

#if DREAMPAD_FRAME_DIAGNOSTICS && !DREAMPAD_DOUBLE_BUFFER
#error Frame diagnostics require double buffering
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
constexpr std::size_t kProbeReplyBytes = 1024;
static_assert(kProbeReplyBytes <= kUsbTxBufferBytes);
static_assert(DREAMPAD_DRAW_BUFFER_LINES > 0 && DREAMPAD_DRAW_BUFFER_LINES <= kHeight);
constexpr size_t kBufferBytes = kWidth * DREAMPAD_DRAW_BUFFER_LINES * 2;

std::atomic<bool> device_cpu_enabled{false};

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

#if DREAMPAD_TOUCH_DIAGNOSTICS
navigation_timing::Trace navigation_trace;
#endif

#if DREAMPAD_FRAME_DIAGNOSTICS
page_frame_marker::Pending page_frame;

void cancel_page_frame(const char* reason)
{
    if (!page_frame.active) return;
    ESP_LOGW(kTag, "PAGE_FRAME_DIAG status=%s transfer=%s page=%u",
             reason, page_frame.transfer.data(), page_frame.page);
    page_frame.clear();
}

void begin_page_frame(std::string_view transfer, unsigned page)
{
    cancel_page_frame("superseded");
    if (!page_frame.begin(transfer, page, esp_timer_get_time()))
        ESP_LOGE(kTag, "PAGE_FRAME_DIAG status=invalid_transfer page=%u", page);
}

void page_frame_refresh_event(lv_event_t* event)
{
    if (lv_event_get_code(event) == LV_EVENT_INVALIDATE_AREA)
        page_frame.invalidate();
    else if (lv_event_get_code(event) == LV_EVENT_REFR_READY)
        cancel_page_frame("no_flush");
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
#if DREAMPAD_SNAPSHOT_DIAGNOSTICS
uint8_t* snapshot_pixels = nullptr;
#endif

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
        if (t.active && t.commit >= 0 && t.setup >= 0 && t.refresh >= 0 && t.swap >= 0) {
            ESP_LOGI(kTag, "NAV_TIMING kind=%s page=%d press=%" PRId64 " release=%" PRId64
                     " request=%" PRId64 " sent=%" PRId64 " response=%" PRId64
                     " commit=%" PRId64 " setup=%" PRId64 " refresh=%" PRId64
                     " swap=%" PRId64 " vsync1=%" PRId64 " vsync2=%" PRId64
                     " ready=%" PRId64,
                     t.kind, t.committed_page, t.press, t.release, t.request, t.sent, t.response,
                     t.commit, t.setup, t.refresh, t.swap, t.vsync1, t.vsync2, finished);
            t.active = false;
        }
#endif
    }
}
#endif

#if DREAMPAD_LOCAL_NAV_EXPERIMENT
struct LocalNavigationContext {
    local_page_navigator::Navigator* navigator = nullptr;
    std::array<char, 33> source_transfer{};
    std::size_t requested_index = 0;
    uint64_t navigation_epoch = 0;
    uint64_t request_epoch = 0;
    int64_t next_event_send = 0;
    bool requested = false;
    bool local_view = false;
};
#endif

struct PageRequestContext {
    const std::array<char, UsbProbe::token_size>* nonce;
    const bool* has_nonce;
    const footer_revision_mode::Negotiation* footer_mode;
#if DREAMPAD_LOCAL_NAV_EXPERIMENT
    LocalNavigationContext* local;
#endif
};

#if DREAMPAD_LOCAL_NAV_EXPERIMENT
bool local_action_allowed(const PageRequestContext& request)
{
    const auto* local = request.local;
    return !local || local_page_navigator::actions_allowed(
        local->local_view, local->requested, local->navigator && local->navigator->actions_allowed());
}
#else
bool local_action_allowed(const PageRequestContext&) { return true; }
#endif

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

bool send_remote_page_request(const PageRequestContext& request, const char* transfer_id, std::size_t page_index)
{
    if (!*request.has_nonce) {
        return false;
    }
    char frame[128];
    const int length = std::snprintf(frame, sizeof(frame), "DREAMPAD/1 PAGE_REQUEST %.*s %s %u\n",
                                     static_cast<int>(request.nonce->size()), request.nonce->data(), transfer_id,
                                     static_cast<unsigned int>(page_index));
#if DREAMPAD_TOUCH_DIAGNOSTICS
    navigation_trace.begin("page", esp_timer_get_time(), static_cast<int>(page_index));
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

bool request_profile_page(void* context, const char* transfer_id, std::size_t page_index)
{
    const auto& request = *static_cast<PageRequestContext*>(context);
    if (!*request.has_nonce || !local_action_allowed(request)) return false;
#if DREAMPAD_LOCAL_NAV_EXPERIMENT
    if (request.local && request.local->navigator && request.local->navigator->armed()) {
        auto& local = *request.local;
        const auto result = local.navigator->request(page_index);
        if (result == local_page_navigator::Result::ok) {
            std::snprintf(local.source_transfer.data(), local.source_transfer.size(), "%s", transfer_id);
            local.requested_index = page_index;
            local.request_epoch = local.navigation_epoch;
            local.requested = true;
            return true;
        }
        if (!local.navigator->pause()) {
            ESP_LOGE(kTag, "Cannot suspend local navigation");
            return false;
        }
    }
#endif
    return send_remote_page_request(request, transfer_id, page_index);
}

bool request_profile_list(void* context, const char* transfer_id, std::size_t offset)
{
    const auto& request = *static_cast<PageRequestContext*>(context);
    if (!*request.has_nonce || !local_action_allowed(request)) return false;
    char frame[160];
    const int length = std::snprintf(frame, sizeof(frame), "DREAMPAD/1 PROFILE_LIST_REQUEST %.*s %s %u\n",
                                     static_cast<int>(request.nonce->size()), request.nonce->data(), transfer_id,
                                     static_cast<unsigned>(offset));
    return send_frame(frame, length, sizeof(frame));
}

bool request_page_list(void* context, const char* transfer_id, std::size_t offset)
{
    const auto& request = *static_cast<PageRequestContext*>(context);
    if (!*request.has_nonce || !local_action_allowed(request)) return false;
    char frame[160];
    const int length = std::snprintf(frame, sizeof(frame), "DREAMPAD/1 PAGE_LIST_REQUEST %.*s %s %u\n",
                                     static_cast<int>(request.nonce->size()), request.nonce->data(), transfer_id,
                                     static_cast<unsigned>(offset));
    return send_frame(frame, length, sizeof(frame));
}

bool request_home(void* context, const char* transfer_id)
{
    const auto& request = *static_cast<PageRequestContext*>(context);
    if (!*request.has_nonce || !local_action_allowed(request)) return false;
    char frame[128];
    const int length = std::snprintf(frame, sizeof(frame), "DREAMPAD/1 HOME_REQUEST %.*s %s\n",
                                     static_cast<int>(request.nonce->size()), request.nonce->data(), transfer_id);
#if DREAMPAD_TOUCH_DIAGNOSTICS
    navigation_trace.begin("home", esp_timer_get_time());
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
    if (!*request.has_nonce || !local_action_allowed(request)) return false;
    char frame[192];
    const int length = std::snprintf(frame, sizeof(frame), "DREAMPAD/1 PROFILE_SELECT %.*s %s %s %u\n",
                                     static_cast<int>(request.nonce->size()), request.nonce->data(), transfer_id,
                                     revision, static_cast<unsigned>(index));
    return send_frame(frame, length, sizeof(frame));
}

bool select_page(void* context, const char* transfer_id, const char* revision, std::size_t index)
{
    const auto& request = *static_cast<PageRequestContext*>(context);
    if (!*request.has_nonce || !local_action_allowed(request)) return false;
    char frame[192];
    const int length = std::snprintf(frame, sizeof(frame), "DREAMPAD/1 PAGE_SELECT %.*s %s %s %u\n",
                                     static_cast<int>(request.nonce->size()), request.nonce->data(), transfer_id,
                                     revision, static_cast<unsigned>(index));
    return send_frame(frame, length, sizeof(frame));
}

bool report_button_press(void* context, const char* transfer_id, std::size_t slot)
{
    const auto& request = *static_cast<PageRequestContext*>(context);
    if (!*request.has_nonce || !local_action_allowed(request)) {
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
    if (!*request.has_nonce || !local_action_allowed(request) ||
        slot >= footer_navigation_protocol::button_count) return false;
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
    if (!*request.has_nonce || !local_action_allowed(request)) return false;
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
    if (!*request.has_nonce || !local_action_allowed(request) || value > 100) return false;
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
    if (!*request.has_nonce || !local_action_allowed(request)) return false;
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
#if DREAMPAD_RENDER_DIAGNOSTICS
    const auto flush_started = esp_timer_get_time();
#endif
#if DREAMPAD_DOUBLE_BUFFER
    if (lv_display_flush_is_last(display)) {
#if DREAMPAD_TOUCH_DIAGNOSTICS
        if (navigation_trace.active && navigation_trace.refresh >= 0)
            navigation_trace.swap = esp_timer_get_time();
#endif
        if (!lcd->switchFrameBufferTo(pixels)) {
            fail("LCD frame buffer switch failed");
        }
        // Two completions cover an ISR racing the switch and DMA prefetch.
        xSemaphoreTake(refresh_semaphore, 0);
        for (int i = 0; i < 2; ++i) {
            if (xSemaphoreTake(refresh_semaphore, pdMS_TO_TICKS(1000)) != pdTRUE) {
                fail("LCD frame buffer refresh timed out");
            }
#if DREAMPAD_FRAME_DIAGNOSTICS
            // Task-side observation after the second DMA callback, not optical visibility.
            if (i == 1 && page_frame.active) {
                const auto observed_us = esp_timer_get_time();
                ESP_LOGI(kTag, "PAGE_FRAME_DMA_COMPLETE transfer=%s page=%u commit_us=%" PRId64
                         " observed_us=%" PRId64 " commit_to_observed_us=%" PRId64,
                         page_frame.transfer.data(), page_frame.page, page_frame.commit_us,
                         observed_us, observed_us - page_frame.commit_us);
                page_frame.clear();
            }
#endif
#if DREAMPAD_SNAPSHOT_DIAGNOSTICS
            if (render_measurement.pending && snapshot_pixels) {
                const auto snapshot_start = esp_timer_get_time();
                std::memcpy(snapshot_pixels, pixels, kWidth * kHeight * 2);
                const auto snapshot_done = esp_timer_get_time();
                const bool identical = std::memcmp(snapshot_pixels, pixels, kWidth * kHeight * 2) == 0;
                ESP_LOGI(kTag, "SNAPSHOT_DIAG copy_us=%" PRId64 " identical=%d free_psram=%u largest_psram=%u",
                         snapshot_done - snapshot_start, identical,
                         static_cast<unsigned>(heap_caps_get_free_size(MALLOC_CAP_SPIRAM | MALLOC_CAP_8BIT)),
                         static_cast<unsigned>(heap_caps_get_largest_free_block(MALLOC_CAP_SPIRAM | MALLOC_CAP_8BIT)));
            }
#endif
#if DREAMPAD_TOUCH_DIAGNOSTICS
            if (navigation_trace.active && navigation_trace.swap >= 0) {
                if (i == 0) navigation_trace.vsync1 = esp_timer_get_time();
                else navigation_trace.vsync2 = esp_timer_get_time();
            }
#endif
        }
    }
#else
#if DREAMPAD_TOUCH_DIAGNOSTICS
    if (navigation_trace.active && navigation_trace.refresh >= 0)
        navigation_trace.swap = esp_timer_get_time();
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
    lv_display_flush_ready(display);
}

void read_touch(lv_indev_t* input, lv_indev_data_t* data)
{
    esp_panel::drivers::TouchPoint point;
    auto* touch = static_cast<esp_panel::drivers::Touch*>(lv_indev_get_user_data(input));
    const int count = touch->readPoints(&point, 1, 0);
    static bool failed = false;
    if (count < 0) {
#if DREAMPAD_TOUCH_DIAGNOSTICS
        navigation_trace = {};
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
    navigation_trace.touch(count > 0, esp_timer_get_time());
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
#if DREAMPAD_FRAME_DIAGNOSTICS
    lv_display_add_event_cb(display, page_frame_refresh_event, LV_EVENT_ALL, nullptr);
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

    auto* staging_icons = static_cast<uint8_t*>(
        heap_caps_malloc(ProfilePageProtocol::icon_buffer_bytes, MALLOC_CAP_SPIRAM | MALLOC_CAP_8BIT));
    auto* displayed_icons = static_cast<uint8_t*>(
        heap_caps_malloc(ProfilePageProtocol::icon_buffer_bytes, MALLOC_CAP_SPIRAM | MALLOC_CAP_8BIT));
    if (!staging_icons || !displayed_icons) {
        fail("Profile icon buffer allocation failed");
    }
    constexpr std::size_t cache_reserve = DREAMPAD_SNAPSHOT_EXPERIMENT ? 3 * 1024 * 1024 : 1024 * 1024;
    const auto cache_caps = MALLOC_CAP_SPIRAM | MALLOC_CAP_8BIT;
#if DREAMPAD_SNAPSHOT_DIAGNOSTICS
    snapshot_pixels = static_cast<uint8_t*>(heap_caps_malloc(kWidth * kHeight * 2, cache_caps));
    if (!snapshot_pixels) fail("Snapshot allocation failed");
#endif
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

#if DREAMPAD_SNAPSHOT_EXPERIMENT
    static LocalSnapshotWorker snapshot_worker;
    if (!snapshot_worker.start()) ESP_LOGE(kTag, "Cannot start snapshot worker");
#endif
#if DREAMPAD_LOCAL_NAV_EXPERIMENT
    auto* local_icons = static_cast<uint8_t*>(
        heap_caps_malloc(ProfilePageProtocol::icon_buffer_bytes, cache_caps));
    void* navigator_memory = heap_caps_malloc(sizeof(local_page_navigator::Navigator), cache_caps);
    static ProfilePageProtocol local_page(local_icons, local_icons ? ProfilePageProtocol::icon_buffer_bytes : 0);
    LocalNavigationContext local_navigation{};
    if (local_icons && navigator_memory) {
        local_navigation.navigator = new (navigator_memory) local_page_navigator::Navigator(
            snapshot_worker, local_page, page_cache, &icon_cache);
    } else {
        ESP_LOGE(kTag, "Local navigation unavailable: cannot allocate PSRAM");
        heap_caps_free(local_icons);
        heap_caps_free(navigator_memory);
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
    std::array<char, DREAMPAD_LOCAL_NAV_EXPERIMENT ? 1024 : 512> input_line{};
    std::size_t input_line_size = 0;
    bool input_line_overflow = false;
    std::array<char, UsbProbe::token_size> active_nonce{};
    std::array<char, 64> pending_page_key{};
    std::array<char, 32> pending_page_transfer{};
    bool pending_page_cache = false;
    bool pending_page_prefetch = false;
    unsigned page_presentations = 0;
    bool has_active_nonce = false;
    footer_revision_mode::Negotiation footer_mode;

    usb_serial_jtag_driver_config_t usb_config{kUsbTxBufferBytes, 4096};
    ESP_ERROR_CHECK(usb_serial_jtag_driver_install(&usb_config));
    PageRequestContext page_request{&active_nonce, &has_active_nonce, &footer_mode
#if DREAMPAD_LOCAL_NAV_EXPERIMENT
        , &local_navigation
#endif
    };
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
#if DREAMPAD_ADAPTIVE_CACHE_EXPERIMENT
    static cache_pin_protocol::Protocol cache_pins;
#endif
    const auto clear_session = [&] {
#if DREAMPAD_FRAME_DIAGNOSTICS
        cancel_page_frame("session_ended");
#endif
        has_active_nonce = false;
#if DREAMPAD_LOCAL_NAV_EXPERIMENT
        if (local_navigation.navigator && !local_navigation.navigator->disconnect())
            ESP_LOGE(kTag, "Cannot release local navigation after disconnect");
        ++local_navigation.navigation_epoch;
        local_navigation.local_view = false;
        local_navigation.next_event_send = 0;
#endif
        footer_mode.reset();
#if DREAMPAD_EXPERIMENTAL_NAV_PAUSE
        resume_navigation_refresh();
#endif
#if DREAMPAD_TOUCH_DIAGNOSTICS
        navigation_trace = {};
#endif
        pending_page_cache = false;
        pending_page_prefetch = false;
#if DREAMPAD_ADAPTIVE_CACHE_EXPERIMENT
        if (page_cache && !cache_pins.reset_session(*page_cache)) {
            ESP_LOGW(kTag, "Cannot clear cache pins after disconnect");
        }
#endif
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
#if DREAMPAD_LOCAL_NAV_EXPERIMENT
        if (result.type == ProfilePageProtocol::Type::begin && !pending_page_prefetch &&
            local_navigation.navigator) {
            ++local_navigation.navigation_epoch;
            if (!local_navigation.navigator->pause()) ESP_LOGE(kTag, "Cannot suspend local navigation");
        }
#endif
#if DREAMPAD_TOUCH_DIAGNOSTICS
        if (result.type == ProfilePageProtocol::Type::begin)
            navigation_trace.response_at(esp_timer_get_time());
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
#if DREAMPAD_LOCAL_NAV_EXPERIMENT
                local_page_navigator::remote_page_committed(local_navigation.local_view, true);
#endif
#if DREAMPAD_ADAPTIVE_CACHE_EXPERIMENT
                if (!cache_stored) {
                    char reply[128];
                    const int length = std::snprintf(reply, sizeof(reply),
                        "DREAMPAD/1 PAGE_ERROR %.*s %.*s cache-unavailable\n",
                        static_cast<int>(nonce.size()), nonce.data(),
                        static_cast<int>(result.transfer_id.size()), result.transfer_id.data());
                    if (!send_frame(reply, length, sizeof(reply))) ESP_LOGW(kTag, "Prefetch error reply failed");
                    return;
                }
#endif
                ESP_LOGI(kTag, "PREFETCH_DIAG status=stored presentations=%u", page_presentations);
                char acknowledgement[128];
                const int length = std::snprintf(acknowledgement, sizeof(acknowledgement),
                    "DREAMPAD/1 PAGE_OK %.*s %.*s %u\n",
                    static_cast<int>(nonce.size()), nonce.data(),
                    static_cast<int>(result.transfer_id.size()), result.transfer_id.data(),
                    static_cast<unsigned int>(result.page_index));
                if (!send_frame(acknowledgement, length, sizeof(acknowledgement))) {
                    ESP_LOGW(kTag, "Prefetch acknowledgement could not be sent");
                }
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
#if DREAMPAD_FRAME_DIAGNOSTICS
            begin_page_frame(result.transfer_id, static_cast<unsigned>(page_protocol.page_index()));
#endif
#if DREAMPAD_LOCAL_NAV_EXPERIMENT
            local_page_navigator::remote_page_committed(local_navigation.local_view, false);
#endif
            ui.set_profile_page(page_protocol, result.transfer_id);
#if DREAMPAD_FRAME_DIAGNOSTICS
            if (page_frame.active && !page_frame.setup_complete()) cancel_page_frame("no_invalidation");
#endif
            ++page_presentations;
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
#if DREAMPAD_SNAPSHOT_EXPERIMENT
        LocalSnapshotWorker::Response snapshot_response{};
        while (snapshot_worker.receive(snapshot_response)) {
            if (has_active_nonce && std::string_view(snapshot_response.nonce.data(), 32) ==
                    std::string_view(active_nonce.data(), active_nonce.size()) &&
                !send_frame(snapshot_response.frame.data(), static_cast<int>(snapshot_response.length),
                            snapshot_response.frame.size())) {
                ESP_LOGW(kTag, "Snapshot acknowledgement could not be sent");
            }
        }
#endif
#if DREAMPAD_LOCAL_NAV_EXPERIMENT
        if (local_navigation.navigator) {
            auto& navigation = *local_navigation.navigator;
            if (navigation.prefetching()) {
                const auto result = navigation.poll_prefetch();
                if (result != local_page_navigator::Result::waiting && page_cache) {
                    ESP_LOGI(kTag, "LOCAL_CACHE_DIAG pages=%u complete=%u icons=%u capacity=%u",
                             static_cast<unsigned>(page_cache->local_count()),
                             static_cast<unsigned>(navigation.complete_cached_pages()),
                             static_cast<unsigned>(icon_cache.used()),
                             static_cast<unsigned>(icon_cache.capacity()));
                }
                if (result == local_page_navigator::Result::io_error ||
                    result == local_page_navigator::Result::incomplete)
                    ESP_LOGW(kTag, "Local prefetch could not cache a complete page");
            } else if (navigation.armed() && !local_navigation.requested &&
                       !page_protocol.active() && !pending_page_cache) {
                const auto result = navigation.advance_prefetch();
                if (result == local_page_navigator::Result::io_error)
                    ESP_LOGW(kTag, "Local prefetch worker failed");
            }
        }
        if (local_navigation.navigator && local_navigation.requested) {
            auto& navigation = *local_navigation.navigator;
            const auto result = navigation.poll();
            if (result != local_page_navigator::Result::waiting) {
                local_navigation.requested = false;
                const bool current = has_active_nonce && active_transport == ActiveTransport::usb &&
                    local_navigation.request_epoch == local_navigation.navigation_epoch &&
                    ui.current_profile_transfer() == std::string_view(local_navigation.source_transfer.data()) &&
                    !page_protocol.active() && !pending_page_cache;
                if (result == local_page_navigator::Result::ready && current) {
                    ui.set_profile_page(navigation.page(), navigation.transfer());
                    if (navigation.commit() == local_page_navigator::Result::ok) {
                        local_navigation.local_view = true;
                        local_navigation.next_event_send = 0;
                        ++page_presentations;
                    } else {
                        ESP_LOGE(kTag, "Cannot commit local page; closing host session");
                        clear_session();
                        active_transport = ActiveTransport::none;
                    }
                } else {
                    if (result == local_page_navigator::Result::ready && !navigation.discard())
                        ESP_LOGE(kTag, "Cannot discard stale local page");
                    if (current) {
                        ESP_LOGW(kTag, "Local page unavailable; requesting page from DreamApp");
                        if (!navigation.pause() ||
                            !send_remote_page_request(page_request, local_navigation.source_transfer.data(),
                                                      local_navigation.requested_index))
                            ESP_LOGE(kTag, "Cannot request fallback page");
                    }
                }
            }
        }
        if (local_navigation.navigator && has_active_nonce && active_transport == ActiveTransport::usb &&
            local_navigation.navigator->pending() && esp_timer_get_time() >= local_navigation.next_event_send) {
            std::array<char, 256> frame{};
            std::size_t length = 0;
            const std::string_view nonce(active_nonce.data(), active_nonce.size());
            if (local_activation_wire::event_frame(*local_navigation.navigator->pending(), nonce, frame, length) &&
                send_frame(frame.data(), static_cast<int>(length), frame.size())) {
                local_navigation.next_event_send = esp_timer_get_time() + 250000;
            } else {
                ESP_LOGW(kTag, "Cannot send local activation event");
                local_navigation.next_event_send = esp_timer_get_time() + 1000000;
            }
        }
#endif
        char input[1024];
        int received = usb_serial_jtag_read_bytes(input, sizeof(input), page_protocol.active() ? 1 : 0);
#if DREAMPAD_LOCAL_NAV_EXPERIMENT
        if (active_transport != ActiveTransport::none &&
            host_connection.expired(tick_ms(), usb_serial_jtag_is_connected())) {
            clear_session();
            active_transport = ActiveTransport::none;
            ESP_LOGI(kTag, "Host connection timed out before receiving new data");
        }
#endif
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
            if (input_line_overflow) {
                ESP_LOGW(kTag, "Oversized USB protocol line discarded");
            } else if (!token.empty()) {
                std::copy(token.begin(), token.end(), active_nonce.begin());
                has_active_nonce = true;
                footer_mode.reset();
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
                    } else {
                        ESP_LOGW(kTag, "Invalid footer mode request");
                    }
#if DREAMPAD_SNAPSHOT_EXPERIMENT
                } else if (line.starts_with("DREAMPAD/1 SNAP_KEEPALIVE ")) {
                    if (line.substr(sizeof("DREAMPAD/1 SNAP_KEEPALIVE ") - 1) != nonce)
                        ESP_LOGW(kTag, "Invalid snapshot keepalive");
                } else if (line.starts_with("DREAMPAD/1 SNAP_") && active_transport == ActiveTransport::usb) {
                    if (!snapshot_worker.submit(nonce, line)) {
                        const auto nonce_start = line.find(' ', sizeof("DREAMPAD/1 ") - 1);
                        const auto transaction_start = nonce_start == std::string_view::npos
                            ? nonce_start : line.find(' ', nonce_start + 1);
                        const auto transaction_end = transaction_start == std::string_view::npos
                            ? transaction_start : line.find(' ', transaction_start + 1);
                        const auto supplied_nonce = nonce_start == std::string_view::npos ||
                                transaction_start == std::string_view::npos
                            ? std::string_view{} : line.substr(nonce_start + 1, transaction_start - nonce_start - 1);
                        const auto transaction = transaction_start == std::string_view::npos ? std::string_view{}
                            : line.substr(transaction_start + 1, transaction_end == std::string_view::npos
                                ? std::string_view::npos : transaction_end - transaction_start - 1);
                        if (supplied_nonce == nonce && local_snapshot_wire::hex_token(transaction, 32)) {
                            char reply[160];
                            const int length = std::snprintf(reply, sizeof(reply),
                                "DREAMPAD/1 SNAP_RESULT %.*s %.*s BUSY 0 0\n",
                                static_cast<int>(nonce.size()), nonce.data(),
                                static_cast<int>(transaction.size()), transaction.data());
                            if (!send_frame(reply, length, sizeof(reply))) ESP_LOGW(kTag, "Snapshot busy reply failed");
                        } else {
                            ESP_LOGW(kTag, "Invalid or busy snapshot request");
                        }
                    }
#endif
#if DREAMPAD_LOCAL_NAV_EXPERIMENT
                } else if (line.starts_with("DREAMPAD/1 LOCAL_ARM ")) {
                    local_activation_wire::ArmRequest arm{};
                    if (!local_activation_wire::arm_request(line, nonce, arm)) {
                        ESP_LOGW(kTag, "Invalid local navigation authorization");
                    } else {
                        auto* navigation = local_navigation.navigator;
                        const std::string_view session(arm.session.data(), arm.session.size());
                        const std::string_view revision(arm.revision.data(), arm.revision.size());
                        const std::string_view displayed(arm.displayed_transfer.data(), arm.displayed_transfer.size());
                        bool accepted = false;
                        if (navigation && snapshot_worker.available() && !local_navigation.requested &&
                            !page_protocol.active() && !pending_page_cache &&
                            ui.current_profile_transfer() == displayed &&
                            (!local_navigation.local_view || navigation->actions_allowed())) {
                            const auto connected = navigation->connect(session);
                            accepted = connected == local_page_navigator::Result::ok &&
                                navigation->authorize(revision, arm.generation, arm.profile_ordinal,
                                                      arm.profile.view(), arm.page_count) ==
                                    local_page_navigator::Result::ok;
                            if (accepted) local_navigation.local_view = false;
                        }
                        char reply[128];
                        const int length = std::snprintf(reply, sizeof(reply), "DREAMPAD/1 LOCAL_ARM_%s %.*s %.*s\n",
                            accepted ? "OK" : "ERROR", static_cast<int>(nonce.size()), nonce.data(),
                            static_cast<int>(session.size()), session.data());
                        if (!send_frame(reply, length, sizeof(reply))) {
                            if (accepted && !navigation->pause()) ESP_LOGE(kTag, "Cannot suspend local navigation");
                            ESP_LOGW(kTag, "Local navigation authorization reply failed");
                        }
                    }
                } else if (line.starts_with("DREAMPAD/1 LOCAL_PLAN ")) {
                    local_activation_wire::PrefetchPlan plan{};
                    if (!local_activation_wire::prefetch_plan(line, nonce, plan)) {
                        ESP_LOGW(kTag, "Invalid local prefetch plan");
                    } else {
                        auto* navigation = local_navigation.navigator;
                        const std::string_view session(plan.session.data(), plan.session.size());
                        const std::string_view revision(plan.revision.data(), plan.revision.size());
                        const std::string_view displayed(plan.displayed_transfer.data(), plan.displayed_transfer.size());
                        const std::string_view plan_id(plan.plan_id.data(), plan.plan_id.size());
                        auto result = local_page_navigator::Result::stale;
                        if (navigation && snapshot_worker.available() && !local_navigation.requested &&
                            !page_protocol.active() && !pending_page_cache &&
                            ui.current_profile_transfer() == displayed &&
                            (!local_navigation.local_view || navigation->actions_allowed())) {
                            result = navigation->set_prefetch_plan(session, revision, plan.generation,
                                                                   plan.targets, plan.count);
                        }
                        const char* status = result == local_page_navigator::Result::ok ? "OK" :
                            result == local_page_navigator::Result::busy ? "BUSY" : "ERROR";
                        char reply[160];
                        const int length = std::snprintf(reply, sizeof(reply),
                            "DREAMPAD/1 LOCAL_PLAN_%s %.*s %.*s %.*s\n", status,
                            static_cast<int>(nonce.size()), nonce.data(),
                            static_cast<int>(session.size()), session.data(),
                            static_cast<int>(plan_id.size()), plan_id.data());
                        if (!send_frame(reply, length, sizeof(reply)))
                            ESP_LOGW(kTag, "Local prefetch plan reply failed");
                    }
                } else if (line.starts_with("DREAMPAD/1 LOCAL_DISARM ")) {
                    std::string_view session;
                    if (!local_activation_wire::disarm_request(line, nonce, session)) {
                        ESP_LOGW(kTag, "Invalid local navigation disarm request");
                    } else {
                        auto* navigation = local_navigation.navigator;
                        const auto result = navigation ? navigation->pause_session(session) :
                            local_page_navigator::Result::stale;
                        if (result != local_page_navigator::Result::stale)
                            ++local_navigation.navigation_epoch;
                        const char* status = result == local_page_navigator::Result::ok ? "OK" :
                            result == local_page_navigator::Result::busy ? "BUSY" : "ERROR";
                        char reply[128];
                        const int length = std::snprintf(reply, sizeof(reply), "DREAMPAD/1 LOCAL_DISARM_%s %.*s %.*s\n",
                            status, static_cast<int>(nonce.size()), nonce.data(),
                            static_cast<int>(session.size()), session.data());
                        if (!send_frame(reply, length, sizeof(reply)))
                            ESP_LOGW(kTag, "Local navigation disarm reply failed");
                    }
                } else if (line.starts_with("DREAMPAD/1 LOCAL_ACK ")) {
                    if (!local_navigation.navigator || local_navigation.navigator->acknowledge_frame(line, nonce) !=
                            local_page_activation::Result::ok) {
                        ESP_LOGW(kTag, "Invalid or stale local activation acknowledgement");
                    } else {
                        local_navigation.next_event_send = 0;
                    }
#endif
#if DREAMPAD_ADAPTIVE_CACHE_EXPERIMENT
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
                            if (!send_frame(reply, length, sizeof(reply))) {
                                ESP_LOGW(kTag, "Cache pin acknowledgement could not be sent");
                            }
                        } else if (result.type == cache_pin_protocol::Type::invalid) {
                            char reply[96];
                            const int length = std::snprintf(reply, sizeof(reply),
                                "DREAMPAD/1 CACHE_PIN_ERROR %.*s invalid-transaction\n",
                                static_cast<int>(nonce.size()), nonce.data());
                            if (!send_frame(reply, length, sizeof(reply))) {
                                ESP_LOGW(kTag, "Cache pin error could not be sent");
                            }
                        }
                    }
#endif
                } else if (line.starts_with("DREAMPAD/1 PAGE_ABORT ") &&
                    active_transport == ActiveTransport::usb) {
                    char expected[128];
                    const int expected_length = std::snprintf(expected, sizeof(expected),
                        "DREAMPAD/1 PAGE_ABORT %.*s %.*s",
                        static_cast<int>(nonce.size()), nonce.data(),
                        static_cast<int>(pending_page_transfer.size()), pending_page_transfer.data());
                    if (pending_page_prefetch && expected_length > 0 &&
                        static_cast<std::size_t>(expected_length) < sizeof(expected) &&
                        line == std::string_view(expected, static_cast<std::size_t>(expected_length))) {
                        page_protocol.abort();
                        pending_page_cache = false;
                        pending_page_prefetch = false;
                        ESP_LOGI(kTag, "PREFETCH_DIAG status=aborted presentations=%u", page_presentations);
                        char reply[128];
                        const int length = std::snprintf(reply, sizeof(reply), "DREAMPAD/1 PAGE_ABORTED %.*s %.*s\n",
                            static_cast<int>(nonce.size()), nonce.data(),
                            static_cast<int>(pending_page_transfer.size()), pending_page_transfer.data());
                        if (!send_frame(reply, length, sizeof(reply))) ESP_LOGW(kTag, "Prefetch abort reply failed");
                    } else {
                        ESP_LOGW(kTag, "Invalid prefetch abort");
                    }
                } else if ((line.starts_with("DREAMPAD/1 PAGE_LOAD ") || line.starts_with("DREAMPAD/1 PAGE_PREFETCH ")) &&
                    active_transport == ActiveTransport::usb && page_cache) {
                    PageCache::Request request{};
                    const bool prefetch = line.starts_with("DREAMPAD/1 PAGE_PREFETCH ");
                    if (!PageCache::parse_request(line, nonce, request, prefetch)) {
                        ESP_LOGW(kTag, "Invalid page cache request");
                    } else {
#if DREAMPAD_LOCAL_NAV_EXPERIMENT
                        if (!prefetch && local_navigation.navigator) {
                            ++local_navigation.navigation_epoch;
                            if (!local_navigation.navigator->pause())
                                ESP_LOGE(kTag, "Cannot suspend local navigation");
                        }
#endif
#if DREAMPAD_TOUCH_DIAGNOSTICS
                        navigation_trace.response_at(esp_timer_get_time());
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
#if DREAMPAD_LOCAL_NAV_EXPERIMENT
                            local_page_navigator::remote_page_committed(local_navigation.local_view, false);
#endif
#if DREAMPAD_RENDER_DIAGNOSTICS
                            render_measurement = {};
                            render_measurement.pending = true;
                            render_measurement.commit_started = esp_timer_get_time();
#endif
#if DREAMPAD_TOUCH_DIAGNOSTICS
                            navigation_trace.commit_at(esp_timer_get_time(),
                                                       static_cast<int>(page_protocol.page_index()));
#endif
#if DREAMPAD_FRAME_DIAGNOSTICS
                            begin_page_frame(request.transfer, static_cast<unsigned>(page_protocol.page_index()));
#endif
                            ui.set_profile_page(page_protocol, request.transfer);
#if DREAMPAD_FRAME_DIAGNOSTICS
                            if (page_frame.active && !page_frame.setup_complete()) cancel_page_frame("no_invalidation");
#endif
                            ++page_presentations;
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
                            } else {
                                ESP_LOGI(kTag, "PREFETCH_DIAG status=hit presentations=%u", page_presentations);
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
                    "icon-bulk-v1 icon-fit-v1 clock-v1 theme-v1 home-v1 health-v1 profile-menu-v1 "
                    "home-nav-v1 profile-grid-v1 grid-20-v1 page-menu-v1 page-display-v1 header-clock-size-v1 icon-background-v1 tile-long-v1 tile-state-v1 display-dim-v1 device-health-v1 footer-nav-v1 footer-state-v1 footer-revision-v1 footer-mode-v1%s%s%s%s%s%s%s\n",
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
                    page_cache && active_transport == ActiveTransport::usb ? " page-cache-v1 page-prefetch-v1" : "",
#if DREAMPAD_ADAPTIVE_CACHE_EXPERIMENT
                    page_cache && active_transport == ActiveTransport::usb ? " cache-pin-v1" : "",
#else
                    "",
#endif
#if DREAMPAD_SNAPSHOT_EXPERIMENT
                    snapshot_worker.available() && active_transport == ActiveTransport::usb ? " snapshot-sync-v2" : "",
#else
                    "",
#endif
#if DREAMPAD_LOCAL_NAV_EXPERIMENT
                    local_navigation.navigator && snapshot_worker.available() && active_transport == ActiveTransport::usb
                        ? " local-page-v2" : "",
                    local_navigation.navigator && page_cache && snapshot_worker.available() &&
                            active_transport == ActiveTransport::usb ? " local-prefetch-v1" : ""
#else
                    "", ""
#endif
                    );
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
        const uint32_t delay_ms = std::clamp(lv_timer_handler(), uint32_t{5},
                                             page_protocol.active() ? uint32_t{5} : uint32_t{20});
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
            vTaskDelay(std::max<TickType_t>(1, pdMS_TO_TICKS(delay_ms)));
        }
    }
}
