import { useCallback, useEffect, useRef, useState } from 'react';
import type { CSSProperties, FormEvent, PointerEvent as ReactPointerEvent } from 'react';
import { useNavigate } from 'react-router';
import { useAppStore } from '../lib/store';
import { authHeaders } from '../lib/api';
import { NeuralOrb } from '../lib/neuralOrb';
import { drawSphere, fire, makeMesh } from '../lib/neuralSphere';
import { OrbParams, demoFrame, resolveOrbState, type OrbState } from '../lib/orbStates';
import {
  ACCENTS,
  readOrbTheme,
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
  white_orb: boolean;
  listening: boolean;
  private_voice: boolean;
  power_mode: string;
  power_modes: Array<{ value: string; label: string }>;
  actions: QuickAction[];
  enabled: string[];
}

const ORB_CSS = `
.orb-quick{animation:orb-quick-in .16s ease-out}
@keyframes orb-quick-in{from{opacity:0}to{opacity:1}}
.orb-quick-inner{position:relative;overflow-x:hidden;overflow-y:auto;max-height:min(calc(100vh - 20px),620px);width:300px;max-width:calc(100vw - 24px);padding:16px;border-radius:18px;background:linear-gradient(160deg,rgba(30,32,42,.97),rgba(12,13,18,.97));border:1px solid rgba(255,255,255,.10);box-shadow:0 24px 64px rgba(0,0,0,.65),inset 0 0 0 1px rgba(255,255,255,.04);backdrop-filter:blur(18px) saturate(140%);color:#f2f2f6;font:13px/1.45 "Segoe UI",system-ui,sans-serif;display:flex;flex-direction:column;gap:11px;scrollbar-width:thin;scrollbar-color:rgba(255,255,255,.16) transparent}
.orb-quick-inner::before{content:"";position:absolute;inset:0 0 auto 0;height:2px;background:linear-gradient(90deg,transparent,var(--orb-accent,#ff2a1f),transparent);opacity:.9}
.orb-quick-head{display:flex;align-items:center;justify-content:space-between;gap:8px;margin-top:2px}
.orb-quick-head-actions{display:flex;align-items:center;gap:4px}
.orb-quick-title{display:flex;align-items:center;gap:8px;font-size:11.5px;font-weight:700;letter-spacing:.14em;text-transform:uppercase;color:#d7d8e0}
.orb-quick-dot{width:7px;height:7px;border-radius:50%;background:var(--orb-accent,#ff2a1f);box-shadow:0 0 10px var(--orb-accent,#ff2a1f)}
.orb-quick-close{display:grid;place-items:center;width:26px;height:26px;padding:0;border-radius:8px;border:1px solid transparent;background:transparent;color:#9a9ca8;font-size:18px;line-height:1;cursor:pointer;transition:background .15s,color .15s,border-color .15s}
.orb-quick-close:hover{background:rgba(255,255,255,.08);color:#fff;border-color:rgba(255,255,255,.10)}
.orb-quick-section{display:flex;flex-direction:column;gap:7px;padding-top:10px;border-top:1px solid rgba(255,255,255,.07)}
.orb-quick-section-title{font-size:10px;font-weight:700;letter-spacing:.12em;text-transform:uppercase;color:#7f8291}
.orb-quick-actions{display:flex;flex-wrap:wrap;gap:6px}
.orb-quick-action{height:28px;padding:0 10px;border-radius:8px;border:1px solid rgba(255,255,255,.09);background:rgba(255,255,255,.045);color:#e6e7ee;font:inherit;font-size:11.5px;font-weight:500;white-space:nowrap;cursor:pointer;transition:background .15s,border-color .15s,color .15s}
.orb-quick-action:hover{background:color-mix(in srgb,var(--orb-accent,#ff2a1f) 16%,rgba(255,255,255,.05));border-color:color-mix(in srgb,var(--orb-accent,#ff2a1f) 50%,transparent);color:#fff}
.orb-quick-row{display:grid;grid-template-columns:66px minmax(0,1fr);align-items:center;gap:10px;min-height:34px}
.orb-quick-label{font-size:11px;font-weight:600;letter-spacing:.06em;text-transform:uppercase;color:#8f92a1}
.orb-quick-row select{width:100%;height:34px;padding:0 30px 0 10px;border-radius:10px;border:1px solid rgba(255,255,255,.10);background-color:rgba(255,255,255,.055);background-image:url("data:image/svg+xml,%3Csvg xmlns='http://www.w3.org/2000/svg' width='10' height='6' viewBox='0 0 10 6'%3E%3Cpath d='M1 1l4 4 4-4' fill='none' stroke='%239a9ca8' stroke-width='1.5' stroke-linecap='round' stroke-linejoin='round'/%3E%3C/svg%3E");background-repeat:no-repeat;background-position:right 10px center;appearance:none;-webkit-appearance:none;color:#f2f2f6;font:inherit;font-size:12.5px;cursor:pointer;transition:border-color .15s,background-color .15s;outline:none}
.orb-quick-row select:hover:not(:disabled){background-color:rgba(255,255,255,.08);border-color:rgba(255,255,255,.16)}
.orb-quick-row select:disabled{opacity:.55;cursor:default}
.orb-quick-row select:focus-visible{border-color:var(--orb-accent,#ff2a1f);box-shadow:0 0 0 3px color-mix(in srgb,var(--orb-accent,#ff2a1f) 22%,transparent)}
.orb-quick-row select option{background:#171922;color:#f2f2f6}
.orb-quick-check{display:flex;align-items:center;gap:9px;min-height:34px;padding:0 10px;border-radius:10px;border:1px solid rgba(255,255,255,.08);background:rgba(255,255,255,.035);font-size:12.5px;color:#e6e6ec;cursor:pointer;user-select:none}
.orb-quick-check:hover{background:rgba(255,255,255,.06)}
.orb-quick-check input{width:16px;height:16px;margin:0;accent-color:var(--orb-accent,#ff2a1f);cursor:pointer}
.orb-quick-btn{display:flex;align-items:center;justify-content:center;height:34px;padding:0 12px;border-radius:10px;border:1px solid rgba(255,255,255,.10);background:rgba(255,255,255,.055);color:#eceef5;font:inherit;font-size:12.5px;font-weight:600;cursor:pointer;transition:background .15s,border-color .15s}
.orb-quick-btn:hover{background:color-mix(in srgb,var(--orb-accent,#ff2a1f) 16%,rgba(255,255,255,.05));border-color:color-mix(in srgb,var(--orb-accent,#ff2a1f) 50%,transparent)}
.orb-quick-range{display:flex;align-items:center;gap:10px;min-width:0}
.orb-quick-range input[type=range]{flex:1;min-width:0;accent-color:var(--orb-accent,#ff2a1f);cursor:pointer}
.orb-quick-size{flex:0 0 74px;text-align:right;font-size:12px;font-weight:600;color:#d7d8e0;font-variant-numeric:tabular-nums;white-space:nowrap}
.orb-quick-write{display:flex;flex-direction:column;gap:6px}
.orb-quick-write-row{display:flex;gap:6px}
.orb-quick-write input{flex:1;min-width:0;height:36px;padding:0 11px;border-radius:10px;border:1px solid rgba(255,255,255,.12);background:rgba(255,255,255,.055);color:#f4f4f8;font:inherit;font-size:12.5px;outline:none;transition:border-color .15s,box-shadow .15s,background .15s}
.orb-quick-write input::placeholder{color:#8f92a1}
.orb-quick-write input:focus{border-color:var(--orb-accent,#ff2a1f);box-shadow:0 0 0 3px color-mix(in srgb,var(--orb-accent,#ff2a1f) 22%,transparent);background:rgba(255,255,255,.08)}
.orb-quick-write.typing input{border-color:color-mix(in srgb,var(--orb-accent,#ff2a1f) 60%,transparent)}
.orb-quick-write button{height:36px;padding:0 12px;border-radius:10px;border:1px solid color-mix(in srgb,var(--orb-accent,#ff2a1f) 55%,transparent);background:color-mix(in srgb,var(--orb-accent,#ff2a1f) 18%,transparent);color:#fff;font:inherit;font-size:12px;font-weight:600;cursor:pointer;transition:background .15s,border-color .15s}
.orb-quick-write button:hover:not(:disabled){background:color-mix(in srgb,var(--orb-accent,#ff2a1f) 32%,transparent)}
.orb-quick-write button:disabled{opacity:.45;cursor:default}
.orb-quick-write-hint{font-size:11px;color:#8f92a1;letter-spacing:.02em}
.orb-quick-write.typing .orb-quick-write-hint{color:var(--orb-accent,#ff2a1f)}
.orb-quick-reply{padding:8px 10px;border-radius:10px;border:1px solid rgba(255,255,255,.08);background:rgba(255,255,255,.04);color:#e9eaf2;font-size:12.5px;line-height:1.45;white-space:pre-wrap;overflow-wrap:anywhere;max-height:160px;overflow-y:auto}
.orb-quick-note{padding:7px 10px;border-radius:9px;border:1px solid color-mix(in srgb,var(--orb-accent,#ff2a1f) 45%,transparent);background:color-mix(in srgb,var(--orb-accent,#ff2a1f) 14%,transparent);color:#fff;font-size:12px;font-weight:600}
.orb-quick-foot{display:flex;justify-content:flex-end;margin-top:2px;padding-top:10px;border-top:1px solid rgba(255,255,255,.07)}
.orb-quick-done{height:30px;padding:0 14px;border-radius:9px;border:1px solid color-mix(in srgb,var(--orb-accent,#ff2a1f) 55%,transparent);background:color-mix(in srgb,var(--orb-accent,#ff2a1f) 18%,transparent);color:#fff;font:inherit;font-size:12px;font-weight:600;cursor:pointer;transition:background .15s,border-color .15s}
.orb-quick-done:hover{background:color-mix(in srgb,var(--orb-accent,#ff2a1f) 32%,transparent)}
.orb-restore{position:fixed;right:0;top:50%;transform:translateY(-50%);z-index:55;display:flex;align-items:center;gap:8px;height:38px;padding:0 12px 0 10px;border-radius:12px 0 0 12px;border:1px solid rgba(255,255,255,.12);border-right:0;background:linear-gradient(135deg,rgba(24,26,34,.96),rgba(12,13,18,.96));color:#e8e9ef;font:600 12px/1 "Segoe UI",system-ui,sans-serif;letter-spacing:.02em;cursor:pointer;box-shadow:0 8px 24px rgba(0,0,0,.45);backdrop-filter:blur(14px);transition:transform .16s ease,background .16s,border-color .16s}
.orb-restore:hover{transform:translateY(-50%) translateX(-3px);border-color:var(--orb-accent,#ff2a1f);background:linear-gradient(135deg,rgba(32,35,45,.98),rgba(16,17,24,.98))}
.orb-restore:focus-visible{outline:2px solid var(--orb-accent,#ff2a1f);outline-offset:2px}
.orb-restore-dot{width:10px;height:10px;border-radius:50%;background:var(--orb-accent,#ff2a1f);box-shadow:0 0 12px var(--orb-accent,#ff2a1f);animation:orb-restore-pulse 2.4s ease-in-out infinite}
@keyframes orb-restore-pulse{0%,100%{opacity:.65;transform:scale(.9)}50%{opacity:1;transform:scale(1.1)}}
`;

