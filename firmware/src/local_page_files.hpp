#pragma once

#include "local_page_object.hpp"
#include "local_page_reachability.hpp"

#include <array>
#include <cerrno>
#include <cstddef>
#include <cstdint>
#include <cstdio>
#include <cstring>
#include <fcntl.h>
#include <sys/stat.h>

#if defined(_WIN32)
#include <io.h>
#else
#include <dirent.h>
#include <unistd.h>
#endif

namespace local_page_files {

constexpr std::size_t stage_name_bytes = 7 + 32 + 1 + 1 + 64;

// Access must be serialized; page verification includes all icon dependencies.
template <typename Hash>
class Files {
public:
    explicit Files(const char* directory)
    {
        if (!directory || !directory[0]) return;
        const auto length = std::strlen(directory);
        if (length >= directory_.size()) return;
        std::memcpy(directory_.data(), directory, length + 1);
        valid_ = true;
    }

    revision_slots::IoResult read_page(const std::array<uint8_t, 32>& key, uint8_t* output,
                                        std::size_t capacity, std::size_t& size)
    {
        return read('p', key, output, capacity, size);
    }

    revision_slots::IoResult read_icon(const std::array<uint8_t, 32>& key, uint8_t* output,
                                        std::size_t capacity, std::size_t& size)
    {
        return read('i', key, output, capacity, size);
    }

    template <typename PageVerifier>
    revision_slots::IoResult put_page(const std::array<uint8_t, 32>& key, const uint8_t* data,
                                      std::size_t size, std::string_view transaction, PageVerifier& verifier)
    {
        const auto valid = verifier.validate(key, data, size);
        if (valid != revision_slots::Validation::valid) return revision_slots::IoResult::error;
        return put('p', key, data, size, transaction);
    }

    revision_slots::IoResult put_icon(const std::array<uint8_t, 32>& key, const uint8_t* data,
                                      std::size_t size, std::string_view transaction)
    {
        if (!data || (size != ProfilePageProtocol::grid_icon_width * ProfilePageProtocol::grid_icon_height * 2 &&
                      size != ProfilePageProtocol::home_icon_width * ProfilePageProtocol::home_icon_height * 2))
            return revision_slots::IoResult::error;
        std::array<uint8_t, 32> actual{};
        if (!Hash::digest(data, size, actual) || actual != key) return revision_slots::IoResult::error;
        return put('i', key, data, size, transaction);
    }

    revision_slots::IoResult discard_stage(char kind, const std::array<uint8_t, 32>& key,
                                            std::string_view transaction)
    {
        std::array<char, 320> temporary{};
        if (!valid_token(transaction) || !path(kind, key, transaction, temporary))
            return revision_slots::IoResult::error;
        if (std::remove(temporary.data()) == 0) return revision_slots::IoResult::ok;
        return errno == ENOENT ? revision_slots::IoResult::missing : revision_slots::IoResult::error;
    }

    // Call only while no transaction is writing to this directory.
    revision_slots::IoResult cleanup_stages(std::size_t limit, std::size_t& removed)
    {
        using revision_slots::IoResult;
        removed = 0;
        if (!valid_ || !limit || limit > 128) return IoResult::error;
        while (removed < limit) {
            std::array<char, 320> filename{};
            const auto result = next_matching(filename, [](std::string_view name) { return stage_name(name); });
            if (result == IoResult::missing) return IoResult::ok;
            if (result != IoResult::ok || std::remove(filename.data()) != 0) return IoResult::error;
            ++removed;
        }
        return IoResult::ok;
    }

