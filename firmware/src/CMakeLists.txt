if(CONFIG_BT_ENABLED)
    message(FATAL_ERROR "Bluetooth must be disabled in the generated sdkconfig before building DreamPad")
endif()

idf_component_register(
    SRCS "dreampad_header_clock_medium.c" "dreampad_header_clock_font.c" "dreampad_header_clock_small.c" "main.cpp" "demo_ui.cpp" "dreampad_page_font.c" "sd_icon_cache.cpp" "dreampad_logo.S" "home_volume_icons.S"
    INCLUDE_DIRS "."
    REQUIRES esp_psram heap esp_timer esp_app_format esp_driver_tsens esp_driver_usb_serial_jtag esp_driver_sdspi fatfs sdmmc espressif__esp32_display_panel lvgl__lvgl joltwallet__littlefs mbedtls nvs_flash esp_partition
)
target_compile_features(${COMPONENT_LIB} PRIVATE cxx_std_20)
target_compile_definitions(${COMPONENT_LIB} PRIVATE
    DREAMPAD_ADAPTIVE_CACHE_EXPERIMENT=1
)
