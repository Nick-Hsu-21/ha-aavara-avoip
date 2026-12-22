"""Home Assistant Follow-RX Audio Proxy (`TxAudioFeed`, `FollowAudioStream`, Dual-Token Views)."""

from __future__ import annotations

import asyncio
import base64
from collections.abc import Callable, Mapping
import contextlib
from dataclasses import dataclass
import hashlib
import hmac
import ipaddress
import logging
import time
from typing import Any
from urllib.parse import urlencode

import aiohttp
from aiohttp import web

from homeassistant.components.http import HomeAssistantView
from homeassistant.config_entries import ConfigEntry
from homeassistant.core import Event, HomeAssistant, callback

try:
    from homeassistant.helpers.network import get_url as ha_get_url
except ImportError:  # pragma: no cover - fallback for older/mocked HA cores
    ha_get_url = None  # type: ignore[assignment]

from .const import (
    AUDIO_CLIENT_WRITE_TIMEOUT,
    AUDIO_IDLE_REAP_SECONDS,
    AUDIO_PACEMAKER_INTERVAL,
    AUDIO_PACEMAKER_STALE_THRESHOLD,
    AUDIO_PCM_20MS_BYTES,
    AUDIO_STREAM_TOKEN_TTL,
    CONF_AUDIO_PORT,
    CONF_AUDIO_SIGN_SECRET,
    DEFAULT_AUDIO_PORT,
    MATRIX_SOURCE_DANTE,
)
from .coordinator import AavaraDataUpdateCoordinator, _normalize_dante_mac_pair
from .models import CoordinatorData, ReceiverNode, SenderNode

_LOGGER = logging.getLogger(__name__)

PROXY_HEADERS = (
    "x-forwarded-for",
    "forwarded",
    "cf-connecting-ip",
    "x-real-ip",
)

_SILENCE_20MS = b"\x00" * AUDIO_PCM_20MS_BYTES
_QUEUE_MAX_CHUNKS = 50


def _b64u_encode(raw: bytes) -> str:
    return base64.urlsafe_b64encode(raw).decode("ascii").rstrip("=")


def _b64u_decode(val: str) -> bytes:
    pad = "=" * (-len(val) % 4)
    return base64.urlsafe_b64decode(f"{val}{pad}".encode("ascii"))


def is_rfc1918_ip(raw_ip: str | None) -> bool:
    """Return True strictly for RFC1918 private IPv4 addresses (rejects loopback & WAN)."""
    if not raw_ip:
        return False
    candidate = raw_ip.strip()
    if "%" in candidate:
        candidate = candidate.split("%", 1)[0]
    try:
        ip_obj = ipaddress.ip_address(candidate)
    except ValueError:
        return False
    if isinstance(ip_obj, ipaddress.IPv6Address):
        if ip_obj.ipv4_mapped is None:
            return False
        ip_obj = ip_obj.ipv4_mapped
    if ip_obj.is_loopback or ip_obj.is_unspecified or ip_obj.is_multicast:
        return False
    return (
        ip_obj in ipaddress.IPv4Network("10.0.0.0/8")
        or ip_obj in ipaddress.IPv4Network("172.16.0.0/12")
        or ip_obj in ipaddress.IPv4Network("192.168.0.0/16")
    )


def has_reverse_proxy_headers(headers: Mapping[str, str]) -> bool:
    """Detect reverse-proxy forwarding headers so Token B cannot bypass RFC1918 checks."""
    if not headers:
        return False
    lowered = {str(k).lower(): str(v).strip() for k, v in headers.items()}
    return any(hdr in lowered and bool(lowered[hdr]) for hdr in PROXY_HEADERS)


def issue_token_a(
    secret: str,
    scope: str,
    ttl: int = AUDIO_STREAM_TOKEN_TTL,
    now: int | None = None,
) -> str:
    """Issue short-lived Token A for authenticated mobile WebView/4G playback."""
    cur = int(time.time()) if now is None else int(now)
    exp = cur + max(1, int(ttl))
    scope_b64 = _b64u_encode(scope.encode("utf-8"))
    msg = f"A:{exp}:{scope}".encode("utf-8")
    sig = hmac.new(secret.encode("utf-8"), msg, hashlib.sha256).digest()
    return f"A.{exp}.{scope_b64}.{_b64u_encode(sig)}"


def verify_token_a(
    secret: str,
    token: str,
    required_scope: str,
    now: int | None = None,
) -> bool:
    """Verify short-lived Token A HMAC signature, TTL, and scope."""
    if not secret or not token or not token.startswith("A."):
        return False
    parts = token.split(".")
    if len(parts) != 4:
        return False
    try:
        exp = int(parts[1])
        scope = _b64u_decode(parts[2]).decode("utf-8")
        given_sig = _b64u_decode(parts[3])
    except Exception:
        return False

    cur = int(time.time()) if now is None else int(now)
    if exp < cur:
        return False
    if scope != "*" and scope != required_scope:
        return False

    msg = f"A:{exp}:{scope}".encode("utf-8")
    expected_sig = hmac.new(secret.encode("utf-8"), msg, hashlib.sha256).digest()
    return hmac.compare_digest(given_sig, expected_sig)


def issue_token_b(secret: str, entry_id: str, scope: str) -> str:
    """Issue persistent HMAC signature Token B for RFC1918 LAN external speakers."""
    msg = f"B:{entry_id}:{scope}".encode("utf-8")
    sig = hmac.new(secret.encode("utf-8"), msg, hashlib.sha256).digest()
    return f"B.{_b64u_encode(sig)}"


