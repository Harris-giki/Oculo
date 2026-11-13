// Microphone + camera capture for the XIAO ESP32-S3 Sense.
// Uses Espressif's codec_board pin map ("XIAO_ESP32S3_Sense") and esp_capture.
#include "esp_audio_enc_default.h"
#include "esp_capture_defaults.h"
#include "esp_check.h"
#include "esp_log.h"
#include "esp_video_enc_default.h"
#include "esp_audio_dec_default.h"
#include "av_render.h"
#include "audio_render.h"
#include "codec_board.h"
#include "codec_init.h"

#include "media.h"

static const char *TAG = "media";
static esp_capture_handle_t capturer;
static av_render_handle_t renderer;

// ---- "Silent speaker": the XIAO has no audio output, but the LiveKit SDK always subscribes
// to the agent's audio, and the connection fails without a renderer. This one discards audio.
typedef struct { av_render_audio_frame_info_t info; } null_render_t;
static null_render_t null_render_state;

static audio_render_handle_t null_init(void *cfg, int size) { return (audio_render_handle_t)&null_render_state; }
static int null_open(audio_render_handle_t h, av_render_audio_frame_info_t *info)
{
    ((null_render_t *)h)->info = *info;
    return 0;
}
static int null_write(audio_render_handle_t h, av_render_audio_frame_t *data) { return 0; }
static int null_latency(audio_render_handle_t h, uint32_t *latency) { *latency = 0; return 0; }
static int null_info(audio_render_handle_t h, av_render_audio_frame_info_t *info)
{
    *info = ((null_render_t *)h)->info;
    return 0;
}
static int null_speed(audio_render_handle_t h, float speed) { return 0; }
static int null_close(audio_render_handle_t h) { return 0; }
static void null_deinit(audio_render_handle_t h) {}

static int build_null_renderer(void)
{
    audio_render_cfg_t cfg = {
        .ops = { .init = null_init, .open = null_open, .write = null_write,
                 .get_latency = null_latency, .get_frame_info = null_info,
                 .set_speed = null_speed, .close = null_close, .deinit = null_deinit },
    };
    audio_render_handle_t audio = audio_render_alloc_handle(&cfg);
    ESP_RETURN_ON_FALSE(audio, -1, TAG, "Null audio render failed");
    av_render_cfg_t render_cfg = {
        .audio_render = audio,
        .audio_raw_fifo_size = 4 * 1024,
        .audio_render_fifo_size = 8 * 1024,
        .allow_drop_data = true,
    };
    renderer = av_render_open(&render_cfg);
    ESP_RETURN_ON_FALSE(renderer, -1, TAG, "Renderer open failed");
    return 0;
}

static esp_capture_video_src_if_t *create_camera_source(void)
{
    camera_cfg_t pins = {};
    if (get_camera_cfg(&pins) != 0 || pins.type != CAMERA_TYPE_DVP) {
        ESP_LOGE(TAG, "No DVP camera in board config");
        return NULL;
    }
    esp_capture_video_dvp_src_cfg_t cfg = {0};
    cfg.buf_count = 2;
    cfg.reset_pin = pins.reset;
    cfg.pwr_pin = pins.pwr;
    for (int i = 0; i < 8; i++) cfg.data[i] = pins.data[i];
    cfg.vsync_pin = pins.vsync;
    cfg.href_pin = pins.href;
    cfg.pclk_pin = pins.pclk;
    cfg.xclk_pin = pins.xclk;
    cfg.xclk_freq = 20000000;
    return esp_capture_new_video_dvp_src(&cfg);
}

int media_init(void)
{
    // Board pins: PDM mic on GPIO42 (clock) / GPIO41 (data), OV camera on the Sense board
    set_codec_board_type("XIAO_ESP32S3_Sense");
    codec_init_cfg_t codec_cfg = {
        .in_mode = CODEC_I2S_MODE_PDM,   // the Sense board's MSM261D3526H1CPM is a PDM mic
        .reuse_dev = false,
    };
    init_codec(&codec_cfg);

    esp_audio_enc_register_default();   // Opus
    esp_audio_dec_register_default();
    esp_video_enc_register_default();   // H.264 (software on the S3)

    esp_capture_video_src_if_t *video = create_camera_source();
    ESP_RETURN_ON_FALSE(video, -1, TAG, "Camera source failed");

    esp_codec_dev_handle_t mic = get_record_handle();
    ESP_RETURN_ON_FALSE(mic, -1, TAG, "Microphone not found");
    esp_capture_audio_dev_src_cfg_t mic_cfg = {.record_handle = mic};
    esp_capture_audio_src_if_t *audio = esp_capture_new_audio_dev_src(&mic_cfg);
    ESP_RETURN_ON_FALSE(audio, -1, TAG, "Audio source failed");

    esp_capture_cfg_t cfg = {
        .sync_mode = ESP_CAPTURE_SYNC_MODE_AUDIO,
        .audio_src = audio,
        .video_src = video,
    };
    esp_capture_open(&cfg, &capturer);
    ESP_RETURN_ON_FALSE(capturer, -1, TAG, "Capture open failed");
    build_null_renderer();
    ESP_LOGI(TAG, "Camera and microphone ready");
    return 0;
}

esp_capture_handle_t media_get_capturer(void) { return capturer; }
av_render_handle_t media_get_renderer(void) { return renderer; }
