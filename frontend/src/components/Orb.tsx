import { useEffect, useRef } from 'react';
import { useAppStore } from '../lib/store';
import { NeuralOrb } from '../lib/neuralOrb';
import { drawSphere, fire, makeMesh } from '../lib/neuralSphere';
import { OrbParams, demoFrame, resolveOrbState, type OrbState } from '../lib/orbStates';
import type { OrbMode } from '../lib/orbSettings';

/** The bare orb canvas: neural dust orb (WebGL) or the classic synapse web (2D). */
export function OrbVisual({ accentColor, mode, bare = false, white = false, musicPlaying = false }: { accentColor: string; mode: OrbMode; bare?: boolean; white?: boolean; musicPlaying?: boolean }) {
  const canvasRef = useRef<HTMLCanvasElement>(null);
  const orbState = useAppStore((s) => s.orbState);
  const stateRef = useRef(orbState);
  stateRef.current = orbState;
  const musicRef = useRef(musicPlaying);
  musicRef.current = musicPlaying;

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

      const music = musicRef.current && !tour;
      const beat = music
        ? Math.pow(0.5 + 0.5 * Math.sin((t / 1000) * Math.PI * 2 * 1.9), 2)
        : 0;
      const groove = music
        ? 0.5 + 0.5 * Math.sin((t / 1000) * Math.PI * 2 * 0.95 + 0.6)
        : 0;
      const baseLevel = tour ? tour.amp : isIdleBreath ? idleAmp : os.level;
      const level = music
        ? Math.min(1, Math.max(baseLevel, 0.2 + 0.58 * beat + 0.12 * groove))
        : baseLevel;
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
      const rate = music
        ? 0.22 + 0.7 * beat
        : p === 'thinking' ? 0.45 : p === 'idle' ? 0.012 : 0.03 + level * 0.9;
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
      className={`jv-canvas${musicPlaying && !orbState.demo ? ' orb-vibing' : ''}`}
      style={{ position: 'absolute', inset: 0, width: '100%', height: '100%' }}
    />
  );
}
