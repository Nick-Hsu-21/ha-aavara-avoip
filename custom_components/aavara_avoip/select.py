"""Select platform for Dual-Matrix source switching and per-RX breakaway routing."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any

from homeassistant.components.select import SelectEntity, SelectEntityDescription
from homeassistant.config_entries import ConfigEntry
from homeassistant.const import EntityCategory
from homeassistant.core import HomeAssistant
from homeassistant.helpers.entity_platform import AddEntitiesCallback

from .const import DOMAIN, MATRIX_ACTIVE_SOURCE_OPTIONS
from .coordinator import AavaraDataUpdateCoordinator
from .entity import AavaraMasterEntity, AavaraReceiverEntity, bind_dynamic_entity_discovery


@dataclass(frozen=True, kw_only=True)
class AavaraLayerSelectDescription(SelectEntityDescription):
    """Describes a per-RX breakaway matrix layer selector."""

    layer: str


LAYER_SELECT_DESCRIPTIONS: tuple[AavaraLayerSelectDescription, ...] = (
    AavaraLayerSelectDescription(
        key="video_source",
        name="Video Source",
        icon="mdi:video-input-hdmi",
        layer="video",
    ),
    AavaraLayerSelectDescription(
        key="audio_source",
        name="Audio Source",
        icon="mdi:audio-input-xlr",
        layer="audio",
    ),
    AavaraLayerSelectDescription(
        key="usb_source",
        name="USB / KVM Source",
        icon="mdi:usb",
        layer="usb",
    ),
    AavaraLayerSelectDescription(
        key="serial_source",
        name="RS-232 Source",
        icon="mdi:serial-port",
        layer="serial",
        entity_registry_enabled_default=False,
    ),
    AavaraLayerSelectDescription(
        key="ir_source",
        name="IR Source",
        icon="mdi:remote",
        layer="ir",
        entity_registry_enabled_default=False,
    ),
    AavaraLayerSelectDescription(
        key="cec_source",
        name="CEC Source",
        icon="mdi:television-classic",
        layer="cec",
        entity_registry_enabled_default=False,
    ),
)


async def async_setup_entry(
    hass: HomeAssistant,
    entry: ConfigEntry,
    async_add_entities: AddEntitiesCallback,
) -> None:
    """Set up Master Matrix Source select and per-RX breakaway selects."""
    coordinator: AavaraDataUpdateCoordinator = hass.data[DOMAIN][entry.entry_id]
    async_add_entities([AavaraMatrixDataSourceSelect(coordinator)])

    bind_dynamic_entity_discovery(
        coordinator,
        async_add_entities,
        lambda: coordinator.data.receivers.keys(),
        lambda rx_key: [
            AavaraReceiverLayerSelect(coordinator, rx_key, desc)
            for desc in LAYER_SELECT_DESCRIPTIONS
        ],
    )


class AavaraMatrixDataSourceSelect(AavaraMasterEntity, SelectEntity):
    """Master entity to switch bidirectionally between CSV Matrix and Dante AV."""

    _attr_translation_key = "matrix_data_source"
    _attr_icon = "mdi:swap-horizontal-bold"
    _attr_entity_category = EntityCategory.CONFIG
    _attr_options = MATRIX_ACTIVE_SOURCE_OPTIONS

    def __init__(self, coordinator: AavaraDataUpdateCoordinator) -> None:
        super().__init__(coordinator)
        self._attr_unique_id = f"{coordinator.entry.entry_id}_matrix_data_source"

    @property
    def current_option(self) -> str:
        return self.coordinator.data.system.box_matrix_data_source

    @property
    def extra_state_attributes(self) -> dict[str, Any]:
        sys_info = self.coordinator.data.system
        return {
            "effective_matrix_mode": sys_info.effective_matrix_mode,
            "ha_mode_setting": sys_info.ha_mode_setting,
        }

    async def async_select_option(self, option: str) -> None:
        await self.coordinator.async_set_matrix_data_source(option)


class AavaraReceiverLayerSelect(AavaraReceiverEntity, SelectEntity):
    """Represents a per-layer matrix breakaway select entity for an RX."""

    entity_description: AavaraLayerSelectDescription

    def __init__(
        self,
        coordinator: AavaraDataUpdateCoordinator,
        rx_key: str,
        description: AavaraLayerSelectDescription,
    ) -> None:
        super().__init__(coordinator, rx_key)
        self.entity_description = description
        self._attr_unique_id = f"{coordinator.entry.entry_id}_rx_{rx_key}_{description.key}"

    @property
    def options(self) -> list[str]:
        opts = list(self.coordinator.get_layer_options(self.entity_description.layer))
        cur = self.current_option
        if cur and cur not in opts:
            opts.append(cur)
        return opts

    @property
    def current_option(self) -> str | None:
        rx = self.receiver
        if not rx:
            return None
        return self.coordinator.get_receiver_layer_option(rx, self.entity_description.layer)

    @property
    def extra_state_attributes(self) -> dict[str, Any]:
        rx = self.receiver
        return {
            "aavara_role": "rx",
            "rx_key": self.rx_key,
            "aavara_layer": self.entity_description.layer,
            "ip_address": rx.ip if rx else "",
        }

    async def async_select_option(self, option: str) -> None:
        await self.coordinator.async_select_layer(self.rx_key, self.entity_description.layer, option)
