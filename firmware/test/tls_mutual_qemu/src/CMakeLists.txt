idf_component_register(SRCS "../../tls_qemu/src/main.cpp"
    INCLUDE_DIRS "../../tls_qemu/src" "../.pio/test-credentials"
    REQUIRES driver esp_timer mbedtls)
target_compile_features(${COMPONENT_LIB} PRIVATE cxx_std_20)
