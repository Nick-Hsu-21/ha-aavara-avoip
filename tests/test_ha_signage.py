"""Validation tests for Home Assistant Aavara PB9700 v1.4.0 Digital Signage support."""
from __future__ import annotations

import asyncio
import importlib.util
import json
from pathlib import Path
import py_compile
import sys
import types
from unittest.mock import AsyncMock

import pytest

HA_ROOT = Path(__file__).resolve().parents[1]
COMP_DIR = HA_ROOT / "custom_components" / "aavara_avoip"


def _install_ha_stubs() -> None:
    """Install lightweight Home Assistant module stubs for isolated unit tests."""
    if "homeassistant" in sys.modules:
        return

    ha_mod = types.ModuleType("homeassistant")
    ha_const = types.ModuleType("homeassistant.const")

    class _Platform:
        MEDIA_PLAYER = "media_player"
        SELECT = "select"
        CAMERA = "camera"
        SCENE = "scene"
        SENSOR = "sensor"
        BINARY_SENSOR = "binary_sensor"
        SWITCH = "switch"
        NUMBER = "number"
        BUTTON = "button"

    class _EntityCategory:
        CONFIG = "config"
        DIAGNOSTIC = "diagnostic"

    ha_const.Platform = _Platform
    ha_const.EntityCategory = _EntityCategory
    ha_const.CONF_HOST = "host"
    ha_const.EVENT_HOMEASSISTANT_STOP = "homeassistant_stop"

    sys.modules["homeassistant"] = ha_mod
    sys.modules["homeassistant.const"] = ha_const

    for sub in (
        "homeassistant.components",
        "homeassistant.components.binary_sensor",
        "homeassistant.components.button",
        "homeassistant.config_entries",
        "homeassistant.core",
        "homeassistant.exceptions",
        "homeassistant.helpers",
        "homeassistant.helpers.device_registry",
        "homeassistant.helpers.entity",
        "homeassistant.helpers.entity_platform",
        "homeassistant.helpers.update_coordinator",
        "homeassistant.helpers.aiohttp_client",
    ):
        m = types.ModuleType(sub)
        m.__path__ = []
        sys.modules[sub] = m

    class _BinarySensorEntity:
        pass

    class _ButtonEntity:
        pass

    class _Entity:
        pass

    class _BinarySensorDeviceClass:
        CONNECTIVITY = "connectivity"

    class _CoordEntity:
        def __init__(self, coordinator) -> None:
            self.coordinator = coordinator

        @classmethod
        def __class_getitem__(cls, _item):
            return cls

    class _DataUpdateCoord:
        @classmethod
        def __class_getitem__(cls, _item):
            return cls

    sys.modules["homeassistant.components.binary_sensor"].BinarySensorEntity = _BinarySensorEntity
    sys.modules["homeassistant.components.binary_sensor"].BinarySensorDeviceClass = _BinarySensorDeviceClass
    sys.modules["homeassistant.components.button"].ButtonEntity = _ButtonEntity
    sys.modules["homeassistant.config_entries"].ConfigEntry = object
    sys.modules["homeassistant.core"].HomeAssistant = object
    sys.modules["homeassistant.exceptions"].HomeAssistantError = Exception
    sys.modules["homeassistant.helpers.device_registry"].CONNECTION_NETWORK_MAC = "mac"
    sys.modules["homeassistant.helpers.device_registry"].DeviceInfo = dict
    sys.modules["homeassistant.helpers.entity"].Entity = _Entity
    sys.modules["homeassistant.helpers.entity"].DeviceInfo = dict
    sys.modules["homeassistant.helpers.entity_platform"].AddEntitiesCallback = object
    sys.modules["homeassistant.helpers.update_coordinator"].CoordinatorEntity = _CoordEntity
    sys.modules["homeassistant.helpers.update_coordinator"].DataUpdateCoordinator = _DataUpdateCoord
    sys.modules["homeassistant.helpers.update_coordinator"].UpdateFailed = Exception

    if "aiohttp" not in sys.modules:
        aio = types.ModuleType("aiohttp")
        aio.ClientError = Exception
        aio.ClientSession = object
        aio.ClientTimeout = lambda **kw: kw
        sys.modules["aiohttp"] = aio


