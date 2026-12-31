idf_component_register(SRCS "main.cpp" REQUIRES bootloader_support esp_hw_support esp_timer esp_adc esp_wifi esp_event mbedtls)
target_compile_features(${COMPONENT_LIB} PRIVATE cxx_std_20)
