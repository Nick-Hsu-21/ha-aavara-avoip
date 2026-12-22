"""Switch platform for Dante Independent Audio toggle and per-RX CEC power."""

from __future__ import annotations

from typing import Any

from homeassistant.components.switch import SwitchDeviceClass, SwitchEntity
from homeassistant.config_entries import ConfigEntry
from homeassistant.const import EntityCategory
from homeassistant.core import HomeAssistant
from homeassistant.helpers.entity_platform import AddEntitiesCallback

from .const import DOMAIN
from .coordinator import AavaraDataUpdateCoordinator
from .entity import AavaraMasterEntity, AavaraReceiverEntity, bind_dynamic_entity_discovery


async def async_setup_entry(
    hass: HomeAssistant,
    entry: ConfigEntry,
    async_add_entities: AddEntitiesCallback,
) -> None:
    """Set up PB9700 switches."""
    coordinator: AavaraDataUpdateCoordinator = hass.data[DOMAIN][entry.entry_id]
    async_add_entities([AavaraDanteIndepAudioSwitch(coordinator)])

    bind_dynamic_entity_discovery(
        coordinator,
        async_add_entities,
        lambda: coordinator.data.receivers.keys(),
        lambda rx_key: [AavaraReceiverCecPowerSwitch(coordinator, rx_key)],
    )


class AavaraDanteIndepAudioSwitch(AavaraMasterEntity, SwitchEntity):
    """Master toggle for independent Dante audio breakaway channels."""

    _attr_name = "Dante Independent Audio Breakaway"
    _attr_icon = "mdi:audio-video"
    _attr_entity_category = EntityCategory.CONFIG

    def __init__(self, coordinator: AavaraDataUpdateCoordinator) -> None:
        super().__init__(coordinator)
        self._attr_unique_id = f"{coordinator.entry.entry_id}_master_dante_indep_audio"

    @property
    def is_on(self) -> bool:
        return self.coordinator.data.system.dante_indep_audio_enable

    async def async_turn_on(self, **kwargs: Any) -> None:
        await self.coordinator.async_set_dante_indep_audio(True)

    async def async_turn_off(self, **kwargs: Any) -> None:
        await self.coordinator.async_set_dante_indep_audio(False)


class AavaraReceiverCecPowerSwitch(AavaraReceiverEntity, SwitchEntity):
    """Assumed-state CEC display power switch per RX."""

    _attr_name = "Display CEC Power"
    _attr_device_class = SwitchDeviceClass.SWITCH
    _attr_icon = "mdi:television"
    _attr_assumed_state = True

    def __init__(self, coordinator: AavaraDataUpdateCoordinator, rx_key: str) -> None:
        super().__init__(coordinator, rx_key)
        self._attr_unique_id = f"{coordinator.entry.entry_id}_rx_{rx_key}_cec_power"
        self._assumed_on = True

    @property
    def is_on(self) -> bool:
        return self._assumed_on

    async def async_turn_on(self, **kwargs: Any) -> None:
        rx = self.receiver
        if not rx:
            return
        self._assumed_on = True
        self.async_write_ha_state()
        await self.coordinator.client.async_device_control(rx.ip or rx.rx_label, "cec", action="power_on_tv")

    async def async_turn_off(self, **kwargs: Any) -> None:
        rx = self.receiver
        if not rx:
            return
        self._assumed_on = False
        self.async_write_ha_state()
        await self.coordinator.client.async_device_control(rx.ip or rx.rx_label, "cec", action="standby")
