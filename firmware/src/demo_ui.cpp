#if DREAMPAD_BUFFERED_TOUCH
#include "buffered_touch.hpp"
#endif
#include "demo_ui.hpp"
#include "display_brightness.hpp"

#include "esp_app_desc.h"
#include "esp_log.h"
#include "health_format.hpp"
#include "header_clock.hpp"
#include "home_protocol.hpp"
#include "tile_render.hpp"

#include <algorithm>
#include <cstdlib>
#include <cstdio>
#include <cstring>

#ifndef DREAMPAD_EXPERIMENTAL_UI_TEXT_DEDUP
#define DREAMPAD_EXPERIMENTAL_UI_TEXT_DEDUP 0
#endif

extern "C" const uint8_t dreampad_logo_start[];
extern "C" const uint8_t home_volume_icons_start[];
extern "C" const lv_font_t dreampad_page_font;
extern "C" const lv_font_t dreampad_header_clock_small;
extern "C" const lv_font_t dreampad_header_clock_medium;
extern "C" const lv_font_t dreampad_header_clock_font;

namespace {
constexpr const char* kTag = "dreampad";
struct Page {
    const char* title;
    std::array<const char*, 8> labels;
};
constexpr std::array<Page, 3> kPages{{
    {"Home", {"FreeCAD", "KiCad", "Outlook", "Teams", "Word", "Excel", "VS Code", "Media"}},
    {"CAD", {"Front", "Back", "Left", "Right", "Top", "Bottom", "Isometric", "Fit View"}},
    {"Office", {"New mail", "Reply", "Calendar", "Meeting", "Mute", "Camera", "Chat", "Share"}},
}};

lv_obj_t* checked(lv_obj_t* object)
{
    if (!object) {
        ESP_LOGE(kTag, "Failed to allocate demo UI object");
        std::abort();
    }
    return object;
}
DemoUI& ui(lv_event_t* event)
{
    return *static_cast<DemoUI*>(lv_event_get_user_data(event));
}

void set_visible(lv_obj_t* object, bool visible)
{
    if (lv_obj_has_flag(object, LV_OBJ_FLAG_HIDDEN) == !visible) return;
    if (visible) lv_obj_remove_flag(object, LV_OBJ_FLAG_HIDDEN);
    else lv_obj_add_flag(object, LV_OBJ_FLAG_HIDDEN);
}

void set_health_value(lv_obj_t* label, const char* text)
{
#if DREAMPAD_IDLE_REDRAW
    if (std::strcmp(lv_label_get_text(label), text) == 0) return;
#endif
    const lv_font_t* font = &lv_font_montserrat_24;
    const auto letter_space = lv_obj_get_style_text_letter_space(label, LV_PART_MAIN);
    for (const char* line = text; *line;) {
        const auto length = std::strcspn(line, "\n");
        if (lv_text_get_width(line, static_cast<uint32_t>(length), font, letter_space) > 208) {
            font = &lv_font_montserrat_18;
            break;
        }
        line += length;
        if (*line == '\n') ++line;
    }
#if DREAMPAD_IDLE_REDRAW
    if (lv_obj_get_style_text_font(label, LV_PART_MAIN) != font)
#endif
        lv_obj_set_style_text_font(label, font, 0);
    lv_label_set_text(label, text);
}

#if DREAMPAD_IDLE_REDRAW
void set_health_text(lv_obj_t* label, const char* text)
{
    if (std::strcmp(lv_label_get_text(label), text) != 0) lv_label_set_text(label, text);
}
#endif

bool is_home_profile(std::string_view name)
{
    while (!name.empty() && name.front() == ' ') name.remove_prefix(1);
    while (!name.empty() && name.back() == ' ') name.remove_suffix(1);
    if (name.size() != 4) return false;
    constexpr char expected[] = "home";
    for (std::size_t i = 0; i < name.size(); ++i) {
        const char ch = name[i] >= 'A' && name[i] <= 'Z' ? name[i] + ('a' - 'A') : name[i];
        if (ch != expected[i]) return false;
    }
    return true;
}
}