def verify_token_b(
    secret: str,
    entry_id: str,
    token: str,
    required_scope: str,
    remote_ip: str | None,
    headers: Mapping[str, str],
) -> bool:
    """Verify Token B AND enforce strict RFC1918 + zero reverse-proxy header boundary."""
    if not secret or not token or not token.startswith("B."):
        return False
    if has_reverse_proxy_headers(headers):
        return False
    if not is_rfc1918_ip(remote_ip):
        return False
    parts = token.split(".", 1)
    if len(parts) != 2:
        return False
    try:
        given_sig = _b64u_decode(parts[1])
    except Exception:
        return False
    msg = f"B:{entry_id}:{required_scope}".encode("utf-8")
    expected_sig = hmac.new(secret.encode("utf-8"), msg, hashlib.sha256).digest()
    return hmac.compare_digest(given_sig, expected_sig)


def _is_unicast_ipv4(raw: str | None) -> bool:
    if not raw:
        return False
    try:
        ip_obj = ipaddress.ip_address(raw.strip())
    except ValueError:
        return False
    if not isinstance(ip_obj, ipaddress.IPv4Address):
        return False
    first = int(ip_obj.packed[0])
    return 1 <= first <= 223


def _normalize_channel_num(raw: str | None) -> int:
    if not raw:
        return 0
    s = raw.strip()
    if not s.isdigit():
        return 0
    n = int(s)
    return n if n > 0 else 0


@dataclass
class RxAudioTarget:
    """Resolved upstream TX target (or 3rd-party Dante degradation state) for an RX."""

    tx_ip: str | None
    tx_name: str = ""
    status: str = "ok"  # "ok" | "third_party_dante_source" | "no_tx"


def _match_sender_by_ref(data: CoordinatorData, ref: str | None) -> SenderNode | None:
    if not ref:
        return None
    cand = ref.strip()
    if not cand:
        return None
    if _is_unicast_ipv4(cand):
        for tx in data.senders.values():
            if tx.ip == cand:
                return tx
        return SenderNode(key=cand, name=cand, ip=cand, channel="0001")

    ch_num = _normalize_channel_num(cand)
    if ch_num > 0:
        for tx in data.senders.values():
            if _normalize_channel_num(tx.channel) == ch_num and tx.ip:
                return tx

    cand_lower = cand.lower()
    for tx in data.senders.values():
        if tx.name.lower() == cand_lower or tx.raw_name.lower() == cand_lower or tx.csv_name.lower() == cand_lower:
            if tx.ip:
                return tx
    return None


def _match_sender_from_dante_name(data: CoordinatorData, dante_tx_name: str) -> SenderNode | None:
    clean = dante_tx_name.split(":", 1)[0].strip()
    if not clean:
        return None

    ddev = data.dante_devices.get(clean)
    if ddev is None:
        clean_lower = clean.lower()
        for item in data.dante_devices.values():
            if item.name.lower() == clean_lower or item.id.lower() == clean_lower:
                ddev = item
                break

    if ddev is not None:
        if ddev.ip:
            for tx in data.senders.values():
                if tx.ip == ddev.ip:
                    return tx
        d_mac, d_hex = _normalize_dante_mac_pair(ddev.id)
        for tx in data.senders.values():
            if not tx.mac:
                continue
            tx_mac = "".join(ch for ch in tx.mac if ch.isalnum()).lower()
            if (d_mac and tx_mac == d_mac) or (d_hex and tx_mac in d_hex):
                return tx

    clean_lower = clean.lower()
    for tx in data.senders.values():
        if not tx.ip:
            continue
        if tx.name.lower() == clean_lower or tx.raw_name.lower() == clean_lower or tx.csv_name.lower() == clean_lower:
            return tx
        if tx.mac:
            mac6 = "".join(ch for ch in tx.mac if ch.isalnum()).lower()[-6:]
            if mac6 and mac6 in clean_lower:
                return tx
    return None


def resolve_rx_audio_target(
    data: CoordinatorData,
    rx: ReceiverNode,
    follow: str = "audio",
) -> RxAudioTarget:
    """Resolve upstream TX (or third_party_dante_source) for an RX and follow mode."""
    follow_mode = "video" if str(follow).lower() == "video" else "audio"

    if data.system.effective_matrix_mode == MATRIX_SOURCE_DANTE and rx.dante_device_name:
        if follow_mode == "audio":
            dante_tx = (rx.dante_subscribed_tx_audio or rx.dante_subscribed_tx or "").strip()
        else:
            dante_tx = (rx.dante_subscribed_tx or "").strip()

        if dante_tx:
            matched_tx = _match_sender_from_dante_name(data, dante_tx)
            if matched_tx and matched_tx.ip:
                return RxAudioTarget(tx_ip=matched_tx.ip, tx_name=matched_tx.name, status="ok")
            return RxAudioTarget(
                tx_ip=None,
                tx_name=dante_tx.split(":", 1)[0].strip(),
                status="third_party_dante_source",
            )

    candidates = (
        [rx.channel_video]
        if follow_mode == "video"
        else [rx.channel_audio, rx.channel_video]
    )
    for cand in candidates:
        matched = _match_sender_by_ref(data, cand)
        if matched and matched.ip:
            return RxAudioTarget(tx_ip=matched.ip, tx_name=matched.name, status="ok")

    return RxAudioTarget(tx_ip=None, tx_name="", status="no_tx")


def resolve_tx_by_any(data: CoordinatorData, tx_ref: str) -> SenderNode | None:
    """Find a SenderNode by key, IP, MAC, channel, or name."""
    if not tx_ref:
        return None
    q = tx_ref.strip()
    if q in data.senders:
        return data.senders[q]
    return _match_sender_by_ref(data, q)


def build_resample_filter(has_soxr: bool) -> str:
    """Return Hi-Fi `libsoxr` filter or universal Windowed-Sinc `swr` fallback."""
    if has_soxr:
        return "aresample=48000:resampler=soxr"
    return "aresample=48000:filter_size=64:cutoff=0.95"


