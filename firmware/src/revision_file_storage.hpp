#pragma once

#include "revision_slots.hpp"

#include <array>
#include <cerrno>
#include <cstddef>
#include <cstdint>
#include <cstdio>

#if defined(_WIN32)
#include <io.h>
#else
#include <unistd.h>
#endif

namespace revision_slots {

class FileStorage {
public:
    enum class Kind { revision, pending };

    explicit FileStorage(const char* directory, Kind kind = Kind::revision)
    {
        if (!directory || !directory[0]) return;
        const char* prefix = kind == Kind::revision ? "revision" : "pending";
        const int first = std::snprintf(paths_[0].data(), paths_[0].size(), "%s/%s0", directory, prefix);
        const int second = std::snprintf(paths_[1].data(), paths_[1].size(), "%s/%s1", directory, prefix);
        valid_ = first > 0 && second > 0 &&
            static_cast<std::size_t>(first) < paths_[0].size() &&
            static_cast<std::size_t>(second) < paths_[1].size();
    }

    IoResult read(std::size_t slot, uint8_t* output, std::size_t capacity, std::size_t& size)
    {
        size = 0;
        if (!valid_ || slot >= paths_.size() || (capacity && !output)) return IoResult::error;
        auto* file = std::fopen(paths_[slot].data(), "rb");
        if (!file) return errno == ENOENT ? IoResult::missing : IoResult::error;
        size = capacity ? std::fread(output, 1, capacity, file) : 0;
        bool failed = std::ferror(file);
        bool oversized = false;
        if (!failed && size == capacity) {
            oversized = std::fgetc(file) != EOF;
            failed = std::ferror(file);
        }
        if (std::fclose(file) != 0 || failed) return IoResult::error;
        return oversized ? IoResult::too_large : IoResult::ok;
    }

    IoResult replace(std::size_t slot, const uint8_t* data, std::size_t size)
    {
        if (!valid_ || slot >= paths_.size() || (size && !data)) return IoResult::error;
        auto* file = std::fopen(paths_[slot].data(), "wb");
        if (!file) return errno == ENOSPC ? IoResult::no_space : IoResult::error;
        bool success = (!size || std::fwrite(data, 1, size, file) == size) && std::fflush(file) == 0;
        int cause = success ? 0 : errno;
        if (success) {
#if defined(_WIN32)
            success = _commit(_fileno(file)) == 0;
#else
            success = fsync(fileno(file)) == 0;
#endif
            if (!success) cause = errno;
        }
        if (std::fclose(file) != 0) {
            if (success) cause = errno;
            success = false;
        }
        return success ? IoResult::ok : cause == ENOSPC ? IoResult::no_space : IoResult::error;
    }

private:
    std::array<std::array<char, 256>, 2> paths_{};
    bool valid_ = false;
};
}
