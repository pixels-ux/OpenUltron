import { useEffect, useRef, useState } from 'react';
import type { CSSProperties, FormEvent, PointerEvent as ReactPointerEvent } from 'react';
import { useAppStore } from '../lib/store';
import { authHeaders } from '../lib/api';
import { OrbVisual } from './Orb';
import {
  ACCENTS,
  readOrbTheme,
  syncAccentToBackend,
  writeOrbTheme,
  type Accent,
  type OrbMode,
  type OrbPosition,
} from '../lib/orbSettings';

interface QuickAction {
  label: string;
  prompt: string;
}

interface QuickControls {
  meeting_mode: boolean;
  accent?: string;
  white_orb: boolean;
  listening: boolean;
  private_voice: boolean;
  power_mode: string;
  music_playing?: boolean;
  power_modes: Array<{ value: string; label: string }>;
  actions: QuickAction[];
  enabled: string[];
}

const ORB_CSS = `
.orbit-orbit{position:fixed;z-index:54;display:flex;align-items:center;justify-content:center;border-radius:50%;box-shadow:0 10px 32px rgba(0,0,0,.55);transition:opacity .2s ease,box-shadow .16s;cursor:grab;touch-action:none;user-select:none}
.orbit-orbit:hover{box-shadow:0 12px 40px rgba(0,0,0,.7)}
.orbit-orbit canvas{position:relative;width:100%;height:100%;border-radius:50%;display:block}
.orbit-quick{animation:orb-quick-in .2s cubic-bezier(.2,.8,.2,1);transform-origin:top right}
@keyframes orb-quick-in{from{opacity:0;transform:translateY(-5px) scale(.97)}to{opacity:1;transform:none}}
.orbit-quick-inner{position:relative;box-sizing:border-box;overflow-x:hidden;overflow-y:auto;max-height:min(calc(100vh - 20px),620px);width:280px;max-width:calc(100vw - 24px);padding:14px;border-radius:16px;background:linear-gradient(160deg,rgba(30,32,42,.97),rgba(12,13,18,.97));border:1px solid rgba(255,255,255,.10);box-shadow:0 24px 64px rgba(0,0,0,.65),inset 0 0 0 1px rgba(255,255,255,.04);backdrop-filter:blur(18px) saturate(140%);color:#f2f2f6;font:13px/1.45 "Segoe UI",system-ui,sans-serif;display:flex;flex-direction:column;gap:10px;scrollbar-width:thin;scrollbar-color:rgba(255,255,255,.16) transparent}
.orbit-quick-inner.accent::before{content:"";position:absolute;inset:0 0 auto 0;height:2px;background:linear-gradient(90deg,transparent,var(--orb-accent,#ff2a1f),transparent);opacity:.9}
.orbit-quick-inner *{box-sizing:border-box}
.orbit-quick-head{display:flex;align-items:center;justify-content:space-between;gap:8px;margin-top:2px;min-width:0}
.orbit-quick-head-actions{display:flex;flex:0 0 auto;align-items:center;gap:4px}
.orbit-quick-title{display:flex;align-items:center;gap:8px;min-width:0;flex-wrap:wrap;font-size:11.5px;font-weight:700;line-height:1.25;letter-spacing:.14em;text-transform:uppercase;color:#d7d8e0}
.orbit-quick-dot{width:7px;height:7px;border-radius:50%;background:var(--orb-accent,#ff2a1f);box-shadow:0 0 10px var(--orb-accent,#ff2a1f)}
.orbit-quick-close{display:grid;place-items:center;width:26px;height:26px;padding:0;border-radius:8px;border:1px solid transparent;background:transparent;color:#9a9ca8;font-size:18px;line-height:1;cursor:pointer;transition:background .15s,color .15s,border-color .15s}
.orbit-quick-close:hover{background:rgba(255,255,255,.08);color:#fff;border-color:rgba(255,255,255,.10)}
.orbit-quick-section{display:flex;flex-direction:column;gap:7px;padding-top:9px;border-top:1px solid rgba(255,255,255,.07)}
.orbit-quick-section-title{font-size:10px;font-weight:700;letter-spacing:.12em;text-transform:uppercase;color:#7f8291}
.orbit-quick-actions{display:flex;flex-wrap:wrap;gap:6px}
.orbit-quick-action{height:auto;min-height:28px;max-width:100%;padding:4px 10px;border-radius:8px;border:1px solid rgba(255,255,255,.09);background:rgba(255,255,255,.045);color:#e6e7ee;font:inherit;font-size:11.5px;font-weight:500;line-height:1.25;white-space:normal;overflow-wrap:anywhere;cursor:pointer;transition:background .15s,border-color .15s,color .15s}
.orbit-quick-action:hover{background:color-mix(in srgb,var(--orb-accent,#ff2a1f) 16%,rgba(255,255,255,.05));border-color:color-mix(in srgb,var(--orb-accent,#ff2a1f) 50%,transparent);color:#fff}
.orbit-quick-row{display:grid;grid-template-columns:72px minmax(0,1fr);align-items:center;gap:8px;min-height:34px;min-width:0}
.orbit-quick-label{min-width:0;font-size:10.5px;font-weight:600;line-height:1.3;letter-spacing:.05em;text-transform:uppercase;color:#8f92a1;overflow-wrap:break-word}
.orbit-quick-row select{width:100%;height:34px;padding:0 30px 0 10px;border-radius:10px;border:1px solid rgba(255,255,255,.10);background-color:rgba(255,255,255,.055);background-image:url("data:image/svg+xml,%3Csvg xmlns='http://www.w3.org/2000/svg' width='10' height='6' viewBox='0 0 10 6'%3E%3Cpath d='M1 1l4 4 4-4' fill='none' stroke='%239a9ca8' stroke-width='1.5' stroke-linecap='round' stroke-linejoin='round'/%3E%3C/svg%3E");background-repeat:no-repeat;background-position:right 10px center;appearance:none;-webkit-appearance:none;color:#f2f2f6;font:inherit;font-size:12.5px;cursor:pointer;transition:border-color .15s,background-color .15s;outline:none}
.orbit-quick-row select:hover:not(:disabled){background-color:rgba(255,255,255,.08);border-color:rgba(255,255,255,.16)}
.orbit-quick-row select:disabled{opacity:.55;cursor:default}
.orbit-quick-row select:focus-visible{border-color:var(--orb-accent,#ff2a1f);box-shadow:0 0 0 3px color-mix(in srgb,var(--orb-accent,#ff2a1f) 22%,transparent)}
.orbit-quick-row select option{background:#171922;color:#f2f2f6}
.orbit-quick-check{display:flex;align-items:center;gap:9px;width:100%;min-width:0;min-height:34px;padding:6px 10px;border-radius:10px;border:1px solid rgba(255,255,255,.08);background:rgba(255,255,255,.035);font-size:12.5px;line-height:1.3;color:#e6e6ec;cursor:pointer;user-select:none;overflow-wrap:anywhere}
.orbit-quick-check span{min-width:0;overflow-wrap:anywhere}
.orbit-quick-check:hover{background:rgba(255,255,255,.06)}
.orbit-quick-check input{flex:0 0 16px;width:16px;height:16px;margin:0;accent-color:var(--orb-accent,#ff2a1f);cursor:pointer}
.orbit-quick-btn{display:flex;align-items:center;justify-content:center;height:auto;min-height:34px;min-width:0;padding:6px 10px;border-radius:10px;border:1px solid rgba(255,255,255,.10);background:rgba(255,255,255,.055);color:#eceef5;font:inherit;font-size:12.5px;font-weight:600;line-height:1.25;white-space:normal;overflow-wrap:anywhere;cursor:pointer;transition:background .15s,border-color .15s}
.orbit-quick-btn:hover{background:color-mix(in srgb,var(--orb-accent,#ff2a1f) 16%,rgba(255,255,255,.05));border-color:color-mix(in srgb,var(--orb-accent,#ff2a1f) 50%,transparent)}
.orbit-quick-btn-row{display:flex;align-items:stretch;gap:6px}
.orbit-quick-btn-row .orbit-quick-btn{flex:1 1 0;min-width:0}
.orbit-quick-range{display:flex;align-items:center;gap:10px;min-width:0}
.orbit-quick-range input[type=range]{flex:1;min-width:0;accent-color:var(--orb-accent,#ff2a1f);cursor:pointer}
.orbit-quick-size{flex:0 0 74px;text-align:right;font-size:12px;font-weight:600;color:#d7d8e0;font-variant-numeric:tabular-nums;white-space:nowrap}
.orbit-quick-write{display:flex;flex-direction:column;gap:6px}
.orbit-quick-write-row{display:flex;gap:6px}
.orbit-quick-write input{flex:1;min-width:0;height:36px;padding:0 11px;border-radius:10px;border:1px solid rgba(255,255,255,.12);background:rgba(255,255,255,.055);color:#f4f4f8;font:inherit;font-size:12.5px;outline:none;transition:border-color .15s,box-shadow .15s,background .15s}
.orbit-quick-write input::placeholder{color:#8f92a1}
.orbit-quick-write input:focus{border-color:var(--orb-accent,#ff2a1f);box-shadow:0 0 0 3px color-mix(in srgb,var(--orb-accent,#ff2a1f) 22%,transparent);background:rgba(255,255,255,.08)}
.orbit-quick-write.typing input{border-color:color-mix(in srgb,var(--orb-accent,#ff2a1f) 60%,transparent)}
.orbit-quick-write button{height:36px;padding:0 12px;border-radius:10px;border:1px solid color-mix(in srgb,var(--orb-accent,#ff2a1f) 55%,transparent);background:color-mix(in srgb,var(--orb-accent,#ff2a1f) 18%,transparent);color:#fff;font:inherit;font-size:12px;font-weight:600;cursor:pointer;transition:background .15s,border-color .15s}
.orbit-quick-write button:hover:not(:disabled){background:color-mix(in srgb,var(--orb-accent,#ff2a1f) 32%,transparent)}
.orbit-quick-write button:disabled{opacity:.45;cursor:default}
.orbit-quick-write-hint{font-size:11px;color:#8f92a1;letter-spacing:.02em}
.orbit-quick-write.typing .orbit-quick-write-hint{color:var(--orb-accent,#ff2a1f)}
.orbit-quick-reply{padding:8px 10px;border-radius:10px;border:1px solid rgba(255,255,255,.08);background:rgba(255,255,255,.04);color:#e9eaf2;font-size:12.5px;line-height:1.45;white-space:pre-wrap;overflow-wrap:anywhere;max-height:160px;overflow-y:auto}
.orbit-quick-note{padding:7px 10px;border-radius:9px;border:1px solid color-mix(in srgb,var(--orb-accent,#ff2a1f) 45%,transparent);background:color-mix(in srgb,var(--orb-accent,#ff2a1f) 14%,transparent);color:#fff;font-size:12px;font-weight:600}
.orbit-quick-foot{display:flex;justify-content:flex-end;margin-top:2px;padding-top:9px;border-top:1px solid rgba(255,255,255,.07)}
.orbit-quick-done{height:30px;padding:0 14px;border-radius:9px;border:1px solid color-mix(in srgb,var(--orb-accent,#ff2a1f) 55%,transparent);background:color-mix(in srgb,var(--orb-accent,#ff2a1f) 18%,transparent);color:#fff;font:inherit;font-size:12px;font-weight:600;cursor:pointer;transition:background .15s,border-color .15s}
.orbit-quick-done:hover{background:color-mix(in srgb,var(--orb-accent,#ff2a1f) 32%,transparent)}
.orbit-restore{position:fixed;right:0;bottom:18px;z-index:55;display:flex;align-items:center;gap:8px;height:38px;padding:0 12px 0 10px;border-radius:12px 0 0 12px;border:1px solid rgba(255,255,255,.12);border-right:0;background:linear-gradient(135deg,rgba(24,26,34,.96),rgba(12,13,18,.96));color:#e8e9ef;font:600 12px/1 "Segoe UI",system-ui,sans-serif;letter-spacing:.02em;cursor:pointer;box-shadow:0 8px 24px rgba(0,0,0,.45);backdrop-filter:blur(14px);transition:transform .16s ease,background .16s,border-color .16s}
.orbit-restore:hover{transform:translateX(-3px);border-color:var(--orb-accent,#ff2a1f);background:linear-gradient(135deg,rgba(32,35,45,.98),rgba(16,17,24,.98))}
.orbit-restore:focus-visible{outline:2px solid var(--orb-accent,#ff2a1f);outline-offset:2px}
.orbit-restore-dot{width:10px;height:10px;border-radius:50%;background:var(--orb-accent,#ff2a1f);box-shadow:0 0 12px var(--orb-accent,#ff2a1f);animation:orb-restore-pulse 2.4s ease-in-out infinite}
@keyframes orb-restore-pulse{0%,100%{opacity:.65;transform:scale(.9)}50%{opacity:1;transform:scale(1.1)}}
.orbit-restore.accent{border-color:var(--orb-accent,#ff2a1f)}
`;

