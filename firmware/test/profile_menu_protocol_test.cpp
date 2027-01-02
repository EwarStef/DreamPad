#include "../src/profile_menu_protocol.hpp"
#include "../src/page_display.hpp"

constexpr bool page_display_modes_are_validated()
{
    constexpr auto nonce = "aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa";
    page_display::Mode mode{};
    if (!page_display::parse("DREAMPAD/1 PAGE_DISPLAY aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa name", nonce, mode) ||
        mode != page_display::Mode::name) return false;
    if (!page_display::parse("DREAMPAD/1 PAGE_DISPLAY aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa number", nonce, mode) ||
        mode != page_display::Mode::number) return false;
    if (!page_display::parse("DREAMPAD/1 PAGE_DISPLAY aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa both", nonce, mode) ||
        mode != page_display::Mode::both) return false;
    return !page_display::parse("DREAMPAD/1 PAGE_DISPLAY aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa invalid", nonce, mode) &&
        !page_display::parse("DREAMPAD/1 PAGE_DISPLAY bbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbb both", nonce, mode) &&
        !page_display::parse("DREAMPAD/1 PAGE_DISPLAY aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa both extra", nonce, mode);
}
static_assert(page_display_modes_are_validated());

constexpr bool profile_menu_frames_are_checked()
{
    constexpr auto nonce = "aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa";
    profile_menu_protocol::Text meta{};
    if (!profile_menu_protocol::meta("DREAMPAD/1 PROFILE_META aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa "
                                    "bbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbb 1 46726565434144",
                                    nonce, meta) || meta.enabled != 1 ||
        std::string_view(meta.name.data()) != "FreeCAD") return false;
    if (profile_menu_protocol::meta("DREAMPAD/1 PROFILE_META aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa "
                                   "bbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbb 1 4100", nonce, meta)) return false;
    profile_menu_protocol::List list{};
    if (!profile_menu_protocol::list("DREAMPAD/1 PROFILE_LIST aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa "
                                    "bbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbb cccccccccccccccccccccccccccccccc 6 3 9",
                                    nonce, list) || list.offset != 6 || list.count != 3) return false;
    if (profile_menu_protocol::list("DREAMPAD/1 PROFILE_LIST aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa "
                                   "bbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbb cccccccccccccccccccccccccccccccc 6 4 9",
                                   nonce, list)) return false;
    if (!profile_menu_protocol::list("DREAMPAD/1 PROFILE_LIST aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa "
                                    "bbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbb cccccccccccccccccccccccccccccccc 0 8 12",
                                    nonce, list) || list.count != 8) return false;
    if (profile_menu_protocol::list("DREAMPAD/1 PROFILE_LIST aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa "
                                   "bbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbb cccccccccccccccccccccccccccccccc 0 9 12",
                                   nonce, list)) return false;
    profile_menu_protocol::Item item{};
    if (!profile_menu_protocol::item("DREAMPAD/1 PROFILE_ITEM aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa "
                                    "bbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbb cccccccccccccccccccccccccccccccc 7 5445414d53",
                                    nonce, item) || item.index != 7 ||
        std::string_view(item.name.data()) != "TEAMS") return false;
    if (!profile_menu_protocol::list("DREAMPAD/1 PAGE_LIST aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa "
                                    "bbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbb cccccccccccccccccccccccccccccccc 8 2 10",
                                    nonce, list, "PAGE_LIST") || list.offset != 8 || list.count != 2) return false;
    if (!profile_menu_protocol::item("DREAMPAD/1 PAGE_ITEM aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa "
                                    "bbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbb cccccccccccccccccccccccccccccccc 9 44657369676e",
                                    nonce, item, "PAGE_ITEM") || item.index != 9 ||
        std::string_view(item.name.data()) != "Design") return false;
    if (profile_menu_protocol::item("DREAMPAD/1 PROFILE_ITEM aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa "
                                   "bbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbb cccccccccccccccccccccccccccccccc 9 41",
                                   nonce, item, "PAGE_ITEM")) return false;
    return !profile_menu_protocol::item("DREAMPAD/1 PROFILE_ITEM aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa "
                                       "bbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbb cccccccccccccccccccccccccccccccg 7 41",
                                       nonce, item);
}
static_assert(profile_menu_frames_are_checked());

static_assert(!profile_menu_protocol::complete(0, 0));
static_assert(!profile_menu_protocol::complete(0b101, 3));
static_assert(profile_menu_protocol::complete(0b111, 3));
static_assert(profile_menu_protocol::complete(0xff, 8));