    // The caller must fully mark both revision slots and serialize all store operations.
    revision_slots::IoResult remove_unreferenced(const local_page_reachability::Set& reachable,
                                                  std::size_t limit, std::size_t& removed)
    {
        using revision_slots::IoResult;
        removed = 0;
        if (!valid_ || !limit || limit > 128) return IoResult::error;
        const auto unreferenced = [&](std::string_view name) {
            std::array<uint8_t, 32> key{};
            if (name.size() != 65 || (name[0] != 'i' && name[0] != 'p')) return false;
            const auto digit = [](char ch) -> int {
                if (ch >= '0' && ch <= '9') return ch - '0';
                if (ch >= 'a' && ch <= 'f') return ch - 'a' + 10;
                return -1;
            };
            for (std::size_t i = 0; i < key.size(); ++i) {
                const int high = digit(name[1 + i * 2]);
                const int low = digit(name[2 + i * 2]);
                if (high < 0 || low < 0) return false;
                key[i] = static_cast<uint8_t>((high << 4) | low);
            }
            return !reachable.contains(name[0], key);
        };
        while (removed < limit) {
            std::array<char, 320> filename{};
            const auto result = next_matching(filename, unreferenced);
            if (result == IoResult::missing) return IoResult::ok;
            if (result != IoResult::ok || std::remove(filename.data()) != 0) return IoResult::error;
            ++removed;
        }
        return IoResult::ok;
    }

private:
    static bool valid_token(std::string_view token)
    {
        if (token.size() != 32) return false;
        for (const char ch : token) if (!((ch >= '0' && ch <= '9') || (ch >= 'a' && ch <= 'f'))) return false;
        return true;
    }

    static bool stage_name(std::string_view name)
    {
        if (name.size() != stage_name_bytes || name.substr(0, 7) != ".stage-" || name[39] != '-' ||
            (name[40] != 'i' && name[40] != 'p') || !valid_token(name.substr(7, 32))) return false;
        for (const char ch : name.substr(41))
            if (!((ch >= '0' && ch <= '9') || (ch >= 'a' && ch <= 'f'))) return false;
        return true;
    }

    template <typename Predicate>
    revision_slots::IoResult next_matching(std::array<char, 320>& output, Predicate&& matches) const
    {
        using revision_slots::IoResult;
        std::array<char, 320> candidate{};
#if defined(_WIN32)
        struct _stat directory_info{};
        if (_stat(directory_.data(), &directory_info) != 0 || !(directory_info.st_mode & _S_IFDIR))
            return IoResult::error;
        const int length = std::snprintf(candidate.data(), candidate.size(), "%s/*", directory_.data());
        if (length <= 0 || static_cast<std::size_t>(length) >= candidate.size()) return IoResult::error;
        struct _finddata_t entry{};
        const auto handle = _findfirst(candidate.data(), &entry);
        if (handle == -1) return errno == ENOENT ? IoResult::missing : IoResult::error;
        bool found = false;
        bool failed = false;
        do {
            if (!(entry.attrib & _A_SUBDIR) && matches(entry.name)) {
                const int size = std::snprintf(output.data(), output.size(), "%s/%s", directory_.data(), entry.name);
                found = size > 0 && static_cast<std::size_t>(size) < output.size();
                failed = !found;
                break;
            }
            errno = 0;
        } while (_findnext(handle, &entry) == 0);
        if (!found && errno != 0 && errno != ENOENT) failed = true;
        if (_findclose(handle) != 0) failed = true;
#else
        auto* directory = opendir(directory_.data());
        if (!directory) return IoResult::error;
        bool found = false;
        bool failed = false;
        for (;;) {
            errno = 0;
            const auto* entry = readdir(directory);
            if (!entry) {
                if (errno) failed = true;
                break;
            }
            if (!matches(entry->d_name)) continue;
            const int size = std::snprintf(candidate.data(), candidate.size(), "%s/%s", directory_.data(),
                                           entry->d_name);
            if (size <= 0 || static_cast<std::size_t>(size) >= candidate.size()) {
                failed = true;
                break;
            }
            struct stat info{};
            if (stat(candidate.data(), &info) != 0) {
                failed = true;
                break;
            }
            if (!S_ISREG(info.st_mode)) continue;
            output = candidate;
            found = true;
            break;
        }
        if (closedir(directory) != 0) failed = true;
#endif
        return failed ? IoResult::error : found ? IoResult::ok : IoResult::missing;
    }

