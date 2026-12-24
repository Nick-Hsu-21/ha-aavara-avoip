"""Asynchronous HTTP REST + TCP 5800 push client for Aavara PB9700."""

from __future__ import annotations

import asyncio
from collections.abc import Awaitable, Callable
import logging
import time
from typing import Any
from urllib.parse import quote

import aiohttp

from .const import (
    DEFAULT_AUDIO_PORT,
    DEFAULT_HTTP_PORT,
    DEFAULT_MJPEG_PORT,
    DEFAULT_TCP_PORT,
    HTTP_CONCURRENCY_LIMIT,
    REQUEST_TIMEOUT_SECONDS,
    SNAPSHOT_CACHE_SECONDS,
    TCP_KEEPALIVE_INTERVAL,
    TCP_RECONNECT_MAX,
    TCP_RECONNECT_MIN,
)

_LOGGER = logging.getLogger(__name__)

SNAPSHOT_STALE_FALLBACK_SECONDS = 15.0
MJPEG_AUTO_RESTART_FAILURES = 2
MJPEG_RESTART_COOLDOWN_SECONDS = 45.0


async def _extract_first_jpeg_frame(
    resp: aiohttp.ClientResponse,
    max_bytes: int = 524288,
) -> bytes | None:
    """Read chunks from an MJPEG stream response until the first complete JPEG frame."""
    buf = bytearray()
    async for chunk in resp.content.iter_chunked(16384):
        if not chunk:
            continue
        buf.extend(chunk)
        start = buf.find(b"\xff\xd8")
        if start != -1:
            end = buf.find(b"\xff\xd9", start + 2)
            if end != -1:
                return bytes(buf[start : end + 2])
            if start > 0:
                del buf[:start]
        elif len(buf) > 16384:
            del buf[:-2]
        if len(buf) >= max_bytes:
            break
    return None


class AavaraClientError(Exception):
    """Base exception for Aavara API failures."""


class AavaraConnectionError(AavaraClientError):
    """Raised when the controller is unreachable."""


class AavaraApiError(AavaraClientError):
    """Raised when `/cgi-bin/api.cgi` reports `ok=false`."""


