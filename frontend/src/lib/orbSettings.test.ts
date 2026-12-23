import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';

// Main Ultron stores its accent in `ultron.settings`; the same change must go to
// backend quick controls so the desktop orb and its hover colour follow it.

const fetchMock = vi.fn<typeof fetch>();

class MemoryStorage {
  private store = new Map<string, string>();
  getItem(k: string): string | null {
    return this.store.has(k) ? (this.store.get(k) as string) : null;
  }
  setItem(k: string, v: string): void {
    this.store.set(k, String(v));
  }
  removeItem(k: string): void {
    this.store.delete(k);
  }
  clear(): void {
    this.store.clear();
  }
}

beforeEach(() => {
  vi.resetModules();
  fetchMock.mockReset();
  globalThis.fetch = fetchMock;
  (globalThis as unknown as { localStorage: MemoryStorage }).localStorage =
    new MemoryStorage();
  (globalThis as unknown as { window: { dispatchEvent: () => boolean } }).window = {
    dispatchEvent: vi.fn(() => true),
  };
});

afterEach(() => {
  (globalThis as unknown as { localStorage?: MemoryStorage }).localStorage =
    undefined;
  (globalThis as unknown as { window?: unknown }).window = undefined;
});

describe('shared Ultron accent sync', () => {
  it('saves the main Ultron accent and posts it to quick controls', async () => {
    fetchMock.mockResolvedValue(new Response('{}', { status: 200 }));
    const { ACCENTS, readOrbTheme, writeOrbTheme } = await import('./orbSettings');

    expect(readOrbTheme().accent).toBe('ultron');
    writeOrbTheme({ accent: 'gold' });

    expect(readOrbTheme().accent).toBe('gold');
    expect(JSON.parse(localStorage.getItem('ultron.settings') || '{}').accent).toBe(
      'gold',
    );
    expect(fetchMock).toHaveBeenCalledWith('/v1/ultron/quick_controls', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ key: 'accent', value: 'gold' }),
    });
    expect(ACCENTS[readOrbTheme().accent].c).toBe('#ffc247');
  });

  it('does not post back when copying an accent from the backend', async () => {
    const { readOrbTheme, writeOrbTheme } = await import('./orbSettings');
    writeOrbTheme({ accent: 'violet' }, false);
    expect(readOrbTheme().accent).toBe('violet');
    expect(fetchMock).not.toHaveBeenCalled();
  });

  it('reports a failed accent save so main Ultron can retry', async () => {
    fetchMock.mockResolvedValue(new Response('no', { status: 403 }));
    const { syncAccentToBackend } = await import('./orbSettings');
    await expect(syncAccentToBackend('gold')).resolves.toBe(false);
  });
});
