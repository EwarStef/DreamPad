#pragma once

#include "lvgl.h"
#include "navigation.hpp"
#include "profile_page_protocol.hpp"
#include "profile_touch.hpp"
#include "health_protocol.hpp"
#include "profile_menu_protocol.hpp"
#include "page_display.hpp"
#include "footer_navigation_protocol.hpp"
#include "footer_press_guard.hpp"

#include <array>

class DemoUI {
public:
    using PageRequest = bool (*)(void*, const char*, std::size_t, const char*);
    using ButtonPress = bool (*)(void*, const char*, std::size_t);
    using VolumeChange = bool (*)(void*, const char*, unsigned int);
    using VolumeMute = bool (*)(void*, const char*, bool);
    using ProfileListRequest = bool (*)(void*, const char*, std::size_t);
    using ProfileSelect = bool (*)(void*, const char*, const char*, std::size_t);
    using HomeRequest = bool (*)(void*, const char*);
    using FooterRequest = bool (*)(void*, const char*, const char*, std::size_t);
    using BrightnessChange = void (*)(void*, unsigned);
    using NavigationClick = void (*)(void*, const char*);
    explicit DemoUI(uint8_t* icons) : icons_(icons) {}
    void create(lv_obj_t* screen);
    void set_profile_page(const ProfilePageProtocol& page, std::string_view transfer_id,
                          bool speculative = false, bool bitmap_backed = false);
    void confirm_staged_profile_page(std::string_view transfer_id);
    void set_local_navigation_pending(bool pending);
    void set_disconnected();
    void set_boot_message(const char* message);
    void set_bitmap_capture(bool active);
    void show_bitmap(const uint8_t* pixels);
    void hide_bitmap();
    std::string_view current_profile_transfer() const
    {
        return profile_active_ ? std::string_view(profile_transfer_id_.data()) : std::string_view{};
    }
    bool set_clock(bool valid, uint32_t seconds);
    bool staged_home_page() const { return staged_profile_page_ && home_; }
#if DREAMPAD_IDLE_REDRAW
    bool home_clock_area(lv_area_t& area, int& minute) const {
        if (!profile_active_ || !home_ || staged_profile_page_ || !home_clock_ ||
            lv_obj_has_flag(home_card_, LV_OBJ_FLAG_HIDDEN)) return false;
        lv_obj_get_coords(home_clock_, &area);
        minute = clock_valid_ ? static_cast<int>(clock_seconds_ / 60) : -1;
        return true;
    }
#endif
    bool theme_dark() const { return dark_; }
    page_display::Mode page_display_mode() const { return page_display_; }
    unsigned header_clock_size() const { return header_clock_size_; }
    void set_theme(bool dark);
    void set_page_display(page_display::Mode mode);
    void set_header_clock_size(unsigned percent);
    void set_date(const char* date);
    void set_volume(int value, bool enabled, bool muted);
    void set_volume(std::string_view transfer, int value, bool enabled, bool muted);
    void set_volume_mute_ready(std::string_view transfer);
    void set_health(const health_protocol::Sample& sample);
    void set_health_disk(const health_protocol::Disk& disk);
    bool set_device_health_options(const health_protocol::DeviceOptions& options);
    unsigned device_health_enabled() const { return device_health_enabled_; }
    void set_device_health(const char* cpu, const char* ram, const char* psram, const char* sd);
    void set_profile_meta(const profile_menu_protocol::Text& meta);
    void set_profile_list(const profile_menu_protocol::List& list, bool pages = false);
    void set_profile_item(const profile_menu_protocol::Item& item, bool pages = false);
    void set_profile_handlers(ProfileListRequest list, ProfileSelect select, void* context);
    void set_page_menu_handlers(ProfileListRequest list, ProfileSelect select, HomeRequest close);
    void set_home_handler(HomeRequest handler, void* context);
    void set_footer_navigation_handler(FooterRequest handler, void* context);
    void set_footer_navigation(const std::array<footer_navigation_protocol::Button,
                               footer_navigation_protocol::button_count>& buttons, std::string_view revision);
    void set_page_request_handler(PageRequest handler, void* context);
    void set_button_press_handler(ButtonPress handler, void* context);
    void set_button_long_press_handler(ButtonPress handler);
    void set_long_press_enabled(bool enabled);
    void set_tile_state(std::string_view transfer, std::size_t slot, std::string_view state);
    void set_volume_handler(VolumeChange handler, void* context);
    void set_volume_mute_handler(VolumeMute handler);
    void set_display_brightness(unsigned percent);
    unsigned display_brightness() const { return display_brightness_; }
    void set_brightness_handler(BrightnessChange handler, void* context);
    void set_navigation_click_handler(NavigationClick handler, void* context);

private:
    static void next_event(lv_event_t* event);
    static void previous_event(lv_event_t* event);
    static void gesture_event(lv_event_t* event);
    static void tile_event(lv_event_t* event);
    static void volume_event(lv_event_t* event);
    static void profile_menu_event(lv_event_t* event);
    static void page_menu_event(lv_event_t* event);
    static void profile_item_event(lv_event_t* event);
    static void profile_menu_previous(lv_event_t* event);
    static void profile_menu_next(lv_event_t* event);
    static void profile_menu_close(lv_event_t* event);
    static void home_event(lv_event_t* event);
    static void footer_event(lv_event_t* event);
    static void brightness_event(lv_event_t* event);
    void request_profile_list(std::size_t offset);
    void render(uint32_t dirty_tiles = UINT32_MAX);
    void update_home_clock();
    void next();
    void previous();
    void trace_navigation_click(const char* kind);

