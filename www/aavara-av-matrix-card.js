/**
 * Aavara PB9700 AV-over-IP Custom Lovelace Card (<aavara-av-matrix-card>)
 * Zero-dependency Web Component tailored for Home Assistant mobile & tablet dashboards.
 * Features:
 * - Defaults to `preview_mode: 'live'` with live MJPEG streams & Snapshot toggle
 * - Mobile RX Focus Modal & TX Zoom Modal with low-latency Web Audio PCM + HTML5 MP3 dual engines
 * - Adaptive lip-sync watermark + Landscape HD +60ms auto-offset + collapsible A/V settings
 * - iOS MediaPlayback silent-switch unlock (audioSession + Blob WAV) & interrupted call recovery
 */

const CARD_VERSION = '1.4.7';
const STORAGE_VOL_KEY = 'aavara_card_audio_vol_v1';
const STORAGE_OFFSET_KEY = 'aavara_card_av_offset_v1';
const STORAGE_ENGINE_KEY = 'aavara_card_audio_engine_v1';
const IMG_RETRY_BACKOFF_MS = [1200, 2500, 5000, 8000];
const IMG_LIVE_STALL_MS = 10000;
const IMG_SNAP_STALL_MS = 8000;
const IMG_LIVE_FALLBACK_AFTER = 2;
const IMG_LIVE_REPROBE_MS = 15000;
const IMG_SWEEP_INTERVAL_MS = 10000;
const MODAL_SNAP_REFRESH_MS = 4000;
const PCM_FALLBACK_ERROR_LIMIT = 2;
const LAYER_OPTIONS = [
  { id: 'all', label: 'All (AV+USB)' },
  { id: 'video', label: 'Video' },
  { id: 'audio', label: 'Audio' },
  { id: 'usb', label: 'USB / KVM' },
];

const CARD_STYLES = `
@layer tokens, base, components;

@layer tokens {
  :host {
    display: block;
    container-type: inline-size;
    --_bg: var(--ha-card-background, var(--card-background-color, #0f172a));
    --_surface: var(--secondary-background-color, rgba(30, 41, 59, 0.72));
    --_surface-alt: rgba(15, 23, 42, 0.75);
    --_fg: var(--primary-text-color, #e2e8f0);
    --_muted: var(--secondary-text-color, #94a3b8);
    --_accent: var(--primary-color, #6366f1);
    --_accent-fg: #ffffff;
    --_ok: #22c55e;
    --_warn: #f59e0b;
    --_err: #ef4444;
    --_border: var(--divider-color, rgba(148, 163, 184, 0.22));
    --_radius: var(--ha-card-border-radius, 12px);
    color: var(--_fg);
  }

  :host([hidden]) {
    display: none;
  }
}

@layer base {
  *, *::before, *::after {
    box-sizing: border-box;
  }

  button {
    font: inherit;
    color: inherit;
    background: none;
    border: none;
    padding: 0;
    cursor: pointer;
    touch-action: manipulation;
  }

  button:focus-visible {
    outline: 2px solid var(--_accent);
    outline-offset: 2px;
  }
}

@layer components {
  .card {
    background: var(--_bg);
    border: 1px solid var(--_border);
    border-radius: var(--_radius);
    padding: 14px;
    display: flex;
    flex-direction: column;
    gap: 12px;
    box-shadow: var(--ha-card-box-shadow, 0 2px 10px rgba(0, 0, 0, 0.16));
  }

  .header {
    display: flex;
    flex-wrap: wrap;
    align-items: center;
    justify-content: space-between;
    gap: 8px;
    padding-bottom: 10px;
    border-bottom: 1px solid var(--_border);
  }

  .title-wrap {
    display: flex;
    align-items: center;
    gap: 8px;
    min-width: 0;
  }

  .title {
    margin: 0;
    font-size: 1.05rem;
    font-weight: 700;
    line-height: 1.3;
    overflow: hidden;
    text-overflow: ellipsis;
    white-space: nowrap;
  }

  .badge {
    display: inline-flex;
    align-items: center;
    gap: 4px;
    font-size: 0.72rem;
    font-weight: 600;
    padding: 3px 8px;
    border-radius: 999px;
    border: 1px solid var(--_border);
    background: var(--_surface);
    color: var(--_muted);
    white-space: nowrap;
  }

  .badge.live,
  .badge.hd {
    border-color: rgba(34, 197, 94, 0.5);
    color: var(--_ok);
    background: rgba(34, 197, 94, 0.14);
  }

  .badge.warn {
    border-color: rgba(245, 158, 11, 0.5);
    color: #fcd34d;
    background: rgba(245, 158, 11, 0.14);
  }

  .badge.err {
    border-color: rgba(239, 68, 68, 0.5);
    color: #fca5a5;
    background: rgba(239, 68, 68, 0.14);
  }

  .visually-hidden:where(:not(:focus-within, :active)) {
    position: absolute !important;
    clip-path: inset(50%) !important;
    overflow: hidden !important;
    width: 1px !important;
    height: 1px !important;
    margin: -1px !important;
    padding: 0 !important;
    border: 0 !important;
    white-space: nowrap !important;
  }

  .header-actions {
    display: flex;
    align-items: center;
    gap: 6px;
    flex-wrap: wrap;
  }

  .pill-btn {
    min-height: 34px;
    padding: 6px 11px;
    border-radius: 999px;
    border: 1px solid var(--_border);
    background: var(--_surface);
    color: var(--_fg);
    font-size: 0.78rem;
    font-weight: 600;
    display: inline-flex;
    align-items: center;
    gap: 5px;
    transition: background-color 0.16s ease, border-color 0.16s ease, transform 0.12s ease;
  }

  .pill-btn:hover {
    border-color: var(--_accent);
  }

  .pill-btn:active {
    transform: scale(0.97);
  }

  .pill-btn[aria-pressed="true"] {
    background: var(--_accent);
    border-color: var(--_accent);
    color: var(--_accent-fg);
  }

  .pill-btn.live[aria-pressed="true"] {
    background: rgba(22, 163, 74, 0.25);
    border-color: rgba(34, 197, 94, 0.65);
    color: #bbf7d0;
  }

  .scenes-bar {
    display: flex;
    align-items: center;
    gap: 6px;
    overflow-x: auto;
    padding-bottom: 2px;
    scrollbar-width: thin;
  }

  .scenes-bar[hidden],
  .layer-bar[hidden],
  .empty-banner[hidden] {
    display: none;
  }

  [hidden] {
    display: none !important;
  }

  .section-head {
    display: flex;
    align-items: center;
    justify-content: space-between;
    gap: 8px;
    margin-bottom: 8px;
  }

  .section-title {
    margin: 0;
    font-size: 0.82rem;
    font-weight: 700;
    letter-spacing: 0.04em;
    text-transform: uppercase;
    color: var(--_muted);
  }

  .matrix-layout {
    display: grid;
    grid-template-columns: minmax(0, 1fr);
    gap: 14px;
  }

  @container (min-width: 680px) {
    .matrix-layout {
      grid-template-columns: minmax(0, 1fr) minmax(0, 1.15fr);
      align-items: start;
    }
  }

  .node-grid {
    display: grid;
    grid-template-columns: repeat(2, minmax(0, 1fr));
    gap: 10px;
  }

  @container (min-width: 520px) {
    .node-grid {
      grid-template-columns: repeat(auto-fill, minmax(156px, 1fr));
    }
  }

  .layer-bar {
    display: flex;
    flex-wrap: wrap;
    gap: 6px;
    margin-bottom: 8px;
  }

  .node-card {
    position: relative;
    border-radius: 10px;
    border: 2px solid var(--_border);
    background: var(--_surface);
    overflow: hidden;
    display: flex;
    flex-direction: column;
    transition: border-color 0.16s ease, box-shadow 0.16s ease, transform 0.12s ease;
  }

  .node-card.selected {
    border-color: var(--_accent);
    box-shadow: 0 0 0 2px rgba(99, 102, 241, 0.28);
  }

  .node-card.active-source {
    border-color: var(--_ok);
    box-shadow: 0 0 0 2px rgba(34, 197, 94, 0.28);
  }

  .node-card.offline {
    opacity: 0.62;
  }

  .preview-wrap {
    position: relative;
    width: 100%;
    aspect-ratio: 16 / 9;
    background: #020617;
    overflow: hidden;
  }

  .preview-trigger {
    width: 100%;
    height: 100%;
    display: block;
    text-align: left;
  }

  .preview-img {
    width: 100%;
    height: 100%;
    object-fit: cover;
    display: block;
    background: #020617;
  }

  .preview-placeholder {
    width: 100%;
    height: 100%;
    display: flex;
    align-items: center;
    justify-content: center;
    font-size: 0.74rem;
    color: #94a3b8;
    padding: 8px;
    text-align: center;
  }

  .focus-video-wrap .preview-placeholder {
    position: absolute;
    inset: 0;
    background: #000000;
  }

  .top-tag {
    position: absolute;
    top: 6px;
    left: 6px;
    padding: 2px 7px;
    border-radius: 6px;
    font-size: 0.68rem;
    font-weight: 700;
    background: rgba(2, 6, 23, 0.78);
    color: #f8fafc;
    border: 1px solid rgba(255, 255, 255, 0.16);
    pointer-events: none;
    max-width: calc(100% - 46px);
    overflow: hidden;
    text-overflow: ellipsis;
    white-space: nowrap;
  }

  .zoom-btn {
    position: absolute;
    top: 4px;
    right: 4px;
    width: 30px;
    height: 30px;
    border-radius: 7px;
    background: rgba(2, 6, 23, 0.78);
    color: #f8fafc;
    border: 1px solid rgba(255, 255, 255, 0.2);
    font-size: 0.85rem;
    display: inline-flex;
    align-items: center;
    justify-content: center;
  }

  .zoom-btn:hover {
    background: var(--_accent);
    border-color: var(--_accent);
  }

  .card-body {
    padding: 8px 9px;
    display: flex;
    flex-direction: column;
    gap: 5px;
  }

  .card-select-btn {
    width: 100%;
    text-align: left;
    display: flex;
    flex-direction: column;
    gap: 3px;
  }

  .card-row {
    width: 100%;
    display: flex;
    align-items: center;
    justify-content: space-between;
    gap: 6px;
  }

  .node-name {
    font-size: 0.84rem;
    font-weight: 700;
    line-height: 1.25;
    overflow: hidden;
    text-overflow: ellipsis;
    white-space: nowrap;
  }

  .status-dot {
    width: 8px;
    height: 8px;
    border-radius: 50%;
    flex-shrink: 0;
    background: var(--_err);
  }

  .status-dot.online {
    background: var(--_ok);
  }

  .sub-meta {
    font-size: 0.74rem;
    color: var(--_muted);
    overflow: hidden;
    text-overflow: ellipsis;
    white-space: nowrap;
  }

  .cec-row {
    display: flex;
    gap: 5px;
    margin-top: 2px;
  }

  .mini-btn {
    flex: 1;
    min-height: 28px;
    padding: 3px 6px;
    border-radius: 6px;
    border: 1px solid var(--_border);
    background: var(--_surface-alt);
    font-size: 0.72rem;
    font-weight: 600;
    color: var(--_fg);
  }

  .mini-btn:hover {
    border-color: var(--_accent);
  }

  .status-bar {
    font-size: 0.76rem;
    color: var(--_muted);
    display: flex;
    align-items: center;
    justify-content: space-between;
    gap: 8px;
    padding-top: 4px;
    border-top: 1px solid var(--_border);
  }

  .empty-banner {
    padding: 16px;
    border-radius: 10px;
    border: 1px dashed var(--_border);
    text-align: center;
    font-size: 0.84rem;
    color: var(--_muted);
  }

  /* ===================================================================== */
  /* RX Focus & Landscape Fullscreen HD Dialog (<dialog>)                  */
  /* ===================================================================== */
  dialog.rx-focus-dialog {
    padding: 0;
    margin: 0;
    border: none;
    width: 100vw;
    max-width: 100vw;
    height: 100vh;
    height: 100dvh;
    max-height: 100vh;
    max-height: 100dvh;
    background: #020617;
    color: #f8fafc;
    overflow: hidden;
  }

  dialog.rx-focus-dialog[open] {
    display: flex;
    flex-direction: column;
  }

  dialog.rx-focus-dialog::backdrop {
    background: #020617;
  }

  .focus-stage {
    position: relative;
    flex-shrink: 0;
    display: flex;
    flex-direction: column;
    background: #000000;
    border-bottom: 1px solid rgba(148, 163, 184, 0.22);
  }

  .focus-hud {
    display: flex;
    flex-direction: column;
    background: rgba(15, 23, 42, 0.94);
    border-bottom: 1px solid rgba(148, 163, 184, 0.18);
    transition: opacity 0.2s ease, transform 0.2s ease;
  }

  .focus-head {
    display: flex;
    align-items: center;
    justify-content: space-between;
    gap: 8px;
    padding: max(8px, env(safe-area-inset-top, 8px)) max(12px, env(safe-area-inset-right, 12px)) 6px max(12px, env(safe-area-inset-left, 12px));
  }

  .focus-audio-bar {
    display: flex;
    flex-wrap: wrap;
    align-items: center;
    gap: 8px 10px;
    padding: 4px max(12px, env(safe-area-inset-right, 12px)) 8px max(12px, env(safe-area-inset-left, 12px));
  }

  .focus-audio-controls {
    display: flex;
    align-items: center;
    gap: 8px;
    flex-wrap: wrap;
    min-width: 0;
  }

  .dialog-icon-btn[aria-disabled="true"] {
    opacity: 0.45;
    cursor: not-allowed;
  }

  .card-range-wrap {
    display: inline-flex;
    align-items: center;
    gap: 6px;
  }

  .card-range {
    --slider-track-size: 0.4rem;
    --slider-thumb-size: 1rem;
    --slider-track-radius: 999px;
    --slider-thumb-radius: 50%;
    --slider-track-color: rgba(148, 163, 184, 0.35);
    --slider-fill-color: #22d3ee;
    --slider-thumb-color: #ffffff;
    --slider-direction: to right;
    --attr-min: 0;
    --attr-max: 100;
    --control-value: 80;
    --slider-progress: calc(
      (var(--control-value) - var(--attr-min)) /
      (var(--attr-max) - var(--attr-min)) * 100%
    );
    appearance: none;
    inline-size: clamp(78px, 22vw, 132px);
    block-size: 2.25rem;
    margin: 0;
    padding: 0;
    border: 0;
    background: transparent;
    cursor: pointer;
  }

  .card-range:dir(rtl) {
    --slider-direction: to left;
  }

  .card-range:focus-visible {
    outline: 2px solid #22d3ee;
    outline-offset: 4px;
  }

  .card-range::-webkit-slider-runnable-track {
    block-size: var(--slider-track-size);
    border: 0;
    border-radius: var(--slider-track-radius);
    background: linear-gradient(
      var(--slider-direction),
      var(--slider-fill-color) var(--slider-progress),
      var(--slider-track-color) var(--slider-progress)
    );
  }

  .card-range::-webkit-slider-thumb {
    -webkit-appearance: none;
    appearance: none;
    inline-size: var(--slider-thumb-size);
    block-size: var(--slider-thumb-size);
    margin-block-start: calc((var(--slider-track-size) - var(--slider-thumb-size)) / 2);
    border: 0;
    border-radius: var(--slider-thumb-radius);
    background: var(--slider-thumb-color);
  }

  .card-range::-moz-range-track {
    block-size: var(--slider-track-size);
    border: 0;
    border-radius: var(--slider-track-radius);
    background: var(--slider-track-color);
  }

  .card-range::-moz-range-progress {
    block-size: var(--slider-track-size);
    border-radius: var(--slider-track-radius);
    background: var(--slider-fill-color);
  }

  .card-range::-moz-range-thumb {
    inline-size: var(--slider-thumb-size);
    block-size: var(--slider-thumb-size);
    border: 0;
    border-radius: var(--slider-thumb-radius);
    background: var(--slider-thumb-color);
  }

  .range-readout {
    font-size: 0.74rem;
    font-variant-numeric: tabular-nums;
    color: #cbd5e1;
    min-inline-size: 2.4rem;
  }

  .audio-settings-details {
    position: relative;
  }

  .audio-settings-summary {
    list-style: none;
    min-height: 34px;
    padding: 4px 10px;
    border-radius: 8px;
    border: 1px solid rgba(148, 163, 184, 0.3);
    background: rgba(30, 41, 59, 0.85);
    color: #f8fafc;
    font-size: 0.76rem;
    font-weight: 600;
    display: inline-flex;
    align-items: center;
    gap: 4px;
    cursor: pointer;
    user-select: none;
  }

  .audio-settings-summary::-webkit-details-marker {
    display: none;
  }

  .audio-settings-panel {
    margin-top: 6px;
    padding: 10px 12px;
    border-radius: 10px;
    border: 1px solid rgba(148, 163, 184, 0.28);
    background: rgba(15, 23, 42, 0.96);
    display: flex;
    flex-direction: column;
    gap: 8px;
    font-size: 0.76rem;
  }

  .audio-settings-row {
    display: flex;
    align-items: center;
    justify-content: space-between;
    gap: 10px;
    flex-wrap: wrap;
  }

  .underrun-banner {
    display: flex;
    align-items: center;
    justify-content: space-between;
    gap: 8px;
    flex-wrap: wrap;
    padding: 6px 12px;
    background: rgba(245, 158, 11, 0.16);
    border-top: 1px solid rgba(245, 158, 11, 0.4);
    font-size: 0.76rem;
    color: #fde68a;
  }

  .underrun-banner[hidden] {
    display: none;
  }

  .focus-title-group {
    display: flex;
    align-items: center;
    gap: 8px;
    min-width: 0;
    flex: 1;
  }

  .focus-title {
    margin: 0;
    font-size: 0.96rem;
    font-weight: 700;
    white-space: nowrap;
    overflow: hidden;
    text-overflow: ellipsis;
  }

  .focus-head-actions {
    display: flex;
    align-items: center;
    gap: 6px;
    flex-shrink: 0;
  }

  .dialog-icon-btn {
    min-width: 36px;
    height: 36px;
    padding: 0 10px;
    border-radius: 8px;
    border: 1px solid rgba(148, 163, 184, 0.3);
    background: rgba(30, 41, 59, 0.85);
    color: #f8fafc;
    font-size: 0.86rem;
    font-weight: 700;
    display: inline-flex;
    align-items: center;
    justify-content: center;
    gap: 4px;
  }

  .dialog-icon-btn[aria-pressed="true"] {
    background: rgba(34, 197, 94, 0.25);
    border-color: rgba(34, 197, 94, 0.7);
    color: #bbf7d0;
  }

  .focus-video-wrap {
    position: relative;
    width: 100%;
    aspect-ratio: 16 / 9;
    max-height: 38vh;
    max-height: 38dvh;
    background: #000000;
    display: flex;
    align-items: center;
    justify-content: center;
    overflow: hidden;
  }

  .focus-video {
    width: 100%;
    height: 100%;
    object-fit: contain;
    display: block;
    background: #000000;
  }

  .focus-tx-pane {
    flex: 1;
    min-height: 0;
    display: flex;
    flex-direction: column;
    gap: 8px;
    padding: 10px max(12px, env(safe-area-inset-right, 12px)) max(10px, env(safe-area-inset-bottom, 10px)) max(12px, env(safe-area-inset-left, 12px));
    background: #0b1120;
    overflow-y: auto;
    -webkit-overflow-scrolling: touch;
  }

  .focus-tx-pane[hidden] {
    display: none;
  }

  .focus-tx-grid {
    display: grid;
    grid-template-columns: repeat(2, minmax(0, 1fr));
    gap: 10px;
  }

  @media (min-width: 680px) {
    .focus-tx-grid {
      grid-template-columns: repeat(auto-fill, minmax(180px, 1fr));
    }
  }

  .focus-status {
    margin-top: auto;
    padding-top: 6px;
    border-top: 1px solid rgba(148, 163, 184, 0.18);
    font-size: 0.76rem;
    color: #94a3b8;
  }

  /* Landscape Fullscreen HD State (auto on mobile landscape OR manual HD toggle) */
  dialog.rx-focus-dialog.landscape-hd .focus-stage {
    flex: 1;
    height: 100%;
    border-bottom: none;
  }

  dialog.rx-focus-dialog.landscape-hd .focus-hud {
    position: absolute;
    top: 0;
    left: 0;
    right: 0;
    z-index: 5;
    background: linear-gradient(180deg, rgba(2, 6, 23, 0.9) 0%, rgba(2, 6, 23, 0.56) 75%, transparent 100%);
    border-bottom: none;
  }

  dialog.rx-focus-dialog.landscape-hd .focus-hud.hud-hidden {
    opacity: 0;
    pointer-events: none;
    transform: translateY(-10px);
  }

  dialog.rx-focus-dialog.landscape-hd .focus-video-wrap {
    flex: 1;
    aspect-ratio: auto;
    max-height: none;
    height: 100%;
  }

  dialog.rx-focus-dialog.landscape-hd .focus-tx-pane {
    display: none;
  }

  @media (pointer: coarse) {
    .pill-btn {
      min-height: 44px;
      padding: 8px 14px;
    }
    .mini-btn {
      min-height: 40px;
    }
    .zoom-btn {
      width: 44px;
      height: 44px;
    }
    .dialog-icon-btn {
      min-width: 44px;
      height: 44px;
    }
    .audio-settings-summary {
      min-height: 44px;
      padding: 6px 12px;
    }
    .card-range {
      --slider-thumb-size: 1.3rem;
      block-size: 44px;
    }
  }

  @media (prefers-reduced-motion: reduce) {
    .pill-btn,
    .node-card,
    .focus-hud {
      transition: none;
    }
  }
}
`;

