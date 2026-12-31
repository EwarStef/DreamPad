#include "../src/seed_once_drbg.hpp"

#include <algorithm>
#include <array>

namespace {
struct FakeSource {
    bool fail = false;
    unsigned int calls = 0;
    std::size_t requested = 0;
};

int fake_entropy(void* context, unsigned char* output, std::size_t size)
{
    // Deterministic test input, not suitable for real keys.
    auto& source = *static_cast<FakeSource*>(context);
    ++source.calls;
    source.requested = size;
    std::fill_n(output, size, 0x42);
    return source.fail ? -1 : 0;
}

struct ReentrantSource {
    SeedOnceDrbg* drbg;
    bool seed_rejected = false;
    bool generation_rejected = false;
};

int reentrant_entropy(void* context, unsigned char* output, std::size_t size)
{
    auto& source = *static_cast<ReentrantSource*>(context);
    FakeSource nested;
    source.seed_rejected = source.drbg->seed(fake_entropy, &nested).status == SeedOnceDrbg::Status::invalid_state;
    std::array<unsigned char, 32> generated;
    generated.fill(0xa5);
    source.generation_rejected =
        source.drbg->generate(generated.data(), generated.size()).status == SeedOnceDrbg::Status::invalid_state &&
        std::all_of(generated.begin(), generated.end(), [](unsigned char byte) { return byte == 0; });
    std::fill_n(output, size, 0x42);
    return 0;
}

bool all_zero(const std::array<unsigned char, 32>& output)
{
    return std::all_of(output.begin(), output.end(), [](unsigned char byte) { return byte == 0; });
}

bool failed_seed_never_produces_output()
{
    SeedOnceDrbg drbg;
    std::array<unsigned char, 32> output;
    output.fill(0xa5);
    if (drbg.generate(output.data(), output.size()).status != SeedOnceDrbg::Status::invalid_state ||
        !all_zero(output)) return false;
    FakeSource source{true};
    const auto result = drbg.seed(fake_entropy, &source);
    if (result.status != SeedOnceDrbg::Status::cryptographic_failure ||
        result.mbedtls_error != MBEDTLS_ERR_CTR_DRBG_ENTROPY_SOURCE_FAILED ||
        source.calls != 1 || source.requested != MBEDTLS_CTR_DRBG_KEYSIZE * 3 / 2) return false;
    output.fill(0xa5);
    return drbg.generate(output.data(), output.size()).status == SeedOnceDrbg::Status::invalid_state &&
        all_zero(output) && drbg.seed(fake_entropy, &source).status == SeedOnceDrbg::Status::invalid_state;
}

bool automatic_reseed_cannot_access_closed_source()
{
    SeedOnceDrbg drbg;
    FakeSource source;
    if (drbg.seed(fake_entropy, &source).status != SeedOnceDrbg::Status::ok ||
        source.calls != 1 || source.requested != MBEDTLS_CTR_DRBG_KEYSIZE * 3 / 2) return false;
    const auto seed_calls = source.calls;
    std::array<unsigned char, 32> output{};
    for (unsigned int i = 0; i < MBEDTLS_CTR_DRBG_RESEED_INTERVAL; ++i) {
        if (drbg.generate(output.data(), 1).status != SeedOnceDrbg::Status::ok) return false;
    }
    output.fill(0xa5);
    const auto result = drbg.generate(output.data(), output.size());
    if (result.status != SeedOnceDrbg::Status::cryptographic_failure ||
        result.mbedtls_error != MBEDTLS_ERR_CTR_DRBG_ENTROPY_SOURCE_FAILED ||
        !all_zero(output) || source.calls != seed_calls) return false;
    output.fill(0xa5);
    return drbg.generate(output.data(), output.size()).status == SeedOnceDrbg::Status::invalid_state &&
        all_zero(output) && source.calls == seed_calls;
}

bool invalid_arguments_are_reported()
{
    SeedOnceDrbg drbg;
    if (drbg.generate(nullptr, 1).status != SeedOnceDrbg::Status::invalid_argument ||
        drbg.seed(nullptr, nullptr).status != SeedOnceDrbg::Status::invalid_argument) return false;
    FakeSource source;
    return drbg.seed(fake_entropy, &source).status == SeedOnceDrbg::Status::invalid_state;
}

bool generation_error_invalidates_context()
{
    SeedOnceDrbg drbg;
    FakeSource source;
    if (drbg.seed(fake_entropy, &source).status != SeedOnceDrbg::Status::ok) return false;
    std::array<unsigned char, MBEDTLS_CTR_DRBG_MAX_REQUEST + 1> output;
    output.fill(0xa5);
    const auto result = drbg.generate(output.data(), output.size());
    if (result.status != SeedOnceDrbg::Status::cryptographic_failure ||
        result.mbedtls_error != MBEDTLS_ERR_CTR_DRBG_REQUEST_TOO_BIG ||
        !std::all_of(output.begin(), output.end(), [](unsigned char byte) { return byte == 0; })) return false;
    return drbg.generate(output.data(), 1).status == SeedOnceDrbg::Status::invalid_state;
}

bool reentrant_operations_are_rejected()
{
    SeedOnceDrbg drbg;
    ReentrantSource source{&drbg};
    return drbg.seed(reentrant_entropy, &source).status == SeedOnceDrbg::Status::ok &&
        source.seed_rejected && source.generation_rejected;
}

bool rng_callback_fails_closed_and_propagates_errors()
{
    SeedOnceDrbg drbg;
    std::array<unsigned char, 32> output;
    output.fill(0xa5);
    if (SeedOnceDrbg::rng_callback(nullptr, output.data(), output.size()) !=
            MBEDTLS_ERR_CTR_DRBG_ENTROPY_SOURCE_FAILED || !all_zero(output)) return false;
    output.fill(0xa5);
    if (SeedOnceDrbg::rng_callback(&drbg, output.data(), output.size()) !=
            MBEDTLS_ERR_CTR_DRBG_ENTROPY_SOURCE_FAILED || !all_zero(output)) return false;
    FakeSource source;
    if (drbg.seed(fake_entropy, &source).status != SeedOnceDrbg::Status::ok ||
        SeedOnceDrbg::rng_callback(&drbg, output.data(), output.size()) != 0) return false;
    std::array<unsigned char, MBEDTLS_CTR_DRBG_MAX_REQUEST + 1> oversized;
    oversized.fill(0xa5);
    if (SeedOnceDrbg::rng_callback(&drbg, oversized.data(), oversized.size()) !=
            MBEDTLS_ERR_CTR_DRBG_REQUEST_TOO_BIG ||
        !std::all_of(oversized.begin(), oversized.end(), [](unsigned char byte) { return byte == 0; })) {
        return false;
    }
    output.fill(0xa5);
    return SeedOnceDrbg::rng_callback(&drbg, output.data(), output.size()) ==
        MBEDTLS_ERR_CTR_DRBG_ENTROPY_SOURCE_FAILED && all_zero(output);
}
}

extern "C" bool run_seed_once_drbg_tests()
{
    return failed_seed_never_produces_output() &&
        automatic_reseed_cannot_access_closed_source() && invalid_arguments_are_reported() &&
        generation_error_invalidates_context() && reentrant_operations_are_rejected() &&
        rng_callback_fails_closed_and_propagates_errors();
}
