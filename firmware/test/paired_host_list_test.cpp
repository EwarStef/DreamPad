#include "../src/paired_host_list.hpp"

constexpr PairedHostList::Fingerprint fingerprint(uint8_t value)
{
    PairedHostList::Fingerprint result{};
    result[0] = value;
    return result;
}

constexpr bool capacity_duplicates_and_individual_revocation()
{
    PairedHostList list;
    for (uint8_t i = 0; i < PairedHostList::capacity; ++i) {
        if (list.add(fingerprint(i), "Computer") != PairedHostList::Result::ok) return false;
    }
    if (list.add(fingerprint(0), "Different name") != PairedHostList::Result::duplicate ||
        list.add(fingerprint(8), "Extra") != PairedHostList::Result::full ||
        list.size() != PairedHostList::capacity ||
        list.remove(fingerprint(9)) != PairedHostList::Result::not_found ||
        list.remove(fingerprint(3)) != PairedHostList::Result::ok ||
        list.find(fingerprint(3)) || !list.find(fingerprint(4)) ||
        list.size() != PairedHostList::capacity - 1 ||
        list.add(fingerprint(8), "Extra") != PairedHostList::Result::ok ||
        list.at(PairedHostList::capacity) != nullptr) {
        return false;
    }
    list.clear();
    return list.size() == 0 && !list.find(fingerprint(0)) && !list.find(fingerprint(8));
}

constexpr bool name_validation_preserves_existing_entries()
{
    PairedHostList list;
    if (list.add(fingerprint(1), "Komputer \xc5\x81") != PairedHostList::Result::ok ||
        list.add(fingerprint(2), "") != PairedHostList::Result::invalid_name ||
        list.add(fingerprint(2), "bad\nname") != PairedHostList::Result::invalid_name ||
        list.add(fingerprint(2), "\xc0\xaf") != PairedHostList::Result::invalid_name ||
        list.add(fingerprint(2), "12345678901234567890123456789012345678901234567890123456789012345") !=
            PairedHostList::Result::invalid_name) {
        return false;
    }
    const auto* host = list.find(fingerprint(1));
    return list.size() == 1 && host &&
        std::string_view(host->name.data()) == "Komputer \xc5\x81";
}

static_assert(capacity_duplicates_and_individual_revocation());
static_assert(name_validation_preserves_existing_entries());