void DemoUI::create(lv_obj_t* screen)
{
    screen_ = screen;
    lv_obj_remove_flag(screen, LV_OBJ_FLAG_SCROLLABLE);
    lv_obj_set_style_bg_color(screen, lv_color_hex(0x0b112b), 0);
    lv_obj_add_event_cb(screen, gesture_event, LV_EVENT_GESTURE, this);

    title_ = checked(lv_label_create(screen));
    lv_obj_set_style_text_color(title_, lv_color_white(), 0);
    lv_obj_set_style_text_font(title_, &lv_font_montserrat_24, 0);
    lv_obj_align(title_, LV_ALIGN_TOP_LEFT, 35, 25);
    profile_button_ = checked(lv_button_create(screen));
    lv_obj_set_size(profile_button_, 260, 48);
    lv_obj_align(profile_button_, LV_ALIGN_TOP_MID, 0, 12);
    lv_obj_set_style_radius(profile_button_, 14, 0);
    lv_obj_add_event_cb(profile_button_, profile_menu_event, LV_EVENT_CLICKED, this);
    profile_name_ = checked(lv_label_create(profile_button_));
    lv_obj_set_width(profile_name_, 200);
    lv_obj_set_style_text_align(profile_name_, LV_TEXT_ALIGN_CENTER, 0);
    lv_obj_set_style_text_font(profile_name_, &lv_font_montserrat_24, 0);
    lv_label_set_long_mode(profile_name_, LV_LABEL_LONG_DOT);
    lv_obj_align(profile_name_, LV_ALIGN_CENTER, 12, 0);
    profile_home_icon_ = checked(lv_label_create(profile_button_));
    lv_label_set_text(profile_home_icon_, LV_SYMBOL_HOME);
    lv_obj_set_style_text_font(profile_home_icon_, &lv_font_montserrat_24, 0);
    lv_obj_align(profile_home_icon_, LV_ALIGN_LEFT_MID, 0, 0);
    lv_obj_add_flag(profile_home_icon_, LV_OBJ_FLAG_HIDDEN);
    lv_obj_add_state(profile_button_, LV_STATE_DISABLED);
    page_button_ = checked(lv_button_create(screen));
    lv_obj_set_size(page_button_, 264, 48);
    lv_obj_align(page_button_, LV_ALIGN_TOP_RIGHT, -24, 12);
    lv_obj_set_style_pad_all(page_button_, 0, 0);
    lv_obj_add_event_cb(page_button_, page_menu_event, LV_EVENT_CLICKED, this);
    lv_obj_add_state(page_button_, LV_STATE_DISABLED);
    page_label_ = checked(lv_label_create(page_button_));
    lv_obj_set_width(page_label_, 248);
    lv_obj_set_height(page_label_, lv_font_get_line_height(&dreampad_page_font));
    lv_obj_set_style_text_align(page_label_, LV_TEXT_ALIGN_CENTER, 0);
    lv_label_set_long_mode(page_label_, LV_LABEL_LONG_DOT);
    lv_obj_set_style_text_color(page_label_, lv_color_white(), 0);
    lv_obj_set_style_text_font(page_label_, &dreampad_page_font, 0);
    page_number_label_ = checked(lv_label_create(page_button_));
    lv_obj_set_style_text_color(page_number_label_, lv_color_white(), 0);
    lv_obj_set_style_text_font(page_number_label_, &lv_font_montserrat_14, 0);

    home_card_ = checked(lv_obj_create(screen));
    lv_obj_remove_flag(home_card_, LV_OBJ_FLAG_SCROLLABLE);
    lv_obj_remove_flag(home_card_, LV_OBJ_FLAG_CLICKABLE);
    lv_obj_set_pos(home_card_, 24, 74);
    lv_obj_set_size(home_card_, 376, 444);
    lv_obj_set_style_radius(home_card_, 28, 0);
    lv_obj_set_style_border_width(home_card_, 1, 0);
    lv_obj_set_style_pad_all(home_card_, 0, 0);
    home_caption_ = checked(lv_label_create(home_card_));
    lv_label_set_text(home_caption_, "CURRENT TIME");
    lv_obj_set_style_text_font(home_caption_, &lv_font_montserrat_18, 0);
    lv_obj_align(home_caption_, LV_ALIGN_TOP_MID, 0, 62);
    home_clock_ = checked(lv_obj_create(home_card_));
    lv_obj_remove_style_all(home_clock_);
    lv_obj_remove_flag(home_clock_, LV_OBJ_FLAG_SCROLLABLE);
    lv_obj_remove_flag(home_clock_, LV_OBJ_FLAG_CLICKABLE);
    lv_obj_set_size(home_clock_, 300, 100);
    lv_obj_align(home_clock_, LV_ALIGN_CENTER, 0, -22);
    constexpr int digit_x[] = {0, 68, 164, 232};
    constexpr int x[] = {10, 52, 52, 10, 0, 0, 10};
    constexpr int y[] = {0, 8, 52, 90, 52, 8, 45};
    constexpr int width[] = {42, 10, 10, 42, 10, 10, 42};
    constexpr int height[] = {10, 40, 40, 10, 40, 40, 10};
    for (std::size_t digit = 0; digit < home_clock_segments_.size(); ++digit) {
        for (std::size_t segment = 0; segment < home_clock_segments_[digit].size(); ++segment) {
            auto* part = checked(lv_obj_create(home_clock_));
            lv_obj_remove_style_all(part);
            lv_obj_remove_flag(part, LV_OBJ_FLAG_SCROLLABLE);
            lv_obj_remove_flag(part, LV_OBJ_FLAG_CLICKABLE);
            lv_obj_set_pos(part, digit_x[digit] + x[segment], y[segment]);
            lv_obj_set_size(part, width[segment], height[segment]);
            lv_obj_set_style_radius(part, 5, 0);
            lv_obj_set_style_bg_opa(part, LV_OPA_COVER, 0);
            home_clock_segments_[digit][segment] = part;
        }
    }
    for (std::size_t i = 0; i < home_clock_colon_.size(); ++i) {
        auto* dot = checked(lv_obj_create(home_clock_));
        lv_obj_remove_style_all(dot);
        lv_obj_remove_flag(dot, LV_OBJ_FLAG_SCROLLABLE);
        lv_obj_remove_flag(dot, LV_OBJ_FLAG_CLICKABLE);
        lv_obj_set_pos(dot, 144, 28 + static_cast<int>(i) * 34);
        lv_obj_set_size(dot, 10, 10);
        lv_obj_set_style_radius(dot, 5, 0);
        lv_obj_set_style_bg_opa(dot, LV_OPA_COVER, 0);
        home_clock_colon_[i] = dot;
    }
    update_home_clock();
    home_date_ = checked(lv_label_create(home_card_));
    lv_label_set_text(home_date_, "---- -- --");
    lv_obj_set_style_text_font(home_date_, &lv_font_montserrat_18, 0);
    lv_obj_align(home_date_, LV_ALIGN_CENTER, 0, 90);
    brightness_label_ = checked(lv_label_create(home_card_));
    lv_obj_set_style_text_font(brightness_label_, &lv_font_montserrat_14, 0);
    lv_label_set_text(brightness_label_, "SCREEN 100%");
    lv_obj_align(brightness_label_, LV_ALIGN_BOTTOM_MID, 0, -76);
    for (std::size_t i = 0; i < brightness_buttons_.size(); ++i) {
        auto* button = checked(lv_button_create(home_card_));
        lv_obj_set_size(button, 90, 44);
        lv_obj_align(button, LV_ALIGN_BOTTOM_MID, i == 0 ? -58 : 58, -14);
        lv_obj_set_style_radius(button, 12, 0);
        lv_obj_remove_flag(button, LV_OBJ_FLAG_GESTURE_BUBBLE);
        lv_obj_add_event_cb(button, brightness_event, LV_EVENT_CLICKED, this);
        auto* label = checked(lv_label_create(button));
        lv_label_set_text(label, i == 0 ? "-" : "+");
        lv_obj_set_style_text_font(label, &lv_font_montserrat_24, 0);
        lv_obj_center(label);
        brightness_buttons_[i] = button;
    }
    lv_obj_add_state(brightness_buttons_[1], LV_STATE_DISABLED);

    volume_card_ = checked(lv_obj_create(screen));
    lv_obj_remove_flag(volume_card_, LV_OBJ_FLAG_SCROLLABLE);
    lv_obj_remove_flag(volume_card_, LV_OBJ_FLAG_GESTURE_BUBBLE);
    lv_obj_set_pos(volume_card_, 890, 74);
    lv_obj_set_size(volume_card_, 110, 444);
    lv_obj_set_style_radius(volume_card_, 24, 0);
    lv_obj_set_style_border_width(volume_card_, 1, 0);
    lv_obj_set_style_pad_all(volume_card_, 0, 0);
    volume_caption_ = checked(lv_label_create(volume_card_));
    lv_label_set_text(volume_caption_, "VOLUME");
    lv_obj_set_style_text_font(volume_caption_, &lv_font_montserrat_14, 0);
    lv_obj_align(volume_caption_, LV_ALIGN_TOP_MID, 0, 22);
    volume_label_ = checked(lv_label_create(volume_card_));
    lv_label_set_text(volume_label_, "--");
    lv_obj_set_style_text_font(volume_label_, &lv_font_montserrat_18, 0);
    lv_obj_align(volume_label_, LV_ALIGN_TOP_MID, 0, 54);
    for (std::size_t i = 0; i < volume_icon_descriptors_.size(); ++i) {
        auto& image = volume_icon_descriptors_[i];
        image.header.magic = LV_IMAGE_HEADER_MAGIC;
        image.header.cf = LV_COLOR_FORMAT_ARGB8888;
        image.header.w = 60;
        image.header.h = 48;
        image.header.stride = 60 * 4;
        image.data_size = 60 * 48 * 4;
        image.data = home_volume_icons_start + i * image.data_size;
    }
    for (std::size_t i = 0; i < volume_buttons_.size(); ++i) {
        auto* button = checked(lv_button_create(volume_card_));
        lv_obj_set_size(button, 76, 80);
        lv_obj_align(button, LV_ALIGN_TOP_MID, 0, 105 + static_cast<int>(i) * 100);
        lv_obj_set_style_radius(button, 16, 0);
        lv_obj_set_style_pad_all(button, 0, 0);
        lv_obj_add_state(button, LV_STATE_DISABLED);
        lv_obj_add_event_cb(button, volume_event, LV_EVENT_CLICKED, this);
        auto* image = checked(lv_image_create(button));
        lv_image_set_src(image, &volume_icon_descriptors_[i]);
        lv_obj_remove_flag(image, LV_OBJ_FLAG_CLICKABLE);
        lv_obj_set_style_image_opa(image, LV_OPA_50, LV_STATE_DISABLED);
        lv_obj_center(image);
        volume_buttons_[i] = button;
        volume_images_[i] = image;
        lv_obj_add_state(image, LV_STATE_DISABLED);
    }

    health_heading_ = checked(lv_label_create(screen));
    lv_label_set_text(health_heading_, "Computer");
    lv_obj_set_style_text_font(health_heading_, &lv_font_montserrat_28, 0);
    lv_obj_set_pos(health_heading_, 524, 76);
    constexpr const char* health_titles[] = {"CPU", "RAM", "GPU memory", "Network"};
    for (std::size_t i = 0; i < health_values_.size(); ++i) {
        auto* card = checked(lv_obj_create(screen));
        lv_obj_remove_flag(card, LV_OBJ_FLAG_SCROLLABLE);
        lv_obj_set_pos(card, 516 + static_cast<int>(i % 2) * 236, 112 + static_cast<int>(i / 2) * 128);
        lv_obj_set_size(card, 224, 122);
        lv_obj_set_style_pad_all(card, 0, 0);
        lv_obj_set_style_radius(card, 16, 0);
        auto* caption = checked(lv_label_create(card));
        lv_label_set_text(caption, health_titles[i]);
        lv_obj_set_style_text_font(caption, &lv_font_montserrat_28, 0);
        lv_obj_set_pos(caption, 8, 2);
        auto* value = checked(lv_label_create(card));
        lv_label_set_text(value, "--");
        lv_obj_set_style_text_font(value, &lv_font_montserrat_24, 0);
        lv_obj_set_width(value, 208);
        lv_label_set_long_mode(value, LV_LABEL_LONG_WRAP);
        lv_obj_set_pos(value, 8, 36);
        health_cards_[i] = card;
        health_values_[i] = value;
    }
    health_cards_[4] = checked(lv_obj_create(screen));
    lv_obj_set_pos(health_cards_[4], 516, 368);
    lv_obj_set_size(health_cards_[4], 460, 150);
    lv_obj_set_style_pad_all(health_cards_[4], 0, 0);
    lv_obj_remove_flag(health_cards_[4], LV_OBJ_FLAG_SCROLLABLE);
    auto* disk_caption = checked(lv_label_create(health_cards_[4]));
    lv_label_set_text(disk_caption, "Local disks");
    lv_obj_set_style_text_font(disk_caption, &lv_font_montserrat_28, 0);
    lv_obj_set_pos(disk_caption, 8, 2);
    health_disk_list_ = checked(lv_obj_create(health_cards_[4]));
    lv_obj_set_pos(health_disk_list_, 4, 38);
    lv_obj_set_size(health_disk_list_, 450, 106);
    lv_obj_set_style_bg_opa(health_disk_list_, LV_OPA_TRANSP, 0);
    lv_obj_set_style_border_width(health_disk_list_, 0, 0);
    lv_obj_set_style_pad_all(health_disk_list_, 4, 0);
    lv_obj_set_flex_flow(health_disk_list_, LV_FLEX_FLOW_COLUMN);
    for (auto& disk : health_disks_) {
        disk = checked(lv_label_create(health_disk_list_));
        lv_obj_set_width(disk, 430);
        lv_obj_set_style_text_font(disk, &lv_font_montserrat_24, 0);
        lv_label_set_long_mode(disk, LV_LABEL_LONG_WRAP);
        lv_obj_add_flag(disk, LV_OBJ_FLAG_HIDDEN);
    }
    health_status_ = checked(lv_label_create(screen));
    lv_label_set_text(health_status_, "Waiting for computer health data");
    lv_obj_set_style_text_font(health_status_, &lv_font_montserrat_24, 0);
    lv_obj_set_width(health_status_, 450);
    lv_label_set_long_mode(health_status_, LV_LABEL_LONG_WRAP);
    lv_obj_set_pos(health_status_, 524, 250);
    device_health_card_ = checked(lv_obj_create(screen));
    lv_obj_remove_flag(device_health_card_, LV_OBJ_FLAG_SCROLLABLE);
    lv_obj_set_pos(device_health_card_, 24, 112);
    lv_obj_set_size(device_health_card_, 468, 406);
    lv_obj_set_style_pad_all(device_health_card_, 0, 0);
    device_health_label_ = checked(lv_label_create(screen));
    lv_label_set_text(device_health_label_, "DreamPad");
    lv_obj_set_style_text_font(device_health_label_, &lv_font_montserrat_28, 0);
    lv_obj_set_pos(device_health_label_, 32, 76);
    device_health_empty_ = checked(lv_label_create(device_health_card_));
    lv_label_set_text(device_health_empty_, "No device measurements enabled");
    lv_obj_set_style_text_font(device_health_empty_, &lv_font_montserrat_24, 0);
    lv_obj_set_width(device_health_empty_, 430);
    lv_label_set_long_mode(device_health_empty_, LV_LABEL_LONG_WRAP);
    lv_obj_set_pos(device_health_empty_, 12, 200);
    constexpr const char* device_titles[] = {"CPU", "RAM", "PSRAM", "SD card"};
    for (std::size_t i = 0; i < device_health_titles_.size(); ++i) {
        auto* caption = checked(lv_label_create(device_health_card_));
        lv_label_set_text(caption, device_titles[i]);
        lv_obj_set_style_text_font(caption, &lv_font_montserrat_28, 0);
        lv_obj_set_pos(caption, 12, 8 + static_cast<int>(i) * 94);
        auto* value = checked(lv_label_create(device_health_card_));
        lv_label_set_text(value, "--");
        lv_obj_set_style_text_font(value, &lv_font_montserrat_24, 0);
        lv_obj_set_width(value, 430);
        lv_label_set_long_mode(value, LV_LABEL_LONG_WRAP);
        lv_obj_set_pos(value, 12, 39 + static_cast<int>(i) * 94);
        device_health_titles_[i] = caption;
        device_health_values_[i] = value;
    }

    for (std::size_t i = 0; i < labels_.size(); ++i) {
        auto* tile = checked(lv_obj_create(screen));
        lv_obj_remove_flag(tile, LV_OBJ_FLAG_SCROLLABLE);
        lv_obj_remove_flag(tile, LV_OBJ_FLAG_CLICKABLE);
        lv_obj_add_event_cb(tile, tile_event, LV_EVENT_PRESSED, this);
        lv_obj_add_event_cb(tile, tile_event, LV_EVENT_CLICKED, this);
        lv_obj_add_event_cb(tile, tile_event, LV_EVENT_LONG_PRESSED, this);
        lv_obj_set_size(tile, 184, 90);
        lv_obj_set_pos(tile, 27 + static_cast<int>(i % 5) * 197, 78 + static_cast<int>(i / 5) * 101);
        lv_obj_set_style_bg_color(tile, lv_color_hex(0x24335c), 0);
        lv_obj_set_style_border_color(tile, lv_color_hex(0x7183aa), 0);
        lv_obj_set_style_border_width(tile, 1, 0);
        lv_obj_set_style_radius(tile, 12, 0);
        lv_obj_set_style_pad_all(tile, 4, 0);
        tiles_[i] = tile;
        labels_[i] = checked(lv_label_create(tile));
        lv_obj_set_style_text_color(labels_[i], lv_color_white(), 0);
        lv_obj_set_style_text_font(labels_[i], &lv_font_montserrat_18, 0);
        lv_obj_set_style_text_align(labels_[i], LV_TEXT_ALIGN_CENTER, 0);
        lv_label_set_long_mode(labels_[i], LV_LABEL_LONG_WRAP);
        lv_obj_set_width(labels_[i], lv_pct(100));
        images_[i] = checked(lv_image_create(tile));
        lv_obj_remove_flag(images_[i], LV_OBJ_FLAG_CLICKABLE);
        auto& image = image_descriptors_[i];
        image.header.magic = LV_IMAGE_HEADER_MAGIC;
        image.header.cf = LV_COLOR_FORMAT_RGB565;
        image.header.w = ProfilePageProtocol::grid_icon_width;
        image.header.h = ProfilePageProtocol::grid_icon_height;
        image.header.stride = ProfilePageProtocol::grid_icon_width * 2;
        image.data_size = ProfilePageProtocol::grid_icon_width * ProfilePageProtocol::grid_icon_height * 2;
        image.data = icons_ + i * ProfilePageProtocol::icon_bytes;
        lv_image_set_src(images_[i], &image);
        lv_obj_center(images_[i]);
        lv_obj_add_flag(images_[i], LV_OBJ_FLAG_HIDDEN);
        badges_[i] = checked(lv_label_create(tile));
        lv_obj_remove_flag(badges_[i], LV_OBJ_FLAG_CLICKABLE);
        lv_obj_set_style_text_color(badges_[i], lv_color_white(), 0);
        lv_obj_set_style_text_font(badges_[i], &lv_font_montserrat_14, 0);
        lv_obj_set_style_bg_opa(badges_[i], LV_OPA_COVER, 0);
        lv_obj_set_style_radius(badges_[i], 8, 0);
        lv_obj_set_style_pad_all(badges_[i], 3, 0);
        lv_obj_align(badges_[i], LV_ALIGN_TOP_RIGHT, 0, 0);
        lv_obj_add_flag(badges_[i], LV_OBJ_FLAG_HIDDEN);
    }

    feedback_ = checked(lv_label_create(screen));
    lv_obj_set_style_text_color(feedback_, lv_color_white(), 0);
    lv_obj_set_style_text_font(feedback_, &lv_font_montserrat_18, 0);
    lv_label_set_text(feedback_, "Demo labels only - no device actions");
    lv_obj_align(feedback_, LV_ALIGN_BOTTOM_MID, 0, -89);

    constexpr lv_coord_t footer_side_margin = 35;
    constexpr lv_coord_t footer_side_width = 145;
    constexpr lv_coord_t footer_gap = 10;
    constexpr lv_coord_t footer_height = 58;
    constexpr lv_coord_t footer_bottom_margin = 22;
    const auto middle_button_width =
        (lv_obj_get_width(screen) - 2 * footer_side_margin - 2 * footer_side_width - 4 * footer_gap) / 3;
    const auto middle_button_y = lv_obj_get_height(screen) - footer_height - footer_bottom_margin;
    const auto first_middle_x = footer_side_margin + footer_side_width + footer_gap;
    const auto home_button_x = first_middle_x + middle_button_width + footer_gap;
    const auto second_middle_x = home_button_x + middle_button_width + footer_gap;

    previous_ = checked(lv_button_create(screen));
    lv_obj_set_style_bg_color(previous_, lv_color_hex(0x354976), 0);
    lv_obj_set_style_radius(previous_, 12, 0);
    lv_obj_set_size(previous_, footer_side_width, footer_height);
    lv_obj_align(previous_, LV_ALIGN_BOTTOM_LEFT, footer_side_margin, -footer_bottom_margin);
    lv_obj_add_event_cb(previous_, previous_event, LV_EVENT_CLICKED, this);
    auto* previous_label = checked(lv_label_create(previous_));
    lv_obj_set_style_text_font(previous_label, &lv_font_montserrat_18, 0);
    lv_label_set_text(previous_label, "Previous");
    lv_obj_center(previous_label);

    for (std::size_t slot = 0; slot < footer_buttons_.size(); ++slot) {
        footer_buttons_[slot] = checked(lv_button_create(screen));
        lv_obj_set_style_bg_color(footer_buttons_[slot], lv_color_hex(0x354976), 0);
        lv_obj_set_style_radius(footer_buttons_[slot], 12, 0);
        lv_obj_set_style_pad_all(footer_buttons_[slot], 0, 0);
        lv_obj_set_size(footer_buttons_[slot], middle_button_width, footer_height);
        lv_obj_set_pos(
            footer_buttons_[slot], slot == 0 ? first_middle_x : second_middle_x, middle_button_y);
        lv_obj_add_state(footer_buttons_[slot], LV_STATE_DISABLED);
        lv_obj_add_event_cb(footer_buttons_[slot], footer_event, LV_EVENT_ALL, this);
        footer_images_[slot] = checked(lv_image_create(footer_buttons_[slot]));
        lv_obj_align(footer_images_[slot], LV_ALIGN_LEFT_MID, 10, 0);
        lv_obj_remove_flag(footer_images_[slot], LV_OBJ_FLAG_CLICKABLE);
        footer_labels_[slot] = checked(lv_label_create(footer_buttons_[slot]));
        lv_obj_set_width(footer_labels_[slot], middle_button_width);
        lv_obj_set_style_text_font(footer_labels_[slot], &lv_font_montserrat_24, 0);
        lv_label_set_long_mode(footer_labels_[slot], LV_LABEL_LONG_DOT);
        lv_obj_set_height(footer_labels_[slot], lv_font_get_line_height(&lv_font_montserrat_24));
        lv_obj_set_style_text_align(footer_labels_[slot], LV_TEXT_ALIGN_CENTER, 0);
        lv_obj_set_style_text_color(footer_labels_[slot], lv_color_white(), 0);
        lv_obj_align(footer_labels_[slot], LV_ALIGN_LEFT_MID, 0, 0);
        lv_label_set_text(footer_labels_[slot], "");
    }

    next_ = checked(lv_button_create(screen));
    lv_obj_set_style_bg_color(next_, lv_color_hex(0x354976), 0);
    lv_obj_set_style_radius(next_, 12, 0);
    lv_obj_set_size(next_, footer_side_width, footer_height);
    lv_obj_align(next_, LV_ALIGN_BOTTOM_RIGHT, -footer_side_margin, -footer_bottom_margin);
    lv_obj_add_event_cb(next_, next_event, LV_EVENT_CLICKED, this);
    auto* next_label = checked(lv_label_create(next_));
    lv_obj_set_style_text_font(next_label, &lv_font_montserrat_18, 0);
    lv_label_set_text(next_label, "Next");
    lv_obj_center(next_label);

    logo_descriptor_.header.magic = LV_IMAGE_HEADER_MAGIC;
    logo_descriptor_.header.cf = LV_COLOR_FORMAT_RGB565;
    logo_descriptor_.header.w = 300;
    logo_descriptor_.header.h = 300;
    logo_descriptor_.header.stride = 600;
    logo_descriptor_.data_size = 180000;
    logo_descriptor_.data = dreampad_logo_start;
    home_button_ = checked(lv_button_create(screen));
    lv_obj_set_size(home_button_, middle_button_width, footer_height);
    lv_obj_set_pos(home_button_, home_button_x, middle_button_y);
    lv_obj_set_style_radius(home_button_, 12, 0);
    lv_obj_set_style_pad_all(home_button_, 0, 0);
    lv_obj_add_event_cb(home_button_, home_event, LV_EVENT_CLICKED, this);
    lv_obj_add_state(home_button_, LV_STATE_DISABLED);
    auto* footer_logo = checked(lv_image_create(home_button_));
    lv_image_set_src(footer_logo, &logo_descriptor_);
    lv_image_set_pivot(footer_logo, 0, 0);
    lv_image_set_scale(footer_logo, 38);
    lv_obj_set_pos(footer_logo, 10, 6);
    lv_obj_remove_flag(footer_logo, LV_OBJ_FLAG_CLICKABLE);
    auto* footer = checked(lv_label_create(home_button_));
    lv_label_set_text(footer, "DreamPad");
    lv_obj_set_style_text_font(footer, &lv_font_montserrat_24, 0);
    lv_obj_align(footer, LV_ALIGN_LEFT_MID, 65, 0);

#if DREAMPAD_EXPERIMENTAL_NAV_NO_SHADOWS
    for (auto* button : {previous_, next_, home_button_}) {
        lv_obj_set_style_shadow_width(button, 0, LV_PART_MAIN);
    }
    for (auto* button : footer_buttons_) {
        lv_obj_set_style_shadow_width(button, 0, LV_PART_MAIN);
    }
#endif

    bitmap_descriptor_.header.magic = LV_IMAGE_HEADER_MAGIC;
    bitmap_descriptor_.header.cf = LV_COLOR_FORMAT_RGB565;
    bitmap_descriptor_.header.w = 1024;
    bitmap_descriptor_.header.h = 600;
    bitmap_descriptor_.header.stride = 1024 * 2;
    bitmap_descriptor_.data_size = 1024 * 600 * 2;
    bitmap_image_ = checked(lv_image_create(screen));
    lv_obj_remove_flag(bitmap_image_, LV_OBJ_FLAG_CLICKABLE);
    lv_obj_add_flag(bitmap_image_, LV_OBJ_FLAG_HIDDEN);
    lv_obj_set_pos(bitmap_image_, 0, 0);

    offline_ = checked(lv_obj_create(screen));
    lv_obj_remove_flag(offline_, LV_OBJ_FLAG_SCROLLABLE);
    lv_obj_set_size(offline_, 1024, 600);
    lv_obj_set_pos(offline_, 0, 0);
    lv_obj_set_style_bg_color(offline_, lv_color_hex(0x0b112b), 0);
    lv_obj_set_style_bg_opa(offline_, LV_OPA_COVER, 0);
    lv_obj_set_style_border_width(offline_, 0, 0);
    lv_obj_set_style_radius(offline_, 0, 0);
    lv_obj_set_style_pad_all(offline_, 0, 0);
    auto* logo = checked(lv_image_create(offline_));
    lv_image_set_src(logo, &logo_descriptor_);
    lv_obj_align(logo, LV_ALIGN_CENTER, 0, -30);
    offline_message_ = checked(lv_label_create(offline_));
    lv_label_set_text(offline_message_, "Your workspace, at a touch");
    lv_obj_set_style_text_font(offline_message_, &lv_font_montserrat_24, 0);
    lv_obj_set_style_text_color(offline_message_, lv_color_hex(0xb6a4ff), 0);
    lv_obj_align(offline_message_, LV_ALIGN_CENTER, 0, 160);
#if DREAMPAD_EXPERIMENTAL_LOCAL_CACHE
    auto* version = checked(lv_label_create(offline_));
    lv_label_set_text_fmt(version, "v %s", esp_app_get_description()->version);
    lv_obj_set_style_text_font(version, &lv_font_montserrat_22, 0);
    lv_obj_set_style_text_color(version, lv_color_hex(0xb6a4ff), 0);
    lv_obj_align(version, LV_ALIGN_BOTTOM_RIGHT, -20, -18);
#endif
    profile_menu_ = checked(lv_obj_create(screen));
    lv_obj_set_size(profile_menu_, 760, 490);
    lv_obj_center(profile_menu_);
    lv_obj_set_style_radius(profile_menu_, 20, 0);
    lv_obj_set_style_pad_all(profile_menu_, 12, 0);
    lv_obj_remove_flag(profile_menu_, LV_OBJ_FLAG_SCROLLABLE);
    profile_menu_status_ = checked(lv_label_create(profile_menu_));
    lv_label_set_text(profile_menu_status_, "Select profile");
    lv_obj_set_style_text_font(profile_menu_status_, &lv_font_montserrat_24, 0);
    lv_obj_align(profile_menu_status_, LV_ALIGN_TOP_LEFT, 8, 2);
    profile_menu_close_ = checked(lv_button_create(profile_menu_));
    lv_obj_set_size(profile_menu_close_, 100, 42);
    lv_obj_align(profile_menu_close_, LV_ALIGN_TOP_RIGHT, 0, 0);
    lv_obj_add_event_cb(profile_menu_close_, profile_menu_close, LV_EVENT_CLICKED, this);
    auto* close_label = checked(lv_label_create(profile_menu_close_));
    lv_label_set_text(close_label, "Close");
    lv_obj_set_style_text_font(close_label, &lv_font_montserrat_18, 0);
    lv_obj_center(close_label);
    for (std::size_t i = 0; i < profile_menu_items_.size(); ++i) {
        auto* button = checked(lv_button_create(profile_menu_));
        lv_obj_set_pos(button, static_cast<int>(i % 2) * 374, 48 + static_cast<int>(i / 2) * 87);
        lv_obj_set_size(button, 360, 78);
        lv_obj_set_style_radius(button, 14, 0);
        lv_obj_add_event_cb(button, profile_item_event, LV_EVENT_CLICKED, this);
        auto* label = checked(lv_label_create(button));
        lv_obj_set_width(label, 328);
        lv_obj_set_style_text_font(label, &lv_font_montserrat_24, 0);
        lv_obj_set_style_text_align(label, LV_TEXT_ALIGN_CENTER, 0);
        lv_label_set_long_mode(label, LV_LABEL_LONG_DOT);
        lv_obj_center(label);
        profile_menu_items_[i] = button;
        profile_menu_labels_[i] = label;
    }
    profile_menu_prev_ = checked(lv_button_create(profile_menu_));
    profile_menu_next_ = checked(lv_button_create(profile_menu_));
    for (auto* button : {profile_menu_prev_, profile_menu_next_}) lv_obj_set_size(button, 130, 42);
    lv_obj_align(profile_menu_prev_, LV_ALIGN_BOTTOM_LEFT, 0, 0);
    lv_obj_align(profile_menu_next_, LV_ALIGN_BOTTOM_RIGHT, 0, 0);
    auto* prev_label = checked(lv_label_create(profile_menu_prev_));
    lv_label_set_text(prev_label, "Previous");
    lv_obj_set_style_text_font(prev_label, &lv_font_montserrat_18, 0);
    lv_obj_center(prev_label);
    auto* menu_next_label = checked(lv_label_create(profile_menu_next_));
    lv_label_set_text(menu_next_label, "Next");
    lv_obj_set_style_text_font(menu_next_label, &lv_font_montserrat_18, 0);
    lv_obj_center(menu_next_label);
    lv_obj_add_event_cb(profile_menu_prev_, profile_menu_previous, LV_EVENT_CLICKED, this);
    lv_obj_add_event_cb(profile_menu_next_, profile_menu_next, LV_EVENT_CLICKED, this);
    lv_obj_add_flag(profile_menu_, LV_OBJ_FLAG_HIDDEN);
    set_theme(true);
    brightness_overlay_ = checked(lv_obj_create(lv_layer_top()));
    lv_obj_remove_style_all(brightness_overlay_);
    lv_obj_set_size(brightness_overlay_, LV_PCT(100), LV_PCT(100));
    lv_obj_set_style_bg_color(brightness_overlay_, lv_color_black(), 0);
    lv_obj_set_style_bg_opa(brightness_overlay_, LV_OPA_TRANSP, 0);
    lv_obj_remove_flag(brightness_overlay_, LV_OBJ_FLAG_CLICKABLE);
    lv_obj_remove_flag(brightness_overlay_, LV_OBJ_FLAG_SCROLLABLE);
}

