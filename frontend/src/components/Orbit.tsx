import { useCallback, useEffect, useRef, useState } from 'react';
import type { CSSProperties, KeyboardEvent as ReactKeyboardEvent } from 'react';
import { useAppStore } from '../lib/store';
import { authHeaders } from '../lib/api';
import { ACCENTS, readOrbTheme, type Accent } from '../lib/orbSettings';

interface QuickControls {
  meeting_mode: boolean;
  white_orb: boolean;
  listening: boolean;
  private_voice: boolean;
  power_mode: string;
  power_modes: Array<{ value: string; label: string }>;
  actions: Array<{ label: string; prompt: string }>;
  enabled: string[];
}

const ORB_CSS = `
.orbit-stage{position:fixed;right:0;top:50%;transform:translateY(-50%);z-index:54;display:flex;align-items:center;gap:8px;height:38px;padding:0 12px 0 10px;border-radius:12px 0 0 12px;border:1px solid rgba(255,255,255,.12);border-right:0;color:#cad0dc;font:600 12px/1 "Segoe UI",system-ui,sans-serif;letter-spacing:.02em;cursor:pointer;box-shadow:0 8px 24px rgba(0,0,0,.5);transition:transform .16s ease,border-color .16s}
.orbit-stage:hover{border-color:var(--orb-accent,#ff2a1f)}
.orbit-dot{width:10px;height:10px;border-radius:50%;background:var(--orb-accent,#ff2a1f);box-shadow:0 0 12px var(--orb-accent,#ff2a1f)}
`;

export function Orbit() {
  const setOrbOpen = useAppStore((s) => s.setOrbOpen);
  const settings = useAppStore((s) => s.orbSettings);
  const [theme, setTheme] = useState(readOrbTheme);
  const [notice, setNotice] = useState('');
  const noticeTimer = useRef<number | null>(null);
  const [controls, setControls] = useState<QuickControls | null>(null);

  const accentColor = settings.white ? '#e7ecf3' : ACCENTS[theme.accent].c;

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

  const onKeyDown = (e: ReactKeyboardEvent<HTMLDivElement>) => {
    if (e.key === 'Enter' && !e.shiftKey) {
      e.preventDefault();
      toggleUltronMute();
    }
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
        onClick={() => setOrbOpen(true)}
        onDoubleClick={toggleUltronMute}
      >
        <span className="orbit-dot" aria-hidden="true" />
        Orbit
      </div>
      {notice && (
        <div
          style={{
            position: 'fixed',
            right: 16,
            top: 16,
            zIndex: 70,
            padding: '6px 10px',
            borderRadius: 9,
            background: 'rgba(20,22,30,.94)',
            color: '#fff',
            font: '12px/1.4 "Segoe UI",system-ui,sans-serif',
          }}
          role="status"
        >
          {notice}
        </div>
      )}
    </>
  );
}
