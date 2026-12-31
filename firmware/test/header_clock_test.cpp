#include "../src/header_clock.hpp"

constexpr bool clock_size_frames_are_validated()
{
    constexpr auto nonce = "aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa";
    unsigned size = 0;
    if (!header_clock::parse("DREAMPAD/1 HEADER_CLOCK_SIZE aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa 50",
                             nonce, size) || size != 50) return false;
    if (!header_clock::parse("DREAMPAD/1 HEADER_CLOCK_SIZE aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa 75",
                             nonce, size) || size != 75) return false;
    if (!header_clock::parse("DREAMPAD/1 HEADER_CLOCK_SIZE aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa 100",
                             nonce, size) || size != 100) return false;
    return !header_clock::parse("DREAMPAD/1 HEADER_CLOCK_SIZE aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa 51", nonce, size) &&
           !header_clock::parse("DREAMPAD/1 HEADER_CLOCK_SIZE aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa 050", nonce, size) &&
           !header_clock::parse("DREAMPAD/1 HEADER_CLOCK_SIZE bbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbb 50", nonce, size) &&
           !header_clock::parse("DREAMPAD/1 HEADER_CLOCK_SIZE  50", "", size);
}
static_assert(clock_size_frames_are_validated());
static_assert(header_clock::centered_y(12, 48, 0, 24) == 24);
static_assert(header_clock::centered_y(12, 48, 2, 38) == 16);
static_assert(header_clock::centered_y(12, 48, 0, 48) == 12);