    Navigation<3> navigation_;
    ProfileTouch profile_touch_;
    lv_obj_t* title_ = nullptr;
    lv_obj_t* screen_ = nullptr;
    lv_obj_t* brightness_overlay_ = nullptr;
    std::array<lv_obj_t*, 2> brightness_buttons_{};
    lv_obj_t* brightness_label_ = nullptr;
    unsigned display_brightness_ = 100;
    unsigned applied_brightness_ = 100;
    BrightnessChange brightness_change_ = nullptr;
    void* brightness_context_ = nullptr;
    NavigationClick navigation_click_ = nullptr;
    void* navigation_click_context_ = nullptr;
    lv_obj_t* page_label_ = nullptr;
    lv_obj_t* page_number_label_ = nullptr;
    lv_obj_t* page_button_ = nullptr;
    page_display::Mode page_display_ = page_display::Mode::both;
    lv_obj_t* profile_button_ = nullptr;
    lv_obj_t* profile_name_ = nullptr;
#if DREAMPAD_EXPERIMENTAL_UI_TEXT_DEDUP
    std::array<char, 65> profile_name_text_{};
#endif
    lv_obj_t* profile_home_icon_ = nullptr;
    lv_obj_t* profile_menu_ = nullptr;
    lv_obj_t* profile_menu_status_ = nullptr;
    lv_obj_t* profile_menu_prev_ = nullptr;
    lv_obj_t* profile_menu_next_ = nullptr;
    lv_obj_t* profile_menu_close_ = nullptr;
    std::array<lv_obj_t*, profile_menu_protocol::page_size> profile_menu_items_{};
    std::array<lv_obj_t*, profile_menu_protocol::page_size> profile_menu_labels_{};
    std::array<char, 33> profile_menu_revision_{};
    std::size_t profile_menu_offset_ = 0, profile_menu_count_ = 0, profile_menu_total_ = 0;
    std::size_t profile_menu_stride_ = profile_menu_protocol::page_size;
    uint32_t profile_menu_received_ = 0;
    bool profile_manual_ = false;
    bool menu_pages_ = false;
    ProfileListRequest profile_list_request_ = nullptr;
    ProfileSelect profile_select_ = nullptr;
    ProfileListRequest page_list_request_ = nullptr;
    ProfileSelect page_select_ = nullptr;
    HomeRequest page_menu_close_ = nullptr;
    void* profile_menu_context_ = nullptr;
    lv_obj_t* feedback_ = nullptr;
    lv_obj_t* previous_ = nullptr;
    lv_obj_t* next_ = nullptr;
    lv_obj_t* home_button_ = nullptr;
    std::array<lv_obj_t*, footer_navigation_protocol::button_count> footer_buttons_{};
    std::array<lv_obj_t*, footer_navigation_protocol::button_count> footer_images_{};
    std::array<lv_obj_t*, footer_navigation_protocol::button_count> footer_labels_{};
    std::array<lv_image_dsc_t, footer_navigation_protocol::button_count> footer_descriptors_{};
    std::array<footer_navigation_protocol::Button, footer_navigation_protocol::button_count> footer_state_{};
    lv_obj_t* offline_ = nullptr;
    lv_obj_t* offline_message_ = nullptr;
    lv_obj_t* bitmap_image_ = nullptr;
    lv_image_dsc_t bitmap_descriptor_{};
    lv_obj_t* home_card_ = nullptr;
    lv_obj_t* home_caption_ = nullptr;
    lv_obj_t* home_clock_ = nullptr;
    std::array<std::array<lv_obj_t*, 7>, 4> home_clock_segments_{};
    std::array<lv_obj_t*, 2> home_clock_colon_{};
    lv_obj_t* home_date_ = nullptr;
    lv_obj_t* volume_card_ = nullptr;
    lv_obj_t* volume_caption_ = nullptr;
    lv_obj_t* volume_label_ = nullptr;
    std::array<lv_obj_t*, 3> volume_buttons_{};
    std::array<lv_obj_t*, 3> volume_images_{};
    std::array<lv_image_dsc_t, 4> volume_icon_descriptors_{};
    std::array<lv_obj_t*, 5> health_cards_{};
    std::array<lv_obj_t*, 4> health_values_{};
    std::array<lv_obj_t*, 64> health_disks_{};
    lv_obj_t* health_disk_list_ = nullptr;
    lv_obj_t* health_heading_ = nullptr;
    lv_obj_t* health_status_ = nullptr;
    lv_obj_t* device_health_card_ = nullptr;
    lv_obj_t* device_health_label_ = nullptr;
    lv_obj_t* device_health_empty_ = nullptr;
    std::array<lv_obj_t*, 4> device_health_titles_{};
    std::array<lv_obj_t*, 4> device_health_values_{};
    unsigned device_health_enabled_ = 0;
    uint32_t health_enabled_ = 0;
    uint32_t health_disk_count_ = 0;
    lv_image_dsc_t logo_descriptor_{};
    std::array<lv_obj_t*, ProfilePageProtocol::page_slots> tiles_{};
    std::array<lv_obj_t*, ProfilePageProtocol::page_slots> labels_{};
    std::array<lv_obj_t*, ProfilePageProtocol::page_slots> images_{};
    std::array<lv_obj_t*, ProfilePageProtocol::page_slots> badges_{};
    std::array<lv_image_dsc_t, ProfilePageProtocol::page_slots> image_descriptors_{};
    std::array<bool, ProfilePageProtocol::page_slots> profile_occupied_{};
    std::array<bool, ProfilePageProtocol::page_slots> profile_has_icon_{};
    std::array<bool, ProfilePageProtocol::page_slots> profile_has_clock_{};
    uint8_t* icons_;
    std::array<uint32_t, ProfilePageProtocol::page_slots> profile_colors_{};
    std::array<std::array<char, ProfilePageProtocol::max_text_bytes + 1>, ProfilePageProtocol::page_slots>
        profile_labels_{};
    std::array<char, ProfilePageProtocol::max_text_bytes + 1> profile_title_{};
    std::array<char, 33> profile_transfer_id_{};
    std::size_t profile_page_index_ = 0;
    std::size_t profile_page_count_ = 0;
    PageRequest page_request_ = nullptr;
    void* page_request_context_ = nullptr;
    HomeRequest home_request_ = nullptr;
    void* home_request_context_ = nullptr;
    FooterRequest footer_request_ = nullptr;
    void* footer_request_context_ = nullptr;
    std::array<char, 33> footer_revision_{};
    footer_press_guard::Guard footer_press_;
    ButtonPress button_press_ = nullptr;
    ButtonPress button_long_press_ = nullptr;
    bool long_press_enabled_ = false;
    void* button_press_context_ = nullptr;
    VolumeChange volume_change_ = nullptr;
    VolumeMute volume_mute_ = nullptr;
    void* volume_change_context_ = nullptr;
    bool profile_active_ = false;
    bool staged_profile_page_ = false;
    bool bitmap_backed_ = false;
    bool home_ = false;
    bool health_ = false;
    int volume_value_ = -1;
    bool volume_enabled_ = false;
    bool volume_muted_ = false;
    bool volume_mute_ready_ = false;
    bool volume_rendered_ = false;
    bool rendered_mute_ready_ = false;
    bool dark_ = true;
    bool theme_initialized_ = false;
    unsigned header_clock_size_ = 100;
    bool clock_valid_ = false;
    uint32_t clock_seconds_ = 0;
};
