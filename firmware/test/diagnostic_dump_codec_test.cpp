#include "../src/diagnostic_dump_codec.hpp"

constexpr bool matches(const diagnostic_dump::Frame& frame, std::string_view text)
{
    if (frame.size != text.size()) return false;
    for (std::size_t i = 0; i < text.size(); ++i)
        if (frame.bytes[i] != static_cast<uint8_t>(text[i])) return false;
    return true;
}

constexpr bool diagnostic_dump_codec_test()
{
    constexpr std::string_view token = "aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa";
    constexpr std::array<uint8_t, 20> data{
        'N', 'A', 'V', '_', 'T', 'I', 'M', 'I', 'N', 'G',
        ' ', 'i', 'n', 'd', 'e', 'x', '=', '0', ' ', 0,
    };
    diagnostic_dump::Frame frame{};
    if (!diagnostic_dump::encode_meta(frame, token, 23) ||
        !matches(frame, "DREAMPAD/1 DUMP_META aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa 23 03F41D8B\n"))
        return false;
    if (!diagnostic_dump::encode_part(frame, token, 7, 0, 2, data) ||
        !matches(frame, "DREAMPAD/1 DUMP_PART aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa 7 0 2 "
                        "92ABA0FE 4e41565f54494d494e4720696e6465783d302000\n"))
        return false;
    constexpr std::array<uint8_t, diagnostic_dump::max_part_bytes> maximum_payload{};
    if (!diagnostic_dump::encode_part(frame, token, 511, 7, 8, maximum_payload) ||
        frame.size >= 1024 || frame.bytes[frame.size - 1] != '\n')
        return false;
    if (!diagnostic_dump::encode_end(frame, token) ||
        !matches(frame, "DREAMPAD/1 DUMP_END aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa A9F61695\n"))
        return false;
    if (!diagnostic_dump::encode_error(frame, token, "open", "no-memory") ||
        !matches(frame, "DREAMPAD/1 DUMP_ERROR aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa open no-memory 868EDC28\n"))
        return false;
    if (!diagnostic_dump::encode_error(frame, token, "get", "expired", 1, 1) ||
        !matches(frame, "DREAMPAD/1 DUMP_ERROR aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa get-1-1 expired 42B1CE3E\n"))
        return false;
    return !diagnostic_dump::encode_meta(frame, token, 0) &&
           !diagnostic_dump::encode_meta(frame, token, 513) &&
           !diagnostic_dump::encode_end(frame, "bad") &&
           !diagnostic_dump::encode_error(frame, token, "open", "unknown") &&
           !diagnostic_dump::encode_part(frame, token, 512, 0, 1, data) &&
           !diagnostic_dump::encode_part(frame, token, 7, 2, 2, data) &&
           !diagnostic_dump::encode_part(frame, "bad", 7, 0, 2, data);
}

static_assert(diagnostic_dump_codec_test());
