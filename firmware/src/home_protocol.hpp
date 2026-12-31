#pragma once

#include <string_view>

namespace home_protocol {
struct Volume {
    std::string_view transfer;
    int value;
    bool enabled;
    bool muted;
};

constexpr bool mute_ready(std::string_view line, std::string_view nonce, std::string_view& transfer)
{
    constexpr std::string_view prefix = "DREAMPAD/1 VOLUME_MUTE_READY ";
    if (!line.starts_with(prefix)) return false;
    line.remove_prefix(prefix.size());
    if (line.size() != nonce.size() + 1 + 32 || line.substr(0, nonce.size()) != nonce ||
        line[nonce.size()] != ' ') return false;
    line.remove_prefix(nonce.size() + 1);
    for (char ch : line) {
        if (!((ch >= '0' && ch <= '9') || (ch >= 'a' && ch <= 'f'))) return false;
    }
    transfer = line;
    return true;
}

constexpr bool date(std::string_view line, std::string_view nonce, char (&output)[11])
{
    constexpr std::string_view prefix = "DREAMPAD/1 DATE ";
    if (line.size() != prefix.size() + nonce.size() + 11 ||
        line.substr(0, prefix.size()) != prefix ||
        line.substr(prefix.size(), nonce.size()) != nonce ||
        line[prefix.size() + nonce.size()] != ' ') return false;
    const auto text = line.substr(prefix.size() + nonce.size() + 1);
    for (std::size_t i = 0; i < text.size(); ++i) {
        if (i == 4 || i == 7) {
            if (text[i] != '-') return false;
        } else if (text[i] < '0' || text[i] > '9') return false;
        output[i] = text[i];
    }
    output[10] = '\0';
    const int month = (output[5] - '0') * 10 + output[6] - '0';
    const int day = (output[8] - '0') * 10 + output[9] - '0';
    const int year = (output[0] - '0') * 1000 + (output[1] - '0') * 100 +
        (output[2] - '0') * 10 + output[3] - '0';
    if (year < 1 || month < 1 || month > 12 || day < 1) return false;
    constexpr int days[] = {31, 28, 31, 30, 31, 30, 31, 31, 30, 31, 30, 31};
    const bool leap = year % 4 == 0 && (year % 100 != 0 || year % 400 == 0);
    return day <= days[month - 1] + (month == 2 && leap ? 1 : 0);
}

constexpr int weekday(int year, int month, int day)
{
    constexpr int offsets[] = {0, 3, 2, 5, 0, 3, 5, 1, 4, 6, 2, 4};
    if (month < 3) --year;
    return (year + year / 4 - year / 100 + year / 400 + offsets[month - 1] + day) % 7;
}

constexpr bool volume(std::string_view line, std::string_view nonce, Volume& result)
{
    constexpr std::string_view prefix = "DREAMPAD/1 VOLUME ";
    if (line.substr(0, prefix.size()) != prefix) return false;
    line.remove_prefix(prefix.size());
    if (line.size() < nonce.size() + 1 || line.substr(0, nonce.size()) != nonce ||
        line[nonce.size()] != ' ') return false;
    line.remove_prefix(nonce.size() + 1);
    const auto separator = line.find(' ');
    if (separator != 32) return false;
    const auto transfer = line.substr(0, separator);
    for (char ch : transfer) {
        if (!((ch >= '0' && ch <= '9') || (ch >= 'a' && ch <= 'f'))) return false;
    }
    line.remove_prefix(separator + 1);
    const auto end = line.find(' ');
    if (end == std::string_view::npos ||
        (line.substr(end) != " 0 0" && line.substr(end) != " 0 1" &&
         line.substr(end) != " 1 0" && line.substr(end) != " 1 1")) return false;
    const auto number = line.substr(0, end);
    int value = 0;
    if (number == "-1") value = -1;
    else {
        if (number.empty() || number.size() > 3) return false;
        for (char ch : number) {
            if (ch < '0' || ch > '9') return false;
            value = value * 10 + ch - '0';
        }
        if (value > 100) return false;
    }
    const bool enabled = line[end + 1] == '1';
    if (value < 0 && enabled) return false;
    result = {transfer, value, enabled, line[end + 3] == '1'};
    return true;
}
}
