#include "../src/host_clock.hpp"
#include "../src/host_connection.hpp"
#include "../src/home_protocol.hpp"

constexpr bool clock_sync_validates_and_tracks_elapsed_time()
{
    constexpr std::string_view nonce = "0123456789abcdef0123456789abcdef";
    HostClock clock;
    if (clock.valid() || clock.sync("DREAMPAD/1 TIME wrong 12:34:56", nonce, 0) ||
        clock.sync("DREAMPAD/1 TIME 0123456789abcdef0123456789abcdef 24:00:00", nonce, 0) ||
        clock.sync("DREAMPAD/1 TIME 0123456789abcdef0123456789abcdef 12:60:00", nonce, 0) ||
        clock.sync("DREAMPAD/1 TIME 0123456789abcdef0123456789abcdef 12:34:6x", nonce, 0)) return false;
    if (!clock.sync("DREAMPAD/1 TIME 0123456789abcdef0123456789abcdef 23:59:59", nonce, 0xfffffff0u))
        return false;
    if (!clock.valid() || clock.seconds(0x000003d8u) != 0) return false;
    clock.clear();
    return !clock.valid();
}

constexpr bool connection_detects_disconnect_and_heartbeat_timeout()
{
    HostConnection connection;
    connection.start(100);
    if (connection.expired(500, false) || connection.expired(1200, true) ||
        connection.expired(1500, false) || !connection.expired(2500, false)) return false;
    connection.start(3000);
    connection.received(17000);
    return !connection.expired(31000, true) && connection.expired(32000, true);
}

static_assert(clock_sync_validates_and_tracks_elapsed_time());
static_assert(connection_detects_disconnect_and_heartbeat_timeout());

constexpr bool home_frames_validate_nonce_ranges_and_transfer()
{
    constexpr std::string_view nonce = "0123456789abcdef0123456789abcdef";
    char date[11]{};
    home_protocol::Volume volume{};
    return home_protocol::date("DREAMPAD/1 DATE 0123456789abcdef0123456789abcdef 2026-12-17", nonce, date) &&
        std::string_view(date) == "2026-12-17" &&
        !home_protocol::date("DREAMPAD/1 DATE 0123456789abcdef0123456789abcdef 2026-13-17", nonce, date) &&
        !home_protocol::date("DREAMPAD/1 DATE 0123456789abcdef0123456789abcdef 2026-02-29", nonce, date) &&
        home_protocol::weekday(2026, 12, 17) == 4 &&
        !home_protocol::date("DREAMPAD/1 DATE wrong 2026-12-17", nonce, date) &&
        home_protocol::volume("DREAMPAD/1 VOLUME 0123456789abcdef0123456789abcdef "
                              "abcdef0123456789abcdef0123456789 100 1 0", nonce, volume) &&
        volume.value == 100 && volume.enabled && !volume.muted &&
        volume.transfer == "abcdef0123456789abcdef0123456789" &&
        !home_protocol::volume("DREAMPAD/1 VOLUME 0123456789abcdef0123456789abcdef "
                               "abcdef0123456789abcdef0123456789 101 1 0", nonce, volume) &&
        !home_protocol::volume("DREAMPAD/1 VOLUME 0123456789abcdef0123456789abcdef "
                               "abcdef0123456789abcdef0123456789 -1 1 0", nonce, volume);
}
static_assert(home_frames_validate_nonce_ranges_and_transfer());

constexpr bool mute_readiness_validates_nonce_and_transfer()
{
    constexpr std::string_view nonce = "0123456789abcdef0123456789abcdef";
    std::string_view transfer;
    return home_protocol::mute_ready("DREAMPAD/1 VOLUME_MUTE_READY 0123456789abcdef0123456789abcdef "
                                    "abcdef0123456789abcdef0123456789", nonce, transfer) &&
        transfer == "abcdef0123456789abcdef0123456789" &&
        !home_protocol::mute_ready("DREAMPAD/1 VOLUME_MUTE_READY wrong "
                                  "abcdef0123456789abcdef0123456789", nonce, transfer) &&
        !home_protocol::mute_ready("DREAMPAD/1 VOLUME_MUTE_READY 0123456789abcdef0123456789abcdef "
                                  "abcdef0123456789abcdef012345678X", nonce, transfer);
}
static_assert(mute_readiness_validates_nonce_and_transfer());