async def probe_ffmpeg_soxr() -> bool:
    """Detect whether the local `ffmpeg` binary supports `resampler=soxr`."""
    try:
        proc = await asyncio.create_subprocess_exec(
            "ffmpeg",
            "-hide_banner",
            "-h",
            "filter=aresample",
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.DEVNULL,
        )
        stdout_data, _ = await asyncio.wait_for(proc.communicate(), timeout=5.0)
        return b"soxr" in (stdout_data or b"").lower()
    except Exception as err:
        _LOGGER.debug("FFmpeg soxr probe failed (using swr fallback): %s", err)
        return False


def _push_queue_drop_oldest(q: asyncio.Queue[bytes | None], payload: bytes | None) -> None:
    if payload is None:
        while q.full():
            try:
                q.get_nowait()
            except asyncio.QueueEmpty:
                break
        with contextlib.suppress(asyncio.QueueFull):
            q.put_nowait(None)
        return
    while q.full():
        try:
            q.get_nowait()
        except asyncio.QueueEmpty:
            break
    with contextlib.suppress(asyncio.QueueFull):
        q.put_nowait(payload)


async def _terminate_subprocess(proc: asyncio.subprocess.Process | None) -> None:
    if proc is None:
        return
    if proc.stdin is not None:
        with contextlib.suppress(Exception):
            proc.stdin.close()
    if proc.returncode is not None:
        return
    with contextlib.suppress(ProcessLookupError):
        proc.terminate()
    try:
        await asyncio.wait_for(proc.wait(), timeout=1.5)
    except asyncio.TimeoutError:
        with contextlib.suppress(ProcessLookupError):
            proc.kill()
        with contextlib.suppress(Exception):
            await asyncio.wait_for(proc.wait(), timeout=1.5)


class TxAudioFeed:
    """Maintains a single upstream HTTP `:8082/pcm` connection per TX and fans out 48 kHz S16_LE PCM."""

    def __init__(
        self,
        session: aiohttp.ClientSession,
        tx_ip: str,
        *,
        audio_port: int = DEFAULT_AUDIO_PORT,
        has_soxr: bool = True,
        idle_reap_seconds: float = AUDIO_IDLE_REAP_SECONDS,
        on_reaped: Callable[[str], None] | None = None,
    ) -> None:
        self.session = session
        self.tx_ip = tx_ip
        self.audio_port = int(audio_port)
        self.has_soxr = has_soxr
        self.idle_reap_seconds = float(idle_reap_seconds)
        self._on_reaped = on_reaped

        self._subscribers: set[asyncio.Queue[bytes]] = set()
        self._stop_event = asyncio.Event()
        self._task: asyncio.Task[None] | None = None
        self._idle_task: asyncio.Task[None] | None = None
        self._resampler_proc: asyncio.subprocess.Process | None = None
        self._resampler_reader: asyncio.Task[None] | None = None

    def subscribe(self) -> asyncio.Queue[bytes]:
        if self._idle_task is not None and not self._idle_task.done():
            self._idle_task.cancel()
            self._idle_task = None
        q: asyncio.Queue[bytes] = asyncio.Queue(maxsize=_QUEUE_MAX_CHUNKS)
        self._subscribers.add(q)
        if self._task is None or self._task.done():
            self._stop_event.clear()
            self._task = asyncio.create_task(self._run_loop(), name=f"aavara_tx_feed_{self.tx_ip}")
        return q

    def unsubscribe(self, q: asyncio.Queue[bytes]) -> None:
        self._subscribers.discard(q)
        if not self._subscribers and not self._stop_event.is_set():
            if self._idle_task is None or self._idle_task.done():
                self._idle_task = asyncio.create_task(self._idle_reap(), name=f"aavara_tx_reap_{self.tx_ip}")

    async def _idle_reap(self) -> None:
        try:
            await asyncio.sleep(self.idle_reap_seconds)
            if not self._subscribers:
                await self.async_close()
                if self._on_reaped:
                    self._on_reaped(self.tx_ip)
        except asyncio.CancelledError:
            pass

    async def async_close(self) -> None:
        self._stop_event.set()
        if self._idle_task and not self._idle_task.done():
            self._idle_task.cancel()
            with contextlib.suppress(asyncio.CancelledError):
                await self._idle_task
            self._idle_task = None
        if self._task and not self._task.done():
            self._task.cancel()
            with contextlib.suppress(asyncio.CancelledError):
                await self._task
            self._task = None
        await self._stop_resampler()

    def _emit_48k_bytes(self, aligned_data: bytes, remainder: bytearray) -> bytearray:
        if remainder:
            buf = bytes(remainder) + aligned_data
            remainder.clear()
        else:
            buf = aligned_data

        usable = len(buf) & ~3
        if usable < len(buf):
            remainder.extend(buf[usable:])
        if usable == 0:
            return remainder

        offset = 0
        while offset < usable:
            end = min(offset + AUDIO_PCM_20MS_BYTES, usable)
            chunk = buf[offset:end]
            for q in list(self._subscribers):
                while q.full():
                    try:
                        q.get_nowait()
                    except asyncio.QueueEmpty:
                        break
                with contextlib.suppress(asyncio.QueueFull):
                    q.put_nowait(chunk)
            offset = end
        return remainder

    async def _start_resampler(self) -> None:
        if self._resampler_proc is not None and self._resampler_proc.returncode is None:
            return
        filt = build_resample_filter(self.has_soxr)
        proc = await asyncio.create_subprocess_exec(
            "ffmpeg",
            "-loglevel",
            "error",
            "-nostats",
            "-f",
            "s16le",
            "-ar",
            "44100",
            "-ac",
            "2",
            "-i",
            "pipe:0",
            "-af",
            filt,
            "-f",
            "s16le",
            "-ar",
            "48000",
            "-ac",
            "2",
            "-flush_packets",
            "1",
            "pipe:1",
            stdin=asyncio.subprocess.PIPE,
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.DEVNULL,
        )
        self._resampler_proc = proc
        self._resampler_reader = asyncio.create_task(
            self._read_resampler_stdout(proc),
            name=f"aavara_resampler_out_{self.tx_ip}",
        )

    async def _read_resampler_stdout(self, proc: asyncio.subprocess.Process) -> None:
        rem = bytearray()
        try:
            assert proc.stdout is not None
            while not self._stop_event.is_set():
                data = await proc.stdout.read(AUDIO_PCM_20MS_BYTES)
                if not data:
                    break
                self._emit_48k_bytes(data, rem)
        except asyncio.CancelledError:
            raise
        except Exception as err:
            _LOGGER.debug("Resampler stdout closed (%s): %s", self.tx_ip, err)

    async def _stop_resampler(self) -> None:
        proc = self._resampler_proc
        self._resampler_proc = None
        reader = self._resampler_reader
        self._resampler_reader = None
        await _terminate_subprocess(proc)
        if reader and not reader.done():
            reader.cancel()
            with contextlib.suppress(asyncio.CancelledError):
                await reader

    async def _run_loop(self) -> None:
        url = f"http://{self.tx_ip}:{self.audio_port}/pcm"
        # Explicit total=None prevents aiohttp default 300s stream timeout
        timeout = aiohttp.ClientTimeout(total=None, sock_connect=5, sock_read=10)
        backoff = 0.5
        while not self._stop_event.is_set() and self._subscribers:
            try:
                async with self.session.get(url, timeout=timeout) as resp:
                    if resp.status != 200:
                        _LOGGER.debug("TX audio %s HTTP %s", url, resp.status)
                        await asyncio.sleep(min(backoff, 3.0))
                        backoff = min(backoff * 2, 3.0)
                        continue
                    backoff = 0.5
                    rate_hdr = resp.headers.get("X-Audio-Rate", "48000")
                    try:
                        in_rate = int(rate_hdr)
                    except (TypeError, ValueError):
                        in_rate = 48000

                    direct_rem = bytearray()
                    resample_rem = bytearray()
                    if in_rate == 44100:
                        await self._start_resampler()
                    else:
                        await self._stop_resampler()

                    async for raw_chunk in resp.content.iter_chunked(AUDIO_PCM_20MS_BYTES):
                        if self._stop_event.is_set() or not self._subscribers:
                            break
                        if not raw_chunk:
                            continue
                        if in_rate == 44100:
                            buf = bytes(resample_rem) + raw_chunk
                            resample_rem.clear()
                            usable = len(buf) & ~3
                            if usable < len(buf):
                                resample_rem.extend(buf[usable:])
                            if usable > 0:
                                await self._start_resampler()
                                proc = self._resampler_proc
                                if proc is not None and proc.stdin is not None:
                                    proc.stdin.write(buf[:usable])
                                    await proc.stdin.drain()
                        else:
                            self._emit_48k_bytes(raw_chunk, direct_rem)
            except asyncio.CancelledError:
                raise
            except (aiohttp.ClientError, asyncio.TimeoutError, BrokenPipeError, OSError) as err:
                _LOGGER.debug("TX audio feed %s reconnecting: %s", self.tx_ip, err)
            finally:
                await self._stop_resampler()

            if self._stop_event.is_set() or not self._subscribers:
                break
            await asyncio.sleep(backoff)
            backoff = min(backoff * 2, 3.0)


