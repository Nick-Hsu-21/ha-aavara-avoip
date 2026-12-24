"""Camera platform exposing on-demand MJPEG snapshots and streams per PB9700 node."""

from __future__ import annotations

import asyncio
from typing import Any

import aiohttp
from aiohttp import web

from homeassistant.components.camera import Camera
from homeassistant.config_entries import ConfigEntry
from homeassistant.core import HomeAssistant
from homeassistant.helpers.aiohttp_client import (
    async_aiohttp_proxy_web,
    async_get_clientsession,
)
from homeassistant.helpers.entity_platform import AddEntitiesCallback

from .const import CONF_ENABLE_CAMERAS, DOMAIN, MATRIX_SOURCE_DANTE, normalize_mac
from .coordinator import AavaraDataUpdateCoordinator
from .entity import AavaraReceiverEntity, AavaraSenderEntity, bind_dynamic_entity_discovery


async def async_setup_entry(
    hass: HomeAssistant,
    entry: ConfigEntry,
    async_add_entities: AddEntitiesCallback,
) -> None:
    """Set up MJPEG preview camera entities when enabled."""
    if not entry.options.get(CONF_ENABLE_CAMERAS, True):
        return

    coordinator: AavaraDataUpdateCoordinator = hass.data[DOMAIN][entry.entry_id]

    bind_dynamic_entity_discovery(
        coordinator,
        async_add_entities,
        lambda: coordinator.data.receivers.keys(),
        lambda rx_key: [AavaraReceiverCamera(coordinator, rx_key)],
    )
    bind_dynamic_entity_discovery(
        coordinator,
        async_add_entities,
        lambda: coordinator.data.senders.keys(),
        lambda tx_key: [AavaraSenderCamera(coordinator, tx_key)],
    )


class _BaseAavaraMjpegCamera(Camera):
    """Shared lightweight MJPEG camera logic with zero background stream preloading."""

    _attr_name = "Video Preview"
    _attr_icon = "mdi:cctv"
    _attr_is_streaming = False

    def __init__(self, coordinator: AavaraDataUpdateCoordinator) -> None:
        super().__init__()
        self.coordinator = coordinator
        # Explicitly keep preload_stream disabled to protect AST1530 CPU/WiFi
        self._attr_use_stream_for_stills = False

    def _get_node_ip(self) -> str | None:
        raise NotImplementedError

    async def async_camera_image(
        self, width: int | None = None, height: int | None = None
    ) -> bytes | None:
        ip = self._get_node_ip()
        if not ip:
            return None
        return await self.coordinator.client.async_get_snapshot(ip)

    async def _proxy_mjpeg_from_ip(
        self, request: web.Request, ip: str, *, heal_on_error: bool = True
    ) -> web.StreamResponse | None:
        hd_param = str(request.query.get("hd", "")).lower()
        high_res = hd_param in ("1", "true", "high")
        stream_url = self.coordinator.client.get_mjpeg_stream_url(ip, high_res=high_res)
        session = async_get_clientsession(self.hass)
        timeout = aiohttp.ClientTimeout(total=None, connect=4.0, sock_connect=4.0, sock_read=10.0)
        stream_coro = session.get(stream_url, timeout=timeout)
        try:
            return await async_aiohttp_proxy_web(self.hass, request, stream_coro)
        except (aiohttp.ClientError, TimeoutError, asyncio.TimeoutError, web.HTTPBadGateway, web.HTTPGatewayTimeout):
            if heal_on_error and hasattr(self.hass, "async_create_task"):
                self.hass.async_create_task(
                    self.coordinator.client.record_mjpeg_failure_and_maybe_heal(ip)
                )
            return web.Response(status=502, text="Upstream MJPEG stream unavailable")

    async def handle_async_mjpeg_stream(
        self, request: web.Request
    ) -> web.StreamResponse | None:
        ip = self._get_node_ip()
        if not ip:
            return None
        return await self._proxy_mjpeg_from_ip(request, ip, heal_on_error=True)