void DemoUI::set_boot_message(const char* message)
{
#if DREAMPAD_BUFFERED_TOUCH
    if (lv_obj_has_flag(offline_, LV_OBJ_FLAG_HIDDEN)) buffered_touch::changing_view();
#endif
    lv_label_set_text(offline_message_, message);
    lv_obj_align(offline_message_, LV_ALIGN_CENTER, 0, 160);
    lv_obj_remove_flag(offline_, LV_OBJ_FLAG_HIDDEN);
}

void DemoUI::set_bitmap_capture(bool active)
{
    lv_obj_set_style_bg_opa(brightness_overlay_,
                            active ? LV_OPA_TRANSP : display_brightness::opacity(display_brightness_), 0);
}

void DemoUI::show_bitmap(const uint8_t* pixels)
{
    lv_image_cache_drop(&bitmap_descriptor_);
    bitmap_descriptor_.data = pixels;
    lv_image_set_src(bitmap_image_, &bitmap_descriptor_);
    lv_obj_remove_flag(bitmap_image_, LV_OBJ_FLAG_HIDDEN);
}

void DemoUI::hide_bitmap()
{
    lv_obj_add_flag(bitmap_image_, LV_OBJ_FLAG_HIDDEN);
}

void DemoUI::set_display_brightness(unsigned percent)
{
    display_brightness_ = std::clamp(percent, display_brightness::minimum, display_brightness::maximum);
    lv_label_set_text_fmt(brightness_label_, "SCREEN %u%%", display_brightness_);
    if (display_brightness_ == display_brightness::minimum) lv_obj_add_state(brightness_buttons_[0], LV_STATE_DISABLED);
    else lv_obj_remove_state(brightness_buttons_[0], LV_STATE_DISABLED);
    if (display_brightness_ == display_brightness::maximum) lv_obj_add_state(brightness_buttons_[1], LV_STATE_DISABLED);
    else lv_obj_remove_state(brightness_buttons_[1], LV_STATE_DISABLED);
    if (applied_brightness_ != display_brightness_) {
        applied_brightness_ = display_brightness_;
        lv_obj_set_style_bg_opa(brightness_overlay_, display_brightness::opacity(display_brightness_), 0);
    }
}