def _load_pkg_module(mod_name: str):
    _install_ha_stubs()
    pkg_name = "custom_components.aavara_avoip"
    if "custom_components" not in sys.modules:
        cc = types.ModuleType("custom_components")
        cc.__path__ = [str(HA_ROOT / "custom_components")]
        sys.modules["custom_components"] = cc
    if pkg_name not in sys.modules:
        pkg = types.ModuleType(pkg_name)
        pkg.__path__ = [str(COMP_DIR)]
        sys.modules[pkg_name] = pkg

    full_name = f"{pkg_name}.{mod_name}"
    if full_name in sys.modules:
        return sys.modules[full_name]
    spec = importlib.util.spec_from_file_location(full_name, COMP_DIR / f"{mod_name}.py")
    assert spec and spec.loader
    mod = importlib.util.module_from_spec(spec)
    sys.modules[full_name] = mod
    spec.loader.exec_module(mod)
    return mod


def test_all_ha_python_files_compile_cleanly() -> None:
    for py_file in sorted(COMP_DIR.glob("*.py")):
        py_compile.compile(str(py_file), doraise=True)


def test_manifest_and_services_yaml_v140() -> None:
    manifest = json.loads((COMP_DIR / "manifest.json").read_text(encoding="utf-8"))
    assert manifest["version"] == "1.4.5"
    assert manifest["domain"] == "aavara_avoip"

    brand_dir = COMP_DIR / "brand"
    for fn in (
        "icon.png",
        "icon@2x.png",
        "logo.png",
        "logo@2x.png",
        "dark_icon.png",
        "dark_icon@2x.png",
        "dark_logo.png",
        "dark_logo@2x.png",
    ):
        assert (brand_dir / fn).is_file(), f"Missing brand asset: {fn}"

    init_text = (COMP_DIR / "__init__.py").read_text(encoding="utf-8")
    assert 'CARD_MODULE_URL = f"{CARD_URL_PATH}?v=1.4.5"' in init_text

    card_comp = (COMP_DIR / "www" / "aavara-av-matrix-card.js").read_bytes()
    card_root = (COMP_DIR.parents[1] / "www" / "aavara-av-matrix-card.js").read_bytes()
    assert card_comp == card_root, "Lovelace card copies diverged!"
    card_text = card_comp.decode("utf-8")
    assert "const CARD_VERSION = '1.4.5';" in card_text
    assert "[hidden] {\n    display: none !important;\n  }" in card_text
    assert "auto_audio: true" in card_text
    assert "#handleImageFailure" in card_text
    assert "#startHealthSweeper" in card_text
    assert "#armAudioUnlockListener" in card_text

    services_text = (COMP_DIR / "services.yaml").read_text(encoding="utf-8")
    for svc in ("signage_alert:", "signage_clear:", "signage_alpha:"):
        assert svc in services_text


def test_snapshot_three_tier_self_healing_fallback() -> None:
    client_mod = _load_pkg_module("client")
    calls: list[str] = []

    class _FakeContent:
        def __init__(self, chunks: list[bytes]) -> None:
            self._chunks = chunks

        async def iter_chunked(self, size: int):
            _ = size
            for c in self._chunks:
                yield c

    class _FakeResp:
        def __init__(self, status: int, body: bytes = b"", chunks: list[bytes] | None = None) -> None:
            self.status = status
            self._body = body
            self.content = _FakeContent(chunks or [])

        async def __aenter__(self):
            return self

        async def __aexit__(self, *args):
            return False

        async def read(self) -> bytes:
            return self._body

    jpeg_frame = b"\xff\xd8\xff\xe0TEST_JPEG_DATA\xff\xd9"
    responses: list[_FakeResp] = []

    class _FakeSession:
        def get(self, url: str, timeout=None):
            _ = timeout
            calls.append(url)
            return responses.pop(0)

    async def _run() -> None:
        api = client_mod.AavaraApiClient(session=_FakeSession(), host="192.168.0.11")
        # Scenario 1: scaled snapshot returns corrupt bytes, bare fails, stream yields valid JPEG frame
        responses[:] = [
            _FakeResp(200, b"not-a-jpeg"),
            _FakeResp(500, b""),
            _FakeResp(200, chunks=[b"--boundary\r\nContent-Type: image/jpeg\r\n\r\n", jpeg_frame, b"\r\n--boundary"]),
        ]
        got = await api.async_get_snapshot("192.168.0.11")
        assert got == jpeg_frame
        assert len(calls) == 3

        # Scenario 2: all 3 tiers fail transiently -> return cached stale frame within 15s
        api._snapshot_cache["192.168.0.11"] = (client_mod.time.monotonic() - 5.0, jpeg_frame)
        responses[:] = [_FakeResp(503), _FakeResp(503), _FakeResp(503)]
        got_stale = await api.async_get_snapshot("192.168.0.11")
        assert got_stale == jpeg_frame

        # Scenario 3: cache expired beyond 15s and all tiers fail -> None
        api._mjpeg_fail_counts.clear()
        api._snapshot_cache["192.168.0.11"] = (client_mod.time.monotonic() - 20.0, jpeg_frame)
        responses[:] = [_FakeResp(503), _FakeResp(503), _FakeResp(503)]
        got_none = await api.async_get_snapshot("192.168.0.11")
        assert got_none is None

    asyncio.run(_run())


