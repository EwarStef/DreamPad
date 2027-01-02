#include "local_page_files.hpp"

#include <cstdlib>
#include <iostream>

struct UnusedHash {};

int main(int argc, char** argv)
{
    if (argc != 3) return 2;
    local_page_files::Files<UnusedHash> files(argv[1]);
    std::size_t removed = 0;
    const auto result = files.cleanup_stages(std::strtoul(argv[2], nullptr, 10), removed);
    if (result != revision_slots::IoResult::ok) return 1;
    std::cout << removed;
}
