# JARVIS on XIAO ESP32-S3 Sense — LiveKit Cloud firmware (ESP-IDF)
cmake_minimum_required(VERSION 3.16)

# Public settings + your private ones (Wi-Fi, LiveKit URL/token) from secrets.defaults
set(SDKCONFIG_DEFAULTS "sdkconfig.defaults")
if(EXISTS "${CMAKE_CURRENT_LIST_DIR}/secrets.defaults")
    list(APPEND SDKCONFIG_DEFAULTS "secrets.defaults")
endif()

set(COMPONENTS main)  # trim build
include($ENV{IDF_PATH}/tools/cmake/project.cmake)
project(jarvis_livekit)
