#include "driver/uart.h"
#include "esp_err.h"
#include "esp_system.h"
#include "esp_timer.h"
#include "freertos/FreeRTOS.h"
#include "mbedtls/ctr_drbg.h"
#include "mbedtls/entropy.h"
#include "mbedtls/pk.h"
#include "mbedtls/ssl.h"
#include "mbedtls/x509_crt.h"
#include "test_server_credentials.hpp"

#include <cstdio>
#include <cstdlib>
#include <cstring>

#ifdef DREAMPAD_TEST_TLS_MUTUAL
#include "mbedtls/sha256.h"
#include "test_client_credentials.hpp"
#endif

#ifdef DREAMPAD_TEST_TLS_TIME
#include <cerrno>
#include <sys/time.h>
#if !defined(MBEDTLS_HAVE_TIME_DATE)
#error "The controlled-clock test requires X.509 date validation"
#endif
#endif

#if defined(DREAMPAD_TEST_TLS_EXPIRED) && defined(MBEDTLS_HAVE_TIME_DATE)
#error "The expired-certificate observation requires date validation to be disabled"
#endif

#ifdef DREAMPAD_TEST_TLS_GUARDED_RNG
#include "../../../src/seed_once_drbg.hpp"
#include <array>
#endif

#ifdef DREAMPAD_TEST_TLS_EXPORTER
#include "mbedtls/platform_util.h"
#include <array>
#endif

