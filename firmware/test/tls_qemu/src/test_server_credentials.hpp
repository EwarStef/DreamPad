#pragma once

namespace tls_test {

// These credentials are public test fixtures and must never be used in product firmware.
inline constexpr char kTestServerCertificatePem[] = R"PEM(
-----BEGIN CERTIFICATE-----
MIIBiTCCATCgAwIBAgIBATAKBggqhkjOPQQDAjAmMSQwIgYDVQQDDBtEcmVhbVBh
ZCBRRU1VIFRMUyB0ZXN0IG9ubHkwHhcNMjUxMjE3MDkwMzI3WhcNMzUxMjE3MDkw
MzI3WjAmMSQwIgYDVQQDDBtEcmVhbVBhZCBRRU1VIFRMUyB0ZXN0IG9ubHkwWTAT
BgcqhkjOPQIBBggqhkjOPQMBBwNCAAS4fvOug5MSGy+bLi5EBpzqkpQnzbAb+wpP
RY7JvAvl553EWKqQd/xdJi+gcaBC+W0coAcUptZhd34J5/Xyrjnto08wTTAMBgNV
HRMBAf8EAjAAMA4GA1UdDwEB/wQEAwIHgDATBgNVHSUEDDAKBggrBgEFBQcDATAY
BgNVHREEETAPgg1kcmVhbXBhZC10ZXN0MAoGCCqGSM49BAMCA0cAMEQCIC0CXZEl
sLnLtt+V8FkmluX/dPKPjygfF4tbnuCHIa5mAiAuAGwi3VuOIUVie1ms1EA9Xyht
RX9MigO2XyKfsBuH9w==
-----END CERTIFICATE-----
)PEM";

// Test-only private key corresponding to kTestServerCertificatePem.
inline constexpr char kTestServerPrivateKeyPem[] = R"PEM(
-----BEGIN EC PRIVATE KEY-----
MHcCAQEEID5VbuQNKjAY6a4i+7itnaj8B9/zI49LXnAOZ0l79sSYoAoGCCqGSM49
AwEHoUQDQgAEuH7zroOTEhsvmy4uRAac6pKUJ82wG/sKT0WOybwL5eedxFiqkHf8
XSYvoHGgQvltHKAHFKbWYXd+Cef18q457Q==
-----END EC PRIVATE KEY-----
)PEM";

}  // namespace tls_test
