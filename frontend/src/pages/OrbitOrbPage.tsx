import { useEffect, useState } from 'react';
import { OrbVisual } from '../components/Orb';
import { useAppStore } from '../lib/store';
import type { OrbMode } from '../lib/orbSettings';

type OrbView = {
  accentColor: string;
  mode: OrbMode;
  white: boolean;
  demo: boolean;
  phase: 'idle' | 'listening' | 'thinking' | 'speaking';
  level: number;
  musicPlaying: boolean;
};

declare global {
  interface Window {
    __ORBIT_DESKTOP__?: {
      update: (patch: Partial<OrbView>) => void;
    };
  }
}

function readParams(): OrbView {
  const q = new URLSearchParams(window.location.search);
  const rawMode = q.get('mode');
  const rawPhase = q.get('phase');
  const phase =
    rawPhase === 'listening' || rawPhase === 'thinking' || rawPhase === 'speaking'
      ? rawPhase
      : 'idle';
  const level = Number(q.get('level'));
  return {
    accentColor: q.get('accent') || '#ff2a1f',
    mode: rawMode === 'classic' ? 'classic' : 'neural',
    white: q.get('white') === '1',
    demo: q.get('demo') === '1',
    phase,
    level: Number.isFinite(level) ? Math.min(1, Math.max(0, level)) : 0,
    musicPlaying: q.get('music') === '1',
  };
}

/**
 * Transparent window that shows only the main web OrbVisual graphic.
 * The native desktop orb embeds this page in a WKWebView and sends updates
 * through window.__ORBIT_DESKTOP__.update(...).
 */
export function OrbitOrbPage() {
  const [view, setView] = useState<OrbView>(readParams);

  useEffect(() => {
    document.documentElement.style.background = 'transparent';
    document.body.style.background = 'transparent';
    document.documentElement.style.overflow = 'hidden';
    document.body.style.overflow = 'hidden';
    window.__ORBIT_DESKTOP__ = {
      update: (patch) => setView((prev) => ({ ...prev, ...patch })),
    };
    return () => {
      delete window.__ORBIT_DESKTOP__;
    };
  }, []);

  useEffect(() => {
    useAppStore.getState().setOrbState({
      demo: view.demo,
      phase: view.phase,
      level: view.level,
    });
  }, [view.demo, view.phase, view.level]);

  return (
    <div
      className="orbit-desktop-window"
      style={{
        position: 'fixed',
        inset: 0,
        background: 'transparent',
        overflow: 'hidden',
      }}
    >
      <OrbVisual
        accentColor={view.accentColor}
        mode={view.mode}
        bare
        white={view.white}
        musicPlaying={view.musicPlaying}
      />
    </div>
  );
}
