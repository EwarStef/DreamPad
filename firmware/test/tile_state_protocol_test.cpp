#include "../src/tile_state_protocol.hpp"

constexpr bool tile_states_are_bounded_and_session_scoped()
{
    constexpr std::string_view nonce = "0123456789abcdef0123456789abcdef";
    tile_state_protocol::State state{};
    if (!tile_state_protocol::parse(
            "DREAMPAD/1 TILE_STATE 0123456789abcdef0123456789abcdef "
            "abcdef0123456789abcdef0123456789 19 CONFIRM", nonce, state)) return false;
    if (state.slot != 19 || state.value != "CONFIRM") return false;
    if (tile_state_protocol::parse(
            "DREAMPAD/1 TILE_STATE 0123456789abcdef0123456789abcdef "
            "abcdef0123456789abcdef0123456789 20 READY", nonce, state)) return false;
    if (tile_state_protocol::parse(
            "DREAMPAD/1 TILE_STATE 0123456789abcdef0123456789abcdef "
            "abcdef0123456789abcdef0123456789 0 INVALID", nonce, state)) return false;
    return !tile_state_protocol::parse(
        "DREAMPAD/1 TILE_STATE 1123456789abcdef0123456789abcdef "
        "abcdef0123456789abcdef0123456789 0 READY", nonce, state);
}

static_assert(tile_states_are_bounded_and_session_scoped());
