#define DREAMPAD_EXPERIMENTAL_LOCAL_CACHE 1
#include "../src/local_navigation_session.hpp"

#include <iostream>
#include <string>

int main()
{
    constexpr std::string_view nonce = "aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa";
    constexpr std::string_view source_transfer = "cccccccccccccccccccccccccccccccc";
    constexpr std::string_view source_key = "dddddddddddddddddddddddddddddddddddddddddddddddddddddddddddddddd";
    constexpr std::string_view target_key = "eeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeee";
    LocalNavigationSession session;
    PageCache pages;
    ProfilePageProtocol page;
    cache_pin_protocol::Protocol pins;
    if (!pages.remember(source_key, page) || !pages.remember(target_key, page)) return 1;
    std::string input;
    while (std::getline(std::cin, input)) {
        const std::string_view line(input);
        std::array<std::string_view, 6> fields{};
        if (line.starts_with("DREAMPAD/1 CACHE_PIN_")) {
            const auto result = pins.consume(line, nonce, source_transfer, pages, source_key);
            if (result.type != cache_pin_protocol::Type::next &&
                result.type != cache_pin_protocol::Type::committed) {
                std::cout << "ERROR\n";
            } else {
                std::cout << "DREAMPAD/1 CACHE_PIN_"
                          << (result.type == cache_pin_protocol::Type::next ? "NEXT " : "OK ")
                          << nonce << ' ' << result.transfer << ' ' << result.sequence << '\n';
            }
        } else if (line.starts_with("DREAMPAD/1 LOCAL_CACHE_ARM ")) {
            if (!health_protocol::split(line, fields) || fields[2] != nonce ||
                !session.arm(fields[3], fields[4], fields[5])) {
                std::cout << "ERROR\n";
            } else {
                std::cout << "DREAMPAD/1 LOCAL_CACHE_ARM_OK " << nonce << ' ' << fields[3] << '\n';
            }
        } else if (line.starts_with("TEST_CLICK ")) {
            std::array<std::string_view, 6> args{};
            std::array<char, 33> transfer{};
            std::array<char, 512> frame{};
            if (!health_protocol::split(line, args) ||
                pins.hint(args[1], args[3], args[4]) != args[5] || !pages.find(args[5]) ||
                !session.next_transfer(transfer) ||
                !session.begin(args[1], args[2], transfer.data(), args[5], args[3], args[4])) {
                std::cout << "ERROR\n";
            } else {
                const auto size = session.event(nonce, frame);
                std::cout.write(frame.data(), static_cast<std::streamsize>(size));
            }
        } else if (line == "TEST_RETRY") {
            std::array<char, 512> frame{};
            const auto size = session.event(nonce, frame);
            if (size) std::cout.write(frame.data(), static_cast<std::streamsize>(size));
            else std::cout << "ERROR\n";
        } else if (line.starts_with("DREAMPAD/1 LOCAL_CACHE_ACK ")) {
            std::cout << (session.acknowledge(line, nonce) ? "ACK_OK\n" : "ERROR\n");
        } else if (line.starts_with("DREAMPAD/1 LOCAL_CACHE_REJECT ")) {
            if (!session.reject_frame(line, nonce)) std::cout << "ERROR\n";
            else {
                input.replace(input.find("LOCAL_CACHE_REJECT"), 18, "LOCAL_CACHE_REJECT_OK");
                std::cout << input << '\n';
            }
        } else if (line.starts_with("TEST_PRESENT ")) {
            std::array<std::string_view, 3> args{};
            std::cout << (health_protocol::split(line, args) && session.resync_started() &&
                          session.resync_presented(args[1], args[2]) ? "PRESENT_OK\n" : "ERROR\n");
        } else if (line.starts_with("DREAMPAD/1 LOCAL_CACHE_RESYNC_ACK ")) {
            if (!session.acknowledge_resync(line, nonce)) std::cout << "ERROR\n";
            else {
                input.replace(input.find("LOCAL_CACHE_RESYNC_ACK"), 22, "LOCAL_CACHE_RESYNC_OK");
                std::cout << input << '\n';
            }
        } else if (line.starts_with("DREAMPAD/1 LOCAL_CACHE_DISARM ")) {
            std::array<std::string_view, 4> args{};
            const auto result = session.disarm_frame(line, nonce);
            if (result == LocalNavigationSession::DisarmResult::invalid || !health_protocol::split(line, args))
                std::cout << "ERROR\n";
            else
                std::cout << "DREAMPAD/1 LOCAL_CACHE_DISARM_"
                          << (result == LocalNavigationSession::DisarmResult::busy ? "BUSY " : "OK ")
                          << nonce << ' ' << args[3] << '\n';
        } else {
            std::cout << "ERROR\n";
        }
        std::cout.flush();
    }
}
