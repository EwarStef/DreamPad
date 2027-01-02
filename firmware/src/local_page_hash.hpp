#pragma once

#include "mbedtls/sha256.h"

#include <array>
#include <cstddef>
#include <cstdint>

class LocalPageHash {
public:
    LocalPageHash() { mbedtls_sha256_init(&context_); }
    ~LocalPageHash() { mbedtls_sha256_free(&context_); }
    LocalPageHash(const LocalPageHash&) = delete;
    LocalPageHash& operator=(const LocalPageHash&) = delete;

    bool start() { return mbedtls_sha256_starts(&context_, 0) == 0; }
    bool update(const uint8_t* data, std::size_t size) { return mbedtls_sha256_update(&context_, data, size) == 0; }
    bool finish(std::array<uint8_t, 32>& output) { return mbedtls_sha256_finish(&context_, output.data()) == 0; }
    static bool digest(const uint8_t* data, std::size_t size, std::array<uint8_t, 32>& output)
    {
        return mbedtls_sha256(data, size, output.data(), 0) == 0;
    }

private:
    mbedtls_sha256_context context_{};
};
