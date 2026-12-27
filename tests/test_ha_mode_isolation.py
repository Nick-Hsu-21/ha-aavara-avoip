"""Unit tests for v1.4.7 strict single-mode isolation, naming, and registry cleanup."""
from __future__ import annotations

import asyncio
from pathlib import Path
import sys
import types
from unittest.mock import AsyncMock

HA_ROOT = Path(__file__).resolve().parents[1]
COMP_DIR = HA_ROOT / "custom_components" / "aavara_avoip"
if str(HA_ROOT) not in sys.path:
    sys.path.insert(0, str(HA_ROOT))


def _ensure_stubs() -> None:
    if "homeassistant" not in sys.modules:
        from tests.test_ha_signage import _install_ha_stubs

        _install_ha_stubs()

    if "homeassistant.components.select" not in sys.modules:
        from dataclasses import dataclass

        mod = types.ModuleType("homeassistant.components.select")

        class _SelectEntity:
            pass

        @dataclass(frozen=True, kw_only=True)
        class _SelectEntityDescription:
            key: str = ""
            name: str | None = None
            icon: str | None = None
            entity_registry_enabled_default: bool = True

        mod.SelectEntity = _SelectEntity
        mod.SelectEntityDescription = _SelectEntityDescription
        sys.modules["homeassistant.components.select"] = mod

    if "homeassistant.helpers.entity_registry" not in sys.modules:
        er_mod = types.ModuleType("homeassistant.helpers.entity_registry")
        sys.modules["homeassistant.helpers.entity_registry"] = er_mod
    helpers_mod = sys.modules["homeassistant.helpers"]
    if not hasattr(helpers_mod, "entity_registry"):
        helpers_mod.entity_registry = sys.modules["homeassistant.helpers.entity_registry"]
    if not hasattr(helpers_mod, "device_registry"):
        helpers_mod.device_registry = sys.modules["homeassistant.helpers.device_registry"]


def _make_coord(options: dict | None = None):
    _ensure_stubs()
    from tests.test_ha_signage import _load_pkg_module

    coord_mod = _load_pkg_module("coordinator")
    models_mod = _load_pkg_module("models")

    coord = coord_mod.AavaraDataUpdateCoordinator.__new__(coord_mod.AavaraDataUpdateCoordinator)
    coord.entry = types.SimpleNamespace(
        entry_id="entry_iso",
        unique_id="02074d698aaa",
        options=dict(options or {}),
    )
    coord.hass = types.SimpleNamespace(
        loop=types.SimpleNamespace(call_later=lambda *a, **k: None),
        async_create_task=lambda coro: None,
        bus=types.SimpleNamespace(async_fire=lambda *a, **k: None),
    )
    coord.client = types.SimpleNamespace(
        host="192.168.0.11",
        base_url="http://192.168.0.11",
        async_get_system=AsyncMock(return_value={"ip": "192.168.0.11", "mac": "02074D698AAA"}),
        async_get_devices=AsyncMock(return_value={"senders": [], "receivers": []}),
        async_get_scenes=AsyncMock(return_value=[]),
        async_get_static_json=AsyncMock(return_value=None),
        async_get_dante_devices=AsyncMock(return_value=[]),
        async_get_aes67_routes=AsyncMock(return_value=[]),
        async_get_http_audio_status=AsyncMock(return_value={}),
        async_get_signage_status=AsyncMock(return_value={}),
        async_switch_channel=AsyncMock(return_value={"ok": True}),
        async_dante_subscribe=AsyncMock(return_value={"ok": True}),
    )
    coord.data = models_mod.CoordinatorData()
    coord.master_device_id = "dev_master"
    coord._tcp_client = types.SimpleNamespace(connected=True)
    coord._optimistic_locks = {}
    coord._force_fresh = False
    coord._reconcile_handle = None
    coord._scenes_cache = {}
    coord._scenes_cache_ts = None
    coord._csv_tx_cache = []
    coord._csv_rx_cache = []
    coord._csv_cache_ts = None
    coord._audio_status_cache = {}
    coord._audio_status_cache_ts = None
    coord._known_tx_keys_by_ip = {}
    coord._known_tx_keys_by_ch = {}
    coord._known_rx_keys_by_ip = {}
    coord._schedule_reconcile = lambda **_kw: None
    coord.async_set_updated_data = lambda _d: None
    return coord


