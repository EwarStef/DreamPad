#pragma once

#include <algorithm>
#include <array>
#include <cstddef>
#include <cstdint>
#include <cstdio>
#include <limits>
#include <string_view>

namespace local_page_activation {

constexpr std::size_t max_id_bytes = 256;
constexpr std::size_t queue_capacity = 16;

struct Identifier {
    std::array<char, max_id_bytes> bytes{};
    std::size_t size = 0;

    bool assign(std::string_view value)
    {
        if (value.empty() || value.size() > bytes.size()) return false;
        std::copy(value.begin(), value.end(), bytes.begin());
        size = value.size();
        return true;
    }

    std::string_view view() const { return {bytes.data(), size}; }
};

struct Event {
    uint64_t sequence = 0;
    uint64_t generation = 0;
    std::size_t profile_ordinal = 0;
    std::size_t page_index = 0;
    std::array<char, 32> nonce{};
    std::array<char, 32> revision{};
    std::array<char, 32> transfer{};
    Identifier profile;
    Identifier page;
};

enum class Result { ok, invalid, stale, full, exhausted, busy };

// All calls belong to the UI task; rendering and transport remain external.
class Coordinator {
public:
    Result connect(std::string_view nonce)
    {
        if (connected_ && count_) {
            authorized_ = false;
            ready_ = false;
            return Result::busy;
        }
        disconnect();
        if (!token(nonce) || nonce == "00000000000000000000000000000000" ||
            nonce == std::string_view(last_nonce_.data(), last_nonce_.size()))
            return Result::invalid;
        std::copy(nonce.begin(), nonce.end(), last_nonce_.begin());
        connected_ = true;
        sequence_ = 0;
        return Result::ok;
    }

    void disconnect()
    {
        connected_ = false;
        authorized_ = false;
        faulted_ = false;
        ready_ = false;
        head_ = 0;
        count_ = 0;
        displayed_sequence_ = 0;
    }

    Result authorize(std::string_view nonce, std::string_view revision, uint64_t generation,
                     std::string_view profile, std::size_t profile_ordinal)
    {
        ready_ = false;
        authorized_ = false;
        if (!matches(nonce) || !token(revision) || revision == std::string_view("00000000000000000000000000000000") ||
            !generation || !valid_id(profile) || profile_ordinal >= 4096 || faulted_)
            return Result::invalid;
        if (count_) return Result::busy;
        std::copy(revision.begin(), revision.end(), revision_.begin());
        generation_ = generation;
        profile_.assign(profile);
        profile_ordinal_ = profile_ordinal;
        authorized_ = true;
        displayed_sequence_ = 0;
        return Result::ok;
    }

    Result can_present(std::string_view nonce, std::string_view revision, uint64_t generation,
                       std::string_view profile, std::string_view page, std::size_t page_index)
    {
        if (!matches(nonce) || !authorized_ || faulted_ || revision != revision_view() ||
            generation != generation_ || profile != profile_.view() || !valid_id(page) || page_index >= 10000)
            return Result::stale;
        if (count_ == queue_capacity) {
            faulted_ = true;
            ready_ = false;
            return Result::full;
        }
        if (sequence_ == static_cast<uint64_t>(std::numeric_limits<int64_t>::max())) {
            faulted_ = true;
            ready_ = false;
            return Result::exhausted;
        }
        return Result::ok;
    }

    Result next_transfer(std::string_view nonce, std::string_view revision, uint64_t generation,
                         std::string_view profile, std::string_view page, std::size_t page_index,
                         std::array<char, 32>& output)
    {
        output.fill(0);
        const auto result = can_present(nonce, revision, generation, profile, page, page_index);
        if (result != Result::ok) return result;
        if (!make_transfer(sequence_ + 1, output)) {
            faulted_ = true;
            ready_ = false;
            return Result::invalid;
        }
        return Result::ok;
    }

    // Call only after a validated page has been successfully presented.
    Result presented(std::string_view nonce, std::string_view revision, uint64_t generation,
                     std::string_view profile, std::string_view page, std::size_t page_index)
    {
        const auto result = can_present(nonce, revision, generation, profile, page, page_index);
        if (result != Result::ok) { ready_ = false; return result; }
        Event& event = queue_[(head_ + count_) % queue_.size()];
        event.sequence = ++sequence_;
        event.generation = generation;
        event.profile_ordinal = profile_ordinal_;
        event.page_index = page_index;
        event.nonce = last_nonce_;
        event.revision = revision_;
        if (!make_transfer(event.sequence, event.transfer)) {
            faulted_ = true;
            ready_ = false;
            return Result::invalid;
        }
        event.profile.assign(profile);
        event.page.assign(page);
        ++count_;
        displayed_sequence_ = event.sequence;
        ready_ = false;
        return Result::ok;
    }

    const Event* pending() const { return count_ ? &queue_[head_] : nullptr; }

    Result acknowledge(std::string_view nonce, uint64_t sequence)
    {
        if (!matches(nonce) || !count_ || queue_[head_].sequence != sequence) return Result::stale;
        const Event& event = queue_[head_];
        const bool current = authorized_ && !faulted_ && event.sequence == displayed_sequence_ &&
            event.generation == generation_ && event.profile.view() == profile_.view() &&
            std::string_view(event.revision.data(), event.revision.size()) == revision_view();
        head_ = (head_ + 1) % queue_.size();
        --count_;
        ready_ = current && count_ == 0;
        return Result::ok;
    }

    bool actions_allowed(std::string_view nonce, std::string_view revision, uint64_t generation,
                         std::string_view profile, uint64_t sequence) const
    {
        return matches(nonce) && authorized_ && ready_ && !faulted_ && count_ == 0 &&
            revision == revision_view() && generation == generation_ && profile == profile_.view() &&
            sequence && sequence == displayed_sequence_;
    }

private:
    bool make_transfer(uint64_t sequence, std::array<char, 32>& output) const
    {
        std::array<char, 17> suffix{};
        const int length = std::snprintf(suffix.data(), suffix.size(), "%016llx",
                                         static_cast<unsigned long long>(sequence));
        if (length != 16) return false;
        std::copy_n(last_nonce_.begin(), 16, output.begin());
        std::copy_n(suffix.begin(), 16, output.begin() + 16);
        return true;
    }

    static bool valid_id(std::string_view value) { return !value.empty() && value.size() <= max_id_bytes; }
    static bool token(std::string_view value)
    {
        if (value.size() != 32) return false;
        for (char c : value)
            if (!((c >= '0' && c <= '9') || (c >= 'a' && c <= 'f'))) return false;
        return true;
    }
    bool matches(std::string_view nonce) const
    {
        return connected_ && nonce == std::string_view(last_nonce_.data(), last_nonce_.size());
    }
    std::string_view revision_view() const { return {revision_.data(), revision_.size()}; }

    std::array<Event, queue_capacity> queue_{};
    std::array<char, 32> last_nonce_{};
    std::array<char, 32> revision_{};
    Identifier profile_;
    std::size_t head_ = 0;
    std::size_t count_ = 0;
    std::size_t profile_ordinal_ = 0;
    uint64_t generation_ = 0;
    uint64_t sequence_ = 0;
    uint64_t displayed_sequence_ = 0;
    bool connected_ = false;
    bool authorized_ = false;
    bool ready_ = false;
    bool faulted_ = false;
};
}
