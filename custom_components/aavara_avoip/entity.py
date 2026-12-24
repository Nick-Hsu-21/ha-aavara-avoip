"""Base entities for the Aavara PB9700 AV over IP integration."""

from __future__ import annotations

from collections.abc import Callable, Iterable
from typing import Any

from homeassistant.core import HomeAssistant
from homeassistant.helpers import device_registry as dr
from homeassistant.helpers.device_registry import CONNECTION_NETWORK_MAC, DeviceInfo
from homeassistant.helpers.entity import Entity
from homeassistant.helpers.entity_platform import AddEntitiesCallback
from homeassistant.helpers.update_coordinator import CoordinatorEntity

from .const import (
    DEFAULT_MODEL_MASTER,
    DEFAULT_MODEL_RX,
    DEFAULT_MODEL_TX,
    DOMAIN,
    MANUFACTURER,
)
from .coordinator import AavaraDataUpdateCoordinator
from .models import ReceiverNode, SenderNode

_SUPPORTS_VIA_DEVICE_ID: bool = (
    "via_device_id" in getattr(DeviceInfo, "__dataclass_fields__", {})
    or "via_device_id" in getattr(DeviceInfo, "__annotations__", {})
    or hasattr(dr, "async_get_device_id_by_identifier")
)


def _master_device_info(coordinator: AavaraDataUpdateCoordinator) -> DeviceInfo:
    master_id = _master_identifier(coordinator)
    sys_info = coordinator.data.system
    # Keep Master Controller as a logical hub identified ONLY by `master_<id>`.
    # Do NOT attach physical MAC `connections` here, otherwise HA merges the
    # Master Hub with the physical TX1 node running on the same box/MAC!
    return DeviceInfo(
        identifiers={(DOMAIN, f"master_{master_id}")},
        name=f"Aavara PB9700 Master ({coordinator.client.host})",
        manufacturer=MANUFACTURER,
        model=DEFAULT_MODEL_MASTER,
        sw_version=sys_info.version or None,
        configuration_url=coordinator.client.base_url,
    )


def async_ensure_master_device(
    hass: HomeAssistant, coordinator: AavaraDataUpdateCoordinator
) -> str | None:
    """Pre-register Master hub device (un-merging legacy TX1 MAC collisions) and return its id."""
    try:
        reg = dr.async_get(hass)
        sys_info = coordinator.data.system
        master_id = _master_identifier(coordinator)
        master_ident = (DOMAIN, f"master_{master_id}")

        # Auto-migrate existing HA registries where Master & TX1 were merged via shared MAC
        if hasattr(reg, "async_get_device") and hasattr(reg, "async_update_device"):
            existing = reg.async_get_device(identifiers={master_ident})
            if existing is not None:
                has_mac = bool(getattr(existing, "connections", None))
                existing_idents = set(getattr(existing, "identifiers", None) or ())
                has_extra_ident = existing_idents != {master_ident}
                if has_mac or has_extra_ident:
                    reg.async_update_device(
                        existing.id,
                        new_connections=set(),
                        new_identifiers={master_ident},
                    )

        device = reg.async_get_or_create(
            config_entry_id=coordinator.entry.entry_id,
            identifiers={master_ident},
            name=f"Aavara PB9700 Master ({coordinator.client.host})",
            manufacturer=MANUFACTURER,
            model=DEFAULT_MODEL_MASTER,
            sw_version=sys_info.version or None,
            configuration_url=coordinator.client.base_url,
        )
        return getattr(device, "id", None)
    except (RuntimeError, ValueError, AttributeError):
        return None


def _via_master_kwargs(coordinator: AavaraDataUpdateCoordinator) -> dict[str, Any]:
    """Return `via_device_id` on HA 2026.8+ or legacy `via_device` on older HA."""
    master_id = _master_identifier(coordinator)
    if _SUPPORTS_VIA_DEVICE_ID:
        device_id: str | None = getattr(coordinator, "master_device_id", None)
        if not device_id and getattr(coordinator, "hass", None) is not None:
            try:
                device_id = dr.async_get_device_id_by_identifier(
                    coordinator.hass,
                    (DOMAIN, f"master_{master_id}"),
                    config_entry_id=coordinator.entry.entry_id,
                )
            except (ValueError, RuntimeError, AttributeError):
                device_id = None
        return {"via_device_id": device_id} if device_id else {}
    return {"via_device": (DOMAIN, f"master_{master_id}")}


