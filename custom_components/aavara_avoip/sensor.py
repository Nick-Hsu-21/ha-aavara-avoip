"""Sensor platform for Master telemetry, TX channels, and RX active source status."""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass
from typing import Any

from homeassistant.components.sensor import (
    SensorDeviceClass,
    SensorEntity,
    SensorEntityDescription,
    SensorStateClass,
)
from homeassistant.config_entries import ConfigEntry
from homeassistant.const import EntityCategory, UnitOfInformation, UnitOfTime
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
from .models import CoordinatorData, ReceiverNode, SenderNode


@dataclass(frozen=True, kw_only=True)
class AavaraMasterSensorDescription(SensorEntityDescription):
    """Describes a Master controller diagnostic/telemetry sensor."""

    value_fn: Callable[[CoordinatorData], Any]


MASTER_SENSORS: tuple[AavaraMasterSensorDescription, ...] = (
    AavaraMasterSensorDescription(
        key="uptime",
        name="Uptime",
        device_class=SensorDeviceClass.DURATION,
        native_unit_of_measurement=UnitOfTime.SECONDS,
        state_class=SensorStateClass.TOTAL_INCREASING,
        entity_category=EntityCategory.DIAGNOSTIC,
        value_fn=lambda data: data.system.uptime_seconds,
    ),
    AavaraMasterSensorDescription(
        key="free_memory",
        name="Free Memory",
        device_class=SensorDeviceClass.DATA_SIZE,
        native_unit_of_measurement=UnitOfInformation.KILOBYTES,
        state_class=SensorStateClass.MEASUREMENT,
        entity_category=EntityCategory.DIAGNOSTIC,
        value_fn=lambda data: data.system.free_mem_kb,
    ),
    AavaraMasterSensorDescription(
        key="tx_count",
        name="TX Nodes",
        icon="mdi:video-input-component",
        state_class=SensorStateClass.MEASUREMENT,
        value_fn=lambda data: len(data.senders),
    ),
    AavaraMasterSensorDescription(
        key="rx_count",
        name="RX Nodes",
        icon="mdi:monitor-multiple",
        state_class=SensorStateClass.MEASUREMENT,
        value_fn=lambda data: len(data.receivers),
    ),
    AavaraMasterSensorDescription(
        key="active_matrix_mode",
        name="Effective Matrix Mode",
        icon="mdi:matrix",
        value_fn=lambda data: data.system.effective_matrix_mode,
    ),
    AavaraMasterSensorDescription(
        key="last_scene",
        name="Last Recalled Scene",
        icon="mdi:palette-outline",
        value_fn=lambda data: data.last_scene_id,
    ),
)


@dataclass(frozen=True, kw_only=True)
class AavaraSenderSensorDescription(SensorEntityDescription):
    """Describes a TX node sensor."""

    value_fn: Callable[[SenderNode], Any]


SENDER_SENSORS: tuple[AavaraSenderSensorDescription, ...] = (
    AavaraSenderSensorDescription(
        key="channel",
        name="TX Channel",
        icon="mdi:broadcast",
        value_fn=lambda tx: tx.channel,
    ),
    AavaraSenderSensorDescription(
        key="status",
        name="Node Status",
        icon="mdi:state-machine",
        entity_category=EntityCategory.DIAGNOSTIC,
        value_fn=lambda tx: tx.status,
    ),
    AavaraSenderSensorDescription(
        key="ip_address",
        name="IP Address",
        icon="mdi:ip-network",
        entity_category=EntityCategory.DIAGNOSTIC,
        value_fn=lambda tx: tx.ip,
    ),
)


@dataclass(frozen=True, kw_only=True)
class AavaraReceiverSensorDescription(SensorEntityDescription):
    """Describes an RX node sensor."""

    value_fn: Callable[[AavaraDataUpdateCoordinator, ReceiverNode], Any]


RECEIVER_SENSORS: tuple[AavaraReceiverSensorDescription, ...] = (
    AavaraReceiverSensorDescription(
        key="current_source",
        name="Current AV Source",
        icon="mdi:hdmi-port",
        value_fn=lambda coord, rx: coord.get_receiver_current_source(rx),
    ),
    AavaraReceiverSensorDescription(
        key="status",
        name="Node Status",
        icon="mdi:state-machine",
        entity_category=EntityCategory.DIAGNOSTIC,
        value_fn=lambda _coord, rx: rx.status,
    ),
    AavaraReceiverSensorDescription(
        key="ip_address",
        name="IP Address",
        icon="mdi:ip-network",
        entity_category=EntityCategory.DIAGNOSTIC,
        value_fn=lambda _coord, rx: rx.ip,
    ),
)


async def async_setup_entry(
    hass: HomeAssistant,
    entry: ConfigEntry,
    async_add_entities: AddEntitiesCallback,
) -> None:
    """Set up PB9700 Master, TX, and RX sensors."""
    coordinator: AavaraDataUpdateCoordinator = hass.data[DOMAIN][entry.entry_id]
    async_add_entities([AavaraMasterSensor(coordinator, desc) for desc in MASTER_SENSORS])

    bind_dynamic_entity_discovery(
        coordinator,
        async_add_entities,
        lambda: coordinator.data.senders.keys(),
        lambda tx_key: [AavaraSenderSensor(coordinator, tx_key, desc) for desc in SENDER_SENSORS],
    )
    bind_dynamic_entity_discovery(
        coordinator,
        async_add_entities,
        lambda: coordinator.data.receivers.keys(),
        lambda rx_key: [AavaraReceiverSensor(coordinator, rx_key, desc) for desc in RECEIVER_SENSORS],
    )


class AavaraMasterSensor(AavaraMasterEntity, SensorEntity):
    """Sensor belonging to the PB9700 Master controller."""

    entity_description: AavaraMasterSensorDescription

    def __init__(
        self,
        coordinator: AavaraDataUpdateCoordinator,
        description: AavaraMasterSensorDescription,
    ) -> None:
        super().__init__(coordinator)
        self.entity_description = description
        self._attr_unique_id = f"{coordinator.entry.entry_id}_master_{description.key}"

    @property
    def native_value(self) -> Any:
        return self.entity_description.value_fn(self.coordinator.data)


class AavaraSenderSensor(AavaraSenderEntity, SensorEntity):
    """Sensor belonging to a PB9700 TX node."""

    entity_description: AavaraSenderSensorDescription

    def __init__(
        self,
        coordinator: AavaraDataUpdateCoordinator,
        tx_key: str,
        description: AavaraSenderSensorDescription,
    ) -> None:
        super().__init__(coordinator, tx_key)
        self.entity_description = description
        self._attr_unique_id = f"{coordinator.entry.entry_id}_tx_{tx_key}_{description.key}"

    @property
    def native_value(self) -> Any:
        tx = self.sender
        return self.entity_description.value_fn(tx) if tx else None


class AavaraReceiverSensor(AavaraReceiverEntity, SensorEntity):
    """Sensor belonging to a PB9700 RX node."""

    entity_description: AavaraReceiverSensorDescription

    def __init__(
        self,
        coordinator: AavaraDataUpdateCoordinator,
        rx_key: str,
        description: AavaraReceiverSensorDescription,
    ) -> None:
        super().__init__(coordinator, rx_key)
        self.entity_description = description
        self._attr_unique_id = f"{coordinator.entry.entry_id}_rx_{rx_key}_{description.key}"

    @property
    def native_value(self) -> Any:
        rx = self.receiver
        return self.entity_description.value_fn(self.coordinator, rx) if rx else None
