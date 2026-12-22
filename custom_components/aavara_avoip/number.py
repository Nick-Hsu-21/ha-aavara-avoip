"""Number platform for Master poll tuning and direct RX numeric channel entry."""

from __future__ import annotations

from homeassistant.components.number import NumberEntity, NumberMode
from homeassistant.config_entries import ConfigEntry
from homeassistant.const import EntityCategory, UnitOfTime
from homeassistant.core import HomeAssistant
from homeassistant.helpers.entity_platform import AddEntitiesCallback

from .const import (
    CONF_POLL_INTERVAL,
    DEFAULT_POLL_INTERVAL,
    DOMAIN,
    MAX_POLL_INTERVAL,
    MIN_POLL_INTERVAL,
    format_channel_id,
)
from .coordinator import AavaraDataUpdateCoordinator
from .entity import AavaraMasterEntity, AavaraReceiverEntity, bind_dynamic_entity_discovery


async def async_setup_entry(
    hass: HomeAssistant,
    entry: ConfigEntry,
    async_add_entities: AddEntitiesCallback,
) -> None:
    """Set up PB9700 number entities."""
    coordinator: AavaraDataUpdateCoordinator = hass.data[DOMAIN][entry.entry_id]
    async_add_entities([AavaraPollIntervalNumber(coordinator)])

    bind_dynamic_entity_discovery(
        coordinator,
        async_add_entities,
        lambda: coordinator.data.receivers.keys(),
        lambda rx_key: [AavaraReceiverChannelNumber(coordinator, rx_key)],
    )


class AavaraPollIntervalNumber(AavaraMasterEntity, NumberEntity):
    """Runtime adjustable reconciliation poll interval."""

    _attr_name = "Reconciliation Poll Interval"
    _attr_icon = "mdi:timer-sync-outline"
    _attr_entity_category = EntityCategory.CONFIG
    _attr_native_min_value = float(MIN_POLL_INTERVAL)
    _attr_native_max_value = float(MAX_POLL_INTERVAL)
    _attr_native_step = 5.0
    _attr_native_unit_of_measurement = UnitOfTime.SECONDS
    _attr_mode = NumberMode.BOX

    def __init__(self, coordinator: AavaraDataUpdateCoordinator) -> None:
        super().__init__(coordinator)
        self._attr_unique_id = f"{coordinator.entry.entry_id}_master_poll_interval"

    @property
    def native_value(self) -> float:
        return float(self.coordinator.entry.options.get(CONF_POLL_INTERVAL, DEFAULT_POLL_INTERVAL))

    async def async_set_native_value(self, value: float) -> None:
        sec = max(MIN_POLL_INTERVAL, min(MAX_POLL_INTERVAL, int(value)))
        self.coordinator.set_poll_interval(sec)
        new_opts = {**self.coordinator.entry.options, CONF_POLL_INTERVAL: sec}
        self.hass.config_entries.async_update_entry(self.coordinator.entry, options=new_opts)
        self.async_write_ha_state()


class AavaraReceiverChannelNumber(AavaraReceiverEntity, NumberEntity):
    """Direct numeric TX channel selector (1-9999) for keypad/matrix automations."""

    _attr_name = "Direct Channel Number"
    _attr_icon = "mdi:numeric"
    _attr_native_min_value = 1.0
    _attr_native_max_value = 9999.0
    _attr_native_step = 1.0
    _attr_mode = NumberMode.BOX

    def __init__(self, coordinator: AavaraDataUpdateCoordinator, rx_key: str) -> None:
        super().__init__(coordinator, rx_key)
        self._attr_unique_id = f"{coordinator.entry.entry_id}_rx_{rx_key}_channel_number"

    @property
    def native_value(self) -> float | None:
        rx = self.receiver
        if not rx:
            return None
        num = self.coordinator.resolve_numeric_channel_for_rx(rx)
        return float(num) if num is not None else None

    async def async_set_native_value(self, value: float) -> None:
        ch = format_channel_id(int(value))
        option = self.coordinator.format_channel_to_option(ch) or ch
        await self.coordinator.async_select_source(self.rx_key, option)
