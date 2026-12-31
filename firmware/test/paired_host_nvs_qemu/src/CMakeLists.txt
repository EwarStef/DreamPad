idf_component_register(SRCS "main.cpp" "../../../src/paired_host_storage.cpp"
    INCLUDE_DIRS "../../../src" REQUIRES nvs_flash)
target_compile_features(${COMPONENT_LIB} PRIVATE cxx_std_20)