def bind_dynamic_entity_discovery(
    coordinator: AavaraDataUpdateCoordinator,
    async_add_entities: AddEntitiesCallback,
    get_keys: Callable[[], Iterable[str]],
    factory: Callable[[str], list[Entity]],
) -> None:
    """Create entities for current keys and dynamically register newly discovered keys."""
    known_keys: set[str] = set()

    def _discover() -> None:
        new_entities: list[Entity] = []
        for key in get_keys():
            if key not in known_keys:
                known_keys.add(key)
                new_entities.extend(factory(key))
        if new_entities:
            async_add_entities(new_entities)

    _discover()
    coordinator.entry.async_on_unload(coordinator.async_add_listener(_discover))


def _master_identifier(coordinator: AavaraDataUpdateCoordinator) -> str:
    return coordinator.entry.unique_id or coordinator.entry.entry_id


class AavaraMasterEntity(CoordinatorEntity[AavaraDataUpdateCoordinator]):
    """Base entity attached to the PB9700 Master Controller device."""

    _attr_has_entity_name = True

    def __init__(self, coordinator: AavaraDataUpdateCoordinator) -> None:
        super().__init__(coordinator)
        self._attr_device_info = _master_device_info(coordinator)


class AavaraReceiverEntity(CoordinatorEntity[AavaraDataUpdateCoordinator]):
    """Base entity attached to a PB9700 Receiver (RX) device."""

    _attr_has_entity_name = True

    def __init__(self, coordinator: AavaraDataUpdateCoordinator, rx_key: str) -> None:
        super().__init__(coordinator)
        self.rx_key = rx_key
        master_id = _master_identifier(coordinator)
        rx = coordinator.data.receivers.get(rx_key)
        connections = (
            {(CONNECTION_NETWORK_MAC, rx.mac)} if (rx and rx.mac) else set()
        )
        rx_name = (
            rx.name
            if rx and rx.name
            else (rx.rx_label if rx else rx_key)
        )
        self._attr_device_info = DeviceInfo(
            identifiers={(DOMAIN, f"rx_{master_id}_{rx_key}")},
            connections=connections,
            name=f"{rx_name} ({rx.rx_label})" if rx else f"RX {rx_key}",
            manufacturer=MANUFACTURER,
            model=DEFAULT_MODEL_RX,
            configuration_url=f"http://{rx.ip}" if rx and rx.ip else None,
            **_via_master_kwargs(coordinator),
        )

    @property
    def receiver(self) -> ReceiverNode | None:
        """Return latest ReceiverNode snapshot from coordinator."""
        return self.coordinator.data.receivers.get(self.rx_key)

    @property
    def available(self) -> bool:
        """Entity is available when coordinator succeeded and receiver exists."""
        return super().available and self.receiver is not None


class AavaraSenderEntity(CoordinatorEntity[AavaraDataUpdateCoordinator]):
    """Base entity attached to a PB9700 Transmitter (TX) device."""

    _attr_has_entity_name = True

    def __init__(self, coordinator: AavaraDataUpdateCoordinator, tx_key: str) -> None:
        super().__init__(coordinator)
        self.tx_key = tx_key
        master_id = _master_identifier(coordinator)
        tx = coordinator.data.senders.get(tx_key)
        connections = (
            {(CONNECTION_NETWORK_MAC, tx.mac)} if (tx and tx.mac) else set()
        )
        tx_name = tx.name if tx and tx.name else f"TX {tx_key}"
        self._attr_device_info = DeviceInfo(
            identifiers={(DOMAIN, f"tx_{master_id}_{tx_key}")},
            connections=connections,
            name=f"{tx_name} (CH {tx.channel})" if tx else f"TX {tx_key}",
            manufacturer=MANUFACTURER,
            model=DEFAULT_MODEL_TX,
            configuration_url=f"http://{tx.ip}" if tx and tx.ip else None,
            **_via_master_kwargs(coordinator),
        )

    @property
    def sender(self) -> SenderNode | None:
        """Return latest SenderNode snapshot from coordinator."""
        return self.coordinator.data.senders.get(self.tx_key)

    @property
    def available(self) -> bool:
        """Entity is available when coordinator succeeded and sender exists."""
        return super().available and self.sender is not None
