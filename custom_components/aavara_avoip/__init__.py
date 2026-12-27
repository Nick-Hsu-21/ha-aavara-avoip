"""Aavara PB9700 AV over IP Home Assistant Integration."""

from __future__ import annotations

import logging
from pathlib import Path
import secrets
from typing import Any

import voluptuous as vol

from homeassistant.config_entries import ConfigEntry
from homeassistant.const import CONF_HOST, EVENT_HOMEASSISTANT_STOP
from homeassistant.core import HomeAssistant, ServiceCall
from homeassistant.exceptions import HomeAssistantError
from homeassistant.helpers import config_validation as cv
from homeassistant.helpers.aiohttp_client import async_get_clientsession

from .audio_proxy import (
    AavaraAudioProxyManager,
    AavaraAudioTokenView,
    AavaraRxAudioMp3View,
    AavaraRxAudioPcmView,
    AavaraTxAudioMp3View,
    AavaraTxAudioPcmView,
)
from .client import AavaraApiClient
from .const import (
    AUDIO_PROXY_MANAGER_KEY,
    AUDIO_VIEWS_REGISTERED_KEY,
    CONF_AUDIO_SIGN_SECRET,
    CONF_ENABLE_AUDIO_SERVICES,
    CONF_HTTP_PORT,
    CONF_MATRIX_SOURCE_MODE,
    CONF_MJPEG_PORT,
    CONF_POLL_INTERVAL,
    CONF_TCP_PORT,
    CONF_USE_HTTPS,
    DEFAULT_HTTP_PORT,
    DEFAULT_MJPEG_PORT,
    DEFAULT_POLL_INTERVAL,
    DEFAULT_TCP_PORT,
    DOMAIN,
    MATRIX_SOURCE_DANTE,
    MATRIX_SOURCE_TRADITIONAL,
    PLATFORMS,
    SERVICE_BOSE_GAIN,
    SERVICE_BOSE_MUTE,
    SERVICE_BOSE_PRESET,
    SERVICE_DANTE_SUBSCRIBE,
    SERVICE_LAYER_MAP,
    SERVICE_PLAY_FOLLOW_AUDIO,
    SERVICE_SEND_CEC,
    SERVICE_SEND_IR,
    SERVICE_SEND_OSD,
    SERVICE_SEND_RS232,
    SERVICE_SET_DANTE_NAME,
    SERVICE_SIGNAGE_ALERT,
    SERVICE_SIGNAGE_ALPHA,
    SERVICE_SIGNAGE_CLEAR,
    SERVICE_SWITCH_DISCRETE,
    SERVICE_YAMAHA_FADER,
    SERVICE_YAMAHA_MUTE,
    format_channel_id,
)
from .coordinator import AavaraDataUpdateCoordinator
from .entity import (
    async_ensure_master_device,
    async_purge_node_registries,
    async_reconcile_registries,
)

_LOGGER = logging.getLogger(__name__)

ALL_SERVICES = (
    SERVICE_SEND_CEC,
    SERVICE_SEND_IR,
    SERVICE_SEND_RS232,
    SERVICE_SEND_OSD,
    SERVICE_SWITCH_DISCRETE,
    SERVICE_DANTE_SUBSCRIBE,
    SERVICE_SET_DANTE_NAME,
    SERVICE_YAMAHA_FADER,
    SERVICE_YAMAHA_MUTE,
    SERVICE_BOSE_GAIN,
    SERVICE_BOSE_MUTE,
    SERVICE_BOSE_PRESET,
    SERVICE_PLAY_FOLLOW_AUDIO,
    SERVICE_SIGNAGE_ALERT,
    SERVICE_SIGNAGE_CLEAR,
    SERVICE_SIGNAGE_ALPHA,
)


def _get_coordinator(hass: HomeAssistant, entry_id: str | None = None) -> AavaraDataUpdateCoordinator:
    entries: dict[str, AavaraDataUpdateCoordinator] = hass.data.get(DOMAIN, {})
    if not entries:
        raise HomeAssistantError("No configured Aavara PB9700 controller available")
    if entry_id and entry_id in entries:
        return entries[entry_id]
    return next(iter(entries.values()))


