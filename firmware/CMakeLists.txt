cmake_minimum_required(VERSION 3.16)

set(PROJECT_VER "0.1.0-dev")
list(APPEND EXTRA_COMPONENT_DIRS "${CMAKE_CURRENT_LIST_DIR}/src")
list(REMOVE_DUPLICATES EXTRA_COMPONENT_DIRS)
include($ENV{IDF_PATH}/tools/cmake/project.cmake)
project(dreampad_firmware)

littlefs_create_partition_image(dp_pages "${CMAKE_CURRENT_LIST_DIR}/data/dp_pages")