class AavaraApiClient:
    """Async REST/CGI client using HA shared aiohttp ClientSession and concurrency guard."""

    def __init__(
        self,
        session: aiohttp.ClientSession,
        host: str,
        http_port: int = DEFAULT_HTTP_PORT,
        use_https: bool = False,
        mjpeg_port: int = DEFAULT_MJPEG_PORT,
    ) -> None:
        self._session = session
        self.host = host
        self.http_port = http_port
        self.use_https = use_https
        self.mjpeg_port = mjpeg_port
        scheme = "https" if use_https else "http"
        default_port = 443 if use_https else 80
        port_suffix = "" if http_port == default_port else f":{http_port}"
        self.base_url = f"{scheme}://{host}{port_suffix}"
        self._sem = asyncio.Semaphore(HTTP_CONCURRENCY_LIMIT)
        self._snapshot_cache: dict[str, tuple[float, bytes]] = {}
        self._mjpeg_fail_counts: dict[str, int] = {}
        self._mjpeg_last_restart: dict[str, float] = {}
        self._mjpeg_degraded_until: dict[str, float] = {}

    async def _request_json(
        self,
        method: str,
        path: str,
        *,
        params: dict[str, Any] | None = None,
        json_body: dict[str, Any] | None = None,
        form_data: dict[str, str] | None = None,
        retry_get: bool = True,
    ) -> Any:
        """Execute an HTTP request bounded by Semaphore(2)."""
        url = f"{self.base_url}{path}"
        timeout = aiohttp.ClientTimeout(total=REQUEST_TIMEOUT_SECONDS)
        ssl_opt: Any = False if self.use_https else None

        attempts = 2 if (method == "GET" and retry_get) else 1
        last_err: Exception | None = None

        for attempt in range(attempts):
            try:
                async with self._sem:
                    async with self._session.request(
                        method,
                        url,
                        params=params,
                        json=json_body,
                        data=form_data,
                        timeout=timeout,
                        ssl=ssl_opt,
                    ) as resp:
                        text = await resp.text()
                        if resp.status >= 400:
                            raise AavaraConnectionError(f"HTTP {resp.status} for {path}: {text[:200]}")
                        try:
                            return await resp.json(content_type=None)
                        except Exception as err:
                            raise AavaraApiError(f"Invalid JSON from {path}: {text[:200]}") from err
            except (aiohttp.ClientError, asyncio.TimeoutError) as err:
                last_err = err
                if attempt + 1 < attempts:
                    await asyncio.sleep(0.25)
                    continue
                raise AavaraConnectionError(f"Failed calling {url}: {err}") from err

        raise AavaraConnectionError(f"Failed calling {url}: {last_err}")

    async def _api_get(self, endpoint: str, params: dict[str, Any] | None = None) -> dict[str, Any]:
        """GET `/cgi-bin/api.cgi/<endpoint>` and unwrap `{ok, data}`."""
        payload = await self._request_json("GET", f"/cgi-bin/api.cgi/{endpoint.lstrip('/')}", params=params)
        if not isinstance(payload, dict):
            raise AavaraApiError(f"Unexpected payload type for {endpoint}")
        if payload.get("ok") is False:
            raise AavaraApiError(payload.get("msg") or payload.get("code") or f"API error on {endpoint}")
        return payload

    async def _api_post(self, endpoint: str, data: dict[str, Any]) -> dict[str, Any]:
        """POST `/cgi-bin/api.cgi/<endpoint>` with JSON payload."""
        payload = await self._request_json("POST", f"/cgi-bin/api.cgi/{endpoint.lstrip('/')}", json_body=data, retry_get=False)
        if not isinstance(payload, dict):
            raise AavaraApiError(f"Unexpected payload type for {endpoint}")
        if payload.get("ok") is False:
            raise AavaraApiError(payload.get("msg") or payload.get("code") or f"API error on {endpoint}")
        return payload

    async def async_get_system(self) -> dict[str, Any]:
        """Fetch system info, firmware role, uptime, memory, and matrix mode."""
        res = await self._api_get("system")
        return res.get("data") or {}

    async def async_get_devices(self, *, cached: bool = True) -> dict[str, Any]:
        """Fetch live TX senders and RX receivers."""
        params = {"cached": "1"} if cached else None
        res = await self._api_get("devices", params=params)
        return res.get("data") or {}

    async def async_get_scenes(self) -> list[dict[str, Any]]:
        """Fetch configured AV scenes."""
        res = await self._api_get("scenes")
        data = res.get("data") or {}
        scenes = data.get("scenes") if isinstance(data, dict) else data
        return scenes if isinstance(scenes, list) else []

    async def async_get_dante_devices(self, *, cached: bool = True) -> list[dict[str, Any]]:
        """Fetch Dante AV devices and channel subscriptions."""
        params = {"cached": "1"} if cached else None
        try:
            res = await self._api_get("audio/dante/devices", params=params)
        except AavaraApiError:
            return []
        data = res.get("data") or {}
        if not isinstance(data, dict):
            return []
        if isinstance(data.get("devices"), list):
            return data["devices"]
        domain_obj = data.get("domain")
        if isinstance(domain_obj, dict) and isinstance(domain_obj.get("devices"), list):
            return domain_obj["devices"]
        if isinstance(data.get("domains"), list):
            combined: list[dict[str, Any]] = []
            for dom in data["domains"]:
                if isinstance(dom, dict) and isinstance(dom.get("devices"), list):
                    combined.extend(dom["devices"])
            return combined
        return []

    async def async_get_aes67_routes(self) -> list[dict[str, Any]]:
        """Fetch configured AES67 routes."""
        try:
            res = await self._api_get("audio/aes67/routes")
        except AavaraApiError:
            return []
        data = res.get("data") or {}
        routes = data.get("routes") if isinstance(data, dict) else []
        return routes if isinstance(routes, list) else []

    async def async_get_static_json(self, filename: str) -> Any:
        """Best-effort fetch of `/json/<filename>` (tx_setting.json, rx_setting.json, voice_state.json)."""
        try:
            return await self._request_json("GET", f"/json/{filename.lstrip('/')}", retry_get=False)
        except AavaraClientError:
            return None

    async def async_set_voice_matrix(
        self,
        *,
        matrix_source: str | None = None,
        dante_indep_audio: bool | None = None,
    ) -> dict[str, Any]:
        """Synchronize matrix source / Dante breakaway flag cleanly on the Master box."""
        form: dict[str, str] = {}
        if matrix_source is not None:
            form["matrix_data_source"] = matrix_source
        if dante_indep_audio is not None:
            form["dante_indep_audio_enable"] = "true" if dante_indep_audio else "false"
        if not form:
            return {}
        payload = await self._request_json("POST", "/cgi-bin/voice_ctrl.cgi", form_data=form, retry_get=False)
        return payload if isinstance(payload, dict) else {}

    async def async_switch_channel(self, rx: str, ch: str, service: str = "all") -> dict[str, Any]:
        """Switch TX channel on an RX target (or discrete service layer)."""
        return await self._api_post("switch", {"rx": rx, "ch": ch, "type": service})

    async def async_recall_scene(self, scene_id: str | int) -> dict[str, Any]:
        """Recall a saved PB9700 scene preset."""
        return await self._api_post("scenes/recall", {"id": str(scene_id)})

    async def async_device_control(self, target: str, protocol: str, **kwargs: Any) -> dict[str, Any]:
        """Send CEC, IR, IRSS, RS-232, or OSD control frame to an RX or TX node."""
        body: dict[str, Any] = {"target": target, "protocol": protocol}
        body.update({k: v for k, v in kwargs.items() if v is not None})
        return await self._api_post("device-control", body)

    async def async_restart_mjpeg(self) -> dict[str, Any]:
        """Restart MJPEG preview streamer on Master."""
        return await self._api_post("mjpeg_restart", {})

    async def async_get_signage_status(self) -> dict[str, Any]:
        """Fetch Digital Signage + PiP coexistence status from Master (best-effort)."""
        try:
            res = await self._api_get("signage/status")
        except (AavaraClientError, asyncio.TimeoutError, aiohttp.ClientError):
            return {}
        if not isinstance(res, dict):
            return {}
        data = res.get("data")
        if isinstance(data, dict) and isinstance(data.get("rx"), dict):
            return data
        return res if isinstance(res.get("rx"), dict) else {}

    async def async_signage_alert(
        self,
        targets: str = "all",
        *,
        preset: str = "welcome",
        text: str = "",
        ttl_sec: int = 0,
        hash_val: str | None = None,
        src_ip: str | None = None,
        src_port: int | None = None,
    ) -> dict[str, Any]:
        """Trigger Digital Signage banner or pull layout on receivers (PiP coexistence aware)."""
        body: dict[str, Any] = {
            "targets": targets or "all",
            "preset": preset or "welcome",
            "text": text,
            "ttl_sec": max(0, int(ttl_sec)),
        }
        if hash_val:
            body["hash"] = hash_val
        if src_ip:
            body["src_ip"] = src_ip
        if src_port is not None:
            body["src_port"] = int(src_port)
        return await self._api_post("signage/alert", body)

    async def async_signage_clear(self, targets: str = "all") -> dict[str, Any]:
        """Clear active Digital Signage overlay on target receivers."""
        return await self._api_post("signage/clear", {"targets": targets or "all"})

    async def async_signage_alpha(self, targets: str = "all", alpha: int = 31) -> dict[str, Any]:
        """Adjust global Digital Signage overlay alpha (0..31)."""
        clamped = max(0, min(31, int(alpha)))
        return await self._api_post("signage/alpha", {"targets": targets or "all", "alpha": clamped})

    async def async_dante_subscribe(
        self,
        rx_device: str,
        *,
        specs: str | None = None,
        rx_channel: str | int = "1",
        tx_device: str = "",
        tx_channel: str = "",
    ) -> dict[str, Any]:
        """Route one or multiple Dante audio/video subscriptions on an RX device."""
        body: dict[str, Any] = {"rx_device": rx_device}
        if specs:
            body["specs"] = specs
        else:
            body["rx_channel"] = str(rx_channel)
            body["tx_device"] = tx_device
            body["tx_channel"] = tx_channel
        return await self._api_post("audio/dante/subscribe", body)

    async def async_dante_set_device_name(self, device: str, new_name: str) -> dict[str, Any]:
        """Rename a Dante device via ARC / DDM."""
        return await self._api_post("audio/dante/device-name", {"device": device, "new_name": new_name})

    async def async_dante_set_channel_name(
        self, device: str, ch_type: str, channel: int, new_name: str
    ) -> dict[str, Any]:
        """Rename a Dante TX/RX channel."""
        return await self._api_post(
            "audio/dante/channel-name",
            {"device": device, "type": ch_type, "channel": str(channel), "new_name": new_name},
        )

    async def async_yamaha_fader(self, family: str, ch: str | int, level: float) -> dict[str, Any]:
        """Set Yamaha DM/TF mixer channel fader level."""
        return await self._api_post("audio/yamaha/fader", {"family": family, "ch": str(ch), "level": str(level)})

    async def async_yamaha_mute(self, family: str, ch: str | int, mute: bool) -> dict[str, Any]:
        """Mute/unmute Yamaha DM/TF mixer channel."""
        return await self._api_post(
            "audio/yamaha/mute", {"family": family, "ch": str(ch), "mute": "on" if mute else "off"}
        )

    async def async_bose_gain(self, module: str, idx: str | int, value: float) -> dict[str, Any]:
        """Set Bose ControlSpace gain."""
        return await self._api_post("audio/bose/gain", {"module": module, "index": str(idx), "value": str(value)})

    async def async_bose_mute(self, module: str, idx: str | int, mute: bool) -> dict[str, Any]:
        """Set Bose ControlSpace mute state."""
        return await self._api_post("audio/bose/mute", {"module": module, "index": str(idx), "mute": "on" if mute else "off"})

    async def async_bose_preset(self, preset: str) -> dict[str, Any]:
        """Recall Bose ControlSpace preset."""
        return await self._api_post("audio/bose/preset", {"preset": preset})

    async def async_get_http_audio_status(self) -> dict[str, Any]:
        """Fetch aggregated TX HTTP audio stream status from Master (best-effort)."""
        try:
            res = await self._api_get("audio/http-stream/status")
        except AavaraClientError:
            return {}
        data = res.get("data")
        return data if isinstance(data, dict) else {}

    async def async_control_http_audio(
        self,
        target_ip: str,
        action: str,
        max_clients: int | None = None,
    ) -> dict[str, Any]:
        """Control TX HTTP audio stream (`on`, `off`, `set_max_clients`, `clear_trip`, `reboot`)."""
        body: dict[str, Any] = {"target_ip": target_ip, "action": action}
        if max_clients is not None:
            body["max_clients"] = int(max_clients)
        return await self._api_post("audio/http-stream/control", body)

    def get_tx_audio_pcm_url(self, tx_ip: str, audio_port: int = DEFAULT_AUDIO_PORT) -> str:
        """Build the direct TX Port 8082 HTTP PCM stream URL."""
        return f"http://{quote(tx_ip, safe='.')}:{int(audio_port)}/pcm"

    def get_mjpeg_stream_url(self, node_ip: str, *, high_res: bool = False) -> str:
        """Build the MJPEG live stream URL for a TX or RX node."""
        base = f"http://{quote(node_ip, safe='.')}:{self.mjpeg_port}/?action=stream"
        if high_res:
            return f"{base}&w=1280&h=720&fps=20&bw=12000&q=85"
        return f"{base}&w=640&h=360&fps=15&bw=4000&q=80"

    async def async_restart_node_mjpeg(self, node_ip: str) -> bool:
        """Restart a stuck AST1530 node's `mjpg_streamer` (direct first, Master relay fallback)."""
        if not node_ip:
            return False
        now = time.monotonic()
        last = self._mjpeg_last_restart.get(node_ip, 0.0)
        if last > 0.0 and (now - last) < MJPEG_RESTART_COOLDOWN_SECONDS:
            return False
        self._mjpeg_last_restart[node_ip] = now

        targets = (
            (f"http://{quote(node_ip, safe='.')}/cgi-bin/mjpeg_restart.cgi", 8.0),
            (f"{self.base_url}/cgi-bin/mjpeg_restart.cgi?target_ip={quote(node_ip, safe='.')}", 9.0),
        )
        for url, tsec in targets:
            try:
                async with self._session.get(url, timeout=aiohttp.ClientTimeout(total=tsec)) as resp:
                    if resp.status == 200:
                        _LOGGER.info("Auto-restarted stuck mjpg_streamer on %s via %s", node_ip, url)
                        await asyncio.sleep(1.2)
                        return True
            except (aiohttp.ClientError, asyncio.TimeoutError):
                continue
        return False

    async def record_mjpeg_failure_and_maybe_heal(self, node_ip: str) -> bool:
        """Track MJPEG failures per node and trigger auto-restart after threshold."""
        if not node_ip:
            return False
        cnt = self._mjpeg_fail_counts.get(node_ip, 0) + 1
        self._mjpeg_fail_counts[node_ip] = cnt
        if cnt < MJPEG_AUTO_RESTART_FAILURES:
            return False
        restarted = await self.async_restart_node_mjpeg(node_ip)
        if restarted:
            self._mjpeg_fail_counts[node_ip] = 0
        return restarted

    async def _fetch_snapshot_once(self, base: str, timeout: aiohttp.ClientTimeout) -> bytes | None:
        for url in (f"{base}/?action=snapshot&w=480&h=270&q=80", f"{base}/?action=snapshot"):
            try:
                async with self._session.get(url, timeout=timeout) as resp:
                    if resp.status != 200:
                        continue
                    data = await resp.read()
                    if data and data.startswith(b"\xff\xd8"):
                        return data
            except (aiohttp.ClientError, asyncio.TimeoutError):
                continue
        return None

    def is_mjpeg_degraded(self, node_ip: str) -> bool:
        """Return True while a node's own `:8080` MJPEG endpoint is known to be failing."""
        if not node_ip:
            return False
        return time.monotonic() < self._mjpeg_degraded_until.get(node_ip, 0.0)

    async def async_get_snapshot(self, node_ip: str) -> bytes | None:
        """Fetch node snapshot JPEG with 3-tier fallback, box auto-restart, and stale cushion."""
        now = time.monotonic()
        cached = self._snapshot_cache.get(node_ip)
        if cached and (now - cached[0]) < SNAPSHOT_CACHE_SECONDS:
            return cached[1]

        base = f"http://{quote(node_ip, safe='.')}:{self.mjpeg_port}"
        timeout = aiohttp.ClientTimeout(total=2.5)

        # Tiers 1 & 2: scaled snapshot -> bare snapshot
        data = await self._fetch_snapshot_once(base, timeout)
        if data:
            self._mjpeg_fail_counts[node_ip] = 0
            self._mjpeg_degraded_until.pop(node_ip, None)
            self._snapshot_cache[node_ip] = (time.monotonic(), data)
            return data

        # Tier 3: grab one JPEG frame from MJPEG stream endpoint
        stream_url = f"{base}/?action=stream&w=480&h=270&fps=5&q=75"
        try:
            async with self._session.get(stream_url, timeout=timeout) as resp:
                if resp.status == 200:
                    frame = await _extract_first_jpeg_frame(resp)
                    if frame and frame.startswith(b"\xff\xd8"):
                        self._mjpeg_fail_counts[node_ip] = 0
                        self._mjpeg_degraded_until.pop(node_ip, None)
                        self._snapshot_cache[node_ip] = (time.monotonic(), frame)
                        return frame
        except (aiohttp.ClientError, asyncio.TimeoutError):
            pass

        # Tier 4: auto-restart stuck AST1530 `mjpg_streamer` after consecutive failures
        if await self.record_mjpeg_failure_and_maybe_heal(node_ip):
            recovered = await self._fetch_snapshot_once(base, timeout)
            if recovered:
                self._mjpeg_degraded_until.pop(node_ip, None)
                self._snapshot_cache[node_ip] = (time.monotonic(), recovered)
                return recovered

        self._mjpeg_degraded_until[node_ip] = time.monotonic() + 120.0

        # Tier 5: transient stale-frame cushion during channel switching
        if cached and (time.monotonic() - cached[0]) <= SNAPSHOT_STALE_FALLBACK_SECONDS:
            return cached[1]
        return None


