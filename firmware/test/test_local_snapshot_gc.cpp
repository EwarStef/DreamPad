#include "local_page_hash.hpp"
#include "local_snapshot_store.hpp"

#include <cstdlib>
#include <iostream>
#include <memory>
#include <vector>

int main(int argc, char** argv)
{
    if (argc != 4) return 2;
    std::vector<uint8_t> scratch(ProfilePageProtocol::icon_bytes);
    std::vector<local_page_reachability::Cell> cells(std::strtoul(argv[3], nullptr, 10));
    auto store = std::make_unique<local_snapshot_store::Store<LocalPageHash>>(
        argv[1], scratch.data(), scratch.size(), nullptr, 0);
    auto pending = std::make_unique<local_pending_journal::Journal>(argv[1]);
    local_page_reachability::Set reachable(cells.data(), cells.size());
    std::size_t removed = 0;
    const auto result = store->collect_unreferenced(*pending, reachable, std::strtoul(argv[2], nullptr, 10), removed);
    std::cout << static_cast<int>(result) << ' ' << removed << '\n';
}
