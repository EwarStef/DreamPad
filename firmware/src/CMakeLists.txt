if(CONFIG_BT_ENABLED)
    message(FATAL_ERROR "Bluetooth must be disabled in the generated sdkconfig before building DreamPad")
endif()

set(dreampad_trace_requirement)
if(CONFIG_APPTRACE_SV_ENABLE)
    list(APPEND dreampad_trace_requirement app_trace)
endif()

idf_component_register(
    SRCS "main.cpp" "demo_ui.cpp" "draw_profile.cpp" "dreampad_page_font.c" "dreampad_header_clock_small.c" "dreampad_header_clock_medium.c" "dreampad_header_clock_font.c" "sd_icon_cache.cpp" "dreampad_logo.S" "home_volume_icons.S"
    INCLUDE_DIRS "."
    REQUIRES esp_psram heap esp_timer esp_app_format esp_driver_tsens esp_driver_usb_serial_jtag esp_driver_sdspi fatfs sdmmc espressif__esp32_display_panel lvgl__lvgl mbedtls nvs_flash ${dreampad_trace_requirement}
)
target_compile_features(${COMPONENT_LIB} PRIVATE cxx_std_20)

foreach(draw_function fill border label image box_shadow layer)
    target_link_libraries(${COMPONENT_LIB} INTERFACE
        "-Wl,--wrap=lv_draw_sw_${draw_function}" "-Wl,-u,__wrap_lv_draw_sw_${draw_function}")
endforeach()
