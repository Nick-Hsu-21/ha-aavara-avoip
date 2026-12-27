"""DataUpdateCoordinator with Dual-Matrix engine & TCP 5800 push sync."""

from __future__ import annotations

import asyncio
from datetime import timedelta
import logging
import re
import time
from typing import Any

from homeassistant.config_entries import ConfigEntry
from homeassistant.core import HomeAssistant
from homeassistant.exceptions import HomeAssistantError
from homeassistant.helpers.update_coordinator import DataUpdateCoordinator, UpdateFailed

from .client import AavaraApiClient, AavaraClientError, AavaraTcpPushClient
from .const import (
    CONF_MATRIX_SOURCE_MODE,
    CONF_POLL_INTERVAL,
    DEFAULT_POLL_INTERVAL,
    DOMAIN,
    EVENT_AAVARA_PUSH,
    MATRIX_SOURCE_DANTE,
    MATRIX_SOURCE_TRADITIONAL,
    OPTIMISTIC_LOCK_SECONDS,
    SERVICE_LAYER_MAP,
    format_channel_id,
    normalize_mac,
)
from .models import (
    CoordinatorData,
    DanteChannel,
    DanteDevice,
    ReceiverNode,
    SceneInfo,
    SenderNode,
    SystemInfo,
)

_LOGGER = logging.getLogger(__name__)

_TOKEN_RE = re.compile(r"\b([A-Z0-9_]+)=(.*?)(?=\s+[A-Z0-9_]+=|$)")
_SCENE_CACHE_TTL = 60.0
_CSV_CACHE_TTL = 60.0
_AUDIO_STATUS_CACHE_TTL = 30.0


def _is_online_status(status: str | None) -> bool:
    if not status:
        return True
    lower = status.lower()
    if any(bad in lower for bad in ("offline", "disconnect", "down", "idle_off")):
        return False
    return True


def _normalize_dante_mac_pair(dante_id: str | None) -> tuple[str | None, str | None]:
    """Extract normalized 12-hex MAC and lowercase EUI-64 hex from a Dante ID."""
    if not dante_id:
        return None, None
    cleaned = "".join(ch for ch in dante_id if ch.isalnum()).lower()
    if len(cleaned) == 12:
        return cleaned, cleaned
    if len(cleaned) == 16 and cleaned[6:10] == "fffe":
        return f"{cleaned[:6]}{cleaned[10:]}", cleaned
    if len(cleaned) == 16:
        return f"{cleaned[:6]}{cleaned[10:]}", cleaned
    return None, cleaned


def _strip_audio_prefix(option: str) -> str:
    if option.startswith("[Audio] "):
        return option[8:]
    return option


