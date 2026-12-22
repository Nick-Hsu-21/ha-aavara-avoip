"""Constants for the Aavara PB9700 AV over IP integration."""

from __future__ import annotations

from homeassistant.const import Platform

DOMAIN = "aavara_avoip"
MANUFACTURER = "Aavara"
DEFAULT_MODEL_MASTER = "PB9700 AVoIP Master"
DEFAULT_MODEL_RX = "PB9700 Receiver"
DEFAULT_MODEL_TX = "PB9700 Transmitter"

CONF_HOST = "host"
CONF_HTTP_PORT = "http_port"
CONF_TCP_PORT = "tcp_port"
CONF_USE_HTTPS = "use_https"
CONF_POLL_INTERVAL = "poll_interval"
CONF_MJPEG_PORT = "mjpeg_port"
CONF_MATRIX_SOURCE_MODE = "matrix_source_mode"
CONF_ENABLE_CAMERAS = "enable_cameras"
CONF_ENABLE_AUDIO_SERVICES = "enable_audio_services"
CONF_AUDIO_PORT = "audio_port"
CONF_AUDIO_SIGN_SECRET = "audio_sign_secret"
CONF_ROTATE_AUDIO_SECRET = "rotate_audio_secret"

DEFAULT_HTTP_PORT = 80
DEFAULT_TCP_PORT = 5800
DEFAULT_MJPEG_PORT = 8080
DEFAULT_AUDIO_PORT = 8082
DEFAULT_POLL_INTERVAL = 15
MIN_POLL_INTERVAL = 5
MAX_POLL_INTERVAL = 300

MATRIX_SOURCE_TRADITIONAL = "traditional"
MATRIX_SOURCE_DANTE = "dante_av"

MODE_FOLLOW_DEVICE = "follow_device"
MODE_TRADITIONAL = MATRIX_SOURCE_TRADITIONAL
MODE_DANTE = MATRIX_SOURCE_DANTE

DATA_SOURCE_MODE_OPTIONS = [
    MODE_FOLLOW_DEVICE,
    MODE_TRADITIONAL,
    MODE_DANTE,
]

MATRIX_ACTIVE_SOURCE_OPTIONS = [
    MATRIX_SOURCE_TRADITIONAL,
    MATRIX_SOURCE_DANTE,
]

OPTIMISTIC_LOCK_SECONDS = 3.5
HTTP_CONCURRENCY_LIMIT = 2
REQUEST_TIMEOUT_SECONDS = 8
TCP_KEEPALIVE_INTERVAL = 35
TCP_RECONNECT_MIN = 2
TCP_RECONNECT_MAX = 30
SNAPSHOT_CACHE_SECONDS = 1.0

AUDIO_STREAM_TOKEN_TTL = 900
AUDIO_IDLE_REAP_SECONDS = 5.0
AUDIO_PACEMAKER_INTERVAL = 0.02
AUDIO_PACEMAKER_STALE_THRESHOLD = 0.04
AUDIO_PCM_20MS_BYTES = 3840
AUDIO_CLIENT_WRITE_TIMEOUT = 5.0
AUDIO_PROXY_MANAGER_KEY = f"{DOMAIN}_audio_proxy"
AUDIO_VIEWS_REGISTERED_KEY = f"{DOMAIN}_audio_views_registered"

PLATFORMS: list[Platform] = [
    Platform.MEDIA_PLAYER,
    Platform.SELECT,
    Platform.CAMERA,
    Platform.SCENE,
    Platform.SENSOR,
    Platform.BINARY_SENSOR,
    Platform.SWITCH,
    Platform.NUMBER,
    Platform.BUTTON,
]

# Bus events & service names
EVENT_AAVARA_PUSH = f"{DOMAIN}_event"

SERVICE_SEND_CEC = "send_cec"
SERVICE_SEND_IR = "send_ir"
SERVICE_SEND_RS232 = "send_rs232"
SERVICE_SEND_OSD = "send_osd"
SERVICE_SWITCH_DISCRETE = "switch_discrete"
SERVICE_SET_MATRIX_SOURCE = "set_matrix_source"
SERVICE_DANTE_SUBSCRIBE = "dante_subscribe"
SERVICE_SET_DANTE_NAME = "set_dante_name"
SERVICE_YAMAHA_FADER = "yamaha_fader"
SERVICE_YAMAHA_MUTE = "yamaha_mute"
SERVICE_BOSE_GAIN = "bose_gain"
SERVICE_BOSE_MUTE = "bose_mute"
SERVICE_BOSE_PRESET = "bose_preset"
SERVICE_PLAY_FOLLOW_AUDIO = "play_follow_audio"
SERVICE_SIGNAGE_ALERT = "signage_alert"
SERVICE_SIGNAGE_CLEAR = "signage_clear"
SERVICE_SIGNAGE_ALPHA = "signage_alpha"

SERVICE_LAYER_MAP: dict[str, str] = {
    "all": "z",
    "video": "v",
    "audio": "a",
    "usb": "u",
    "serial": "s",
    "rs232": "s",
    "ir": "r",
    "cec": "c",
}


def format_channel_id(raw: str | int | None) -> str:
    """Normalize numeric channel IDs to zero-padded 4-digit strings."""
    if raw is None:
        return "0001"
    s = str(raw).strip()
    if not s:
        return "0001"
    if s.isdigit():
        return f"{int(s):04d}"
    return s


def normalize_mac(raw_mac: str | None) -> str | None:
    """Normalize MAC addresses to lowercase hex without delimiters."""
    if not raw_mac:
        return None
    cleaned = "".join(ch for ch in raw_mac if ch.isalnum()).lower()
    if len(cleaned) == 12:
        return cleaned
    return None