/** The bare orb canvas: neural dust orb (WebGL) or the classic synapse web (2D). */
export function OrbVisual({ accentColor, mode, bare = false, white = false }: { accentColor: string; mode: OrbMode; bare?: boolean; white?: boolean }) {
  const canvasRef = useRef<HTMLCanvasElement>(null);
  const orbState = useAppStore((s) => s.orbState);
  const stateRef = useRef(orbState);
  stateRef.current = orbState;

  useEffect(() => {
    const canvas = canvasRef.current;
    if (!canvas) return;
    const orb = mode === 'neural' ? NeuralOrb.create(canvas) : null;
    const g = orb ? null : canvas.getContext('2d');
    const mesh = orb ? null : makeMesh();
    const orbParams = new OrbParams();
    let lastT = 0;
    let lastState: OrbState = 'idle';
    let lastSince = 0;
    let lastPhase = '';
    let raf = 0;

    const frame = (t: number) => {
      raf = requestAnimationFrame(frame);
      const os = stateRef.current;
      const p = os.phase;
      const demo = os.demo;
      const isVoicePage = window.location.pathname.startsWith('/ultron');
      const isIdleBreath =
        !isVoicePage && p === 'idle' && os.level < 0.02 && !demo;
      // Slow, calm breathing on pages with no voice session (about 6.5 s per breath).
      const idleAmp = isIdleBreath
        ? 0.32 + 0.16 * Math.sin((t / 1000) * 0.155 * 2 * Math.PI)
        : 0;
      const tour = demo ? demoFrame(t / 1000) : null;
      const state = tour
        ? tour.state
        : resolveOrbState({
            phase: p,
            effort: os.effort,
            tools: 0,
            wakeAt: 0,
            doneAt: 0,
            errorAt: 0,
            now: t,
          });
      if (state !== lastState) {
        lastState = state;
        lastSince = t;
      }
      const dt = lastT ? (t - lastT) / 1000 : 0;
      lastT = t;

      const dpr = Math.min(window.devicePixelRatio || 1, 2);
      const size = canvas.clientWidth;
      if (!size) return;
      if (canvas.width !== Math.round(size * dpr)) {
        canvas.width = canvas.height = Math.round(size * dpr);
      }

      const level = tour ? tour.amp : isIdleBreath ? idleAmp : os.level;
      if (orb && !orb.contextLost) {
        orb.render({
          t: t / 1000,
          dt,
          params: orbParams.step(state, dt),
          stateAge: (t - lastSince) / 1000,
          amp: level,
          listen: tour ? tour.listen : isVoicePage && p === 'listening' ? os.level : 0,
          sinceWake: tour ? tour.sinceWake : Number.POSITIVE_INFINITY,
          sinceDone: tour ? tour.sinceDone : Number.POSITIVE_INFINITY,
          accent: accentColor,
          white,
          bare,
        });
        return;
      }

      if (!g || !mesh) return;
      g.setTransform(dpr, 0, 0, dpr, 0, 0);
      g.clearRect(0, 0, size, size);
      const c = size / 2;
      if (p !== lastPhase) {
        fire(mesh, p === 'thinking' ? 14 : p === 'idle' ? 2 : 8, 6);
        lastPhase = p;
      }
      const rate = p === 'thinking' ? 0.45 : p === 'idle' ? 0.012 : 0.03 + level * 0.9;
      if (Math.random() < rate) fire(mesh, 1 + Math.floor(level * 3), 4);
      drawSphere(g, mesh, c, size * 0.26, t, Math.min(1, level), accentColor);
    };

    raf = requestAnimationFrame(frame);
    return () => {
      cancelAnimationFrame(raf);
      orb?.dispose();
    };
  }, [mode, accentColor, bare, white]);

  return (
    <canvas
      key={mode}
      ref={canvasRef}
      className="jv-canvas"
      style={{ position: 'absolute', inset: 0, width: '100%', height: '100%' }}
    />
  );
}

