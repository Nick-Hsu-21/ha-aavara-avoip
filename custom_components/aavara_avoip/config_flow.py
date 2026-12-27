"""Config flow, reconfigure flow, and options flow for Aavara PB9700 AV over IP."""

from __future__ import annotations

import logging
import secrets
from typing import Any
from urllib.parse import urlparse

import voluptuous as vol

from homeassistant import config_entries
from homeassistant.const import CONF_HOST
from homeassistant.core import callback
from homeassistant.data_entry_flow import FlowResult
from homeassistant.helpers.aiohttp_client import async_get_clientsession

try:
    from homeassistant.helpers.service_info.ssdp import SsdpServiceInfo
except ImportError:  # HA < 2025.2 fallback
    from homeassistant.components.ssdp import SsdpServiceInfo  # type: ignore[no-redef]

from .client import AavaraApiClient, AavaraClientError
from .const import (
    CONF_AUDIO_PORT,
    CONF_AUDIO_SIGN_SECRET,
    CONF_ENABLE_AUDIO_SERVICES,
    CONF_ENABLE_CAMERAS,
    CONF_HTTP_PORT,
    CONF_MATRIX_SOURCE_MODE,
    CONF_MJPEG_PORT,
    CONF_POLL_INTERVAL,
    CONF_ROTATE_AUDIO_SECRET,
    CONF_TCP_PORT,
    CONF_USE_HTTPS,
    DATA_SOURCE_MODE_OPTIONS,
    DEFAULT_AUDIO_PORT,
    DEFAULT_HTTP_PORT,
    DEFAULT_MJPEG_PORT,
    DEFAULT_POLL_INTERVAL,
    DEFAULT_TCP_PORT,
    DOMAIN,
    MATRIX_SOURCE_DANTE,
    MATRIX_SOURCE_TRADITIONAL,
    MAX_POLL_INTERVAL,
    MIN_POLL_INTERVAL,
    normalize_mac,
)

_LOGGER = logging.getLogger(__name__)


def _normalize_matrix_mode(value: Any) -> str:
    """Map legacy or unknown mode values (such as follow_device) to a valid explicit mode."""
    return MATRIX_SOURCE_DANTE if str(value or "").lower() == MATRIX_SOURCE_DANTE else MATRIX_SOURCE_TRADITIONAL


def _user_schema(defaults: dict[str, Any] | None = None) -> vol.Schema:
    d = defaults or {}
    return vol.Schema(
        {
            vol.Required(CONF_HOST, default=d.get(CONF_HOST, "")): str,
            vol.Required(CONF_HTTP_PORT, default=d.get(CONF_HTTP_PORT, DEFAULT_HTTP_PORT)): vol.All(
                vol.Coerce(int), vol.Range(min=1, max=65535)
            ),
            vol.Required(CONF_TCP_PORT, default=d.get(CONF_TCP_PORT, DEFAULT_TCP_PORT)): vol.All(
                vol.Coerce(int), vol.Range(min=1, max=65535)
            ),
            vol.Required(CONF_USE_HTTPS, default=d.get(CONF_USE_HTTPS, False)): bool,
            vol.Optional(
                CONF_MATRIX_SOURCE_MODE,
                default=_normalize_matrix_mode(d.get(CONF_MATRIX_SOURCE_MODE, MATRIX_SOURCE_TRADITIONAL)),
            ): vol.In(DATA_SOURCE_MODE_OPTIONS),
        }
    )