def _async_register_services(hass: HomeAssistant) -> None:
    """Register domain services once for all Aavara PB9700 config entries."""
    if hass.services.has_service(DOMAIN, SERVICE_SEND_CEC):
        return

    async def _handle_cec(call: ServiceCall) -> None:
        coord = _get_coordinator(hass, call.data.get("entry_id"))
        await coord.client.async_device_control(
            call.data["target"], "cec", action=call.data["action"]
        )

    async def _handle_ir(call: ServiceCall) -> None:
        coord = _get_coordinator(hass, call.data.get("entry_id"))
        key = call.data.get("key")
        code = call.data.get("code")
        protocol = "irss" if key else "ir"
        await coord.client.async_device_control(
            call.data["target"], protocol, key=key, code=code
        )

    async def _handle_rs232(call: ServiceCall) -> None:
        coord = _get_coordinator(hass, call.data.get("entry_id"))
        await coord.client.async_device_control(
            call.data["target"],
            "rs232",
            data=call.data["data"],
            code_type=call.data.get("code_type", "a"),
        )

    async def _handle_osd(call: ServiceCall) -> None:
        coord = _get_coordinator(hass, call.data.get("entry_id"))
        await coord.client.async_device_control(
            call.data["target"],
            "osd",
            text=call.data.get("text", "OFF"),
        )

    async def _handle_switch_discrete(call: ServiceCall) -> None:
        coord = _get_coordinator(hass, call.data.get("entry_id"))
        rx_ref = call.data["rx"]
        ch = format_channel_id(call.data["channel"])
        layer = str(call.data.get("layer", "all")).lower()
        svc = SERVICE_LAYER_MAP.get(layer, "z")
        rx_node = coord.data.resolve_receiver_by_any(rx_ref)
        if rx_node is not None:
            if layer == "all":
                await coord.async_select_source(rx_node.key, ch)
            else:
                await coord.async_select_layer(rx_node.key, layer, ch)
            return
        await coord.client.async_switch_channel(rx_ref, ch, svc)
        coord._schedule_reconcile(delay=1.0, fresh=True)

    async def _handle_dante_subscribe(call: ServiceCall) -> None:
        coord = _get_coordinator(hass, call.data.get("entry_id"))
        await coord.client.async_dante_subscribe(
            call.data["rx_device"],
            specs=call.data.get("specs"),
            rx_channel=call.data.get("rx_channel", "1"),
            tx_device=call.data.get("tx_device", ""),
            tx_channel=call.data.get("tx_channel", ""),
        )
        coord._schedule_reconcile(delay=1.0, fresh=True)

    async def _handle_set_dante_name(call: ServiceCall) -> None:
        coord = _get_coordinator(hass, call.data.get("entry_id"))
        ch_type = call.data.get("ch_type")
        if ch_type:
            await coord.client.async_dante_set_channel_name(
                call.data["device"],
                ch_type,
                int(call.data.get("channel", 1)),
                call.data.get("new_name", ""),
            )
        else:
            await coord.client.async_dante_set_device_name(
                call.data["device"],
                call.data.get("new_name", ""),
            )
        coord._schedule_reconcile(delay=1.0, fresh=True)

    async def _handle_yamaha_fader(call: ServiceCall) -> None:
        coord = _get_coordinator(hass, call.data.get("entry_id"))
        if not coord.entry.options.get(CONF_ENABLE_AUDIO_SERVICES, True):
            raise HomeAssistantError("Audio DSP services are disabled in options")
        await coord.client.async_yamaha_fader(
            call.data.get("family", "dm"), call.data["channel"], float(call.data["level"])
        )

    async def _handle_yamaha_mute(call: ServiceCall) -> None:
        coord = _get_coordinator(hass, call.data.get("entry_id"))
        if not coord.entry.options.get(CONF_ENABLE_AUDIO_SERVICES, True):
            raise HomeAssistantError("Audio DSP services are disabled in options")
        await coord.client.async_yamaha_mute(
            call.data.get("family", "dm"), call.data["channel"], bool(call.data["mute"])
        )

    async def _handle_bose_gain(call: ServiceCall) -> None:
        coord = _get_coordinator(hass, call.data.get("entry_id"))
        if not coord.entry.options.get(CONF_ENABLE_AUDIO_SERVICES, True):
            raise HomeAssistantError("Audio DSP services are disabled in options")
        await coord.client.async_bose_gain(
            call.data["module"], call.data["index"], float(call.data["value"])
        )

    async def _handle_bose_mute(call: ServiceCall) -> None:
        coord = _get_coordinator(hass, call.data.get("entry_id"))
        if not coord.entry.options.get(CONF_ENABLE_AUDIO_SERVICES, True):
            raise HomeAssistantError("Audio DSP services are disabled in options")
        await coord.client.async_bose_mute(
            call.data["module"], call.data["index"], bool(call.data["mute"])
        )

    async def _handle_bose_preset(call: ServiceCall) -> None:
        coord = _get_coordinator(hass, call.data.get("entry_id"))
        if not coord.entry.options.get(CONF_ENABLE_AUDIO_SERVICES, True):
            raise HomeAssistantError("Audio DSP services are disabled in options")
        await coord.client.async_bose_preset(call.data["preset"])

    async def _handle_play_follow_audio(call: ServiceCall) -> None:
        coord = _get_coordinator(hass, call.data.get("entry_id"))
        mgr: AavaraAudioProxyManager | None = hass.data.get(AUDIO_PROXY_MANAGER_KEY)
        if mgr is None:
            raise HomeAssistantError("Aavara Follow-RX audio proxy is unavailable")
        rx_ref = call.data["rx"]
        rx_node = coord.data.resolve_receiver_by_any(rx_ref)
        if rx_node is None:
            raise HomeAssistantError(f"Unknown receiver: {rx_ref}")
        follow = str(call.data.get("follow", "audio")).lower()
        url = mgr.build_follow_mp3_url(coord.entry, rx_node.key, follow=follow)
        if not url:
            raise HomeAssistantError("Failed to sign Follow-RX MP3 URL")
        await hass.services.async_call(
            "media_player",
            "play_media",
            {
                "entity_id": call.data["target_media_player"],
                "media_content_id": url,
                "media_content_type": "music",
            },
            blocking=True,
        )

    hass.services.async_register(
        DOMAIN,
        SERVICE_SEND_CEC,
        _handle_cec,
        schema=vol.Schema({vol.Required("target"): cv.string, vol.Required("action"): cv.string, vol.Optional("entry_id"): cv.string}),
    )
    hass.services.async_register(
        DOMAIN,
        SERVICE_SEND_IR,
        _handle_ir,
        schema=vol.Schema({vol.Required("target"): cv.string, vol.Optional("key"): cv.string, vol.Optional("code"): cv.string, vol.Optional("entry_id"): cv.string}),
    )
    hass.services.async_register(
        DOMAIN,
        SERVICE_SEND_RS232,
        _handle_rs232,
        schema=vol.Schema({vol.Required("target"): cv.string, vol.Required("data"): cv.string, vol.Optional("code_type", default="a"): vol.In(["a", "h"]), vol.Optional("entry_id"): cv.string}),
    )
    hass.services.async_register(
        DOMAIN,
        SERVICE_SEND_OSD,
        _handle_osd,
        schema=vol.Schema({vol.Required("target"): cv.string, vol.Optional("text", default="OFF"): cv.string, vol.Optional("entry_id"): cv.string}),
    )
    hass.services.async_register(
        DOMAIN,
        SERVICE_SWITCH_DISCRETE,
        _handle_switch_discrete,
        schema=vol.Schema({vol.Required("rx"): cv.string, vol.Required("channel"): cv.string, vol.Optional("layer", default="video"): vol.In(list(SERVICE_LAYER_MAP.keys())), vol.Optional("entry_id"): cv.string}),
    )
    hass.services.async_register(
        DOMAIN,
        SERVICE_DANTE_SUBSCRIBE,
        _handle_dante_subscribe,
        schema=vol.Schema({
            vol.Required("rx_device"): cv.string,
            vol.Optional("specs"): cv.string,
            vol.Optional("rx_channel", default="1"): cv.string,
            vol.Optional("tx_device", default=""): cv.string,
            vol.Optional("tx_channel", default=""): cv.string,
            vol.Optional("entry_id"): cv.string,
        }),
    )
    hass.services.async_register(
        DOMAIN,
        SERVICE_SET_DANTE_NAME,
        _handle_set_dante_name,
        schema=vol.Schema({
            vol.Required("device"): cv.string,
            vol.Optional("new_name", default=""): cv.string,
            vol.Optional("ch_type"): vol.In(["tx", "rx"]),
            vol.Optional("channel", default=1): vol.Coerce(int),
            vol.Optional("entry_id"): cv.string,
        }),
    )
    hass.services.async_register(
        DOMAIN,
        SERVICE_YAMAHA_FADER,
        _handle_yamaha_fader,
        schema=vol.Schema({vol.Optional("family", default="dm"): vol.In(["dm", "tf"]), vol.Required("channel"): vol.Coerce(int), vol.Required("level"): vol.Coerce(float), vol.Optional("entry_id"): cv.string}),
    )
    hass.services.async_register(
        DOMAIN,
        SERVICE_YAMAHA_MUTE,
        _handle_yamaha_mute,
        schema=vol.Schema({vol.Optional("family", default="dm"): vol.In(["dm", "tf"]), vol.Required("channel"): vol.Coerce(int), vol.Required("mute"): cv.boolean, vol.Optional("entry_id"): cv.string}),
    )
    hass.services.async_register(
        DOMAIN,
        SERVICE_BOSE_GAIN,
        _handle_bose_gain,
        schema=vol.Schema({vol.Required("module"): cv.string, vol.Required("index"): vol.Coerce(int), vol.Required("value"): vol.Coerce(float), vol.Optional("entry_id"): cv.string}),
    )
    hass.services.async_register(
        DOMAIN,
        SERVICE_BOSE_MUTE,
        _handle_bose_mute,
        schema=vol.Schema({vol.Required("module"): cv.string, vol.Required("index"): vol.Coerce(int), vol.Required("mute"): cv.boolean, vol.Optional("entry_id"): cv.string}),
    )
    hass.services.async_register(
        DOMAIN,
        SERVICE_BOSE_PRESET,
        _handle_bose_preset,
        schema=vol.Schema({vol.Required("preset"): cv.string, vol.Optional("entry_id"): cv.string}),
    )
    hass.services.async_register(
        DOMAIN,
        SERVICE_PLAY_FOLLOW_AUDIO,
        _handle_play_follow_audio,
        schema=vol.Schema(
            {
                vol.Required("rx"): cv.string,
                vol.Required("target_media_player"): cv.entity_id,
                vol.Optional("follow", default="audio"): vol.In(["audio", "video"]),
                vol.Optional("entry_id"): cv.string,
            }
        ),
    )

    async def _handle_signage_alert(call: ServiceCall) -> None:
        coord = _get_coordinator(hass, call.data.get("entry_id"))
        await coord.client.async_signage_alert(
            call.data.get("targets", "all"),
            preset=call.data.get("preset", "welcome"),
            text=call.data.get("text", ""),
            ttl_sec=int(call.data.get("ttl_sec", 0)),
            hash_val=call.data.get("hash"),
            src_ip=call.data.get("src_ip"),
            src_port=call.data.get("src_port"),
        )
        coord._schedule_reconcile(delay=0.35, fresh=False)

    async def _handle_signage_clear(call: ServiceCall) -> None:
        coord = _get_coordinator(hass, call.data.get("entry_id"))
        await coord.client.async_signage_clear(call.data.get("targets", "all"))
        coord._schedule_reconcile(delay=0.35, fresh=False)

    async def _handle_signage_alpha(call: ServiceCall) -> None:
        coord = _get_coordinator(hass, call.data.get("entry_id"))
        await coord.client.async_signage_alpha(
            call.data.get("targets", "all"),
            int(call.data["alpha"]),
        )

    hass.services.async_register(
        DOMAIN,
        SERVICE_SIGNAGE_ALERT,
        _handle_signage_alert,
        schema=vol.Schema(
            {
                vol.Optional("targets", default="all"): cv.string,
                vol.Optional("preset", default="welcome"): cv.string,
                vol.Optional("text", default=""): cv.string,
                vol.Optional("ttl_sec", default=0): vol.All(vol.Coerce(int), vol.Range(min=0, max=86400)),
                vol.Optional("hash"): cv.string,
                vol.Optional("src_ip"): cv.string,
                vol.Optional("src_port"): vol.All(vol.Coerce(int), vol.Range(min=1, max=65535)),
                vol.Optional("entry_id"): cv.string,
            }
        ),
    )
    hass.services.async_register(
        DOMAIN,
        SERVICE_SIGNAGE_CLEAR,
        _handle_signage_clear,
        schema=vol.Schema({vol.Optional("targets", default="all"): cv.string, vol.Optional("entry_id"): cv.string}),
    )
    hass.services.async_register(
        DOMAIN,
        SERVICE_SIGNAGE_ALPHA,
        _handle_signage_alpha,
        schema=vol.Schema(
            {
                vol.Optional("targets", default="all"): cv.string,
                vol.Required("alpha"): vol.All(vol.Coerce(int), vol.Range(min=0, max=31)),
                vol.Optional("entry_id"): cv.string,
            }
        ),
    )