class FollowAudioStream:
    """Continuous Follow-RX (or direct TX) stream with 20 ms silence Pacemaker and shared MP3 encoder."""

    def __init__(
        self,
        feed_getter: Callable[[str], TxAudioFeed],
        initial_target: RxAudioTarget,
        *,
        pacemaker_interval: float = AUDIO_PACEMAKER_INTERVAL,
        stale_threshold: float = AUDIO_PACEMAKER_STALE_THRESHOLD,
        on_idle: Callable[[], None] | None = None,
    ) -> None:
        self._feed_getter = feed_getter
        self._current_target = initial_target
        self._pacemaker_interval = float(pacemaker_interval)
        self._stale_threshold = float(stale_threshold)
        self._on_idle = on_idle

        self._pcm_clients: set[asyncio.Queue[bytes | None]] = set()
        self._mp3_clients: set[asyncio.Queue[bytes | None]] = set()

        self._upstream_feed: TxAudioFeed | None = None
        self._upstream_queue: asyncio.Queue[bytes] | None = None
        self._pump_task: asyncio.Task[None] | None = None

        self._mp3_proc: asyncio.subprocess.Process | None = None
        self._mp3_reader_task: asyncio.Task[None] | None = None

        self._stop_event = asyncio.Event()
        self._started = False
        self._last_live_ts = time.monotonic()

    @property
    def current_target(self) -> RxAudioTarget:
        return self._current_target

    def _ensure_started(self) -> None:
        if self._started and self._pump_task and not self._pump_task.done():
            return
        self._stop_event.clear()
        self._started = True
        self._attach_upstream(self._current_target)
        self._pump_task = asyncio.create_task(self._pacemaker_loop(), name="aavara_follow_pacemaker")

    def _attach_upstream(self, target: RxAudioTarget) -> None:
        self._detach_upstream()
        if target.status == "third_party_dante_source" or not target.tx_ip:
            return
        feed = self._feed_getter(target.tx_ip)
        self._upstream_feed = feed
        self._upstream_queue = feed.subscribe()

    def _detach_upstream(self) -> None:
        if self._upstream_feed is not None and self._upstream_queue is not None:
            self._upstream_feed.unsubscribe(self._upstream_queue)
        self._upstream_feed = None
        self._upstream_queue = None

    async def async_switch_target(self, new_target: RxAudioTarget) -> None:
        """Seamlessly switch upstream TX in-place without closing downstream clients or ffmpeg."""
        if (
            new_target.tx_ip == self._current_target.tx_ip
            and new_target.status == self._current_target.status
        ):
            return
        self._current_target = new_target
        if not self._started or self._stop_event.is_set():
            return
        self._attach_upstream(new_target)
        # Emit one 20 ms silence guard frame at switch boundary to avoid clicks
        await self._broadcast_pcm_frame(_SILENCE_20MS)
        self._last_live_ts = time.monotonic()

    def add_pcm_subscriber(self) -> asyncio.Queue[bytes | None]:
        q: asyncio.Queue[bytes | None] = asyncio.Queue(maxsize=_QUEUE_MAX_CHUNKS)
        self._pcm_clients.add(q)
        self._ensure_started()
        return q

    def remove_pcm_subscriber(self, q: asyncio.Queue[bytes | None]) -> None:
        self._pcm_clients.discard(q)
        self._check_empty()

    async def add_mp3_subscriber(self) -> asyncio.Queue[bytes | None]:
        q: asyncio.Queue[bytes | None] = asyncio.Queue(maxsize=_QUEUE_MAX_CHUNKS)
        self._mp3_clients.add(q)
        self._ensure_started()
        await self._ensure_mp3_encoder()
        return q

    async def remove_mp3_subscriber(self, q: asyncio.Queue[bytes | None]) -> None:
        self._mp3_clients.discard(q)
        if not self._mp3_clients:
            await self._stop_mp3_encoder()
        self._check_empty()

    def _check_empty(self) -> None:
        if not self._pcm_clients and not self._mp3_clients and not self._stop_event.is_set():
            if self._on_idle:
                self._on_idle()

    async def _ensure_mp3_encoder(self) -> None:
        if self._mp3_proc is not None and self._mp3_proc.returncode is None:
            return
        proc = await asyncio.create_subprocess_exec(
            "ffmpeg",
            "-loglevel",
            "error",
            "-nostats",
            "-f",
            "s16le",
            "-ar",
            "48000",
            "-ac",
            "2",
            "-i",
            "pipe:0",
            "-c:a",
            "libmp3lame",
            "-b:a",
            "160k",
            "-f",
            "mp3",
            "-flush_packets",
            "1",
            "pipe:1",
            stdin=asyncio.subprocess.PIPE,
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.DEVNULL,
        )
        self._mp3_proc = proc
        self._mp3_reader_task = asyncio.create_task(
            self._mp3_reader_loop(proc),
            name="aavara_mp3_fanout",
        )

    async def _mp3_reader_loop(self, proc: asyncio.subprocess.Process) -> None:
        try:
            assert proc.stdout is not None
            while not self._stop_event.is_set() and self._mp3_clients:
                data = await proc.stdout.read(4096)
                if not data:
                    break
                for q in list(self._mp3_clients):
                    _push_queue_drop_oldest(q, data)
        except asyncio.CancelledError:
            raise
        except Exception as err:
            _LOGGER.debug("MP3 reader ended: %s", err)

    async def _stop_mp3_encoder(self) -> None:
        proc = self._mp3_proc
        self._mp3_proc = None
        reader = self._mp3_reader_task
        self._mp3_reader_task = None
        await _terminate_subprocess(proc)
        if reader and not reader.done():
            reader.cancel()
            with contextlib.suppress(asyncio.CancelledError):
                await reader

    async def _broadcast_pcm_frame(self, frame: bytes) -> None:
        for q in list(self._pcm_clients):
            _push_queue_drop_oldest(q, frame)
        if self._mp3_clients:
            if self._mp3_proc is None or self._mp3_proc.returncode is not None:
                with contextlib.suppress(Exception):
                    await self._ensure_mp3_encoder()
            proc = self._mp3_proc
            if proc is not None and proc.stdin is not None and proc.returncode is None:
                try:
                    proc.stdin.write(frame)
                    await proc.stdin.drain()
                except (BrokenPipeError, ConnectionResetError, OSError):
                    await self._stop_mp3_encoder()

    async def _pacemaker_loop(self) -> None:
        self._last_live_ts = time.monotonic()
        last_pace_ts = self._last_live_ts
        try:
            while not self._stop_event.is_set():
                uq = self._upstream_queue
                got_live = False
                if uq is not None:
                    try:
                        chunk = await asyncio.wait_for(uq.get(), timeout=self._pacemaker_interval)
                        self._last_live_ts = time.monotonic()
                        last_pace_ts = self._last_live_ts
                        got_live = True
                        await self._broadcast_pcm_frame(chunk)
                    except asyncio.TimeoutError:
                        pass
                else:
                    await asyncio.sleep(self._pacemaker_interval)

                if not got_live and not self._stop_event.is_set():
                    now = time.monotonic()
                    if (now - self._last_live_ts) >= self._stale_threshold and (now - last_pace_ts) >= self._pacemaker_interval * 0.9:
                        last_pace_ts = now
                        await self._broadcast_pcm_frame(_SILENCE_20MS)
        except asyncio.CancelledError:
            raise

    async def async_close(self) -> None:
        self._stop_event.set()
        self._started = False
        self._detach_upstream()
        if self._pump_task and not self._pump_task.done():
            self._pump_task.cancel()
            with contextlib.suppress(asyncio.CancelledError):
                await self._pump_task
            self._pump_task = None
        await self._stop_mp3_encoder()
        for q in list(self._pcm_clients):
            _push_queue_drop_oldest(q, None)
        for q in list(self._mp3_clients):
            _push_queue_drop_oldest(q, None)


