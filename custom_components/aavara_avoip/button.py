"""Button platform for topology refresh, MJPEG restart, and one-tap RX CEC controls."""

from __future__ import annotations

from homeassistant.components.button import ButtonEntity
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
    """Set up PB9700 action buttons."""
    coordinator: AavaraDataUpdateCoordinator = hass.data[DOMAIN][entry.entry_id]
    async_add_entities(
        [
            AavaraRefreshTopologyButton(coordinator),
            AavaraRestartMjpegButton(coordinator),
            AavaraSignageMasterButton(
                coordinator,
                "welcome",
                "Show Welcome Signage",
                "mdi:bullhorn-outline",
                "WELCOME TO AAVARA AV OVER IP",
            ),
            AavaraSignageMasterButton(
                coordinator,
                "evacuation",
                "Emergency Evacuation Banner",
                "mdi:alert-octagon",
                "EMERGENCY EVACUATION - PROCEED TO EXIT",
            ),
            AavaraSignageMasterButton(
                coordinator,
                "clear",
                "Clear All Signage",
                "mdi:monitor-clean",
                "",
            ),
        ]
    )

    bind_dynamic_entity_discovery(
        coordinator,
        async_add_entities,
        lambda: coordinator.data.receivers.keys(),
        lambda rx_key: [
            AavaraReceiverCecButton(coordinator, rx_key, "power_on_tv", "CEC Power On", "mdi:power-on"),
            AavaraReceiverCecButton(coordinator, rx_key, "standby", "CEC Standby", "mdi:power-standby"),
            AavaraReceiverSignageClearButton(coordinator, rx_key),
        ],
    )


class AavaraRefreshTopologyButton(AavaraMasterEntity, ButtonEntity):
    """Force fresh uncached topology, Dante, and scene reconciliation."""

    _attr_name = "Refresh Topology"
    _attr_icon = "mdi:refresh"
    _attr_entity_category = EntityCategory.CONFIG

    def __init__(self, coordinator: AavaraDataUpdateCoordinator) -> None:
        super().__init__(coordinator)
        self._attr_unique_id = f"{coordinator.entry.entry_id}_master_refresh_topology"

    async def async_press(self) -> None:
        self.coordinator._schedule_reconcile(
            delay=0.05,
            fresh=True,
            refresh_scenes=True,
            refresh_csv=True,
        )


class AavaraRestartMjpegButton(AavaraMasterEntity, ButtonEntity):
    """Restart the MJPEG preview streamer daemon on Master."""

    _attr_name = "Restart MJPEG Preview"
    _attr_icon = "mdi:camera-retake"
    _attr_entity_category = EntityCategory.DIAGNOSTIC

    def __init__(self, coordinator: AavaraDataUpdateCoordinator) -> None:
        super().__init__(coordinator)
        self._attr_unique_id = f"{coordinator.entry.entry_id}_master_restart_mjpeg"

    async def async_press(self) -> None:
        await self.coordinator.client.async_restart_mjpeg()


class AavaraReceiverCecButton(AavaraReceiverEntity, ButtonEntity):
    """One-tap CEC command button per RX."""

    def __init__(
        self,
        coordinator: AavaraDataUpdateCoordinator,
        rx_key: str,
        cec_action: str,
        label: str,
        icon: str,
    ) -> None:
        super().__init__(coordinator, rx_key)
        self._cec_action = cec_action
        self._attr_name = label
        self._attr_icon = icon
        self._attr_unique_id = f"{coordinator.entry.entry_id}_rx_{rx_key}_cec_{cec_action}"

    async def async_press(self) -> None:
        rx = self.receiver
        if not rx:
            return
        await self.coordinator.client.async_device_control(
            rx.ip or rx.rx_label, "cec", action=self._cec_action
        )


class AavaraSignageMasterButton(AavaraMasterEntity, ButtonEntity):
    """Master-level Digital Signage banner / clear button (PiP coexistence aware)."""

    def __init__(
        self,
        coordinator: AavaraDataUpdateCoordinator,
        action_key: str,
        label: str,
        icon: str,
        text: str,
    ) -> None:
        super().__init__(coordinator)
        self._action_key = action_key
        self._text = text
        self._attr_name = label
        self._attr_icon = icon
        self._attr_unique_id = f"{coordinator.entry.entry_id}_master_signage_{action_key}"

    async def async_press(self) -> None:
        if self._action_key == "clear":
            await self.coordinator.client.async_signage_clear("all")
        else:
            await self.coordinator.client.async_signage_alert(
                "all", preset=self._action_key, text=self._text
            )
        self.coordinator._schedule_reconcile(delay=0.35, fresh=False)


class AavaraReceiverSignageClearButton(AavaraReceiverEntity, ButtonEntity):
    """Clear Digital Signage overlay on this single receiver."""

    _attr_name = "Clear Signage"
    _attr_icon = "mdi:monitor-clean"

    def __init__(self, coordinator: AavaraDataUpdateCoordinator, rx_key: str) -> None:
        super().__init__(coordinator, rx_key)
        self._attr_unique_id = f"{coordinator.entry.entry_id}_rx_{rx_key}_signage_clear"

    async def async_press(self) -> None:
        rx = self.receiver
        if not rx or not rx.ip:
            return
        await self.coordinator.client.async_signage_clear(rx.ip)
        self.coordinator._schedule_reconcile(delay=0.35, fresh=False)