def test_follow_device_and_bidirectional_sync_removed() -> None:
    _ensure_stubs()
    from tests.test_ha_signage import _load_pkg_module

    const_mod = _load_pkg_module("const")
    assert not hasattr(const_mod, "MODE_FOLLOW_DEVICE")
    assert not hasattr(const_mod, "SERVICE_SET_MATRIX_SOURCE")
    assert const_mod.DATA_SOURCE_MODE_OPTIONS == ["traditional", "dante_av"]

    select_mod = _load_pkg_module("select")
    assert not hasattr(select_mod, "AavaraMatrixDataSourceSelect")

    models_mod = _load_pkg_module("models")
    sys_info = models_mod.SystemInfo()
    assert not hasattr(sys_info, "box_matrix_data_source")
    assert sys_info.ha_mode_setting == "traditional"

    coord = _make_coord(options={"matrix_source_mode": "follow_device"})
    assert coord._resolve_effective_mode() == "traditional"
    assert not hasattr(coord, "async_set_matrix_data_source")

    # TCP EVT TOPOLOGY VOICE_MATRIX=... must NOT override HA configured mode
    coord.data.system.effective_matrix_mode = "traditional"
    asyncio.run(coord._handle_tcp_event("EVT TOPOLOGY VOICE_MATRIX=dante_av INDEP=true"))
    assert coord.data.system.effective_matrix_mode == "traditional"
    assert coord.data.system.dante_indep_audio_enable is True

    init_text = (COMP_DIR / "__init__.py").read_text(encoding="utf-8")
    assert "SERVICE_SET_MATRIX_SOURCE" not in init_text
    assert "set_matrix_source" not in (COMP_DIR / "services.yaml").read_text(encoding="utf-8")


def test_traditional_csv_mode_names_and_no_offline_duplicate() -> None:
    coord = _make_coord(options={"matrix_source_mode": "traditional"})
    raw_senders = [
        {"ip": "192.168.0.11", "mac": "02074D698AAA", "channel": "0001", "name": "LiveTX1", "status": "s_srv_on"},
        {"ip": "192.168.0.221", "mac": "029C52F0DBDE", "channel": "0002", "name": "LiveTX2", "status": "s_srv_on"},
    ]
    raw_receivers = [
        {"ip": "192.168.0.229", "mac": "82413C73E358", "id": "1", "rx": "RX1", "name": "LiveRX1", "status": "s_srv_on"},
        {"ip": "192.168.0.30", "mac": "82EA196B8773", "id": "3", "rx": "RX3", "name": "LiveRX3", "status": "s_srv_on"},
    ]
    csv_tx = [
        {"ip": "192.168.0.11", "channel": "1", "name": "PS5"},
        {"ip": "192.168.0.221", "channel": "2", "name": "電腦"},
    ]
    csv_rx = [
        {"ip": "192.168.0.229", "id": "1", "name": "客廳電視"},
        {"ip": "192.168.0.30", "id": "3", "name": "Meeting Room TV"},
    ]

    async def _static(fn: str):
        return csv_tx if fn == "tx_setting.json" else (csv_rx if fn == "rx_setting.json" else None)

    coord.client.async_get_devices = AsyncMock(return_value={"senders": raw_senders, "receivers": raw_receivers})
    coord.client.async_get_static_json = AsyncMock(side_effect=_static)

    data1 = asyncio.run(coord._async_update_data())
    coord.client.async_get_dante_devices.assert_not_awaited()
    coord.client.async_get_aes67_routes.assert_not_awaited()
    assert {tx.name for tx in data1.senders.values()} == {"PS5", "電腦"}
    assert {rx.name for rx in data1.receivers.values()} == {"客廳電視", "Meeting Room TV"}
    keys_online = set(data1.senders.keys())
    assert "029c52f0dbde" in keys_online

    # Simulate TX2 briefly offline (absent from /v1/devices, still in CSV without MAC)
    coord.client.async_get_devices = AsyncMock(return_value={"senders": [raw_senders[0]], "receivers": raw_receivers})
    data2 = asyncio.run(coord._async_update_data())
    # Must reuse known MAC key instead of minting duplicate `192.168.0.221` key!
    assert set(data2.senders.keys()) == keys_online
    assert data2.senders["029c52f0dbde"].online is False
    assert data2.senders["029c52f0dbde"].name == "電腦"


