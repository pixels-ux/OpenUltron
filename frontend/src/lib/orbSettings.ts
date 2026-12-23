import { authHeaders } from './api';

/**
 * Shared orb settings and storage helpers.
 *
 * - `ultron.orb`: floating orb visibility, position, size, and demo flag.
 * - `ultron.settings`: main Ultron theme (accent and orb style). The floating
 *   orb and the /ultron core both read and write this one record.
 */

export const ACCENTS = {
  ultron: { label: 'Ultron red', c: '#ff2a1f' },
  neon: { label: 'Neon blue', c: '#2f9bff' },
  arc: { label: 'Arc cyan', c: '#3ee6ff' },
  crimson: { label: 'Crimson', c: '#ff4d5e' },
  gold: { label: 'Gold', c: '#ffc247' },
  emerald: { label: 'Emerald', c: '#3dffa8' },
  violet: { label: 'Violet', c: '#b388ff' },
} as const;
export type Accent = keyof typeof ACCENTS;

export type OrbMode = 'neural' | 'classic';
export const ORB_POSITIONS = ['top-right', 'top-left', 'bottom-right', 'bottom-left', 'center', 'free'] as const;
export type OrbPosition = (typeof ORB_POSITIONS)[number];
export type OrbSize = number | 'small';

export interface OrbPrefs {
  open: boolean;
  position: OrbPosition;
  size: OrbSize;
  demo: boolean;
  white: boolean;
  free: { x: number; y: number } | null;
}

const ORB_PREFS_KEY = 'ultron.orb';
const ULTRON_SETTINGS_KEY = 'ultron.settings';

const DEFAULT_ORB_PREFS: OrbPrefs = {
  open: true,
  position: 'top-right',
  size: 'small',
  demo: false,
  white: false,
  free: null,
};

function readJson(key: string): Record<string, unknown> {
  try {
    const data: unknown = JSON.parse(localStorage.getItem(key) || '{}');
    return data && typeof data === 'object' ? (data as Record<string, unknown>) : {};
  } catch {
    return {};
  }
}

export function loadOrbPrefs(): OrbPrefs {
  const saved = readJson(ORB_PREFS_KEY);
  const position = ORB_POSITIONS.includes(saved.position as OrbPosition)
    ? (saved.position as OrbPosition)
    : DEFAULT_ORB_PREFS.position;
  const size: OrbSize =
    typeof saved.size === 'number' && Number.isFinite(saved.size)
      ? Math.min(0.32, Math.max(0.05, saved.size))
      : 'small';
  let free: { x: number; y: number } | null = null;
  if (saved.free && typeof saved.free === 'object') {
    const p = saved.free as { x?: unknown; y?: unknown };
    if (typeof p.x === 'number' && Number.isFinite(p.x) && typeof p.y === 'number' && Number.isFinite(p.y)) {
      free = { x: p.x, y: p.y };
    }
  }
  return {
    open: saved.open !== false,
    position,
    size,
    demo: Boolean(saved.demo),
    white: Boolean(saved.white),
    free,
  };
}

export function saveOrbPrefs(prefs: OrbPrefs): void {
  try {
    localStorage.setItem(ORB_PREFS_KEY, JSON.stringify(prefs));
  } catch {
    // Private mode: the orb still works, it just does not remember.
  }
}

export function readOrbTheme(): { accent: Accent; orb: OrbMode | null } {
  const saved = readJson(ULTRON_SETTINGS_KEY);
  return {
    accent:
      typeof saved.accent === 'string' && saved.accent in ACCENTS
        ? (saved.accent as Accent)
        : 'ultron',
    orb: saved.orb === 'classic' || saved.orb === 'neural' ? saved.orb : null,
  };
}

export function syncAccentToBackend(accent: Accent): Promise<void> {
  return fetch('/v1/ultron/quick_controls', {
    method: 'POST',
    headers: authHeaders({ 'Content-Type': 'application/json' }),
    body: JSON.stringify({ key: 'accent', value: accent }),
  })
    .then(() => undefined)
    .catch(() => undefined);
}

export function writeOrbTheme(
  patch: { accent?: Accent; orb?: OrbMode },
  syncBackend = true,
): void {
  const saved = readJson(ULTRON_SETTINGS_KEY);
  Object.assign(saved, patch);
  try {
    localStorage.setItem(ULTRON_SETTINGS_KEY, JSON.stringify(saved));
  } catch {
    // Private mode: keep the in-memory event so the open page still updates.
  }
  window.dispatchEvent(new Event('ultron-settings'));
  if (syncBackend && patch.accent) void syncAccentToBackend(patch.accent);
}