void DemoUI::set_brightness_handler(BrightnessChange handler, void* context)
{
    brightness_change_ = handler;
    brightness_context_ = context;
}

void DemoUI::set_navigation_click_handler(NavigationClick handler, void* context)
{
    navigation_click_ = handler;
    navigation_click_context_ = context;
}

void DemoUI::trace_navigation_click(const char* kind)
{
    if (navigation_click_) navigation_click_(navigation_click_context_, kind);
}

void DemoUI::brightness_event(lv_event_t* event)
{
    auto& self = ui(event);
    const auto value = display_brightness::adjust(
        self.display_brightness_, lv_event_get_current_target_obj(event) == self.brightness_buttons_[1]);
    if (value == self.display_brightness_) return;
    self.set_display_brightness(value);
    if (self.brightness_change_)
        self.brightness_change_(self.brightness_context_, value);
}

void DemoUI::render(uint32_t dirty_tiles)
{
    const auto index = navigation_.current();
    const auto& page = kPages[index];
    char title[80];
    char page_number[32];
    if (profile_active_) {
        if (clock_valid_) std::snprintf(title, sizeof(title), "%02u:%02u",
                                        static_cast<unsigned>(clock_seconds_ / 3600),
                                        static_cast<unsigned>((clock_seconds_ / 60) % 60));
        else std::snprintf(title, sizeof(title), "--:--");
        std::snprintf(page_number, sizeof(page_number), "%u / %u",
                      static_cast<unsigned int>(profile_page_index_ + 1),
                      static_cast<unsigned int>(profile_page_count_));
    } else {
        std::snprintf(title, sizeof(title), "DreamPad - %s (demo)", page.title);
        std::snprintf(page_number, sizeof(page_number), "%u / %u",
                      static_cast<unsigned int>(index + 1),
                      static_cast<unsigned int>(kPages.size()));
    }
    const auto* title_font = profile_active_
        ? (header_clock_size_ == 50 ? &dreampad_header_clock_small
           : header_clock_size_ == 75 ? &dreampad_header_clock_medium : &dreampad_header_clock_font)
        : &lv_font_montserrat_24;
    if (lv_obj_get_style_text_font(title_, LV_PART_MAIN) != title_font) {
        lv_obj_set_style_text_font(title_, title_font, 0);
        lv_obj_align(title_, LV_ALIGN_TOP_LEFT, 35, profile_active_ ? 12 : 25);
    }
    if (std::strcmp(lv_label_get_text(title_), title) != 0) {
        lv_label_set_text(title_, title);
    }
    if (profile_active_) {
        int top = title_font->line_height;
        int bottom = 0;
        for (const char* character = title; *character; ++character) {
            lv_font_glyph_dsc_t glyph{};
            if (!lv_font_get_glyph_dsc(title_font, &glyph, static_cast<unsigned char>(*character), 0)) {
                ESP_LOGE(kTag, "Missing header clock glyph: %c", *character);
                continue;
            }
            const int glyph_top = title_font->line_height - title_font->base_line - glyph.box_h - glyph.ofs_y;
            top = std::min(top, glyph_top);
            bottom = std::max(bottom, glyph_top + glyph.box_h);
        }
        lv_obj_update_layout(screen_);
        lv_obj_align(title_, LV_ALIGN_TOP_LEFT, 35,
                     header_clock::centered_y(lv_obj_get_y(profile_button_),
                                              lv_obj_get_height(profile_button_), top, bottom));
    }
    const char* page_name = profile_active_ ? profile_title_.data() : page.title;
    const char* primary = page_display_ == page_display::Mode::number ? page_number : page_name;
    if (std::strcmp(lv_label_get_text(page_label_), primary) != 0)
        lv_label_set_text(page_label_, primary);
    if (std::strcmp(lv_label_get_text(page_number_label_), page_number) != 0)
        lv_label_set_text(page_number_label_, page_number);
    const bool show_number = page_display_ == page_display::Mode::both;
    set_visible(page_number_label_, show_number);
    lv_obj_align(page_label_, LV_ALIGN_CENTER, 0, show_number ? -8 : 0);
    lv_obj_align(page_number_label_, LV_ALIGN_CENTER, 0, 16);
    const bool show_home = profile_active_ && home_;
    const bool show_health = profile_active_ && health_;
    for (auto* object : {home_card_, volume_card_}) {
        set_visible(object, show_home);
    }
    set_visible(feedback_, !show_home && !show_health);
    for (std::size_t i = 0; i < health_cards_.size(); ++i) {
        set_visible(health_cards_[i], show_health && (health_enabled_ & (1u << i)));
    }
    set_visible(device_health_card_, show_health);
    set_visible(device_health_label_, show_health);
    set_visible(health_heading_, show_health);
    set_visible(device_health_empty_, !device_health_enabled_);
    constexpr unsigned device_bits[] = {1, 2, 2, 4};
    for (std::size_t i = 0; i < device_health_titles_.size(); ++i) {
        set_visible(device_health_titles_[i], device_health_enabled_ & device_bits[i]);
        set_visible(device_health_values_[i], device_health_enabled_ & device_bits[i]);
    }
    set_visible(health_status_, show_health && !health_enabled_);
    for (std::size_t i = 0; i < labels_.size(); ++i) {
        if (!(dirty_tiles & (uint32_t{1} << i))) continue;
        if (show_health || (show_home && i >= 10) || (profile_active_ && !profile_occupied_[i])) {
            lv_obj_add_flag(tiles_[i], LV_OBJ_FLAG_HIDDEN);
            continue;
        }
        lv_obj_remove_flag(tiles_[i], LV_OBJ_FLAG_HIDDEN);
        if (show_home) {
            lv_obj_set_size(tiles_[i], 214, 84);
            lv_obj_set_pos(tiles_[i], 414 + static_cast<int>(i % 2) * 224,
                           74 + static_cast<int>(i / 2) * 88);
        } else {
            lv_obj_set_size(tiles_[i], 184, 90);
            lv_obj_set_pos(tiles_[i], 27 + static_cast<int>(i % 5) * 197,
                           78 + static_cast<int>(i / 5) * 101);
        }
        const char* text = profile_active_ ? profile_labels_[i].data() : (i < page.labels.size() ? page.labels[i] : "");
        if (profile_active_ && profile_has_clock_[i]) {
            if (clock_valid_) {
                lv_label_set_text_fmt(labels_[i], "%02u:%02u",
                                      static_cast<unsigned int>(clock_seconds_ / 3600),
                                      static_cast<unsigned int>((clock_seconds_ / 60) % 60));
            } else {
                lv_label_set_text(labels_[i], "--:--");
            }
            lv_obj_set_style_text_font(labels_[i], &lv_font_montserrat_24, 0);
        } else {
            lv_label_set_text(labels_[i], text);
            lv_obj_set_style_text_font(labels_[i], &lv_font_montserrat_18, 0);
        }
        const bool show_icon = profile_active_ && profile_has_icon_[i];
        lv_obj_set_style_bg_opa(tiles_[i], show_icon ? LV_OPA_TRANSP : LV_OPA_COVER, 0);
        lv_obj_set_style_border_width(tiles_[i], show_icon ? 0 : 1, 0);
        if (show_icon) {
            lv_obj_remove_flag(images_[i], LV_OBJ_FLAG_HIDDEN);
            lv_obj_add_flag(labels_[i], LV_OBJ_FLAG_HIDDEN);
        } else {
            lv_obj_add_flag(images_[i], LV_OBJ_FLAG_HIDDEN);
            lv_obj_remove_flag(labels_[i], LV_OBJ_FLAG_HIDDEN);
        }
        if (profile_active_ && profile_occupied_[i] && !profile_has_clock_[i]) {
            lv_obj_add_flag(tiles_[i], LV_OBJ_FLAG_CLICKABLE);
        } else {
            lv_obj_remove_flag(tiles_[i], LV_OBJ_FLAG_CLICKABLE);
        }
        const auto color = profile_active_
            ? (profile_occupied_[i] ? profile_colors_[i] : (dark_ ? 0x434955 : 0xdce2ed))
            : (i < 8 ? 0x24335c : 0x151e3d);
        lv_obj_set_style_bg_color(tiles_[i], lv_color_hex(color), 0);
        lv_obj_center(labels_[i]);
    }
    if (profile_active_ ? profile_page_index_ == 0 : index == 0) {
        lv_obj_add_state(previous_, LV_STATE_DISABLED);
    } else {
        lv_obj_remove_state(previous_, LV_STATE_DISABLED);
    }
    if (profile_active_ ? profile_page_index_ + 1 >= profile_page_count_ : index + 1 == kPages.size()) {
        lv_obj_add_state(next_, LV_STATE_DISABLED);
    } else {
        lv_obj_remove_state(next_, LV_STATE_DISABLED);
    }
    ESP_LOGI(kTag, "Demo page: %u/%u", static_cast<unsigned int>(index + 1),
             static_cast<unsigned int>(kPages.size()));
}