function naturalCompare(a, b) {
  return String(a).localeCompare(String(b), undefined, { numeric: true, sensitivity: 'base' });
}

function getFriendlyName(stateObj) {
  if (!stateObj) return '';
  return String(stateObj.attributes?.friendly_name || stateObj.entity_id || '');
}

function buildCameraUrl(stateObj, live, tick, highRes = false, retryNonce = 0) {
  if (!stateObj) return '';
  const entityId = stateObj.entity_id;
  const attrs = stateObj.attributes || {};
  const token = attrs.access_token || '';

  if (live) {
    const params = [];
    if (token) params.push(`token=${encodeURIComponent(token)}`);
    if (highRes) params.push('hd=1');
    if (retryNonce > 0) params.push(`_r=${retryNonce}`);
    const qs = params.length ? `?${params.join('&')}` : '';
    return `/api/camera_proxy_stream/${encodeURIComponent(entityId)}${qs}`;
  }

  const basePic = attrs.entity_picture;
  if (typeof basePic === 'string' && basePic.length > 0) {
    const stripped = basePic.replace(/([?&])t=\d+/g, '$1').replace(/([?&])_r=\d+/g, '$1').replace(/[?&]+$/, '');
    const sep = stripped.includes('?') ? '&' : '?';
    const r = retryNonce > 0 ? `&_r=${retryNonce}` : '';
    return `${stripped}${sep}t=${tick}${r}`;
  }
  const q = token ? `token=${encodeURIComponent(token)}&` : '';
  const r = retryNonce > 0 ? `&_r=${retryNonce}` : '';
  return `/api/camera_proxy/${encodeURIComponent(entityId)}?${q}t=${tick}${r}`;
}

function extractChannelToken(text) {
  const m = String(text || '').trim().match(/^(\d{1,4})\s*:/);
  return m ? m[1].padStart(4, '0') : '';
}

function matchSourceOption(txInfo, sourceList) {
  const list = Array.isArray(sourceList) ? sourceList : [];
  if (list.length === 0) return txInfo.sourceOption;

  const candidates = [
    txInfo.sourceOption,
    txInfo.danteTxName,
    txInfo.sourceLabel,
    txInfo.nodeName,
  ].filter(Boolean);

  for (const c of candidates) {
    if (list.includes(c)) return c;
  }

  if (txInfo.channel) {
    const normCh = String(txInfo.channel).padStart(4, '0');
    const byCh = list.find((opt) => extractChannelToken(opt) === normCh);
    if (byCh) return byCh;
  }

  const lowerNames = candidates.map((c) => c.toLowerCase());
  const fuzzy = list.find((opt) => {
    const lo = String(opt).toLowerCase();
    return lowerNames.some((n) => n && (lo === n || lo.endsWith(`: ${n}`) || lo.includes(n)));
  });
  return fuzzy || txInfo.sourceOption;
}

class PcmChunkDecoder {
  #remainder = new Uint8Array(0);

  reset() {
    this.#remainder = new Uint8Array(0);
  }

  get remainderLength() {
    return this.#remainder.byteLength;
  }