class AavaraAudioProxyManager:
    """Manages shared `TxAudioFeed`s, `FollowAudioStream`s, dual tokens, and lifecycle shutdown."""

    def __init__(self, hass: HomeAssistant) -> None:
        self.hass = hass
        self.coordinators: dict[str, AavaraDataUpdateCoordinator] = {}
        self._unsub_listeners: dict[str, Callable[[], None]] = {}
        self._tx_feeds: dict[str, TxAudioFeed] = {}
        self._streams: dict[tuple[str, str, str, str], FollowAudioStream] = {}
        self.has_soxr: bool | None = None
        self._probe_lock = asyncio.Lock()

    async def async_ensure_probed(self) -> bool:
        if self.has_soxr is not None:
            return self.has_soxr
        async with self._probe_lock:
            if self.has_soxr is None:
                self.has_soxr = await probe_ffmpeg_soxr()
        return self.has_soxr

    def register_coordinator(self, entry_id: str, coordinator: AavaraDataUpdateCoordinator) -> None:
        self.unregister_coordinator_sync(entry_id)
        self.coordinators[entry_id] = coordinator

        @callback
        def _on_coord_update() -> None:
            self.hass.async_create_task(self._async_reconcile_entry(entry_id))

        self._unsub_listeners[entry_id] = coordinator.async_add_listener(_on_coord_update)

    def unregister_coordinator_sync(self, entry_id: str) -> None:
        unsub = self._unsub_listeners.pop(entry_id, None)
        if callable(unsub):
            with contextlib.suppress(Exception):
                unsub()
        self.coordinators.pop(entry_id, None)

    async def async_unregister_entry(self, entry_id: str) -> None:
        self.unregister_coordinator_sync(entry_id)
        to_close = [k for k in self._streams if k[0] == entry_id]
        for key in to_close:
            stream = self._streams.pop(key, None)
            if stream is not None:
                await stream.async_close()

    async def async_shutdown(self, _event: Event | None = None) -> None:
        """Close all client streams and terminate all ffmpeg subprocesses cleanly on HA stop."""
        streams = list(self._streams.values())
        self._streams.clear()
        for stream in streams:
            await stream.async_close()
        feeds = list(self._tx_feeds.values())
        self._tx_feeds.clear()
        for feed in feeds:
            await feed.async_close()

    async def _async_reconcile_entry(self, entry_id: str) -> None:
        coord = self.coordinators.get(entry_id)
        if coord is None:
            return
        for stream_key, stream in list(self._streams.items()):
            s_entry_id, kind, target_key, follow_mode = stream_key
            if s_entry_id != entry_id:
                continue
            if kind == "rx":
                rx = coord.data.resolve_receiver_by_any(target_key)
                if rx is None:
                    new_target = RxAudioTarget(tx_ip=None, tx_name="", status="no_tx")
                else:
                    new_target = resolve_rx_audio_target(coord.data, rx, follow=follow_mode)
                await stream.async_switch_target(new_target)

    def _get_entry_audio_port(self, entry: ConfigEntry) -> int:
        return int(entry.options.get(CONF_AUDIO_PORT, DEFAULT_AUDIO_PORT))

    def _get_entry_secret(self, entry: ConfigEntry) -> str:
        return str(entry.data.get(CONF_AUDIO_SIGN_SECRET) or "")

    def get_or_create_tx_feed(self, tx_ip: str, session: aiohttp.ClientSession, audio_port: int) -> TxAudioFeed:
        feed = self._tx_feeds.get(tx_ip)
        if feed is None:
            def _on_reap(ip: str) -> None:
                if self._tx_feeds.get(ip) is feed:
                    self._tx_feeds.pop(ip, None)

            feed = TxAudioFeed(
                session=session,
                tx_ip=tx_ip,
                audio_port=audio_port,
                has_soxr=bool(self.has_soxr) if self.has_soxr is not None else True,
                on_reaped=_on_reap,
            )
            self._tx_feeds[tx_ip] = feed
        return feed

    def resolve_coordinator_for_rx(
        self,
        rx_key: str,
        entry_id: str | None = None,
    ) -> tuple[str, AavaraDataUpdateCoordinator, ReceiverNode] | None:
        items = (
            [(entry_id, self.coordinators[entry_id])]
            if entry_id and entry_id in self.coordinators
            else list(self.coordinators.items())
        )
        for eid, coord in items:
            rx = coord.data.resolve_receiver_by_any(rx_key)
            if rx is not None:
                return eid, coord, rx
        return None

    def resolve_coordinator_for_tx(
        self,
        tx_key: str,
        entry_id: str | None = None,
    ) -> tuple[str, AavaraDataUpdateCoordinator, SenderNode] | None:
        items = (
            [(entry_id, self.coordinators[entry_id])]
            if entry_id and entry_id in self.coordinators
            else list(self.coordinators.items())
        )
        for eid, coord in items:
            tx = resolve_tx_by_any(coord.data, tx_key)
            if tx is not None:
                return eid, coord, tx
        return None

    async def async_get_or_create_rx_stream(
        self,
        entry_id: str,
        coord: AavaraDataUpdateCoordinator,
        rx_key: str,
        follow_mode: str,
    ) -> FollowAudioStream:
        await self.async_ensure_probed()
        stream_key = (entry_id, "rx", rx_key, follow_mode)
        stream = self._streams.get(stream_key)
        if stream is None:
            rx = coord.data.resolve_receiver_by_any(rx_key)
            target = resolve_rx_audio_target(coord.data, rx, follow=follow_mode) if rx else RxAudioTarget(None, "", "no_tx")
            session = coord.client._session
            audio_port = self._get_entry_audio_port(coord.entry)

            def _on_idle() -> None:
                cur = self._streams.get(stream_key)
                if cur is stream:
                    self._streams.pop(stream_key, None)
                    self.hass.async_create_task(stream.async_close())

            stream = FollowAudioStream(
                feed_getter=lambda ip: self.get_or_create_tx_feed(ip, session, audio_port),
                initial_target=target,
                on_idle=_on_idle,
            )
            self._streams[stream_key] = stream
        return stream

    async def async_get_or_create_tx_stream(
        self,
        entry_id: str,
        coord: AavaraDataUpdateCoordinator,
        tx: SenderNode,
    ) -> FollowAudioStream:
        await self.async_ensure_probed()
        stream_key = (entry_id, "tx", tx.key, "direct")
        stream = self._streams.get(stream_key)
        if stream is None:
            target = RxAudioTarget(tx_ip=tx.ip, tx_name=tx.name, status="ok" if tx.ip else "no_tx")
            session = coord.client._session
            audio_port = self._get_entry_audio_port(coord.entry)

            def _on_idle() -> None:
                cur = self._streams.get(stream_key)
                if cur is stream:
                    self._streams.pop(stream_key, None)
                    self.hass.async_create_task(stream.async_close())

            stream = FollowAudioStream(
                feed_getter=lambda ip: self.get_or_create_tx_feed(ip, session, audio_port),
                initial_target=target,
                on_idle=_on_idle,
            )
            self._streams[stream_key] = stream
        return stream

    def issue_mobile_token_a(
        self,
        scope: str,
        entry_id: str | None = None,
        now: int | None = None,
    ) -> str | None:
        if entry_id and entry_id in self.coordinators:
            secret = self._get_entry_secret(self.coordinators[entry_id].entry)
            return issue_token_a(secret, scope, now=now) if secret else None
        for coord in self.coordinators.values():
            secret = self._get_entry_secret(coord.entry)
            if secret:
                return issue_token_a(secret, scope, now=now)
        return None

    def authorize_request(
        self,
        request: web.Request,
        required_scope: str,
        *,
        entry_id: str | None = None,
        now: int | None = None,
    ) -> bool:
        """Authorize HA authenticated users, Token A (incl. 4G/proxy), or Token B (strict RFC1918)."""
        if request.get("hass_user") is not None:
            return True

        token = (request.query.get("token") or "").strip()
        if not token:
            return False

        coords = (
            [(entry_id, self.coordinators[entry_id])]
            if entry_id and entry_id in self.coordinators
            else list(self.coordinators.items())
        )

        if token.startswith("A."):
            return any(
                verify_token_a(self._get_entry_secret(c.entry), token, required_scope, now=now)
                for _, c in coords
            )

        if token.startswith("B."):
            return any(
                verify_token_b(
                    self._get_entry_secret(c.entry),
                    eid,
                    token,
                    required_scope,
                    request.remote,
                    request.headers,
                )
                for eid, c in coords
            )

        return False

    def build_follow_mp3_url(
        self,
        entry: ConfigEntry,
        rx_key: str,
        *,
        follow: str = "audio",
    ) -> str | None:
        """Build RFC1918 internal LAN `.mp3` URL signed with persistent Token B."""
        secret = self._get_entry_secret(entry)
        if not secret:
            return None
        follow_norm = "video" if str(follow).lower() == "video" else "audio"
        scope = f"rx:{rx_key}"
        token = issue_token_b(secret, entry.entry_id, scope)
        query = urlencode({"follow": follow_norm, "token": token})
        path = f"/api/aavara_avoip/audio/rx/{rx_key}.mp3?{query}"

        if ha_get_url is not None:
            try:
                base = ha_get_url(self.hass, allow_external=False, prefer_external=False)
                if base:
                    return f"{base.rstrip('/')}{path}"
            except Exception:
                pass
        return path


