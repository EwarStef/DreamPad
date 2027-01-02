#include "../src/health_protocol.hpp"
#include "../src/health_format.hpp"

using health_format::disk_row;
using health_format::DiskRow;
static_assert(disk_row(0, true, true, 2, true) == DiskRow::keep_until_detail);
static_assert(disk_row(1, true, true, 1, true) == DiskRow::hide);
static_assert(disk_row(0, true, false, 0, true) == DiskRow::unavailable);
static_assert(disk_row(0, true, true, 0, true) == DiskRow::empty);
static_assert(disk_row(0, true, true, 1, false) == DiskRow::hide); // Do not retain a placeholder.
static_assert(disk_row(0, false, false, 0, true) == DiskRow::hide);

static_assert(health_format::decimal_gb_hundredths(0) == 0);
static_assert(health_format::decimal_gb_hundredths(1) == 0);
static_assert(health_format::decimal_gb_hundredths(4) == 0);
static_assert(health_format::decimal_gb_hundredths(5) == 1);
static_assert(health_format::decimal_gb_hundredths(1000) == 105);
static_assert(health_format::decimal_gb_hundredths(1024) == 107);
static_assert(health_format::decimal_gb_hundredths(15259) == 1600);
static_assert(health_format::decimal_gb_hundredths(UINT32_MAX) == 450359963);

constexpr bool health_frames_are_validated()
{
    constexpr auto nonce = "aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa";
    health_protocol::DeviceOptions options{};
    if (!health_protocol::device_options("DREAMPAD/1 DEVICE_HEALTH aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa "
                                         "bbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbb 5", nonce, options) ||
        options.enabled != 5 || options.transfer != "bbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbb") return false;
    if (health_protocol::device_options("DREAMPAD/1 DEVICE_HEALTH aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa "
                                        "bbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbb 8", nonce, options)) return false;
    if (health_protocol::device_options("DREAMPAD/1 DEVICE_HEALTH cccccccccccccccccccccccccccccccc "
                                        "bbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbb 1", nonce, options)) return false;
    health_protocol::Sample sample{};
    if (!health_protocol::sample("DREAMPAD/1 HEALTH aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa "
                                 "bbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbb 31 19 525 4096 8192 0 0 0 0 2",
                                 nonce, sample) || sample.cpu != 525 || sample.disks != 2) return false;
    if (health_protocol::sample("DREAMPAD/1 HEALTH aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa "
                                "bbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbb 15 3 525 1 2 0 0 0 0 1",
                                nonce, sample)) return false;
    if (health_protocol::sample("DREAMPAD/1 HEALTH aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa "
                                "bbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbb 1 1 1001 0 0 0 0 0 0 0",
                                nonce, sample)) return false;
    health_protocol::Disk disk{};
    if (!health_protocol::disk("DREAMPAD/1 HDISK aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa "
                               "bbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbb 1 433a5c4d6f756e745c 100 200",
                               nonce, disk) || std::string_view(disk.mount.data()) != "C:\\Mount\\") return false;
    if (health_protocol::disk("DREAMPAD/1 HDISK aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa "
                              "bbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbb 1 433a5c00 100 200",
                              nonce, disk)) return false;
    if (health_protocol::disk("DREAMPAD/1 HDISK aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa "
                              "bbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbb 1 433 100 200",
                              nonce, disk)) return false;
    return !health_protocol::disk("DREAMPAD/1 HDISK aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa "
                                  "bbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbb 64 43 100 200",
                                  nonce, disk);
}
static_assert(health_frames_are_validated());
