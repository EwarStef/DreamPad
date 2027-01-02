#include "local_page_hash.hpp"
#include "local_page_reader.hpp"
#include "local_snapshot_store.hpp"
#include "local_snapshot_sync.hpp"
#include "local_page_manifest.hpp"
#include "local_page_object.hpp"
#include "page_cache.hpp"

#include <algorithm>
#include <array>
#include <cstdint>
#include <iostream>
#include <memory>
#include <vector>
#if defined(_WIN32)
#include <fcntl.h>
#include <io.h>
#endif

namespace {
uint32_t read32()
{
    std::array<uint8_t, 4> bytes{};
    std::cin.read(reinterpret_cast<char*>(bytes.data()), bytes.size());
    return uint32_t(bytes[0]) | (uint32_t(bytes[1]) << 8) | (uint32_t(bytes[2]) << 16) | (uint32_t(bytes[3]) << 24);
}
struct Icon {
    std::array<uint8_t, 32> key{};
    std::vector<uint8_t> data;
};
struct Backend {
    std::array<uint8_t, 32> key{};
    std::vector<uint8_t> descriptor;
    std::vector<Icon> icons;
    revision_slots::IoResult copy(const std::vector<uint8_t>& input, uint8_t* output,
                                  std::size_t capacity, std::size_t& size)
    {
        size = input.size();
        if (size > capacity) return revision_slots::IoResult::too_large;
        std::copy(input.begin(), input.end(), output);
        return revision_slots::IoResult::ok;
    }
    revision_slots::IoResult read_page(const std::array<uint8_t, 32>& requested, uint8_t* output,
                                       std::size_t capacity, std::size_t& size)
    {
        return requested == key ? copy(descriptor, output, capacity, size) : revision_slots::IoResult::missing;
    }
    revision_slots::IoResult read_icon(const std::array<uint8_t, 32>& requested, uint8_t* output,
                                       std::size_t capacity, std::size_t& size)
    {
        for (const auto& icon : icons) if (icon.key == requested) return copy(icon.data, output, capacity, size);
        return revision_slots::IoResult::missing;
    }
};

bool exercise_sync(local_snapshot_store::Store<LocalPageHash>& store, const Backend& backend,
                   const std::vector<uint8_t>& manifest)
{
    using local_snapshot_sync::Kind;
    using local_snapshot_sync::Status;
    constexpr std::string_view nonce = "aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa";
    constexpr std::string_view stale = "bbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbb";
    constexpr std::string_view txn = "11111111111111111111111111111111";
    std::vector<uint8_t> buffer(local_page_manifest::max_bytes);
    local_snapshot_sync::Session<local_snapshot_store::Store<LocalPageHash>, LocalPageHash>
        session(store, buffer.data(), buffer.size());
    if (!session.reset(nonce) || backend.icons.empty() ||
        session.query(stale, Kind::page, backend.key) != Status::session_error ||
        session.query(nonce, Kind::page, backend.key) != Status::missing) return false;
    uint64_t generation = 0;
    const auto& icon = backend.icons.front();
    if (session.begin(nonce, txn, Kind::icon, icon.key, icon.data.size()) != Status::ready ||
        session.append(nonce, txn, 1, icon.data.data(), 1) != Status::order_error ||
        session.append(stale, txn, 0, icon.data.data(), 1) != Status::session_error ||
        session.finish(nonce, txn, generation) != Status::order_error ||
        session.abort(nonce, txn) != Status::ready ||
        session.query(nonce, Kind::icon, icon.key) != Status::missing) return false;

    auto transfer = [&](Kind kind, const std::array<uint8_t, 32>& key, const std::vector<uint8_t>& data,
                        Status expected) {
        if (session.begin(nonce, txn, kind, key, data.size()) != Status::ready) return false;
        for (std::size_t offset = 0; offset < data.size();) {
            const auto part = std::min<std::size_t>(137, data.size() - offset);
            if (session.append(nonce, txn, offset, data.data() + offset, part) != Status::ready) return false;
            offset += part;
        }
        return session.finish(nonce, txn, generation) == expected;
    };
    if (!transfer(Kind::page, backend.key, backend.descriptor, Status::io_error)) return false;
    for (const auto& entry : backend.icons) {
        if (!transfer(Kind::icon, entry.key, entry.data, Status::stored) ||
            session.query(nonce, Kind::icon, entry.key) != Status::present) return false;
    }
    if (!transfer(Kind::page, backend.key, backend.descriptor, Status::stored) ||
        session.query(nonce, Kind::page, backend.key) != Status::present) return false;
    std::array<uint8_t, 32> manifest_key{};
    if (!LocalPageHash::digest(manifest.data(), manifest.size(), manifest_key) ||
        !transfer(Kind::manifest, manifest_key, manifest, Status::published) || generation != 1 ||
        !transfer(Kind::manifest, manifest_key, manifest, Status::published) || generation != 1) return false;
    std::array<uint8_t, 16> revision{};
    std::copy_n(manifest.data() + 8, revision.size(), revision.begin());
    std::vector<uint8_t> pixels(ProfilePageProtocol::icon_buffer_bytes);
    ProfilePageProtocol page(pixels.data(), pixels.size());
    local_page_reader::Reader reader(store);
    local_snapshot_store::IndexedPage identity;
    if (session.begin(nonce, txn, Kind::page, backend.key, backend.descriptor.size()) != Status::ready ||
        session.append(nonce, txn, 0, backend.descriptor.data(), 1) != Status::ready ||
        reader.load(0, 0, 1, revision, page, identity) != revision_slots::Result::ok ||
        identity.profile_id != "profile" ||
        session.append(nonce, txn, 1, backend.descriptor.data() + 1, backend.descriptor.size() - 1) != Status::ready ||
        session.finish(nonce, txn, generation) != Status::stored ||
        reader.load(0, 0, 1, revision, page, identity) != revision_slots::Result::ok) return false;
    if (session.begin(nonce, txn, Kind::page, backend.key, backend.descriptor.size()) != Status::ready ||
        !session.reset(stale) || session.finish(nonce, txn, generation) != Status::session_error ||
        session.finish(stale, txn, generation) != Status::invalid) return false;
    return true;
}
}