def _mp3_headers(target_name: str = "") -> dict[str, str]:
    icy = f"Aavara Follow-RX ({target_name})" if target_name else "Aavara Follow-RX"
    return {
        "Content-Type": "audio/mpeg",
        "Accept-Ranges": "none",
        "Cache-Control": "no-store",
        "icy-name": icy,
    }


def _get_manager(request: web.Request) -> AavaraAudioProxyManager | None:
    hass: HomeAssistant = request.app["hass"]
    from .const import AUDIO_PROXY_MANAGER_KEY

    return hass.data.get(AUDIO_PROXY_MANAGER_KEY)


async def _stream_pcm_response(
    request: web.Request,
    stream: FollowAudioStream,
) -> web.StreamResponse:
    resp = web.StreamResponse(
        status=200,
        headers={
            "Content-Type": "application/octet-stream",
            "X-Audio-Rate": "48000",
            "X-Audio-Channels": "2",
            "X-Audio-Format": "s16le",
            "X-Audio-Target-Status": stream.current_target.status,
            "Cache-Control": "no-store",
        },
    )
    await resp.prepare(request)
    q = stream.add_pcm_subscriber()
    try:
        while True:
            chunk = await q.get()
            if chunk is None:
                break
            try:
                await asyncio.wait_for(resp.write(chunk), timeout=AUDIO_CLIENT_WRITE_TIMEOUT)
            except (asyncio.TimeoutError, ConnectionError, RuntimeError):
                break
    except asyncio.CancelledError:
        pass
    finally:
        stream.remove_pcm_subscriber(q)
    return resp


