#pragma once

#include "mbedtls/ctr_drbg.h"
#include "mbedtls/platform_util.h"

#include <cstddef>

// The caller must serialize access and provide genuine entropy during seed().
class SeedOnceDrbg {
    static_assert(MBEDTLS_CTR_DRBG_KEYSIZE * 3 / 2 <= MBEDTLS_CTR_DRBG_MAX_SEED_INPUT);

public:
    using EntropySource = int (*)(void*, unsigned char*, std::size_t);
    enum class Status { ok, invalid_argument, invalid_state, cryptographic_failure };
    struct Result {
        Status status;
        int mbedtls_error;
    };

    SeedOnceDrbg() { mbedtls_ctr_drbg_init(&context_); }
    ~SeedOnceDrbg() { free_context(); }
    SeedOnceDrbg(const SeedOnceDrbg&) = delete;
    SeedOnceDrbg& operator=(const SeedOnceDrbg&) = delete;

    Result seed(EntropySource source, void* source_context)
    {
        if (state_ != State::uninitialized) return {Status::invalid_state, 0};
        if (!source) {
            fail();
            return {Status::invalid_argument, 0};
        }
        source_ = source;
        source_context_ = source_context;
        state_ = State::seeding;
        mbedtls_ctr_drbg_set_entropy_len(
            &context_, MBEDTLS_CTR_DRBG_KEYSIZE * 3 / 2);
        const int error = mbedtls_ctr_drbg_seed(&context_, entropy, this, nullptr, 0);
        source_ = nullptr;
        source_context_ = nullptr;
        if (error != 0) {
            fail();
            return {Status::cryptographic_failure, error};
        }
        state_ = State::ready;
        return {Status::ok, 0};
    }

    Result generate(unsigned char* output, std::size_t size)
    {
        if (!output || size == 0) return {Status::invalid_argument, 0};
        if (state_ != State::ready) {
            mbedtls_platform_zeroize(output, size);
            return {Status::invalid_state, 0};
        }
        const int error = mbedtls_ctr_drbg_random(&context_, output, size);
        if (error != 0) {
            mbedtls_platform_zeroize(output, size);
            fail();
            return {Status::cryptographic_failure, error};
        }
        return {Status::ok, 0};
    }

    static int rng_callback(void* context, unsigned char* output, std::size_t size)
    {
        if (!context) {
            if (output) mbedtls_platform_zeroize(output, size);
            return MBEDTLS_ERR_CTR_DRBG_ENTROPY_SOURCE_FAILED;
        }
        const auto result = static_cast<SeedOnceDrbg*>(context)->generate(output, size);
        if (result.status == Status::ok) return 0;
        return result.mbedtls_error != 0 ? result.mbedtls_error :
            MBEDTLS_ERR_CTR_DRBG_ENTROPY_SOURCE_FAILED;
    }

private:
    enum class State { uninitialized, seeding, ready, failed };

    static int entropy(void* context, unsigned char* output, std::size_t size)
    {
        auto& self = *static_cast<SeedOnceDrbg*>(context);
        if (self.state_ != State::seeding || !self.source_) {
            mbedtls_platform_zeroize(output, size);
            return -1;
        }
        const int error = self.source_(self.source_context_, output, size);
        if (error != 0) mbedtls_platform_zeroize(output, size);
        return error;
    }

    void free_context()
    {
        if (context_live_) {
            mbedtls_ctr_drbg_free(&context_);
            context_live_ = false;
        }
    }

    void fail()
    {
        free_context();
        state_ = State::failed;
    }

    mbedtls_ctr_drbg_context context_{};
    EntropySource source_ = nullptr;
    void* source_context_ = nullptr;
    State state_ = State::uninitialized;
    bool context_live_ = true;
};
