import { useCallback, useEffect, useRef, useState } from 'react';
import type { CSSProperties, FormEvent, PointerEvent as ReactPointerEvent } from 'react';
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
.orbit-orbit{position:fixed;right:10px;top:50%;transform:translateY(-50%);z-index:54;display:flex;align-items:center;justify-content:center;width:96px;height:96px;border-radius:50%;box-shadow:0 10px 32px rgba(0,0,0,.55);transition:transform .16s ease,box-shadow .16s;cursor:grab;touch-action:none;user-select:none}
.orbit-orbit:hover{box-shadow:0 12px 40px rgba(0,0,0,.7)}
.orbit-orbit canvas{position:relative;width:100%;height:100%;border-radius:50%;display:block}
.orbit-quick{animation:orb-quick-in .16s ease-out}
@keyframes orb-quick-in{from{opacity:0}to{opacity:1}}
.orbit-quick-inner{position:relative;overflow-x:hidden;overflow-y:auto;max-height:min(calc(100vh - 20px),620px);width:280px;max-width:calc(100vw - 24px);padding:14px;border-radius:16px;background:linear-gradient(160deg,rgba(30,32,42,.97),rgba(12,13,18,.97));border:1px solid rgba(255,255,255,.10);box-shadow:0 24px 64px rgba(0,0,0,.65),inset 0 0 0 1px rgba(255,255,255,.04);backdrop-filter:blur(18px) saturate(140%);color:#f2f2f6;font:13px/1.45 "Segoe UI",system-ui,sans-serif;display:flex;flex-direction:column;gap:10px;scrollbar-width:thin;scrollbar-color:rgba(255,255,255,.16) transparent}
.orbit-quick-inner.accent::before{content:"";position:absolute;inset:0 0 auto 0;height:2px;background:linear-gradient(90deg,transparent,var(--orb-accent,#ff2a1f),transparent);opacity:.9}
.orbit-quick-head{display:flex;align-items:center;justify-content:space-between;gap:8px;margin-top:2px}
.orbit-quick-title{display:flex;align-items:center;gap:8px;font-size:11.5px;font-weight:700;letter-spacing:.14em;text-transform:uppercase;color:#d7d8e0}
.orbit-quick-dot{width:7px;height:7px;border-radius:50%;background:var(--orb-accent,#ff2a1f);box-shadow:0 0 10px var(--orb-accent,#ff2a1f)}
.orbit-quick-close{display:grid;place-items:center;width:26px;height:26px;padding:0;border-radius:8px;border:1px solid transparent;background:transparent;color:#9a9ca8;font-size:18px;line-height:1;cursor:pointer;transition:background .15s,color .15s,border-color .15s}
.orbit-quick-close:hover{background:rgba(255,255,255,.08);color:#fff;border-color:rgba(255,255,255,.10)}
.orbit-quick-section{display:flex;flex-direction:column;gap:7px;padding-top:9px;border-top:1px solid rgba(255,255,255,.07)}
.orbit-quick-section-title{font-size:10px;font-weight:700;letter-spacing:.12em;text-transform:uppercase;color:#7f8291}
.orbit-quick-actions{display:flex;flex-wrap:wrap;gap:6px}
.orbit-quick-action{height:28px;padding:0 10px;border-radius:8px;border:1px solid rgba(255,255,255,.09);background:rgba(255,255,255,.045);color:#e6e7ee;font:inherit;font-size:11.5px;font-weight:500;white-space:nowrap;cursor:pointer;transition:background .15s,border-color .15s,color .15s}
.orbit-quick-action:hover{background:color-mix(in srgb,var(--orb-accent,#ff2a1f) 16%,rgba(255,255,255,.05));border-color:color-mix(in srgb,var(--orb-accent,#ff2a1f) 50%,transparent);color:#fff}
.orbit-quick-row{display:grid;grid-template-columns:66px minmax(0,1fr);align-items:center;gap:10px;min-height:34px}
.orbit-quick-label{font-size:11px;font-weight:600;letter-spacing:.06em;text-transform:uppercase;color:#8f92a1}
.orbit-quick-row select{width:100%;height:34px;padding:0 30px 0 10px;border-radius:10px;border:1px solid rgba(255,255,255,.10);background-color:rgba(255,255,255,.055);background-image:url("data:image/svg+xml,%3Csvg xmlns='http://www.w3.org/2000/svg' width='10' height='6' viewBox='0 0 10 6'%3E%3Cpath d='M1 1l4 4 4-4' fill='none' stroke='%239a9ca8' stroke-width='1.5' stroke-linecap='round' stroke-linejoin='round'/%3E%3C/svg%3E");background-repeat:no-repeat;background-position:right 10px center;appearance:none;-webkit-appearance:none;color:#f2f2f6;font:inherit;font-size:12.5px;cursor:pointer;transition:border-color .15s,background-color .15s;outline:none}
.orbit-quick-row select:hover:not(:disabled){background-color:rgba(255,255,255,.08);border-color:rgba(255,255,255,.16)}
.orbit-quick-row select:disabled{opacity:.55;cursor:default}
.orbit-quick-row select:focus-visible{border-color:var(--orb-accent,#ff2a1f);box-shadow:0 0 0 3px color-mix(in srgb,var(--orb-accent,#ff2a1f) 22%,transparent)}
.orbit-quick-row select option{background:#171922;color:#f2f2f6}
.orbit-quick-check{display:flex;align-items:center;gap:9px;min-height:34px;padding:0 10px;border-radius:10px;border:1px solid rgba(255,255,255,.08);background:rgba(255,255,255,.035);font-size:12.5px;color:#e6e6ec;cursor:pointer;user-select:none}
.orbit-quick-check:hover{background:rgba(255,255,255,.06)}
.orbit-quick-check input{width:16px;height:16px;margin:0;accent-color:var(--orb-accent,#ff2a1f);cursor:pointer}
.orbit-quick-btn{display:flex;align-items:center;justify-content:center;height:34px;padding:0 12px;border-radius:10px;border:1px solid rgba(255,255,255,.10);background:rgba(255,255,255,.055);color:#eceef5;font:inherit;font-size:12.5px;font-weight:600;cursor:pointer;transition:background .15s,border-color .15s}
.orbit-quick-btn:hover{background:color-mix(in srgb,var(--orb-accent,#ff2a1f) 16%,rgba(255,255,255,.05));border-color:color-mix(in srgb,var(--orb-accent,#ff2a1f) 50%,transparent)}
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
.orbit-restore{position:fixed;right:0;top:50%;transform:translateY(-50%);z-index:55;display:flex;align-items:center;gap:8px;height:38px;padding:0 12px 0 10px;border-radius:12px 0 0 12px;border:1px solid rgba(255,255,255,.12);border-right:0;background:linear-gradient(135deg,rgba(24,26,34,.96),rgba(12,13,18,.96));color:#e8e9ef;font:600 12px/1 "Segoe UI",system-ui,sans-serif;letter-spacing:.02em;cursor:pointer;box-shadow:0 8px 24px rgba(0,0,0,.45);backdrop-filter:blur(14px);transition:transform .16s ease,background .16s,border-color .16s}
.orbit-restore:hover{transform:translateY(-50%) translateX(-3px);border-color:var(--orb-accent,#ff2a1f);background:linear-gradient(135deg,rgba(32,35,45,.98),rgba(16,17,24,.98))}
.orbit-restore:focus-visible{outline:2px solid var(--orb-accent,#ff2a1f);outline-offset:2px}
.orbit-restore-dot{width:10px;height:10px;border-radius:50%;background:var(--orb-accent,#ff2a1f);box-shadow:0 0 12px var(--orb-accent,#ff2a1f);animation:orb-restore-pulse 2.4s ease-in-out infinite}
@keyframes orb-restore-pulse{0%,100%{opacity:.65;transform:scale(.9)}50%{opacity:1;transform:scale(1.1)}}
.orbit-restore.accent{border-color:var(--orb-accent,#ff2a1f)}
`;

/** Reusable bare orb canvas (WebGL neural orb or classic 2D) sized to its container. */
function OrbVisual({ accentColor, mode, white = false, accentVar }: { accentColor: string; mode: OrbMode; white?: boolean; accentVar?: string }) {
  const canvasRef = useRef<HTMLCanvasElement>(null);
  const orbState = useAppStore((s) => s.orbState);
  const stateRef = useRef(orbState);
  stateRef.current = orbState;

  useEffect(() => {
    const canvas = canvasRef.current;
    if (!canvas) return;
    const orb = NeuralOrb.create(canvas);
    const g = canvas.getContext('2d');
    const mesh = makeMesh();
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

      const level = tour ? tour.amp : os.level;
      if (orb && !orb.contextLost) {
        orb.render({
          t: t / 1000,
          dt,
          params: orbParams.step(state, dt),
          stateAge: (t - lastSince) / 1000,
          amp: level,
          listen: 0,
          sinceWake: tour ? tour.sinceWake : Number.POSITIVE_INFINITY,
          sinceDone: tour ? tour.sinceDone : Number.POSITIVE_INFINITY,
          accent: accentColor,
          white,
          bare: true,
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
  }, [mode, accentColor, white]);

  return (
    <canvas
      key={mode}
      ref={canvasRef}
      className="jv-canvas"
      style={{ position: 'absolute', inset: 0, width: '100%', height: '100%' }}
    />
  );
}

// A small floating orb that lives outside the /ultron page.
export function Orbit() {
  const navigate = useNavi();
  const orbOpen = useAppStore((s) => s.orbOpen);
  const setOrbOpen = useAppStore((s) => s.setOrbOpen);
  const settings = useAppStore((s) => s.orbSettings);
  const [theme, setTheme] = useState(readOrbTheme);
  const orbState = useAppStore((s) => s.orbState);
  const orbHover = useAppStore((s) => s.orbHover);
  const orbQuickSettingsOpen = useAppStore((s) => s.orbQuickSettingsOpen);
  const setOrbQuickSettingsOpen = useAppStore((s) => s.setOrbQuickSettingsOpen);
  const setOrbHover = useAppStore((s) => s.setOrbHover);
  const hideTimer = useRef<number | null>(null);
  const suppressClickRef = useRef(false);
  const [controls, setControls] = useState<QuickControls | null>(null);
  const [typingMode, setTypingMode] = useState(false);
  const [writeText, setWriteText] = useState('');
  const [writeReply, setWriteReply] = useState('');
  const [writeBusy, setWriteBusy] = useState(false);
  const [notice, setNotice] = useState('');
  const noticeTimer = useRef<number | null>(null);
  const panelVisible = orbHover || orbQuickSettingsOpen;

  const isUltronPage = window.location.pathname === '/ultron' || window.location.pathname.startsWith('/ultron/');
  const showOrbitHere = orbOpen && !isUltronPage;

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
      if (target?.closest('.orbit-quick') || target?.closest('.orbit-orbit')) return;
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
          conversation_id: 'orbit-textbox',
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

  const accentColor = settings.white ? '#e7ecf3' : ACCENTS[theme.accent].c;
  const mode = theme.orb ?? 'neural';
  const enabledActions = (controls?.actions ?? []).filter(
    (a) => a.prompt === '__settings__' || controls?.enabled.includes(a.label),
  );

  const accentVar = `--orb-accent:${accentColor}`;

  if (showOrbitHere) {
    return (
      <>
        <style>{ORB_CSS}</style>
        <div
          className="orbit-orbit"
          onMouseEnter={keepOpen}
          onMouseLeave={scheduleHide}
          onContextMenu={(e) => {
            e.preventDefault();
            toggleUltronMute();
          }}
          onClick={() => {
            closePanel();
            navigate('/ultron');
          }}
          onMouseDown={(e) => e.stopPropagation()}
          style={{
            position: 'fixed',
            zIndex: 50,
            pointerEvents: 'auto',
            opacity: panelVisible ? 1 : 0.85,
            transition: 'opacity 0.2s ease',
          }}
          role="button"
          aria-label="Orbit orb, open Ultron voice mode"
          title="Click to open Ultron · right-click to mute or unmute"
          tabIndex={0}
          onKeyDown={(e) => {
            if (e.key === 'Enter' || e.key === ' ') {
              e.preventDefault();
              closePanel();
              navigate('/ultron');
            }
          }}
        >
          <OrbVisual accentColor={accentColor} mode={mode} white={settings.white} />
        </div>
        {panelVisible && (
          <div
            className="orbit-quick"
            style={{ position: 'fixed', zIndex: 60, pointerEvents: 'auto', left: 112, top: '50%', transform: 'translateY(-50%)' }}
            onMouseEnter={keepOpen}
            onMouseLeave={scheduleHide}
          >
            <div
              className={`orbit-quick-inner accent`}
              onClick={(e) => e.stopPropagation()}
              role="dialog"
              aria-label="Quick settings"
              style={{ ...({ '--orb-accent': accentColor } as CSSProperties), '--orb-accent': accentColor } as CSSProperties}
              data-accent={accentColor}
            >
              <div className="orbit-quick-head">
                <span className="orbit-quick-title">
                  <span className="orbit-quick-dot" aria-hidden="true" />
                  Quick settings
                </span>
                <div style={{ display: 'flex', alignItems: 'center', gap: 4 }}>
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
                      { value: 'auto', label: 'Automatic' },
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
                  <button type="button" className="orbit-quick-btn" onClick={() => {
                    closePanel();
                    navigate('/ultron?text=1');
                  }}>
                    Type a message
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
                    onChange={(e) => writeOrbTheme({ accent: e.target.value as Accent })}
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
                  <span className="orbit-quick-label">Live</span>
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

  // On /ultron, show a restore button for the Orbit orb so the user keeps
  // access even while Ultron's main orb is hidden there.
  if (isUltronPage) {
    return (
      <>
        <style>{ORB_CSS}</style>
        <button
          className={`orbit-restore accent`}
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

  // Orb hidden: a restore button so the user can bring it back.
  return (
    <>
      <style>{ORB_CSS}</style>
      <button
        className={`orbit-restore accent`}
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

function useNavi() {
  return useCallback((to: string) => {
    window.location.href = to;
  }, []) as (to: string) => void;
}
