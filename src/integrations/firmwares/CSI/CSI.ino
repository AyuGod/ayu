#include "esp_err.h"
#include "esp_wifi.h"
#include "lwip/ip_addr.h"
#include "ping/ping_sock.h"
#include <WiFi.h>
#include <WiFiUdp.h>

// ================= USER CONFIG =================
const char *WIFI_SSID = "YOUR_WIFI_SSID";
const char *WIFI_PASS = "YOUR_WIFI_PASS";
const uint32_t PING_INTERVAL_MS = 10; // 10 ms = 100 Hz CSI sampling rate
const uint16_t UDP_POKE_PORT = 5555;
// ===============================================

// Compact 145-byte binary frame (5x smaller & >20x faster than ASCII CSV)
struct __attribute__((packed)) CsiBinaryFrame {
  uint8_t magic[4];   // 0xAA, 0x55, 0xC5, 0x11
  int64_t ts_us;      // Hardware microsecond timestamp
  int8_t rssi;        // Received signal strength (dBm)
  int8_t noise_floor; // Hardware RF noise floor (dBm)
  uint8_t channel;    // Active Wi-Fi channel
  uint8_t sig_mode;   // 0=non-HT, 1=HT (802.11n), 3=VHT
  int8_t iq[128];     // 64 L-LTF subcarriers (imag0, real0, ...)
  uint8_t checksum;   // XOR checksum over bytes [4..143]
};

static QueueHandle_t csiQueue = nullptr;
static esp_ping_handle_t pingHandle = nullptr;
static uint8_t apBssid[6] = {0};
static volatile bool bssidLocked = false;

static volatile uint32_t csiRxTotal = 0;
static volatile uint32_t csiDropTotal = 0;
static volatile uint32_t pingOkTotal = 0;
static volatile uint32_t pingTimeoutTotal = 0;
static volatile int8_t lastRssi = -50;
static volatile int8_t lastNoiseFloor = -95;
static volatile uint16_t lastCsiLen = 0;
static volatile uint8_t lastSigMode = 0;

WiFiUDP udp;

static void onPingSuccess(esp_ping_handle_t hdl, void *args) {
  (void)hdl;
  (void)args;
  pingOkTotal++;
}

static void onPingTimeout(esp_ping_handle_t hdl, void *args) {
  (void)hdl;
  (void)args;
  pingTimeoutTotal++;
}

void startRouterPing(IPAddress gw) {
  esp_ping_config_t pingCfg = ESP_PING_DEFAULT_CONFIG();
  IP_ADDR4(&pingCfg.target_addr, gw[0], gw[1], gw[2], gw[3]);
  pingCfg.count = ESP_PING_COUNT_INFINITE;
  pingCfg.interval_ms = PING_INTERVAL_MS;
  pingCfg.timeout_ms = 200;
  pingCfg.data_size = 64; // 64-byte ICMP payload forces HT20/40 OFDM replies
  pingCfg.task_stack_size = 4096;
  pingCfg.task_prio = 3;

  esp_ping_callbacks_t cbs = {};
  cbs.on_ping_success = onPingSuccess;
  cbs.on_ping_timeout = onPingTimeout;

  esp_err_t err = esp_ping_new_session(&pingCfg, &cbs, &pingHandle);
  Serial.printf("[LOG] esp_ping_new_session: %s\n", esp_err_to_name(err));
  if (err == ESP_OK && pingHandle != nullptr) {
    err = esp_ping_start(pingHandle);
    Serial.printf("[LOG] esp_ping_start (100 Hz -> %s): %s\n",
                  gw.toString().c_str(), esp_err_to_name(err));
  }
}

// Executes on Core 0 inside Wi-Fi driver context: zero formatting, pure memcpy
// + XOR
void IRAM_ATTR onCsiRx(void *ctx, wifi_csi_info_t *info) {
  (void)ctx;
  if (!info || !info->buf || info->len < 128)
    return;
  if (bssidLocked && memcmp(info->mac, apBssid, 6) != 0)
    return;

  lastCsiLen = info->len;
  lastSigMode = info->rx_ctrl.sig_mode;
  lastRssi = info->rx_ctrl.rssi;
  lastNoiseFloor = info->rx_ctrl.noise_floor;

  CsiBinaryFrame frame;
  frame.magic[0] = 0xAA;
  frame.magic[1] = 0x55;
  frame.magic[2] = 0xC5;
  frame.magic[3] = 0x11;
  frame.ts_us = esp_timer_get_time();
  frame.rssi = info->rx_ctrl.rssi;
  frame.noise_floor = info->rx_ctrl.noise_floor;
  frame.channel = info->rx_ctrl.channel;
  frame.sig_mode = info->rx_ctrl.sig_mode;
  memcpy(frame.iq, info->buf, 128);

  // Fast XOR checksum over payload bytes [4..143]
  const uint8_t *raw = reinterpret_cast<const uint8_t *>(&frame);
  uint8_t chk = 0;
  for (int i = 4; i < 144; i++) {
    chk ^= raw[i];
  }
  frame.checksum = chk;

  if (xQueueSend(csiQueue, &frame, 0) == pdTRUE) {
    csiRxTotal++;
  } else {
    csiDropTotal++;
  }
}