CARD_URL_PATH = "/aavara_avoip/aavara-av-matrix-card.js"
CARD_MODULE_URL = f"{CARD_URL_PATH}?v=1.4.7"
FRONTEND_REGISTERED_KEY = f"{DOMAIN}_frontend_registered"


async def _async_register_frontend_card(hass: HomeAssistant) -> None:
    """Serve and register the bundled Lovelace AV Matrix card once per HA instance."""
    if hass.data.get(FRONTEND_REGISTERED_KEY):
        return

    card_file = Path(__file__).parent / "www" / "aavara-av-matrix-card.js"
    if not card_file.is_file():
        return

    try:
        http_comp = getattr(hass, "http", None)
        if http_comp is not None:
            try:
                from homeassistant.components.http import StaticPathConfig

                await http_comp.async_register_static_paths(
                    [StaticPathConfig(CARD_URL_PATH, str(card_file), cache_headers=False)]
                )
            except ImportError:
                register_legacy = getattr(http_comp, "register_static_path", None)
                if callable(register_legacy):
                    register_legacy(CARD_URL_PATH, str(card_file), cache_headers=False)

        try:
            from homeassistant.components.frontend import add_extra_js_url

            add_extra_js_url(hass, CARD_MODULE_URL)
        except ImportError:
            pass

        hass.data[FRONTEND_REGISTERED_KEY] = True
    except Exception as err:  # pragma: no cover - defensive for headless/test setups
        _LOGGER.debug("Skipping bundled Lovelace card registration: %s", err)


