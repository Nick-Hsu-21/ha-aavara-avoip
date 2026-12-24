"""Unit tests verifying discrete All / Video / Audio / USB layer switching in HA."""
from __future__ import annotations

import asyncio
import importlib
from pathlib import Path
import sys
import types
from unittest.mock import AsyncMock

HA_ROOT = Path(__file__).resolve().parents[1]
if str(HA_ROOT) not in sys.path:
    sys.path.insert(0, str(HA_ROOT))


def _ensure_ha_stubs() -> None:
    """Ensure lightweight HA stubs (including select) exist for isolated pytest runs."""
    if "homeassistant" not in sys.modules:
        from tests.test_ha_signage import _install_ha_stubs

        _install_ha_stubs()

    if "homeassistant.components.select" not in sys.modules:
        mod = types.ModuleType("homeassistant.components.select")

        class _SelectEntity:
            pass

        from dataclasses import dataclass

        @dataclass(frozen=True, kw_only=True)
        class _SelectEntityDescription:
            key: str = ""
            name: str | None = None
            icon: str | None = None
            entity_registry_enabled_default: bool = True

        mod.SelectEntity = _SelectEntity
        mod.SelectEntityDescription = _SelectEntityDescription
        sys.modules["homeassistant.components.select"] = mod

    if "homeassistant.exceptions" in sys.modules and not hasattr(
        sys.modules["homeassistant.exceptions"], "HomeAssistantError"
    ):
        class _HomeAssistantError(Exception):
            pass

        sys.modules["homeassistant.exceptions"].HomeAssistantError = _HomeAssistantError

    if "homeassistant.helpers.device_registry" in sys.modules and not hasattr(
        sys.modules["homeassistant.helpers.device_registry"], "CONNECTION_NETWORK_MAC"
    ):
        dr_mod = sys.modules["homeassistant.helpers.device_registry"]
        dr_mod.CONNECTION_NETWORK_MAC = "mac"

        class _DeviceInfo(dict):
            pass

        dr_mod.DeviceInfo = _DeviceInfo

    if "homeassistant.helpers.update_coordinator" in sys.modules and not hasattr(
        sys.modules["homeassistant.helpers.update_coordinator"], "UpdateFailed"
    ):
        uc_mod = sys.modules["homeassistant.helpers.update_coordinator"]

        class _UpdateFailed(Exception):
            pass

        uc_mod.UpdateFailed = _UpdateFailed


def _build_coordinator(*, mode: str, dante_indep_audio: bool = False):
    _ensure_ha_stubs()
    from tests.test_ha_signage import _load_pkg_module

    const_mod = _load_pkg_module("const")
    models_mod = _load_pkg_module("models")
    coord_mod = _load_pkg_module("coordinator")

    coord = coord_mod.AavaraDataUpdateCoordinator.__new__(coord_mod.AavaraDataUpdateCoordinator)
    coord.client = types.SimpleNamespace(
        async_switch_channel=AsyncMock(return_value={"ok": True}),
        async_dante_subscribe=AsyncMock(return_value={"ok": True}),
    )
    coord._optimistic_locks = {}
    coord._schedule_reconcile = lambda **_kwargs: None
    coord.async_set_updated_data = lambda _data: None

    data = models_mod.CoordinatorData()
    data.system.effective_matrix_mode = mode
    data.system.dante_indep_audio_enable = dante_indep_audio

    tx1 = models_mod.SenderNode(
        key="192.168.0.11",
        name="PS5",
        ip="192.168.0.11",
        channel="0001",
        mac="02074D698AAA",
    )
    tx2 = models_mod.SenderNode(
        key="192.168.0.221",
        name="PC",
        ip="192.168.0.221",
        channel="0002",
        mac="029C52F0DBDE",
    )
    rx1 = models_mod.ReceiverNode(
        key="rx1",
        rx_id="1",
        rx_label="RX1",
        name="Living Room TV",
        ip="192.168.0.229",
        mac="82413C73E358",
        channel_video="0001",
        channel_audio="0001",
        channel_usb="0001",
        channel_serial="0001",
        channel_ir="0001",
        channel_cec="0001",
        dante_device_name="Aavara-RX-73e358",
        dante_subscribed_tx="Aavara-TX-698aaa",
        dante_subscribed_tx_audio="Aavara-TX-698aaa",
    )
    data.senders = {tx1.key: tx1, tx2.key: tx2}
    data.receivers = {rx1.key: rx1}
    data.dante_devices = {
        "Aavara-TX-698aaa": models_mod.DanteDevice(
            id="02074dfffe698aaa",
            name="Aavara-TX-698aaa",
            ip="192.168.0.11",
            is_tx=True,
            is_rx=False,
            has_video_tx=True,
            has_audio_tx=True,
            video_ch_name="Video",
            audio_tx_names=["01", "02"],
        ),
        "Aavara-TX-f0dbde": models_mod.DanteDevice(
            id="029c52fffef0dbde",
            name="Aavara-TX-f0dbde",
            ip="192.168.0.221",
            is_tx=True,
            is_rx=False,
            has_video_tx=True,
            has_audio_tx=True,
            video_ch_name="Video",
            audio_tx_names=["01", "02"],
        ),
    }
    coord.data = data
    coord.entry = types.SimpleNamespace(entry_id="entry_test", unique_id="uid_test")
    coord.master_device_id = "dev_master"
    return coord, rx1, const_mod


