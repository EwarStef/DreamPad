#include "local_activation_wire.hpp"

#include <iostream>
#include <string>

int main()
{
    using namespace local_page_activation;
    constexpr std::string_view session = "aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa";
    constexpr std::string_view revision = "bbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbb";
    constexpr std::string_view event_nonce = "cccccccccccccccccccccccccccccccc";
    constexpr std::string_view ack_nonce = "dddddddddddddddddddddddddddddddd";
    Coordinator state;
    if (state.connect(session) != Result::ok || state.authorize(session, revision, 7, "CAD", 0) != Result::ok ||
        state.presented(session, revision, 7, "CAD", "second", 1) != Result::ok) return 1;
    std::array<char, 256> frame{};
    std::size_t size = 0;
    if (!local_activation_wire::event_frame(*state.pending(), event_nonce, frame, size)) return 2;
    std::cout.write(frame.data(), size);
    std::string ack;
    if (!std::getline(std::cin, ack) ||
        local_activation_wire::acknowledge(state, ack, ack_nonce) != Result::ok ||
        !state.actions_allowed(session, revision, 7, "CAD", 1)) return 3;
    std::cout << "OK\n";
}