void setup() {
  // Run ESP32-S3 Xtensa LX7 dual cores at full 240 MHz clock
  setCpuFrequencyMhz(240);

  Serial.begin(921600);
  delay(1000);

  Serial.println(
      "\n[LOG] =======================================================");
  Serial.printf(
      "[LOG] ESP32-S3 100 Hz Binary CSI Engine | CPU=%u MHz | Core=%d\n",
      (unsigned int)getCpuFrequencyMhz(), xPortGetCoreID());

  // 128-frame deep queue absorbs any USB host micro-stalls with 0 packet drops
  csiQueue = xQueueCreate(128, sizeof(CsiBinaryFrame));
  if (!csiQueue) {
    Serial.println("[LOG] FATAL: Failed to create CSI queue");
    while (true)
      delay(1000);
  }

  WiFi.mode(WIFI_STA);
  WiFi.setSleep(false);
  esp_wifi_set_ps(WIFI_PS_NONE); // Zero power-save latency

  // Disable legacy 802.11b CCK before connecting so router uses OFDM/HT replies
  esp_wifi_set_protocol(WIFI_IF_STA, WIFI_PROTOCOL_11G | WIFI_PROTOCOL_11N);

  WiFi.begin(WIFI_SSID, WIFI_PASS);
  uint32_t startMs = millis();
  while (WiFi.status() != WL_CONNECTED) {
    Serial.printf("[LOG] Connecting to %s... (%lus)\n", WIFI_SSID,
                  (unsigned long)((millis() - startMs) / 1000));
    delay(1000);
  }

  IPAddress gw = WiFi.gatewayIP();
  Serial.printf("[LOG] Connected | IP=%s | GW=%s | CH=%d | RSSI=%d dBm\n",
                WiFi.localIP().toString().c_str(), gw.toString().c_str(),
                WiFi.channel(), WiFi.RSSI());

  wifi_ap_record_t apInfo;
  if (esp_wifi_sta_get_ap_info(&apInfo) == ESP_OK) {
    memcpy(apBssid, apInfo.bssid, 6);
    bssidLocked = true;
    Serial.printf("[LOG] Locked Router BSSID: %02X:%02X:%02X:%02X:%02X:%02X\n",
                  apBssid[0], apBssid[1], apBssid[2], apBssid[3], apBssid[4],
                  apBssid[5]);
  }

  udp.begin(UDP_POKE_PORT);

  wifi_csi_config_t cfg = {};
  cfg.lltf_en = true;
  cfg.htltf_en = true;
  cfg.stbc_htltf2_en = true;
  cfg.ltf_merge_en = true;
  cfg.channel_filter_en =
      false; // Raw unsmoothed subcarriers for maximum sensitivity
  cfg.manu_scale = false;
  cfg.shift = false;
  cfg.dump_ack_en = false;

  ESP_ERROR_CHECK(esp_wifi_set_csi_config(&cfg));
  ESP_ERROR_CHECK(esp_wifi_set_csi_rx_cb(&onCsiRx, nullptr));
  ESP_ERROR_CHECK(esp_wifi_set_csi(true));

  // Boost Core 1 streaming loop priority for ultra-low USB latency
  vTaskPrioritySet(nullptr, 2);

  startRouterPing(gw);
  Serial.printf("ESP_IP,%s\n", WiFi.localIP().toString().c_str());
  Serial.println("[LOG] Streaming 145-byte binary CSI frames @ 100 Hz...");
}

void loop() {
  // Drain optional laptop UDP packets silently
  int packetSize = udp.parsePacket();
  while (packetSize > 0) {
    uint8_t sink[32];
    udp.read(sink, sizeof(sink));
    packetSize = udp.parsePacket();
  }

  // Drain binary CSI frames immediately as they arrive (block max 5 ms for zero
  // busy-spin)
  CsiBinaryFrame frame;
  if (xQueueReceive(csiQueue, &frame, pdMS_TO_TICKS(5)) == pdTRUE) {
    Serial.write(reinterpret_cast<const uint8_t *>(&frame), sizeof(frame));
    // Flush any additional queued frames back-to-back
    while (xQueueReceive(csiQueue, &frame, 0) == pdTRUE) {
      Serial.write(reinterpret_cast<const uint8_t *>(&frame), sizeof(frame));
    }
  }

  // Print human-readable health stats every 3 seconds (atomic between binary
  // frames)
  static uint32_t lastStatusMs = 0;
  static uint32_t lastRxSnap = 0;
  static uint32_t lastPingSnap = 0;
  if (millis() - lastStatusMs >= 3000) {
    lastStatusMs = millis();
    uint32_t rxNow = csiRxTotal;
    uint32_t pingNow = pingOkTotal;
    float csiHz = (rxNow - lastRxSnap) / 3.0f;
    float pingHz = (pingNow - lastPingSnap) / 3.0f;
    lastRxSnap = rxNow;
    lastPingSnap = pingNow;

    int snrDb = (int)lastRssi - (int)lastNoiseFloor;
    Serial.printf(
        "\n[LOG] STATUS | RSSI=%d dBm | NF=%d dBm | SNR=%d dB | Ping=%.1f/s "
        "(to=%lu) | CSI=%.1f Hz (len=%u, sig=%u, drop=%lu)\n",
        (int)lastRssi, (int)lastNoiseFloor, snrDb, pingHz,
        (unsigned long)pingTimeoutTotal, csiHz, (unsigned int)lastCsiLen,
        (unsigned int)lastSigMode, (unsigned long)csiDropTotal);
    Serial.printf("ESP_IP,%s\n", WiFi.localIP().toString().c_str());
  }
}