class AavaraTcpPushClient:
    """Persistent TCP Port 5800 subscriber with keepalive and exponential reconnect backoff."""

    def __init__(
        self,
        host: str,
        port: int = DEFAULT_TCP_PORT,
        on_event: Callable[[str], Awaitable[None]] | None = None,
        on_connection_change: Callable[[bool], None] | None = None,
    ) -> None:
        self.host = host
        self.port = port
        self._on_event = on_event
        self._on_connection_change = on_connection_change
        self._stop_event = asyncio.Event()
        self._task: asyncio.Task[None] | None = None
        self.connected = False

    def start(self, loop: asyncio.AbstractEventLoop) -> None:
        """Start background listener task."""
        if self._task and not self._task.done():
            return
        self._stop_event.clear()
        self._task = loop.create_task(self._run_loop(), name=f"aavara_tcp_{self.host}")

    async def stop(self) -> None:
        """Stop listener task and close active socket."""
        self._stop_event.set()
        if self._task:
            self._task.cancel()
            try:
                await self._task
            except asyncio.CancelledError:
                pass
            self._task = None
        self._set_connected(False)

    def _set_connected(self, state: bool) -> None:
        if self.connected != state:
            self.connected = state
            if self._on_connection_change:
                self._on_connection_change(state)

    async def _run_loop(self) -> None:
        backoff = TCP_RECONNECT_MIN
        while not self._stop_event.is_set():
            writer: asyncio.StreamWriter | None = None
            try:
                reader, writer = await asyncio.wait_for(
                    asyncio.open_connection(self.host, self.port),
                    timeout=5.0,
                )
                self._set_connected(True)
                backoff = TCP_RECONNECT_MIN
                _LOGGER.debug("Connected to Aavara TCP push server %s:%s", self.host, self.port)

                while not self._stop_event.is_set():
                    try:
                        raw = await asyncio.wait_for(reader.readline(), timeout=TCP_KEEPALIVE_INTERVAL)
                    except asyncio.TimeoutError:
                        # Periodic heartbeat keepalive to detect silent NAT/switch drops
                        writer.write(b"PING\r\n")
                        await asyncio.wait_for(writer.drain(), timeout=5.0)
                        continue

                    if not raw:
                        break
                    line = raw.decode("utf-8", errors="ignore").strip()
                    if not line:
                        continue
                    if line.upper().startswith("EVT ") and self._on_event:
                        await self._on_event(line)
            except asyncio.CancelledError:
                raise
            except Exception as err:
                _LOGGER.debug("TCP 5800 push connection error (%s:%s): %s", self.host, self.port, err)
            finally:
                self._set_connected(False)
                if writer is not None:
                    writer.close()
                    try:
                        await asyncio.wait_for(writer.wait_closed(), timeout=2.0)
                    except Exception:
                        pass

            if self._stop_event.is_set():
                break
            try:
                await asyncio.wait_for(self._stop_event.wait(), timeout=backoff)
            except asyncio.TimeoutError:
                pass
            backoff = min(backoff * 2, TCP_RECONNECT_MAX)