def test_traditional_mode_all_video_audio_usb_layers():
    coord, rx1, const_mod = _build_coordinator(mode="traditional")

    # Video only -> service "v", leaves audio & usb untouched
    asyncio.run(coord.async_select_layer("rx1", "video", "0002: PC"))
    coord.client.async_switch_channel.assert_awaited_with("192.168.0.229", "0002", "v")
    assert rx1.channel_video == "0002"
    assert rx1.channel_audio == "0001"
    assert rx1.channel_usb == "0001"

    # Audio only -> service "a", leaves usb untouched
    coord.client.async_switch_channel.reset_mock()
    asyncio.run(coord.async_select_layer("rx1", "audio", "0002: PC"))
    coord.client.async_switch_channel.assert_awaited_with("192.168.0.229", "0002", "a")
    assert rx1.channel_audio == "0002"
    assert rx1.channel_usb == "0001"

    # USB / KVM only -> service "u", leaves video & audio on 0002 (switch back to 0001)
    coord.client.async_switch_channel.reset_mock()
    asyncio.run(coord.async_select_layer("rx1", "usb", "0001: PS5"))
    coord.client.async_switch_channel.assert_awaited_with("192.168.0.229", "0001", "u")
    assert rx1.channel_usb == "0001"
    assert rx1.channel_video == "0002"
    assert rx1.channel_audio == "0002"

    # All (AV+USB) -> service "all", updates every layer
    coord.client.async_switch_channel.reset_mock()
    asyncio.run(coord.async_select_source("rx1", "0001: PS5"))
    coord.client.async_switch_channel.assert_awaited_with("192.168.0.229", "0001", "all")
    assert rx1.channel_video == "0001"
    assert rx1.channel_audio == "0001"
    assert rx1.channel_usb == "0001"
    assert rx1.channel_serial == "0001"
    assert rx1.channel_ir == "0001"
    assert rx1.channel_cec == "0001"
    assert const_mod.SERVICE_LAYER_MAP["usb"] == "u"


def test_dante_mode_discrete_layers_and_all_av_usb():
    # Even when dante_indep_audio_enable=False, Video layer MUST switch only channel 3
    coord, rx1, _ = _build_coordinator(mode="dante_av", dante_indep_audio=False)

    asyncio.run(coord.async_select_layer("rx1", "video", "Aavara-TX-f0dbde"))
    coord.client.async_dante_subscribe.assert_awaited_with(
        "Aavara-RX-73e358", specs="3:Aavara-TX-f0dbde:Video"
    )
    assert rx1.dante_subscribed_tx == "Aavara-TX-f0dbde"
    assert rx1.dante_subscribed_tx_audio == "Aavara-TX-698aaa"
    coord.client.async_switch_channel.assert_not_awaited()

    # Audio layer MUST switch only channels 1 & 2
    coord.client.async_dante_subscribe.reset_mock()
    asyncio.run(coord.async_select_layer("rx1", "audio", "Aavara-TX-f0dbde"))
    coord.client.async_dante_subscribe.assert_awaited_with(
        "Aavara-RX-73e358", specs="1:Aavara-TX-f0dbde:01,2:Aavara-TX-f0dbde:02"
    )
    assert rx1.dante_subscribed_tx_audio == "Aavara-TX-f0dbde"
    coord.client.async_switch_channel.assert_not_awaited()

    # USB layer MUST resolve Dante TX name -> PB9700 channel 0002 and switch "u" only
    coord.client.async_dante_subscribe.reset_mock()
    asyncio.run(coord.async_select_layer("rx1", "usb", "Aavara-TX-f0dbde"))
    coord.client.async_dante_subscribe.assert_not_awaited()
    coord.client.async_switch_channel.assert_awaited_with("192.168.0.229", "0002", "u")
    assert rx1.channel_usb == "0002"

    # All (AV+USB) MUST subscribe Dante 1,2,3 AND switch PB9700 USB "u"
    coord.client.async_dante_subscribe.reset_mock()
    coord.client.async_switch_channel.reset_mock()
    asyncio.run(coord.async_select_source("rx1", "Aavara-TX-f0dbde"))
    coord.client.async_dante_subscribe.assert_awaited_with(
        "Aavara-RX-73e358",
        specs="1:Aavara-TX-f0dbde:01,2:Aavara-TX-f0dbde:02,3:Aavara-TX-f0dbde:Video",
    )
    coord.client.async_switch_channel.assert_awaited_with("192.168.0.229", "0002", "u")


def test_select_entity_exposes_layer_attributes():
    coord, _rx1, _ = _build_coordinator(mode="traditional")
    from tests.test_ha_signage import _load_pkg_module

    select_mod = _load_pkg_module("select")
    desc = [d for d in select_mod.LAYER_SELECT_DESCRIPTIONS if d.layer == "usb"][0]
    entity = select_mod.AavaraReceiverLayerSelect(coord, "rx1", desc)
    attrs = entity.extra_state_attributes
    assert attrs["aavara_role"] == "rx"
    assert attrs["rx_key"] == "rx1"
    assert attrs["aavara_layer"] == "usb"
    assert attrs["ip_address"] == "192.168.0.229"


def test_lovelace_card_layer_discovery_and_no_all_fallthrough():
    card_path = HA_ROOT / "custom_components" / "aavara_avoip" / "www" / "aavara-av-matrix-card.js"
    mirror_path = HA_ROOT / "www" / "aavara-av-matrix-card.js"
    text = card_path.read_text(encoding="utf-8")
    assert card_path.read_bytes() == mirror_path.read_bytes()
    assert "usb_kvm_source" in text
    assert "sa.aavara_layer === layer" in text
    assert "callService('aavara_avoip', 'switch_discrete'" in text
    assert "layer: 'video'" in text
    assert "layer: 'audio'" in text
    assert "layer: 'usb'" in text
