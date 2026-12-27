"""Base entities for the Aavara PB9700 AV over IP integration."""

from __future__ import annotations

from collections.abc import Callable, Iterable
from typing import Any

from homeassistant.core import HomeAssistant
from homeassistant.helpers import device_registry as dr, entity_registry as er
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
    MATRIX_SOURCE_DANTE,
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


def _expected_tx_device_name(tx: SenderNode, mode: str) -> str:
    """Compute HA device name strictly matching active matrix source mode."""
    base = tx.name or (f"TX {tx.channel}" if tx.channel else f"TX {tx.key}")
    if mode == MATRIX_SOURCE_DANTE:
        return base
    return f"{base} (CH {tx.channel})" if tx.channel else base


def _expected_rx_device_name(rx: ReceiverNode, mode: str) -> str:
    """Compute HA device name strictly matching active matrix source mode."""
    base = rx.name or rx.rx_label or f"RX {rx.key}"
    if mode == MATRIX_SOURCE_DANTE:
        return base
    return f"{base} ({rx.rx_label})" if rx.rx_label else base


def _remove_device_and_entities(dev_reg: Any, ent_reg: Any, dev_id: str) -> None:
    """Safely remove all entities attached to a device, then remove the device."""
    if ent_reg is not None and hasattr(er, "async_entries_for_device") and hasattr(ent_reg, "async_remove"):
        for ent in list(er.async_entries_for_device(ent_reg, dev_id, include_disabled_entities=True)):
            ent_reg.async_remove(ent.entity_id)
    if dev_reg is not None and hasattr(dev_reg, "async_remove_device"):
        dev_reg.async_remove_device(dev_id)


def _remove_legacy_matrix_source_entity(ent_reg: Any, entry_id: str) -> None:
    """Remove obsolete Bidirectional Sync `matrix_data_source` select entity."""
    if ent_reg is None or not hasattr(er, "async_entries_for_config_entry") or not hasattr(ent_reg, "async_remove"):
        return
    legacy_uid = f"{entry_id}_matrix_data_source"
    for ent in list(er.async_entries_for_config_entry(ent_reg, entry_id)):
        if getattr(ent, "unique_id", None) == legacy_uid:
            ent_reg.async_remove(ent.entity_id)


def async_purge_node_registries(hass: HomeAssistant, entry: Any) -> None:
    """Remove all TX/RX devices & entities (and legacy select) while keeping Master Hub."""
    try:
        dev_reg = dr.async_get(hass) if hasattr(dr, "async_get") else None
        ent_reg = er.async_get(hass) if hasattr(er, "async_get") else None
        entry_id = entry.entry_id
        master_id = entry.unique_id or entry_id
        master_ident = (DOMAIN, f"master_{master_id}")

        _remove_legacy_matrix_source_entity(ent_reg, entry_id)

        if dev_reg is not None and hasattr(dr, "async_entries_for_config_entry"):
            for dev in list(dr.async_entries_for_config_entry(dev_reg, entry_id)):
                idents = set(getattr(dev, "identifiers", None) or ())
                if master_ident in idents:
                    continue
                is_node = any(
                    dom == DOMAIN and (val.startswith("tx_") or val.startswith("rx_"))
                    for dom, val in idents
                )
                if is_node:
                    _remove_device_and_entities(dev_reg, ent_reg, dev.id)
    except (RuntimeError, ValueError, AttributeError):
        return


def async_reconcile_registries(
    hass: HomeAssistant, coordinator: AavaraDataUpdateCoordinator
) -> None:
    """Prune stale/ghost TX/RX devices, drop legacy select, and sync device names."""
    try:
        dev_reg = dr.async_get(hass) if hasattr(dr, "async_get") else None
        ent_reg = er.async_get(hass) if hasattr(er, "async_get") else None
        entry_id = coordinator.entry.entry_id
        master_id = _master_identifier(coordinator)
        master_ident = (DOMAIN, f"master_{master_id}")

        _remove_legacy_matrix_source_entity(ent_reg, entry_id)

        senders = coordinator.data.senders
        receivers = coordinator.data.receivers
        # Safety guard: never purge node registries when a poll returned empty for BOTH TX and RX
        if not senders and not receivers:
            return

        mode = coordinator.data.system.effective_matrix_mode
        expected_nodes: dict[tuple[str, str], str] = {}
        for tx_key, tx in senders.items():
            expected_nodes[(DOMAIN, f"tx_{master_id}_{tx_key}")] = _expected_tx_device_name(tx, mode)
        for rx_key, rx in receivers.items():
            expected_nodes[(DOMAIN, f"rx_{master_id}_{rx_key}")] = _expected_rx_device_name(rx, mode)

        if dev_reg is not None and hasattr(dr, "async_entries_for_config_entry"):
            for dev in list(dr.async_entries_for_config_entry(dev_reg, entry_id)):
                idents = set(getattr(dev, "identifiers", None) or ())
                if master_ident in idents:
                    continue
                matched_ident = next((ident for ident in idents if ident in expected_nodes), None)
                if matched_ident is None:
                    is_node = any(
                        dom == DOMAIN and (val.startswith("tx_") or val.startswith("rx_"))
                        for dom, val in idents
                    )
                    if is_node:
                        _remove_device_and_entities(dev_reg, ent_reg, dev.id)
                    continue
                expected_name = expected_nodes[matched_ident]
                if getattr(dev, "name", None) != expected_name and hasattr(dev_reg, "async_update_device"):
                    dev_reg.async_update_device(dev.id, name=expected_name)

        # Also clean up orphaned TX/RX entities whose unique_id key is no longer active
        if ent_reg is not None and hasattr(er, "async_entries_for_config_entry") and hasattr(ent_reg, "async_remove"):
            tx_prefix = f"{entry_id}_tx_"
            rx_prefix = f"{entry_id}_rx_"
            valid_tx_keys = set(senders.keys())
            valid_rx_keys = set(receivers.keys())
            for ent in list(er.async_entries_for_config_entry(ent_reg, entry_id)):
                uid = str(getattr(ent, "unique_id", "") or "")
                if uid.startswith(tx_prefix):
                    rest = uid[len(tx_prefix):]
                    if not any(rest == k or rest.startswith(f"{k}_") for k in valid_tx_keys):
                        ent_reg.async_remove(ent.entity_id)
                elif uid.startswith(rx_prefix):
                    rest = uid[len(rx_prefix):]
                    if not any(rest == k or rest.startswith(f"{k}_") for k in valid_rx_keys):
                        ent_reg.async_remove(ent.entity_id)
    except (RuntimeError, ValueError, AttributeError):
        return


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
        rx_dev_name = (
            _expected_rx_device_name(rx, coordinator.data.system.effective_matrix_mode)
            if rx
            else f"RX {rx_key}"
        )
        self._attr_device_info = DeviceInfo(
            identifiers={(DOMAIN, f"rx_{master_id}_{rx_key}")},
            connections=connections,
            name=rx_dev_name,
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
        tx_dev_name = (
            _expected_tx_device_name(tx, coordinator.data.system.effective_matrix_mode)
            if tx
            else f"TX {tx_key}"
        )
        self._attr_device_info = DeviceInfo(
            identifiers={(DOMAIN, f"tx_{master_id}_{tx_key}")},
            connections=connections,
            name=tx_dev_name,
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