export function Orbit() {
  const navigate = (path: string) => window.location.assign(path);
  const store = useAppStore;
  const settings = store((s) => s.orbSettings);
  const orbOpen = store((s) => s.orbOpen);
  const setOrbOpen = store((s) => s.setOrbOpen);
  const orbState = store((s) => s.orbState);
  const orbQuickSettingsOpen = store((s) => s.orbQuickSettingsOpen);
  const setOrbQuickSettingsOpen = store((s) => s.setOrbQuickSettingsOpen);
  const setOrbHover = store((s) => s.setOrbHover);
  const [theme, setTheme] = useState(readOrbTheme);
  const [, setViewportTick] = useState(0);
  const [controls, setControls] = useState<QuickControls | null>(null);
  const [notice, setNotice] = useState('');
  const [writeText, setWriteText] = useState('');
  const [writeReply, setWriteReply] = useState('');
  const [writeNotice, setWriteNotice] = useState('');
  const [writeBusy, setWriteBusy] = useState(false);
  const [hover, setHover] = useState(false);
  const [typingMode, setTypingMode] = useState(false);
  const [dragPos, setDragPos] = useState<{ x: number; y: number } | null>(null);
  const noticeTimer = useRef<number | null>(null);
  const hideTimer = useRef<number | null>(null);
  const dragRef = useRef<{
    startX: number;
    startY: number;
    originX: number;
    originY: number;
    moved: boolean;
    pos: { x: number; y: number };
  } | null>(null);
  const suppressClickRef = useRef(false);
  const pendingAccentRef = useRef<Accent | null>(null);

  const isUltronPage = window.location.pathname === '/ultron' || window.location.pathname.startsWith('/ultron/');
  const accentColor = settings.white ? '#e7ecf3' : ACCENTS[theme.accent].c;
  const mode = theme.orb ?? 'neural';
  const panelVisible = hover || orbQuickSettingsOpen;

  const clearHideTimer = () => {
    if (hideTimer.current !== null) {
      clearTimeout(hideTimer.current);
      hideTimer.current = null;
    }
  };
  const keepOpen = () => {
    clearHideTimer();
    setHover(true);
  };
  const scheduleHide = () => {
    if (orbQuickSettingsOpen) return;
    if (typingMode) return;
    if (hideTimer.current !== null) clearTimeout(hideTimer.current);
    hideTimer.current = window.setTimeout(() => {
      hideTimer.current = null;
      setHover(false);
    }, 280);
  };
  const closePanel = () => {
    clearHideTimer();
    setOrbQuickSettingsOpen(false);
    setHover(false);
    setTypingMode(false);
    setWriteReply('');
  };

  useEffect(() => {
    const sync = () => setTheme(readOrbTheme());
    window.addEventListener('ultron-settings', sync);
    window.addEventListener('storage', sync);
    return () => {
      window.removeEventListener('ultron-settings', sync);
      window.removeEventListener('storage', sync);
    };
  }, []);

  useEffect(() => {
    const onResize = () => setViewportTick((v) => v + 1);
    window.addEventListener('resize', onResize);
    return () => window.removeEventListener('resize', onResize);
  }, []);

  const loadControls = () => {
    fetch('/v1/ultron/quick_controls', { headers: authHeaders() })
      .then((r) => (r.ok ? r.json() : null))
      .then((data: QuickControls | null) => {
        if (!data) return;
        setControls(data);
        const white = Boolean(data.white_orb);
        const s = store.getState();
        if (s.orbSettings.white !== white) s.setOrbSettings({ white });
        // Follow the main Ultron accent shared through the backend.
        const pending = pendingAccentRef.current;
        if (pending) {
          if (data.accent === pending) {
            pendingAccentRef.current = null;
          } else {
            void syncAccentToBackend(pending).then((ok) => {
              if (ok && pendingAccentRef.current === pending) {
                pendingAccentRef.current = null;
              }
            });
          }
        }
        if (
          !isUltronPage &&
          !pendingAccentRef.current &&
          typeof data.accent === 'string' &&
          data.accent in ACCENTS &&
          readOrbTheme().accent !== data.accent
        ) {
          writeOrbTheme({ accent: data.accent as Accent }, false);
        }
      })
      .catch(() => undefined);
  };

  useEffect(() => {
    loadControls();
    const id = setInterval(loadControls, 1500);
    return () => clearInterval(id);
  }, []);

  useEffect(() => {
    return () => {
      if (hideTimer.current !== null) clearTimeout(hideTimer.current);
      if (noticeTimer.current !== null) clearTimeout(noticeTimer.current);
    };
  }, []);

  useEffect(() => {
    if (!panelVisible) return;
    const onKey = (e: KeyboardEvent) => {
      if (e.key === 'Escape') closePanel();
    };
    window.addEventListener('keydown', onKey);
    return () => window.removeEventListener('keydown', onKey);
  }, [panelVisible]);

  useEffect(() => {
    if (!panelVisible) return;
    const onDown = (e: PointerEvent) => {
      const target = e.target as Element | null;
      if (target?.closest('.orbit-quick') || target?.closest('.orbit-orbit')) return;
      closePanel();
    };
    window.addEventListener('pointerdown', onDown);
    return () => window.removeEventListener('pointerdown', onDown);
  }, [panelVisible]);

  const updateControl = (
    key: 'meeting_mode' | 'transparent_orb' | 'listening' | 'power_mode',
    value: boolean | string,
  ) => {
    setControls((c) => {
      if (!c) return c;
      if (key === 'power_mode') return { ...c, power_mode: String(value) };
      if (key === 'transparent_orb') return { ...c, white_orb: Boolean(value) };
      return { ...c, [key]: Boolean(value) };
    });
    return fetch('/v1/ultron/quick_controls', {
      method: 'POST',
      headers: authHeaders({ 'Content-Type': 'application/json' }),
      body: JSON.stringify({ key, value }),
    })
      .then((r) => (r.ok ? r.json() : null))
      .then((data: QuickControls | null) => {
        if (data) setControls(data);
        return data;
      })
      .catch(() => {
        loadControls();
        return null;
      });
  };

  const toggleUltronMute = () => {
    keepOpen();
    const nextMuted = !controls ? false : !controls.meeting_mode;
    setNotice(nextMuted ? 'Ultron muted' : 'Ultron unmuted');
    if (noticeTimer.current !== null) clearTimeout(noticeTimer.current);
    noticeTimer.current = setTimeout(() => {
      noticeTimer.current = null;
      setNotice('');
    }, 2200);
    setControls((c) =>
      c ? { ...c, meeting_mode: nextMuted, listening: !nextMuted } : c,
    );
    void (async () => {
      await updateControl('meeting_mode', nextMuted);
      await updateControl('listening', !nextMuted);
    })();
  };

  // Pressing or focusing the writing box turns on typing mode and keeps the panel open.
  const enterTypingMode = () => {
    clearHideTimer();
    setTypingMode(true);
    setHover(true);
    setOrbQuickSettingsOpen(true);
  };

  const submitWriting = async (e: FormEvent) => {
    e.preventDefault();
    const text = writeText.trim();
    if (!text || writeBusy) return;
    setWriteText('');
    setWriteReply('');
    setWriteNotice('');
    setWriteBusy(true);
    try {
      const r = await fetch('/v1/ultron/reply', {
        method: 'POST',
        headers: authHeaders({ 'Content-Type': 'application/json' }),
        body: JSON.stringify({
          conversation_id: 'textbox',
          messages: [{ role: 'user', content: text }],
        }),
      });
      const data = r.ok ? await r.json() : null;
      const answer = String(data?.text ?? '').trim();
      if (data?.fallback) {
        setWriteNotice(`Cloud is offline. Local model ${data?.local_model || 'Ollama'} answered instead.`);
      }
      setWriteReply(
        answer ||
          (r.ok
            ? 'Ultron did not answer. Check the model connection.'
            : 'Could not reach Ultron.'),
      );
    } catch {
      setWriteReply('Could not reach Ultron.');
    } finally {
      setWriteBusy(false);
    }
  };

  const runAction = (action: QuickAction) => {
    closePanel();
    if (!action.prompt) {
      setOrbOpen(false);
    } else if (action.prompt === '__settings__') {
      navigate('/ultron?settings=1');
    } else {
      navigate(`/ultron?ask=${encodeURIComponent(action.prompt)}`);
    }
  };

  const openTextInput = () => {
    closePanel();
    navigate('/ultron?text=1');
  };

  const enabledActions = (controls?.actions ?? []).filter(
    (a) => a.prompt === '__settings__' || controls?.enabled.includes(a.label),
  );

  const sizePx = settings.size === 'small'
    ? 96
    : Math.round(Math.min(window.innerHeight, window.innerWidth) * settings.size);
  const viewportW = window.innerWidth;
  const viewportH = window.innerHeight;
  const margin = 10;
  const presetPos = (() => {
    switch (settings.position) {
      case 'top-left':
        return { x: margin, y: margin };
      case 'bottom-right':
        return { x: viewportW - sizePx - margin, y: viewportH - sizePx - margin };
      case 'bottom-left':
        return { x: margin, y: viewportH - sizePx - margin };
      case 'center':
        return { x: (viewportW - sizePx) / 2, y: (viewportH - sizePx) / 2 };
      case 'free':
        return settings.free ?? { x: viewportW - sizePx - margin, y: margin };
      default:
        return { x: viewportW - sizePx - margin, y: margin };
    }
  })();
  const orbPos = (() => {
    const x = dragPos?.x ?? presetPos.x;
    const y = dragPos?.y ?? presetPos.y;
    return {
      x: Math.round(Math.min(Math.max(0, x), Math.max(0, viewportW - sizePx))),
      y: Math.round(Math.min(Math.max(0, y), Math.max(0, viewportH - sizePx))),
    };
  })();

  const onOrbPointerDown = (e: ReactPointerEvent<HTMLDivElement>) => {
    if (e.button !== 0) return;
    try {
      e.currentTarget.setPointerCapture(e.pointerId);
    } catch {
      /* pointer capture is optional */
    }
    suppressClickRef.current = false;
    dragRef.current = {
      startX: e.clientX,
      startY: e.clientY,
      originX: orbPos.x,
      originY: orbPos.y,
      moved: false,
      pos: orbPos,
    };
    setDragPos(orbPos);
  };
  const onOrbPointerMove = (e: ReactPointerEvent<HTMLDivElement>) => {
    const d = dragRef.current;
    if (!d) return;
    const dx = e.clientX - d.startX;
    const dy = e.clientY - d.startY;
    if (!d.moved && Math.hypot(dx, dy) < 5) return;
    if (!d.moved) {
      d.moved = true;
      suppressClickRef.current = true;
      closePanel();
    }
    const maxX = Math.max(0, window.innerWidth - sizePx);
    const maxY = Math.max(0, window.innerHeight - sizePx);
    const next = {
      x: Math.round(Math.min(maxX, Math.max(0, d.originX + dx))),
      y: Math.round(Math.min(maxY, Math.max(0, d.originY + dy))),
    };
    d.pos = next;
    setDragPos(next);
  };
  const onOrbPointerUp = (e: ReactPointerEvent<HTMLDivElement>) => {
    const d = dragRef.current;
    if (!d) return;
    dragRef.current = null;
    try {
      e.currentTarget.releasePointerCapture(e.pointerId);
    } catch {
      /* capture already released */
    }
    if (d.moved) {
      useAppStore.getState().setOrbSettings({ position: 'free', free: d.pos });
    }
    setDragPos(null);
  };

  const panelWidth = 280;
  const panelGap = 12;
  const leftSpace = orbPos.x - panelGap;
  const rightSpace = viewportW - (orbPos.x + sizePx) - panelGap;
  const sideBySide = leftSpace >= panelWidth + 12 || rightSpace >= panelWidth + 12;
  const panelLeft = sideBySide
    ? leftSpace >= panelWidth + 12
      ? orbPos.x - panelWidth - panelGap
      : orbPos.x + sizePx + panelGap
    : Math.min(
        Math.max(12, orbPos.x + sizePx / 2 - panelWidth / 2),
        Math.max(12, viewportW - panelWidth - 12),
      );
  let panelTop = Math.min(Math.max(10, orbPos.y), Math.max(10, viewportH - 632));
  let panelMaxHeight: number | undefined;
  if (!sideBySide) {
    const below = viewportH - (orbPos.y + sizePx + panelGap) - 10;
    const above = orbPos.y - panelGap - 10;
    if (below >= above) {
      panelTop = orbPos.y + sizePx + panelGap;
      panelMaxHeight = Math.min(620, Math.max(180, below));
    } else {
      panelMaxHeight = Math.min(620, Math.max(180, above));
      panelTop = Math.max(10, orbPos.y - panelGap - panelMaxHeight);
    }
  }
  const panelStyle: CSSProperties = {
    position: 'fixed',
    zIndex: 60,
    pointerEvents: 'auto',
    left: panelLeft,
    top: panelTop,
    ...(panelMaxHeight ? { maxHeight: panelMaxHeight } : {}),
  };

  // The desktop orb window embeds only OrbVisual from /orbit-orb.
  if (window.location.pathname === '/orbit-orb') {
    return null;
  }

  // On /ultron, show Orbit's own restore button instead of the Orb orb.
  if (isUltronPage) {
    return (
      <>
        <style>{ORB_CSS}</style>
        {orbOpen ? (
          <button
            className="orbit-restore accent"
            onClick={() => setOrbOpen(false)}
            aria-label="Hide Orbit orb"
            title="Hide Orbit orb"
          >
            <span className="orbit-restore-dot" aria-hidden="true" />
            Hide Orbit orb
          </button>
        ) : (
          <button
            className="orbit-restore accent"
            onClick={() => setOrbOpen(true)}
            aria-label="Show Orbit orb"
            title="Show Orbit orb"
          >
            <span className="orbit-restore-dot" aria-hidden="true" />
            Show Orbit orb
          </button>
        )}
      </>
    );
  }

  // Show the Orbit orb on every non-/ultron page when Orb is open.
  if (orbOpen) {
    return (
      <>
        <style>{ORB_CSS}</style>
        <div
          className="orbit-orbit"
          onMouseEnter={keepOpen}
          onMouseLeave={scheduleHide}
          onPointerDown={onOrbPointerDown}
          onPointerMove={onOrbPointerMove}
          onPointerUp={onOrbPointerUp}
          onPointerCancel={onOrbPointerUp}
          onContextMenu={(e) => {
            e.preventDefault();
            toggleUltronMute();
          }}
          onClick={() => {
            if (suppressClickRef.current) {
              suppressClickRef.current = false;
              return;
            }
            closePanel();
            navigate('/ultron');
          }}
          onMouseDown={(e) => e.stopPropagation()}
          style={{
            left: orbPos.x,
            top: orbPos.y,
            width: sizePx,
            height: sizePx,
            pointerEvents: 'auto',
            opacity: panelVisible ? 1 : 0.85,
            cursor: dragPos ? 'grabbing' : 'grab',
            transition: dragPos ? 'none' : 'opacity 0.2s ease',
          }}
          role="button"
          aria-label="Orbit orb, open Ultron voice mode"
          title="Click to open Ultron · right-click to mute or unmute · drag to move"
          tabIndex={0}
          onKeyDown={(e) => {
            if (e.key === 'Enter' || e.key === ' ') {
              e.preventDefault();
              closePanel();
              navigate('/ultron');
            }
            if (e.key === 'ContextMenu') {
              e.preventDefault();
              toggleUltronMute();
            }
          }}
        >
          <OrbVisual
            accentColor={accentColor}
            mode={mode}
            white={settings.white}
            musicPlaying={Boolean(controls?.music_playing)}
          />
        </div>
        {panelVisible && (
          <div
            className="orbit-quick"
            onMouseEnter={keepOpen}
            onMouseLeave={scheduleHide}
            style={panelStyle}
          >
            <div
              className="orbit-quick-inner accent"
              role="dialog"
              aria-label="Quick settings"
              onClick={(e) => e.stopPropagation()}
              style={{ '--orb-accent': accentColor } as CSSProperties}
            >
              <div className="orbit-quick-head">
                <span className="orbit-quick-title">
                  <span className="orbit-quick-dot" aria-hidden="true" />
                  Quick settings
                </span>
                <div className="orbit-quick-head-actions">
                  <button
                    className="orbit-quick-action"
                    onClick={() => {
                      closePanel();
                      setOrbOpen(false);
                    }}
                    aria-label="Hide orb"
                    title="Hide orb"
                  >
                    Hide orb
                  </button>
                  <button
                    className="orbit-quick-close"
                    onClick={closePanel}
                    aria-label="Close Quick settings"
                  >
                    ×
                  </button>
                </div>
              </div>
              {notice && <div className="orbit-quick-note" role="status">{notice}</div>}
              <form className={`orbit-quick-write${typingMode ? ' typing' : ''}`} onSubmit={submitWriting}>
                <div className="orbit-quick-write-row">
                  <input
                    value={writeText}
                    onChange={(e) => setWriteText(e.target.value)}
                    onFocus={enterTypingMode}
                    onClick={enterTypingMode}
                    onPointerDown={enterTypingMode}
                    placeholder={typingMode ? 'Typing mode · write to Ultron…' : 'Write to Ultron…'}
                    aria-label="Write to Ultron"
                    autoComplete="off"
                  />
                  <button type="submit" disabled={!writeText.trim() || writeBusy}>
                    {writeBusy ? '…' : 'Send'}
                  </button>
                </div>
                {typingMode && (
                  <div className="orbit-quick-write-hint">
                    {writeBusy ? 'Thinking…' : 'Typing mode · Enter to send · Esc to close'}
                  </div>
                )}
                {writeNotice && <div className="orbit-quick-write-hint" role="status">{writeNotice}</div>}
                {writeReply && <div className="orbit-quick-reply" aria-live="polite">{writeReply}</div>}
              </form>

              {enabledActions.length > 0 && (
                <div className="orbit-quick-section">
                  <div className="orbit-quick-section-title">Quick actions</div>
                  <div className="orbit-quick-actions">
                    {enabledActions.map((action) => (
                      <button
                        key={action.label}
                        type="button"
                        className="orbit-quick-action"
                        onClick={() => runAction(action)}
                      >
                        {action.label}
                      </button>
                    ))}
                  </div>
                </div>
              )}

              <div className="orbit-quick-section">
                <div className="orbit-quick-section-title">Controls</div>
                <div className="orbit-quick-row">
                  <span className="orbit-quick-label">Meeting</span>
                  <label className="orbit-quick-check">
                    <input
                      type="checkbox"
                      checked={Boolean(controls?.meeting_mode)}
                      disabled={!controls}
                      onChange={(e) => updateControl('meeting_mode', e.target.checked)}
                    />
                    <span>Meeting mode (text only)</span>
                  </label>
                </div>
                <div className="orbit-quick-row">
                  <span className="orbit-quick-label">White orb</span>
                  <label className="orbit-quick-check">
                    <input
                      type="checkbox"
                      checked={controls?.white_orb ?? settings.white}
                      onChange={(e) => {
                        useAppStore.getState().setOrbSettings({ white: e.target.checked });
                        updateControl('transparent_orb', e.target.checked);
                      }}
                    />
                    <span>White orb</span>
                  </label>
                </div>
                <div className="orbit-quick-row">
                  <span className="orbit-quick-label">Listening</span>
                  <label className="orbit-quick-check">
                    <input
                      type="checkbox"
                      checked={Boolean(controls?.listening)}
                      disabled={!controls}
                      onChange={(e) => updateControl('listening', e.target.checked)}
                    />
                    <span>Listen for “Ultron”</span>
                  </label>
                </div>
                <div className="orbit-quick-row">
                  <span className="orbit-quick-label">Power</span>
                  <select
                    value={controls?.power_mode ?? 'auto'}
                    disabled={!controls}
                    onChange={(e) => updateControl('power_mode', e.target.value)}
                  >
                    {(controls?.power_modes ?? [
                      { value: 'auto', label: 'Automatic (adapter / battery)' },
                      { value: 'performance', label: 'Performance' },
                      { value: 'balanced', label: 'Balanced' },
                      { value: 'saver', label: 'Battery saver' },
                    ]).map((p) => (
                      <option key={p.value} value={p.value}>{p.label}</option>
                    ))}
                  </select>
                </div>
                <div className="orbit-quick-row">
                  <span className="orbit-quick-label">Input</span>
                  <button type="button" className="orbit-quick-btn" onClick={openTextInput}>
                    Type a message
                  </button>
                </div>
                <div className="orbit-quick-btn-row">
                  <button type="button" className="orbit-quick-btn" onClick={toggleUltronMute}>
                    {controls?.meeting_mode ? 'Unmute Ultron' : 'Mute Ultron'}
                  </button>
                  <button
                    type="button"
                    className="orbit-quick-btn"
                    onClick={() => {
                      closePanel();
                      navigate('/ultron');
                    }}
                  >
                    Open Ultron
                  </button>
                </div>
              </div>

              <div className="orbit-quick-section">
                <div className="orbit-quick-section-title">Orb look</div>
                <div className="orbit-quick-row">
                  <span className="orbit-quick-label">Accent</span>
                  <select
                    value={theme.accent}
                    disabled={controls?.white_orb ?? settings.white}
                    title="Turn off White orb to change the accent"
                    onChange={(e) => {
                      const accent = e.target.value as Accent;
                      pendingAccentRef.current = accent;
                      writeOrbTheme({ accent }, false);
                      void syncAccentToBackend(accent).then((ok) => {
                        if (ok && pendingAccentRef.current === accent) {
                          pendingAccentRef.current = null;
                        }
                      });
                    }}
                  >
                    {Object.entries(ACCENTS).map(([key, { label }]) => (
                      <option key={key} value={key}>{label}</option>
                    ))}
                  </select>
                </div>
                <div className="orbit-quick-row">
                  <span className="orbit-quick-label">Orb</span>
                  <select
                    value={mode}
                    onChange={(e) => writeOrbTheme({ orb: e.target.value as OrbMode })}
                  >
                    <option value="neural">Neural orb</option>
                    <option value="classic">Classic orb</option>
                  </select>
                </div>
                <div className="orbit-quick-row">
                  <span className="orbit-quick-label">Demo</span>
                  <label className="orbit-quick-check">
                    <input
                      type="checkbox"
                      checked={orbState.demo}
                      onChange={(e) => useAppStore.getState().setOrbState({ demo: e.target.checked })}
                    />
                    <span>Tour every state</span>
                  </label>
                </div>
                <div className="orbit-quick-row">
                  <span className="orbit-quick-label">Visible</span>
                  <label className="orbit-quick-check">
                    <input
                      type="checkbox"
                      checked={orbOpen}
                      onChange={(e) => {
                        if (!e.target.checked) closePanel();
                        setOrbOpen(e.target.checked);
                      }}
                    />
                    <span>Show orb</span>
                  </label>
                </div>
                <div className="orbit-quick-row">
                  <span className="orbit-quick-label">Position</span>
                  <select
                    value={settings.position}
                    onChange={(e) => useAppStore.getState().setOrbSettings({ position: e.target.value as OrbPosition })}
                  >
                    {settings.position === 'free' && <option value="free">Custom (drag)</option>}
                    <option value="top-right">Top right</option>
                    <option value="top-left">Top left</option>
                    <option value="bottom-right">Bottom right</option>
                    <option value="bottom-left">Bottom left</option>
                    <option value="center">Center</option>
                  </select>
                </div>
                <div className="orbit-quick-row">
                  <span className="orbit-quick-label">Size</span>
                  <div className="orbit-quick-range">
                    <input
                      type="range"
                      min="0.05"
                      max="0.32"
                      step="0.01"
                      value={typeof settings.size === 'number' ? settings.size : 0.12}
                      onChange={(e) => useAppStore.getState().setOrbSettings({ size: Number(e.target.value) })}
                    />
                    <span className="orbit-quick-size">{typeof settings.size === 'number' ? `${Math.round(settings.size * 100)}%` : 'Small 96px'}</span>
                  </div>
                </div>
              </div>

              <div className="orbit-quick-foot">
                <button className="orbit-quick-done" onClick={closePanel}>Done</button>
              </div>
            </div>
          </div>
        )}
      </>
    );
  }

  // Orb hidden elsewhere: a restore button so the user can bring it back.
  return (
    <>
      <style>{ORB_CSS}</style>
      <button
        className="orbit-restore accent"
        onClick={() => setOrbOpen(true)}
        aria-label="Show Orbit orb"
        title="Show Orbit orb"
      >
        <span className="orbit-restore-dot" aria-hidden="true" />
        Show Orbit orb
      </button>
    </>
  );
}