void DemoUI::set_page_request_handler(PageRequest handler, void* context)
{
    page_request_ = handler;
    page_request_context_ = context;
}

void DemoUI::set_button_press_handler(ButtonPress handler, void* context)
{
    button_press_ = handler;
    button_press_context_ = context;
}

void DemoUI::set_volume_handler(VolumeChange handler, void* context)
{
    volume_change_ = handler;
    volume_change_context_ = context;
}

void DemoUI::set_volume_mute_handler(VolumeMute handler)
{
    volume_mute_ = handler;
}

void DemoUI::set_profile_handlers(ProfileListRequest list, ProfileSelect select, void* context)
{
    profile_list_request_ = list;
    profile_select_ = select;
    profile_menu_context_ = context;
}

void DemoUI::set_page_menu_handlers(ProfileListRequest list, ProfileSelect select, HomeRequest close)
{
    page_list_request_ = list;
    page_select_ = select;
    page_menu_close_ = close;
}

void DemoUI::set_home_handler(HomeRequest handler, void* context)
{
    home_request_ = handler;
    home_request_context_ = context;
}

void DemoUI::set_footer_navigation_handler(FooterRequest handler, void* context)
{
    footer_request_ = handler;
    footer_request_context_ = context;
}

void DemoUI::set_footer_navigation(
    const std::array<footer_navigation_protocol::Button, footer_navigation_protocol::button_count>& buttons,
    std::string_view revision)
{
    footer_press_.cancel();
    footer_revision_.fill('\0');
    if (profile_menu_protocol::token(revision))
        std::copy(revision.begin(), revision.end(), footer_revision_.begin());
#if DREAMPAD_EXPERIMENTAL_UI_TEXT_DEDUP
    std::array<bool, footer_navigation_protocol::button_count> label_changed{};
    for (std::size_t slot = 0; slot < buttons.size(); ++slot)
        label_changed[slot] = std::strcmp(footer_state_[slot].label.data(), buttons[slot].label.data()) != 0;
#endif
    footer_state_ = buttons;
    for (std::size_t slot = 0; slot < footer_state_.size(); ++slot) {
        const auto& button = footer_state_[slot];
#if DREAMPAD_EXPERIMENTAL_UI_TEXT_DEDUP
        if (label_changed[slot])
#endif
            lv_label_set_text(footer_labels_[slot], button.label.data());
        if (button.has_icon) {
            auto& descriptor = footer_descriptors_[slot];
            descriptor.header.magic = LV_IMAGE_HEADER_MAGIC;
            descriptor.header.cf = LV_COLOR_FORMAT_RGB565;
            descriptor.header.w = footer_navigation_protocol::icon_width;
            descriptor.header.h = footer_navigation_protocol::icon_height;
            descriptor.header.stride = footer_navigation_protocol::icon_width * 2;
            descriptor.data_size = footer_navigation_protocol::icon_bytes;
            descriptor.data = button.icon.data();
            lv_image_set_src(footer_images_[slot], &descriptor);
            lv_obj_remove_flag(footer_images_[slot], LV_OBJ_FLAG_HIDDEN);
            const auto label_x = 10 + footer_navigation_protocol::icon_width;
            lv_obj_set_width(footer_labels_[slot], lv_obj_get_width(footer_buttons_[slot]) - label_x);
            lv_obj_align(footer_labels_[slot], LV_ALIGN_LEFT_MID, label_x, 0);
        } else {
            lv_obj_add_flag(footer_images_[slot], LV_OBJ_FLAG_HIDDEN);
            lv_obj_set_width(footer_labels_[slot], lv_obj_get_width(footer_buttons_[slot]));
            lv_obj_align(footer_labels_[slot], LV_ALIGN_LEFT_MID, 0, 0);
        }
        if (button.enabled) lv_obj_remove_state(footer_buttons_[slot], LV_STATE_DISABLED);
        else lv_obj_add_state(footer_buttons_[slot], LV_STATE_DISABLED);
    }
}

void DemoUI::set_profile_meta(const profile_menu_protocol::Text& meta)
{
    if (!profile_active_ || meta.transfer != std::string_view(profile_transfer_id_.data())) return;
#if DREAMPAD_EXPERIMENTAL_UI_TEXT_DEDUP
    if (std::strcmp(profile_name_text_.data(), meta.name.data()) != 0) {
        profile_name_text_ = meta.name;
        lv_label_set_text(profile_name_, meta.name.data());
    }
#else
    lv_label_set_text(profile_name_, meta.name.data());
#endif
    set_visible(profile_home_icon_, is_home_profile(meta.name.data()));
    profile_manual_ = meta.enabled != 0;
    lv_obj_remove_state(home_button_, LV_STATE_DISABLED);
    lv_obj_remove_state(page_button_, LV_STATE_DISABLED);
    if (profile_manual_) {
        lv_obj_remove_state(profile_button_, LV_STATE_DISABLED);
    }
    else {
        lv_obj_add_state(profile_button_, LV_STATE_DISABLED);
        if (!menu_pages_) lv_obj_add_flag(profile_menu_, LV_OBJ_FLAG_HIDDEN);
    }
}

void DemoUI::request_profile_list(std::size_t offset)
{
#if DREAMPAD_BUFFERED_TOUCH
    buffered_touch::changing_view();
#endif
    profile_menu_count_ = 0;
#if DREAMPAD_MENU_BATCH
    profile_menu_offset_ = offset;
#endif
    profile_menu_received_ = 0;
    for (auto* button : profile_menu_items_) lv_obj_add_flag(button, LV_OBJ_FLAG_HIDDEN);
    lv_obj_add_state(profile_menu_prev_, LV_STATE_DISABLED);
    lv_obj_add_state(profile_menu_next_, LV_STATE_DISABLED);
    const auto request = menu_pages_ ? page_list_request_ : profile_list_request_;
    const bool sent = (menu_pages_ || profile_manual_) && request &&
        request(profile_menu_context_, profile_transfer_id_.data(), offset);
    lv_label_set_text(profile_menu_status_, sent ? (menu_pages_ ? "Loading pages..." : "Loading profiles...")
                                                : (menu_pages_ ? "Cannot request pages" : "Cannot request profiles"));
}

void DemoUI::set_profile_list(const profile_menu_protocol::List& list, bool pages)
{
    if (!profile_active_ || menu_pages_ != pages || (!menu_pages_ && !profile_manual_) ||
        lv_obj_has_flag(profile_menu_, LV_OBJ_FLAG_HIDDEN) ||
        list.transfer != std::string_view(profile_transfer_id_.data())) return;
#if DREAMPAD_MENU_BATCH
    if (list.offset != profile_menu_offset_ || profile_menu_count_ != 0) return;
#endif
    profile_menu_offset_ = list.offset;
    profile_menu_count_ = list.count;
    profile_menu_total_ = list.total;
    if (list.offset == 0) profile_menu_stride_ = list.count;
    profile_menu_received_ = 0;
    std::snprintf(profile_menu_revision_.data(), profile_menu_revision_.size(), "%.*s",
                  static_cast<int>(list.revision.size()), list.revision.data());
#if !DREAMPAD_MENU_BATCH
    for (auto* button : profile_menu_items_) lv_obj_add_flag(button, LV_OBJ_FLAG_HIDDEN);
    lv_label_set_text(profile_menu_status_, menu_pages_ ? "Select page" : "Select profile");
    if (list.offset) lv_obj_remove_state(profile_menu_prev_, LV_STATE_DISABLED);
    else lv_obj_add_state(profile_menu_prev_, LV_STATE_DISABLED);
    if (list.offset + list.count < list.total) lv_obj_remove_state(profile_menu_next_, LV_STATE_DISABLED);
    else lv_obj_add_state(profile_menu_next_, LV_STATE_DISABLED);
#endif
}

void DemoUI::set_profile_item(const profile_menu_protocol::Item& item, bool pages)
{
    if (!profile_active_ || menu_pages_ != pages || (!menu_pages_ && !profile_manual_) ||
        lv_obj_has_flag(profile_menu_, LV_OBJ_FLAG_HIDDEN) ||
        item.transfer != std::string_view(profile_transfer_id_.data()) ||
        item.revision != std::string_view(profile_menu_revision_.data()) ||
        item.index < profile_menu_offset_ || item.index - profile_menu_offset_ >= profile_menu_count_) return;
    const auto index = item.index - profile_menu_offset_;
#if DREAMPAD_MENU_BATCH
    if (profile_menu_received_ & (1u << index)) return;
#endif
    lv_label_set_text(profile_menu_labels_[index], item.name.data());
    profile_menu_received_ |= 1u << index;
#if DREAMPAD_MENU_BATCH
    if (!profile_menu_protocol::complete(profile_menu_received_, profile_menu_count_)) return;
    for (std::size_t i = 0; i < profile_menu_count_; ++i)
        lv_obj_remove_flag(profile_menu_items_[i], LV_OBJ_FLAG_HIDDEN);
    lv_label_set_text(profile_menu_status_, menu_pages_ ? "Select page" : "Select profile");
    if (profile_menu_offset_) lv_obj_remove_state(profile_menu_prev_, LV_STATE_DISABLED);
    if (profile_menu_count_ < profile_menu_total_ - profile_menu_offset_)
        lv_obj_remove_state(profile_menu_next_, LV_STATE_DISABLED);
#else
    lv_obj_remove_flag(profile_menu_items_[index], LV_OBJ_FLAG_HIDDEN);
#endif
}

void DemoUI::profile_menu_event(lv_event_t* event)
{
    auto& self = ui(event);
    if (!self.profile_manual_) return;
    self.menu_pages_ = false;
    lv_obj_remove_flag(self.profile_menu_, LV_OBJ_FLAG_HIDDEN);
    lv_obj_move_foreground(self.profile_menu_);
    self.request_profile_list(0);
}

void DemoUI::page_menu_event(lv_event_t* event)
{
    auto& self = ui(event);
    if (!self.profile_active_) return;
    self.menu_pages_ = true;
    lv_obj_remove_flag(self.profile_menu_, LV_OBJ_FLAG_HIDDEN);
    lv_obj_move_foreground(self.profile_menu_);
    self.request_profile_list(0);
}