class AavaraReceiverCamera(AavaraReceiverEntity, _BaseAavaraMjpegCamera):
    """MJPEG camera entity for a PB9700 RX node."""

    def __init__(self, coordinator: AavaraDataUpdateCoordinator, rx_key: str) -> None:
        AavaraReceiverEntity.__init__(self, coordinator, rx_key)
        _BaseAavaraMjpegCamera.__init__(self, coordinator)
        self._attr_unique_id = f"{coordinator.entry.entry_id}_rx_{rx_key}_camera"

    def _get_node_ip(self) -> str | None:
        rx = self.receiver
        return rx.ip if rx and rx.ip and rx.online else None

    @property
    def extra_state_attributes(self) -> dict[str, Any]:
        rx = self.receiver
        if not rx:
            return {"aavara_role": "rx", "rx_key": self.rx_key}
        return {
            "aavara_role": "rx",
            "rx_key": self.rx_key,
            "rx_id": rx.rx_id,
            "rx_label": rx.rx_label,
            "node_name": rx.name,
            "ip_address": rx.ip,
            "online": rx.online,
            "dante_device_name": rx.dante_device_name,
        }


class AavaraSenderCamera(AavaraSenderEntity, _BaseAavaraMjpegCamera):
    """MJPEG camera entity for a PB9700 TX node."""

    def __init__(self, coordinator: AavaraDataUpdateCoordinator, tx_key: str) -> None:
        AavaraSenderEntity.__init__(self, coordinator, tx_key)
        _BaseAavaraMjpegCamera.__init__(self, coordinator)
        self._attr_unique_id = f"{coordinator.entry.entry_id}_tx_{tx_key}_camera"

    def _get_node_ip(self) -> str | None:
        tx = self.sender
        return tx.ip if tx and tx.ip and tx.online else None

    def _resolve_dante_tx_name(self) -> str:
        tx = self.sender
        if not tx:
            return ""
        tx_mac = normalize_mac(tx.mac)
        mac6 = tx_mac[-6:] if tx_mac else ""
        tx_names = {n.lower() for n in (tx.name, tx.raw_name) if n}
        for ddev in self.coordinator.data.dante_devices.values():
            if not ddev.is_tx:
                continue
            if tx.ip and ddev.ip and tx.ip == ddev.ip:
                return ddev.name
            d_clean = "".join(ch for ch in ddev.id if ch.isalnum()).lower()
            if tx_mac and tx_mac in d_clean:
                return ddev.name
            d_lower = ddev.name.lower()
            if d_lower in tx_names or (mac6 and mac6 in d_lower):
                return ddev.name
        return ""

    def _find_tuned_rx_ip(self) -> str | None:
        """Return IP of an online RX currently decoding this TX (fallback for DCI 4K etc.)."""
        tx = self.sender
        if not tx:
            return None
        dante_name = self._resolve_dante_tx_name().lower()
        for rx in self.coordinator.data.receivers.values():
            if not rx.online or not rx.ip:
                continue
            if tx.channel and rx.channel_video == tx.channel:
                return rx.ip
            if dante_name and rx.dante_subscribed_tx and rx.dante_subscribed_tx.lower() == dante_name:
                return rx.ip
        return None

    async def async_camera_image(
        self, width: int | None = None, height: int | None = None
    ) -> bytes | None:
        data = await super().async_camera_image(width, height)
        if data is not None:
            return data
        rx_ip = self._find_tuned_rx_ip()
        if rx_ip:
            return await self.coordinator.client.async_get_snapshot(rx_ip)
        return None

    async def handle_async_mjpeg_stream(
        self, request: web.Request
    ) -> web.StreamResponse | None:
        tx_ip = self._get_node_ip()
        if tx_ip and self.coordinator.client.is_mjpeg_degraded(tx_ip):
            rx_ip = self._find_tuned_rx_ip()
            if rx_ip:
                return await self._proxy_mjpeg_from_ip(request, rx_ip, heal_on_error=False)
        return await super().handle_async_mjpeg_stream(request)

    @property
    def extra_state_attributes(self) -> dict[str, Any]:
        tx = self.sender
        if not tx:
            return {"aavara_role": "tx", "tx_key": self.tx_key}
        dante_name = self._resolve_dante_tx_name()
        effective_mode = self.coordinator.data.system.effective_matrix_mode
        active_source = dante_name if (effective_mode == MATRIX_SOURCE_DANTE and dante_name) else tx.label
        return {
            "aavara_role": "tx",
            "tx_key": self.tx_key,
            "channel": tx.channel,
            "node_name": tx.name,
            "source_label": tx.label,
            "dante_tx_name": dante_name,
            "active_source_option": active_source,
            "ip_address": tx.ip,
            "online": tx.online,
        }
