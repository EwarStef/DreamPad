#include "footer_navigation_protocol.hpp"

#include <cassert>
#include <string>

int main()
{
    footer_navigation_protocol::Protocol protocol;
    assert(protocol.committed_transfer() == "-");
    constexpr std::string_view nonce = "0123456789abcdef0123456789abcdef";
    constexpr std::string_view transfer = "abcdef0123456789abcdef0123456789";
    const auto begin = protocol.consume(
        "DREAMPAD/1 FOOTER_BEGIN 0123456789abcdef0123456789abcdef abcdef0123456789abcdef0123456789 0",
        nonce);
    assert(begin.type == footer_navigation_protocol::Type::next && begin.sequence == 0);

    const auto first = protocol.consume(
        "DREAMPAD/1 FOOTER_BUTTON 0123456789abcdef0123456789abcdef abcdef0123456789abcdef0123456789 "
        "1 0 1 1 A15C5830 436164",
        nonce);
    assert(first.type == footer_navigation_protocol::Type::next && first.sequence == 1);
    std::string pixels(footer_navigation_protocol::icon_bytes * 2, '0');
    uint32_t sequence = 2;
    for (std::size_t offset = 0; offset < footer_navigation_protocol::icon_bytes; offset += 64) {
        const auto chunk = pixels.substr(offset * 2, 128);
        const std::string frame =
            "DREAMPAD/1 FOOTER_ICON 0123456789abcdef0123456789abcdef "
            "abcdef0123456789abcdef0123456789 " + std::to_string(sequence++) +
            " 0 " + std::to_string(offset) + " " + chunk;
        const auto result = protocol.consume(frame, nonce);
        assert(result.type == footer_navigation_protocol::Type::next);
    }

    const auto second = protocol.consume(
        "DREAMPAD/1 FOOTER_BUTTON 0123456789abcdef0123456789abcdef abcdef0123456789abcdef0123456789 "
        "20 1 0 0 00000000 4B69436164",
        nonce);
    assert(second.type == footer_navigation_protocol::Type::next && second.sequence == 20);
    const auto commit = protocol.consume(
        "DREAMPAD/1 FOOTER_COMMIT 0123456789abcdef0123456789abcdef abcdef0123456789abcdef0123456789 21",
        nonce);
    assert(commit.type == footer_navigation_protocol::Type::commit);
    assert(protocol.committed_transfer() == transfer);
    assert(protocol.buttons()[0].enabled && protocol.buttons()[0].has_icon);
    assert(std::string(protocol.buttons()[0].label.data()) == "Cad");
    assert(!protocol.buttons()[1].enabled && !protocol.buttons()[1].has_icon);
    assert(std::string(protocol.buttons()[1].label.data()) == "KiCad");

    const auto new_begin = protocol.consume(
        "DREAMPAD/1 FOOTER_BEGIN 0123456789abcdef0123456789abcdef 11111111111111111111111111111111 0",
        nonce);
    assert(new_begin.type == footer_navigation_protocol::Type::next);
    const auto wrong_crc = protocol.consume(
        "DREAMPAD/1 FOOTER_BUTTON 0123456789abcdef0123456789abcdef "
        "11111111111111111111111111111111 1 0 1 1 A15C5831 4E6577",
        nonce);
    assert(wrong_crc.type == footer_navigation_protocol::Type::next);
    sequence = 2;
    for (std::size_t offset = 0; offset < footer_navigation_protocol::icon_bytes; offset += 64) {
        const auto frame =
            "DREAMPAD/1 FOOTER_ICON 0123456789abcdef0123456789abcdef "
            "11111111111111111111111111111111 " + std::to_string(sequence++) +
            " 0 " + std::to_string(offset) + " " + pixels.substr(offset * 2, 128);
        assert(protocol.consume(frame, nonce).type == footer_navigation_protocol::Type::next);
    }
    assert(protocol.consume(
        "DREAMPAD/1 FOOTER_BUTTON 0123456789abcdef0123456789abcdef "
        "11111111111111111111111111111111 20 1 0 0 00000000 4E6577",
        nonce).type == footer_navigation_protocol::Type::next);
    const auto invalid = protocol.consume(
        "DREAMPAD/1 FOOTER_COMMIT 0123456789abcdef0123456789abcdef "
        "11111111111111111111111111111111 21",
        nonce);
    assert(invalid.type == footer_navigation_protocol::Type::invalid);
    assert(protocol.buttons()[0].enabled);
    assert(protocol.committed_transfer() == transfer);

    const auto stale = protocol.consume(
        "DREAMPAD/1 FOOTER_BEGIN 0123456789abcdef0123456789abcdef " + std::string(transfer) + " 0",
        "ffffffffffffffffffffffffffffffff");
    assert(stale.type == footer_navigation_protocol::Type::ignored);
}