void DemoUI::profile_item_event(lv_event_t* event)
{
    auto& self = ui(event);
#if DREAMPAD_MENU_BATCH
    if (!profile_menu_protocol::complete(self.profile_menu_received_, self.profile_menu_count_)) return;
#endif
    auto* target = lv_event_get_current_target_obj(event);
    for (std::size_t i = 0; i < self.profile_menu_items_.size(); ++i) {
        if (self.profile_menu_items_[i] != target || !(self.profile_menu_received_ & (1u << i))) continue;
        const auto select = self.menu_pages_ ? self.page_select_ : self.profile_select_;
        self.trace_navigation_click(self.menu_pages_ ? "page-select" : "profile-select");
        const bool sent = select && select(self.profile_menu_context_,
            self.profile_transfer_id_.data(), self.profile_menu_revision_.data(), self.profile_menu_offset_ + i);
        if (sent) {
#if DREAMPAD_BUFFERED_TOUCH
            buffered_touch::changing_view();
#endif
            lv_obj_add_flag(self.profile_menu_, LV_OBJ_FLAG_HIDDEN);
        }
        else lv_label_set_text(self.profile_menu_status_, self.menu_pages_ ? "Cannot select page" : "Cannot select profile");
        return;
    }
}

void DemoUI::profile_menu_previous(lv_event_t* event)
{
    auto& self = ui(event);
    if (self.profile_menu_offset_) self.request_profile_list(
        self.profile_menu_offset_ > self.profile_menu_stride_
        ? self.profile_menu_offset_ - self.profile_menu_stride_ : 0);
}
void DemoUI::profile_menu_next(lv_event_t* event)
{
    auto& self = ui(event);
    if (self.profile_menu_offset_ + self.profile_menu_count_ < self.profile_menu_total_)
        self.request_profile_list(self.profile_menu_offset_ + self.profile_menu_count_);
}
void DemoUI::profile_menu_close(lv_event_t* event)
{
#if DREAMPAD_BUFFERED_TOUCH
    buffered_touch::changing_view();
#endif
    auto& self = ui(event);
    if (self.menu_pages_ && self.page_menu_close_ &&
        !self.page_menu_close_(self.profile_menu_context_, self.profile_transfer_id_.data()))
        ESP_LOGW(kTag, "Cannot report page menu close");
    lv_obj_add_flag(self.profile_menu_, LV_OBJ_FLAG_HIDDEN);
}

void DemoUI::home_event(lv_event_t* event)
{
    auto& self = ui(event);
    if (!self.profile_active_) return;
    self.trace_navigation_click("home");
    const bool sent = self.home_request_ &&
        self.home_request_(self.home_request_context_, self.profile_transfer_id_.data());
    if (!sent) {
        lv_label_set_text(self.feedback_, "Cannot request Home - check USB");
        lv_obj_remove_flag(self.feedback_, LV_OBJ_FLAG_HIDDEN);
    }
}

void DemoUI::footer_event(lv_event_t* event)
{
    auto& self = ui(event);
    const auto code = lv_event_get_code(event);
    if (code == LV_EVENT_PRESS_LOST) {
        self.footer_press_.cancel();
        return;
    }
    if (code != LV_EVENT_PRESSED && code != LV_EVENT_CLICKED) return;
    if (!self.profile_active_) {
        self.footer_press_.cancel();
        return;
    }
    auto* target = lv_event_get_target(event);
    const auto found = std::find(self.footer_buttons_.begin(), self.footer_buttons_.end(), target);
    if (found == self.footer_buttons_.end()) return;
    const auto slot = static_cast<std::size_t>(found - self.footer_buttons_.begin());
    if (!self.footer_state_[slot].enabled) {
        self.footer_press_.cancel();
        return;
    }
    if (code == LV_EVENT_PRESSED) {
        self.footer_press_.press(self.profile_transfer_id_.data(), self.footer_revision_.data(), slot);
        return;
    }
    footer_press_guard::Press press{};
    if (!self.footer_press_.release(self.profile_transfer_id_.data(), self.footer_revision_.data(), slot, press))
        return;
    self.trace_navigation_click(slot == 0 ? "footer0" : "footer1");
    const bool sent = self.footer_request_ &&
        self.footer_request_(self.footer_request_context_, press.page.data(), press.footer.data(), slot);
    if (!sent) {
        lv_label_set_text(self.feedback_, "Cannot request navigation target - check USB");
        lv_obj_remove_flag(self.feedback_, LV_OBJ_FLAG_HIDDEN);
    }
}

void DemoUI::set_profile_page(
    const ProfilePageProtocol& page, std::string_view transfer_id, bool speculative, bool bitmap_backed)
{
#if DREAMPAD_BUFFERED_TOUCH
    buffered_touch::changing_view();
#endif
    if (!bitmap_backed) hide_bitmap();
    staged_profile_page_ = speculative;
    footer_press_.cancel();
    const bool same_layout = profile_active_ && home_ == page.home() && health_ == page.health();
#if DREAMPAD_ICON_GRID_DELTA
    const bool grid_delta = same_layout && !home_ && !health_ && !bitmap_backed_ && !bitmap_backed && !speculative;
#endif
    uint32_t dirty_tiles = same_layout ? 0 : UINT32_MAX;
    if (same_layout) {
        for (std::size_t i = 0; i < labels_.size(); ++i) {
            const tile_render::State previous{profile_occupied_[i], profile_has_icon_[i], profile_has_clock_[i],
                                              profile_colors_[i], profile_labels_[i].data()};
            const tile_render::State next{page.occupied(i), page.has_icon(i), page.has_clock(i),
                                          page.color(i), page.label(i)};
            bool dirty = tile_render::changed(previous, next);
#if DREAMPAD_ICON_GRID_DELTA
            if (grid_delta) dirty = tile_render::grid_style_changed(previous, next);
#endif
            if (dirty) dirty_tiles |= uint32_t{1} << i;
        }
    }
    if (device_health_enabled_) {
        set_device_health_options({std::string_view(profile_transfer_id_.data()), 0});
    }
    const bool comparable_icons = profile_active_ && !bitmap_backed_ && !bitmap_backed && home_ == page.home();
    bitmap_backed_ = bitmap_backed;
    volume_mute_ready_ = false;
    set_volume(-1, false, false);
    profile_active_ = true;
    profile_manual_ = false;
    lv_obj_add_state(profile_button_, LV_STATE_DISABLED);
    lv_obj_add_state(page_button_, LV_STATE_DISABLED);
    lv_obj_add_state(home_button_, LV_STATE_DISABLED);
    lv_obj_add_state(page_button_, LV_STATE_DISABLED);
    lv_obj_add_flag(profile_menu_, LV_OBJ_FLAG_HIDDEN);
#if DREAMPAD_EXPERIMENTAL_UI_TEXT_DEDUP
    std::copy_n("...", 4, profile_name_text_.begin());
#endif
    lv_label_set_text(profile_name_, "...");
    home_ = page.home();
    health_ = page.health();
    health_enabled_ = 0;
    device_health_enabled_ = 0;
    health_disk_count_ = 0;
    if (health_) {
        for (auto* value : health_values_) {
            set_health_value(value, "--");
        }
        for (auto* disk : health_disks_) lv_obj_add_flag(disk, LV_OBJ_FLAG_HIDDEN);
        lv_label_set_text(health_status_, "Waiting for computer health data");
    }
    profile_page_index_ = page.page_index();
    profile_page_count_ = page.page_count();
    std::snprintf(profile_transfer_id_.data(), profile_transfer_id_.size(), "%.*s",
                  static_cast<int>(transfer_id.size()), transfer_id.data());
    std::snprintf(profile_title_.data(), profile_title_.size(), "%s", page.title());
    for (std::size_t i = 0; i < labels_.size(); ++i) {
        lv_obj_add_flag(badges_[i], LV_OBJ_FLAG_HIDDEN);
        const bool same_icon = comparable_icons && profile_has_icon_[i] && page.has_icon(i) &&
            std::memcmp(icons_ + i * ProfilePageProtocol::icon_bytes, page.icon(i),
                        page.current_icon_bytes()) == 0;
        std::snprintf(profile_labels_[i].data(), profile_labels_[i].size(), "%s", page.label(i));
        profile_colors_[i] = page.color(i);
        profile_occupied_[i] = page.occupied(i);
        profile_has_icon_[i] = page.has_icon(i);
        profile_has_clock_[i] = page.has_clock(i);
        if (profile_has_icon_[i] && !same_icon && !bitmap_backed) {
#if DREAMPAD_ICON_GRID_DELTA
            const bool pixels_only = grid_delta && !lv_obj_has_flag(images_[i], LV_OBJ_FLAG_HIDDEN) &&
                image_descriptors_[i].header.w == page.icon_width() &&
                image_descriptors_[i].header.h == page.icon_height();
#endif
            lv_image_cache_drop(&image_descriptors_[i]);
            image_descriptors_[i].header.w = page.icon_width();
            image_descriptors_[i].header.h = page.icon_height();
            image_descriptors_[i].header.stride = page.icon_width() * 2;
            image_descriptors_[i].data_size = page.current_icon_bytes();
            std::memcpy(icons_ + i * ProfilePageProtocol::icon_bytes, page.icon(i),
                        page.current_icon_bytes());
#if DREAMPAD_ICON_GRID_DELTA
            if (pixels_only) {
                lv_obj_invalidate(images_[i]);
                continue;
            }
#endif
            lv_image_set_src(images_[i], &image_descriptors_[i]);
            lv_obj_center(images_[i]);
        }
    }
    lv_label_set_text(feedback_, "Profile ready");
    lv_obj_align(feedback_, LV_ALIGN_BOTTOM_MID, 0, -89);
    render(dirty_tiles);
    lv_obj_add_flag(offline_, LV_OBJ_FLAG_HIDDEN);
}

void DemoUI::confirm_staged_profile_page(std::string_view transfer_id)
{
    if (!staged_profile_page_ || !profile_menu_protocol::token(transfer_id)) return;
    std::copy(transfer_id.begin(), transfer_id.end(), profile_transfer_id_.begin());
    staged_profile_page_ = false;
}

void DemoUI::set_local_navigation_pending(bool pending)
{
    if (pending) {
        lv_label_set_text(feedback_, "Synchronizing page with computer...");
        lv_obj_align(feedback_, LV_ALIGN_BOTTOM_MID, 0, -89);
        lv_obj_remove_flag(feedback_, LV_OBJ_FLAG_HIDDEN);
    } else {
        lv_obj_add_flag(feedback_, LV_OBJ_FLAG_HIDDEN);
    }
}

void DemoUI::set_disconnected()
{
#if DREAMPAD_BUFFERED_TOUCH
    buffered_touch::changing_view();
#endif
    staged_profile_page_ = false;
    bitmap_backed_ = false;
    hide_bitmap();
    footer_press_.cancel();
    if (device_health_enabled_) {
        set_device_health_options({std::string_view(profile_transfer_id_.data()), 0});
    }
    profile_touch_.cancel();
    long_press_enabled_ = false;
    volume_mute_ready_ = false;
    set_volume(-1, false, false);
    profile_active_ = false;
    device_health_enabled_ = 0;
    profile_manual_ = false;
    lv_obj_add_state(home_button_, LV_STATE_DISABLED);
    for (auto* button : footer_buttons_) lv_obj_add_state(button, LV_STATE_DISABLED);
    lv_obj_add_flag(profile_menu_, LV_OBJ_FLAG_HIDDEN);
    clock_valid_ = false;
    lv_obj_remove_flag(offline_, LV_OBJ_FLAG_HIDDEN);
}

