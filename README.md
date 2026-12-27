# Aavara PB9700 AV over IP Integration for Home Assistant

[![Validate](https://github.com/Nick-Hsu-21/ha-aavara-avoip/actions/workflows/validate.yaml/badge.svg)](https://github.com/Nick-Hsu-21/ha-aavara-avoip/actions/workflows/validate.yaml)
[![hacs_badge](https://img.shields.io/badge/HACS-Default-41BDF5.svg?style=flat-square)](https://github.com/hacs/integration)
[![Open your Home Assistant instance and open a repository inside the Home Assistant Community Store.](https://my.home-assistant.io/badges/hacs_repository.svg)](https://my.home-assistant.io/redirect/hacs_repository/?owner=Nick-Hsu-21&repository=ha-aavara-avoip&category=integration)

Official Home Assistant custom integration (`custom_components/aavara_avoip`) for **Aavara PB9700 Networked AV over IP** systems.

## Key Capabilities

- **Zero External Dependencies**: Pure Home Assistant built-in libraries (`aiohttp`, `asyncio`, `voluptuous`), works completely offline in air-gapped LANs.
- **Hybrid Real-Time Synchronization (`local_push`)**:
  - Persistent TCP Port `5800` event subscription pushes channel switches, TX channel reassignments, Dante route changes, Scene recalls, CEC/IR events, and matrix mode flips in milliseconds.
  - Background HTTP reconciliation (`5s`–`300s`, default `15s`) catches direct Dante Controller or hardware front-panel button changes automatically.
  - 3.5-second optimistic lock prevents UI snap-back during hardware switching.
- **Strict Single-Source Matrix Mode (No Mixed Data)**:
  - Explicitly choose between **Traditional Matrix Setup / CSV Only** (`traditional`) and **Dante AV Only** (`dante_av`) in Home Assistant Integration Options (no Follow Master / Bidirectional Sync).
  - Switching modes clears all cached data and purges previous TX/RX devices & entities before loading the new source's clean dataset; device names strictly follow CSV (`traditional`) or Dante AV (`dante_av`).
  - Automatic registry reconciliation prunes stale/ghost duplicate TX or RX nodes created during transient offline polls.
  - Supports **Dante Independent Audio Breakaway** (exposes `[Audio] ...` options in `media_player` source lists, plus `sound_mode` and dedicated `select.<rx>_audio_source`).
- **Full AV & Pro Control Entities**:
  - `media_player`: Per-RX matrix selector, `sound_mode` audio breakaway, CEC power (`assumed_state: true`).
  - `select`: Per-RX `video_source`, `audio_source`, `usb_source`, `serial_source`, `ir_source`, `cec_source`.
  - `camera`: On-demand MJPEG preview & snapshot per TX/RX (`:8080`, zero background transcoding/preload).
  - `scene`, `button`, `switch`, `number`, `sensor`, `binary_sensor`, plus Pro-AV services (`send_cec`, `send_ir`, `send_rs232`, `send_osd`, `switch_discrete`, `dante_subscribe`, `yamaha_*`, `bose_*`, `play_follow_audio`).
- **Follow-RX Audio Proxy & Monitor (`v1.3.0`)**:
  - Single-upstream shared TX `:8082/pcm` proxy (`TxAudioFeed`) with automatic `44.1 -> 48 kHz` resampling (`libsoxr` / `swr` fallback) and 5-second idle reap.
  - Persistent `FollowAudioStream` per RX with a 20 ms silence pacemaker and `<200 ms` TX switchover so listeners and speakers stay connected across channel changes, plus automatic detection of `third_party_dante_source`.
  - Dual-token security: authenticated 15-minute **Token A** (`/api/aavara_avoip/audio/stream_token`) for 4G/remote Web UI playback, and persistent HMAC **Token B** (`follow_audio_mp3_url`) restricted to direct **RFC1918 LAN** clients with any reverse-proxy headers (`X-Forwarded-For`, `Forwarded`, `CF-Connecting-IP`, `X-Real-IP`) rejected (`403 Forbidden`). Secret rotation (`rotate_audio_secret`) is available in Integration Options.
- **Built-in Lovelace Custom Card (`custom:aavara-av-matrix-card`, v1.3.0)**:
  - Automatically hosted at `/aavara_avoip/aavara-av-matrix-card.js?v=1.3.0` (zero manual `/config/www/` copy required).
  - Defaults to `preview_mode: live` for visual TX/RX MJPEG monitoring on the HA Companion app.
  - **Mobile RX Focus View**:
    - **Portrait**: Sticky top live RX MJPEG stream paired with a scrollable bottom grid of selectable TX live MJPEG streams (1-tap channel switch + All/Video/Audio/USB breakaway).
    - **Landscape (Auto-Detected)**: Switches the focused RX live MJPEG stream into fullscreen HD detail view (`&hd=1` -> AST1530 `1280×720 q=95`) while pausing all TX streams to preserve bandwidth and HTTP connection slots.
    - **Audio Monitor (v1.3.0)**: Speaker toggle + volume slider, low-latency Web Audio API `.pcm` primary engine (with adaptive watermark & HD offset compensation) + HTML5 `<audio>` `.mp3` fallback (with Token A auto-refresh & 2.4 GHz Wi-Fi underrun hint), `Follow: Audio / Video` breakaway toggle, collapsible audio settings (`localStorage` A/V sync slider `50–450 ms`), plus iOS hardware silent-switch bypass and call-interruption resume.

---

## Mobile App AV Matrix Setup (手機 HA App 兩套即用方案)

### Option 1 (Recommended): Zero-Config Custom AV Matrix Card (`custom:aavara-av-matrix-card`)
1. Install `custom_components/aavara_avoip/` (`v1.3.0+`) and restart Home Assistant. The card JS module registers automatically.
2. In HA App -> **Dashboard -> Edit -> Add Card -> Manual (YAML)** (or Card Picker **Aavara PB9700 AV Matrix**):
   ```yaml
   type: custom:aavara-av-matrix-card
   title: Aavara AV Matrix
   preview_mode: live
   show_scenes: true
   show_breakaway: true
   ```
3. Optional config keys: `rx_entities` (explicit list of `media_player.*`), `tx_cameras` (explicit list of `camera.*`).
4. *Manual fallback*: If your HA instance uses restricted custom panels without auto-loaded extra JS, copy `www/aavara-av-matrix-card.js` to `/config/www/` and add `/local/aavara-av-matrix-card.js` (type: JavaScript Module) under **Settings -> Dashboards -> Resources**.

### Option 2: Built-In Cards Tap-to-Switch Template (方法二：純內建卡片範本)
1. Copy [`packages/aavara_tap_to_switch.yaml`](packages/aavara_tap_to_switch.yaml) into `/config/packages/` and enable `packages: !include_dir_named packages` in `configuration.yaml`.
2. Update `options` inside `input_select.aavara_target_rx` with your RX entity suffixes (e.g. `ke_ting_dian_shi`, `bedroom_tv`).
3. Copy either View from [`mobile_av_matrix_dashboard.yaml`](mobile_av_matrix_dashboard.yaml) into a Dashboard raw YAML editor: **Tap** any TX MJPEG card to route to the selected RX, **Long-press** for fullscreen Live MJPEG stream!

---

## Installation (線上商店與離線安裝)

### Method 1: HACS Store (Recommended for Online System Integrators)
1. Click the **Open Repository in My Home Assistant** badge above, or open **HACS -> Integrations** in Home Assistant and search for **Aavara PB9700 AV over IP**.
2. Click **Download**, select the latest release, and restart Home Assistant.
3. PB9700 controllers on the same VLAN are discovered automatically via **SSDP**, or add manually under **Settings -> Devices & Services -> Add Integration -> Aavara PB9700 AV over IP**.

> *Before `hacs/default` approval or for staging forks*: open **HACS -> Integrations -> Three dots -> Custom repositories**, add `https://github.com/Nick-Hsu-21/ha-aavara-avoip` with category **Integration**, then install.

### Method 2: Download ZIP Directly from Master Web UI (Air-Gapped / Offline LANs)
1. Open the Aavara PB9700 Master Controller Web UI -> **System Settings** -> **Voice Control**.
2. Click **Download Home Assistant Driver (.zip)** (downloads `aavara_avoip_ha_driver.zip`).
3. Extract `custom_components/aavara_avoip/` into your Home Assistant `/config/custom_components/aavara_avoip/` directory.
4. Restart Home Assistant, then go to **Settings -> Devices & Services -> Add Integration -> Aavara PB9700 AV over IP**.

---

## External LAN Speakers & Follow-RX Blueprint (Sonos / Google Cast / HomePod)

Each PB9700 Receiver `media_player` entity exposes `follow_audio_mp3_url`, `follow_audio_video_mp3_url`, `follow_audio_tx_ip`, `follow_audio_status`, and `tx_audio_status`. You can also call the `aavara_avoip.play_follow_audio` service manually or bind a 1:1 room speaker with [`blueprints/automation/aavara_avoip_follow_rx_audio.yaml`](blueprints/automation/aavara_avoip_follow_rx_audio.yaml):

1. Import or copy `blueprints/automation/aavara_avoip_follow_rx_audio.yaml` into `/config/blueprints/automation/`.
2. Select one **Aavara PB9700 Receiver (`aavara_rx`)** and one **External LAN Speaker (`target_speaker`)**:
   - **Sonos**: Direct LAN `.mp3` stream URL support (including `HEAD` + `Accept-Ranges: none` compatibility).
   - **Google Cast** (Nest Audio / Google Home / Chromecast): Direct LAN `.mp3` streaming via HA built-in `cast`.
   - **HomePod / AirPlay**: Supported via HA `apple_tv` or **Music Assistant** (recommended for continuous HTTP MP3 streams and multi-HomePod grouping).
3. Optional **`idle_auto_stop_hours`** (default `0` = unlimited): automatically stops external speaker playback after the configured hours.

> **Physical TV Echo Warning**: AST1530 RX HDMI output latency is **<16 ms**, whereas Wi-Fi smart speakers buffer **500–2000 ms**. Always mute the physical TV when using Wi-Fi speakers for Follow-RX audio; if both TV and ceiling/external speakers must play simultaneously without echo, use **Dante** or **AES67** speakers (<5 ms).

### Network & Reverse Proxy Requirements
- **LAN Token B (`follow_audio_mp3_url`)** is restricted to direct **RFC1918** private IP requests without reverse-proxy forwarding headers (`X-Forwarded-For`, `Forwarded`, `CF-Connecting-IP`, `X-Real-IP`).
- If your Home Assistant instance is exposed externally over HTTPS via Nginx / Cloudflare Tunnel / reverse proxy, keep HA Core's local HTTP port `:8123` directly reachable on the LAN and set Home Assistant **Settings -> System -> Network -> Home Assistant URL -> Local network** to `http://<ha_lan_ip>:8123` so external LAN speakers receive a direct HTTP LAN URL.
- If a Token B URL is accidentally leaked on your LAN, open **Integration Options -> Rotate Follow-RX Audio Signing Secret (`rotate_audio_secret`)** to invalidate all previously issued URLs immediately.

---

## Sizing & Hardware Recommendations

| Workload / Topology | Recommended Hardware / Setting | Notes |
| :--- | :--- | :--- |
| **Card Audio (`.pcm`) + External Speakers (`.mp3`)** | **Raspberry Pi 4 / HA Green / HA Yellow** | `.pcm` uses zero transcoding; each `.mp3` Follow-RX stream uses ~1–3% CPU of one core (`ffmpeg`). |
| **HomeKit Camera Bridge (`go2rtc` H.264 + Opus, ≥ 4 streams)** | **Intel N100 / x86 Mini PC** (or VAAPI / QSV HW accel) | AST1530 TX `:8082/pcm` + RX `:8080` MJPEG require host transcoding for HomeKit IP Camera (`0x110`). |
| **Dual-HA Active/Standby Cluster** | Set TX `a_http_audio_max_clients` to **`4–6`** (default `4`) | Prevents HTTP `503` if both primary and standby HA hosts temporarily subscribe to the same TX during failover. |

---

## Digital Signage & PiP Coexistence (`v1.4.0`)

- **Master & Per-RX Entities**:
  - `binary_sensor` **Digital Signage Active** per RX (with `pip_active`, `pip_coexist`, `layout_hash`, and `video_mode` attributes).
  - Master buttons: **Show Welcome Signage**, **Emergency Evacuation Banner**, **Clear All Signage**, plus per-RX **Clear Signage**.
- **Home Assistant Services**:
  - `aavara_avoip.signage_alert`: Trigger welcome/evacuation banners (`targets`, `preset`, `text`, `ttl_sec`) or pull a layout `hash`, coexisting seamlessly alongside active PiP layouts.
  - `aavara_avoip.signage_clear`: Clear signage overlays on target RXs (`targets: "all"` or comma-separated IPs).
  - `aavara_avoip.signage_alpha`: Set global overlay opacity (`alpha: 0..31`).