def _async_ensure_audio_proxy(hass: HomeAssistant) -> AavaraAudioProxyManager:
    """Create shared Follow-RX audio proxy manager, HTTP views, and HA stop cleanup once."""
    mgr: AavaraAudioProxyManager | None = hass.data.get(AUDIO_PROXY_MANAGER_KEY)
    if mgr is None:
        mgr = AavaraAudioProxyManager(hass)
        hass.data[AUDIO_PROXY_MANAGER_KEY] = mgr
        hass.bus.async_listen_once(EVENT_HOMEASSISTANT_STOP, mgr.async_shutdown)

    if not hass.data.get(AUDIO_VIEWS_REGISTERED_KEY):
        http_comp = getattr(hass, "http", None)
        if http_comp is not None:
            try:
                http_comp.register_view(AavaraAudioTokenView())
                http_comp.register_view(AavaraRxAudioPcmView())
                http_comp.register_view(AavaraTxAudioPcmView())
                http_comp.register_view(AavaraRxAudioMp3View())
                http_comp.register_view(AavaraTxAudioMp3View())
                hass.data[AUDIO_VIEWS_REGISTERED_KEY] = True
            except Exception as err:  # pragma: no cover - defensive for headless/test setups
                _LOGGER.debug("Skipping audio proxy view registration: %s", err)
    return mgr


