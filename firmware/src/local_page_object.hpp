#pragma once

#include "icon_crc32.hpp"
#include "profile_page_protocol.hpp"
#include "revision_slots.hpp"

#include <algorithm>
#include <array>
#include <cstddef>
#include <cstdint>
#include <cstdio>
#include <string_view>

namespace local_page_object {
constexpr std::size_t max_descriptor_bytes = 9 + 22 * (2 + 256);
constexpr std::size_t blob_bytes = 1024;
constexpr std::string_view nonce = "00000000000000000000000000000000";

// Backend reads complete objects. Hash provides start/update/finish and digest.
template <typename Backend, typename Hash>
class Loader {
public:
    Loader(Backend& backend, uint8_t* scratch, std::size_t scratch_size)
        : backend_(backend), scratch_(scratch), scratch_size_(scratch_size) {}

    revision_slots::Validation load(const std::array<uint8_t, 32>& key, ProfilePageProtocol& page)
    {
        using revision_slots::IoResult;
        using revision_slots::Validation;
        const auto fail = [&page](Validation result) { page.abort(); return result; };
        std::size_t size = 0;
        const auto io = backend_.read_page(key, descriptor_.data(), descriptor_.size(), size);
        if (io == IoResult::missing || io == IoResult::too_large) return fail(Validation::invalid);
        if (io != IoResult::ok) return fail(Validation::error);
        if (size < 9 || size > descriptor_.size() ||
            std::string_view(reinterpret_cast<const char*>(descriptor_.data()), 8) != "DPPAGE01") {
            return fail(Validation::invalid);
        }
        const auto count = descriptor_[8];
        if (count < 2 || count > 22 || !scratch_ || scratch_size_ < ProfilePageProtocol::icon_bytes)
            return fail(Validation::invalid);
        Hash page_hash;
        if (!page_hash.start()) return fail(Validation::error);
        std::size_t offset = 9;
        for (std::size_t i = 0; i < count; ++i) {
            if (size - offset < 2) return fail(Validation::invalid);
            const auto length = std::size_t(descriptor_[offset]) | (std::size_t(descriptor_[offset + 1]) << 8);
            offset += 2;
            if (!length || length > 256 || size - offset < length) return fail(Validation::invalid);
            const std::string_view frame(reinterpret_cast<const char*>(descriptor_.data() + offset), length);
            offset += length;
            if (frame.back() != '\n' || frame.find('\n') != length - 1 ||
                (i == 0 && !frame.starts_with("DREAMPAD/1 PAGE_BEGIN ")) ||
                (i + 1 == count && !frame.starts_with("DREAMPAD/1 PAGE_COMMIT ")) ||
                (i > 0 && i + 1 < count && !frame.starts_with("DREAMPAD/1 TILE ") &&
                 !frame.starts_with("DREAMPAD/1 ICON_TILE "))) return fail(Validation::invalid);
            const auto hashed = hash_frame(page_hash, frame, nullptr, 0);
            if (hashed != Validation::valid) return fail(hashed);
            const auto result = page.consume(frame.substr(0, length - 1), nonce);
            if ((i == 0 && result.type != ProfilePageProtocol::Type::begin) ||
                (i + 1 == count && result.type != ProfilePageProtocol::Type::commit) ||
                (i > 0 && i + 1 < count && result.type != ProfilePageProtocol::Type::tile &&
                 result.type != ProfilePageProtocol::Type::reference)) return fail(Validation::invalid);
            if (result.type != ProfilePageProtocol::Type::reference) continue;
            const auto slot = result.slot;
            const auto icon_size = page.current_icon_bytes();
            std::size_t icon_read = 0;
            const auto icon_io = backend_.read_icon(page.digest(slot), scratch_, scratch_size_, icon_read);
            if (icon_io == IoResult::missing || icon_io == IoResult::too_large) return fail(Validation::invalid);
            if (icon_io != IoResult::ok) return fail(Validation::error);
            IconCache::Digest actual{};
            if (icon_read != icon_size || icon_crc32(scratch_, icon_read) != page.expected_crc(slot))
                return fail(Validation::invalid);
            if (!Hash::digest(scratch_, icon_read, actual)) return fail(Validation::error);
            if (actual != page.digest(slot)) return fail(Validation::invalid);
            page.use_cached_icon(slot, scratch_);
            for (std::size_t position = 0; position < icon_read; position += blob_bytes) {
                const auto bytes = std::min(blob_bytes, icon_read - position);
                char blob[180];
                const int written = std::snprintf(blob, sizeof(blob),
                    "DREAMPAD/1 ICON_BLOB %.*s %.*s %u %u %u\n",
                    static_cast<int>(nonce.size()), nonce.data(), static_cast<int>(nonce.size()), nonce.data(),
                    static_cast<unsigned>(slot), static_cast<unsigned>(position), static_cast<unsigned>(bytes));
                if (written <= 0 || static_cast<std::size_t>(written) >= sizeof(blob) ||
                    hash_frame(page_hash, std::string_view(blob, static_cast<std::size_t>(written)),
                               scratch_ + position, bytes) != Validation::valid) return fail(Validation::error);
            }
        }
        if (offset != size || page.active()) return fail(Validation::invalid);
        std::array<uint8_t, 32> actual{};
        if (!page_hash.finish(actual)) return fail(Validation::error);
        return actual == key ? Validation::valid : fail(Validation::invalid);
    }