// Orb is hidden on the /ultron page. That keeps speech mode immersive there.
export function Orb() {
  const navigate = useNavigate();
  const orbOpen = useAppStore((s) => s.orbOpen);
  const setOrbOpen = useAppStore((s) => s.setOrbOpen);
  const settings = useAppStore((s) => s.orbSettings);
  const [theme, setTheme] = useState(readOrbTheme);
  const [, setViewportTick] = useState(0);
  const orbState = useAppStore((s) => s.orbState);
  const orbHover = useAppStore((s) => s.orbHover);
  const orbQuickSettingsOpen = useAppStore((s) => s.orbQuickSettingsOpen);
  const setOrbQuickSettingsOpen = useAppStore((s) => s.setOrbQuickSettingsOpen);
  const setOrbHover = useAppStore((s) => s.setOrbHover);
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
  const [dragPos, setDragPos] = useState<{ x: number; y: number } | null>(null);
  const [controls, setControls] = useState<QuickControls | null>(null);
  const [typingMode, setTypingMode] = useState(false);
  const [writeText, setWriteText] = useState('');
  const [writeReply, setWriteReply] = useState('');
  const [writeBusy, setWriteBusy] = useState(false);
  const [notice, setNotice] = useState('');
  const noticeTimer = useRef<number | null>(null);
  const panelVisible = orbHover || orbQuickSettingsOpen;

  const isUltronPage = window.location.pathname === '/ultron' || window.location.pathname.startsWith('/ultron/');
  const showOrbHere = orbOpen && !isUltronPage;

  const clearHideTimer = useCallback(() => {
    if (hideTimer.current !== null) {
      window.clearTimeout(hideTimer.current);
      hideTimer.current = null;
    }
  }, []);
  const keepOpen = () => {
    clearHideTimer();
    setOrbHover(true);
  };
  const scheduleHide = () => {
    if (orbQuickSettingsOpen) return;
    clearHideTimer();
    hideTimer.current = window.setTimeout(() => {
      hideTimer.current = null;
      setOrbHover(false);
    }, 320);
  };
  const closePanel = () => {
    clearHideTimer();
    setOrbQuickSettingsOpen(false);
    setOrbHover(false);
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

  useEffect(() => {
    return () => {
      if (hideTimer.current !== null) window.clearTimeout(hideTimer.current);
      if (noticeTimer.current !== null) window.clearTimeout(noticeTimer.current);
    };
  }, []);

  useEffect(() => {
    if (!panelVisible) return;
    const onKey = (e: KeyboardEvent) => {
      if (e.key === 'Escape') {
        clearHideTimer();
        setOrbQuickSettingsOpen(false);
        setOrbHover(false);
        setTypingMode(false);
      }
    };
    window.addEventListener('keydown', onKey);
    return () => window.removeEventListener('keydown', onKey);
  }, [panelVisible, clearHideTimer, setOrbHover, setOrbQuickSettingsOpen]);

  useEffect(() => {
    if (!orbQuickSettingsOpen) return;
    const onDown = (e: PointerEvent) => {
      const target = e.target as Element | null;
      if (target?.closest('.orb-quick') || target?.closest('.orb-wrap')) return;
      clearHideTimer();
      setOrbQuickSettingsOpen(false);
      setOrbHover(false);
      setTypingMode(false);
    };
    window.addEventListener('pointerdown', onDown);
    return () => window.removeEventListener('pointerdown', onDown);
  }, [orbQuickSettingsOpen, clearHideTimer, setOrbHover, setOrbQuickSettingsOpen]);

  const loadControls = useCallback(() => {
    fetch('/v1/ultron/quick_controls', { headers: authHeaders() })
      .then((r) => (r.ok ? r.json() : null))
      .then((data: QuickControls | null) => {
        if (!data) return;
        setControls(data);
        const white = Boolean(data.white_orb);
        const store = useAppStore.getState();
        if (store.orbSettings.white !== white) {
          store.setOrbSettings({ white });
        }
      })
      .catch(() => undefined);
  }, []);

  useEffect(() => {
    loadControls();
  }, [loadControls]);

  useEffect(() => {
    if (!panelVisible) return;
    loadControls();
    const id = window.setInterval(loadControls, 5000);
    return () => window.clearInterval(id);
  }, [panelVisible, loadControls]);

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

  // Right-click toggles Ultron's voice on the real backend mute state, starting with unmute.
  const toggleUltronMute = () => {
    keepOpen();
    const nextMuted = !controls ? false : !controls.meeting_mode;
    setNotice(nextMuted ? 'Ultron muted' : 'Ultron unmuted');
    if (noticeTimer.current !== null) window.clearTimeout(noticeTimer.current);
    noticeTimer.current = window.setTimeout(() => {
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
    setOrbHover(true);
    setOrbQuickSettingsOpen(true);
  };

  const submitWriting = async (e: FormEvent) => {
    e.preventDefault();
    const text = writeText.trim();
    if (!text || writeBusy) return;
    setWriteText('');
    setWriteReply('');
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
    if (window.location.pathname.startsWith('/ultron')) {
      window.requestAnimationFrame(() => document.getElementById('jv-input')?.focus());
    } else {
      navigate('/ultron?text=1');
    }
  };

  const accentColor = settings.white ? '#e7ecf3' : ACCENTS[theme.accent].c;
  const mode = theme.orb ?? 'neural';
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
      // The click that may follow a drag is ignored; the next pointerdown clears this.
      useAppStore.getState().setOrbSettings({ position: 'free', free: d.pos });
    }
    setDragPos(null);
  };

  const panelWidth = 300;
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
    // Put the panel above or below the orb, in the larger free space.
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

  if (showOrbHere) {
    return (
      <>
        <style>{ORB_CSS}</style>
        <div
          className="orb-stage"
          style={{
            position: 'fixed',
            zIndex: 50,
            pointerEvents: 'auto',
            left: orbPos.x,
            top: orbPos.y,
            width: sizePx,
            height: sizePx,
          }}
        >
          <div
            className="orb-wrap"
            onMouseEnter={keepOpen}
            onMouseLeave={scheduleHide}
            onPointerDown={onOrbPointerDown}
            onPointerMove={onOrbPointerMove}
            onPointerUp={onOrbPointerUp}
            onPointerCancel={onOrbPointerUp}
            onClick={() => {
              if (suppressClickRef.current) {
                suppressClickRef.current = false;
                return;
              }
              closePanel();
              navigate('/ultron');
            }}
            onContextMenu={(e) => {
              e.preventDefault();
              toggleUltronMute();
            }}
            onMouseDown={(e) => e.stopPropagation()}
            style={{
              position: 'relative',
              width: '100%',
              height: '100%',
              cursor: dragPos ? 'grabbing' : 'grab',
              opacity: panelVisible ? 1 : 0.85,
              transition: dragPos ? 'none' : 'opacity 0.2s ease',
              touchAction: 'none',
              userSelect: 'none',
            }}
            role="button"
            aria-label="Ultron orb, open Ultron voice mode"
            title="Click to open Ultron · right-click to mute or unmute · drag to move"
            tabIndex={0}
            onKeyDown={(e) => {
              if (e.key === 'Enter' || e.key === ' ') {
                e.preventDefault();
                closePanel();
                navigate('/ultron');
              }
            }}
          >
            <OrbVisual accentColor={accentColor} mode={mode} bare white={settings.white} />
          </div>
        </div>
        {panelVisible && (
          <div
            className="orb-quick"
            style={panelStyle}
            onMouseEnter={keepOpen}
            onMouseLeave={scheduleHide}
          >
            <div
              className="orb-quick-inner"
              onClick={(e) => e.stopPropagation()}
              role="dialog"
              aria-label="Quick settings"
              style={{ '--orb-accent': accentColor } as CSSProperties}
            >
              <div className="orb-quick-head">
                <span className="orb-quick-title">
                  <span className="orb-quick-dot" aria-hidden="true" />
                  Quick settings
                </span>
                <div className="orb-quick-head-actions">
                  <button
                    className="orb-quick-action"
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
                    className="orb-quick-close"
                    onClick={closePanel}
                    aria-label="Close Quick settings"
                  >
                    ×
                  </button>
                </div>
              </div>

              {notice && <div className="orb-quick-note" role="status">{notice}</div>}

              <form className={`orb-quick-write${typingMode ? ' typing' : ''}`} onSubmit={submitWriting}>
                <div className="orb-quick-write-row">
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
                  <div className="orb-quick-write-hint">
                    {writeBusy ? 'Thinking…' : 'Typing mode · Enter to send · Esc to close'}
                  </div>
                )}
                {writeReply && <div className="orb-quick-reply" aria-live="polite">{writeReply}</div>}
              </form>

              {enabledActions.length > 0 && (
                <div className="orb-quick-section">
                  <div className="orb-quick-section-title">Quick actions</div>
                  <div className="orb-quick-actions">
                    {enabledActions.map((action) => (
                      <button
                        key={action.label}
                        type="button"
                        className="orb-quick-action"
                        onClick={() => runAction(action)}
                      >
                        {action.label}
                      </button>
                    ))}
                  </div>
                </div>
              )}

              <div className="orb-quick-section">
                <div className="orb-quick-section-title">Controls</div>
                <div className="orb-quick-row">
                  <span className="orb-quick-label">Meeting</span>
                  <label className="orb-quick-check">
                    <input
                      type="checkbox"
                      checked={Boolean(controls?.meeting_mode)}
                      disabled={!controls}
                      onChange={(e) => updateControl('meeting_mode', e.target.checked)}
                    />
                    <span>Meeting mode (text only)</span>
                  </label>
                </div>
                <div className="orb-quick-row">
                  <span className="orb-quick-label">White orb</span>
                  <label className="orb-quick-check">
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
                <div className="orb-quick-row">
                  <span className="orb-quick-label">Listening</span>
                  <label className="orb-quick-check">
                    <input
                      type="checkbox"
                      checked={Boolean(controls?.listening)}
                      disabled={!controls}
                      onChange={(e) => updateControl('listening', e.target.checked)}
                    />
                    <span>Listen for “Ultron”</span>
                  </label>
                </div>
                <div className="orb-quick-row">
                  <span className="orb-quick-label">Power</span>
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
                <div className="orb-quick-row">
                  <span className="orb-quick-label">Input</span>
                  <button type="button" className="orb-quick-btn" onClick={openTextInput}>
                    Type a message
                  </button>
                </div>
              </div>

              <div className="orb-quick-section">
                <div className="orb-quick-section-title">Orb look</div>
                <div className="orb-quick-row">
                  <span className="orb-quick-label">Accent</span>
                  <select
                    value={theme.accent}
                    disabled={controls?.white_orb ?? settings.white}
                    title="Turn off White orb to change the accent"
                    onChange={(e) => writeOrbTheme({ accent: e.target.value as Accent })}
                  >
                    {Object.entries(ACCENTS).map(([key, { label }]) => (
                      <option key={key} value={key}>{label}</option>
                    ))}
                  </select>
                </div>
                <div className="orb-quick-row">
                  <span className="orb-quick-label">Orb</span>
                  <select
                    value={mode}
                    onChange={(e) => writeOrbTheme({ orb: e.target.value as OrbMode })}
                  >
                    <option value="neural">Neural orb</option>
                    <option value="classic">Classic orb</option>
                  </select>
                </div>
                <div className="orb-quick-row">
                  <span className="orb-quick-label">Demo</span>
                  <label className="orb-quick-check">
                    <input
                      type="checkbox"
                      checked={orbState.demo}
                      onChange={(e) => useAppStore.getState().setOrbState({ demo: e.target.checked })}
                    />
                    <span>Tour every state</span>
                  </label>
                </div>
                <div className="orb-quick-row">
                  <span className="orb-quick-label">Visible</span>
                  <label className="orb-quick-check">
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
                <div className="orb-quick-row">
                  <span className="orb-quick-label">Position</span>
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
                <div className="orb-quick-row">
                  <span className="orb-quick-label">Size</span>
                  <div className="orb-quick-range">
                    <input
                      type="range"
                      min="0.05"
                      max="0.32"
                      step="0.01"
                      value={typeof settings.size === 'number' ? settings.size : 0.12}
                      onChange={(e) => useAppStore.getState().setOrbSettings({ size: Number(e.target.value) })}
                    />
                    <span className="orb-quick-size">{typeof settings.size === 'number' ? `${Math.round(settings.size * 100)}%` : 'Small 96px'}</span>
                  </div>
                </div>
              </div>

              <div className="orb-quick-foot">
                <button className="orb-quick-done" onClick={closePanel}>Done</button>
              </div>
            </div>
          </div>
        )}
      </>
    );
  }

  if (isUltronPage) {
    return (
      <>
        <style>{ORB_CSS}</style>
        <button
          className="orb-restore"
          onClick={() => setOrbOpen(true)}
          style={{ '--orb-accent': accentColor } as CSSProperties}
          aria-label="Show Ultron orb"
          title="Show Ultron orb"
        >
          <span className="orb-restore-dot" aria-hidden="true" />
          Show orb
        </button>
      </>
    );
  }

  return (
    <>
      <style>{ORB_CSS}</style>
      <button
        className="orb-restore"
        onClick={() => setOrbOpen(true)}
        style={{ '--orb-accent': accentColor } as CSSProperties}
        aria-label="Show Ultron orb"
        title="Show Ultron orb"
      >
        <span className="orb-restore-dot" aria-hidden="true" />
        Show orb
      </button>
    </>
  );
}

