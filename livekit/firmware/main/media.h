#pragma once
#include "esp_capture.h"
#include "av_render.h"

int media_init(void);
esp_capture_handle_t media_get_capturer(void);
av_render_handle_t media_get_renderer(void);
