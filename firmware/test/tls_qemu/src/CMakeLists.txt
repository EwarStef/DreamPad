idf_component_register(
    SRCS "main.cpp"
    REQUIRES driver mbedtls esp_timer esp_system
)
target_compile_features(${COMPONENT_LIB} PRIVATE cxx_std_20)