def test_via_device_id_no_deprecation() -> None:
    entity_mod = _load_pkg_module("entity")
    models = _load_pkg_module("models")

    class _FakeEntry:
        entry_id = "entry_via"
        unique_id = "master_uid"

    class _FakeClient:
        host = "192.168.0.11"
        base_url = "http://192.168.0.11"

    class _FakeCoord:
        entry = _FakeEntry()
        client = _FakeClient()
        master_device_id = "dev_master_123"
        data = models.CoordinatorData(
            receivers={"rx_1": models.ReceiverNode(key="rx_1", rx_id="1", rx_label="RX1", name="Lobby", ip="192.168.0.229")},
            senders={"tx_1": models.SenderNode(key="tx_1", channel="0001", name="Cam1", ip="192.168.0.11")},
        )

    orig_flag = entity_mod._SUPPORTS_VIA_DEVICE_ID
    try:
        entity_mod._SUPPORTS_VIA_DEVICE_ID = True
        rx_ent = entity_mod.AavaraReceiverEntity(_FakeCoord(), "rx_1")
        tx_ent = entity_mod.AavaraSenderEntity(_FakeCoord(), "tx_1")
        assert rx_ent._attr_device_info.get("via_device_id") == "dev_master_123"
        assert "via_device" not in rx_ent._attr_device_info
        assert tx_ent._attr_device_info.get("via_device_id") == "dev_master_123"
        assert "via_device" not in tx_ent._attr_device_info

        entity_mod._SUPPORTS_VIA_DEVICE_ID = False
        rx_legacy = entity_mod.AavaraReceiverEntity(_FakeCoord(), "rx_1")
        assert "via_device" in rx_legacy._attr_device_info
        assert "via_device_id" not in rx_legacy._attr_device_info
    finally:
        entity_mod._SUPPORTS_VIA_DEVICE_ID = orig_flag


def test_master_tx1_unmerge_migration() -> None:
    entity_mod = _load_pkg_module("entity")
    models = _load_pkg_module("models")

    class _FakeEntry:
        entry_id = "entry_mig"
        unique_id = "02074d698aaa"

    class _FakeClient:
        host = "192.168.0.11"
        base_url = "http://192.168.0.11"

    class _FakeCoord:
        entry = _FakeEntry()
        client = _FakeClient()
        data = models.CoordinatorData(
            system=models.SystemInfo(mac="02074d698aaa", version="Web 3.4.248")
        )

    master_info = entity_mod._master_device_info(_FakeCoord())
    assert "connections" not in master_info
    assert master_info["identifiers"] == {("aavara_avoip", "master_02074d698aaa")}

    class _FakeDev:
        id = "dev_master_existing"
        connections = {("mac", "02074d698aaa")}
        identifiers = {("aavara_avoip", "master_02074d698aaa"), ("aavara_avoip", "tx_02074d698aaa_02074d698aaa")}

    update_calls: list[dict] = []
    create_calls: list[dict] = []

    class _FakeReg:
        def async_get_device(self, identifiers=None):
            _ = identifiers
            return _FakeDev()

        def async_update_device(self, device_id, **kwargs):
            update_calls.append({"device_id": device_id, **kwargs})

        def async_get_or_create(self, **kwargs):
            create_calls.append(kwargs)
            return _FakeDev()

    orig_dr_get = getattr(entity_mod.dr, "async_get", None)
    entity_mod.dr.async_get = lambda hass: _FakeReg()
    try:
        dev_id = entity_mod.async_ensure_master_device(object(), _FakeCoord())
        assert dev_id == "dev_master_existing"
        assert len(update_calls) == 1
        assert update_calls[0]["new_connections"] == set()
        assert update_calls[0]["new_identifiers"] == {("aavara_avoip", "master_02074d698aaa")}
        assert "connections" not in create_calls[0]
    finally:
        if orig_dr_get is None:
            delattr(entity_mod.dr, "async_get")
        else:
            entity_mod.dr.async_get = orig_dr_get


