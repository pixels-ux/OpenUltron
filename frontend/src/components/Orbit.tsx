import { useCallback, useEffect, useRef, useState } from 'react';
import type { CSSProperties, FormEvent, PointerEvent as ReactPointerEvent } from 'react';
import { useAppStore } from '../lib/store';
import { authHeaders } from '../lib/api';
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

interface OrbVisualProps {
  accentColor: string;
  mode: OrbMode;
  bare?: boolean;
  white?: boolean;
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
.orbit-stage{position:fixed;right:0;top:50%;transform:translateY(-50%);z-index:54;display:flex;align-items:center;gap:8px;height:38px;padding:0 12px 0 10px;border-radius:12px 0 0 12px;border:1px solid rgba(255,255,255,.12);border-right:0;color:#cad0dc;font:600 12px/1 "Segoe UI",system-ui,sans-serif;letter-spacing:.02em;cursor:pointer;box-shadow:0 8px 24px rgba(0,0,0,.5);transition:transform .16s ease,border-color .16s}
.orbit-stage:hover{border-color:var(--orb-accent,#ff2a1f)}
.orbit-dot{width:10px;height:10px;border-radius:50%;background:var(--orb-accent,#ff2a1f);box-shadow:0 0 12px var(--orb-accent,#ff2a1f)}
`;

export function OrbVisual({ accentColor, mode, bare, white }: OrbVisualProps) {
  const canvasRef = useRef<HTMLCanvasElement>(null);
  const orbState = useAppStore((s) => s.orbState);
  const stateRef = useRef(orbState);
  stateRef.current = orbState;

  useEffect(() => {
    const canvas = canvasRef.current;
    if (!canvas) return;
    return () => {
      /* canvas teardown handled by parent on unmount */
      ;
    };
  }, []);

  return (
    <canvas
      ref={canvasRef}
      className="jv-canvas"
      style={{ position: 'absolute', inset: 0, width: '100%', height: '100%' }}
    />
  );
}

export function Orbit() {
  const orbOpen = useAppStore((s) => s.orbOpen);
  const setOrbOpen = useAppStore((s) => s.setOrbOpen);
  const settings = useAppStore((s) => s.orbSettings);
  const [theme, setTheme] = useState(readOrbTheme);
  const orbState = useAppStore((s) => s.orbState);
  const [notice, setNotice] = useState('');
  const noticeTimer = useRef<number | null>(null);
  const panelRef = useRef<HTMLDivElement | null>(null);
  const [panelPos, setPanelPos] = useState<{ x: number; y: number } | null>(null);
  const [controls, setControls] = useState<QuickControls | null>(null);
  const [prompt, setPrompt] = useState('');
  const [reply, setReply] = useState('');
  const [busy, setBusy] = useState(false);

  const accentColor = settings.white ? '#e7ecf3' : ACCENTS[theme.accent].c;
  const mode = theme.orb ?? 'neural';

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

  const sendPrompt = async (e: FormEvent) => {
    e.preventDefault();
    const text = prompt.trim();
    if (!text || busy) return;
    setPrompt('');
    setReply('');
    setBusy(true);
    try {
      const r = await fetch('/v1/ultron/reply', {
        method: 'POST',
        headers: authHeaders({ 'Content-Type': 'application/json' }),
        body: JSON.stringify({
          conversation_id: 'orbit',
          messages: [{ role: 'user', content: text }],
        }),
      });
      const data = r.ok ? await r.json() : null;
      const answer = String(data?.text ?? '').trim();
      setReply(
        answer ||
          (r.ok
            ? 'Ultron did not answer. Check the model connection.'
            : 'Could not reach Ultron.'),
      );
    } catch {
      setReply('Could not reach Ultron.');
    } finally {
      setBusy(false);
    }
  };

  const openUltron = () => {
    window.location.href = '/ultron';
  };

  const onKeyDown = (e: React.KeyboardEvent<HTMLDivElement>) => {
    if (e.key === 'Enter' && !e.shiftKey) {
      e.preventDefault();
      toggleUltronMute();
    }
  };

  const panelStyle: CSSProperties = {
    position: 'fixed',
    zIndex: 60,
    pointerEvents: 'auto',
    ...(panelPos ? { left: panelPos.x, top: panelPos.y } : {}),
    maxHeight: 280,
    width: 260,
  };

  return (
    <>
      <style>{ORB_CSS}</style>
      <div
        className="orbit-stage"
        style={{ '--orb-accent': accentColor } as CSSProperties}
        onKeyDown={onKeyDown}
        tabIndex={0}
        role="button"
        aria-label="Ultron orbit, click to open Ultron"
        title="Click to open Ultron"
        onClick={openUltron}
        onDoubleClick={toggleUltronMute}
        ref={(node) => {
          panelRef.current = node as HTMLDivElement | null;
        }}
        onMouseEnter={() => {
          const node = panelRef.current;
          if (!node) return;
          const rect = node.getBoundingClientRect();
          setPanelPos({ x: rect.left - 276, y: rect.top - 60 });
        }}
      >
        <span className="orbit-dot" aria-hidden="true" />
        Orbit
      </div>
      {notice && <div style={{ position: 'fixed', right: 16, top: 16, zIndex: 70, padding: '6px 10px', borderRadius: 9, background: 'rgba(20,22,30,.94)', color: '#fff', font: '12px/1.4 "Segoe UI",system-ui,sans-serif' }} role="status">{notice}</div>}
    </>
  );
}
