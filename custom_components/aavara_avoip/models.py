"""Data models for the Aavara PB9700 AV over IP integration."""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any

from .const import MATRIX_SOURCE_TRADITIONAL, format_channel_id, normalize_mac


@dataclass
class SystemInfo:
    """Metadata and active runtime mode reported by the Master controller."""

    platform: str = "PB9700 Networked AV"
    role: str = "host"
    is_host: bool = True
    version: str = "Web 3.4.45"
    ip: str = ""
    mac: str | None = None
    uptime_seconds: int = 0
    free_mem_kb: int = 0
    box_matrix_data_source: str = MATRIX_SOURCE_TRADITIONAL
    dante_indep_audio_enable: bool = False
    effective_matrix_mode: str = MATRIX_SOURCE_TRADITIONAL
    ha_mode_setting: str = "follow_device"


@dataclass
class SenderNode:
    """Represents a PB9700 Transmitter (TX)."""

    key: str
    name: str
    ip: str
    channel: str
    status: str = "s_srv_on"
    mac: str | None = None
    online: bool = True
    raw_name: str = ""
    csv_name: str = ""

    @property
    def label(self) -> str:
        """Human-friendly selector label."""
        if self.name and self.name != f"TX {self.channel}":
            return f"{self.channel}: {self.name}"
        return f"{self.channel}: TX {self.channel}"


@dataclass
class ReceiverNode:
    """Represents a PB9700 Receiver (RX)."""

    key: str
    rx_id: str
    rx_label: str
    name: str
    ip: str
    mac: str | None = None
    status: str = "s_srv_on"
    online: bool = True
    channel_video: str = "0001"
    channel_audio: str = "0001"
    channel_usb: str = "0001"
    channel_serial: str = "0001"
    channel_ir: str = "0001"
    channel_cec: str = "0001"
    dante_device_name: str = ""
    dante_subscribed_tx: str = ""
    dante_subscribed_tx_audio: str = ""
    dante_subscribed_audio_ch: str = ""
    signage_running: bool = False
    signage_pip_active: bool = False
    signage_pip_coexist: bool = False
    signage_layout_hash: str = ""
    signage_video_mode: str = "off"

    def get_layer_channel(self, layer: str) -> str:
        """Return active 4-digit channel for a given matrix layer."""
        mapping = {
            "video": self.channel_video,
            "audio": self.channel_audio,
            "usb": self.channel_usb,
            "serial": self.channel_serial,
            "ir": self.channel_ir,
            "cec": self.channel_cec,
        }
        return mapping.get(layer, self.channel_video)

    def set_layer_channel(self, layer: str, channel: str) -> None:
        """Update one or all matrix layer channels."""
        norm = format_channel_id(channel)
        if layer in ("all", "z"):
            self.channel_video = norm
            self.channel_audio = norm
            self.channel_usb = norm
            self.channel_serial = norm
            self.channel_ir = norm
            self.channel_cec = norm
        elif layer in ("video", "v"):
            self.channel_video = norm
        elif layer in ("audio", "a"):
            self.channel_audio = norm
        elif layer in ("usb", "u"):
            self.channel_usb = norm
        elif layer in ("serial", "s", "rs232"):
            self.channel_serial = norm
        elif layer in ("ir", "r"):
            self.channel_ir = norm
        elif layer in ("cec", "c"):
            self.channel_cec = norm


@dataclass
class DanteChannel:
    """Single TX or RX channel on a Dante device."""

    index: int
    name: str
    canonical_name: str
    media_type: str = "audio"
    subscribed_device: str = ""
    subscribed_channel: str = ""
    status: str = ""


@dataclass
class DanteDevice:
    """Parsed Dante device from `/v1/audio/dante/devices`."""

    id: str
    name: str
    ip: str = ""
    is_tx: bool = False
    is_rx: bool = False
    has_video_tx: bool = False
    has_audio_tx: bool = False
    has_video_rx: bool = False
    connectivity: str = "OK"
    subscriptions: str = "OK"
    tx_channels: list[DanteChannel] = field(default_factory=list)
    rx_channels: list[DanteChannel] = field(default_factory=list)
    video_ch_name: str = "Video"
    audio_tx_names: list[str] = field(default_factory=list)
    subscribed_video_tx: str = ""
    subscribed_audio_tx: str = ""
    subscribed_audio_ch: str = ""


@dataclass
class SceneInfo:
    """Aavara scene preset."""

    scene_id: str
    name: str
    color: str = ""
    steps_count: int = 0


@dataclass
class CoordinatorData:
    """Unified state snapshot published to all Home Assistant entities."""

    system: SystemInfo = field(default_factory=SystemInfo)
    senders: dict[str, SenderNode] = field(default_factory=dict)
    receivers: dict[str, ReceiverNode] = field(default_factory=dict)
    dante_devices: dict[str, DanteDevice] = field(default_factory=dict)
    scenes: dict[str, SceneInfo] = field(default_factory=dict)
    aes67_routes: list[dict[str, str]] = field(default_factory=list)
    tcp_connected: bool = False
    last_scene_id: str | None = None
    last_event: str | None = None
    signage_active_count: int = 0
    extra: dict[str, Any] = field(default_factory=dict)

    # Precomputed active source maps based on single effective matrix mode
    source_options: list[str] = field(default_factory=list)
    audio_options: list[str] = field(default_factory=list)
    video_options: list[str] = field(default_factory=list)
    traditional_source_options: list[str] = field(default_factory=list)

    def resolve_receiver_by_any(self, ref: str) -> ReceiverNode | None:
        """Find a ReceiverNode by key, IP, MAC, rx_label ('RX1'), or name."""
        if not ref:
            return None
        q = ref.strip()
        if q in self.receivers:
            return self.receivers[q]
        q_mac = normalize_mac(q)
        q_lower = q.lower()
        for rx in self.receivers.values():
            if rx.ip == q or rx.rx_label.lower() == q_lower or rx.rx_id == q:
                return rx
            if q_mac and normalize_mac(rx.mac) == q_mac:
                return rx
            if rx.name.lower() == q_lower or (rx.dante_device_name and rx.dante_device_name.lower() == q_lower):
                return rx
        return None
