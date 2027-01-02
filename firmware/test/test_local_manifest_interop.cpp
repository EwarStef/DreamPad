#include "local_page_manifest.hpp"

#include <array>
#include <cstdint>
#include <iostream>
#include <iterator>
#include <vector>
#if defined(_WIN32)
#include <fcntl.h>
#include <io.h>
#endif

struct Dependencies {
    revision_slots::Validation validate_page(const std::array<uint8_t, 32>& key, std::size_t, std::size_t)
    {
        if (key[0] == 0xff) return revision_slots::Validation::invalid;
        if (key[0] == 0xee) return revision_slots::Validation::error;
        return revision_slots::Validation::valid;
    }
};

int main()
{
#if defined(_WIN32)
    if (_setmode(_fileno(stdin), _O_BINARY) == -1) return 2;
#endif
    const std::vector<uint8_t> bytes(std::istreambuf_iterator<char>(std::cin), {});
    Dependencies dependencies;
    local_page_manifest::Validator<Dependencies> validator(dependencies);
    const auto result = validator.validate(bytes.data(), bytes.size());
    std::cout << (result == revision_slots::Validation::valid ? 'V' :
                  result == revision_slots::Validation::invalid ? 'I' : 'E');
}