class AavaraConfigFlow(config_entries.ConfigFlow, domain=DOMAIN):
    """Handle a config flow for Aavara PB9700 AV over IP."""

    VERSION = 1

    async def _validate_connection(self, user_input: dict[str, Any]) -> tuple[dict[str, Any], dict[str, str]]:
        errors: dict[str, str] = {}
        sys_info: dict[str, Any] = {}
        session = async_get_clientsession(self.hass)
        client = AavaraApiClient(
            session=session,
            host=user_input[CONF_HOST].strip(),
            http_port=int(user_input.get(CONF_HTTP_PORT, DEFAULT_HTTP_PORT)),
            use_https=bool(user_input.get(CONF_USE_HTTPS, False)),
        )
        try:
            sys_info = await client.async_get_system()
            if not isinstance(sys_info, dict) or ("ip" not in sys_info and "platform" not in sys_info):
                errors["base"] = "invalid_response"
        except AavaraClientError as err:
            _LOGGER.warning("Cannot connect to Aavara PB9700 %s: %s", user_input[CONF_HOST], err)
            errors["base"] = "cannot_connect"
        except Exception:
            _LOGGER.exception("Unexpected error connecting to Aavara PB9700")
            errors["base"] = "unknown"
        return sys_info, errors

    async def async_step_user(self, user_input: dict[str, Any] | None = None) -> FlowResult:
        """Handle the initial setup step."""
        errors: dict[str, str] = {}
        if user_input is not None:
            host = user_input[CONF_HOST].strip()
            cleaned = {**user_input, CONF_HOST: host}
            sys_info, errors = await self._validate_connection(cleaned)
            if not errors:
                mac = normalize_mac(sys_info.get("mac"))
                unique_id = mac or host
                await self.async_set_unique_id(unique_id)
                self._abort_if_unique_id_configured()

                matrix_mode = _normalize_matrix_mode(
                    cleaned.pop(CONF_MATRIX_SOURCE_MODE, MATRIX_SOURCE_TRADITIONAL)
                )
                cleaned[CONF_AUDIO_SIGN_SECRET] = secrets.token_hex(32)
                return self.async_create_entry(
                    title=f"Aavara PB9700 ({host})",
                    data=cleaned,
                    options={
                        CONF_MATRIX_SOURCE_MODE: matrix_mode,
                        CONF_POLL_INTERVAL: DEFAULT_POLL_INTERVAL,
                        CONF_MJPEG_PORT: DEFAULT_MJPEG_PORT,
                        CONF_AUDIO_PORT: DEFAULT_AUDIO_PORT,
                        CONF_ENABLE_CAMERAS: True,
                        CONF_ENABLE_AUDIO_SERVICES: True,
                    },
                )

        return self.async_show_form(
            step_id="user",
            data_schema=_user_schema(user_input),
            errors=errors,
        )

    async def async_step_ssdp(self, discovery_info: SsdpServiceInfo) -> FlowResult:
        """Handle SSDP discovery of an Aavara PB9700 node (Master, TX, or RX)."""
        upnp = discovery_info.upnp or {}
        headers = discovery_info.ssdp_headers or {}

        parsed_url = urlparse(discovery_info.ssdp_location or "")
        discovered_host = parsed_url.hostname or ""

        master_ip = (
            upnp.get("aavara:masterIp")
            or upnp.get("masterIp")
            or headers.get("X-Aavara-Master-IP")
            or ""
        ).strip()

        target_host = master_ip if (master_ip and master_ip.upper() != "NA") else discovered_host
        if not target_host:
            return self.async_abort(reason="cannot_connect")

        tcp_port_raw = (
            upnp.get("aavara:tcpControlPort")
            or headers.get("X-Aavara-TCP-Port")
            or DEFAULT_TCP_PORT
        )
        try:
            tcp_port = int(tcp_port_raw)
        except (TypeError, ValueError):
            tcp_port = DEFAULT_TCP_PORT

        probe_cfg = {
            CONF_HOST: target_host,
            CONF_HTTP_PORT: parsed_url.port or DEFAULT_HTTP_PORT,
            CONF_TCP_PORT: tcp_port,
            CONF_USE_HTTPS: parsed_url.scheme == "https",
        }
        sys_info, errors = await self._validate_connection(probe_cfg)
        if errors:
            return self.async_abort(reason="cannot_connect")

        mac = normalize_mac(sys_info.get("mac"))
        unique_id = mac or target_host
        await self.async_set_unique_id(unique_id)
        self._abort_if_unique_id_configured(updates={CONF_HOST: target_host})

        friendly_name = upnp.get("friendlyName") or f"Aavara PB9700 Master ({target_host})"
        self._discovered_cfg = probe_cfg
        self._discovered_title = f"Aavara PB9700 ({target_host})"
        self.context["title_placeholders"] = {
            "name": friendly_name,
            "host": target_host,
        }
        return await self.async_step_discovery_confirm()

    async def async_step_discovery_confirm(
        self, user_input: dict[str, Any] | None = None
    ) -> FlowResult:
        """Confirm adding the SSDP-discovered Aavara PB9700 Master."""
        cfg = getattr(self, "_discovered_cfg", None)
        if not cfg:
            return self.async_abort(reason="cannot_connect")

        if user_input is not None:
            entry_data = {**cfg, CONF_AUDIO_SIGN_SECRET: secrets.token_hex(32)}
            return self.async_create_entry(
                title=getattr(self, "_discovered_title", f"Aavara PB9700 ({cfg[CONF_HOST]})"),
                data=entry_data,
                options={
                    CONF_MATRIX_SOURCE_MODE: MATRIX_SOURCE_TRADITIONAL,
                    CONF_POLL_INTERVAL: DEFAULT_POLL_INTERVAL,
                    CONF_MJPEG_PORT: DEFAULT_MJPEG_PORT,
                    CONF_AUDIO_PORT: DEFAULT_AUDIO_PORT,
                    CONF_ENABLE_CAMERAS: True,
                    CONF_ENABLE_AUDIO_SERVICES: True,
                },
            )

        self._set_confirm_only()
        return self.async_show_form(
            step_id="discovery_confirm",
            description_placeholders={
                "name": self.context.get("title_placeholders", {}).get("name", "Aavara PB9700"),
                "host": cfg[CONF_HOST],
            },
        )

    async def async_step_reconfigure(self, user_input: dict[str, Any] | None = None) -> FlowResult:
        """Allow modifying host, HTTP/TCP ports, or HTTPS without deleting entities."""
        entry = self._get_reconfigure_entry()
        errors: dict[str, str] = {}
        defaults = {
            **entry.data,
            CONF_MATRIX_SOURCE_MODE: _normalize_matrix_mode(
                entry.options.get(CONF_MATRIX_SOURCE_MODE, MATRIX_SOURCE_TRADITIONAL)
            ),
        }

        if user_input is not None:
            host = user_input[CONF_HOST].strip()
            cleaned = {**user_input, CONF_HOST: host}
            _, errors = await self._validate_connection(cleaned)
            if not errors:
                matrix_mode = _normalize_matrix_mode(
                    cleaned.pop(
                        CONF_MATRIX_SOURCE_MODE,
                        entry.options.get(CONF_MATRIX_SOURCE_MODE, MATRIX_SOURCE_TRADITIONAL),
                    )
                )
                new_options = {**entry.options, CONF_MATRIX_SOURCE_MODE: matrix_mode}
                return self.async_update_reload_and_abort(
                    entry,
                    data_updates=cleaned,
                    options=new_options,
                )

        return self.async_show_form(
            step_id="reconfigure",
            data_schema=_user_schema(user_input or defaults),
            errors=errors,
        )

    @staticmethod
    @callback
    def async_get_options_flow(
        config_entry: config_entries.ConfigEntry,
    ) -> AavaraOptionsFlowHandler:
        """Return the options flow handler."""
        return AavaraOptionsFlowHandler(config_entry)