async def async_setup_entry(hass: HomeAssistant, entry: ConfigEntry) -> bool:
    """Set up Aavara PB9700 AV over IP from a config entry."""
    hass.data.setdefault(DOMAIN, {})
    if not entry.data.get(CONF_AUDIO_SIGN_SECRET):
        hass.config_entries.async_update_entry(
            entry,
            data={**entry.data, CONF_AUDIO_SIGN_SECRET: secrets.token_hex(32)},
        )

    # Auto-migrate legacy "follow_device" (or invalid/missing mode) to explicit single-mode option
    raw_mode = str(entry.options.get(CONF_MATRIX_SOURCE_MODE, "")).lower()
    if raw_mode not in (MATRIX_SOURCE_TRADITIONAL, MATRIX_SOURCE_DANTE):
        migrated_opts = {**entry.options, CONF_MATRIX_SOURCE_MODE: MATRIX_SOURCE_TRADITIONAL}
        hass.config_entries.async_update_entry(entry, options=migrated_opts)

    await _async_register_frontend_card(hass)
    audio_mgr = _async_ensure_audio_proxy(hass)

    session = async_get_clientsession(hass)
    client = AavaraApiClient(
        session=session,
        host=entry.data[CONF_HOST],
        http_port=int(entry.data.get(CONF_HTTP_PORT, DEFAULT_HTTP_PORT)),
        use_https=bool(entry.data.get(CONF_USE_HTTPS, False)),
        mjpeg_port=int(entry.options.get(CONF_MJPEG_PORT, DEFAULT_MJPEG_PORT)),
    )
    tcp_port = int(entry.data.get(CONF_TCP_PORT, DEFAULT_TCP_PORT))

    coordinator = AavaraDataUpdateCoordinator(hass, entry, client, tcp_port)
    await coordinator.async_config_entry_first_refresh()
    coordinator.master_device_id = async_ensure_master_device(hass, coordinator)
    async_reconcile_registries(hass, coordinator)

    hass.data[DOMAIN][entry.entry_id] = coordinator
    audio_mgr.register_coordinator(entry.entry_id, coordinator)
    prev_options = dict(entry.options)

    def _topology_sig() -> tuple[Any, ...]:
        return (
            coordinator.data.system.effective_matrix_mode,
            tuple(sorted((k, v.name) for k, v in coordinator.data.senders.items())),
            tuple(sorted((k, v.name) for k, v in coordinator.data.receivers.items())),
        )

    last_sig = _topology_sig()

    def _on_topology_changed() -> None:
        nonlocal last_sig
        cur_sig = _topology_sig()
        if cur_sig != last_sig:
            last_sig = cur_sig
            async_reconcile_registries(hass, coordinator)

    entry.async_on_unload(coordinator.async_add_listener(_on_topology_changed))

    async def _on_options_updated(hass_ref: HomeAssistant, updated_entry: ConfigEntry) -> None:
        nonlocal prev_options
        new_opts = dict(updated_entry.options)
        old_mode = prev_options.get(CONF_MATRIX_SOURCE_MODE)
        new_mode = new_opts.get(CONF_MATRIX_SOURCE_MODE)
        non_poll_old = {k: v for k, v in prev_options.items() if k != CONF_POLL_INTERVAL}
        non_poll_new = {k: v for k, v in new_opts.items() if k != CONF_POLL_INTERVAL}
        prev_options = new_opts
        if non_poll_old == non_poll_new and CONF_POLL_INTERVAL in new_opts:
            coordinator.set_poll_interval(int(new_opts[CONF_POLL_INTERVAL]))
            return
        if old_mode != new_mode:
            # Strict mode switch: wipe all caches & purge previous TX/RX registries before reload
            coordinator.clear_cached_data()
            async_purge_node_registries(hass_ref, updated_entry)
        await hass_ref.config_entries.async_reload(updated_entry.entry_id)

    coordinator.start_push_listener()

    await hass.config_entries.async_forward_entry_setups(entry, PLATFORMS)
    _async_register_services(hass)

    entry.async_on_unload(entry.add_update_listener(_on_options_updated))
    return True


async def async_unload_entry(hass: HomeAssistant, entry: ConfigEntry) -> bool:
    """Unload a config entry and stop TCP push listener cleanly."""
    unload_ok = await hass.config_entries.async_unload_platforms(entry, PLATFORMS)
    mgr: AavaraAudioProxyManager | None = hass.data.get(AUDIO_PROXY_MANAGER_KEY)
    if mgr is not None:
        await mgr.async_unregister_entry(entry.entry_id)

    coordinator: AavaraDataUpdateCoordinator | None = hass.data.get(DOMAIN, {}).pop(
        entry.entry_id, None
    )
    if coordinator is not None:
        await coordinator.async_shutdown()

    if not hass.data.get(DOMAIN):
        if mgr is not None:
            hass.data.pop(AUDIO_PROXY_MANAGER_KEY, None)
            await mgr.async_shutdown()
        for svc in ALL_SERVICES:
            if hass.services.has_service(DOMAIN, svc):
                hass.services.async_remove(DOMAIN, svc)

    return unload_ok