def test_snapshot_triggers_mjpeg_restart_with_cooldown() -> None:
    client_mod = _load_pkg_module("client")
    jpeg_ok = b"\xff\xd8\xff\xe0RECOVERED\xff\xd9"
    requested_urls: list[str] = []

    class _FakeResp:
        def __init__(self, status: int, body: bytes = b"") -> None:
            self.status = status
            self._body = body
            self.content = self

        async def __aenter__(self):
            return self

        async def __aexit__(self, *args):
            return False

        async def read(self) -> bytes:
            return self._body

        async def iter_chunked(self, size: int):
            _ = size
            if self._body:
                yield self._body

    queue: list[_FakeResp] = []

    class _FakeSession:
        def get(self, url: str, timeout=None):
            _ = timeout
            requested_urls.append(url)
            return queue.pop(0)

    async def _run() -> None:
        api = client_mod.AavaraApiClient(session=_FakeSession(), host="192.168.0.11")
        orig_sleep = client_mod.asyncio.sleep

        async def _no_sleep(_sec):
            return None

        client_mod.asyncio.sleep = _no_sleep
        try:
            # First failure cycle (3 empty responses) -> count=1, no restart yet
            queue[:] = [_FakeResp(200, b""), _FakeResp(200, b""), _FakeResp(200, b"")]
            assert await api.async_get_snapshot("192.168.0.221") is None
            assert not any("mjpeg_restart.cgi" in u for u in requested_urls)

            # Second failure cycle -> count=2 -> auto-restart called -> retry recovers valid JPEG!
            queue[:] = [
                _FakeResp(200, b""),
                _FakeResp(200, b""),
                _FakeResp(200, b""),
                _FakeResp(200, b'{"status":"ok"}'),  # direct mjpeg_restart.cgi
                _FakeResp(200, jpeg_ok),            # recovered snapshot
            ]
            got = await api.async_get_snapshot("192.168.0.221")
            assert got == jpeg_ok
            assert sum(1 for u in requested_urls if "mjpeg_restart.cgi" in u) == 1

            # Verify cooldown blocks immediate second restart
            api._snapshot_cache.clear()
            queue[:] = [_FakeResp(200, b"")] * 6
            assert await api.async_get_snapshot("192.168.0.221") is None
            assert await api.async_get_snapshot("192.168.0.221") is None
            assert sum(1 for u in requested_urls if "mjpeg_restart.cgi" in u) == 1
            assert api.is_mjpeg_degraded("192.168.0.221") is True
        finally:
            client_mod.asyncio.sleep = orig_sleep

    asyncio.run(_run())