    bool path(char kind, const std::array<uint8_t, 32>& key, std::string_view transaction,
              std::array<char, 320>& output) const
    {
        if (!valid_ || (kind != 'p' && kind != 'i') || (!transaction.empty() && !valid_token(transaction)))
            return false;
        std::array<char, 65> hex{};
        constexpr char digits[] = "0123456789abcdef";
        for (std::size_t i = 0; i < key.size(); ++i) {
            hex[2 * i] = digits[key[i] >> 4];
            hex[2 * i + 1] = digits[key[i] & 15];
        }
        const int length = transaction.empty()
            ? std::snprintf(output.data(), output.size(), "%s/%c%s", directory_.data(), kind, hex.data())
            : std::snprintf(output.data(), output.size(), "%s/.stage-%.*s-%c%s", directory_.data(),
                            static_cast<int>(transaction.size()), transaction.data(), kind, hex.data());
        return length > 0 && static_cast<std::size_t>(length) < output.size();
    }

    revision_slots::IoResult read(char kind, const std::array<uint8_t, 32>& key, uint8_t* output,
                                   std::size_t capacity, std::size_t& size)
    {
        using revision_slots::IoResult;
        size = 0;
        std::array<char, 320> filename{};
        if (!path(kind, key, {}, filename) || (capacity && !output)) return IoResult::error;
        auto* file = std::fopen(filename.data(), "rb");
        if (!file) return errno == ENOENT ? IoResult::missing : IoResult::error;
        size = capacity ? std::fread(output, 1, capacity, file) : 0;
        bool failed = std::ferror(file);
        bool too_large = false;
        if (!failed && size == capacity) {
            too_large = std::fgetc(file) != EOF;
            failed = std::ferror(file);
        }
        if (std::fclose(file) != 0 || failed) return IoResult::error;
        return too_large ? IoResult::too_large : IoResult::ok;
    }

    static revision_slots::IoResult matches(const char* filename, const uint8_t* data, std::size_t size)
    {
        using revision_slots::IoResult;
        auto* file = std::fopen(filename, "rb");
        if (!file) return errno == ENOENT ? IoResult::missing : IoResult::error;
        std::array<uint8_t, 1024> buffer{};
        std::size_t offset = 0;
        bool equal = true;
        while (offset < size) {
            const auto part = std::min(buffer.size(), size - offset);
            if (std::fread(buffer.data(), 1, part, file) != part ||
                !std::equal(buffer.begin(), buffer.begin() + part, data + offset)) {
                equal = false;
                break;
            }
            offset += part;
        }
        if (equal && std::fgetc(file) != EOF) equal = false;
        const bool failed = std::ferror(file);
        if (std::fclose(file) != 0 || failed || !equal) return IoResult::error;
        return IoResult::ok;
    }

    revision_slots::IoResult put(char kind, const std::array<uint8_t, 32>& key, const uint8_t* data,
                                  std::size_t size, std::string_view transaction)
    {
        using revision_slots::IoResult;
        std::array<char, 320> target{}, temporary{};
        if (!data || !size || !valid_token(transaction) ||
            !path(kind, key, {}, target) || !path(kind, key, transaction, temporary)) return IoResult::error;
        const auto existing = matches(target.data(), data, size);
        if (existing != IoResult::missing) return existing;
#if defined(_WIN32)
        const int fd = _open(temporary.data(), _O_WRONLY | _O_CREAT | _O_EXCL | _O_BINARY, _S_IREAD | _S_IWRITE);
#else
        const int fd = open(temporary.data(), O_WRONLY | O_CREAT | O_EXCL, 0644);
#endif
        if (fd < 0) return errno == ENOSPC ? IoResult::no_space : IoResult::error;
#if defined(_WIN32)
        auto* file = _fdopen(fd, "wb");
#else
        auto* file = fdopen(fd, "wb");
#endif
        if (!file) {
#if defined(_WIN32)
            _close(fd);
#else
            close(fd);
#endif
            std::remove(temporary.data());
            return IoResult::error;
        }
        bool success = std::fwrite(data, 1, size, file) == size && std::fflush(file) == 0;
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
        if (success && std::rename(temporary.data(), target.data()) != 0) {
            cause = errno;
            success = false;
        }
        if (!success) {
            if (std::remove(temporary.data()) != 0) return IoResult::error;
            return cause == ENOSPC ? IoResult::no_space : IoResult::error;
        }
        return IoResult::ok;
    }

    std::array<char, 200> directory_{};
    bool valid_ = false;
};
}