bool DemoUI::set_clock(bool valid, uint32_t seconds)
{
    if (clock_valid_ == valid && (!valid || clock_seconds_ / 60 == seconds / 60)) return false;
    clock_valid_ = valid;
    clock_seconds_ = seconds;
    update_home_clock();
    if (profile_active_) {
        uint32_t dirty_tiles = 0;
        for (std::size_t i = 0; i < profile_has_clock_.size(); ++i)
            if (profile_has_clock_[i]) dirty_tiles |= uint32_t{1} << i;
        render(dirty_tiles);
    }
    return true;
}

void DemoUI::update_home_clock()
{
    constexpr uint8_t masks[] = {0x3f, 0x06, 0x5b, 0x4f, 0x66, 0x6d, 0x7d, 0x07, 0x7f, 0x6f};
    const unsigned int hours = clock_seconds_ / 3600;
    const unsigned int minutes = (clock_seconds_ / 60) % 60;
    const unsigned int digits[] = {hours / 10, hours % 10, minutes / 10, minutes % 10};
    for (std::size_t digit = 0; digit < home_clock_segments_.size(); ++digit) {
        const uint8_t mask = clock_valid_ ? masks[digits[digit]] : 0x40;
        for (std::size_t segment = 0; segment < home_clock_segments_[digit].size(); ++segment) {
            set_visible(home_clock_segments_[digit][segment], mask & (1u << segment));
        }
    }
}

void DemoUI::set_date(const char* date)
{
    constexpr const char* weekdays[] = {"Sunday", "Monday", "Tuesday", "Wednesday", "Thursday", "Friday", "Saturday"};
    constexpr const char* months[] = {"January", "February", "March", "April", "May", "June",
                                       "July", "August", "September", "October", "November", "December"};
    const int year = (date[0] - '0') * 1000 + (date[1] - '0') * 100 + (date[2] - '0') * 10 + date[3] - '0';
    const int month = (date[5] - '0') * 10 + date[6] - '0';
    const int day = (date[8] - '0') * 10 + date[9] - '0';
    char text[40];
    std::snprintf(text, sizeof(text), "%s, %d %s", weekdays[home_protocol::weekday(year, month, day)],
                  day, months[month - 1]);
    if (std::strcmp(lv_label_get_text(home_date_), text) == 0) return;
    lv_label_set_text(home_date_, text);
    lv_obj_align(home_date_, LV_ALIGN_CENTER, 0, 90);
}

void DemoUI::set_volume(std::string_view transfer, int value, bool enabled, bool muted)
{
    if (profile_active_ && home_ && transfer == std::string_view(profile_transfer_id_.data())) {
        set_volume(value, enabled, muted);
    }
}

void DemoUI::set_health(const health_protocol::Sample& sample)
{
    if (!profile_active_ || !health_ || sample.transfer != std::string_view(profile_transfer_id_.data())) return;
    const bool visibility_changed = health_enabled_ != sample.enabled;
#if DREAMPAD_IDLE_REDRAW
    const bool had_rows = (health_enabled_ & 16) && health_disk_count_ > 0;
#endif
    health_enabled_ = sample.enabled;
    health_disk_count_ = sample.disks;
#if DREAMPAD_IDLE_REDRAW
    set_health_text(health_status_, "All computer health metrics are disabled");
#else
    lv_label_set_text(health_status_, "All computer health metrics are disabled");
#endif
    if (visibility_changed) render(0);
#if DREAMPAD_IDLE_REDRAW
    for (std::size_t i = 0; i < health_disks_.size(); ++i) {
        using health_format::DiskRow;
        const auto row = health_format::disk_row(i, sample.enabled & 16, sample.valid & 16, sample.disks, had_rows);
        if (row == DiskRow::empty || row == DiskRow::unavailable) {
            set_health_text(health_disks_[0], row == DiskRow::empty ? "No local disks" : "Disks unavailable");
            set_visible(health_disks_[0], true);
        } else if (row == DiskRow::hide) {
            set_visible(health_disks_[i], false);
        }
    }
#else
    for (std::size_t i = 0; i < health_disks_.size(); ++i) {
        lv_obj_add_flag(health_disks_[i], LV_OBJ_FLAG_HIDDEN);
    }

    if ((sample.enabled & 16) && (!(sample.valid & 16) || health_disk_count_ == 0)) {
        lv_label_set_text(health_disks_[0], (sample.valid & 16) ? "No local disks" : "Disks unavailable");
        lv_obj_remove_flag(health_disks_[0], LV_OBJ_FLAG_HIDDEN);
    }
#endif
    constexpr uint32_t bits[] = {1, 2, 4, 8};
    for (std::size_t i = 0; i < health_values_.size(); ++i) {
        if (!(sample.enabled & bits[i])) continue;
        if (!(sample.valid & bits[i])) {
            set_health_value(health_values_[i], "Unavailable");
            continue;
        }
        char value_text[128];
        if (i == 0) {
            std::snprintf(value_text, sizeof(value_text), "%u.%u%%",
                          static_cast<unsigned>(sample.cpu / 10), static_cast<unsigned>(sample.cpu % 10));
        } else if (i == 1 || i == 2) {
            const auto used = i == 1 ? sample.ram_used : sample.gpu_used;
            const auto total = i == 1 ? sample.ram_total : sample.gpu_total;
            const auto value = total ? static_cast<uint32_t>(uint64_t{used} * 1000 / total) : 0;
            const auto used_gb = health_format::decimal_gb_hundredths(used);
            const auto total_gb = health_format::decimal_gb_hundredths(total);
            std::snprintf(value_text, sizeof(value_text), "%u.%02u/%u.%02u GB\n%u.%u%%",
                          static_cast<unsigned>(used_gb / 100), static_cast<unsigned>(used_gb % 100),
                          static_cast<unsigned>(total_gb / 100), static_cast<unsigned>(total_gb % 100),
                          static_cast<unsigned>(value / 10), static_cast<unsigned>(value % 10));
        } else {
            std::snprintf(value_text, sizeof(value_text), "RX %u KiB/s\nTX %u KiB/s",
                          static_cast<unsigned>(sample.receive), static_cast<unsigned>(sample.transmit));
        }
        set_health_value(health_values_[i], value_text);
    }
}

bool DemoUI::set_device_health_options(const health_protocol::DeviceOptions& options)
{
    if (!profile_active_ || !health_ || options.transfer != std::string_view(profile_transfer_id_.data()))
        return false;
    const bool changed = device_health_enabled_ != options.enabled;
    device_health_enabled_ = options.enabled;
    if (changed) render(0);
    return true;
}

void DemoUI::set_device_health(const char* cpu, const char* ram, const char* psram, const char* sd)
{
    if (!profile_active_ || !health_ || !device_health_enabled_) return;
    const char* values[] = {cpu, ram, psram, sd};
    for (std::size_t i = 0; i < device_health_values_.size(); ++i)
#if DREAMPAD_IDLE_REDRAW
        set_health_text(device_health_values_[i], values[i]);
#else
        lv_label_set_text(device_health_values_[i], values[i]);
#endif
}

void DemoUI::set_health_disk(const health_protocol::Disk& disk)
{
    if (!profile_active_ || !health_ || disk.transfer != std::string_view(profile_transfer_id_.data()) ||
        !(health_enabled_ & 16) || disk.index >= health_disk_count_) return;
    const auto percent = disk.total ? static_cast<unsigned>(uint64_t{disk.used} * 100 / disk.total) : 0;
    const auto used_gb = health_format::decimal_gb_hundredths(disk.used);
    const auto total_gb = health_format::decimal_gb_hundredths(disk.total);
    auto* label = health_disks_[disk.index];
#if DREAMPAD_IDLE_REDRAW
    char text[sizeof(disk.mount) + 64];
    std::snprintf(text, sizeof(text), "%s  %u.%02u / %u.%02u GB  %u%%", disk.mount.data(),
                  static_cast<unsigned>(used_gb / 100), static_cast<unsigned>(used_gb % 100),
                  static_cast<unsigned>(total_gb / 100), static_cast<unsigned>(total_gb % 100), percent);
    set_health_text(label, text);
    set_visible(label, true);
#else
    lv_label_set_text_fmt(label, "%s  %u.%02u / %u.%02u GB  %u%%", disk.mount.data(),
                          static_cast<unsigned>(used_gb / 100), static_cast<unsigned>(used_gb % 100),
                          static_cast<unsigned>(total_gb / 100), static_cast<unsigned>(total_gb % 100), percent);
    lv_obj_remove_flag(label, LV_OBJ_FLAG_HIDDEN);
#endif
}

void DemoUI::set_volume(int value, bool enabled, bool muted)
{
    const int next_value = value >= 0 && value <= 100 ? value : -1;
    const bool next_enabled = next_value >= 0 && enabled;
    if (volume_rendered_ && volume_value_ == next_value && volume_enabled_ == next_enabled &&
        volume_muted_ == muted && rendered_mute_ready_ == volume_mute_ready_) return;
    volume_value_ = next_value;
    volume_enabled_ = next_enabled;
    volume_muted_ = muted;
    volume_rendered_ = true;
    rendered_mute_ready_ = volume_mute_ready_;
    if (value < 0 || value > 100) {
        lv_label_set_text(volume_label_, "--");
    } else if (muted) {
        lv_label_set_text(volume_label_, "MUTED");
    } else {
        lv_label_set_text_fmt(volume_label_, "%d%%", value);
    }
    lv_image_set_src(volume_images_[2], &volume_icon_descriptors_[muted ? 3 : 2]);
    for (std::size_t i = 0; i < volume_buttons_.size(); ++i) {
        if (volume_enabled_ && (i != 2 || volume_mute_ready_)) {
            lv_obj_remove_state(volume_buttons_[i], LV_STATE_DISABLED);
            lv_obj_remove_state(volume_images_[i], LV_STATE_DISABLED);
        } else {
            lv_obj_add_state(volume_buttons_[i], LV_STATE_DISABLED);
            lv_obj_add_state(volume_images_[i], LV_STATE_DISABLED);
        }
    }
    lv_obj_align(volume_label_, LV_ALIGN_TOP_MID, 0, 54);
}

void DemoUI::set_volume_mute_ready(std::string_view transfer)
{
    if (!profile_active_ || !home_ || transfer != profile_transfer_id_.data()) return;
    volume_mute_ready_ = true;
    set_volume(volume_value_, volume_enabled_, volume_muted_);
}

void DemoUI::set_page_display(page_display::Mode mode)
{
    if (page_display_ == mode) return;
    page_display_ = mode;
    render(0);
}

void DemoUI::set_header_clock_size(unsigned percent)
{
    if (header_clock_size_ == percent) return;
    header_clock_size_ = percent;
    render(0);
}