    revision_slots::Validation validate_page(
        const std::array<uint8_t, 32>& key, std::size_t index, std::size_t count)
    {
        ProfilePageProtocol page(icon_buffer_, icon_buffer_size_,
            icon_buffer_ ? ProfilePageProtocol::IconMode::render : ProfilePageProtocol::IconMode::verify_only);
        const auto result = load(key, page);
        if (result != revision_slots::Validation::valid) return result;
        return page.page_index() == index && page.page_count() == count
            ? revision_slots::Validation::valid : revision_slots::Validation::invalid;
    }

    void set_icon_buffer(uint8_t* buffer, std::size_t size)
    {
        icon_buffer_ = buffer;
        icon_buffer_size_ = size;
    }

private:
    static revision_slots::Validation hash_frame(
        Hash& hash, std::string_view frame, const uint8_t* payload, std::size_t size)
    {
        using revision_slots::Validation;
        constexpr std::string_view prefix = "DREAMPAD/1 ";
        if (!frame.starts_with(prefix) || frame.empty() || frame.back() != '\n') return Validation::invalid;
        const auto end_command = frame.find(' ', prefix.size());
        if (end_command == std::string_view::npos || end_command == prefix.size()) return Validation::invalid;
        const auto token = end_command + 1;
        if (frame.size() < token + 66 || frame.substr(token, 32) != nonce || frame[token + 32] != ' ' ||
            frame.substr(token + 33, 32) != nonce) return Validation::invalid;
        const auto suffix = frame.substr(token + 65);
        if (suffix.empty() || (suffix.front() != ' ' && suffix != "\n")) return Validation::invalid;
        const auto head = frame.substr(0, end_command);
        const uint32_t length = static_cast<uint32_t>(head.size() + 2 + suffix.size() + size);
        const std::array<uint8_t, 4> big_endian = {
            static_cast<uint8_t>(length >> 24), static_cast<uint8_t>(length >> 16),
            static_cast<uint8_t>(length >> 8), static_cast<uint8_t>(length)
        };
        constexpr uint8_t spaces[2] = {' ', ' '};
        const bool ok = hash.update(big_endian.data(), big_endian.size()) &&
            hash.update(reinterpret_cast<const uint8_t*>(head.data()), head.size()) &&
            hash.update(spaces, sizeof(spaces)) &&
            hash.update(reinterpret_cast<const uint8_t*>(suffix.data()), suffix.size()) &&
            (!size || hash.update(payload, size));
        return ok ? Validation::valid : Validation::error;
    }

    Backend& backend_;
    uint8_t* scratch_;
    std::size_t scratch_size_;
    uint8_t* icon_buffer_ = nullptr;
    std::size_t icon_buffer_size_ = 0;
    std::array<uint8_t, max_descriptor_bytes> descriptor_{};
};

template <typename Backend, typename Hash>
class IncomingVerifier {
public:
    IncomingVerifier(Backend& backend, uint8_t* scratch, std::size_t scratch_size,
                     uint8_t* icons, std::size_t icons_size)
        : backend_(backend), scratch_(scratch), scratch_size_(scratch_size), icons_(icons), icons_size_(icons_size) {}

    revision_slots::Validation validate(const std::array<uint8_t, 32>& key, const uint8_t* data, std::size_t size)
    {
        struct Overlay {
            Backend& backend;
            const std::array<uint8_t, 32>& key;
            const uint8_t* data;
            std::size_t size;
            revision_slots::IoResult read_page(const std::array<uint8_t, 32>& requested, uint8_t* output,
                                               std::size_t capacity, std::size_t& actual)
            {
                if (requested != key) return revision_slots::IoResult::missing;
                actual = size;
                if (size > capacity) return revision_slots::IoResult::too_large;
                if (size && !data) return revision_slots::IoResult::error;
                if (size) std::copy_n(data, size, output);
                return revision_slots::IoResult::ok;
            }
            revision_slots::IoResult read_icon(const std::array<uint8_t, 32>& requested, uint8_t* output,
                                               std::size_t capacity, std::size_t& actual)
            {
                return backend.read_icon(requested, output, capacity, actual);
            }
        } overlay{backend_, key, data, size};
        Loader<Overlay, Hash> loader(overlay, scratch_, scratch_size_);
        ProfilePageProtocol page(icons_, icons_size_,
            icons_ ? ProfilePageProtocol::IconMode::render : ProfilePageProtocol::IconMode::verify_only);
        return loader.load(key, page);
    }

private:
    Backend& backend_;
    uint8_t* scratch_;
    std::size_t scratch_size_;
    uint8_t* icons_;
    std::size_t icons_size_;
};
}