class AavaraOptionsFlowHandler(config_entries.OptionsFlow):
    """Handle options for Dual-Matrix source, polling interval, and MJPEG cameras."""

    def __init__(self, config_entry: config_entries.ConfigEntry | None = None) -> None:
        self._entry = config_entry

    @property
    def _active_entry(self) -> config_entries.ConfigEntry:
        return self._entry if self._entry is not None else self.config_entry

    async def async_step_init(self, user_input: dict[str, Any] | None = None) -> FlowResult:
        """Manage the options."""
        entry = self._active_entry
        if user_input is not None:
            new_opts = dict(user_input)
            if new_opts.pop(CONF_ROTATE_AUDIO_SECRET, False):
                self.hass.config_entries.async_update_entry(
                    entry,
                    data={**entry.data, CONF_AUDIO_SIGN_SECRET: secrets.token_hex(32)},
                )
            new_opts[CONF_MATRIX_SOURCE_MODE] = _normalize_matrix_mode(
                new_opts.get(CONF_MATRIX_SOURCE_MODE, MATRIX_SOURCE_TRADITIONAL)
            )
            return self.async_create_entry(title="", data=new_opts)

        opts = entry.options
        schema = vol.Schema(
            {
                vol.Required(
                    CONF_MATRIX_SOURCE_MODE,
                    default=_normalize_matrix_mode(
                        opts.get(CONF_MATRIX_SOURCE_MODE, MATRIX_SOURCE_TRADITIONAL)
                    ),
                ): vol.In(DATA_SOURCE_MODE_OPTIONS),
                vol.Required(
                    CONF_POLL_INTERVAL,
                    default=opts.get(CONF_POLL_INTERVAL, DEFAULT_POLL_INTERVAL),
                ): vol.All(vol.Coerce(int), vol.Range(min=MIN_POLL_INTERVAL, max=MAX_POLL_INTERVAL)),
                vol.Required(
                    CONF_MJPEG_PORT,
                    default=opts.get(CONF_MJPEG_PORT, DEFAULT_MJPEG_PORT),
                ): vol.All(vol.Coerce(int), vol.Range(min=1, max=65535)),
                vol.Required(
                    CONF_AUDIO_PORT,
                    default=opts.get(CONF_AUDIO_PORT, DEFAULT_AUDIO_PORT),
                ): vol.All(vol.Coerce(int), vol.Range(min=1, max=65535)),
                vol.Required(
                    CONF_ENABLE_CAMERAS,
                    default=opts.get(CONF_ENABLE_CAMERAS, True),
                ): bool,
                vol.Required(
                    CONF_ENABLE_AUDIO_SERVICES,
                    default=opts.get(CONF_ENABLE_AUDIO_SERVICES, True),
                ): bool,
                vol.Optional(
                    CONF_ROTATE_AUDIO_SECRET,
                    default=False,
                ): bool,
            }
        )
        return self.async_show_form(step_id="init", data_schema=schema)