class AavaraDataUpdateCoordinator(DataUpdateCoordinator[CoordinatorData]):
    """Coordinates REST/CGI polling, TCP 5800 push events, and Dual-Matrix resolution."""

    def __init__(
        self,
        hass: HomeAssistant,
        entry: ConfigEntry,
        client: AavaraApiClient,
        tcp_port: int,
    ) -> None:
        self.entry = entry
        self.client = client
        self.master_device_id: str | None = None
        poll_sec = int(entry.options.get(CONF_POLL_INTERVAL, DEFAULT_POLL_INTERVAL))

        super().__init__(
            hass,
            _LOGGER,
            name=f"{DOMAIN}_{client.host}",
            update_interval=timedelta(seconds=poll_sec),
        )

        self.data = CoordinatorData()
        self._tcp_client = AavaraTcpPushClient(
            host=client.host,
            port=tcp_port,
            on_event=self._handle_tcp_event,
            on_connection_change=self._handle_tcp_connection_change,
        )

        # Optimistic locks: {(rx_or_scope, field): (expires_monotonic, value)}
        self._optimistic_locks: dict[tuple[str, str], tuple[float, Any]] = {}

        # Internal caches / debouncers
        self._force_fresh = False
        self._reconcile_handle: asyncio.TimerHandle | None = None
        self._scenes_cache: dict[str, SceneInfo] = {}
        self._scenes_cache_ts: float | None = None
        self._csv_tx_cache: list[dict[str, Any]] = []
        self._csv_rx_cache: list[dict[str, Any]] = []
        self._csv_cache_ts: float | None = None
        self._audio_status_cache: dict[str, dict[str, Any]] = {}
        self._audio_status_cache_ts: float | None = None
        # Stable key memory prevents minting duplicate IP/channel keys during transient offline polls
        self._known_tx_keys_by_ip: dict[str, str] = {}
        self._known_tx_keys_by_ch: dict[str, str] = {}
        self._known_rx_keys_by_ip: dict[str, str] = {}

    def clear_cached_data(self) -> None:
        """Clear all cached topology, CSV, scene, audio, lock, and key maps for a clean mode switch."""
        self._csv_tx_cache = []
        self._csv_rx_cache = []
        self._csv_cache_ts = None
        self._scenes_cache = {}
        self._scenes_cache_ts = None
        self._audio_status_cache = {}
        self._audio_status_cache_ts = None
        self._optimistic_locks = {}
        self._known_tx_keys_by_ip = {}
        self._known_tx_keys_by_ch = {}
        self._known_rx_keys_by_ip = {}
        self.data = CoordinatorData()
        self._force_fresh = True

    def start_push_listener(self) -> None:
        """Start persistent TCP 5800 push client."""
        self._tcp_client.start(self.hass.loop)

    async def async_shutdown(self) -> None:
        """Cleanly cancel timers and close TCP push connection."""
        if self._reconcile_handle:
            self._reconcile_handle.cancel()
            self._reconcile_handle = None
        await self._tcp_client.stop()

    def set_poll_interval(self, seconds: int) -> None:
        """Dynamically adjust polling reconciliation interval."""
        self.update_interval = timedelta(seconds=seconds)

    def _handle_tcp_connection_change(self, connected: bool) -> None:
        self.data.tcp_connected = connected
        self.async_set_updated_data(self.data)
        if connected:
            # Reconcile state once right after TCP reconnect
            self._schedule_reconcile(delay=0.5, fresh=True)

    def _schedule_reconcile(
        self,
        *,
        delay: float = 0.8,
        fresh: bool = True,
        refresh_scenes: bool = False,
        refresh_csv: bool = False,
    ) -> None:
        if refresh_scenes:
            self._scenes_cache_ts = None
        if refresh_csv:
            self._csv_cache_ts = None
        if fresh:
            self._force_fresh = True

        if self._reconcile_handle:
            self._reconcile_handle.cancel()
        self._reconcile_handle = self.hass.loop.call_later(
            delay,
            lambda: self.hass.async_create_task(self.async_request_refresh()),
        )

    def _set_optimistic(self, scope: str, field: str, value: Any) -> None:
        self._optimistic_locks[(scope, field)] = (time.monotonic() + OPTIMISTIC_LOCK_SECONDS, value)

    def _get_optimistic(self, scope: str, field: str) -> Any | None:
        item = self._optimistic_locks.get((scope, field))
        if not item:
            return None
        expires, val = item
        if time.monotonic() > expires:
            self._optimistic_locks.pop((scope, field), None)
            return None
        return val

    def _clear_optimistic_scope(self, scope: str, field: str | None = None) -> None:
        if field is not None:
            self._optimistic_locks.pop((scope, field), None)
            return
        keys = [k for k in self._optimistic_locks if k[0] == scope]
        for k in keys:
            self._optimistic_locks.pop(k, None)

    async def _handle_tcp_event(self, line: str) -> None:
        """Process real-time `EVT ...` push messages from TCP 5800."""
        _LOGGER.debug("Received TCP 5800 event: %s", line)
        self.data.last_event = line
        upper = line.upper()
        kv = dict(_TOKEN_RE.findall(line))
        parts = line.split()

        if upper.startswith("EVT ROUTE"):
            # Examples:
            #   EVT ROUTE 192.168.0.228 CH=0003 TYPE=z
            #   EVT ROUTE RX1 V=0003 A=0003 ...
            #   EVT ROUTE SYNC RX1 V=0003 ...
            rx_ref = kv.get("RX") or ""
            if not rx_ref and len(parts) >= 3:
                candidate = parts[2]
                if candidate.upper() == "SYNC" and len(parts) >= 4:
                    rx_ref = parts[3]
                elif "=" not in candidate:
                    rx_ref = candidate

            rx = self.data.resolve_receiver_by_any(rx_ref)
            if rx:
                self._clear_optimistic_scope(rx.key)
                if "CH" in kv:
                    ch = format_channel_id(kv["CH"])
                    stype = kv.get("TYPE", "z").lower()
                    rx.set_layer_channel(stype, ch)
                else:
                    layer_map = {"V": "video", "A": "audio", "U": "usb", "S": "serial", "R": "ir", "C": "cec"}
                    for tok, layer in layer_map.items():
                        if tok in kv:
                            rx.set_layer_channel(layer, kv[tok])
                    if len(parts) >= 4 and "=" not in parts[3] and parts[3].isdigit():
                        rx.set_layer_channel("all", parts[3])
                self._recompute_source_options(self.data)
                self.async_set_updated_data(self.data)
            self._schedule_reconcile(delay=0.8, fresh=True)

        elif upper.startswith("EVT DANTE"):
            # Examples:
            #   EVT DANTE ROUTE RX_DEV=Aavara-RX-1 RX_CH=1 TX_DEV=Aavara-TX-2 TX_CH=01
            #   EVT DANTE_ROUTE RX=Aavara-RX-1 TX=Aavara-TX-2 TYPE=ALL
            rx_ref = kv.get("RX") or kv.get("RX_DEV") or ""
            tx_ref = kv.get("TX") or kv.get("TX_DEV") or ""
            ev_type = (kv.get("TYPE") or "").upper()
            rx = self.data.resolve_receiver_by_any(rx_ref)
            if rx and tx_ref:
                if ev_type == "AUDIO":
                    self._clear_optimistic_scope(rx.key, "dante_audio")
                    rx.dante_subscribed_tx_audio = tx_ref
                elif ev_type == "ALL":
                    self._clear_optimistic_scope(rx.key, "dante_video")
                    self._clear_optimistic_scope(rx.key, "dante_audio")
                    rx.dante_subscribed_tx = tx_ref
                    rx.dante_subscribed_tx_audio = tx_ref
                else:
                    rx_ch_str = kv.get("RX_CH", "")
                    if rx_ch_str in ("3", "Video", "video"):
                        self._clear_optimistic_scope(rx.key, "dante_video")
                        rx.dante_subscribed_tx = tx_ref
                    else:
                        self._clear_optimistic_scope(rx.key, "dante_audio")
                        rx.dante_subscribed_tx_audio = tx_ref
                self.async_set_updated_data(self.data)
            self._schedule_reconcile(delay=1.0, fresh=True)

        elif upper.startswith("EVT TOPOLOGY"):
            # Examples:
            #   EVT TOPOLOGY INDEP=true
            #   EVT TOPOLOGY TX_CH 192.168.0.221 CH=0005
            # NOTE: VOICE_MATRIX=... is intentionally ignored; HA strictly honors its configured mode.
            if "INDEP" in kv:
                self._clear_optimistic_scope("master", "dante_indep_audio")
                self.data.system.dante_indep_audio_enable = kv["INDEP"].lower() in ("true", "1", "y")
            if self.data.system.effective_matrix_mode == MATRIX_SOURCE_TRADITIONAL:
                for tx in self.data.senders.values():
                    if tx.csv_name:
                        tx.name = tx.csv_name
                    elif tx.raw_name:
                        tx.name = tx.raw_name
            self._recompute_source_options(self.data)
            self.async_set_updated_data(self.data)
            self._schedule_reconcile(
                delay=0.35,
                fresh=True,
                refresh_scenes=True,
                refresh_csv=(self.data.system.effective_matrix_mode == MATRIX_SOURCE_TRADITIONAL),
            )

        elif upper.startswith("EVT SCENE"):
            scene_id = parts[2] if len(parts) >= 3 else kv.get("ID")
            if scene_id:
                self.data.last_scene_id = scene_id
            self.async_set_updated_data(self.data)
            self._schedule_reconcile(delay=1.2, fresh=True, refresh_scenes=True)

        else:
            self.async_set_updated_data(self.data)

        self.hass.bus.async_fire(
            EVENT_AAVARA_PUSH,
            {
                "entry_id": self.entry.entry_id,
                "host": self.client.host,
                "raw": line,
                "params": kv,
            },
        )

    def _resolve_effective_mode(self) -> str:
        ha_setting = str(self.entry.options.get(CONF_MATRIX_SOURCE_MODE, MATRIX_SOURCE_TRADITIONAL)).lower()
        return MATRIX_SOURCE_DANTE if ha_setting == MATRIX_SOURCE_DANTE else MATRIX_SOURCE_TRADITIONAL

    async def _async_update_data(self) -> CoordinatorData:
        """Fetch latest state cleanly with strict single-mode isolation."""
        force_fresh = self._force_fresh
        self._force_fresh = False
        now = time.monotonic()

        try:
            sys_raw = await self.client.async_get_system()
            dev_raw = await self.client.async_get_devices(cached=not force_fresh)
        except AavaraClientError as err:
            raise UpdateFailed(f"Error communicating with Aavara PB9700 ({self.client.host}): {err}") from err

        effective_mode = self._resolve_effective_mode()

        indep_audio = sys_raw.get("dante_indep_audio_enable")
        if indep_audio is None and effective_mode == MATRIX_SOURCE_DANTE:
            vs = await self.client.async_get_static_json("voice_state.json")
            if isinstance(vs, dict):
                indep_audio = bool(vs.get("dante_indep_audio_enable", False))
        opt_indep = self._get_optimistic("master", "dante_indep_audio")
        effective_indep = bool(opt_indep) if opt_indep is not None else bool(indep_audio)

        sys_info = SystemInfo(
            platform=str(sys_raw.get("platform") or "PB9700 Networked AV"),
            role=str(sys_raw.get("role") or "host"),
            is_host=bool(sys_raw.get("is_host", True)),
            version=str(sys_raw.get("version") or ""),
            ip=str(sys_raw.get("ip") or self.client.host),
            mac=normalize_mac(sys_raw.get("mac")),
            uptime_seconds=int(sys_raw.get("uptime_seconds") or 0),
            free_mem_kb=int(sys_raw.get("free_mem_kb") or 0),
            dante_indep_audio_enable=effective_indep,
            effective_matrix_mode=effective_mode,
            ha_mode_setting=effective_mode,
        )

        # Scenes (TTL cached + invalidated by EVT SCENE / EVT TOPOLOGY / manual refresh)
        if (
            force_fresh
            or self._scenes_cache_ts is None
            or (now - self._scenes_cache_ts) > _SCENE_CACHE_TTL
        ):
            try:
                scenes_raw = await self.client.async_get_scenes()
                scenes_map: dict[str, SceneInfo] = {}
                for item in scenes_raw:
                    if not isinstance(item, dict):
                        continue
                    sid = str(item.get("id") or "")
                    if not sid:
                        continue
                    scenes_map[sid] = SceneInfo(
                        scene_id=sid,
                        name=str(item.get("name") or f"Scene {sid}"),
                        color=str(item.get("color") or ""),
                        steps_count=len(item.get("steps") or []),
                    )
                self._scenes_cache = scenes_map
                self._scenes_cache_ts = now
            except AavaraClientError as err:
                _LOGGER.debug("Scenes fetch skipped cleanly: %s", err)

        raw_senders = dev_raw.get("senders") or []
        raw_receivers = dev_raw.get("receivers") or []

        dante_devices: dict[str, DanteDevice] = {}
        aes67_routes: list[dict[str, str]] = []
        if effective_mode == MATRIX_SOURCE_TRADITIONAL:
            # Strict Traditional Matrix Setup / CSV Only: never poll Dante or AES67
            if force_fresh or self._csv_cache_ts is None or (now - self._csv_cache_ts) > _CSV_CACHE_TTL:
                tx_csv = await self.client.async_get_static_json("tx_setting.json")
                rx_csv = await self.client.async_get_static_json("rx_setting.json")
                if isinstance(tx_csv, list):
                    self._csv_tx_cache = tx_csv
                if isinstance(rx_csv, list):
                    self._csv_rx_cache = rx_csv
                self._csv_cache_ts = now
            senders = self._build_traditional_senders(raw_senders)
            receivers = self._build_traditional_receivers(raw_receivers)
        else:
            # Strict Dante AV Only: clear/skip CSV caches; include ONLY Dante AV devices
            self._csv_tx_cache = []
            self._csv_rx_cache = []
            self._csv_cache_ts = None
            dante_raw = await self.client.async_get_dante_devices(cached=not force_fresh)
            dante_devices = self._parse_dante_devices(dante_raw)
            senders = self._build_dante_senders(dante_devices, raw_senders)
            receivers = self._build_dante_receivers(dante_devices, raw_receivers)
            aes67_routes = await self.client.async_get_aes67_routes()

        # TX HTTP Audio Stream status cache (best-effort 30s TTL for HA attributes & card badges)
        if force_fresh or self._audio_status_cache_ts is None or (now - self._audio_status_cache_ts) > _AUDIO_STATUS_CACHE_TTL:
            audio_raw = await self.client.async_get_http_audio_status()
            devs = audio_raw.get("devices") if isinstance(audio_raw, dict) else None
            if isinstance(devs, list):
                by_ip: dict[str, dict[str, Any]] = {}
                for item in devs:
                    if isinstance(item, dict) and item.get("ip"):
                        by_ip[str(item["ip"])] = dict(item)
                self._audio_status_cache = by_ip
            self._audio_status_cache_ts = now

        # Preserve prior optimistic locks over polled snapshot until expiry/EVT clear
        self._apply_optimistic_locks(receivers)

        # Digital Signage + PiP coexistence status poll (best-effort)
        signage_active_cnt = 0
        signage_raw = await self.client.async_get_signage_status()
        rx_signage = signage_raw.get("rx") if isinstance(signage_raw, dict) else None
        if isinstance(rx_signage, dict):
            for rx in receivers.values():
                st = rx_signage.get(rx.ip) if rx.ip else None
                if isinstance(st, dict):
                    rx.signage_running = bool(st.get("running", False))
                    rx.signage_pip_active = bool(st.get("pip_active", False))
                    rx.signage_pip_coexist = bool(st.get("pip_coexist", False)) or (
                        rx.signage_running and rx.signage_pip_active
                    )
                    rx.signage_layout_hash = str(st.get("layout_hash") or "")
                    rx.signage_video_mode = str(
                        st.get("video_mode") or ("fullscreen_overlay" if rx.signage_running else "off")
                    )
                    if rx.signage_running:
                        signage_active_cnt += 1

        new_data = CoordinatorData(
            system=sys_info,
            senders=senders,
            receivers=receivers,
            dante_devices=dante_devices,
            scenes=dict(self._scenes_cache),
            aes67_routes=aes67_routes,
            tcp_connected=self._tcp_client.connected,
            last_scene_id=self.data.last_scene_id,
            last_event=self.data.last_event,
            signage_active_count=signage_active_cnt,
            extra={"tx_audio_status": dict(self._audio_status_cache)},
        )
        self._recompute_source_options(new_data)
        return new_data

    def _ensure_key_maps(self) -> tuple[dict[str, str], dict[str, str], dict[str, str]]:
        """Lazily initialize stable key maps (handles coordinators built via __new__ in tests)."""
        if not hasattr(self, "_known_tx_keys_by_ip"):
            self._known_tx_keys_by_ip = {}
        if not hasattr(self, "_known_tx_keys_by_ch"):
            self._known_tx_keys_by_ch = {}
        if not hasattr(self, "_known_rx_keys_by_ip"):
            self._known_rx_keys_by_ip = {}
        return self._known_tx_keys_by_ip, self._known_tx_keys_by_ch, self._known_rx_keys_by_ip

    def _build_traditional_senders(self, raw_senders: list[dict[str, Any]]) -> dict[str, SenderNode]:
        """Build TX senders strictly using Traditional Matrix Setup / CSV names with stable keys."""
        tx_by_ip_map, tx_by_ch_map, _ = self._ensure_key_maps()
        senders: dict[str, SenderNode] = {}
        by_channel: dict[str, str] = {}
        by_ip: dict[str, str] = {}

        # Index CSV TX metadata by IP and channel
        csv_by_ip: dict[str, dict[str, Any]] = {}
        csv_by_ch: dict[str, dict[str, Any]] = {}
        for csv_item in self._csv_tx_cache:
            if not isinstance(csv_item, dict):
                continue
            cip = str(csv_item.get("ip") or "").strip()
            ch_raw = csv_item.get("channel") or csv_item.get("ch") or csv_item.get("id")
            if cip:
                csv_by_ip[cip] = csv_item
            if ch_raw is not None:
                csv_by_ch[format_channel_id(ch_raw)] = csv_item

        for item in raw_senders:
            if not isinstance(item, dict):
                continue
            ip = str(item.get("ip") or "").strip()
            mac = normalize_mac(item.get("mac"))
            ch = format_channel_id(item.get("channel"))
            key = mac or (tx_by_ip_map.get(ip) if ip else None) or tx_by_ch_map.get(ch) or ip or f"ch_{ch}"
            status = str(item.get("status") or "s_srv_on")
            live_name = str(item.get("name") or f"TX {ch}").strip()

            csv_match = (csv_by_ip.get(ip) if ip else None) or csv_by_ch.get(ch)
            csv_name = (
                str(csv_match.get("name") or csv_match.get("codename") or "").strip()
                if csv_match
                else ""
            )
            final_name = csv_name or live_name

            node = SenderNode(
                key=key,
                name=final_name,
                ip=ip,
                channel=ch,
                status=status,
                mac=mac,
                online=_is_online_status(status),
                raw_name=live_name,
                csv_name=csv_name,
            )
            senders[key] = node
            by_channel[ch] = key
            if ip:
                by_ip[ip] = key
                tx_by_ip_map[ip] = key
            tx_by_ch_map[ch] = key

        # Include offline CSV TX rows reusing known MAC keys to avoid ghost duplicates
        for csv_item in self._csv_tx_cache:
            if not isinstance(csv_item, dict):
                continue
            ch_raw = csv_item.get("channel") or csv_item.get("ch") or csv_item.get("id")
            if ch_raw is None:
                continue
            ch = format_channel_id(ch_raw)
            ip = str(csv_item.get("ip") or "").strip()
            csv_name = str(csv_item.get("name") or csv_item.get("codename") or "").strip()

            existing_key = (by_ip.get(ip) if ip else None) or by_channel.get(ch)
            if existing_key and existing_key in senders:
                if csv_name:
                    senders[existing_key].csv_name = csv_name
                    senders[existing_key].name = csv_name
                continue

            mac = normalize_mac(csv_item.get("mac"))
            key = mac or (tx_by_ip_map.get(ip) if ip else None) or tx_by_ch_map.get(ch) or ip or f"ch_{ch}"
            if key in senders:
                continue
            final_name = csv_name or f"TX {ch}"
            senders[key] = SenderNode(
                key=key,
                name=final_name,
                ip=ip,
                channel=ch,
                status="offline",
                mac=mac,
                online=False,
                raw_name=final_name,
                csv_name=csv_name,
            )
            by_channel[ch] = key
            if ip:
                by_ip[ip] = key
                tx_by_ip_map[ip] = key
            tx_by_ch_map[ch] = key

        return dict(sorted(senders.items(), key=lambda kv: (kv[1].channel, kv[1].name)))

    def _build_traditional_receivers(self, raw_receivers: list[dict[str, Any]]) -> dict[str, ReceiverNode]:
        """Build RX receivers strictly using Traditional Matrix Setup / CSV names with stable keys."""
        _, _, rx_by_ip_map = self._ensure_key_maps()
        csv_names_by_ip: dict[str, str] = {}
        csv_names_by_id: dict[str, str] = {}
        for item in self._csv_rx_cache:
            if not isinstance(item, dict):
                continue
            nm = str(item.get("name") or item.get("codename") or "").strip()
            if not nm:
                continue
            cip = str(item.get("ip") or "").strip()
            cid = str(item.get("id") or "").strip()
            if cip:
                csv_names_by_ip[cip] = nm
            if cid:
                csv_names_by_id[cid] = nm

        receivers: dict[str, ReceiverNode] = {}
        for idx, item in enumerate(raw_receivers, start=1):
            if not isinstance(item, dict):
                continue
            ip = str(item.get("ip") or "").strip()
            mac = normalize_mac(item.get("mac"))
            rx_id = str(item.get("id") or idx)
            rx_label = str(item.get("rx") or f"RX{rx_id}")
            key = mac or (rx_by_ip_map.get(ip) if ip else None) or ip or f"rx_{rx_id}"
            status = str(item.get("status") or "s_srv_on")
            raw_name = str(item.get("name") or "").strip()
            csv_name = (csv_names_by_ip.get(ip) if ip else None) or csv_names_by_id.get(rx_id) or ""
            name = csv_name or raw_name or f"RX {rx_id}"
            receivers[key] = ReceiverNode(
                key=key,
                rx_id=rx_id,
                rx_label=rx_label,
                name=name,
                ip=ip,
                mac=mac,
                status=status,
                online=_is_online_status(status),
                channel_video=format_channel_id(item.get("channel_video")),
                channel_audio=format_channel_id(item.get("channel_audio")),
                channel_usb=format_channel_id(item.get("channel_usb")),
                channel_serial=format_channel_id(item.get("channel_serial")),
                channel_ir=format_channel_id(item.get("channel_ir")),
                channel_cec=format_channel_id(item.get("channel_cec")),
            )
            if ip:
                rx_by_ip_map[ip] = key
        return receivers

    def _match_raw_node_to_dante(
        self,
        ddev: DanteDevice,
        raw_nodes: list[dict[str, Any]],
    ) -> dict[str, Any] | None:
        """Correlate a Dante AV device to its physical PB9700 node for IP/MAC/channel/online metadata."""
        d_mac, d_hex = _normalize_dante_mac_pair(ddev.id)
        d_lower = ddev.name.lower()
        for item in raw_nodes:
            if not isinstance(item, dict):
                continue
            rip = str(item.get("ip") or "").strip()
            if ddev.ip and rip and ddev.ip == rip:
                return item
            rmac = normalize_mac(item.get("mac"))
            if rmac and ((d_mac and rmac == d_mac) or (d_hex and rmac in d_hex)):
                return item
        for item in raw_nodes:
            if not isinstance(item, dict):
                continue
            rmac = normalize_mac(item.get("mac"))
            if rmac and rmac[-6:] in d_lower:
                return item
        return None

    def _build_dante_senders(
        self,
        dante_devices: dict[str, DanteDevice],
        raw_senders: list[dict[str, Any]],
    ) -> dict[str, SenderNode]:
        """Build TX senders strictly from Dante AV devices using exact Dante device names."""
        tx_by_ip_map, tx_by_ch_map, _ = self._ensure_key_maps()
        senders: dict[str, SenderNode] = {}
        dante_txs = sorted((d for d in dante_devices.values() if d.is_tx), key=lambda d: d.name.lower())

        for ddev in dante_txs:
            matched = self._match_raw_node_to_dante(ddev, raw_senders)
            d_mac, _ = _normalize_dante_mac_pair(ddev.id)
            ip = str((matched.get("ip") if matched else "") or ddev.ip or "").strip()
            mac = normalize_mac(matched.get("mac") if matched else None) or d_mac
            ch = format_channel_id(matched.get("channel") if matched else None)
            has_ch = bool(matched and matched.get("channel") is not None and str(matched.get("channel")).strip())
            if not has_ch:
                ch = ""
            key = mac or (tx_by_ip_map.get(ip) if ip else None) or ip or f"dante_{ddev.name}"
            if matched:
                status = str(matched.get("status") or "s_srv_on")
                online = _is_online_status(status)
            else:
                conn_ok = str(ddev.connectivity or "OK").upper() not in ("OFFLINE", "DISCONNECTED", "DOWN", "ERROR")
                status = "s_srv_on" if conn_ok else "offline"
                online = conn_ok

            senders[key] = SenderNode(
                key=key,
                name=ddev.name,
                ip=ip,
                channel=ch,
                status=status,
                mac=mac,
                online=online,
                raw_name=ddev.name,
                csv_name="",
            )
            if ip:
                tx_by_ip_map[ip] = key
            if ch:
                tx_by_ch_map[ch] = key

        return dict(sorted(senders.items(), key=lambda kv: kv[1].name.lower()))

    def _build_dante_receivers(
        self,
        dante_devices: dict[str, DanteDevice],
        raw_receivers: list[dict[str, Any]],
    ) -> dict[str, ReceiverNode]:
        """Build RX receivers strictly from Dante AV devices using exact Dante device names."""
        _, _, rx_by_ip_map = self._ensure_key_maps()
        receivers: dict[str, ReceiverNode] = {}
        dante_rxs = sorted((d for d in dante_devices.values() if d.is_rx), key=lambda d: d.name.lower())

        for idx, ddev in enumerate(dante_rxs, start=1):
            matched = self._match_raw_node_to_dante(ddev, raw_receivers)
            d_mac, _ = _normalize_dante_mac_pair(ddev.id)
            ip = str((matched.get("ip") if matched else "") or ddev.ip or "").strip()
            mac = normalize_mac(matched.get("mac") if matched else None) or d_mac
            rx_id = str(matched.get("id") or idx) if matched else str(idx)
            rx_label = str(matched.get("rx") or f"RX{rx_id}") if matched else ddev.name
            key = mac or (rx_by_ip_map.get(ip) if ip else None) or ip or f"dante_{ddev.name}"
            if matched:
                status = str(matched.get("status") or "s_srv_on")
                online = _is_online_status(status)
            else:
                conn_ok = str(ddev.connectivity or "OK").upper() not in ("OFFLINE", "DISCONNECTED", "DOWN", "ERROR")
                status = "s_srv_on" if conn_ok else "offline"
                online = conn_ok

            receivers[key] = ReceiverNode(
                key=key,
                rx_id=rx_id,
                rx_label=rx_label,
                name=ddev.name,
                ip=ip,
                mac=mac,
                status=status,
                online=online,
                channel_video=format_channel_id(matched.get("channel_video")) if matched else "0001",
                channel_audio=format_channel_id(matched.get("channel_audio")) if matched else "0001",
                channel_usb=format_channel_id(matched.get("channel_usb")) if matched else "0001",
                channel_serial=format_channel_id(matched.get("channel_serial")) if matched else "0001",
                channel_ir=format_channel_id(matched.get("channel_ir")) if matched else "0001",
                channel_cec=format_channel_id(matched.get("channel_cec")) if matched else "0001",
                dante_device_name=ddev.name,
                dante_subscribed_tx=ddev.subscribed_video_tx,
                dante_subscribed_tx_audio=ddev.subscribed_audio_tx or ddev.subscribed_video_tx,
                dante_subscribed_audio_ch=ddev.subscribed_audio_ch,
            )
            if ip:
                rx_by_ip_map[ip] = key

        return receivers

    def _parse_dante_devices(self, raw_devices: list[dict[str, Any]]) -> dict[str, DanteDevice]:
        parsed: dict[str, DanteDevice] = {}
        for item in raw_devices:
            if not isinstance(item, dict):
                continue
            dev_id = str(item.get("id") or item.get("name") or "")
            dev_name = str(item.get("name") or dev_id)
            if not dev_name:
                continue

            status_obj = item.get("status") if isinstance(item.get("status"), dict) else {}
            conn = str(item.get("connectivity") or status_obj.get("connectivity") or "OK")
            subs = str(item.get("subscriptions") or status_obj.get("subscriptions") or "OK")

            tx_channels: list[DanteChannel] = []
            rx_channels: list[DanteChannel] = []
            has_video_tx = False
            has_audio_tx = False
            has_video_rx = False
            video_ch_name = "Video"
            audio_tx_names: list[str] = []
            subscribed_video_tx = ""
            subscribed_audio_tx = ""
            subscribed_audio_ch = ""

            for ch in item.get("txChannels") or []:
                if not isinstance(ch, dict):
                    continue
                idx = int(ch.get("index") or ch.get("id") or 0)
                cname = str(ch.get("name") or "")
                canon = str(ch.get("canonicalName") or cname)
                mtype = str(ch.get("mediaType") or "audio").lower()
                if mtype == "video" or canon.lower() == "video":
                    has_video_tx = True
                    video_ch_name = canon or cname or "Video"
                elif mtype == "audio":
                    has_audio_tx = True
                    ch_label = canon or cname
                    if ch_label:
                        audio_tx_names.append(ch_label)
                tx_channels.append(
                    DanteChannel(index=idx, name=cname, canonical_name=canon, media_type=mtype)
                )

            for ch in item.get("rxChannels") or []:
                if not isinstance(ch, dict):
                    continue
                idx = int(ch.get("index") or ch.get("id") or 0)
                cname = str(ch.get("name") or "")
                canon = str(ch.get("canonicalName") or cname)
                mtype = str(ch.get("mediaType") or "audio").lower()
                sub_dev = str(ch.get("subscribedDevice") or "")
                sub_ch = str(ch.get("subscribedChannel") or "")
                ch_status = str(ch.get("status") or "")
                if mtype == "video" or canon.lower() == "video":
                    has_video_rx = True
                    if sub_dev:
                        subscribed_video_tx = sub_dev
                elif not subscribed_audio_tx and (canon == "01" or cname == "01" or idx == 1 or mtype == "audio"):
                    if sub_dev:
                        subscribed_audio_tx = sub_dev
                        subscribed_audio_ch = sub_ch
                rx_channels.append(
                    DanteChannel(
                        index=idx,
                        name=cname,
                        canonical_name=canon,
                        media_type=mtype,
                        subscribed_device=sub_dev,
                        subscribed_channel=sub_ch,
                        status=ch_status,
                    )
                )

            name_upper = dev_name.upper()
            if name_upper.startswith("AAVARA-TX") or "-TX-" in name_upper:
                has_video_tx = True
                has_audio_tx = True
            if name_upper.startswith("AAVARA-RX") or "-RX-" in name_upper:
                has_video_rx = True

            is_rx = has_video_rx or name_upper.startswith("AAVARA-RX") or "-RX-" in name_upper
            is_tx = (not is_rx) and (has_video_tx or has_audio_tx)
            if not audio_tx_names and has_audio_tx:
                audio_tx_names = ["01", "02"]

            parsed[dev_name] = DanteDevice(
                id=dev_id,
                name=dev_name,
                ip=str(item.get("ip") or ""),
                is_tx=is_tx,
                is_rx=is_rx,
                has_video_tx=has_video_tx,
                has_audio_tx=has_audio_tx,
                has_video_rx=has_video_rx,
                connectivity=conn,
                subscriptions=subs,
                tx_channels=tx_channels,
                rx_channels=rx_channels,
                video_ch_name=video_ch_name,
                audio_tx_names=audio_tx_names,
                subscribed_video_tx=subscribed_video_tx,
                subscribed_audio_tx=subscribed_audio_tx,
                subscribed_audio_ch=subscribed_audio_ch,
            )
        return parsed

    def _correlate_dante_to_receivers(
        self,
        receivers: dict[str, ReceiverNode],
        dante_devices: dict[str, DanteDevice],
    ) -> None:
        dante_rx_list = [d for d in dante_devices.values() if d.is_rx]
        unmatched_dante = list(dante_rx_list)

        def _attach(rx: ReceiverNode, ddev: DanteDevice) -> None:
            rx.dante_device_name = ddev.name
            rx.dante_subscribed_tx = ddev.subscribed_video_tx
            rx.dante_subscribed_tx_audio = ddev.subscribed_audio_tx or ddev.subscribed_video_tx
            rx.dante_subscribed_audio_ch = ddev.subscribed_audio_ch

        # Pass 1: Exact IP, 48-bit MAC, EUI-64 MAC, or exact device name
        remaining_rx: list[ReceiverNode] = []
        for rx in receivers.values():
            matched: DanteDevice | None = None
            rx_mac = normalize_mac(rx.mac)
            for ddev in unmatched_dante:
                if rx.ip and ddev.ip and rx.ip == ddev.ip:
                    matched = ddev
                    break
                d_mac, d_hex = _normalize_dante_mac_pair(ddev.id)
                if rx_mac and ((d_mac and rx_mac == d_mac) or (d_hex and rx_mac in d_hex)):
                    matched = ddev
                    break
                if ddev.name.lower() == rx.name.lower():
                    matched = ddev
                    break
            if matched:
                _attach(rx, matched)
                unmatched_dante.remove(matched)
            else:
                remaining_rx.append(rx)

        # Pass 2: MAC suffix in Dante hostname (e.g. Aavara-RX-73e358) or RX index token
        for rx in remaining_rx:
            rx_mac = normalize_mac(rx.mac)
            mac6 = rx_mac[-6:] if rx_mac else ""
            rx_num = rx.rx_id
            for ddev in unmatched_dante:
                d_lower = ddev.name.lower()
                if mac6 and mac6 in d_lower:
                    _attach(rx, ddev)
                    unmatched_dante.remove(ddev)
                    break
                if rx.name.lower() in d_lower or d_lower in rx.name.lower():
                    _attach(rx, ddev)
                    unmatched_dante.remove(ddev)
                    break
                if rx_num and re.search(rf"(?:rx[-_]?0*{re.escape(rx_num)}\b)", d_lower, re.I):
                    _attach(rx, ddev)
                    unmatched_dante.remove(ddev)
                    break

    def _apply_optimistic_locks(self, receivers: dict[str, ReceiverNode]) -> None:
        for rx_key, rx in receivers.items():
            for layer in ("video", "audio", "usb", "serial", "ir", "cec"):
                val = self._get_optimistic(rx_key, layer)
                if val is not None:
                    rx.set_layer_channel(layer, val)
            d_vid = self._get_optimistic(rx_key, "dante_video")
            if d_vid is not None:
                rx.dante_subscribed_tx = d_vid
            d_aud = self._get_optimistic(rx_key, "dante_audio")
            if d_aud is not None:
                rx.dante_subscribed_tx_audio = d_aud

    def _recompute_source_options(self, data: CoordinatorData) -> None:
        trad_opts = [tx.label for tx in data.senders.values()]
        data.traditional_source_options = trad_opts

        if data.system.effective_matrix_mode == MATRIX_SOURCE_TRADITIONAL:
            data.source_options = trad_opts
            data.video_options = trad_opts
            data.audio_options = trad_opts
            return

        # Dante AV Mode: linked AV sources + audio-only breakaway options
        linked_opts: list[str] = []
        audio_clean_opts: list[str] = []
        audio_prefixed_opts: list[str] = []

        for ddev in sorted(data.dante_devices.values(), key=lambda d: d.name.lower()):
            if not ddev.is_tx:
                continue
            if ddev.has_video_tx:
                linked_opts.append(ddev.name)
            if ddev.has_audio_tx:
                audio_clean_opts.append(ddev.name)
                audio_prefixed_opts.append(f"[Audio] {ddev.name}")
                # Expose individual Dante channels when multi-channel (>2) or pure audio device
                if not ddev.has_video_tx or len(ddev.audio_tx_names) > 2:
                    for ch_name in ddev.audio_tx_names:
                        spec_label = f"{ddev.name}:{ch_name}"
                        audio_clean_opts.append(spec_label)
                        audio_prefixed_opts.append(f"[Audio] {spec_label}")

        if not audio_clean_opts:
            audio_clean_opts = list(linked_opts)
            audio_prefixed_opts = [f"[Audio] {x}" for x in audio_clean_opts]

        data.video_options = linked_opts
        data.audio_options = audio_clean_opts
        if data.system.dante_indep_audio_enable:
            data.source_options = linked_opts + audio_prefixed_opts
        else:
            data.source_options = linked_opts

    def _find_sender_for_dante_device(self, ddev: DanteDevice) -> SenderNode | None:
        """Find the PB9700 TX sender corresponding to a Dante TX device."""
        d_mac, d_hex = _normalize_dante_mac_pair(ddev.id)
        d_name_lower = ddev.name.lower()
        for tx in self.data.senders.values():
            if ddev.ip and tx.ip and ddev.ip == tx.ip:
                return tx
            tx_mac = normalize_mac(tx.mac)
            if tx_mac and ((d_mac and tx_mac == d_mac) or (d_hex and tx_mac in d_hex)):
                return tx
            tx_names = {n.lower() for n in (tx.name, tx.raw_name, tx.csv_name) if n}
            if d_name_lower in tx_names:
                return tx
            if tx_mac and tx_mac[-6:] in d_name_lower:
                return tx
        return None

    def _find_dante_device_for_sender(self, tx: SenderNode) -> DanteDevice | None:
        """Find the Dante TX device corresponding to a PB9700 TX sender."""
        tx_mac = normalize_mac(tx.mac)
        mac6 = tx_mac[-6:] if tx_mac else ""
        tx_names = {n.lower() for n in (tx.name, tx.raw_name, tx.csv_name) if n}
        for ddev in self.data.dante_devices.values():
            if not ddev.is_tx:
                continue
            if tx.ip and ddev.ip and tx.ip == ddev.ip:
                return ddev
            d_mac, d_hex = _normalize_dante_mac_pair(ddev.id)
            if tx_mac and ((d_mac and tx_mac == d_mac) or (d_hex and tx_mac in d_hex)):
                return ddev
            d_lower = ddev.name.lower()
            if d_lower in tx_names or (mac6 and mac6 in d_lower):
                return ddev
        return None

    def _resolve_dante_tx_name_for_option(self, option: str) -> str:
        """Resolve a Dante TX name or traditional option ('0002: Name') to a Dante TX name."""
        clean = _strip_audio_prefix(option).strip()
        if ":" in clean:
            left, right = clean.split(":", 1)
            left_s, right_s = left.strip(), right.strip()
            if left_s in self.data.dante_devices:
                return left_s
            if not left_s.isdigit():
                # Could still be a Dante dev:ch pair
                if right_s and left_s:
                    return left_s
        if clean in self.data.dante_devices:
            return clean
        # Match against PB9700 senders (e.g. '0002', '0002: 電腦', IP, or name)
        prefix = clean.split(":", 1)[0].strip()
        norm_ch = format_channel_id(prefix) if prefix.isdigit() else ""
        for tx in self.data.senders.values():
            if (
                tx.label == clean
                or tx.name == clean
                or tx.ip == clean
                or (norm_ch and tx.channel == norm_ch)
            ):
                ddev = self._find_dante_device_for_sender(tx)
                if ddev:
                    return ddev.name
                break
        return clean.split(":", 1)[0].strip() if ":" in clean and clean.split(":", 1)[0].strip() in self.data.dante_devices else clean

    def _resolve_known_tx_channel(self, option: str) -> str | None:
        """Resolve a traditional or Dante TX option to a 4-digit PB9700 channel, or None."""
        s = _strip_audio_prefix(option).strip()
        if not s:
            return None
        prefix = s.split(":", 1)[0].strip()
        if prefix.isdigit():
            return format_channel_id(prefix)
        for tx in self.data.senders.values():
            if tx.label == s or tx.name == s or tx.ip == s:
                return tx.channel
        dev_name = prefix
        ddev = self.data.dante_devices.get(dev_name)
        if ddev:
            tx = self._find_sender_for_dante_device(ddev)
            if tx and tx.channel:
                return format_channel_id(tx.channel)
        return None

    def resolve_channel_from_option(self, option: str) -> str:
        """Convert `'0001: Blu-Ray'`, `'1'`, or a Dante TX name to `'0001'`."""
        resolved = self._resolve_known_tx_channel(option)
        if resolved is not None:
            return resolved
        return format_channel_id(_strip_audio_prefix(option).strip())

    def format_channel_to_option(self, channel: str) -> str | None:
        """Map a 4-digit channel or TX IP back to a TX label in traditional source options."""
        norm = format_channel_id(channel)
        for tx in self.data.senders.values():
            if tx.channel == norm or (tx.ip and tx.ip == norm):
                return tx.label
        fallback = f"{norm}: CH {norm}"
        return fallback

    def resolve_numeric_channel_for_rx(self, rx: ReceiverNode) -> int | None:
        """Resolve an RX video channel or TX IP string to its integer TX channel number."""
        val = rx.channel_video.strip()
        if val.isdigit():
            return int(val)
        for tx in self.data.senders.values():
            if tx.ip and tx.ip == val and tx.channel.isdigit():
                return int(tx.channel)
        return None

    def get_receiver_current_source(self, rx: ReceiverNode) -> str | None:
        """Return active `media_player` source string according to single active matrix mode."""
        if self.data.system.effective_matrix_mode == MATRIX_SOURCE_TRADITIONAL:
            return self.format_channel_to_option(rx.channel_video)

        sub_v = rx.dante_subscribed_tx
        sub_a = rx.dante_subscribed_tx_audio
        if (
            self.data.system.dante_indep_audio_enable
            and sub_a
            and sub_a != sub_v
        ):
            prefixed = f"[Audio] {sub_a}"
            if prefixed in self.data.source_options:
                return prefixed
            if rx.dante_subscribed_audio_ch:
                spec = f"[Audio] {sub_a}:{rx.dante_subscribed_audio_ch}"
                if spec in self.data.source_options:
                    return spec
            return prefixed
        if sub_v:
            return sub_v
        return self.format_channel_to_option(rx.channel_video)

    def get_receiver_current_sound_mode(self, rx: ReceiverNode) -> str | None:
        """Return active `sound_mode` / audio source according to active matrix mode."""
        if self.data.system.effective_matrix_mode == MATRIX_SOURCE_TRADITIONAL:
            return self.format_channel_to_option(rx.channel_audio)
        sub_a = rx.dante_subscribed_tx_audio or rx.dante_subscribed_tx
        if rx.dante_subscribed_audio_ch and sub_a:
            spec = f"{sub_a}:{rx.dante_subscribed_audio_ch}"
            if spec in self.data.audio_options:
                return spec
        return sub_a or None

    def get_receiver_layer_option(self, rx: ReceiverNode, layer: str) -> str | None:
        """Return active option for a per-RX layer selector."""
        if self.data.system.effective_matrix_mode == MATRIX_SOURCE_DANTE:
            if layer == "video":
                return rx.dante_subscribed_tx or self.format_channel_to_option(rx.channel_video)
            if layer == "audio":
                return self.get_receiver_current_sound_mode(rx)
        return self.format_channel_to_option(rx.get_layer_channel(layer))

    def get_layer_options(self, layer: str) -> list[str]:
        """Return selectable option list for a given layer based on active matrix mode."""
        if self.data.system.effective_matrix_mode == MATRIX_SOURCE_DANTE:
            if layer == "video":
                return self.data.video_options
            if layer == "audio":
                return self.data.audio_options
        return self.data.traditional_source_options

    def _build_dante_specs(
        self,
        tx_spec: str,
        *,
        include_video: bool,
        audio_only: bool,
        video_only: bool = False,
    ) -> tuple[str, str]:
        """Return `(dante_tx_device_name, comma_separated_specs)`."""
        if ":" in tx_spec:
            tx_dev, tx_ch = tx_spec.split(":", 1)
            tx_dev = tx_dev.strip()
            tx_ch = tx_ch.strip()
        else:
            tx_dev = tx_spec.strip()
            tx_ch = ""

        ddev = self.data.dante_devices.get(tx_dev)
        ch1 = tx_ch or (ddev.audio_tx_names[0] if ddev and ddev.audio_tx_names else "01")
        ch2 = tx_ch or (
            ddev.audio_tx_names[1]
            if ddev and len(ddev.audio_tx_names) > 1
            else (ddev.audio_tx_names[0] if ddev and ddev.audio_tx_names else "02")
        )
        vch = ddev.video_ch_name if ddev else "Video"

        specs: list[str] = []
        if video_only:
            specs.append(f"3:{tx_dev}:{vch}")
        elif audio_only:
            specs.extend([f"1:{tx_dev}:{ch1}", f"2:{tx_dev}:{ch2}"])
        elif include_video:
            if self.data.system.dante_indep_audio_enable:
                # Preserve independent audio if triggered from video-only select
                specs.append(f"3:{tx_dev}:{vch}")
            else:
                specs.extend([f"1:{tx_dev}:{ch1}", f"2:{tx_dev}:{ch2}", f"3:{tx_dev}:{vch}"])
        else:
            specs.extend([f"1:{tx_dev}:{ch1}", f"2:{tx_dev}:{ch2}"])
        return tx_dev, ",".join(specs)

    async def async_select_source(self, rx_key: str, option: str) -> None:
        """Select AV+USB (or Dante `[Audio]` breakaway) source for a receiver."""
        rx = self.data.receivers.get(rx_key)
        if not rx:
            raise HomeAssistantError(f"Unknown receiver: {rx_key}")

        if self.data.system.effective_matrix_mode == MATRIX_SOURCE_DANTE and rx.dante_device_name:
            is_audio_only = option.startswith("[Audio] ")
            clean = _strip_audio_prefix(option)
            tx_ch = ""
            if ":" in clean and clean.split(":", 1)[0].strip() in self.data.dante_devices:
                tx_dev, tx_ch = clean.split(":", 1)
                tx_dev, tx_ch = tx_dev.strip(), tx_ch.strip()
            else:
                tx_dev = self._resolve_dante_tx_name_for_option(clean)
            ddev = self.data.dante_devices.get(tx_dev)
            ch1 = tx_ch or (ddev.audio_tx_names[0] if ddev and ddev.audio_tx_names else "01")
            ch2 = tx_ch or (
                ddev.audio_tx_names[1]
                if ddev and len(ddev.audio_tx_names) > 1
                else ch1
            )
            vch = ddev.video_ch_name if ddev else "Video"

            usb_ch: str | None = None
            if is_audio_only:
                specs = f"1:{tx_dev}:{ch1},2:{tx_dev}:{ch2}"
                self._set_optimistic(rx_key, "dante_audio", tx_dev)
                rx.dante_subscribed_tx_audio = tx_dev
            else:
                specs = f"1:{tx_dev}:{ch1},2:{tx_dev}:{ch2},3:{tx_dev}:{vch}"
                self._set_optimistic(rx_key, "dante_video", tx_dev)
                self._set_optimistic(rx_key, "dante_audio", tx_dev)
                rx.dante_subscribed_tx = tx_dev
                rx.dante_subscribed_tx_audio = tx_dev
                usb_ch = self._resolve_known_tx_channel(clean) or self._resolve_known_tx_channel(tx_dev)
                if usb_ch and usb_ch.isdigit():
                    self._set_optimistic(rx_key, "usb", usb_ch)
                    rx.set_layer_channel("usb", usb_ch)

            self.async_set_updated_data(self.data)
            await self.client.async_dante_subscribe(rx.dante_device_name, specs=specs)
            if usb_ch and usb_ch.isdigit():
                await self.client.async_switch_channel(rx.ip or rx.rx_label, usb_ch, "u")
            self._schedule_reconcile(delay=1.2, fresh=True)
            return

        # Traditional Matrix Setup / CSV routing (or fallback if receiver has no Dante node)
        ch = self.resolve_channel_from_option(option)
        for layer in ("video", "audio", "usb", "serial", "ir", "cec"):
            self._set_optimistic(rx_key, layer, ch)
        rx.set_layer_channel("all", ch)
        self.async_set_updated_data(self.data)
        await self.client.async_switch_channel(rx.ip or rx.rx_label, ch, "all")
        self._schedule_reconcile(delay=1.2, fresh=True)

    async def async_select_sound_mode(self, rx_key: str, option: str) -> None:
        """Switch audio breakaway source (`a` in traditional, ch1/ch2 in Dante)."""
        await self.async_select_layer(rx_key, "audio", option)

    async def async_select_layer(self, rx_key: str, layer: str, option: str) -> None:
        """Switch a discrete matrix layer (`video`, `audio`, `usb`, `serial`, `ir`, `cec`)."""
        rx = self.data.receivers.get(rx_key)
        if not rx:
            raise HomeAssistantError(f"Unknown receiver: {rx_key}")

        if (
            self.data.system.effective_matrix_mode == MATRIX_SOURCE_DANTE
            and rx.dante_device_name
            and layer in ("video", "audio")
        ):
            clean = _strip_audio_prefix(option).strip()
            if layer == "audio":
                tx_ch = ""
                if ":" in clean and clean.split(":", 1)[0].strip() in self.data.dante_devices:
                    tx_dev, tx_ch = clean.split(":", 1)
                    tx_spec = f"{tx_dev.strip()}:{tx_ch.strip()}"
                else:
                    tx_spec = self._resolve_dante_tx_name_for_option(clean)
                tx_dev, specs = self._build_dante_specs(tx_spec, include_video=False, audio_only=True)
                self._set_optimistic(rx_key, "dante_audio", tx_dev)
                rx.dante_subscribed_tx_audio = tx_dev
            else:
                tx_dev_name = self._resolve_dante_tx_name_for_option(clean)
                tx_dev, specs = self._build_dante_specs(
                    tx_dev_name, include_video=True, audio_only=False, video_only=True
                )
                self._set_optimistic(rx_key, "dante_video", tx_dev)
                rx.dante_subscribed_tx = tx_dev

            self.async_set_updated_data(self.data)
            await self.client.async_dante_subscribe(rx.dante_device_name, specs=specs)
            self._schedule_reconcile(delay=1.2, fresh=True)
            return

        ch = self.resolve_channel_from_option(option)
        service = SERVICE_LAYER_MAP.get(layer, "z")
        self._set_optimistic(rx_key, layer, ch)
        rx.set_layer_channel(layer, ch)
        self.async_set_updated_data(self.data)
        await self.client.async_switch_channel(rx.ip or rx.rx_label, ch, service)
        self._schedule_reconcile(delay=1.2, fresh=True)

    async def async_set_dante_indep_audio(self, enabled: bool) -> None:
        """Toggle independent Dante audio routing on the Master controller."""
        self._set_optimistic("master", "dante_indep_audio", enabled)
        self.data.system.dante_indep_audio_enable = enabled
        self._recompute_source_options(self.data)
        self.async_set_updated_data(self.data)

        await self.client.async_set_voice_matrix(dante_indep_audio=enabled)
        self._schedule_reconcile(delay=0.6, fresh=True)