int main(int argc, char** argv)
{
#if defined(_WIN32)
    if (_setmode(_fileno(stdin), _O_BINARY) == -1) return 2;
#endif
    Backend backend;
    std::cin.read(reinterpret_cast<char*>(backend.key.data()), backend.key.size());
    backend.descriptor.resize(read32());
    std::cin.read(reinterpret_cast<char*>(backend.descriptor.data()), backend.descriptor.size());
    const uint32_t count = read32();
    if (count > 20) return 2;
    for (uint32_t i = 0; i < count; ++i) {
        Icon icon;
        std::cin.read(reinterpret_cast<char*>(icon.key.data()), icon.key.size());
        icon.data.resize(read32());
        std::cin.read(reinterpret_cast<char*>(icon.data.data()), icon.data.size());
        backend.icons.push_back(std::move(icon));
    }
    std::vector<uint8_t> manifest(read32());
    std::cin.read(reinterpret_cast<char*>(manifest.data()), manifest.size());
    if (!std::cin) return 2;
    std::vector<uint8_t> scratch(ProfilePageProtocol::icon_bytes);
    std::vector<uint8_t> icons(ProfilePageProtocol::icon_buffer_bytes);
    if (argc == 2 || argc == 3) {
        using revision_slots::IoResult;
        const bool sync_test = argc == 3 && std::string_view(argv[2]) == "sync";
        auto store = std::make_unique<local_snapshot_store::Store<LocalPageHash>>(
            argv[1], scratch.data(), scratch.size(), sync_test ? nullptr : icons.data(),
            sync_test ? 0 : icons.size());
        if (argc == 3 && std::string_view(argv[2]) == "sync") {
            if (!exercise_sync(*store, backend, manifest)) return 19;
            std::cout << 'S';
            return 0;
        }
        constexpr std::string_view transaction = "11111111111111111111111111111111";
        const bool multiple_profiles = argc == 3 && std::string_view(argv[2]) == "index";
        if (store->has_page(backend.key) != local_snapshot_store::Presence::missing) return 15;
        if (argc == 3 && !multiple_profiles) {
            if (std::string_view(argv[2]) != "recover") return 13;
            for (const auto& icon : backend.icons) {
                if (store->discard_stage('i', icon.key, transaction) != IoResult::ok ||
                    store->discard_stage('i', icon.key, transaction) != IoResult::missing) return 14;
            }
        }
        if (!backend.icons.empty() && store->put_page(backend.key, backend.descriptor.data(),
                backend.descriptor.size(), transaction) != IoResult::error) return 3;
        for (const auto& icon : backend.icons) {
            if (argc != 3 && store->has_icon(icon.key) != local_snapshot_store::Presence::missing) return 16;
            if (store->put_icon(icon.key, icon.data.data(), icon.data.size(), transaction) != IoResult::ok ||
                store->put_icon(icon.key, icon.data.data(), icon.data.size(), transaction) != IoResult::ok) return 4;
            if (store->has_icon(icon.key) != local_snapshot_store::Presence::present) return 17;
            auto damaged = icon.data;
            damaged[0] ^= 1;
            if (store->put_icon(icon.key, damaged.data(), damaged.size(), transaction) != IoResult::error) return 5;
        }
        if (store->put_page(backend.key, backend.descriptor.data(), backend.descriptor.size(), transaction)
                != IoResult::ok ||
            store->put_page(backend.key, backend.descriptor.data(), backend.descriptor.size(), transaction)
                != IoResult::ok) return 6;
        if (store->has_page(backend.key) != local_snapshot_store::Presence::present) return 18;
        auto damaged = backend.descriptor;
        damaged.back() ^= 1;
        if (store->put_page(backend.key, damaged.data(), damaged.size(), transaction) != IoResult::error)
            return 7;
        uint64_t generation = 0;
        if (store->publish(manifest.data(), manifest.size(), generation) != revision_slots::Result::ok ||
            generation != 1) return 8;
        auto invalid_manifest = manifest;
        invalid_manifest.back() ^= 1;
        if (store->publish(invalid_manifest.data(), invalid_manifest.size(), generation)
            != revision_slots::Result::invalid) return 9;
        store = std::make_unique<local_snapshot_store::Store<LocalPageHash>>(
            argv[1], scratch.data(), scratch.size(), icons.data(), icons.size());
        std::vector<uint8_t> restored(manifest.size());
        std::size_t restored_size = 0;
        if (store->load_manifest(restored.data(), restored.size(), restored_size, generation)
                != revision_slots::Result::ok ||
            generation != 1 || restored_size != manifest.size() || restored != manifest) return 10;
        ProfilePageProtocol page(icons.data(), icons.size());
        if (store->load_page("profile", "missing", restored.data(), restored.size(), page, generation)
                != revision_slots::Result::not_found || generation != 0) return 11;
        if (store->load_page("profile", "page", scratch.data(), scratch.size(), page, generation)
                != revision_slots::Result::invalid ||
            store->load_page("profile", "page", icons.data(), icons.size(), page, generation)
                != revision_slots::Result::invalid || generation != 0) return 24;
        std::vector<uint8_t> shared(ProfilePageProtocol::icon_buffer_bytes);
        ProfilePageProtocol shared_page(shared.data(), shared.size());
        if (store->load_page("profile", "page", shared.data(), shared.size(), shared_page, generation)
            != revision_slots::Result::invalid) return 25;
        if (store->load_page("profile", "page", restored.data(), restored.size(), page, generation)
                != revision_slots::Result::ok || generation != 1 || page.page_index() != 0 ||
            page.page_count() != 1) return 12;
        std::array<uint8_t, 16> revision{};
        std::copy_n(manifest.data() + 8, revision.size(), revision.begin());
        auto wrong_revision = revision;
        wrong_revision[0] ^= 1;
        if (store->open_snapshot(shared.data(), shared.size(), generation) != revision_slots::Result::ok ||
            store->load_cached_page("profile", "page", generation, revision, shared_page)
                != revision_slots::Result::invalid) return 26;
        local_snapshot_store::IndexedPage overlapping_identity;
        if (store->load_cached_index(0, 0, generation, revision, shared_page, overlapping_identity)
            != revision_slots::Result::invalid) return 27;
        if (store->open_snapshot(scratch.data(), scratch.size(), generation) != revision_slots::Result::invalid ||
            store->open_snapshot(scratch.data() + 1, scratch.size() - 1, generation) !=
                revision_slots::Result::invalid ||
            store->open_snapshot(icons.data(), icons.size(), generation) != revision_slots::Result::invalid ||
            store->open_snapshot(icons.data() + 1, icons.size() - 1, generation) != revision_slots::Result::invalid)
            return 23;
        if (store->load_cached_page("profile", "page", 1, revision, page) != revision_slots::Result::stale ||
            store->open_snapshot(restored.data(), restored.size(), generation) != revision_slots::Result::ok ||
            generation != 1 ||
            store->load_cached_page("profile", "page", 2, revision, page) != revision_slots::Result::stale ||
            store->load_cached_page("profile", "page", 1, wrong_revision, page) != revision_slots::Result::stale ||
            store->load_cached_page("profile", "missing", 1, revision, page) != revision_slots::Result::not_found ||
            store->load_cached_page("profile", "page", 1, revision, page) != revision_slots::Result::ok) return 20;
        local_snapshot_store::IndexedPage identity;
        if (store->load_cached_index(0, 0, 1, revision, page, identity) != revision_slots::Result::ok ||
            identity.profile_id != "profile" || identity.page_id != "page" || identity.page_count != 1 ||
            identity.key != backend.key ||
            store->load_cached_index(1, 0, 1, revision, page, identity) !=
                (multiple_profiles ? revision_slots::Result::ok : revision_slots::Result::not_found) ||
            (multiple_profiles && (identity.profile_id != "\xc5\xbc" || identity.page_id != "page-z")) ||
            store->load_cached_index(0, 1, 1, revision, page, identity) != revision_slots::Result::not_found ||
            store->load_cached_index(0, 0, 2, revision, page, identity) != revision_slots::Result::stale ||
            store->load_cached_index(0, 0, 1, wrong_revision, page, identity) != revision_slots::Result::stale)
            return 22;
        if (store->load_manifest(restored.data(), restored.size(), restored_size, generation)
                != revision_slots::Result::ok ||
            store->load_cached_page("profile", "page", 1, revision, page) != revision_slots::Result::stale)
            return 28;
        if (store->open_snapshot(restored.data(), restored.size(), generation) != revision_slots::Result::ok)
            return 29;
        if (store->publish(manifest.data(), manifest.size(), generation) != revision_slots::Result::ok ||
            generation != 1 ||
            store->load_cached_page("profile", "page", 1, revision, page) != revision_slots::Result::stale) return 21;
        std::fill(shared.begin(), shared.end(), 0x5a);
        local_page_reader::Reader overlapping_reader(*store, shared.data() + 1, shared.size() - 1);
        if (overlapping_reader.load(0, 0, 1, revision, shared_page, identity) != revision_slots::Result::invalid ||
            !std::all_of(shared.begin(), shared.end(), [](uint8_t value) { return value == 0x5a; }))
            return 31;
        local_page_reader::Reader reader(*store, restored.data(), restored.size());
        if (reader.load(0, 0, 1, revision, page, identity) != revision_slots::Result::ok ||
            identity.profile_id != "profile" || identity.page_id != "page" ||
            reader.load(0, 0, 1, wrong_revision, page, identity) != revision_slots::Result::stale ||
            reader.load(0, 0, 2, revision, page, identity) != revision_slots::Result::stale ||
            reader.load(0, 1, 1, revision, page, identity) != revision_slots::Result::not_found)
            return 30;
        auto compact_store = std::make_unique<local_snapshot_store::Store<LocalPageHash>>(
            argv[1], scratch.data(), scratch.size(), nullptr, 0);
        local_page_reader::Reader compact_reader(*compact_store);
        if (compact_reader.load(0, 0, 1, revision, page, identity) != revision_slots::Result::ok ||
            identity.profile_id != "profile" || identity.page_id != "page" ||
            !page.icon(0) ||
            compact_store->has_page(backend.key) != local_snapshot_store::Presence::present)
            return 32;
        auto* borrowed = const_cast<uint8_t*>(
            reinterpret_cast<const uint8_t*>(identity.profile_id.data()));
        ProfilePageProtocol borrowed_page(borrowed, identity.profile_id.size());
        if (compact_store->open_snapshot_borrowed(generation, &borrowed_page) != revision_slots::Result::invalid ||
            compact_reader.load(0, 0, 1, revision, page, identity) != revision_slots::Result::ok)
            return 33;
        if (compact_store->load_manifest(borrowed, identity.profile_id.size(), restored_size, generation)
                != revision_slots::Result::invalid ||
            compact_reader.load(0, 0, 1, revision, page, identity) != revision_slots::Result::ok ||
            compact_store->publish(borrowed, identity.profile_id.size(), generation)
                != revision_slots::Result::invalid ||
            compact_reader.load(0, 0, 1, revision, page, identity) != revision_slots::Result::ok)
            return 39;
        if (compact_store->load_manifest(restored.data(), restored.size(), restored_size, generation)
                != revision_slots::Result::ok ||
            compact_store->load_cached_index(0, 0, 1, revision, page, identity) != revision_slots::Result::stale ||
            compact_reader.load(0, 0, 1, revision, page, identity) != revision_slots::Result::ok)
            return 34;
        std::array<local_page_reachability::Cell, 32> cells{};
        local_page_reachability::Set reachable(cells.data(), cells.size());
        if (!reachable.clear() || compact_store->mark_reachable(reachable) != revision_slots::Result::ok ||
            !reachable.contains('p', backend.key) ||
            compact_store->load_cached_index(0, 0, 1, revision, page, identity) != revision_slots::Result::stale ||
            compact_reader.load(0, 0, 1, revision, page, identity) != revision_slots::Result::ok ||
            compact_store->publish(manifest.data(), manifest.size(), generation) != revision_slots::Result::ok ||
            compact_store->load_cached_index(0, 0, 1, revision, page, identity) != revision_slots::Result::stale ||
            compact_reader.load(0, 0, 1, revision, page, identity) != revision_slots::Result::ok)
            return 35;
        ProfilePageProtocol verification_page(nullptr, 0, ProfilePageProtocol::IconMode::verify_only);
        PageCache page_cache;
        if (compact_reader.load(0, 0, 1, revision, verification_page, identity) != revision_slots::Result::invalid ||
            page_cache.remember_local(std::string(64, 'a'), verification_page))
            return 36;
        std::cout << 'V';
        return 0;
    }
    local_page_object::Loader<Backend, LocalPageHash> loader(backend, scratch.data(), scratch.size());
    loader.set_icon_buffer(icons.data(), icons.size());
    revision_slots::Validation result;
    if (manifest.empty()) {
        ProfilePageProtocol page(icons.data(), icons.size());
        result = loader.load(backend.key, page);
    } else {
        local_page_manifest::Validator validator(loader);
        result = validator.validate(manifest.data(), manifest.size());
        loader.set_icon_buffer(nullptr, 0);
        if (validator.validate(manifest.data(), manifest.size()) != result) return 37;
        ProfilePageProtocol verification_page(nullptr, 0, ProfilePageProtocol::IconMode::verify_only);
        const auto verified = loader.load(backend.key, verification_page);
        if (verified == revision_slots::Validation::valid && verification_page.icon(0) != nullptr) return 38;
    }
    std::cout << (result == revision_slots::Validation::valid ? 'V' :
                  result == revision_slots::Validation::invalid ? 'I' : 'E');
}