def test_sender_camera_falls_back_to_tuned_rx() -> None:
    _install_ha_stubs()
    # Provide minimal camera stub for loading camera.py cleanly
    if "homeassistant.components.camera" not in sys.modules:
        cam_stub = types.ModuleType("homeassistant.components.camera")

        class _Camera:
            pass

        cam_stub.Camera = _Camera
        sys.modules["homeassistant.components.camera"] = cam_stub
    if "aiohttp.web" not in sys.modules:
        web_stub = types.ModuleType("aiohttp.web")
        web_stub.Request = object
        web_stub.StreamResponse = object
        web_stub.Response = lambda **kw: kw
        web_stub.HTTPBadGateway = type("HTTPBadGateway", (Exception,), {})
        web_stub.HTTPGatewayTimeout = type("HTTPGatewayTimeout", (Exception,), {})
        sys.modules["aiohttp"].web = web_stub
        sys.modules["aiohttp.web"] = web_stub
    ha_aio = sys.modules["homeassistant.helpers.aiohttp_client"]
    if not hasattr(ha_aio, "async_aiohttp_proxy_web"):
        ha_aio.async_aiohttp_proxy_web = lambda *a, **k: None
    if not hasattr(ha_aio, "async_get_clientsession"):
        ha_aio.async_get_clientsession = lambda *a, **k: None

    cam_mod = _load_pkg_module("camera")
    models = _load_pkg_module("models")
    rx_jpeg = b"\xff\xd8\xff\xe0RX2_FALLBACK\xff\xd9"
    queried: list[str] = []

    class _FakeEntry:
        entry_id = "entry_cam"
        unique_id = "uid_cam"

    class _FakeClient:
        host = "192.168.0.11"
        base_url = "http://192.168.0.11"

        async def async_get_snapshot(self, ip: str):
            queried.append(ip)
            return rx_jpeg if ip == "192.168.0.228" else None

    class _FakeCoord:
        entry = _FakeEntry()
        client = _FakeClient()
        master_device_id = "dev_master"
        data = models.CoordinatorData(
            senders={
                "tx_2": models.SenderNode(key="tx_2", channel="0002", name="PC", ip="192.168.0.221", online=True)
            },
            receivers={
                "rx_2": models.ReceiverNode(
                    key="rx_2",
                    rx_id="2",
                    rx_label="RX2",
                    name="Bedroom TV",
                    ip="192.168.0.228",
                    online=True,
                    channel_video="0002",
                )
            },
        )

    cam = cam_mod.AavaraSenderCamera(_FakeCoord(), "tx_2")
    got = asyncio.run(cam.async_camera_image())
    assert got == rx_jpeg
    assert queried == ["192.168.0.221", "192.168.0.228"]


def test_signage_models_client_and_sensor() -> None:
    const = _load_pkg_module("const")
    assert const.SERVICE_SIGNAGE_ALERT == "signage_alert"
    assert const.SERVICE_SIGNAGE_CLEAR == "signage_clear"
    assert const.SERVICE_SIGNAGE_ALPHA == "signage_alpha"

    models = _load_pkg_module("models")
    rx = models.ReceiverNode(
        key="rx_1",
        rx_id="1",
        rx_label="RX1",
        name="Lobby Display",
        ip="192.168.0.229",
        signage_running=True,
        signage_pip_active=True,
        signage_pip_coexist=True,
        signage_layout_hash="c7852cc0d578a416",
        signage_video_mode="fullscreen_overlay",
    )
    data = models.CoordinatorData(receivers={"rx_1": rx}, signage_active_count=1)
    assert data.signage_active_count == 1
    assert rx.signage_pip_coexist is True

    client_mod = _load_pkg_module("client")
    api = client_mod.AavaraApiClient(session=object(), host="192.168.0.11")
    api._api_get = AsyncMock(  # type: ignore[method-assign]
        return_value={
            "ok": True,
            "data": {
                "rx": {
                    "192.168.0.229": {
                        "running": True,
                        "pip_active": True,
                        "pip_coexist": True,
                        "layout_hash": "quick_banner",
                    }
                }
            },
        }
    )
    api._api_post = AsyncMock(return_value={"ok": True})  # type: ignore[method-assign]

    async def _exercise() -> None:
        st = await api.async_get_signage_status()
        assert st["rx"]["192.168.0.229"]["pip_coexist"] is True
        await api.async_signage_alert("192.168.0.229", preset="evacuation", text="EXIT", ttl_sec=30)
        api._api_post.assert_awaited_with(
            "signage/alert",
            {"targets": "192.168.0.229", "preset": "evacuation", "text": "EXIT", "ttl_sec": 30},
        )
        await api.async_signage_alpha("all", alpha=99)
        api._api_post.assert_awaited_with("signage/alpha", {"targets": "all", "alpha": 31})
        await api.async_signage_clear("all")
        api._api_post.assert_awaited_with("signage/clear", {"targets": "all"})

    asyncio.run(_exercise())

    entity_mod = _load_pkg_module("entity")
    _ = entity_mod
    bin_mod = _load_pkg_module("binary_sensor")

    class _FakeEntry:
        entry_id = "entry_test"
        unique_id = None

    class _FakeCoord:
        entry = _FakeEntry()

        def __init__(self, d):
            self.data = d

    sensor = bin_mod.AavaraReceiverSignageActiveSensor(_FakeCoord(data), "rx_1")
    assert sensor.is_on is True
    assert sensor.extra_state_attributes == {
        "pip_active": True,
        "pip_coexist": True,
        "layout_hash": "c7852cc0d578a416",
        "video_mode": "fullscreen_overlay",
    }
