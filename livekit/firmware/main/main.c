// JARVIS on XIAO ESP32-S3 Sense — LiveKit Cloud firmware
//
// On power-up: Wi-Fi -> join the LiveKit room -> publish microphone (Opus) + camera (H.264).
// The Jarvis agent (livekit/agent) joins the same room in the cloud and answers by voice;
// the viewer page (livekit/viewer) shows the camera and plays Jarvis.
//
// LED (GPIO21): blinking = connecting, solid = live in the room.
#include "driver/gpio.h"
#include "esp_log.h"
#include "esp_netif_sntp.h"
#include "freertos/FreeRTOS.h"
#include "freertos/task.h"
#include "livekit.h"
#include "livekit_example_utils.h"
#include "media.h"

#define LED_PIN 21   // user LED, active LOW

static const char *TAG = "jarvis";
static livekit_room_handle_t room;
static volatile livekit_connection_state_t room_state = LIVEKIT_CONNECTION_STATE_DISCONNECTED;
static volatile bool agent_here = false;

static void on_state_changed(livekit_connection_state_t state, void *ctx)
{
    room_state = state;
    ESP_LOGI(TAG, "Room: %s", livekit_connection_state_str(state));
    livekit_failure_reason_t reason = livekit_room_get_failure_reason(room);
    if (reason != LIVEKIT_FAILURE_REASON_NONE) {
        ESP_LOGE(TAG, "Failure reason: %s", livekit_failure_reason_str(reason));
    }
}

static void on_participant_info(const livekit_participant_info_t *info, void *ctx)
{
    if (info->kind == LIVEKIT_PARTICIPANT_KIND_AGENT) {
        agent_here = info->state != LIVEKIT_PARTICIPANT_STATE_DISCONNECTED;
        ESP_LOGI(TAG, "Jarvis agent %s (%s)",
                 info->state == LIVEKIT_PARTICIPANT_STATE_ACTIVE ? "is here" : "left",
                 info->identity);
    }
}

static bool create_room(void)
{
    livekit_room_options_t opts = {
        .publish = {
            .kind = LIVEKIT_MEDIA_TYPE_BOTH,
            .audio_encode = {
                .codec = LIVEKIT_AUDIO_CODEC_OPUS,
                .sample_rate = 16000,
                .channel_count = 1,
            },
            .video_encode = {
                .codec = LIVEKIT_VIDEO_CODEC_H264,
                .width = CONFIG_JARVIS_VIDEO_WIDTH,
                .height = CONFIG_JARVIS_VIDEO_HEIGHT,
                .fps = CONFIG_JARVIS_VIDEO_FPS,
            },
            .capturer = media_get_capturer(),
        },
        // No speaker on the XIAO: the SDK still subscribes to Jarvis's audio, so it goes
        // to a renderer that discards it (Jarvis is heard on the viewer page instead).
        .subscribe = { .kind = LIVEKIT_MEDIA_TYPE_AUDIO, .renderer = media_get_renderer() },
        .on_state_changed = on_state_changed,
        .on_participant_info = on_participant_info,
    };
    return livekit_room_create(&room, &opts) == LIVEKIT_ERR_NONE;
}

static void led_task(void *arg)
{
    gpio_reset_pin(LED_PIN);
    gpio_set_direction(LED_PIN, GPIO_MODE_OUTPUT);
    bool on = false;
    for (;;) {
        if (room_state == LIVEKIT_CONNECTION_STATE_CONNECTED) {
            gpio_set_level(LED_PIN, 0);              // solid on
        } else {
            on = !on;
            gpio_set_level(LED_PIN, on ? 0 : 1);     // blink while connecting
        }
        vTaskDelay(pdMS_TO_TICKS(300));
    }
}

void app_main(void)
{
    esp_log_level_set("*", ESP_LOG_INFO);
    ESP_LOGI(TAG, "=== JARVIS on XIAO ESP32-S3 Sense (LiveKit) ===");
    xTaskCreate(led_task, "led", 2048, NULL, 1, NULL);

    livekit_system_init();
    if (media_init() != 0) {
        ESP_LOGE(TAG, "Camera/mic init failed. Is the Sense board seated?");
    }

    esp_sntp_config_t sntp = ESP_NETIF_SNTP_DEFAULT_CONFIG_MULTIPLE(
        2, ESP_SNTP_SERVER_LIST("time.google.com", "pool.ntp.org"));
    esp_netif_sntp_init(&sntp);   // TLS and tokens need the real time

    if (!lk_example_network_connect()) {
        ESP_LOGE(TAG, "Wi-Fi failed; check secrets.defaults");
        return;
    }
    esp_netif_sntp_sync_wait(pdMS_TO_TICKS(10000));

    if (!create_room()) {
        ESP_LOGE(TAG, "Failed to create room");
        return;
    }
    ESP_LOGI(TAG, "Connecting to %s", CONFIG_JARVIS_SERVER_URL);
    livekit_room_connect(room, CONFIG_JARVIS_SERVER_URL, CONFIG_JARVIS_TOKEN);

    // The SDK reconnects by itself after brief drops; if it gives up, start over.
    // Jarvis is sent in when the room is created. If we rejoined a room that outlived
    // a previous session (e.g. after a quick reboot) and no Jarvis shows up, leave until
    // the empty room closes, then join again so a fresh room (and Jarvis) is created.
    int alone_s = 0;
    for (;;) {
        vTaskDelay(pdMS_TO_TICKS(5000));
        if (room_state == LIVEKIT_CONNECTION_STATE_FAILED ||
            room_state == LIVEKIT_CONNECTION_STATE_DISCONNECTED) {
            ESP_LOGW(TAG, "Reconnecting to the room...");
            livekit_room_close(room);
            agent_here = false;
            alone_s = 0;
            livekit_room_connect(room, CONFIG_JARVIS_SERVER_URL, CONFIG_JARVIS_TOKEN);
            continue;
        }
        alone_s = (room_state == LIVEKIT_CONNECTION_STATE_CONNECTED && !agent_here) ? alone_s + 5 : 0;
        if (alone_s >= 30) {
            ESP_LOGW(TAG, "No Jarvis in the room after 30 s; recreating the room");
            livekit_room_close(room);
            vTaskDelay(pdMS_TO_TICKS(30000));     // let LiveKit close the empty room
            alone_s = 0;
            livekit_room_connect(room, CONFIG_JARVIS_SERVER_URL, CONFIG_JARVIS_TOKEN);
        }
    }
}
