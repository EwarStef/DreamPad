#include "local_pending_manifest.hpp"

#include <iostream>
#include <iterator>
#include <vector>

#if defined(_WIN32)
#include <fcntl.h>
#include <io.h>
#endif

int main()
{
#if defined(_WIN32)
    if (_setmode(_fileno(stdin), _O_BINARY) == -1) return 2;
#endif
    const std::vector<uint8_t> data(std::istreambuf_iterator<char>(std::cin), {});
    const auto valid = local_pending_manifest::Validator{}.validate(data.data(), data.size());
    std::cout << (valid == revision_slots::Validation::valid ? 'V' : 'I');
}