def test_dante_av_only_mode_excludes_non_dante_rx3_and_uses_dante_names() -> None:
    coord = _make_coord(options={"matrix_source_mode": "dante_av"})
    raw_senders = [
        {"ip": "192.168.0.11", "mac": "02074D698AAA", "channel": "0001", "name": "PS5", "status": "s_srv_on"},
        {"ip": "192.168.0.221", "mac": "029C52F0DBDE", "channel": "0002", "name": "電腦", "status": "s_srv_on"},
        {"ip": "192.168.0.224", "mac": "0204722373FB", "channel": "0003", "name": "MediaPlayer", "status": "s_srv_on"},
    ]
    raw_receivers = [
        {"ip": "192.168.0.229", "mac": "82413C73E358", "id": "1", "rx": "RX1", "name": "客廳電視", "status": "s_srv_on"},
        {"ip": "192.168.0.228", "mac": "82BCFCE89682", "id": "2", "rx": "RX2", "name": "Bedroom TV", "status": "s_srv_on"},
        {"ip": "192.168.0.30", "mac": "82EA196B8773", "id": "3", "rx": "RX3", "name": "Meeting Room TV", "status": "s_srv_on"},
    ]
    dante_devs = [
        {"id": "02074dfffe698aaa", "name": "Aavara-TX-698aaa", "txChannels": [{"index": 1, "name": "01", "mediaType": "audio"}, {"index": 3, "name": "Video", "mediaType": "video"}]},
        {"id": "029c52fffef0dbde", "name": "Aavara-TX-MacBookPro", "txChannels": [{"index": 1, "name": "01", "mediaType": "audio"}, {"index": 3, "name": "Video", "mediaType": "video"}]},
        {"id": "020472fffe2373fb", "name": "Aavara-TX-WindowsPC", "txChannels": [{"index": 1, "name": "01", "mediaType": "audio"}, {"index": 3, "name": "Video", "mediaType": "video"}]},
        {"id": "82413cfffe73e358", "name": "Aavara-RX-73e358", "rxChannels": [{"index": 3, "name": "Video", "mediaType": "video", "subscribedDevice": "Aavara-TX-698aaa"}]},
        {"id": "82bcfcfffee89682", "name": "Aavara-RX-e89682", "rxChannels": [{"index": 3, "name": "Video", "mediaType": "video", "subscribedDevice": "Aavara-TX-MacBookPro"}]},
    ]
    # Pre-seed stale CSV cache to prove Dante mode wipes it
    coord._csv_tx_cache = [{"ip": "192.168.0.99", "channel": "9", "name": "STALE_CSV"}]
    coord.client.async_get_system = AsyncMock(
        return_value={"ip": "192.168.0.11", "mac": "02074D698AAA", "dante_indep_audio_enable": False}
    )
    coord.client.async_get_devices = AsyncMock(return_value={"senders": raw_senders, "receivers": raw_receivers})
    coord.client.async_get_dante_devices = AsyncMock(return_value=dante_devs)

    data = asyncio.run(coord._async_update_data())
    coord.client.async_get_static_json.assert_not_awaited()
    assert coord._csv_tx_cache == []
    assert {tx.name for tx in data.senders.values()} == {
        "Aavara-TX-698aaa",
        "Aavara-TX-MacBookPro",
        "Aavara-TX-WindowsPC",
    }
    assert {rx.name for rx in data.receivers.values()} == {
        "Aavara-RX-73e358",
        "Aavara-RX-e89682",
    }
    # Non-Dante RX3 (192.168.0.30) MUST be excluded
    assert all(rx.ip != "192.168.0.30" for rx in data.receivers.values())
    assert set(data.video_options) == {
        "Aavara-TX-698aaa",
        "Aavara-TX-MacBookPro",
        "Aavara-TX-WindowsPC",
    }