async def _stream_mp3_response(
    request: web.Request,
    stream: FollowAudioStream,
    label: str,
) -> web.StreamResponse:
    resp = web.StreamResponse(status=200, headers=_mp3_headers(label))
    await resp.prepare(request)
    q = await stream.add_mp3_subscriber()
    try:
        while True:
            chunk = await q.get()
            if chunk is None:
                break
            try:
                await asyncio.wait_for(resp.write(chunk), timeout=AUDIO_CLIENT_WRITE_TIMEOUT)
            except (asyncio.TimeoutError, ConnectionError, RuntimeError):
                break
    except asyncio.CancelledError:
        pass
    finally:
        await stream.remove_mp3_subscriber(q)
    return resp


class AavaraAudioTokenView(HomeAssistantView):
    """Issue short-lived Token A for authenticated mobile HTML5 `<audio>` fallback."""

    url = "/api/aavara_avoip/audio/stream_token"
    name = "api:aavara_avoip:audio_stream_token"
    requires_auth = True

    async def post(self, request: web.Request) -> web.Response:
        mgr = _get_manager(request)
        if mgr is None:
            return web.json_response({"error": "Audio proxy unavailable"}, status=503)

        body: dict[str, Any] = {}
        with contextlib.suppress(Exception):
            body = await request.json()
        rx_key = str(body.get("rx_key") or request.query.get("rx_key") or "").strip()
        tx_key = str(body.get("tx_key") or request.query.get("tx_key") or "").strip()
        entry_id = body.get("entry_id") or request.query.get("entry_id")

        if rx_key:
            scope = f"rx:{rx_key}"
        elif tx_key:
            scope = f"tx:{tx_key}"
        else:
            scope = "*"

        token = mgr.issue_mobile_token_a(scope, entry_id=entry_id)
        if not token:
            return web.json_response({"error": "Signing secret unavailable"}, status=503)
        return web.json_response({"token": token, "expires_in": AUDIO_STREAM_TOKEN_TTL, "scope": scope})


