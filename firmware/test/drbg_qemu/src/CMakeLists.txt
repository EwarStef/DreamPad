idf_component_register(SRCS "main.cpp" "../../seed_once_drbg_test.cpp" REQUIRES mbedtls esp_system)
target_compile_features(${COMPONENT_LIB} PRIVATE cxx_std_20)