def test_registry_reconcile_and_purge() -> None:
    _ensure_stubs()
    from tests.test_ha_signage import _load_pkg_module

    entity_mod = _load_pkg_module("entity")
    models_mod = _load_pkg_module("models")

    class _Dev:
        def __init__(self, dev_id: str, idents: set, name: str) -> None:
            self.id = dev_id
            self.identifiers = idents
            self.name = name

    class _Ent:
        def __init__(self, entity_id: str, unique_id: str, device_id: str) -> None:
            self.entity_id = entity_id
            self.unique_id = unique_id
            self.device_id = device_id

    entry_id = "entry_iso"
    mid = "02074d698aaa"
    devices = [
        _Dev("dev_master", {("aavara_avoip", f"master_{mid}")}, "Master"),
        _Dev("dev_tx_ok", {("aavara_avoip", f"tx_{mid}_029c52f0dbde")}, "OldName (CH 0002)"),
        _Dev("dev_tx_ghost", {("aavara_avoip", f"tx_{mid}_192.168.0.221")}, "Ghost TX"),
        _Dev("dev_rx3_stale", {("aavara_avoip", f"rx_{mid}_82ea196b8773")}, "Meeting Room TV (RX3)"),
    ]
    entities = [
        _Ent("select.matrix_data_source", f"{entry_id}_matrix_data_source", "dev_master"),
        _Ent("camera.tx_ok", f"{entry_id}_tx_029c52f0dbde_cam", "dev_tx_ok"),
        _Ent("camera.tx_ghost", f"{entry_id}_tx_192.168.0.221_cam", "dev_tx_ghost"),
        _Ent("media_player.rx3", f"{entry_id}_rx_82ea196b8773_mp", "dev_rx3_stale"),
    ]
    removed_devs: list[str] = []
    removed_ents: list[str] = []
    updated_devs: list[tuple[str, str]] = []

    class _FakeDevReg:
        def async_remove_device(self, dev_id: str) -> None:
            removed_devs.append(dev_id)
            devices[:] = [d for d in devices if d.id != dev_id]

        def async_update_device(self, dev_id: str, **kwargs) -> None:
            updated_devs.append((dev_id, kwargs.get("name", "")))
            for d in devices:
                if d.id == dev_id and "name" in kwargs:
                    d.name = kwargs["name"]

    class _FakeEntReg:
        def async_remove(self, ent_id: str) -> None:
            removed_ents.append(ent_id)
            entities[:] = [e for e in entities if e.entity_id != ent_id]

    fake_dr = _FakeDevReg()
    fake_er = _FakeEntReg()
    orig_dr = (
        getattr(entity_mod.dr, "async_get", None),
        getattr(entity_mod.dr, "async_entries_for_config_entry", None),
    )
    orig_er = (
        getattr(entity_mod.er, "async_get", None),
        getattr(entity_mod.er, "async_entries_for_config_entry", None),
        getattr(entity_mod.er, "async_entries_for_device", None),
    )
    entity_mod.dr.async_get = lambda _h: fake_dr
    entity_mod.dr.async_entries_for_config_entry = lambda _r, _e: list(devices)
    entity_mod.er.async_get = lambda _h: fake_er
    entity_mod.er.async_entries_for_config_entry = lambda _r, _e: list(entities)
    entity_mod.er.async_entries_for_device = lambda _r, dev_id, include_disabled_entities=True: [
        e for e in entities if e.device_id == dev_id
    ]
    try:
        coord = _make_coord(options={"matrix_source_mode": "dante_av"})
        # Safety guard: empty senders AND receivers must NOT delete TX/RX devices
        entity_mod.async_reconcile_registries(object(), coord)
        assert removed_devs == []
        assert "select.matrix_data_source" in removed_ents

        # Now populate Dante AV devices (only TX2)
        coord.data = models_mod.CoordinatorData(
            system=models_mod.SystemInfo(effective_matrix_mode="dante_av"),
            senders={
                "029c52f0dbde": models_mod.SenderNode(
                    key="029c52f0dbde", name="Aavara-TX-MacBookPro", ip="192.168.0.221", channel="0002"
                )
            },
            receivers={},
        )
        entity_mod.async_reconcile_registries(object(), coord)
        assert "dev_tx_ghost" in removed_devs
        assert "dev_rx3_stale" in removed_devs
        assert "dev_master" not in removed_devs
        assert "dev_tx_ok" not in removed_devs
        assert "camera.tx_ghost" in removed_ents
        assert "media_player.rx3" in removed_ents
        assert ("dev_tx_ok", "Aavara-TX-MacBookPro") in updated_devs

        # Full purge on mode switch removes remaining TX/RX devices while keeping Master
        entity_mod.async_purge_node_registries(object(), coord.entry)
        assert [d.id for d in devices] == ["dev_master"]
    finally:
        for attr, val in zip(("async_get", "async_entries_for_config_entry"), orig_dr):
            if val is None and hasattr(entity_mod.dr, attr):
                delattr(entity_mod.dr, attr)
            elif val is not None:
                setattr(entity_mod.dr, attr, val)
        for attr, val in zip(("async_get", "async_entries_for_config_entry", "async_entries_for_device"), orig_er):
            if val is None and hasattr(entity_mod.er, attr):
                delattr(entity_mod.er, attr)
            elif val is not None:
                setattr(entity_mod.er, attr, val)