  decode(chunk) {
    const incoming = chunk instanceof Uint8Array
      ? chunk
      : new Uint8Array(chunk.buffer, chunk.byteOffset, chunk.byteLength);

    let merged;
    if (this.#remainder.byteLength > 0) {
      merged = new Uint8Array(this.#remainder.byteLength + incoming.byteLength);
      merged.set(this.#remainder, 0);
      merged.set(incoming, this.#remainder.byteLength);
    } else {
      merged = incoming;
    }

    const alignedBytes = merged.byteLength & ~3;
    const tailBytes = merged.byteLength - alignedBytes;
    this.#remainder = tailBytes > 0 ? merged.slice(alignedBytes) : new Uint8Array(0);

    const frames = alignedBytes / 4;
    if (frames <= 0) {
      return { frames: 0, chL: new Float32Array(0), chR: new Float32Array(0) };
    }

    const chL = new Float32Array(frames);
    const chR = new Float32Array(frames);
    const view = new DataView(merged.buffer, merged.byteOffset, alignedBytes);
    for (let i = 0; i < frames; i++) {
      const off = i * 4;
      chL[i] = view.getInt16(off, true) / 32768;
      chR[i] = view.getInt16(off + 2, true) / 32768;
    }
    return { frames, chL, chR };
  }
}

function computeWatermarkDecision(queuedMs, baseTargetMs = 150, isLandscapeHd = false) {
  const clampedBase = Math.min(450, Math.max(50, Number(baseTargetMs) || 150));
  const effectiveTargetMs = Math.min(510, clampedBase + (isLandscapeHd ? 60 : 0));

  if (queuedMs < 0) {
    return { action: 'underrun_reset', targetMs: effectiveTargetMs, playbackRate: 1.0 };
  }
  if (queuedMs > 400) {
    return { action: 'overflow_reset', targetMs: effectiveTargetMs, playbackRate: 1.0 };
  }
  if (queuedMs > effectiveTargetMs + 80) {
    return { action: 'catch_up', targetMs: effectiveTargetMs, playbackRate: 1.015 };
  }
  if (queuedMs < 40) {
    return { action: 'pad_buffer', targetMs: effectiveTargetMs, playbackRate: 0.985 };
  }
  return { action: 'steady', targetMs: effectiveTargetMs, playbackRate: 1.0 };
}

function buildSilentWavBytes() {
  const dataBytes = 80; // 20 stereo S16_LE frames = < 200 B total
  const buf = new ArrayBuffer(44 + dataBytes);
  const view = new DataView(buf);
  const writeStr = (offset, s) => {
    for (let i = 0; i < s.length; i++) view.setUint8(offset + i, s.charCodeAt(i));
  };
  writeStr(0, 'RIFF');
  view.setUint32(4, 36 + dataBytes, true);
  writeStr(8, 'WAVE');
  writeStr(12, 'fmt ');
  view.setUint32(16, 16, true);
  view.setUint16(20, 1, true); // PCM
  view.setUint16(22, 2, true); // 2 channels
  view.setUint32(24, 48000, true);
  view.setUint32(28, 48000 * 4, true);
  view.setUint16(32, 4, true);
  view.setUint16(34, 16, true);
  writeStr(36, 'data');
  view.setUint32(40, dataBytes, true);
  return new Uint8Array(buf);
}

function loadStoredInt(key, min, max, fallback) {
  try {
    const raw = localStorage.getItem(key);
    if (raw !== null) {
      const n = parseInt(raw, 10);
      if (!Number.isNaN(n) && n >= min && n <= max) return n;
    }
  } catch {
    // Ignore storage restriction
  }
  return fallback;
}

function loadStoredEngine() {
  try {
    const raw = localStorage.getItem(STORAGE_ENGINE_KEY);
    if (raw === 'mp3' || raw === 'pcm') return raw;
  } catch {
    // Ignore storage restriction
  }
  return 'pcm';
}

class AavaraAvMatrixCard extends HTMLElement {
  #hass = null;
  #config = {
    title: 'Aavara AV Matrix',
    preview_mode: 'live',
    refresh_interval: 5,
    show_scenes: true,
    show_breakaway: true,
    auto_audio: true,
    rx_entities: null,
    tx_cameras: null,
  };
  #liveMode = true;
  #selectedRxId = '';
  #allRxSelected = false;
  #activeLayer = 'all';
  #snapshotTick = Date.now();
  #modalSnapTick = Date.now();
  #retryEpoch = 0;
  #timerId = null;
  #healthTimerId = null;
  #modalSnapTimerId = null;
  #imgHealth = new WeakMap();
  #observer = null;
  #inViewport = true;
  #tabVisible = true;
  #lastStructureSig = '';
  #lastModalTxSig = '';
  #statusMessage = 'Ready';

  // RX Focus / TX Zoom modal state
  #dialogMode = null; // null | 'rx' | 'tx'
  #focusRxEntityId = '';
  #focusTxCamId = '';
  #focusTxKey = '';
  #focusTxIp = '';
  #focusTxLabel = '';
  #manualFullscreen = false;
  #hudHidden = false;
  #landscapeMedia = null;

  // Audio monitor state (Web Audio PCM + HTML5 MP3 dual engines)
  #audioWanted = false;
  #userMutedAudio = false;
  #audioPlaying = false;
  #audioConnecting = false;
  #followMode = 'audio';
  #audioEngine = loadStoredEngine();
  #audioVolume = loadStoredInt(STORAGE_VOL_KEY, 0, 100, 80);
  #avOffsetMs = loadStoredInt(STORAGE_OFFSET_KEY, 50, 450, 150);
  #audioAbortCtrl = null;
  #audioCtx = null;
  #audioGain = null;
  #audioUnlockCleanup = null;
  #pcmConsecutiveErrors = 0;
  #nextPlayTime = 0;
  #pcmDecoder = new PcmChunkDecoder();
  #mp3Audio = null;
  #iosSilentAudio = null;
  #iosSilentBlobUrl = '';
  #reconnectTimer = null;
  #underrunTimestamps = [];
  #underrunBannerDismissed = false;
  #audioRuntimeNote = '';

  #sceneEls = new Map();
  #rxEls = new Map();
  #txEls = new Map();
  #modalTxEls = new Map();
  #dom = {};

  #boundVisChange = () => {
    this.#tabVisible = document.visibilityState !== 'hidden';
    this.#syncStreamActivity();
  };
  #boundOnline = () => {
    this.#retryEpoch += 1;
    this.#snapshotTick = Date.now();
    this.#modalSnapTick = Date.now();
    this.#resetAllImageHealth();
    this.#setStatus('Network restored — refreshing previews');
    this.#render();
  };
  #boundOrientationChange = () => {
    this.#render();
  };

  constructor() {
    super();
    this.attachShadow({ mode: 'open' });
    this.#buildScaffold();
  }

  static getStubConfig() {
    return {
      type: 'custom:aavara-av-matrix-card',
      title: 'Aavara AV Matrix',
      preview_mode: 'live',
      refresh_interval: 5,
      show_scenes: true,
      show_breakaway: true,
      auto_audio: true,
    };
  }

  setConfig(config) {
    const cfg = config || {};
    const interval = Math.max(2, Number(cfg.refresh_interval) || 5);
    const mode = cfg.preview_mode === 'snapshot' ? 'snapshot' : 'live';
    this.#config = {
      title: typeof cfg.title === 'string' && cfg.title.trim() ? cfg.title.trim() : 'Aavara AV Matrix',
      preview_mode: mode,
      refresh_interval: interval,
      show_scenes: cfg.show_scenes !== false,
      show_breakaway: cfg.show_breakaway !== false,
      auto_audio: cfg.auto_audio !== false,
      rx_entities: Array.isArray(cfg.rx_entities) ? cfg.rx_entities : null,
      tx_cameras: Array.isArray(cfg.tx_cameras) ? cfg.tx_cameras : null,
    };
    this.#liveMode = this.#config.preview_mode === 'live';
    this.#render();
    this.#restartPolling();
  }

  set hass(hass) {
    this.#hass = hass;
    this.#render();
  }

  get hass() {
    return this.#hass;
  }

  getCardSize() {
    const count = Math.max(2, this.#rxEls.size + this.#txEls.size);
    return Math.min(12, Math.ceil(count / 2) + 2);
  }

  connectedCallback() {
    document.addEventListener('visibilitychange', this.#boundVisChange);
    window.addEventListener('online', this.#boundOnline);
    window.addEventListener('orientationchange', this.#boundOrientationChange);
    window.addEventListener('resize', this.#boundOrientationChange, { passive: true });
    if (window.matchMedia && !this.#landscapeMedia) {
      this.#landscapeMedia = window.matchMedia('(orientation: landscape) and (max-height: 540px)');
      if (typeof this.#landscapeMedia.addEventListener === 'function') {
        this.#landscapeMedia.addEventListener('change', this.#boundOrientationChange);
      }
    }
    if (typeof IntersectionObserver !== 'undefined' && !this.#observer) {
      this.#observer = new IntersectionObserver(
        (entries) => {
          const entry = entries[0];
          this.#inViewport = !entry || entry.isIntersecting;
          this.#syncStreamActivity();
        },
        { rootMargin: '120px' },
      );
      this.#observer.observe(this);
    }
    this.#tabVisible = document.visibilityState !== 'hidden';
    this.#startHealthSweeper();
    this.#restartPolling();
    this.#render();
  }

  disconnectedCallback() {
    document.removeEventListener('visibilitychange', this.#boundVisChange);
    window.removeEventListener('online', this.#boundOnline);
    window.removeEventListener('orientationchange', this.#boundOrientationChange);
    window.removeEventListener('resize', this.#boundOrientationChange);
    if (this.#landscapeMedia && typeof this.#landscapeMedia.removeEventListener === 'function') {
      this.#landscapeMedia.removeEventListener('change', this.#boundOrientationChange);
    }
    if (this.#observer) {
      this.#observer.disconnect();
      this.#observer = null;
    }
    this.#stopHealthSweeper();
    this.#stopModalSnapTimer();
    this.#clearAudioUnlockListener();
    this.#stopPolling();
    this.#stopAudio();
    this.#pauseAllMainGridStreams();
    this.#clearModalStreams();
  }

  #isMobileLandscape() {
    if (this.#landscapeMedia?.matches) return true;
    return typeof window !== 'undefined' && window.innerWidth > window.innerHeight && window.innerHeight <= 540;
  }

  #isLandscapeFullscreen() {
    if (this.#dialogMode === 'tx') return true;
    return Boolean(this.#manualFullscreen || this.#isMobileLandscape());
  }

  #buildScaffold() {
    const style = document.createElement('style');
    style.textContent = CARD_STYLES;

    const card = document.createElement('ha-card');
    card.className = 'card';

    // Header
    const header = document.createElement('header');
    header.className = 'header';

    const titleWrap = document.createElement('div');
    titleWrap.className = 'title-wrap';
    const title = document.createElement('h2');
    title.className = 'title';
    title.textContent = this.#config.title;
    const modeBadge = document.createElement('span');
    modeBadge.className = 'badge';
    modeBadge.textContent = 'AVoIP';
    titleWrap.append(title, modeBadge);

    const actions = document.createElement('div');
    actions.className = 'header-actions';

    const allRxBtn = document.createElement('button');
    allRxBtn.type = 'button';
    allRxBtn.className = 'pill-btn';
    allRxBtn.setAttribute('aria-pressed', 'false');
    allRxBtn.textContent = 'All RX';
    allRxBtn.addEventListener('click', () => {
      this.#allRxSelected = !this.#allRxSelected;
      this.#setStatus(this.#allRxSelected ? 'Broadcast target: All RX selected' : 'Single RX target mode');
      this.#render();
    });

    const streamBtn = document.createElement('button');
    streamBtn.type = 'button';
    streamBtn.className = 'pill-btn live';
    streamBtn.setAttribute('aria-pressed', 'true');
    streamBtn.textContent = 'Live MJPEG';
    streamBtn.addEventListener('click', () => {
      this.#liveMode = !this.#liveMode;
      this.#snapshotTick = Date.now();
      this.#setStatus(this.#liveMode ? 'Live MJPEG preview active' : 'Low-bandwidth snapshot preview');
      this.#restartPolling();
      this.#render();
    });

    const headerAudioBtn = document.createElement('button');
    headerAudioBtn.type = 'button';
    headerAudioBtn.className = 'pill-btn';
    headerAudioBtn.setAttribute('aria-pressed', 'false');
    headerAudioBtn.setAttribute('aria-label', 'Toggle selected RX audio monitor');
    headerAudioBtn.textContent = '🔇 Audio';
    headerAudioBtn.addEventListener('click', () => {
      if (this.#audioWanted) {
        this.#userMutedAudio = true;
        this.#stopAudio();
        this.#setStatus('Audio muted');
      } else {
        this.#userMutedAudio = false;
        this.#startAudio();
      }
      this.#render();
    });

    actions.append(headerAudioBtn, allRxBtn, streamBtn);
    header.append(titleWrap, actions);

    // Scenes strip
    const scenesBar = document.createElement('div');
    scenesBar.className = 'scenes-bar';
    scenesBar.setAttribute('role', 'group');
    scenesBar.setAttribute('aria-label', 'Scenes');

    // Empty banner
    const emptyBanner = document.createElement('div');
    emptyBanner.className = 'empty-banner';
    emptyBanner.hidden = true;
    emptyBanner.textContent = 'No Aavara PB9700 TX/RX entities found. Add the Aavara PB9700 AV over IP integration first.';

    // Main split matrix layout
    const matrixLayout = document.createElement('div');
    matrixLayout.className = 'matrix-layout';

    // RX Displays Pane
    const rxSection = document.createElement('section');
    const rxHead = document.createElement('div');
    rxHead.className = 'section-head';
    const rxTitle = document.createElement('h3');
    rxTitle.className = 'section-title';
    rxTitle.textContent = 'Displays (RX) — Tap Video to View';
    const rxTargetHint = document.createElement('span');
    rxTargetHint.className = 'badge';
    rxHead.append(rxTitle, rxTargetHint);
    const rxGrid = document.createElement('div');
    rxGrid.className = 'node-grid';
    rxSection.append(rxHead, rxGrid);

    // TX Sources Pane
    const txSection = document.createElement('section');
    const txHead = document.createElement('div');
    txHead.className = 'section-head';
    const txTitle = document.createElement('h3');
    txTitle.className = 'section-title';
    txTitle.textContent = 'Sources (TX) — Tap to Switch';
    const txHint = document.createElement('span');
    txHint.className = 'badge';
    txHead.append(txTitle, txHint);

    const layerBar = document.createElement('div');
    layerBar.className = 'layer-bar';
    layerBar.setAttribute('role', 'group');
    layerBar.setAttribute('aria-label', 'Breakaway routing layer');
    const layerBtns = new Map();
    for (const opt of LAYER_OPTIONS) {
      const b = document.createElement('button');
      b.type = 'button';
      b.className = 'pill-btn';
      b.textContent = opt.label;
      b.setAttribute('aria-pressed', String(opt.id === this.#activeLayer));
      b.addEventListener('click', () => {
        this.#activeLayer = opt.id;
        this.#setStatus(`Routing layer: ${opt.label}`);
        this.#render();
      });
      layerBtns.set(opt.id, b);
      layerBar.appendChild(b);
    }

    const txGrid = document.createElement('div');
    txGrid.className = 'node-grid';
    txSection.append(txHead, layerBar, txGrid);

    matrixLayout.append(rxSection, txSection);

    // Live status footer
    const statusBar = document.createElement('div');
    statusBar.className = 'status-bar';
    const statusText = document.createElement('span');
    statusText.setAttribute('role', 'status');
    statusText.setAttribute('aria-live', 'polite');
    statusText.textContent = this.#statusMessage;
    const verText = document.createElement('span');
    verText.textContent = `Aavara v${CARD_VERSION}`;
    statusBar.append(statusText, verText);

    // Native <dialog> RX Focus & Landscape Fullscreen HD Modal
    const dialog = document.createElement('dialog');
    dialog.className = 'rx-focus-dialog';

    const focusStage = document.createElement('div');
    focusStage.className = 'focus-stage';

    const focusHud = document.createElement('div');
    focusHud.className = 'focus-hud';

    const focusHead = document.createElement('div');
    focusHead.className = 'focus-head';

    const focusTitleGroup = document.createElement('div');
    focusTitleGroup.className = 'focus-title-group';
    const focusTitle = document.createElement('h3');
    focusTitle.className = 'focus-title';
    const focusSourceBadge = document.createElement('span');
    focusSourceBadge.className = 'badge';
    const focusHdBadge = document.createElement('span');
    focusHdBadge.className = 'badge hd';
    focusHdBadge.textContent = 'HD 720p';
    focusHdBadge.hidden = true;
    focusTitleGroup.append(focusTitle, focusSourceBadge, focusHdBadge);

    const focusHeadActions = document.createElement('div');
    focusHeadActions.className = 'focus-head-actions';

    const focusAudioBtn = document.createElement('button');
    focusAudioBtn.type = 'button';
    focusAudioBtn.className = 'dialog-icon-btn';
    focusAudioBtn.setAttribute('aria-pressed', 'false');
    focusAudioBtn.setAttribute('aria-label', 'Toggle audio monitor');
    focusAudioBtn.textContent = '🔇';
    focusAudioBtn.addEventListener('click', () => {
      if (focusAudioBtn.getAttribute('aria-disabled') === 'true') return;
      if (this.#audioWanted) {
        this.#userMutedAudio = true;
        this.#stopAudio();
      } else {
        this.#userMutedAudio = false;
        this.#startAudio();
      }
      this.#render();
    });

    const focusFollowBtn = document.createElement('button');
    focusFollowBtn.type = 'button';
    focusFollowBtn.className = 'pill-btn';
    focusFollowBtn.setAttribute('aria-pressed', 'false');
    focusFollowBtn.textContent = 'Follow: Audio';
    focusFollowBtn.addEventListener('click', () => {
      this.#followMode = this.#followMode === 'audio' ? 'video' : 'audio';
      this.#setStatus(`Follow mode: ${this.#followMode === 'video' ? 'Video' : 'Audio'}`);
      if (this.#audioWanted) {
        this.#startAudio();
      } else {
        this.#render();
      }
    });

    const focusHdBtn = document.createElement('button');
    focusHdBtn.type = 'button';
    focusHdBtn.className = 'dialog-icon-btn';
    focusHdBtn.setAttribute('aria-pressed', 'false');
    focusHdBtn.setAttribute('aria-label', 'Toggle HD fullscreen');
    focusHdBtn.textContent = '⛶ HD';
    focusHdBtn.addEventListener('click', () => {
      this.#manualFullscreen = !this.#manualFullscreen;
      this.#hudHidden = false;
      this.#render();
    });

    const focusCloseBtn = document.createElement('button');
    focusCloseBtn.type = 'button';
    focusCloseBtn.className = 'dialog-icon-btn';
    focusCloseBtn.setAttribute('aria-label', 'Close RX monitor');
    focusCloseBtn.textContent = '×';
    focusCloseBtn.addEventListener('click', () => this.#closeFocusDialog());

    focusHeadActions.append(focusAudioBtn, focusHdBtn, focusCloseBtn);
    focusHead.append(focusTitleGroup, focusHeadActions);

    // Compact Audio Bar: Volume Slider + Follow Mode + Status Badge + Collapsible "⚙️ 音訊設定"
    const focusAudioBar = document.createElement('div');
    focusAudioBar.className = 'focus-audio-bar';

    const audioControls = document.createElement('div');
    audioControls.className = 'focus-audio-controls';

    const volWrap = document.createElement('div');
    volWrap.className = 'card-range-wrap';
    const volLabel = document.createElement('label');
    volLabel.className = 'visually-hidden';
    volLabel.htmlFor = 'aavara-card-audio-vol';
    volLabel.textContent = 'Monitor Volume';
    const volInput = document.createElement('input');
    volInput.id = 'aavara-card-audio-vol';
    volInput.type = 'range';
    volInput.min = '0';
    volInput.max = '100';
    volInput.step = '1';
    volInput.value = String(this.#audioVolume);
    volInput.className = 'card-range';
    volInput.setAttribute('aria-valuetext', `${this.#audioVolume}%`);
    volInput.style.setProperty('--attr-min', '0');
    volInput.style.setProperty('--attr-max', '100');
    volInput.style.setProperty('--control-value', String(this.#audioVolume));
    const volReadout = document.createElement('span');
    volReadout.className = 'range-readout';
    volReadout.textContent = `${this.#audioVolume}%`;
    volInput.addEventListener('input', () => {
      const val = Math.min(100, Math.max(0, parseInt(volInput.value, 10) || 0));
      this.#audioVolume = val;
      volInput.setAttribute('aria-valuetext', `${val}%`);
      volInput.style.setProperty('--control-value', String(val));
      volReadout.textContent = `${val}%`;
      try {
        localStorage.setItem(STORAGE_VOL_KEY, String(val));
      } catch {}
      this.#applyAudioVolume();
    });
    volWrap.append(volLabel, volInput, volReadout);

    const focusAudioStatusBadge = document.createElement('span');
    focusAudioStatusBadge.className = 'badge';
    focusAudioStatusBadge.textContent = 'Audio Off';

    // Collapsible Advanced Audio Settings (P3-2 Option A: prevents accidental lip-sync slider drag)
    const audioSettingsDetails = document.createElement('details');
    audioSettingsDetails.className = 'audio-settings-details';
    const audioSettingsSummary = document.createElement('summary');
    audioSettingsSummary.className = 'audio-settings-summary';
    audioSettingsSummary.textContent = '⚙ 音訊設定';

    const audioSettingsPanel = document.createElement('div');
    audioSettingsPanel.className = 'audio-settings-panel';

    const offsetRow = document.createElement('div');
    offsetRow.className = 'audio-settings-row';
    const offsetLabel = document.createElement('label');
    offsetLabel.htmlFor = 'aavara-card-av-offset';
    offsetLabel.textContent = 'A/V 同步微調 (ms)';
    const offsetInput = document.createElement('input');
    offsetInput.id = 'aavara-card-av-offset';
    offsetInput.type = 'range';
    offsetInput.min = '50';
    offsetInput.max = '450';
    offsetInput.step = '10';
    offsetInput.value = String(this.#avOffsetMs);
    offsetInput.className = 'card-range';
    offsetInput.setAttribute('aria-valuetext', `${this.#avOffsetMs} ms`);
    offsetInput.style.setProperty('--attr-min', '50');
    offsetInput.style.setProperty('--attr-max', '450');
    offsetInput.style.setProperty('--control-value', String(this.#avOffsetMs));
    const offsetReadout = document.createElement('span');
    offsetReadout.className = 'range-readout';
    offsetReadout.textContent = `${this.#avOffsetMs} ms`;
    offsetInput.addEventListener('input', () => {
      const ms = Math.min(450, Math.max(50, parseInt(offsetInput.value, 10) || 150));
      this.#avOffsetMs = ms;
      offsetInput.setAttribute('aria-valuetext', `${ms} ms`);
      offsetInput.style.setProperty('--control-value', String(ms));
      this.#syncAudioSettingReadout();
      try {
        localStorage.setItem(STORAGE_OFFSET_KEY, String(ms));
      } catch {}
    });
    offsetRow.append(offsetLabel, offsetInput, offsetReadout);

    const engineRow = document.createElement('div');
    engineRow.className = 'audio-settings-row';
    const engineLabel = document.createElement('span');
    engineLabel.textContent = '串流引擎';
    const engineGroup = document.createElement('div');
    engineGroup.className = 'card-range-wrap';
    engineGroup.setAttribute('role', 'group');
    engineGroup.setAttribute('aria-label', 'Audio streaming engine');
    const pcmEngineBtn = document.createElement('button');
    pcmEngineBtn.type = 'button';
    pcmEngineBtn.className = 'pill-btn';
    pcmEngineBtn.textContent = 'PCM (LAN)';
    pcmEngineBtn.addEventListener('click', () => this.#setAudioEngine('pcm'));
    const mp3EngineBtn = document.createElement('button');
    mp3EngineBtn.type = 'button';
    mp3EngineBtn.className = 'pill-btn';
    mp3EngineBtn.textContent = 'MP3 (4G)';
    mp3EngineBtn.addEventListener('click', () => this.#setAudioEngine('mp3'));
    engineGroup.append(pcmEngineBtn, mp3EngineBtn);
    engineRow.append(engineLabel, engineGroup);

    audioSettingsPanel.append(offsetRow, engineRow);
    audioSettingsDetails.append(audioSettingsSummary, audioSettingsPanel);

    audioControls.append(volWrap, focusFollowBtn, focusAudioStatusBadge, audioSettingsDetails);
    focusAudioBar.append(audioControls);

    // Non-intrusive 2.4 GHz Wi-Fi Underrun Banner
    const underrunBanner = document.createElement('div');
    underrunBanner.className = 'underrun-banner';
    underrunBanner.hidden = true;
    const underrunMsg = document.createElement('span');
    underrunMsg.textContent = '偵測 Wi-Fi 音訊緩衝不穩，建議切換為省流量 MP3 模式。';
    const underrunActions = document.createElement('div');
    underrunActions.className = 'card-range-wrap';
    const switchMp3Btn = document.createElement('button');
    switchMp3Btn.type = 'button';
    switchMp3Btn.className = 'pill-btn';
    switchMp3Btn.textContent = '改用 MP3';
    switchMp3Btn.addEventListener('click', () => {
      underrunBanner.hidden = true;
      this.#setAudioEngine('mp3');
    });
    const dismissUnderrunBtn = document.createElement('button');
    dismissUnderrunBtn.type = 'button';
    dismissUnderrunBtn.className = 'mini-btn';
    dismissUnderrunBtn.textContent = '忽略';
    dismissUnderrunBtn.addEventListener('click', () => {
      this.#underrunBannerDismissed = true;
      underrunBanner.hidden = true;
    });
    underrunActions.append(switchMp3Btn, dismissUnderrunBtn);
    underrunBanner.append(underrunMsg, underrunActions);

    focusHud.append(focusHead, focusAudioBar, underrunBanner);

    const focusVideoWrap = document.createElement('div');
    focusVideoWrap.className = 'focus-video-wrap';
    const focusImg = document.createElement('img');
    focusImg.className = 'focus-video';
    focusImg.loading = 'eager';
    focusImg.alt = 'Focused Live MJPEG Stream';
    const focusPlaceholder = document.createElement('div');
    focusPlaceholder.className = 'preview-placeholder';
    focusPlaceholder.hidden = true;
    focusPlaceholder.textContent = 'Connecting...';
    focusVideoWrap.append(focusImg, focusPlaceholder);
    this.#bindImageWatchdog(focusImg, focusPlaceholder);
    focusVideoWrap.addEventListener('click', () => {
      if (this.#isLandscapeFullscreen()) {
        this.#hudHidden = !this.#hudHidden;
        focusHud.classList.toggle('hud-hidden', this.#hudHidden);
      }
    });

    focusStage.append(focusHud, focusVideoWrap);

    const focusTxPane = document.createElement('div');
    focusTxPane.className = 'focus-tx-pane';

    const focusTxHead = document.createElement('div');
    focusTxHead.className = 'section-head';
    const focusTxTitle = document.createElement('h4');
    focusTxTitle.className = 'section-title';
    focusTxTitle.textContent = '選擇訊號源 (TX) 立即切換頻道';
    const focusTxLayerBadge = document.createElement('span');
    focusTxLayerBadge.className = 'badge';
    focusTxHead.append(focusTxTitle, focusTxLayerBadge);

    const focusLayerBar = document.createElement('div');
    focusLayerBar.className = 'layer-bar';
    focusLayerBar.setAttribute('role', 'group');
    focusLayerBar.setAttribute('aria-label', 'Focus routing layer');
    const focusLayerBtns = new Map();
    for (const opt of LAYER_OPTIONS) {
      const b = document.createElement('button');
      b.type = 'button';
      b.className = 'pill-btn';
      b.textContent = opt.label;
      b.setAttribute('aria-pressed', String(opt.id === this.#activeLayer));
      b.addEventListener('click', () => {
        this.#activeLayer = opt.id;
        this.#setStatus(`Routing layer: ${opt.label}`);
        this.#render();
      });
      focusLayerBtns.set(opt.id, b);
      focusLayerBar.appendChild(b);
    }

    const focusTxGrid = document.createElement('div');
    focusTxGrid.className = 'focus-tx-grid';

    const focusStatusText = document.createElement('div');
    focusStatusText.className = 'focus-status';
    focusStatusText.setAttribute('role', 'status');
    focusStatusText.setAttribute('aria-live', 'polite');

    focusTxPane.append(focusTxHead, focusLayerBar, focusTxGrid, focusStatusText);
    dialog.append(focusStage, focusTxPane);

    dialog.addEventListener('close', () => {
      this.#stopAudio();
      this.#clearModalStreams();
      this.#dialogMode = null;
      this.#manualFullscreen = false;
      this.#hudHidden = false;
      this.#render();
    });

    card.append(header, scenesBar, emptyBanner, matrixLayout, statusBar);
    this.shadowRoot.append(style, card, dialog);

    this.#dom = {
      title,
      modeBadge,
      headerAudioBtn,
      allRxBtn,
      streamBtn,
      scenesBar,
      emptyBanner,
      matrixLayout,
      rxTargetHint,
      rxGrid,
      txHint,
      layerBar,
      layerBtns,
      txGrid,
      statusText,
      dialog,
      focusHud,
      focusHead,
      focusTitle,
      focusSourceBadge,
      focusHdBadge,
      focusAudioBtn,
      focusFollowBtn,
      focusHdBtn,
      focusAudioBar,
      volInput,
      volReadout,
      focusAudioStatusBadge,
      audioSettingsDetails,
      offsetInput,
      offsetReadout,
      pcmEngineBtn,
      mp3EngineBtn,
      underrunBanner,
      focusImg,
      focusPlaceholder,
      focusTxPane,
      focusTxLayerBadge,
      focusLayerBar,
      focusLayerBtns,
      focusTxGrid,
      focusStatusText,
    };
  }

  #setStatus(msg) {
    this.#statusMessage = msg;
    if (this.#dom.statusText) this.#dom.statusText.textContent = msg;
    if (this.#dom.focusStatusText) this.#dom.focusStatusText.textContent = msg;
  }

  #stopPolling() {
    if (this.#timerId !== null) {
      clearInterval(this.#timerId);
      this.#timerId = null;
    }
  }

  #restartPolling() {
    this.#stopPolling();
    const needsSnapshotTicker = !this.#liveMode;
    if (!this.isConnected || !needsSnapshotTicker || !this.#inViewport || !this.#tabVisible) {
      return;
    }
    this.#timerId = setInterval(() => {
      if (!this.#inViewport || !this.#tabVisible || this.#liveMode) return;
      this.#snapshotTick = Date.now();
      this.#refreshAllCardImages();
    }, this.#config.refresh_interval * 1000);
  }

  #getImageHealth(img) {
    let st = this.#imgHealth.get(img);
    if (!st) {
      st = {
        failures: 0,
        retryNonce: 0,
        retryTimer: null,
        stallTimer: null,
        reprobeAt: 0,
        lastLoadAt: 0,
        camId: '',
        wantLive: false,
        highRes: false,
        label: '',
        placeholder: null,
        usingFallbackSnap: false,
      };
      this.#imgHealth.set(img, st);
    }
    return st;
  }

  #clearImageTimers(st) {
    if (st.retryTimer !== null) {
      clearTimeout(st.retryTimer);
      st.retryTimer = null;
    }
    if (st.stallTimer !== null) {
      clearTimeout(st.stallTimer);
      st.stallTimer = null;
    }
  }

  #resetAllImageHealth() {
    const imgs = [];
    for (const e of this.#rxEls.values()) if (e.img) imgs.push(e.img);
    for (const e of this.#txEls.values()) if (e.img) imgs.push(e.img);
    for (const e of this.#modalTxEls.values()) if (e.img) imgs.push(e.img);
    if (this.#dom.focusImg) imgs.push(this.#dom.focusImg);
    for (const img of imgs) {
      const st = this.#imgHealth.get(img);
      if (st) {
        this.#clearImageTimers(st);
        st.failures = 0;
        st.reprobeAt = 0;
        st.usingFallbackSnap = false;
      }
    }
  }

  #bindImageWatchdog(img, placeholder) {
    const st = this.#getImageHealth(img);
    st.placeholder = placeholder || null;

    img.addEventListener('load', () => {
      this.#clearImageTimers(st);
      st.failures = 0;
      st.lastLoadAt = Date.now();
      img.hidden = false;
      if (st.placeholder) st.placeholder.hidden = true;
    });

    img.addEventListener('error', () => {
      if (!img.getAttribute('src')) return;
      this.#handleImageFailure(img);
    });
  }

  #handleImageFailure(img) {
    const st = this.#getImageHealth(img);
    this.#clearImageTimers(st);
    if (!this.isConnected || !this.#tabVisible || !st.camId) return;
    if (img !== this.#dom.focusImg && !this.#inViewport && this.#dialogMode === null) return;

    st.failures += 1;
    if (st.wantLive && st.failures >= IMG_LIVE_FALLBACK_AFTER) {
      st.usingFallbackSnap = true;
      st.reprobeAt = Date.now() + IMG_LIVE_REPROBE_MS;
    }

    img.hidden = true;
    if (st.placeholder) {
      st.placeholder.hidden = false;
      st.placeholder.textContent = st.usingFallbackSnap ? 'Restoring preview...' : 'Reconnecting...';
    }

    const delay = IMG_RETRY_BACKOFF_MS[Math.min(st.failures - 1, IMG_RETRY_BACKOFF_MS.length - 1)];
    st.retryTimer = setTimeout(() => {
      st.retryTimer = null;
      this.#retryImageNow(img);
    }, delay);
  }

  #retryImageNow(img) {
    const st = this.#getImageHealth(img);
    if (!this.isConnected || !this.#tabVisible || !st.camId) return;
    if (img !== this.#dom.focusImg && !this.#inViewport && this.#dialogMode === null) return;

    const latestCam = this.#hass?.states?.[st.camId] || null;
    if (!latestCam) return;

    if (st.usingFallbackSnap && st.wantLive && Date.now() >= st.reprobeAt) {
      st.usingFallbackSnap = false;
      st.reprobeAt = 0;
    }

    st.retryNonce += 1;
    const useLiveNow = st.wantLive && !st.usingFallbackSnap;
    const tick = useLiveNow ? this.#snapshotTick : Date.now();
    const url = buildCameraUrl(latestCam, useLiveNow, tick, st.highRes, st.retryNonce);
    this.#assignImageUrl(img, url, useLiveNow, st.camId, st.wantLive, st.highRes, st.label);
  }

  #assignImageUrl(img, url, useLiveNow, camId, wantLive, highRes, label) {
    const st = this.#getImageHealth(img);
    this.#clearImageTimers(st);
    st.camId = camId;
    st.wantLive = wantLive;
    st.highRes = highRes;
    st.label = label;
    img.dataset.streamUrl = useLiveNow ? url : '';
    img.dataset.activeUrl = url;
    img.dataset.camId = camId;
    img.src = url;

    const stallMs = useLiveNow ? IMG_LIVE_STALL_MS : IMG_SNAP_STALL_MS;
    st.stallTimer = setTimeout(() => {
      st.stallTimer = null;
      if (img.getAttribute('src') === url && img.naturalWidth === 0) {
        img.removeAttribute('src');
        delete img.dataset.streamUrl;
        delete img.dataset.activeUrl;
        this.#handleImageFailure(img);
      }
    }, stallMs);
  }

  #startHealthSweeper() {
    this.#stopHealthSweeper();
    this.#healthTimerId = setInterval(() => {
      if (!this.isConnected || !this.#tabVisible) return;
      const checkImg = (img) => {
        if (!img || !img.getAttribute('src')) return;
        const st = this.#imgHealth.get(img);
        if (!st || st.retryTimer !== null || st.stallTimer !== null) return;
        if (img.complete && img.naturalWidth === 0) {
          this.#handleImageFailure(img);
        } else if (st.usingFallbackSnap && st.wantLive && Date.now() >= st.reprobeAt) {
          this.#retryImageNow(img);
        }
      };
      if (this.#dialogMode !== null) {
        checkImg(this.#dom.focusImg);
        for (const e of this.#modalTxEls.values()) checkImg(e.img);
      } else if (this.#inViewport) {
        for (const e of this.#rxEls.values()) checkImg(e.img);
        for (const e of this.#txEls.values()) checkImg(e.img);
      }
    }, IMG_SWEEP_INTERVAL_MS);
  }

  #stopHealthSweeper() {
    if (this.#healthTimerId !== null) {
      clearInterval(this.#healthTimerId);
      this.#healthTimerId = null;
    }
  }

  #shouldUseModalTxSnapshot(sourceCount) {
    const isHttp = typeof window !== 'undefined' && window.location?.protocol === 'http:';
    return isHttp && sourceCount > 3;
  }

  #syncModalSnapTimer(needed) {
    if (!needed) {
      this.#stopModalSnapTimer();
      return;
    }
    if (this.#modalSnapTimerId !== null) return;
    this.#modalSnapTimerId = setInterval(() => {
      if (!this.isConnected || !this.#tabVisible || this.#dialogMode !== 'rx') {
        this.#stopModalSnapTimer();
        return;
      }
      this.#modalSnapTick = Date.now();
      this.#render();
    }, MODAL_SNAP_REFRESH_MS);
  }

  #stopModalSnapTimer() {
    if (this.#modalSnapTimerId !== null) {
      clearInterval(this.#modalSnapTimerId);
      this.#modalSnapTimerId = null;
    }
  }

  #detachImage(img) {
    if (!img) return;
    const st = this.#imgHealth.get(img);
    if (st) {
      this.#clearImageTimers(st);
      st.camId = '';
    }
    delete img.dataset.streamUrl;
    delete img.dataset.activeUrl;
    delete img.dataset.snapTick;
    img.removeAttribute('src');
  }

  #pauseAllMainGridStreams() {
    for (const entry of this.#rxEls.values()) this.#detachImage(entry.img);
    for (const entry of this.#txEls.values()) this.#detachImage(entry.img);
  }

  #clearModalTxStreams() {
    for (const entry of this.#modalTxEls.values()) this.#detachImage(entry.img);
  }

  #clearModalStreams() {
    this.#stopModalSnapTimer();
    this.#detachImage(this.#dom.focusImg);
    if (this.#dom.focusImg) this.#dom.focusImg.hidden = false;
    if (this.#dom.focusPlaceholder) this.#dom.focusPlaceholder.hidden = true;
    this.#clearModalTxStreams();
  }

  #syncStreamActivity() {
    const active = this.#inViewport && this.#tabVisible && this.isConnected;
    if (!active) {
      this.#stopPolling();
      this.#stopModalSnapTimer();
      this.#stopAudio();
      if (this.#liveMode) this.#pauseAllMainGridStreams();
      if (this.#dialogMode !== null) this.#clearModalStreams();
      return;
    }
    this.#retryEpoch += 1;
    this.#snapshotTick = Date.now();
    this.#modalSnapTick = Date.now();
    this.#resetAllImageHealth();
    this.#restartPolling();
    this.#render();
  }

  #setAudioEngine(engine) {
    if (engine !== 'pcm' && engine !== 'mp3') return;
    if (this.#audioEngine === engine) return;
    this.#audioEngine = engine;
    try {
      localStorage.setItem(STORAGE_ENGINE_KEY, engine);
    } catch {}
    this.#setStatus(`Audio engine: ${engine.toUpperCase()}`);
    if (this.#audioWanted) {
      this.#startAudio();
    } else {
      this.#render();
    }
  }

  #syncAudioSettingReadout() {
    if (!this.#dom.offsetReadout) return;
    const isHd = this.#isLandscapeFullscreen();
    this.#dom.offsetReadout.textContent = isHd
      ? `${this.#avOffsetMs} ms (+60 HD)`
      : `${this.#avOffsetMs} ms`;
  }

  #applyAudioVolume() {
    const gainVal = this.#audioVolume / 100;
    if (this.#audioGain && this.#audioCtx) {
      try {
        this.#audioGain.gain.setTargetAtTime(gainVal, this.#audioCtx.currentTime, 0.02);
      } catch {
        this.#audioGain.gain.value = gainVal;
      }
    }
    if (this.#mp3Audio) {
      this.#mp3Audio.volume = gainVal;
    }
  }

  #unlockIosAudioSession() {
    if (typeof navigator !== 'undefined' && navigator.audioSession) {
      try {
        navigator.audioSession.type = 'playback';
      } catch {
        // Ignore on browsers blocking write
      }
    }
    // iOS 14-16 fallback: silent memory Blob WAV forces MediaPlayback channel over mute switch
    if (!this.#iosSilentAudio && typeof Audio !== 'undefined' && typeof URL !== 'undefined' && typeof URL.createObjectURL === 'function') {
      try {
        const wav = buildSilentWavBytes();
        const blob = new Blob([wav], { type: 'audio/wav' });
        const blobUrl = URL.createObjectURL(blob);
        const tag = new Audio(blobUrl);
        tag.loop = true;
        tag.setAttribute('playsinline', '');
        tag.volume = 0.01;
        this.#iosSilentBlobUrl = blobUrl;
        this.#iosSilentAudio = tag;
        Promise.resolve(tag.play()).catch(() => {});
      } catch {
        // Ignore in restricted/test DOM
      }
    }
  }

  #releaseIosSilentWav() {
    if (this.#iosSilentAudio) {
      try {
        this.#iosSilentAudio.pause();
        this.#iosSilentAudio.src = '';
      } catch {}
      this.#iosSilentAudio = null;
    }
    if (this.#iosSilentBlobUrl && typeof URL !== 'undefined' && typeof URL.revokeObjectURL === 'function') {
      try {
        URL.revokeObjectURL(this.#iosSilentBlobUrl);
      } catch {}
      this.#iosSilentBlobUrl = '';
    }
  }

  #getModalAudioStreamTarget(model) {
    if (this.#dialogMode === 'rx') {
      const rx = model.receivers.find((r) => r.entityId === this.#focusRxEntityId) || model.receivers[0];
      if (!rx) return null;
      return {
        kind: 'rx',
        key: rx.rxKey,
        follow: this.#followMode,
        followStatus: rx.followAudioStatus || 'ok',
        txStatus: rx.txAudioStatus || null,
      };
    }
    if (this.#dialogMode === 'tx') {
      const txKey = this.#focusTxKey || this.#focusTxIp;
      if (!txKey) return null;
      return {
        kind: 'tx',
        key: txKey,
        follow: 'direct',
        followStatus: 'ok',
        txStatus: null,
      };
    }
    // Main dashboard header audio monitor targets currently selected RX
    const rx = this.#getSelectedReceiver(model.receivers);
    if (!rx) return null;
    return {
      kind: 'rx',
      key: rx.rxKey,
      follow: this.#followMode,
      followStatus: rx.followAudioStatus || 'ok',
      txStatus: rx.txAudioStatus || null,
    };
  }

  #clearAudioUnlockListener() {
    if (this.#audioUnlockCleanup) {
      this.#audioUnlockCleanup();
      this.#audioUnlockCleanup = null;
    }
  }

  #armAudioUnlockListener() {
    this.#clearAudioUnlockListener();
    const unlock = () => {
      this.#clearAudioUnlockListener();
      if (this.#audioCtx && this.#audioCtx.state === 'suspended' && typeof this.#audioCtx.resume === 'function') {
        Promise.resolve(this.#audioCtx.resume())
          .then(() => {
            if (this.#audioCtx?.state === 'running' && this.#audioWanted) {
              this.#audioRuntimeNote = '';
              this.#render();
            }
          })
          .catch(() => {});
      }
    };
    const opts = { capture: true, once: true };
    document.addEventListener('pointerdown', unlock, opts);
    document.addEventListener('keydown', unlock, opts);
    this.#audioUnlockCleanup = () => {
      document.removeEventListener('pointerdown', unlock, opts);
      document.removeEventListener('keydown', unlock, opts);
    };
  }

  #recordUnderrunAndCheckFallback() {
    const now = Date.now();
    this.#underrunTimestamps = this.#underrunTimestamps.filter((ts) => now - ts <= 10000);
    this.#underrunTimestamps.push(now);
    if (
      this.#underrunTimestamps.length >= 3 &&
      this.#audioEngine === 'pcm' &&
      !this.#underrunBannerDismissed &&
      this.#dom.underrunBanner
    ) {
      this.#dom.underrunBanner.hidden = false;
    }
  }

  #schedulePcmBlock(chL, chR, frames) {
    if (!this.#audioCtx || !this.#audioGain || frames <= 0) return;
    const ctx = this.#audioCtx;
    const queuedMs = this.#nextPlayTime > 0 ? (this.#nextPlayTime - ctx.currentTime) * 1000 : -1;
    if (this.#nextPlayTime > 0 && queuedMs < 0) {
      this.#recordUnderrunAndCheckFallback();
    }

    const decision = computeWatermarkDecision(queuedMs, this.#avOffsetMs, this.#isLandscapeFullscreen());
    if (decision.action === 'underrun_reset' || decision.action === 'overflow_reset' || this.#nextPlayTime <= 0) {
      this.#nextPlayTime = ctx.currentTime + decision.targetMs / 1000;
    }

    const buffer = ctx.createBuffer(2, frames, 48000);
    if (typeof buffer.copyToChannel === 'function') {
      buffer.copyToChannel(chL, 0);
      buffer.copyToChannel(chR, 1);
    } else {
      buffer.getChannelData(0).set(chL);
      buffer.getChannelData(1).set(chR);
    }

    const src = ctx.createBufferSource();
    src.buffer = buffer;
    if (src.playbackRate) {
      src.playbackRate.value = decision.playbackRate;
    }
    src.connect(this.#audioGain);
    src.start(this.#nextPlayTime);
    this.#nextPlayTime += (frames / 48000) / decision.playbackRate;
  }

  #teardownAudioTransportOnly() {
    if (this.#reconnectTimer !== null) {
      clearTimeout(this.#reconnectTimer);
      this.#reconnectTimer = null;
    }
    if (this.#audioAbortCtrl) {
      this.#audioAbortCtrl.abort();
      this.#audioAbortCtrl = null;
    }
    this.#pcmDecoder.reset();
    this.#nextPlayTime = 0;

    if (this.#mp3Audio) {
      try {
        this.#mp3Audio.pause();
        this.#mp3Audio.removeAttribute('src');
        this.#mp3Audio.src = '';
        if (typeof this.#mp3Audio.load === 'function') this.#mp3Audio.load();
      } catch {}
      this.#mp3Audio = null;
    }

    if (this.#audioCtx) {
      const ctx = this.#audioCtx;
      this.#audioCtx = null;
      this.#audioGain = null;
      if (typeof ctx.close === 'function') {
        ctx.close().catch(() => {});
      }
    }
    this.#releaseIosSilentWav();
  }

  #stopAudio(runtimeNote = '') {
    this.#clearAudioUnlockListener();
    this.#audioWanted = false;
    this.#audioPlaying = false;
    this.#audioConnecting = false;
    this.#audioRuntimeNote = runtimeNote;
    this.#pcmConsecutiveErrors = 0;
    this.#underrunTimestamps = [];
    if (this.#dom.underrunBanner) this.#dom.underrunBanner.hidden = true;
    this.#teardownAudioTransportOnly();
  }

  #scheduleReconnect(delayMs = 800) {
    if (!this.#audioWanted || !this.#tabVisible || !this.isConnected) return;
    if (this.#reconnectTimer !== null) clearTimeout(this.#reconnectTimer);
    this.#reconnectTimer = setTimeout(() => {
      this.#reconnectTimer = null;
      if (this.#audioWanted && this.#tabVisible && this.isConnected) {
        this.#startAudio();
      }
    }, delayMs);
  }

  #startAudio() {
    if (!this.#hass) return;
    const model = this.#discoverModel();
    const target = this.#getModalAudioStreamTarget(model);
    if (!target) {
      this.#stopAudio('No TX source');
      this.#render();
      return;
    }

    this.#teardownAudioTransportOnly();
    this.#audioWanted = true;
    this.#audioConnecting = true;
    this.#audioPlaying = false;
    this.#audioRuntimeNote = '';
    this.#unlockIosAudioSession();

    if (this.#audioEngine === 'mp3') {
      void this.#runMp3Engine(target);
    } else {
      void this.#runPcmEngine(target);
    }
  }

  async #runPcmEngine(target) {
    const AudioCtor = typeof window !== 'undefined' && (window.AudioContext || window.webkitAudioContext);
    if (!AudioCtor || typeof this.#hass?.fetchWithAuth !== 'function') {
      this.#stopAudio('Web Audio unsupported');
      this.#render();
      return;
    }

    const ctrl = new AbortController();
    this.#audioAbortCtrl = ctrl;
    const ctx = new AudioCtor();
    this.#audioCtx = ctx;

    // P3-11 Option B: auto-resume AudioContext after iOS 'interrupted' (call/Siri) ends
    if (typeof ctx.addEventListener === 'function') {
      ctx.addEventListener('statechange', () => {
        if (this.#audioCtx !== ctx || !this.#audioWanted || ctrl.signal.aborted) return;
        if (ctx.state === 'suspended' || ctx.state === 'interrupted') {
          if (this.#tabVisible && typeof ctx.resume === 'function') {
            Promise.resolve(ctx.resume())
              .then(() => {
                if (this.#audioCtx === ctx && ctx.state !== 'running' && ctx.state !== 'interrupted') {
                  this.#stopAudio('Playback paused by system');
                  this.#render();
                }
              })
              .catch(() => {
                if (this.#audioCtx === ctx && this.#tabVisible) {
                  this.#stopAudio('Playback paused by system');
                  this.#render();
                }
              });
          }
        }
      });
    }

    if (ctx.state === 'suspended' && typeof ctx.resume === 'function') {
      await ctx.resume().catch(() => {});
    }
    if (ctx.state === 'suspended' && this.#audioWanted) {
      this.#audioRuntimeNote = '點擊啟用聲音';
      this.#armAudioUnlockListener();
      this.#render();
    }

    const gain = ctx.createGain();
    gain.gain.value = this.#audioVolume / 100;
    gain.connect(ctx.destination);
    this.#audioGain = gain;
    this.#pcmDecoder.reset();
    this.#nextPlayTime = 0;

    const url = target.kind === 'rx'
      ? `/api/aavara_avoip/audio/rx/${encodeURIComponent(target.key)}.pcm?follow=${encodeURIComponent(target.follow)}`
      : `/api/aavara_avoip/audio/tx/${encodeURIComponent(target.key)}.pcm`;

    try {
      // Mandatory fresh fetchWithAuth on every connect/reconnect so HA refreshes expired Bearer tokens
      const res = await this.#hass.fetchWithAuth(url, { signal: ctrl.signal, cache: 'no-store' });
      if (!res.ok || !res.body) {
        throw new Error(`HTTP ${res.status}`);
      }
      this.#audioConnecting = false;
      this.#audioPlaying = true;
      this.#pcmConsecutiveErrors = 0;
      this.#render();

      const reader = res.body.getReader();
      while (this.#audioWanted && !ctrl.signal.aborted && this.#audioAbortCtrl === ctrl) {
        const { done, value } = await reader.read();
        if (done) break;
        if (!value || value.byteLength === 0) continue;
        const { frames, chL, chR } = this.#pcmDecoder.decode(value);
        if (frames > 0) {
          this.#schedulePcmBlock(chL, chR, frames);
        }
      }
      if (this.#audioWanted && !ctrl.signal.aborted && this.#audioAbortCtrl === ctrl) {
        this.#audioPlaying = false;
        this.#scheduleReconnect(800);
      }
    } catch (err) {
      if (!ctrl.signal.aborted && this.#audioAbortCtrl === ctrl && this.#audioWanted) {
        this.#audioPlaying = false;
        this.#audioConnecting = false;
        this.#pcmConsecutiveErrors += 1;
        if (this.#pcmConsecutiveErrors >= PCM_FALLBACK_ERROR_LIMIT && this.#audioEngine === 'pcm') {
          this.#pcmConsecutiveErrors = 0;
          this.#audioRuntimeNote = 'PCM 異常，自動切換 MP3';
          this.#setStatus('PCM failed — auto-switching to MP3');
          void this.#runMp3Engine(target);
          return;
        }
        this.#audioRuntimeNote = err?.message || 'Reconnecting...';
        this.#scheduleReconnect(1500);
      }
    } finally {
      if (this.#audioAbortCtrl === ctrl && !this.#audioWanted) {
        this.#render();
      }
    }
  }

  async #fetchMp3StreamUrl(target, signal) {
    const payload = target.kind === 'rx' ? { rx_key: target.key } : { tx_key: target.key };
    const res = await this.#hass.fetchWithAuth('/api/aavara_avoip/audio/stream_token', {
      method: 'POST',
      signal,
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify(payload),
    });
    if (!res.ok) throw new Error(`Token HTTP ${res.status}`);
    const json = await res.json();
    const token = json?.token || '';
    if (!token) throw new Error('Missing token');
    if (target.kind === 'rx') {
      return `/api/aavara_avoip/audio/rx/${encodeURIComponent(target.key)}.mp3?follow=${encodeURIComponent(target.follow)}&token=${encodeURIComponent(token)}`;
    }
    return `/api/aavara_avoip/audio/tx/${encodeURIComponent(target.key)}.mp3?token=${encodeURIComponent(token)}`;
  }

  async #runMp3Engine(target) {
    if (typeof this.#hass?.fetchWithAuth !== 'function' || typeof Audio === 'undefined') {
      this.#stopAudio('HTML5 Audio unsupported');
      this.#render();
      return;
    }

    const ctrl = new AbortController();
    this.#audioAbortCtrl = ctrl;

    try {
      const mp3Url = await this.#fetchMp3StreamUrl(target, ctrl.signal);
      if (ctrl.signal.aborted || this.#audioAbortCtrl !== ctrl || !this.#audioWanted) return;

      const audioEl = new Audio();
      audioEl.setAttribute('playsinline', '');
      audioEl.preload = 'none';
      audioEl.volume = this.#audioVolume / 100;
      this.#mp3Audio = audioEl;

      const onRecoverableError = () => {
        if (ctrl.signal.aborted || this.#mp3Audio !== audioEl || !this.#audioWanted) return;
        this.#audioPlaying = false;
        this.#audioConnecting = true;
        this.#render();
        this.#scheduleReconnect(1200);
      };

      audioEl.addEventListener('playing', () => {
        if (this.#mp3Audio !== audioEl) return;
        this.#audioConnecting = false;
        this.#audioPlaying = true;
        this.#audioRuntimeNote = '';
        this.#render();
      });
      audioEl.addEventListener('error', onRecoverableError);
      audioEl.addEventListener('stalled', onRecoverableError);

      audioEl.src = mp3Url;
      await Promise.resolve(audioEl.play());
      this.#audioConnecting = false;
      this.#audioPlaying = true;
      this.#render();
    } catch (err) {
      if (!ctrl.signal.aborted && this.#audioAbortCtrl === ctrl && this.#audioWanted) {
        this.#audioPlaying = false;
        this.#audioConnecting = false;
        this.#audioRuntimeNote = err?.message || 'MP3 error';
        this.#scheduleReconnect(1500);
      }
    }
  }

  #openRxFocusModal(rx) {
    if (!this.#dom.dialog || !rx) return;
    this.#stopAudio();
    this.#allRxSelected = false;
    this.#selectedRxId = rx.entityId;
    this.#focusRxEntityId = rx.entityId;
    this.#focusTxCamId = '';
    this.#focusTxKey = '';
    this.#focusTxIp = '';
    this.#dialogMode = 'rx';
    this.#manualFullscreen = false;
    this.#hudHidden = false;
    this.#pauseAllMainGridStreams();
    if (typeof this.#dom.dialog.showModal === 'function') {
      if (!this.#dom.dialog.open) this.#dom.dialog.showModal();
    } else {
      this.#dom.dialog.setAttribute('open', '');
    }
    this.#setStatus(`Viewing ${rx.name} — tap any TX below to switch`);
    if (this.#config.auto_audio && !this.#userMutedAudio) {
      this.#startAudio();
    }
    this.#render();
  }

  #openTxZoomModal(txInfo) {
    const camId = txInfo?.camera?.entity_id;
    if (!this.#dom.dialog || !camId) return;
    this.#stopAudio();
    this.#focusRxEntityId = '';
    this.#focusTxCamId = camId;
    this.#focusTxKey = txInfo.txKey || txInfo.ip || txInfo.channel || '';
    this.#focusTxIp = txInfo.ip || '';
    this.#focusTxLabel = txInfo.nodeName || 'TX Live';
    this.#dialogMode = 'tx';
    this.#manualFullscreen = true;
    this.#hudHidden = false;
    this.#pauseAllMainGridStreams();
    if (typeof this.#dom.dialog.showModal === 'function') {
      if (!this.#dom.dialog.open) this.#dom.dialog.showModal();
    } else {
      this.#dom.dialog.setAttribute('open', '');
    }
    if (this.#config.auto_audio && !this.#userMutedAudio) {
      this.#startAudio();
    }
    this.#render();
  }

  #closeFocusDialog() {
    this.#stopAudio();
    this.#clearModalStreams();
    this.#dialogMode = null;
    this.#manualFullscreen = false;
    this.#hudHidden = false;
    if (this.#dom.dialog) {
      if (typeof this.#dom.dialog.close === 'function') {
        if (this.#dom.dialog.open) this.#dom.dialog.close();
      } else {
        this.#dom.dialog.removeAttribute('open');
      }
    }
    this.#render();
  }

  #discoverModel() {
    const states = this.#hass?.states || {};
    const allStates = Object.values(states);

    let rxPlayers;
    if (this.#config.rx_entities) {
      rxPlayers = this.#config.rx_entities.map((id) => states[id]).filter(Boolean);
    } else {
      rxPlayers = allStates
        .filter((s) => {
          if (!s.entity_id.startsWith('media_player.')) return false;
          const a = s.attributes || {};
          return a.aavara_role === 'rx' || a.rx_label !== undefined;
        })
        .sort((a, b) => naturalCompare(a.attributes?.rx_label || getFriendlyName(a), b.attributes?.rx_label || getFriendlyName(b)));
    }

    const allCameras = allStates.filter((s) => s.entity_id.startsWith('camera.'));
    const allSelects = allStates.filter((s) => s.entity_id.startsWith('select.'));
    const usedCameraIds = new Set();

    const rawReceivers = rxPlayers.map((mp) => {
      const attrs = mp.attributes || {};
      const slug = mp.entity_id.replace(/^media_player\./, '');
      const cam = allCameras.find((c) => {
        const ca = c.attributes || {};
        if (attrs.rx_key && ca.rx_key === attrs.rx_key) return true;
        if (attrs.ip_address && ca.ip_address === attrs.ip_address && ca.aavara_role !== 'tx') return true;
        return c.entity_id === `camera.${slug}_video_preview`;
      });
      if (cam) usedCameraIds.add(cam.entity_id);

      const findSelect = (layer, suffixes) =>
        allSelects.find((s) => {
          const sa = s.attributes || {};
          if (attrs.rx_key && sa.rx_key === attrs.rx_key && sa.aavara_layer === layer) return true;
          if (attrs.ip_address && sa.ip_address === attrs.ip_address && sa.aavara_layer === layer) return true;
          return suffixes.some((sfx) => s.entity_id === `select.${slug}_${sfx}`);
        }) || null;

      return {
        entityId: mp.entity_id,
        rxKey: attrs.rx_key || attrs.rx_label || slug,
        ip: attrs.ip_address || '',
        stateObj: mp,
        name: getFriendlyName(mp),
        rxLabel: attrs.rx_label || '',
        followAudioStatus: attrs.follow_audio_status || 'ok',
        txAudioStatus: attrs.tx_audio_status || null,
        online: mp.state !== 'off' && mp.state !== 'unavailable',
        camera: cam || null,
        selectVideo: findSelect('video', ['video_source']),
        selectAudio: findSelect('audio', ['audio_source']),
        selectUsb: findSelect('usb', ['usb_kvm_source', 'usb_source']),
      };
    });

    // Deduplicate receivers by stable key / IP / entityId, preferring non-unavailable entities
    const rxDedup = new Map();
    for (const rx of rawReceivers) {
      const dKey = rx.rxKey || rx.ip || rx.entityId;
      const prev = rxDedup.get(dKey);
      if (!prev) {
        rxDedup.set(dKey, rx);
      } else {
        const prevAvail = prev.stateObj?.state !== 'unavailable';
        const curAvail = rx.stateObj?.state !== 'unavailable';
        if (curAvail && !prevAvail) rxDedup.set(dKey, rx);
      }
    }
    const receivers = Array.from(rxDedup.values());

    let txCameras;
    if (this.#config.tx_cameras) {
      txCameras = this.#config.tx_cameras.map((id) => states[id]).filter(Boolean);
    } else {
      txCameras = allCameras
        .filter((c) => {
          if (usedCameraIds.has(c.entity_id)) return false;
          const ca = c.attributes || {};
          if (ca.aavara_role === 'tx') return true;
          if (ca.aavara_role === 'rx') return false;
          return c.entity_id.endsWith('_video_preview') && !c.entity_id.includes('_rx_');
        })
        .sort((a, b) => naturalCompare(a.attributes?.channel || getFriendlyName(a), b.attributes?.channel || getFriendlyName(b)));
    }

    const firstRx = receivers[0]?.stateObj;
    const effectiveMode = firstRx?.attributes?.active_matrix_mode || 'traditional';
    const refSourceList = Array.isArray(firstRx?.attributes?.source_list) ? firstRx.attributes.source_list : [];

    const rawSources = txCameras.map((cam) => {
      const ca = cam.attributes || {};
      const ch = ca.channel ? String(ca.channel).padStart(4, '0') : '';
      const danteTxName = ca.dante_tx_name || '';
      const baseNodeName = ca.node_name || getFriendlyName(cam).replace(/\s*Video Preview$/i, '');
      const nodeName = effectiveMode === 'dante_av' && danteTxName ? danteTxName : baseNodeName;
      const sourceLabel = ca.source_label || (ch ? `${ch}: ${nodeName}` : nodeName);
      const rawOption = ca.active_source_option || (effectiveMode === 'dante_av' && danteTxName ? danteTxName : sourceLabel);
      const txInfo = {
        key: cam.entity_id,
        txKey: ca.tx_key || '',
        ip: ca.ip_address || '',
        camera: cam,
        channel: ch,
        nodeName,
        sourceLabel,
        danteTxName,
        sourceOption: rawOption,
        online: cam.state !== 'unavailable' && ca.online !== false,
      };
      txInfo.sourceOption = matchSourceOption(txInfo, refSourceList);
      return txInfo;
    });

    // Deduplicate TX sources by stable key / IP / entityId, preferring non-unavailable cameras
    const txDedup = new Map();
    for (const tx of rawSources) {
      const dKey = tx.txKey || tx.ip || tx.key;
      const prev = txDedup.get(dKey);
      if (!prev) {
        txDedup.set(dKey, tx);
      } else {
        const prevAvail = prev.camera?.state !== 'unavailable';
        const curAvail = tx.camera?.state !== 'unavailable';
        if (curAvail && !prevAvail) txDedup.set(dKey, tx);
      }
    }
    const sources = Array.from(txDedup.values());

    if (sources.length === 0 && refSourceList.length > 0) {
      for (const opt of refSourceList) {
        if (String(opt).startsWith('[Audio] ')) continue;
        sources.push({
          key: `src_${opt}`,
          camera: null,
          channel: extractChannelToken(opt),
          nodeName: String(opt).replace(/^\d{1,4}:\s*/, ''),
          sourceLabel: String(opt),
          danteTxName: '',
          sourceOption: String(opt),
          online: true,
        });
      }
    }

    const scenes = this.#config.show_scenes
      ? allStates
          .filter((s) => {
            if (!s.entity_id.startsWith('scene.')) return false;
            const sa = s.attributes || {};
            return sa.aavara_role === 'scene' || sa.scene_id !== undefined;
          })
          .sort((a, b) => naturalCompare(a.attributes?.scene_id || getFriendlyName(a), b.attributes?.scene_id || getFriendlyName(b)))
      : [];

    return { receivers, sources, scenes, effectiveMode };
  }

  #getSelectedReceiver(receivers) {
    if (!receivers.length) {
      this.#selectedRxId = '';
      return null;
    }
    const existing = receivers.find((r) => r.entityId === this.#selectedRxId);
    if (existing) return existing;
    this.#selectedRxId = receivers[0].entityId;
    return receivers[0];
  }

  #getReceiverActiveSource(rx) {
    if (!rx) return '';
    const attrs = rx.stateObj?.attributes || {};
    if (this.#activeLayer === 'video') {
      return rx.selectVideo?.state || attrs.channel_video || '';
    }
    if (this.#activeLayer === 'audio') {
      return rx.selectAudio?.state || attrs.sound_mode || attrs.dante_subscribed_tx_audio || attrs.channel_audio || '';
    }
    if (this.#activeLayer === 'usb') {
      return rx.selectUsb?.state || attrs.channel_usb || '';
    }
    return attrs.source || attrs.channel_video || '';
  }

  #isTxActiveOnRx(tx, activeValue) {
    if (!activeValue) return false;
    const act = String(activeValue).trim();
    const candidates = [tx.sourceOption, tx.sourceLabel, tx.danteTxName, tx.nodeName, tx.channel, tx.ip].filter(Boolean);
    if (candidates.some((c) => c === act)) return true;
    const actCh = extractChannelToken(act);
    if (actCh && tx.channel && actCh === tx.channel) return true;
    return false;
  }

  async #routeSourceForReceivers(tx, explicitTargets = null) {
    if (!this.#hass) return;
    const { receivers } = this.#discoverModel();
    const targets = explicitTargets
      ? explicitTargets
      : (this.#allRxSelected ? receivers : receivers.filter((r) => r.entityId === this.#selectedRxId));

    if (!targets.length) {
      this.#setStatus('Select a receiver (RX) first');
      return;
    }

    const calls = targets.map((rx) => {
      const attrs = rx.stateObj?.attributes || {};
      const rxTarget = rx.ip || rx.rxKey;
      const discreteCh = tx.channel || tx.sourceOption;

      if (this.#activeLayer === 'video') {
        if (rx.selectVideo) {
          const opt = matchSourceOption(tx, rx.selectVideo.attributes?.options);
          return this.#hass.callService('select', 'select_option', {
            entity_id: rx.selectVideo.entity_id,
            option: opt,
          });
        }
        return this.#hass.callService('aavara_avoip', 'switch_discrete', {
          rx: rxTarget,
          channel: discreteCh,
          layer: 'video',
        });
      }
      if (this.#activeLayer === 'audio') {
        if (rx.selectAudio) {
          const opt = matchSourceOption(tx, rx.selectAudio.attributes?.options);
          return this.#hass.callService('select', 'select_option', {
            entity_id: rx.selectAudio.entity_id,
            option: opt,
          });
        }
        if (Array.isArray(attrs.sound_mode_list) && attrs.sound_mode_list.length > 0) {
          const opt = matchSourceOption(tx, attrs.sound_mode_list);
          return this.#hass.callService('media_player', 'select_sound_mode', {
            entity_id: rx.entityId,
            sound_mode: opt,
          });
        }
        return this.#hass.callService('aavara_avoip', 'switch_discrete', {
          rx: rxTarget,
          channel: discreteCh,
          layer: 'audio',
        });
      }
      if (this.#activeLayer === 'usb') {
        if (rx.selectUsb) {
          const opt = matchSourceOption(tx, rx.selectUsb.attributes?.options);
          return this.#hass.callService('select', 'select_option', {
            entity_id: rx.selectUsb.entity_id,
            option: opt,
          });
        }
        return this.#hass.callService('aavara_avoip', 'switch_discrete', {
          rx: rxTarget,
          channel: discreteCh,
          layer: 'usb',
        });
      }
      const opt = matchSourceOption(tx, attrs.source_list);
      return this.#hass.callService('media_player', 'select_source', {
        entity_id: rx.entityId,
        source: opt,
      });
    });

    const targetLabel = !explicitTargets && this.#allRxSelected ? `All RX (${targets.length})` : targets[0].name;
    this.#setStatus(`Switching ${targetLabel} [${this.#activeLayer.toUpperCase()}] -> ${tx.nodeName}...`);
    try {
      await Promise.all(calls);
      this.#setStatus(`Routed ${targetLabel} -> ${tx.nodeName}`);
    } catch (err) {
      this.#setStatus(`Switch failed: ${err?.message || err}`);
    }
  }

  async #callPower(rx, turnOn) {
    if (!this.#hass) return;
    const svc = turnOn ? 'turn_on' : 'turn_off';
    this.#setStatus(`Sending CEC ${turnOn ? 'Power On' : 'Standby'} to ${rx.name}...`);
    try {
      await this.#hass.callService('media_player', svc, { entity_id: rx.entityId });
      this.#setStatus(`CEC ${turnOn ? 'Power On' : 'Standby'} sent -> ${rx.name}`);
    } catch (err) {
      this.#setStatus(`CEC failed: ${err?.message || err}`);
    }
  }

  async #activateScene(sceneState) {
    if (!this.#hass) return;
    const name = getFriendlyName(sceneState);
    this.#setStatus(`Recalling scene: ${name}...`);
    try {
      await this.#hass.callService('scene', 'turn_on', { entity_id: sceneState.entity_id });
      this.#setStatus(`Scene activated: ${name}`);
    } catch (err) {
      this.#setStatus(`Scene failed: ${err?.message || err}`);
    }
  }

  #createNodeCardDom(isRx, showZoom = true) {
    const card = document.createElement('article');
    card.className = 'node-card';

    const previewWrap = document.createElement('div');
    previewWrap.className = 'preview-wrap';

    const previewBtn = document.createElement('button');
    previewBtn.type = 'button';
    previewBtn.className = 'preview-trigger';

    const img = document.createElement('img');
    img.className = 'preview-img';
    img.loading = 'lazy';
    img.decoding = 'async';

    const placeholder = document.createElement('div');
    placeholder.className = 'preview-placeholder';
    placeholder.hidden = true;
    placeholder.textContent = 'No Preview';

    previewBtn.append(img, placeholder);
    this.#bindImageWatchdog(img, placeholder);

    const topTag = document.createElement('span');
    topTag.className = 'top-tag';

    let zoomBtn = null;
    if (showZoom) {
      zoomBtn = document.createElement('button');
      zoomBtn.type = 'button';
      zoomBtn.className = 'zoom-btn';
      zoomBtn.textContent = '⤢';
      previewWrap.append(previewBtn, topTag, zoomBtn);
    } else {
      previewWrap.append(previewBtn, topTag);
    }

    const body = document.createElement('div');
    body.className = 'card-body';

    const selectBtn = document.createElement('button');
    selectBtn.type = 'button';
    selectBtn.className = 'card-select-btn';

    const row = document.createElement('div');
    row.className = 'card-row';
    const nameEl = document.createElement('span');
    nameEl.className = 'node-name';
    const dot = document.createElement('span');
    dot.className = 'status-dot';
    row.append(nameEl, dot);

    const subMeta = document.createElement('div');
    subMeta.className = 'sub-meta';
    selectBtn.append(row, subMeta);

    body.appendChild(selectBtn);

    let cecOnBtn = null;
    let cecOffBtn = null;
    if (isRx) {
      const cecRow = document.createElement('div');
      cecRow.className = 'cec-row';
      cecOnBtn = document.createElement('button');
      cecOnBtn.type = 'button';
      cecOnBtn.className = 'mini-btn';
      cecOnBtn.textContent = 'TV On';
      cecOffBtn = document.createElement('button');
      cecOffBtn.type = 'button';
      cecOffBtn.className = 'mini-btn';
      cecOffBtn.textContent = 'Standby';
      cecRow.append(cecOnBtn, cecOffBtn);
      body.appendChild(cecRow);
    }

    card.append(previewWrap, body);
    return {
      card,
      previewBtn,
      img,
      placeholder,
      topTag,
      zoomBtn,
      selectBtn,
      nameEl,
      dot,
      subMeta,
      cecOnBtn,
      cecOffBtn,
      dataRef: null,
    };
  }

  #applyCameraImage(entry, camState, label, forcePause = false, forceLive = null, customTick = null) {
    if (!camState || camState.state === 'unavailable' || camState.state === 'unknown') {
      this.#detachImage(entry.img);
      entry.img.hidden = true;
      entry.placeholder.hidden = false;
      entry.placeholder.textContent = camState ? 'Offline / Reconnecting...' : (label || 'Camera Disabled');
      if (entry.zoomBtn) entry.zoomBtn.hidden = true;
      return;
    }

    const st = this.#getImageHealth(entry.img);
    if (st.retryTimer === null) {
      entry.placeholder.hidden = true;
      entry.img.hidden = false;
    }
    entry.img.alt = label;
    if (entry.zoomBtn) entry.zoomBtn.hidden = false;

    const wantLive = forceLive === null ? this.#liveMode : Boolean(forceLive);
    if (forcePause || !this.#inViewport || !this.#tabVisible) {
      if (wantLive || forcePause) {
        this.#detachImage(entry.img);
      }
      return;
    }

    // If waiting for self-healing retry backoff, let timer fire cleanly
    if (st.retryTimer !== null) return;

    if (st.usingFallbackSnap && wantLive && Date.now() >= st.reprobeAt) {
      st.usingFallbackSnap = false;
      st.reprobeAt = 0;
    }

    const useLiveNow = wantLive && !st.usingFallbackSnap;
    const tick = customTick !== null ? customTick : this.#snapshotTick;
    const url = buildCameraUrl(camState, useLiveNow, tick, false, st.retryNonce + this.#retryEpoch);
    if (useLiveNow) {
      if (entry.img.dataset.streamUrl !== url) {
        this.#assignImageUrl(entry.img, url, true, camState.entity_id, wantLive, false, label);
      }
    } else {
      const snapKey = `${tick}_${this.#retryEpoch}`;
      if (entry.img.dataset.snapTick !== snapKey || entry.img.dataset.camId !== camState.entity_id) {
        entry.img.dataset.snapTick = snapKey;
        this.#assignImageUrl(entry.img, url, false, camState.entity_id, wantLive, false, label);
      }
    }
  }

  #refreshAllCardImages() {
    if (!this.#hass) return;
    const states = this.#hass.states || {};
    const pauseMainGrid = this.#dialogMode !== null;
    for (const entry of this.#rxEls.values()) {
      const camId = entry.dataRef?.camera?.entity_id;
      this.#applyCameraImage(entry, camId ? states[camId] : null, entry.dataRef?.name || 'RX', pauseMainGrid);
    }
    for (const entry of this.#txEls.values()) {
      const camId = entry.dataRef?.camera?.entity_id;
      this.#applyCameraImage(entry, camId ? states[camId] : null, entry.dataRef?.nodeName || 'TX', pauseMainGrid);
    }
  }

  #syncContainers(model) {
    const sig = [
      model.scenes.map((s) => s.entity_id).join(','),
      model.receivers.map((r) => `${r.entityId}|${r.camera?.entity_id || ''}`).join(','),
      model.sources.map((t) => `${t.key}|${t.camera?.entity_id || ''}`).join(','),
    ].join('::');

    if (sig !== this.#lastStructureSig) {
      this.#lastStructureSig = sig;

      this.#sceneEls.clear();
      const sceneNodes = model.scenes.map((sc) => {
        const btn = document.createElement('button');
        btn.type = 'button';
        btn.className = 'pill-btn';
        btn.textContent = getFriendlyName(sc);
        btn.addEventListener('click', () => {
          if (entry.stateRef) this.#activateScene(entry.stateRef);
        });
        const entry = { btn, stateRef: sc };
        this.#sceneEls.set(sc.entity_id, entry);
        return btn;
      });
      this.#dom.scenesBar.replaceChildren(...sceneNodes);

      this.#rxEls.clear();
      const rxNodes = model.receivers.map((rx) => {
        const ui = this.#createNodeCardDom(true, true);
        ui.dataRef = rx;
        ui.previewBtn.addEventListener('click', () => {
          if (ui.dataRef) this.#openRxFocusModal(ui.dataRef);
        });
        ui.selectBtn.addEventListener('click', () => {
          const prevRx = this.#selectedRxId;
          this.#allRxSelected = false;
          this.#selectedRxId = rx.entityId;
          this.#setStatus(`Target display: ${rx.name}`);
          if (this.#audioWanted && this.#dialogMode === null && prevRx !== rx.entityId) {
            this.#startAudio();
          }
          this.#render();
        });
        ui.zoomBtn?.addEventListener('click', (ev) => {
          ev.stopPropagation();
          if (ui.dataRef) this.#openRxFocusModal(ui.dataRef);
        });
        ui.cecOnBtn?.addEventListener('click', (ev) => {
          ev.stopPropagation();
          if (ui.dataRef) this.#callPower(ui.dataRef, true);
        });
        ui.cecOffBtn?.addEventListener('click', (ev) => {
          ev.stopPropagation();
          if (ui.dataRef) this.#callPower(ui.dataRef, false);
        });
        this.#rxEls.set(rx.entityId, ui);
        return ui.card;
      });
      this.#dom.rxGrid.replaceChildren(...rxNodes);

      this.#txEls.clear();
      const txNodes = model.sources.map((tx) => {
        const ui = this.#createNodeCardDom(false, true);
        ui.dataRef = tx;
        const routeAction = () => {
          if (ui.dataRef) this.#routeSourceForReceivers(ui.dataRef);
        };
        ui.previewBtn.addEventListener('click', routeAction);
        ui.selectBtn.addEventListener('click', routeAction);
        ui.zoomBtn?.addEventListener('click', (ev) => {
          ev.stopPropagation();
          if (ui.dataRef?.camera) {
            this.#openTxZoomModal(ui.dataRef);
          }
        });
        this.#txEls.set(tx.key, ui);
        return ui.card;
      });
      this.#dom.txGrid.replaceChildren(...txNodes);
    }

    // Modal TX grid sync
    const modalTxSig = model.sources.map((t) => `${t.key}|${t.camera?.entity_id || ''}`).join(',');
    if (modalTxSig !== this.#lastModalTxSig) {
      this.#lastModalTxSig = modalTxSig;
      this.#modalTxEls.clear();
      const modalTxNodes = model.sources.map((tx) => {
        const ui = this.#createNodeCardDom(false, false);
        ui.dataRef = tx;
        const routeFocused = () => {
          const curModel = this.#discoverModel();
          const focusedRx = curModel.receivers.find((r) => r.entityId === this.#focusRxEntityId);
          if (ui.dataRef && focusedRx) {
            this.#routeSourceForReceivers(ui.dataRef, [focusedRx]);
          }
        };
        ui.previewBtn.addEventListener('click', routeFocused);
        ui.selectBtn.addEventListener('click', routeFocused);
        this.#modalTxEls.set(tx.key, ui);
        return ui.card;
      });
      this.#dom.focusTxGrid.replaceChildren(...modalTxNodes);
    }
  }

  #syncModalAudioUi(target) {
    if (!this.#dom.focusAudioBtn) return;

    const txSt = target?.txStatus || null;
    const isTripped = Boolean(txSt?.tripped || txSt?.state === 'tripped');
    const isStreamOff = Boolean(
      txSt && (txSt.enabled === false || txSt.state === 'disabled' || txSt.state === 'unsupported')
    );
    const isThirdPartyDante = target?.kind === 'rx' && target?.follow === 'audio' && target?.followStatus === 'third_party_dante_source';
    const isNonPcm = Boolean(txSt && txSt.pcm_ready === false && txSt.input_type === 'compressed');
    const isMultiCh = Boolean(txSt && Number(txSt.input_channels) > 2);
    const disabled = !target || isTripped || isStreamOff;

    this.#dom.focusAudioBtn.setAttribute('aria-pressed', String(this.#audioWanted));
    if (disabled) {
      this.#dom.focusAudioBtn.setAttribute('aria-disabled', 'true');
    } else {
      this.#dom.focusAudioBtn.removeAttribute('aria-disabled');
    }
    this.#dom.focusAudioBtn.textContent = this.#audioWanted ? '🔊' : '🔇';

    this.#dom.focusFollowBtn.hidden = target?.kind !== 'rx';
    this.#dom.focusFollowBtn.textContent = this.#followMode === 'video' ? 'Follow: Video' : 'Follow: Audio';
    this.#dom.focusFollowBtn.setAttribute('aria-pressed', String(this.#followMode === 'video'));

    this.#dom.pcmEngineBtn.setAttribute('aria-pressed', String(this.#audioEngine === 'pcm'));
    this.#dom.mp3EngineBtn.setAttribute('aria-pressed', String(this.#audioEngine === 'mp3'));
    this.#syncAudioSettingReadout();

    let badgeText = 'Audio Off';
    let badgeClass = 'badge';
    if (isTripped) {
      badgeText = 'Tripped';
      badgeClass = 'badge err';
    } else if (isStreamOff) {
      badgeText = 'Stream Off';
      badgeClass = 'badge err';
    } else if (isThirdPartyDante) {
      badgeText = '3rd-Party Dante (Switch to Video)';
      badgeClass = 'badge warn';
    } else if (isNonPcm) {
      badgeText = 'Non-PCM / Muted';
      badgeClass = 'badge warn';
    } else if (this.#audioConnecting) {
      badgeText = `Connecting ${this.#audioEngine.toUpperCase()}...`;
      badgeClass = 'badge';
    } else if (this.#audioPlaying) {
      badgeText = isMultiCh
        ? `Multi-Ch Notice (${txSt.input_channels}ch)`
        : `${this.#audioEngine.toUpperCase()} Live`;
      badgeClass = isMultiCh ? 'badge warn' : 'badge live';
    } else if (this.#audioRuntimeNote) {
      badgeText = this.#audioRuntimeNote;
      badgeClass = 'badge warn';
    } else if (isMultiCh) {
      badgeText = `Multi-Ch Notice (${txSt.input_channels}ch)`;
      badgeClass = 'badge warn';
    }

    this.#dom.focusAudioStatusBadge.textContent = badgeText;
    this.#dom.focusAudioStatusBadge.className = badgeClass;
  }

  #renderModal(model) {
    const dlg = this.#dom.dialog;
    if (!dlg) return;

    if (this.#dialogMode === null) {
      dlg.classList.remove('landscape-hd');
      this.#dom.focusHud.classList.remove('hud-hidden');
      this.#syncModalAudioUi(null);
      this.#clearModalStreams();
      return;
    }

    const states = this.#hass?.states || {};
    const landscapeHd = this.#isLandscapeFullscreen();
    dlg.classList.toggle('landscape-hd', landscapeHd);
    this.#dom.focusHud.classList.toggle('hud-hidden', landscapeHd && this.#hudHidden);
    this.#dom.focusHdBtn.setAttribute('aria-pressed', String(this.#manualFullscreen));
    this.#dom.focusHdBadge.hidden = !landscapeHd;

    const audioTarget = this.#getModalAudioStreamTarget(model);
    this.#syncModalAudioUi(audioTarget);

    if (this.#dialogMode === 'tx') {
      const camState = states[this.#focusTxCamId];
      this.#dom.focusTitle.textContent = this.#focusTxLabel || 'TX Live';
      this.#dom.focusSourceBadge.textContent = 'HD 1280×720';
      this.#dom.focusHdBtn.hidden = true;
      this.#dom.focusTxPane.hidden = true;
      this.#clearModalTxStreams();

      if (camState && this.#tabVisible) {
        const fst = this.#getImageHealth(this.#dom.focusImg);
        if (fst.retryTimer === null) {
          if (fst.usingFallbackSnap && Date.now() >= fst.reprobeAt) {
            fst.usingFallbackSnap = false;
            fst.reprobeAt = 0;
          }
          const useLiveNow = !fst.usingFallbackSnap;
          const hdUrl = buildCameraUrl(camState, useLiveNow, this.#snapshotTick, true, fst.retryNonce + this.#retryEpoch);
          if (this.#dom.focusImg.dataset.activeUrl !== hdUrl) {
            this.#assignImageUrl(this.#dom.focusImg, hdUrl, useLiveNow, camState.entity_id, true, true, this.#focusTxLabel || 'TX Live');
          }
        }
      }
      return;
    }

    // dialogMode === 'rx'
    this.#dom.focusHdBtn.hidden = false;
    const focusedRx = model.receivers.find((r) => r.entityId === this.#focusRxEntityId) || model.receivers[0] || null;
    if (!focusedRx) {
      this.#closeFocusDialog();
      return;
    }
    this.#focusRxEntityId = focusedRx.entityId;

    const activeSrc = this.#getReceiverActiveSource(focusedRx);
    this.#dom.focusTitle.textContent = focusedRx.name;
    this.#dom.focusSourceBadge.textContent = activeSrc || 'No signal';

    // Top RX live stream: normal 640x360 in Portrait, upgraded HD 1280x720 (&hd=1) in Landscape!
    const rxCam = focusedRx.camera ? states[focusedRx.camera.entity_id] : null;
    if (rxCam && this.#tabVisible) {
      const fst = this.#getImageHealth(this.#dom.focusImg);
      if (fst.retryTimer === null) {
        if (fst.usingFallbackSnap && Date.now() >= fst.reprobeAt) {
          fst.usingFallbackSnap = false;
          fst.reprobeAt = 0;
        }
        const useLiveNow = !fst.usingFallbackSnap;
        const rxUrl = buildCameraUrl(rxCam, useLiveNow, this.#snapshotTick, landscapeHd, fst.retryNonce + this.#retryEpoch);
        if (this.#dom.focusImg.dataset.activeUrl !== rxUrl) {
          this.#assignImageUrl(this.#dom.focusImg, rxUrl, useLiveNow, rxCam.entity_id, true, landscapeHd, focusedRx.name);
        }
      }
    } else if (!rxCam) {
      this.#detachImage(this.#dom.focusImg);
    }

    // In Landscape HD mode, hide TX pane & pause all modal TX streams immediately
    this.#dom.focusTxPane.hidden = landscapeHd;
    if (landscapeHd) {
      this.#stopModalSnapTimer();
      this.#clearModalTxStreams();
      return;
    }

    // Portrait split view: sync breakaway layer pills and update bottom TX thumbnails
    // HTTP/1.1 6-connection guard: >3 TXs on HTTP use Snapshot mode so top RX Live + Audio stay smooth
    const useModalSnap = this.#shouldUseModalTxSnapshot(model.sources.length);
    this.#syncModalSnapTimer(useModalSnap);

    this.#dom.focusLayerBar.hidden = !this.#config.show_breakaway || model.receivers.length === 0;
    for (const [id, btn] of this.#dom.focusLayerBtns.entries()) {
      btn.setAttribute('aria-pressed', String(id === this.#activeLayer));
    }
    const activeLayerLabel = LAYER_OPTIONS.find((o) => o.id === this.#activeLayer)?.label || 'All';
    this.#dom.focusTxLayerBadge.textContent = activeLayerLabel;

    for (const tx of model.sources) {
      const ui = this.#modalTxEls.get(tx.key);
      if (!ui) continue;
      ui.dataRef = tx;
      const isRouted = this.#isTxActiveOnRx(tx, activeSrc);
      ui.card.classList.toggle('active-source', isRouted);
      ui.card.classList.toggle('offline', !tx.online);
      ui.dot.classList.toggle('online', tx.online);
      ui.nameEl.textContent = tx.nodeName;
      ui.topTag.textContent = model.effectiveMode === 'dante_av'
        ? (tx.channel ? `CH ${tx.channel}` : 'Dante TX')
        : (tx.channel ? `CH ${tx.channel}` : 'TX');
      ui.subMeta.textContent = isRouted ? `目前正在播放 (${this.#activeLayer})` : '點擊切換至此來源';
      ui.previewBtn.setAttribute('aria-label', `Switch ${focusedRx.name} to ${tx.nodeName}`);
      ui.selectBtn.setAttribute('aria-label', `Switch ${focusedRx.name} to ${tx.nodeName}`);
      this.#applyCameraImage(ui, tx.camera, tx.nodeName, false, !useModalSnap, useModalSnap ? this.#modalSnapTick : null);
    }
  }

  #render() {
    if (!this.#dom.title) return;
    this.#dom.title.textContent = this.#config.title;

    this.#dom.headerAudioBtn.setAttribute('aria-pressed', String(this.#audioWanted));
    this.#dom.headerAudioBtn.textContent = this.#audioWanted ? '🔊 Audio' : '🔇 Audio';
    this.#dom.headerAudioBtn.className = this.#audioWanted ? 'pill-btn live' : 'pill-btn';
    this.#dom.allRxBtn.setAttribute('aria-pressed', String(this.#allRxSelected));
    this.#dom.streamBtn.setAttribute('aria-pressed', String(this.#liveMode));
    this.#dom.streamBtn.textContent = this.#liveMode ? 'Live MJPEG' : 'Snapshot';
    this.#dom.streamBtn.className = this.#liveMode ? 'pill-btn live' : 'pill-btn';

    for (const [id, btn] of this.#dom.layerBtns.entries()) {
      btn.setAttribute('aria-pressed', String(id === this.#activeLayer));
    }

    if (!this.#hass) {
      this.#dom.emptyBanner.hidden = false;
      this.#dom.matrixLayout.hidden = true;
      return;
    }

    const model = this.#discoverModel();
    this.#syncContainers(model);

    const hasNodes = model.receivers.length > 0 || model.sources.length > 0;
    this.#dom.emptyBanner.hidden = hasNodes;
    this.#dom.matrixLayout.hidden = !hasNodes;
    this.#dom.scenesBar.hidden = !this.#config.show_scenes || model.scenes.length === 0;

    this.#dom.layerBar.hidden = !this.#config.show_breakaway || model.receivers.length === 0;

    this.#dom.modeBadge.textContent = model.effectiveMode === 'dante_av' ? 'Dante AV' : 'Matrix CSV';

    const selectedRx = this.#getSelectedReceiver(model.receivers);
    if (this.#allRxSelected) {
      this.#dom.rxTargetHint.textContent = `Target: All (${model.receivers.length})`;
      this.#dom.txHint.textContent = 'Tap TX -> All RX';
    } else if (selectedRx) {
      this.#dom.rxTargetHint.textContent = `Target: ${selectedRx.name}`;
      this.#dom.txHint.textContent = `Tap TX -> ${selectedRx.name}`;
    } else {
      this.#dom.rxTargetHint.textContent = '0 RX';
      this.#dom.txHint.textContent = '';
    }

    for (const sc of model.scenes) {
      const entry = this.#sceneEls.get(sc.entity_id);
      if (entry) {
        entry.stateRef = sc;
        entry.btn.textContent = getFriendlyName(sc);
      }
    }

    const pauseMainGrid = this.#dialogMode !== null;

    for (const rx of model.receivers) {
      const ui = this.#rxEls.get(rx.entityId);
      if (!ui) continue;
      ui.dataRef = rx;
      const isSelected = !this.#allRxSelected && rx.entityId === this.#selectedRxId;
      ui.card.classList.toggle('selected', isSelected || this.#allRxSelected);
      ui.card.classList.toggle('offline', !rx.online);
      ui.dot.classList.toggle('online', rx.online);
      ui.nameEl.textContent = rx.name;
      const activeSrc = this.#getReceiverActiveSource(rx);
      ui.topTag.textContent = rx.rxLabel || 'RX';
      ui.subMeta.textContent = activeSrc ? `Now: ${activeSrc}` : 'No signal';
      ui.previewBtn.setAttribute('aria-label', `Watch live RX stream ${rx.name}`);
      ui.selectBtn.setAttribute('aria-label', `Select display ${rx.name}`);
      ui.zoomBtn?.setAttribute('aria-label', `Open focus view for ${rx.name}`);
      this.#applyCameraImage(ui, rx.camera, rx.name, pauseMainGrid);
    }

    const activeTargetSource = !this.#allRxSelected ? this.#getReceiverActiveSource(selectedRx) : '';
    for (const tx of model.sources) {
      const ui = this.#txEls.get(tx.key);
      if (!ui) continue;
      ui.dataRef = tx;
      const isRouted = this.#isTxActiveOnRx(tx, activeTargetSource);
      ui.card.classList.toggle('active-source', isRouted);
      ui.card.classList.toggle('offline', !tx.online);
      ui.dot.classList.toggle('online', tx.online);
      ui.nameEl.textContent = tx.nodeName;
      ui.topTag.textContent = model.effectiveMode === 'dante_av'
        ? (tx.channel ? `CH ${tx.channel}` : 'Dante TX')
        : (tx.channel ? `CH ${tx.channel}` : 'TX');
      ui.subMeta.textContent = isRouted ? `Active (${this.#activeLayer})` : tx.sourceOption;
      ui.previewBtn.setAttribute('aria-label', `Switch to ${tx.nodeName}`);
      ui.selectBtn.setAttribute('aria-label', `Switch to ${tx.nodeName}`);
      ui.zoomBtn?.setAttribute('aria-label', `Open HD live view for ${tx.nodeName}`);
      this.#applyCameraImage(ui, tx.camera, tx.nodeName, pauseMainGrid);
    }

    this.#renderModal(model);
  }
}

AavaraAvMatrixCard.AudioHelpers = {
  PcmChunkDecoder,
  computeWatermarkDecision,
  buildSilentWavBytes,
};

if (!customElements.get('aavara-av-matrix-card')) {
  customElements.define('aavara-av-matrix-card', AavaraAvMatrixCard);
}

window.customCards = window.customCards || [];
if (!window.customCards.some((c) => c.type === 'aavara-av-matrix-card')) {
  window.customCards.push({
    type: 'aavara-av-matrix-card',
    name: 'Aavara PB9700 AV Matrix',
    description: 'Touch-friendly live TX/RX MJPEG preview matrix with Portrait switcher & Landscape HD viewer.',
    preview: false,
  });
}