namespace {

constexpr uart_port_t kUart = UART_NUM_0;
constexpr auto kTlsVersion = MBEDTLS_SSL_VERSION_TLS1_2;
constexpr char kPersonalization[] = "dreampad-qemu-tls-test-only";
constexpr char kRequest[] = "DP TLS TEST PING\n";
constexpr char kResponse[] = "DP TLS TEST PONG\n";

#ifdef DREAMPAD_TEST_TLS_GUARDED_RNG
struct TestRng {
    SeedOnceDrbg drbg;
    std::size_t calls = 0;
};

int deterministic_test_entropy(void*, unsigned char* output, std::size_t size)
{
    std::memset(output, 0x42, size);
    return 0;
}

int guarded_test_rng(void* context, unsigned char* output, std::size_t size)
{
    auto& rng = *static_cast<TestRng*>(context);
    ++rng.calls;
    return SeedOnceDrbg::rng_callback(&rng.drbg, output, size);
}
#endif

#ifdef DREAMPAD_TEST_TLS_EXPORTER
constexpr char kExporterLabel[] = "EXPERIMENTAL-DreamPad-QEMU-only";
struct ExporterResult {
    std::array<unsigned char, 32> value{};
    int status = MBEDTLS_ERR_SSL_INTERNAL_ERROR;
    bool called = false;
};

void export_test_key(void* context, mbedtls_ssl_key_export_type type,
                     const unsigned char* secret, std::size_t secret_length,
                     const unsigned char client_random[32],
                     const unsigned char server_random[32],
                     mbedtls_tls_prf_types prf)
{
    auto& result = *static_cast<ExporterResult*>(context);
    if (result.called) {
        result.status = MBEDTLS_ERR_SSL_INTERNAL_ERROR;
        return;
    }
    result.called = true;
    if (type != MBEDTLS_SSL_KEY_EXPORT_TLS12_MASTER_SECRET || secret_length != 48 ||
        (prf != MBEDTLS_SSL_TLS_PRF_SHA256 && prf != MBEDTLS_SSL_TLS_PRF_SHA384)) return;
    std::array<unsigned char, 64> random{};
    std::memcpy(random.data(), client_random, 32);
    std::memcpy(random.data() + 32, server_random, 32);
    result.status = mbedtls_ssl_tls_prf(prf, secret, secret_length, kExporterLabel,
                                       random.data(), random.size(),
                                       result.value.data(), result.value.size());
}
#endif

[[noreturn]] void fail(const char* stage, int error)
{
    char message[128];
    const int length = std::snprintf(
        message, sizeof(message), "TLS_QEMU_FAIL stage=%s error=%d\r\n", stage, error);
    if (length > 0) {
        uart_write_bytes(kUart, message, static_cast<std::size_t>(length));
    }
    uart_wait_tx_done(kUart, pdMS_TO_TICKS(1000));
    std::abort();
}

int uart_send(void*, const unsigned char* buffer, std::size_t length)
{
    const int written = uart_write_bytes(kUart, buffer, length);
    if (written < 0) return MBEDTLS_ERR_SSL_INTERNAL_ERROR;
    if (written == 0) return MBEDTLS_ERR_SSL_WANT_WRITE;
    return written;
}

int uart_receive(void*, unsigned char* buffer, std::size_t length)
{
    const int received = uart_read_bytes(kUart, buffer, length, pdMS_TO_TICKS(5000));
    if (received < 0) return MBEDTLS_ERR_SSL_INTERNAL_ERROR;
    if (received == 0) return MBEDTLS_ERR_SSL_WANT_READ;
    return received;
}

void initialize_uart()
{
    const esp_err_t result = uart_driver_install(kUart, 8192, 8192, 0, nullptr, 0);
    if (result != ESP_OK && result != ESP_ERR_INVALID_STATE) {
        fail("uart_driver_install", result);
    }
}

void serve_one_tls_exchange()
{
#ifdef DREAMPAD_TEST_TLS_GUARDED_RNG
    TestRng drbg;
    const auto rng_function = guarded_test_rng;
    void* rng_context = &drbg;
#else
    mbedtls_entropy_context entropy;
    mbedtls_ctr_drbg_context drbg;
    const auto rng_function = mbedtls_ctr_drbg_random;
    void* rng_context = &drbg;
#endif
    mbedtls_ssl_config config;
    mbedtls_ssl_context ssl;
    mbedtls_x509_crt certificate;
    mbedtls_pk_context private_key;
#ifdef DREAMPAD_TEST_TLS_MUTUAL
    mbedtls_x509_crt client_ca;
    mbedtls_x509_crt_init(&client_ca);
#endif

#ifndef DREAMPAD_TEST_TLS_GUARDED_RNG
    mbedtls_entropy_init(&entropy);
    mbedtls_ctr_drbg_init(&drbg);
#endif
    mbedtls_ssl_config_init(&config);
    mbedtls_ssl_init(&ssl);
    mbedtls_x509_crt_init(&certificate);
    mbedtls_pk_init(&private_key);

#ifdef DREAMPAD_TEST_TLS_GUARDED_RNG
    const auto seed = drbg.drbg.seed(deterministic_test_entropy, nullptr);
    if (seed.status != SeedOnceDrbg::Status::ok) fail("drbg_seed", seed.mbedtls_error);
    int result = 0;
#else
    int result = mbedtls_ctr_drbg_seed(
        &drbg, mbedtls_entropy_func, &entropy,
        reinterpret_cast<const unsigned char*>(kPersonalization),
        sizeof(kPersonalization) - 1);
    if (result != 0) fail("drbg_seed", result);
#endif

    result = mbedtls_x509_crt_parse(
        &certificate,
        reinterpret_cast<const unsigned char*>(tls_test::kTestServerCertificatePem),
        sizeof(tls_test::kTestServerCertificatePem));
    if (result != 0) fail("parse_test_certificate", result);

    result = mbedtls_pk_parse_key(
        &private_key,
        reinterpret_cast<const unsigned char*>(tls_test::kTestServerPrivateKeyPem),
        sizeof(tls_test::kTestServerPrivateKeyPem), nullptr, 0,
        rng_function, rng_context);
    if (result != 0) fail("parse_test_private_key", result);

#ifdef DREAMPAD_TEST_TLS_FAIL_RNG
    std::array<unsigned char, MBEDTLS_CTR_DRBG_MAX_REQUEST + 1> oversize{};
    const auto forced_failure = drbg.drbg.generate(oversize.data(), oversize.size());
    if (forced_failure.mbedtls_error != MBEDTLS_ERR_CTR_DRBG_REQUEST_TOO_BIG) {
        fail("force_rng_failure", forced_failure.mbedtls_error);
    }
#endif
    result = mbedtls_ssl_config_defaults(
        &config, MBEDTLS_SSL_IS_SERVER, MBEDTLS_SSL_TRANSPORT_STREAM,
        MBEDTLS_SSL_PRESET_DEFAULT);
    if (result != 0) fail("ssl_config_defaults", result);

    mbedtls_ssl_conf_rng(&config, rng_function, rng_context);
    mbedtls_ssl_conf_min_tls_version(&config, kTlsVersion);
    mbedtls_ssl_conf_max_tls_version(&config, kTlsVersion);
#ifdef DREAMPAD_TEST_TLS_MUTUAL
    result = mbedtls_x509_crt_parse(
        &client_ca, reinterpret_cast<const unsigned char*>(tls_test::kTestClientCaPem),
        sizeof(tls_test::kTestClientCaPem));
    if (result != 0) fail("parse_test_client_ca", result);
    mbedtls_ssl_conf_ca_chain(&config, &client_ca, nullptr);
    mbedtls_ssl_conf_authmode(&config, MBEDTLS_SSL_VERIFY_REQUIRED);
#else
    mbedtls_ssl_conf_authmode(&config, MBEDTLS_SSL_VERIFY_NONE);
#endif

    result = mbedtls_ssl_conf_own_cert(&config, &certificate, &private_key);
    if (result != 0) fail("configure_test_certificate", result);
    result = mbedtls_ssl_setup(&ssl, &config);
    if (result != 0) fail("ssl_setup", result);

#ifdef DREAMPAD_TEST_TLS_EXPORTER
    ExporterResult exporter;
    mbedtls_ssl_set_export_keys_cb(&ssl, export_test_key, &exporter);
#endif
    mbedtls_ssl_set_bio(&ssl, nullptr, uart_send, uart_receive, nullptr);
    std::puts("TLS_QEMU_READY");
    std::fflush(stdout);

#ifdef DREAMPAD_TEST_TLS_GUARDED_RNG
    const auto calls_before_handshake = drbg.calls;
#endif
    const int64_t handshake_deadline = esp_timer_get_time() + 60000000;
    do {
        result = mbedtls_ssl_handshake(&ssl);
        if (result == 0) break;
        if (result != MBEDTLS_ERR_SSL_WANT_READ &&
            result != MBEDTLS_ERR_SSL_WANT_WRITE) {
#ifdef DREAMPAD_TEST_TLS_TIME
            if (result == MBEDTLS_ERR_X509_CERT_VERIFY_FAILED &&
                mbedtls_ssl_get_verify_result(&ssl) == MBEDTLS_X509_BADCERT_EXPIRED) {
                fail("expired_certificate", result);
            }
#endif
            fail("tls_handshake", result);
        }
    } while (esp_timer_get_time() < handshake_deadline);
    if (result != 0) fail("tls_handshake_timeout", result);
#ifdef DREAMPAD_TEST_TLS_GUARDED_RNG
    if (drbg.calls <= calls_before_handshake) fail("unused_guarded_rng", 0);
#endif
#ifdef DREAMPAD_TEST_TLS_MUTUAL
    const auto* client = mbedtls_ssl_get_peer_cert(&ssl);
    unsigned char client_digest[32]{};
    if (client == nullptr || mbedtls_ssl_get_verify_result(&ssl) != 0) {
        fail("client_certificate", MBEDTLS_ERR_SSL_BAD_INPUT_DATA);
    }
    result = mbedtls_sha256(client->raw.p, client->raw.len, client_digest, 0);
#ifdef DREAMPAD_TEST_TLS_EXPIRED
    const auto* expected_client = tls_test::kExpiredClientSha256;
#else
    const auto* expected_client = tls_test::kApprovedClientSha256;
#endif
    bool known_client = std::memcmp(client_digest, expected_client, sizeof(client_digest)) == 0;
#ifdef DREAMPAD_TEST_TLS_TIME
    known_client = known_client ||
        std::memcmp(client_digest, tls_test::kExpiredClientSha256, sizeof(client_digest)) == 0;
#endif
    if (result != 0 || !known_client) {
        fail("client_identity", result);
    }
#endif
#ifdef DREAMPAD_TEST_TLS_EXPORTER
    if (!exporter.called || exporter.status != 0) fail("exporter", exporter.status);
#endif

    unsigned char request[sizeof(kRequest)]{};
    std::size_t request_size = 0;
    const int64_t read_deadline = esp_timer_get_time() + 30000000;
    while (request_size < sizeof(kRequest) - 1 &&
           esp_timer_get_time() < read_deadline) {
        result = mbedtls_ssl_read(
            &ssl, request + request_size, sizeof(request) - 1 - request_size);
        if (result > 0) {
            request_size += static_cast<std::size_t>(result);
            continue;
        }
        if (result != MBEDTLS_ERR_SSL_WANT_READ &&
            result != MBEDTLS_ERR_SSL_WANT_WRITE) {
            fail("tls_read", result);
        }
    }
    if (request_size != sizeof(kRequest) - 1 ||
        std::memcmp(request, kRequest, sizeof(kRequest) - 1) != 0) {
        fail("unexpected_request", static_cast<int>(request_size));
    }

    std::size_t response_size = 0;
    while (response_size < sizeof(kResponse) - 1) {
        result = mbedtls_ssl_write(
            &ssl,
            reinterpret_cast<const unsigned char*>(kResponse) + response_size,
            sizeof(kResponse) - 1 - response_size);
        if (result > 0) {
            response_size += static_cast<std::size_t>(result);
            continue;
        }
        if (result != MBEDTLS_ERR_SSL_WANT_READ &&
            result != MBEDTLS_ERR_SSL_WANT_WRITE) {
            fail("tls_write", result);
        }
    }

#ifdef DREAMPAD_TEST_TLS_EXPORTER
    std::size_t exported_size = 0;
    while (exported_size < exporter.value.size()) {
        result = mbedtls_ssl_write(&ssl, exporter.value.data() + exported_size,
                                   exporter.value.size() - exported_size);
        if (result > 0) {
            exported_size += static_cast<std::size_t>(result);
            continue;
        }
        if (result != MBEDTLS_ERR_SSL_WANT_READ &&
            result != MBEDTLS_ERR_SSL_WANT_WRITE) fail("exporter_write", result);
    }
    mbedtls_platform_zeroize(exporter.value.data(), exporter.value.size());
#endif

    result = mbedtls_ssl_close_notify(&ssl);
    if (result != 0) fail("tls_close_notify", result);
    const esp_err_t tx_result = uart_wait_tx_done(kUart, pdMS_TO_TICKS(2000));
    if (tx_result != ESP_OK) fail("uart_wait_tx_done", tx_result);

    mbedtls_ssl_free(&ssl);
    mbedtls_ssl_config_free(&config);
    mbedtls_x509_crt_free(&certificate);
#ifdef DREAMPAD_TEST_TLS_MUTUAL
    mbedtls_x509_crt_free(&client_ca);
#endif
    mbedtls_pk_free(&private_key);
#ifndef DREAMPAD_TEST_TLS_GUARDED_RNG
    mbedtls_ctr_drbg_free(&drbg);
    mbedtls_entropy_free(&entropy);
#endif
    esp_restart();
}

}  // namespace

extern "C" void app_main()
{
    initialize_uart();
#ifdef DREAMPAD_TEST_TLS_TIME
    const timeval test_time{1767225600, 0};
    if (settimeofday(&test_time, nullptr) != 0) fail("test_clock", errno);
#endif
    serve_one_tls_exchange();
}