class AavaraRxAudioPcmView(HomeAssistantView):
    """Authenticated low-latency 48 kHz S16_LE Follow-RX PCM stream for mobile Web Audio."""

    url = "/api/aavara_avoip/audio/rx/{rx_key}.pcm"
    name = "api:aavara_avoip:audio_rx_pcm"
    requires_auth = True

    async def get(self, request: web.Request, rx_key: str) -> web.StreamResponse:
        mgr = _get_manager(request)
        if mgr is None:
            return web.Response(status=503, text="Audio proxy unavailable")

        resolved = mgr.resolve_coordinator_for_rx(rx_key, request.query.get("entry_id"))
        if resolved is None:
            return web.Response(status=404, text="Receiver not found")
        entry_id, coord, rx = resolved

        follow = "video" if str(request.query.get("follow", "audio")).lower() == "video" else "audio"
        stream = await mgr.async_get_or_create_rx_stream(entry_id, coord, rx.key, follow)
        return await _stream_pcm_response(request, stream)


class AavaraTxAudioPcmView(HomeAssistantView):
    """Authenticated low-latency 48 kHz S16_LE direct TX PCM stream for mobile Web Audio."""

    url = "/api/aavara_avoip/audio/tx/{tx_key}.pcm"
    name = "api:aavara_avoip:audio_tx_pcm"
    requires_auth = True

    async def get(self, request: web.Request, tx_key: str) -> web.StreamResponse:
        mgr = _get_manager(request)
        if mgr is None:
            return web.Response(status=503, text="Audio proxy unavailable")

        resolved = mgr.resolve_coordinator_for_tx(tx_key, request.query.get("entry_id"))
        if resolved is None:
            return web.Response(status=404, text="Transmitter not found")
        entry_id, coord, tx = resolved

        stream = await mgr.async_get_or_create_tx_stream(entry_id, coord, tx)
        return await _stream_pcm_response(request, stream)


class AavaraRxAudioMp3View(HomeAssistantView):
    """Follow-RX MP3 proxy (`GET` & `HEAD`) supporting HA Auth, Token A, and RFC1918 Token B."""

    url = "/api/aavara_avoip/audio/rx/{rx_key}.mp3"
    name = "api:aavara_avoip:audio_rx_mp3"
    requires_auth = False

    async def head(self, request: web.Request, rx_key: str) -> web.Response:
        mgr = _get_manager(request)
        if mgr is None:
            return web.Response(status=503)
        resolved = mgr.resolve_coordinator_for_rx(rx_key, request.query.get("entry_id"))
        if resolved is None:
            return web.Response(status=404)
        entry_id, _, rx = resolved
        if not mgr.authorize_request(request, f"rx:{rx.key}", entry_id=entry_id):
            return web.Response(status=403)
        return web.Response(status=200, headers=_mp3_headers(rx.name))

    async def get(self, request: web.Request, rx_key: str) -> web.StreamResponse:
        mgr = _get_manager(request)
        if mgr is None:
            return web.Response(status=503, text="Audio proxy unavailable")
        resolved = mgr.resolve_coordinator_for_rx(rx_key, request.query.get("entry_id"))
        if resolved is None:
            return web.Response(status=404, text="Receiver not found")
        entry_id, coord, rx = resolved

        if not mgr.authorize_request(request, f"rx:{rx.key}", entry_id=entry_id):
            return web.Response(status=403, text="Forbidden")

        follow = "video" if str(request.query.get("follow", "audio")).lower() == "video" else "audio"
        stream = await mgr.async_get_or_create_rx_stream(entry_id, coord, rx.key, follow)
        return await _stream_mp3_response(request, stream, rx.name)


class AavaraTxAudioMp3View(HomeAssistantView):
    """Fixed TX MP3 proxy (`GET` & `HEAD`) supporting HA Auth, Token A, and RFC1918 Token B."""

    url = "/api/aavara_avoip/audio/tx/{tx_key}.mp3"
    name = "api:aavara_avoip:audio_tx_mp3"
    requires_auth = False

    async def head(self, request: web.Request, tx_key: str) -> web.Response:
        mgr = _get_manager(request)
        if mgr is None:
            return web.Response(status=503)
        resolved = mgr.resolve_coordinator_for_tx(tx_key, request.query.get("entry_id"))
        if resolved is None:
            return web.Response(status=404)
        entry_id, _, tx = resolved
        if not mgr.authorize_request(request, f"tx:{tx.key}", entry_id=entry_id):
            return web.Response(status=403)
        return web.Response(status=200, headers=_mp3_headers(tx.name))

    async def get(self, request: web.Request, tx_key: str) -> web.StreamResponse:
        mgr = _get_manager(request)
        if mgr is None:
            return web.Response(status=503, text="Audio proxy unavailable")
        resolved = mgr.resolve_coordinator_for_tx(tx_key, request.query.get("entry_id"))
        if resolved is None:
            return web.Response(status=404, text="Transmitter not found")
        entry_id, coord, tx = resolved

        if not mgr.authorize_request(request, f"tx:{tx.key}", entry_id=entry_id):
            return web.Response(status=403, text="Forbidden")

        stream = await mgr.async_get_or_create_tx_stream(entry_id, coord, tx)
        return await _stream_mp3_response(request, stream, tx.name)
