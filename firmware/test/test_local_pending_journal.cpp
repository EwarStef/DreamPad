#include "local_pending_journal.hpp"

#include <iostream>
#include <iterator>
#include <memory>
#include <string_view>
#include <vector>

#if defined(_WIN32)
#include <fcntl.h>
#include <io.h>
#endif

int main(int argc, char** argv)
{
    if (argc != 3) return 2;
#if defined(_WIN32)
    if (_setmode(_fileno(stdin), _O_BINARY) == -1) return 2;
#endif
    const std::vector<uint8_t> data(std::istreambuf_iterator<char>(std::cin), {});
    auto journal = std::make_unique<local_pending_journal::Journal>(argv[1]);
    const std::string_view command(argv[2]);
    uint64_t generation = 0;
    revision_slots::Result result = revision_slots::Result::invalid;
    if (command == "begin") {
        result = journal->begin(data.data(), data.size(), generation);
    } else if (command == "release" && data.size() == 16) {
        std::array<uint8_t, 16> revision{};
        std::copy(data.begin(), data.end(), revision.begin());
        result = journal->release(revision, generation);
    } else if (command == "load" && data.empty()) {
        std::vector<uint8_t> plan(local_pending_manifest::max_bytes);
        std::size_t size = 0;
        bool pending = false;
        result = journal->load_current(plan.data(), plan.size(), size, pending);
        std::cout << static_cast<int>(result) << ' ' << pending << ' ' << size << '\n';
        return 0;
    } else if (command == "mark" && data.size() % 33 == 0) {
        std::vector<local_page_reachability::Cell> cells(256);
        local_page_reachability::Set set(cells.data(), cells.size());
        bool pending = false;
        result = journal->mark_pending(set, pending);
        std::cout << static_cast<int>(result) << ' ';
        for (std::size_t offset = 0; offset < data.size(); offset += 33) {
            std::array<uint8_t, 32> key{};
            std::copy_n(data.data() + offset + 1, key.size(), key.begin());
            const char kind = data[offset] == 'I' ? 'i' : 'p';
            std::cout << (set.contains(kind, key) ? '1' : '0');
        }
        std::cout << '\n';
        return 0;
    }
    std::cout << static_cast<int>(result) << ' ' << generation << '\n';
}