void DemoUI::set_theme(bool dark)
{
    if (theme_initialized_ && dark_ == dark) return;
    dark_ = dark;
    theme_initialized_ = true;
    const auto text = lv_color_hex(dark ? 0xedf2ff : 0x20294b);
    lv_obj_set_style_bg_color(screen_, lv_color_hex(dark ? 0x0b112b : 0xf2f5ff), 0);
    lv_obj_set_style_text_color(title_, text, 0);
    lv_obj_set_style_text_color(page_label_, text, 0);
    lv_obj_set_style_text_color(page_number_label_, text, 0);
    lv_obj_set_style_text_color(feedback_, text, 0);
    for (auto* label : footer_labels_) lv_obj_set_style_text_color(label, text, 0);
    for (auto* card : {home_card_, volume_card_}) {
        lv_obj_set_style_bg_color(card, lv_color_hex(dark ? 0x25314d : 0xffffff), 0);
        lv_obj_set_style_border_color(card, lv_color_hex(dark ? 0x43516f : 0xcbd6ed), 0);
    }
    const auto card_background = lv_color_hex(dark ? 0x25314d : 0xffffff);
    lv_obj_set_style_bg_color(profile_button_, card_background, 0);
    lv_obj_set_style_bg_color(profile_button_, card_background, LV_STATE_DISABLED);
    lv_obj_set_style_bg_opa(profile_button_, LV_OPA_COVER, LV_STATE_DISABLED);
    lv_obj_set_style_color_filter_opa(profile_button_, LV_OPA_TRANSP, LV_STATE_DISABLED);
    lv_obj_set_style_text_color(profile_name_, text, 0);
    lv_obj_set_style_text_color(profile_home_icon_, text, 0);
    lv_obj_set_style_bg_color(page_button_, card_background, 0);
    lv_obj_set_style_bg_color(page_button_, card_background, LV_STATE_DISABLED);
    lv_obj_set_style_bg_opa(page_button_, LV_OPA_COVER, LV_STATE_DISABLED);
    lv_obj_set_style_color_filter_opa(page_button_, LV_OPA_TRANSP, LV_STATE_DISABLED);
    lv_obj_set_style_bg_color(profile_menu_, card_background, 0);
    lv_obj_set_style_border_color(profile_menu_, lv_color_hex(dark ? 0x43516f : 0xcbd6ed), 0);
    lv_obj_set_style_text_color(profile_menu_status_, text, 0);
    for (auto* item : profile_menu_items_) {
        lv_obj_set_style_bg_color(item, lv_color_hex(dark ? 0x323d52 : 0xe9edf4), 0);
        lv_obj_set_style_text_color(item, text, 0);
    }
    for (auto* button : {profile_menu_prev_, profile_menu_next_, profile_menu_close_}) {
        lv_obj_set_style_bg_color(button, lv_color_hex(dark ? 0x323d52 : 0xe9edf4), 0);
        lv_obj_set_style_text_color(button, text, 0);
    }
    for (auto* card : health_cards_) {
        lv_obj_set_style_bg_color(card, lv_color_hex(dark ? 0x25314d : 0xffffff), 0);
        lv_obj_set_style_text_color(card, text, 0);
        lv_obj_set_style_border_color(card, lv_color_hex(dark ? 0x43516f : 0xcbd6ed), 0);
    }
    lv_obj_set_style_text_color(health_disk_list_, text, 0);
    lv_obj_set_style_bg_color(device_health_card_, lv_color_hex(dark ? 0x25314d : 0xffffff), 0);
    lv_obj_set_style_text_color(device_health_card_, text, 0);
    lv_obj_set_style_border_color(device_health_card_, lv_color_hex(dark ? 0x43516f : 0xcbd6ed), 0);
    lv_obj_set_style_text_color(health_status_, text, 0);
    lv_obj_set_style_text_color(health_heading_, text, 0);
    lv_obj_set_style_text_color(device_health_label_, text, 0);
    lv_obj_set_style_text_color(home_caption_, lv_color_hex(dark ? 0x9cc8ff : 0x526da7), 0);
    lv_obj_set_style_text_color(volume_caption_, lv_color_hex(dark ? 0x9cc8ff : 0x526da7), 0);
    for (auto* label : {home_date_, volume_label_, brightness_label_}) lv_obj_set_style_text_color(label, text, 0);
    for (auto* button : volume_buttons_) {
        lv_obj_set_style_bg_color(button, lv_color_hex(dark ? 0x354976 : 0xd9e3ff), 0);
        lv_obj_set_style_text_color(button, text, 0);
    }
    for (auto* button : brightness_buttons_) {
        lv_obj_set_style_bg_color(button, lv_color_hex(dark ? 0x354976 : 0xd9e3ff), 0);
        lv_obj_set_style_text_color(button, text, 0);
    }
    for (auto& digit : home_clock_segments_) {
        for (auto* part : digit) lv_obj_set_style_bg_color(part, text, 0);
    }
    for (auto* dot : home_clock_colon_) lv_obj_set_style_bg_color(dot, text, 0);
    const auto navigation_background = lv_color_hex(dark ? 0x354976 : 0xd9e3ff);
    for (auto* button : {previous_, next_, home_button_, footer_buttons_[0], footer_buttons_[1]}) {
        lv_obj_set_style_bg_color(button, navigation_background, 0);
        lv_obj_set_style_text_color(button, text, 0);
    }
    for (auto* button : {home_button_, footer_buttons_[0], footer_buttons_[1]}) {
        lv_obj_set_style_bg_color(button, navigation_background, LV_STATE_DISABLED);
        lv_obj_set_style_bg_opa(button, LV_OPA_COVER, LV_STATE_DISABLED);
        lv_obj_set_style_color_filter_opa(button, LV_OPA_TRANSP, LV_STATE_DISABLED);
        lv_obj_set_style_text_color(button, text, LV_STATE_DISABLED);
    }
    render();
}

void DemoUI::next()
{
    if (profile_active_) {
        if (profile_page_index_ + 1 < profile_page_count_) {
            const bool sent = page_request_ && page_request_(page_request_context_, profile_transfer_id_.data(),
                                                             profile_page_index_ + 1, "next");
            if (sent) lv_obj_add_flag(feedback_, LV_OBJ_FLAG_HIDDEN);
            else {
                lv_label_set_text(feedback_, "Cannot request page - check USB");
                lv_obj_remove_flag(feedback_, LV_OBJ_FLAG_HIDDEN);
            }
            lv_obj_align(feedback_, LV_ALIGN_BOTTOM_MID, 0, -89);
        }
    } else if (navigation_.next()) {
#if DREAMPAD_BUFFERED_TOUCH
        buffered_touch::changing_view();
#endif
        render();
    }
}

void DemoUI::previous()
{
    if (profile_active_) {
        if (profile_page_index_ > 0) {
            const bool sent = page_request_ && page_request_(page_request_context_, profile_transfer_id_.data(),
                                                             profile_page_index_ - 1, "previous");
            if (sent) lv_obj_add_flag(feedback_, LV_OBJ_FLAG_HIDDEN);
            else {
                lv_label_set_text(feedback_, "Cannot request page - check USB");
                lv_obj_remove_flag(feedback_, LV_OBJ_FLAG_HIDDEN);
            }
            lv_obj_align(feedback_, LV_ALIGN_BOTTOM_MID, 0, -89);
        }
    } else if (navigation_.previous()) {
#if DREAMPAD_BUFFERED_TOUCH
        buffered_touch::changing_view();
#endif
        render();
    }
}

void DemoUI::next_event(lv_event_t* event)
{
    auto& self = ui(event);
    self.trace_navigation_click("next");
    self.next();
}

void DemoUI::previous_event(lv_event_t* event)
{
    auto& self = ui(event);
    self.trace_navigation_click("previous");
    self.previous();
}

void DemoUI::gesture_event(lv_event_t* event)
{
    ui(event).profile_touch_.cancel();
    auto* input = lv_indev_active();
    if (!input) {
        ESP_LOGW(kTag, "Gesture event without active input");
        return;
    }
    const auto direction = lv_indev_get_gesture_dir(input);
    if (direction == LV_DIR_LEFT) {
        ui(event).next();
    } else if (direction == LV_DIR_RIGHT) {
        ui(event).previous();
    }
}

void DemoUI::tile_event(lv_event_t* event)
{
    auto& instance = ui(event);
    auto* target = lv_event_get_target_obj(event);
    const auto found = std::find(instance.tiles_.begin(), instance.tiles_.end(), target);
    if (found == instance.tiles_.end()) {
        return;
    }

    const auto slot = static_cast<std::size_t>(found - instance.tiles_.begin());
    const std::string_view transfer(instance.profile_transfer_id_.data());
    if (lv_event_get_code(event) == LV_EVENT_PRESSED) {
        instance.profile_touch_.press(transfer, slot, instance.profile_active_ && instance.profile_occupied_[slot]);
    } else if (lv_event_get_code(event) == LV_EVENT_LONG_PRESSED) {
        if (instance.long_press_enabled_ && instance.profile_active_ &&
            !lv_obj_has_flag(instance.badges_[slot], LV_OBJ_FLAG_HIDDEN) &&
            instance.profile_touch_.release(transfer, slot)) {
            const bool sent = instance.button_long_press_ &&
                instance.button_long_press_(instance.button_press_context_, instance.profile_transfer_id_.data(), slot);
            lv_label_set_text(instance.feedback_, sent ? "Long press sent to computer" : "Cannot report long press");
        }
    } else if (instance.profile_active_ && instance.profile_touch_.release(transfer, slot)) {
        instance.trace_navigation_click("tile");
        const bool sent = instance.button_press_ &&
            instance.button_press_(instance.button_press_context_, instance.profile_transfer_id_.data(), slot);
        lv_label_set_text(instance.feedback_, sent ? "Button sent to computer" : "Cannot report button - check USB");
        lv_obj_align(instance.feedback_, LV_ALIGN_BOTTOM_MID, 0, -89);
    }

}

void DemoUI::set_button_long_press_handler(ButtonPress handler) { button_long_press_ = handler; }
void DemoUI::set_long_press_enabled(bool enabled) { long_press_enabled_ = enabled; }

void DemoUI::set_tile_state(std::string_view transfer, std::size_t slot, std::string_view state)
{
    if (!profile_active_ || transfer != std::string_view(profile_transfer_id_.data()) ||
        slot >= badges_.size() || !profile_occupied_[slot]) return;
    auto* badge = badges_[slot];
    if (state == "NONE") {
        lv_obj_add_flag(badge, LV_OBJ_FLAG_HIDDEN);
        return;
    }
    const char* text = state == "EMPTY" ? "+" : state == "READY" ? "OK" :
                       state == "BUSY" ? "..." : state == "CONFIRM" ? "?" : "!";
    const uint32_t color = state == "ERROR" ? 0xb3261e : state == "CONFIRM" ? 0x9a6700 :
                           state == "READY" ? 0x167344 : 0x4455aa;
    lv_label_set_text(badge, text);
    lv_obj_set_style_bg_color(badge, lv_color_hex(color), 0);
    lv_obj_align(badge, LV_ALIGN_TOP_RIGHT, 0, 0);
    lv_obj_remove_flag(badge, LV_OBJ_FLAG_HIDDEN);
}

void DemoUI::volume_event(lv_event_t* event)
{
    auto& instance = ui(event);
    if (!instance.profile_active_ || !instance.home_ || !instance.volume_enabled_) return;
    auto* button = lv_event_get_target_obj(event);
    bool sent = false;
    if (button == instance.volume_buttons_[2] && instance.volume_mute_ready_) {
        sent = instance.volume_mute_ &&
            instance.volume_mute_(instance.volume_change_context_, instance.profile_transfer_id_.data(),
                                  !instance.volume_muted_);
        if (sent) instance.set_volume(instance.volume_value_, true, !instance.volume_muted_);
    } else if (button == instance.volume_buttons_[0] || button == instance.volume_buttons_[1]) {
        const int delta = button == instance.volume_buttons_[0] ? 5 : -5;
        const int value = std::clamp(instance.volume_value_ + delta, 0, 100);
        sent = instance.volume_change_ &&
            instance.volume_change_(instance.volume_change_context_, instance.profile_transfer_id_.data(),
                                    static_cast<unsigned int>(value));
        if (sent) instance.set_volume(value, true, value > 0 ? false : instance.volume_muted_);
    }
    if (!sent) {
        lv_label_set_text(instance.volume_label_, "ERROR");
        lv_obj_align(instance.volume_label_, LV_ALIGN_TOP_MID, 0, 54);
        ESP_LOGW(kTag, "Volume change could not be sent");
    }
}
