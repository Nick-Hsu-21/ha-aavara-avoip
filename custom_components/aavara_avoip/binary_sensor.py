"""Binary sensor platform for TCP 5800 push health and node online status."""

from __future__ import annotations

from homeassistant.components.binary_sensor import (
    BinarySensorDeviceClass,
    BinarySensorEntity,
)
from homeassistant.config_entries import ConfigEntry
from homeassistant.const import EntityCategory
from homeassistant.core import HomeAssistant
from homeassistant.helpers.entity_platform import AddEntitiesCallback

from .const import DOMAIN
from .coordinator import AavaraDataUpdateCoordinator
from .entity import (
    AavaraMasterEntity,
    AavaraReceiverEntity,
    AavaraSenderEntity,
    bind_dynamic_entity_discovery,
)


async def async_setup_entry(
    hass: HomeAssistant,
    entry: ConfigEntry,
    async_add_entities: AddEntitiesCallback,
) -> None:
    """Set up PB9700 connectivity binary sensors."""
    coordinator: AavaraDataUpdateCoordinator = hass.data[DOMAIN][entry.entry_id]
    async_add_entities([AavaraTcpPushBinarySensor(coordinator)])

    bind_dynamic_entity_discovery(
        coordinator,
        async_add_entities,
        lambda: coordinator.data.senders.keys(),
        lambda tx_key: [AavaraSenderOnlineSensor(coordinator, tx_key)],
    )
    bind_dynamic_entity_discovery(
        coordinator,
        async_add_entities,
        lambda: coordinator.data.receivers.keys(),
        lambda rx_key: [
            AavaraReceiverOnlineSensor(coordinator, rx_key),
            AavaraReceiverSignageActiveSensor(coordinator, rx_key),
        ],
    )


class AavaraTcpPushBinarySensor(AavaraMasterEntity, BinarySensorEntity):
    """Indicates real-time TCP port 5800 push socket connectivity."""

    _attr_name = "TCP Push Link"
    _attr_device_class = BinarySensorDeviceClass.CONNECTIVITY
    _attr_entity_category = EntityCategory.DIAGNOSTIC

    def __init__(self, coordinator: AavaraDataUpdateCoordinator) -> None:
        super().__init__(coordinator)
        self._attr_unique_id = f"{coordinator.entry.entry_id}_master_tcp_push"

    @property
    def is_on(self) -> bool:
        return self.coordinator.data.tcp_connected


class AavaraSenderOnlineSensor(AavaraSenderEntity, BinarySensorEntity):
    """Indicates whether a TX node is online on the AV network."""

    _attr_name = "Online"
    _attr_device_class = BinarySensorDeviceClass.CONNECTIVITY
    _attr_entity_category = EntityCategory.DIAGNOSTIC

    def __init__(self, coordinator: AavaraDataUpdateCoordinator, tx_key: str) -> None:
        super().__init__(coordinator, tx_key)
        self._attr_unique_id = f"{coordinator.entry.entry_id}_tx_{tx_key}_online"

    @property
    def is_on(self) -> bool:
        tx = self.sender
        return bool(tx and tx.online)


class AavaraReceiverOnlineSensor(AavaraReceiverEntity, BinarySensorEntity):
    """Indicates whether an RX node is online on the AV network."""

    _attr_name = "Online"
    _attr_device_class = BinarySensorDeviceClass.CONNECTIVITY
    _attr_entity_category = EntityCategory.DIAGNOSTIC

    def __init__(self, coordinator: AavaraDataUpdateCoordinator, rx_key: str) -> None:
        super().__init__(coordinator, rx_key)
        self._attr_unique_id = f"{coordinator.entry.entry_id}_rx_{rx_key}_online"

    @property
    def is_on(self) -> bool:
        rx = self.receiver
        return bool(rx and rx.online)


class AavaraReceiverSignageActiveSensor(AavaraReceiverEntity, BinarySensorEntity):
    """Indicates whether Digital Signage overlay is currently active on an RX."""

    _attr_name = "Digital Signage Active"
    _attr_icon = "mdi:monitor-dashboard"

    def __init__(self, coordinator: AavaraDataUpdateCoordinator, rx_key: str) -> None:
        super().__init__(coordinator, rx_key)
        self._attr_unique_id = f"{coordinator.entry.entry_id}_rx_{rx_key}_signage_active"

    @property
    def is_on(self) -> bool:
        rx = self.receiver
        return bool(rx and rx.signage_running)

    @property
    def extra_state_attributes(self) -> dict[str, object]:
        rx = self.receiver
        if not rx:
            return {}
        return {
            "pip_active": rx.signage_pip_active,
            "pip_coexist": rx.signage_pip_coexist,
            "layout_hash": rx.signage_layout_hash,
            "video_mode": rx.signage_video_mode,
        }
