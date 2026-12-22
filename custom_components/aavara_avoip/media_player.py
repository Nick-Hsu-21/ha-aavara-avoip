"""Media Player platform representing each PB9700 Receiver (RX)."""

from __future__ import annotations

from typing import Any

from homeassistant.components.media_player import (
    MediaPlayerDeviceClass,
    MediaPlayerEntity,
    MediaPlayerEntityFeature,
    MediaPlayerState,
)
from homeassistant.config_entries import ConfigEntry
from homeassistant.core import HomeAssistant
from homeassistant.helpers.entity_platform import AddEntitiesCallback

from .audio_proxy import AavaraAudioProxyManager, resolve_rx_audio_target
from .const import AUDIO_PROXY_MANAGER_KEY, DOMAIN
from .coordinator import AavaraDataUpdateCoordinator
from .entity import AavaraReceiverEntity, bind_dynamic_entity_discovery


async def async_setup_entry(
    hass: HomeAssistant,
    entry: ConfigEntry,
    async_add_entities: AddEntitiesCallback,
) -> None:
    """Set up PB9700 RX media players."""
    coordinator: AavaraDataUpdateCoordinator = hass.data[DOMAIN][entry.entry_id]
    bind_dynamic_entity_discovery(
        coordinator,
        async_add_entities,
        lambda: coordinator.data.receivers.keys(),
        lambda rx_key: [AavaraReceiverMediaPlayer(coordinator, rx_key)],
    )


class AavaraReceiverMediaPlayer(AavaraReceiverEntity, MediaPlayerEntity):
    """Represents a PB9700 Receiver display/sink endpoint."""

    _attr_device_class = MediaPlayerDeviceClass.RECEIVER
    _attr_assumed_state = True
    _attr_supported_features = (
        MediaPlayerEntityFeature.SELECT_SOURCE
        | MediaPlayerEntityFeature.SELECT_SOUND_MODE
        | MediaPlayerEntityFeature.TURN_ON
        | MediaPlayerEntityFeature.TURN_OFF
    )
    _attr_name = None  # Use RX device name cleanly

    def __init__(self, coordinator: AavaraDataUpdateCoordinator, rx_key: str) -> None:
        super().__init__(coordinator, rx_key)
        self._attr_unique_id = f"{coordinator.entry.entry_id}_rx_{rx_key}_media_player"
        self._assumed_power = True

    @property
    def state(self) -> MediaPlayerState:
        rx = self.receiver
        if not rx or not rx.online:
            return MediaPlayerState.OFF
        return MediaPlayerState.ON if self._assumed_power else MediaPlayerState.STANDBY

    @property
    def source_list(self) -> list[str]:
        return self.coordinator.data.source_options

    @property
    def source(self) -> str | None:
        rx = self.receiver
        if not rx:
            return None
        return self.coordinator.get_receiver_current_source(rx)

    @property
    def sound_mode_list(self) -> list[str]:
        return self.coordinator.data.audio_options

    @property
    def sound_mode(self) -> str | None:
        rx = self.receiver
        if not rx:
            return None
        return self.coordinator.get_receiver_current_sound_mode(rx)

    @property
    def extra_state_attributes(self) -> dict[str, Any]:
        rx = self.receiver
        if not rx:
            return {}
        target_audio = resolve_rx_audio_target(self.coordinator.data, rx, follow="audio")
        tx_status_map = self.coordinator.data.extra.get("tx_audio_status", {})
        tx_audio_status = tx_status_map.get(target_audio.tx_ip) if (isinstance(tx_status_map, dict) and target_audio.tx_ip) else None

        mgr: AavaraAudioProxyManager | None = self.coordinator.hass.data.get(AUDIO_PROXY_MANAGER_KEY) if self.coordinator.hass else None
        follow_audio_mp3_url = (
            mgr.build_follow_mp3_url(self.coordinator.entry, self.rx_key, follow="audio")
            if mgr is not None
            else None
        )
        follow_video_mp3_url = (
            mgr.build_follow_mp3_url(self.coordinator.entry, self.rx_key, follow="video")
            if mgr is not None
            else None
        )

        return {
            "aavara_role": "rx",
            "rx_key": self.rx_key,
            "active_matrix_mode": self.coordinator.data.system.effective_matrix_mode,
            "dante_indep_audio_enable": self.coordinator.data.system.dante_indep_audio_enable,
            "ip_address": rx.ip,
            "rx_id": rx.rx_id,
            "rx_label": rx.rx_label,
            "mac": rx.mac,
            "channel_video": rx.channel_video,
            "channel_audio": rx.channel_audio,
            "channel_usb": rx.channel_usb,
            "channel_serial": rx.channel_serial,
            "channel_ir": rx.channel_ir,
            "channel_cec": rx.channel_cec,
            "dante_device_name": rx.dante_device_name,
            "dante_subscribed_tx": rx.dante_subscribed_tx,
            "dante_subscribed_tx_audio": rx.dante_subscribed_tx_audio,
            "mjpeg_stream_url": self.coordinator.client.get_mjpeg_stream_url(rx.ip) if rx.ip else None,
            "follow_audio_mp3_url": follow_audio_mp3_url,
            "follow_audio_video_mp3_url": follow_video_mp3_url,
            "follow_audio_tx_ip": target_audio.tx_ip,
            "follow_audio_status": target_audio.status,
            "tx_audio_status": tx_audio_status,
        }

    async def async_select_source(self, source: str) -> None:
        await self.coordinator.async_select_source(self.rx_key, source)

    async def async_select_sound_mode(self, sound_mode: str) -> None:
        await self.coordinator.async_select_sound_mode(self.rx_key, sound_mode)

    async def async_turn_on(self) -> None:
        rx = self.receiver
        if not rx:
            return
        self._assumed_power = True
        self.async_write_ha_state()
        await self.coordinator.client.async_device_control(rx.ip or rx.rx_label, "cec", action="power_on_tv")

    async def async_turn_off(self) -> None:
        rx = self.receiver
        if not rx:
            return
        self._assumed_power = False
        self.async_write_ha_state()
        await self.coordinator.client.async_device_control(rx.ip or rx.rx_label, "cec", action="standby")
