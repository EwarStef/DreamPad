#include "../src/usb_probe.hpp"

constexpr bool probe_frames()
{
    UsbProbe probe;
    constexpr std::string_view request = "DREAMPAD/1 PING 0123456789abcdef0123456789abcdef\n";
    for (std::size_t i = 0; i + 1 < request.size(); ++i) {
        if (!probe.consume(request[i]).empty()) {
            return false;
        }
    }
    if (probe.consume('\n') != "0123456789abcdef0123456789abcdef") {
        return false;
    }
    for (int i = 0; i < 80; ++i) {
        probe.consume('a');
    }
    if (!probe.consume('\n').empty()) {
        return false;
    }
    for (char ch : std::string_view("DREAMPAD/1 PING 0123456789abcdef0123456789abcdeg\n")) {
        if (!probe.consume(ch).empty()) {
            return false;
        }
    }
    for (char ch : request) {
        if (ch == '\n') {
            return probe.consume(ch) == "0123456789abcdef0123456789abcdef";
        }
        probe.consume(ch);
    }
    return false;
}

static_assert(probe_frames());
