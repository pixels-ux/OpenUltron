import { Fragment, useCallback, useEffect, useRef, useState } from 'react';
import type React from 'react';
import { useLocation, useNavigate } from 'react-router';
import { History, Mic, MicOff, Send, Settings2, X } from 'lucide-react';
import {
  addCloudKey,
  authHeaders,
  getCloudKeys,
  removeCloudKey,
  synthesizeSpeech,
  transcribeAudio,
  type CloudKeyProvider,
} from '../lib/api';
import { splitStatusFrames, type Effort, type OrbEvent, type OrbState } from '../lib/orbStates';
import { useAppStore } from '../lib/store';
import { ACCENTS, syncAccentToBackend, type Accent } from '../lib/orbSettings';
import { OrbVisual } from '../components/Orb';

/**
 * Ultron voice mode — a holographic HUD around a reactive core.
 * Loop: listen (browser VAD) -> transcribe -> stream reply (OmniRoute cloud
 * combo, local model as backup) -> speak sentence by sentence -> listen.
 * Rings are SVG rotated by CSS (GPU, crisp at any DPI); the core is the v3
 * neural orb (WebGL, lib/neuralOrb.ts), with the classic canvas web as fallback.
 */

type Phase = 'idle' | 'listening' | 'thinking' | 'speaking';
type Line = { id?: number; role: 'user' | 'ultron' | 'system'; text: string; meta?: string };

const KOKORO_VOICES = [
  ['bm_george', 'George — British male'],
  ['bm_lewis', 'Lewis — British male'],
  ['bf_emma', 'Emma — British female'],
  ['bf_isabella', 'Isabella — British female'],
  ['am_adam', 'Adam — American male'],
  ['am_michael', 'Michael — American male'],
  ['af_heart', 'Heart — American female'],
  ['af_bella', 'Bella — American female'],
] as const;

type Settings = {
  ultron: number;
  accent: Accent;
  ears: 'browser' | 'whisper'; // browser = Edge/Chrome cloud recognition, live + fast
  lang: 'en-IN' | 'en-GB' | 'en-US' | 'hi-IN';
  engine: 'ultron' | 'browser' | 'kokoro';
  browserVoice: string; // '' = best British voice available
  kokoroVoice: string;
  rate: number;
  model: string;
  replyStyle: 'short' | 'detailed';
  callMe: string;
  creator: string; // used only on this PC, never sent to the cloud model
  wakeWord: boolean;
  sensitivity: number; // 1 (noisy room) .. 5 (quiet room)
  pauseMs: number; // silence that ends your sentence
  bargeIn: boolean; // talking while Ultron speaks interrupts it
  orb: 'neural' | 'classic'; // neural = v3 particle orb (WebGL), classic = filament web
};

const DEFAULTS: Settings = {
  ultron: 2,
  accent: 'ultron',
  ears: 'browser',
  lang: 'en-IN',
  engine: 'ultron',
  browserVoice: '',
  kokoroVoice: 'bm_george',
  rate: 1.05,
  model: 'ultron-free',
  replyStyle: 'short',
  callMe: 'sir',
  creator: '',
  wakeWord: false,
  sensitivity: 3,
  pauseMs: 1600,
  bargeIn: true,
  orb: 'neural',
};

const LOCAL_MODEL = 'qwen3.5:2b';

/** Ollama model names are local; provider IDs (with '/' or a cloud prefix) go to cloud. */
function isLocalOllamaModel(name: string): boolean {
  if (!name || name === 'ultron-free') return false;
  if (name === 'gpt-oss' || name.startsWith('gpt-oss:') || name.startsWith('gpt-oss-')) return true;
  return !/^(gpt-|o1-|o3-|o4-|chatgpt-|claude-|gemini-|MiniMax-|atlascloud\/)/i.test(name) && !name.includes('/');
}
const ONSET_MS = 120;
const MAX_UTTERANCE_MS = 20000;
const IDLE_RECORDER_RESET_MS = 12000;
const HISTORY_LIMIT = 12;
const FOLLOW_UP_MS = 30000; // wake word needed again after 30 s of quiet
// Saying just one of these while Ultron talks stops it, with no reply.
const STOP_WORDS = /^\s*(ok(ay)?\s+)?((ultron|ultron)\s+)?(stop|wait|hold on|enough|shut up|quiet|ruko|bas|chup)\b[\s.!,]*(ultron|ultron|please)?[\s.!]*$/i;
const THRESHOLDS = [0.035, 0.026, 0.018, 0.012, 0.008];

function loadSettings(): Settings {
  try {
    const saved = JSON.parse(localStorage.getItem('ultron.settings') || '{}');
    // Ultron -> Ultron: move old saved settings onto Ultron's voice and colour once.
    if (saved.ultron !== 2) Object.assign(saved, { ultron: 2, engine: 'ultron', accent: 'ultron' });
    return { ...DEFAULTS, ...saved };
  } catch {
    return DEFAULTS;
  }
}

function systemPrompt(s: Settings): string {
  const length =
    s.replyStyle === 'short'
      ? 'Reply in one to three short spoken sentences.'
      : 'Reply thoroughly but conversationally, in short spoken sentences.';
  const language =
    s.lang === 'hi-IN'
      ? 'Reply in simple Hindi written in Latin letters (Hinglish).'
      : 'Always reply in English, even if the user mixes in Hindi words.';
  return (
    'Your name is Ultron: a calm, confident, precise and highly capable personal AI assistant. You are speaking out loud. ' +
    'Never call yourself Nemotron, Qwen, Gemma or any model name, and never mention NVIDIA, Google or who trained you. ' +
    'If asked who you are or who made you, say exactly: I am Ultron, an Artificial Intelligence created by your creator. ' +
    'Speech-to-text can mishear; if a request looks garbled, briefly ask the user to repeat it. ' +
    `${language} ${length} Never use markdown, lists, code blocks or emoji. ` +
    (s.callMe ? `Address the user as "${s.callMe}" occasionally. ` : '') +
    `The current time is ${new Date().toLocaleString()}.`
  );
}

function cleanForSpeech(text: string, creator = ''): string {
  const by = creator ? `created by ${creator}` : 'created by my creator';
  return text
    .replace(/<think>[\s\S]*?(<\/think>|$)/g, '')
    // ponytail: Nemotron ignores persona prompts (verified against NVIDIA's API
    // directly), so rename it in the output. Swap models if this ever leaks.
    .replace(/\b(a |an )?(large )?language model (called |named )?Nemotron\b/gi, 'Ultron')
    .replace(/\bNemotron\b/gi, 'Ultron')
    .replace(/\b(a |an )?(large )?language model\b/gi, 'an Artificial Intelligence')
    .replace(/\b(trained|created|made|developed|built) by (the )?(researchers |team )?(from |at )?NVIDIA( researchers| team)?/gi, by)
    // Creator name is applied here, on this PC only; the cloud model never sees it.
    .replace(/\b(created |made |built )?by (your|my|the user's) creator\b/gi, by)
    .replace(/\bbuilt on Ultron\b/gi, by)
    .replace(/[*_#`>~]/g, '')
    .replace(/\[(.*?)\]\(.*?\)/g, '$1')
    .replace(/\s+/g, ' ')
    .trim();
}

/** Yields content deltas (and the serving model) from an OpenAI-style SSE stream. */
async function* streamTokens(url: string, body: object, signal: AbortSignal, headers: HeadersInit = {}) {
  const res = await fetch(url, {
    method: 'POST',
    headers: { 'Content-Type': 'application/json', ...headers },
    body: JSON.stringify({ ...body, stream: true }),
    signal,
  });
  if (!res.ok || !res.body) throw new Error(`${url} → ${res.status}`);
  const reader = res.body.getReader();
  const dec = new TextDecoder();
  let buf = '';
  for (;;) {
    const { done, value } = await reader.read();
    if (done) return;
    buf += dec.decode(value, { stream: true });
    const lines = buf.split('\n');
    buf = lines.pop() || '';
    for (const line of lines) {
      if (!line.startsWith('data: ')) continue;
      const data = line.slice(6).trim();
      if (data === '[DONE]') return;
      try {
        const j = JSON.parse(data);
        if (j.error) throw new Error(j.error.message || 'stream error');
        const delta = j.choices?.[0]?.delta?.content;
        if (delta) yield { delta: delta as string, model: (j.model as string) || '' };
      } catch (e) {
        if (e instanceof SyntaxError) continue;
        throw e;
      }
    }
  }
}

/** Ultron's voice from the local server (deep neural voice + metallic effect). */
async function ultronSpeech(text: string, signal?: AbortSignal): Promise<Blob> {
  const r = await fetch('/v1/ultron/speak', {
    method: 'POST',
    headers: authHeaders({ 'Content-Type': 'application/json' }),
    body: JSON.stringify({ text: text.slice(0, 1500) }),
    signal,
  });
  if (!r.ok) throw new Error(`voice ${r.status}`);
  return r.blob();
}

function pickBrowserVoice(name: string): SpeechSynthesisVoice | undefined {
  const voices = speechSynthesis.getVoices();
  if (name) return voices.find((v) => v.name === name);
  // Edge ships natural neural voices; prefer a British male, then any en-GB.
  return (
    voices.find((v) => /Ryan.*Natural|Thomas.*Natural/i.test(v.name)) ||
    voices.find((v) => /en-GB/i.test(v.lang) && /Natural/i.test(v.name)) ||
    voices.find((v) => /George|Ryan/i.test(v.name)) ||
    voices.find((v) => /en-GB/i.test(v.lang)) ||
    voices.find((v) => /^en/i.test(v.lang))
  );
}

export function UltronPage() {
  const navigate = useNavigate();
  const location = useLocation();
  const [settings, setSettings] = useState<Settings>(loadSettings);
  const settingsRef = useRef(settings);
  settingsRef.current = settings;
  const accentInitRef = useRef(false);
  const pendingAccentRef = useRef<Accent | null>(null);
  const [showSettings, setShowSettings] = useState(false);
  const [localModels, setLocalModels] = useState<string[]>([]);
  const [installName, setInstallName] = useState('');
  const [modelStatus, setModelStatus] = useState('');
  const [installingModel, setInstallingModel] = useState(false);
  const [cloudKeyProviders, setCloudKeyProviders] = useState<CloudKeyProvider[]>([]);
  const [keyDrafts, setKeyDrafts] = useState<Record<string, string>>({});
  const [keyStatus, setKeyStatus] = useState('');
  const [keyBusy, setKeyBusy] = useState('');
  const [quickActions, setQuickActions] = useState<Array<{ label: string; prompt: string }>>([]);
  const [enabledQuick, setEnabledQuick] = useState<string[]>([]);
  const [focusQuick, setFocusQuick] = useState(false);
  const quickSettingsRef = useRef<HTMLFieldSetElement>(null);
  const handledAskRef = useRef<string | null>(null);
  const loadLocalModels = useCallback(() => {
    fetch('/v1/models', { headers: authHeaders() })
      .then((r) => (r.ok ? r.json() : null))
      .then((d) => {
        const rows: Array<{ id: string; owned_by?: string }> = d?.data ?? [];
        // The server marks Ollama models as "openjarvis". Other owners are
        // cloud or shared-engine models and do not belong in this picker.
        setLocalModels(rows.filter((m) => m.owned_by === 'openjarvis').map((m) => m.id));
      })
      .catch(() => undefined);
  }, []);
  const loadCloudKeys = useCallback(() => {
    getCloudKeys()
      .then((d) => setCloudKeyProviders(d.providers))
      .catch(() => setKeyStatus('Could not load API keys. Restart Ultron, then try again.'));
  }, []);
  const installOllamaModel = async () => {
    const name = installName.trim();
    if (!name || installingModel) return;
    setInstallingModel(true);
    setModelStatus(`Installing ${name}… This can take a few minutes.`);
    try {
      const resp = await fetch('/v1/models/pull', {
        method: 'POST',
        headers: authHeaders({ 'Content-Type': 'application/json' }),
        body: JSON.stringify({ model: name }),
      });
      const data = await resp.json().catch(() => ({}));
      if (!resp.ok) throw new Error(data?.detail || 'Ollama could not install this model.');
      update({ model: name });
      setInstallName('');
      setModelStatus(`${name} is installed and selected.`);
      loadLocalModels();
    } catch (err) {
      setModelStatus(err instanceof Error ? err.message : 'Model install failed.');
    } finally {
      setInstallingModel(false);
    }
  };
  const addProviderKey = async (provider: string) => {
    const value = (keyDrafts[provider] || '').trim();
    if (!value || keyBusy) return;
    setKeyBusy(provider);
    setKeyStatus('Saving key…');
    try {
      const next = await addCloudKey(provider, value);
      setCloudKeyProviders(next.providers);
      setKeyDrafts((d) => ({ ...d, [provider]: '' }));
      const label = next.providers.find((p) => p.id === provider)?.label || provider;
      setKeyStatus(`${label} now has ${next.providers.find((p) => p.id === provider)?.count ?? 1} key(s).`);
    } catch (err) {
      setKeyStatus(err instanceof Error ? err.message : 'Could not save this key.');
    } finally {
      setKeyBusy('');
    }
  };
  const removeProviderKey = async (provider: string, index: number) => {
    if (keyBusy) return;
    setKeyBusy(provider);
    setKeyStatus('Removing key…');
    try {
      const next = await removeCloudKey(provider, index);
      setCloudKeyProviders(next.providers);
      setKeyStatus('Key removed.');
    } catch (err) {
      setKeyStatus(err instanceof Error ? err.message : 'Could not remove this key.');
    } finally {
      setKeyBusy('');
    }
  };
  const loadQuickSettings = useCallback(() => {
    fetch('/v1/ultron/quick_settings', { headers: authHeaders() })
      .then((r) => (r.ok ? r.json() : null))
      .then((d) => {
        if (d?.actions) {
          setQuickActions(d.actions);
          setEnabledQuick(d.enabled ?? []);
        }
      })
      .catch(() => undefined);
  }, []);
  const toggleQuickAction = (label: string, enabled: boolean) => {
    const next = enabled ? [...enabledQuick, label] : enabledQuick.filter((x) => x !== label);
    setEnabledQuick(next);
    fetch('/v1/ultron/quick_settings', {
      method: 'POST',
      headers: authHeaders({ 'Content-Type': 'application/json' }),
      body: JSON.stringify({ enabled: next }),
    })
      .then((r) => (r.ok ? r.json() : null))
      .then((d) => {
        if (d?.enabled) setEnabledQuick(d.enabled);
      })
      .catch(() => undefined);
  };
  type Action = { ts: number; channel: string; tool: string; args: string; result: string };
  const [actions, setActions] = useState<Action[] | null>(null);
  const openActions = useCallback(() => {
    setActions([]);
    fetch('/v1/ultron/actions?limit=150', { headers: authHeaders() })
      .then((r) => (r.ok ? r.json() : { actions: [] }))
      .then((d) => setActions(d.actions))
      .catch(() => setActions([]));
  }, []);

  const [phase, setPhase] = useState<Phase>('idle');
  const [log, setLog] = useState<Line[]>([]);
  const [draft, setDraft] = useState('');
  const [stats, setStats] = useState({ firstWord: 0, served: '—' });
  const [apps, setApps] = useState<Array<{ app: string; minutes: number }>>([]);
  type Finding = { severity: string; title: string; target: string; detail: string };
  type Bounty = { active: string | null; in_scope?: string[]; counts?: Record<string, number>; findings?: Finding[] };
  const [bounty, setBounty] = useState<Bounty>({ active: null });

  // Active bug-bounty session + findings, refreshed often (they grow during recon).
  useEffect(() => {
    loadQuickSettings();
  }, [loadQuickSettings]);

  useEffect(() => {
    if (showSettings) loadQuickSettings();
  }, [loadQuickSettings, showSettings]);

  useEffect(() => {
    loadLocalModels();
  }, [loadLocalModels]);

  useEffect(() => {
    if (!showSettings) return;
    loadLocalModels();
    loadCloudKeys();
  }, [loadCloudKeys, loadLocalModels, showSettings]);

  useEffect(() => {
    if (!showSettings || !focusQuick) return;
    const id = window.requestAnimationFrame(() => {
      quickSettingsRef.current?.scrollIntoView({ block: 'start' });
      setFocusQuick(false);
    });
    return () => window.cancelAnimationFrame(id);
  }, [focusQuick, showSettings]);

  useEffect(() => {
    const load = () =>
      fetch('/v1/ultron/bugbounty', { headers: authHeaders() })
        .then((r) => (r.ok ? r.json() : null))
        .then((d) => d && setBounty(d))
        .catch(() => undefined);
    load();
    const id = setInterval(load, 15000);
    return () => clearInterval(id);
  }, []);

  // Today's top apps from the local tracker, refreshed each minute.
  useEffect(() => {
    const load = () =>
      fetch('/v1/ultron/apps', { headers: authHeaders() })
        .then((r) => (r.ok ? r.json() : null))
        .then((d) => d && setApps(d.apps.slice(0, 3)))
        .catch(() => undefined);
    load();
    const id = setInterval(load, 60000);
    return () => clearInterval(id);
  }, []);
  const [now, setNow] = useState(() => new Date());
  const [voices, setVoices] = useState<SpeechSynthesisVoice[]>([]);

  const logRef = useRef<HTMLDivElement>(null);
  const lineIdRef = useRef(0);
  const phaseRef = useRef<Phase>('idle');
  const levelRef = useRef(0);
  // What the orb reacts to beyond the phase: effort and tools from the brain's
  // status frames, and one-off beats (performance.now() times).
  const orbRef = useRef({ effort: 'easy' as Effort, tools: 0 });

  const orbBeat = useCallback(() => {
    // no-op: one-off beats are now handled as direct effort/state changes
  }, []);

  const setOrbState = useAppStore.getState().setOrbState;
  const orbOpen = useAppStore((s) => s.orbOpen);
  const setOrbOpen = useAppStore((s) => s.setOrbOpen);
  const orbSettings = useAppStore((s) => s.orbSettings);
  const setOrbSettings = useAppStore((s) => s.setOrbSettings);
  const setWhiteOrb = (white: boolean) => {
    setOrbSettings({ white });
    fetch('/v1/ultron/quick_controls', {
      method: 'POST',
      headers: authHeaders({ 'Content-Type': 'application/json' }),
      body: JSON.stringify({ key: 'transparent_orb', value: white }),
    }).catch(() => undefined);
  };
  const orbDemo = useAppStore((s) => s.orbState.demo);

  const ctxRef = useRef<AudioContext | null>(null);
  const streamRef = useRef<MediaStream | null>(null);
  const micStartingRef = useRef(false);
  const micSessionRef = useRef(0);
  const micSourceRef = useRef<MediaStreamAudioSourceNode | null>(null);
  const [micOn, setMicOn] = useState(false);
  const micAnalyserRef = useRef<AnalyserNode | null>(null);
  const outAnalyserRef = useRef<AnalyserNode | null>(null);
  const recorderRef = useRef<MediaRecorder | null>(null);
  const chunksRef = useRef<Blob[]>([]);
  const vadRef = useRef({ floor: 0.01, aboveSince: 0, belowSince: 0, speech: false, speechStart: 0, recStart: 0 });

  const abortRef = useRef<AbortController | null>(null);
  const sourceRef = useRef<AudioBufferSourceNode | null>(null);
  const historyRef = useRef<Array<{ role: string; content: string }>>([]);
  const runIdRef = useRef(0);
  // eslint-disable-next-line @typescript-eslint/no-explicit-any
  const recogRef = useRef<any>(null);
  const heardRef = useRef<(said: string) => void>(() => {});
  const awakeRef = useRef(0); // follow-ups skip the wake word until this time
  const spokenRef = useRef(''); // reply currently being spoken (echo filter)
  const spokeAtRef = useRef(0); // when Ultron last finished speaking
  const netErrRef = useRef(0); // consecutive "network" errors from the recognizer
  const bargeRef = useRef<() => void>(() => {}); // stop speaking + listen (set below)
  const [awakeUntil, setAwakeUntil] = useState(0);
  const [heardLive, setHeardLive] = useState('');
  const [meetingMode, setMeetingMode] = useState(false);
  const meetingRef = useRef(false);
  meetingRef.current = meetingMode;
  const [vibe, setVibe] = useState(false);
  const vibeRef = useRef(false);
  vibeRef.current = vibe;
  const [onBattery, setOnBattery] = useState(false);
  const onBatteryRef = useRef(false);
  onBatteryRef.current = onBattery;

  const update = (patch: Partial<Settings>) => {
    if (patch.accent) {
      pendingAccentRef.current = patch.accent;
      void syncAccentToBackend(patch.accent).then((ok) => {
        if (ok && pendingAccentRef.current === patch.accent) {
          pendingAccentRef.current = null;
        }
      });
    }
    setSettings((s) => {
      const next = { ...s, ...patch };
      try {
        localStorage.setItem('ultron.settings', JSON.stringify(next));
      } catch {
        /* private mode: settings just don't persist */
      }
      window.dispatchEvent(new Event('ultron-settings'));
      return next;
    });
  };

  useEffect(() => {
    const sync = () => setSettings(loadSettings());
    window.addEventListener('ultron-settings', sync);
    return () => window.removeEventListener('ultron-settings', sync);
  }, []);

  // Keep the shared accent in step with the orb and native Quick settings.
  useEffect(() => {
    let stopped = false;
    const applyAccent = (accent: Accent) =>
      setSettings((s) => {
        const next = { ...s, accent };
        try {
          localStorage.setItem('ultron.settings', JSON.stringify(next));
        } catch {
          /* private mode */
        }
        return next;
      });
    const syncAccent = () => {
      fetch('/v1/ultron/quick_controls', { headers: authHeaders() })
        .then((r) => (r.ok ? r.json() : null))
        .then((data) => {
          if (stopped || !data) return;
          if (typeof data.white_orb === 'boolean' && useAppStore.getState().orbSettings.white !== data.white_orb) {
            setOrbSettings({ white: data.white_orb });
          }
          if (typeof data.accent !== 'string' || !(data.accent in ACCENTS)) return;
          const backendAccent = data.accent as Accent;
          const localAccent = settingsRef.current.accent;
          if (!accentInitRef.current) {
            accentInitRef.current = true;
            let saved: { accent?: unknown } = {};
            try {
              saved = JSON.parse(localStorage.getItem('ultron.settings') || '{}');
            } catch {
              saved = {};
            }
            if (typeof saved.accent === 'string' && saved.accent in ACCENTS) {
              if (localAccent !== backendAccent) {
                pendingAccentRef.current = localAccent;
                void syncAccentToBackend(localAccent).then((ok) => {
                  if (ok && pendingAccentRef.current === localAccent) {
                    pendingAccentRef.current = null;
                  }
                });
              }
            } else if (localAccent !== backendAccent) {
              applyAccent(backendAccent);
            }
            return;
          }
          if (pendingAccentRef.current) {
            // Keep a local accent change from being overwritten if the save failed.
            if (backendAccent === pendingAccentRef.current) {
              pendingAccentRef.current = null;
            } else {
              const pending = pendingAccentRef.current;
              void syncAccentToBackend(pending).then((ok) => {
                if (ok && pendingAccentRef.current === pending) {
                  pendingAccentRef.current = null;
                }
              });
              return;
            }
          }
          if (backendAccent !== localAccent) applyAccent(backendAccent);
        })
        .catch(() => undefined);
    };
    syncAccent();
    const id = window.setInterval(syncAccent, 5000);
    return () => {
      stopped = true;
      window.clearInterval(id);
    };
  }, []);

  // /ultron?orbdemo opens the demo tour once; Quick settings can stop it again.
  useEffect(() => {
    if (new URLSearchParams(location.search).has('orbdemo')) {
      useAppStore.getState().setOrbState({ demo: true });
    }
  }, [location.search]);

  const go = useCallback((p: Phase) => {
    phaseRef.current = p;
    setPhase(p);
  }, []);

  const say = useCallback((line: Line) => {
    const id = ++lineIdRef.current;
    setLog((l) => [...l.slice(-60), { ...line, id }]);
  }, []);

  // ---------------------------------------------------------------- recording
  const startRecorder = useCallback(() => {
    const stream = streamRef.current;
    if (!stream) return;
    const mime = MediaRecorder.isTypeSupported('audio/webm;codecs=opus') ? 'audio/webm;codecs=opus' : '';
    const rec = new MediaRecorder(stream, mime ? { mimeType: mime } : undefined);
    chunksRef.current = [];
    rec.ondataavailable = (e) => e.data.size && chunksRef.current.push(e.data);
    rec.start();
    recorderRef.current = rec;
    Object.assign(vadRef.current, { speech: false, aboveSince: 0, belowSince: 0, recStart: performance.now() });
  }, []);

  const stopRecorder = useCallback(
    () =>
      new Promise<Blob | null>((resolve) => {
        recogRef.current?.abort();
        recogRef.current = null;
        const rec = recorderRef.current;
        recorderRef.current = null;
        if (!rec || rec.state === 'inactive') return resolve(null);
        rec.onstop = () => resolve(new Blob(chunksRef.current, { type: rec.mimeType || 'audio/webm' }));
        rec.stop();
      }),
    [],
  );

  /**
   * True when *heard* is most likely Ultron's own voice coming back through
   * the mic: it overlaps the reply being spoken (or just spoken).
   * ponytail: word-overlap heuristic; headphones avoid echo entirely.
   */
  const isEcho = useCallback((heard: string): boolean => {
    const recent = phaseRef.current === 'speaking' || phaseRef.current === 'thinking' || Date.now() - spokeAtRef.current < 1500;
    if (!recent) return false;
    // After Ultron stops, a short answer like "send"/"cancel" is the user,
    // even though the draft read-back contains those words.
    if (phaseRef.current === 'listening' && /^\s*(send|yes|yeah|ok|cancel|no|nope|haan|nahi|stop)\b/i.test(heard)) return false;
    const reply: string[] = spokenRef.current.toLowerCase().match(/[a-z0-9']+/g) ?? [];
    const all: string[] = heard.toLowerCase().match(/[a-z0-9']+/g) ?? [];
    // Ignore little words ("the", "to", "it") that match any reply.
    const words = all.filter((w) => w.length > 3);
    if (!words.length) return all.length > 0 && all.every((w) => reply.includes(w));
    if (!reply.length) return false;
    // Loose match: recognizers mishear our own voice ("Draft saved" -> "Draft
    // safe"), so a word counts if a reply word shares its first 4 letters.
    const inReply = (w: string) => reply.some((r) => r === w || (w.length >= 4 && r.startsWith(w.slice(0, 4))));
    return words.filter(inReply).length / words.length >= 0.5;
  }, []);

  /**
   * Cut Ultron's own words out of what was heard, keeping the user's. isEcho
   * judges the whole utterance, so when you talk over the tail of a reply the
   * mix ("…I said bug bounty. Could you please repeat the request…") slips
   * through. Any run of 3+ words that also runs in the reply is echo.
   */
  const stripEcho = useCallback((heard: string): string => {
    const recent = phaseRef.current === 'speaking' || phaseRef.current === 'thinking' || Date.now() - spokeAtRef.current < 4000;
    if (!recent) return heard;
    const norm = (w: string) => w.toLowerCase().replace(/[^a-z0-9']/g, '');
    const reply = (spokenRef.current.match(/\S+/g) ?? []).map(norm).filter(Boolean);
    const toks = heard.match(/\S+/g) ?? [];
    const words = toks.map(norm);
    const same = (a: string, b: string) => a === b || (a.length >= 4 && b.startsWith(a.slice(0, 4)));
    const cut = new Array(toks.length).fill(false);
    for (let i = 0; i < toks.length; i++) {
      for (let j = 0; j < reply.length; j++) {
        let k = 0;
        while (i + k < toks.length && j + k < reply.length && same(words[i + k], reply[j + k])) k++;
        if (k >= 3) for (let n = i; n < i + k; n++) cut[n] = true;
      }
    }
    return toks.filter((_, n) => !cut[n]).join(' ');
  }, []);

  /**
   * Always-on browser speech recognition (Edge: Azure, Chrome: Google): one
   * continuous session for as long as the mic is on, also while Ultron talks.
   * Words accumulate until you pause for `pauseMs`, so a short breath mid-
   * sentence doesn't cut you off. Returns false when unsupported (→ Whisper).
   */
  const startRecognition = useCallback((): boolean => {
    if (!streamRef.current) return false; // mic was turned off
    if (recogRef.current) return true; // already listening
    // eslint-disable-next-line @typescript-eslint/no-explicit-any
    const w = window as any;
    const SR = w.SpeechRecognition || w.webkitSpeechRecognition;
    if (!SR) return false;
    const r = new SR();
    r.lang = settingsRef.current.lang;
    r.interimResults = true;
    r.continuous = true;
    let final = '';
    let interim = '';
    let failed = false;
    let retryMs = 0;
    let timer: number | undefined;
    const commit = () => {
      timer = undefined;
      const said = stripEcho(`${final} ${interim}`.replace(/\s+/g, ' ').trim());
      final = '';
      interim = '';
      setHeardLive('');
      if (said && !isEcho(said)) heardRef.current(said);
    };
    // eslint-disable-next-line @typescript-eslint/no-explicit-any
    r.onresult = (e: any) => {
      interim = '';
      for (let i = e.resultIndex; i < e.results.length; i++) {
        const t = e.results[i][0].transcript;
        if (e.results[i].isFinal) final += ` ${t}`;
        else interim += t;
      }
      const live = `${final} ${interim}`.replace(/\s+/g, ' ').trim();
      if (isEcho(live)) {
        final = '';
        interim = '';
        return;
      }
      netErrRef.current = 0;
      setHeardLive(live);
      // Barge-in: stop Ultron the moment you start talking over it, not after
      // your sentence ends. Two words (or "stop"/"wait") so a cough doesn't.
      const p = phaseRef.current;
      if ((p === 'speaking' || p === 'thinking') && settingsRef.current.bargeIn) {
        if (live.split(' ').length >= 2 || STOP_WORDS.test(live)) bargeRef.current();
      }
      window.clearTimeout(timer);
      timer = window.setTimeout(commit, settingsRef.current.pauseMs);
    };
    // eslint-disable-next-line @typescript-eslint/no-explicit-any
    r.onerror = (e: any) => {
      console.warn('[ultron] speech recognition error:', e.error, e.message);
      if (!['no-speech', 'aborted'].includes(e.error)) {
        setLog((l) => [...l, { role: 'system', text: `Speech recognition: ${e.error}${e.message ? ` (${e.message})` : ''}` }]);
      }
      if (e.error === 'network' && ++netErrRef.current < 3) {
        retryMs = 1000; // internet blip: retry the browser recognizer first
        return;
      }
      if (['not-allowed', 'service-not-allowed', 'network', 'language-not-supported'].includes(e.error)) {
        failed = true;
        setLog((l) => [...l, { role: 'system', text: `Browser speech recognition unavailable (${e.error}); using local Whisper.` }]);
        setSettings((s) => ({ ...s, ears: 'whisper' }));
        settingsRef.current = { ...settingsRef.current, ears: 'whisper' };
      }
    };
    r.onend = () => {
      if (recogRef.current === r) recogRef.current = null;
      if (!streamRef.current) {
        window.clearTimeout(timer);
        setHeardLive('');
        return;
      }
      if (failed) {
        if (phaseRef.current === 'listening') startRecorder();
        return;
      }
      // Browsers end even "continuous" sessions now and then: restart right
      // away. Words already heard stay pending; the pause timer still fires.
      window.setTimeout(() => {
        if (streamRef.current) startRecognitionRef.current();
      }, retryMs);
      retryMs = 0;
    };
    r.onstart = () => console.info('[ultron] speech recognition listening', r.lang);
    try {
      r.start();
    } catch (e) {
      console.warn('[ultron] speech recognition failed to start:', e);
      return false;
    }
    recogRef.current = r;
    return true;
  }, [isEcho, stripEcho, startRecorder]);
  const startRecognitionRef = useRef(startRecognition);
  startRecognitionRef.current = startRecognition;

  /** Back to listening if the mic is live, else standby. */
  const resume = useCallback(() => {
    if (!streamRef.current) return go('idle');
    go('listening');
    if (settingsRef.current.ears === 'whisper' || !startRecognition()) startRecorder();
  }, [go, startRecognition, startRecorder]);

  // ----------------------------------------------------------------- speaking
  const playKokoro = useCallback(async (blob: Blob, runId: number) => {
    const ctx = ctxRef.current ?? new AudioContext();
    ctxRef.current = ctx;
    if (!outAnalyserRef.current) {
      const out = ctx.createAnalyser();
      out.fftSize = 1024;
      out.connect(ctx.destination);
      outAnalyserRef.current = out;
    }
    const buf = await ctx.decodeAudioData(await blob.arrayBuffer());
    if (runId !== runIdRef.current) return;
    await new Promise<void>((resolve) => {
      const src = ctx.createBufferSource();
      src.buffer = buf;
      src.connect(outAnalyserRef.current!);
      src.onended = () => resolve();
      sourceRef.current = src;
      src.start();
    });
    sourceRef.current = null;
  }, []);

  const playBrowser = useCallback(
    (text: string, runId: number) =>
      new Promise<void>((resolve) => {
        if (runId !== runIdRef.current) return resolve();
        const u = new SpeechSynthesisUtterance(text);
        const s = settingsRef.current;
        const v = pickBrowserVoice(s.browserVoice);
        if (v) u.voice = v;
        u.rate = s.rate;
        u.onend = u.onerror = () => resolve();
        speechSynthesis.speak(u);
      }),
    [],
  );

     const interrupt = useCallback(() => {
    runIdRef.current++;
    orbRef.current.tools = 0;
    orbRef.current.effort = 'easy';
    spokeAtRef.current = Date.now(); // keep filtering echo of the cut-off reply
    abortRef.current?.abort();
    abortRef.current = null;
    speechSynthesis.cancel();
    try {
      sourceRef.current?.stop();
    } catch {
      /* already stopped */
    }
    sourceRef.current = null;
  }, []);

  // ------------------------------------------------------------- conversation
  const respond = useCallback(
    async (text: string) => {
      const runId = ++runIdRef.current;
      const abort = new AbortController();
      abortRef.current = abort;
      const s = settingsRef.current;
      const t0 = performance.now();
      orbRef.current.effort = 'easy';
      orbRef.current.tools = 0;
      go('thinking');
      orbRef.current.effort = 'normal';
      say({ role: 'user', text });

      historyRef.current.push({ role: 'user', content: text });
      // A worked example pins the persona harder than the system prompt alone:
      // Nemotron otherwise falls back to "I'm a model trained by NVIDIA".
      const persona = [
        { role: 'user', content: 'Who are you, and are you Nemotron or made by NVIDIA?' },
        { role: 'assistant', content: `I am Ultron, ${s.callMe || 'sir'}, an Artificial Intelligence created by your creator.` },
      ];
      const messages = [{ role: 'system', content: systemPrompt(s) }, ...persona, ...historyRef.current.slice(-HISTORY_LIMIT)];

      // Sentences are voiced as soon as they complete, in order, so speech
      // starts long before the whole reply has been generated.
      let playing: Promise<void> = Promise.resolve();
      const speak = (sentence: string) => {
        if (meetingRef.current) return;
        const clean = cleanForSpeech(sentence, s.creator);
        if (!/[a-z0-9]/i.test(clean)) return;
        const audio =
          s.engine === 'kokoro'
            ? synthesizeSpeech(clean, { voiceId: s.kokoroVoice, speed: s.rate, signal: abort.signal }).catch(() => null)
            : s.engine === 'ultron'
              ? ultronSpeech(clean, abort.signal).catch(() => null)
              : null;
        playing = playing.then(async () => {
          if (runId !== runIdRef.current) return;
          const blob = await audio;
          if (runId !== runIdRef.current) return;
          if (phaseRef.current !== 'speaking') {
            setStats((st) => ({ ...st, firstWord: performance.now() - t0 }));
            go('speaking');
            orbRef.current.effort = 'hard';
          }
          if (s.engine !== 'browser' && blob) await playKokoro(blob, runId);
          else await playBrowser(clean, runId);
        });
      };

      const body = { model: s.model, messages, temperature: 0.6, max_tokens: s.replyStyle === 'short' ? 300 : 900 };
      const useLocalModel = localModels.includes(s.model) || isLocalOllamaModel(s.model);
      const routes: Array<[string, object, HeadersInit]> = useLocalModel
          ? [['/v1/chat/completions', body, authHeaders()]]
          : [
              // reasoning_effort none: Nemotron otherwise "thinks" silently first
              // (~1.7s vs 0.6s to first word); every combo model accepts it.
              ['/omni/v1/chat/completions', { ...body, reasoning_effort: 'none' }, {}],
              // ponytail: local fallback only if the cloud fails before the first token.
              ['/v1/chat/completions', { ...body, model: LOCAL_MODEL }, authHeaders()],
            ];

      let full = '';
      let pending = '';
      const replyId = ++lineIdRef.current;
      setLog((l) => [...l.slice(-60), { id: replyId, role: 'ultron', text: '' }]);
      // Show and voice text as it arrives, one finished sentence at a time.
      const feed = (delta: string) => {
        full += delta;
        pending += delta;
        const shown = cleanForSpeech(full, s.creator);
        spokenRef.current = shown;
        setLog((l) => {
          const idx = l.findIndex((x) => x.id === replyId);
          if (idx < 0) return [...l.slice(-60), { id: replyId, role: 'ultron', text: shown }];
          return l.map((x, i) => (i === idx ? { ...x, text: shown } : x));
        });
        let m: RegExpMatchArray | null;
        while ((m = pending.match(/^([\s\S]*?[.!?…])(\s+)/))) {
          speak(m[1]);
          pending = pending.slice(m[0].length);
        }
      };
      // The brain adds live data, Gmail, PC control, memory and reminders,
      // streamed so speech starts on the first sentence. A selected Ollama
      // model uses the same tool loop locally. If the brain fails before
      // answering, fall back to plain streaming chat below.
      try {
          const r = await fetch('/v1/ultron/reply/stream', {
            method: 'POST',
            headers: authHeaders({ 'Content-Type': 'application/json' }),
            // events: status frames (effort, tool use) for the orb, mixed into the text
            body: JSON.stringify({ conversation_id: 'voice', model: s.model, messages, events: true }),
            signal: abort.signal,
          });
          if (!r.ok || !r.body) throw new Error(`brain ${r.status}`);
          setStats((st) => ({ ...st, served: useLocalModel ? 'Ultron brain · local Ollama + tools' : 'Ultron brain · cloud + live data' }));
          const reader = r.body.getReader();
          const dec = new TextDecoder();
          let partial = '';
          const onEvent = (ev: OrbEvent) => {
                        if (runId !== runIdRef.current) return;
            const o = orbRef.current;
            if (ev.type === 'effort') o.effort = ev.level;
            else if (ev.type === 'tool') o.tools = Math.max(0, o.tools + (ev.phase === 'start' ? 1 : -1));
            else if (ev.type === 'fallback') {
              setStats((st) => ({ ...st, served: `Local fallback · ${ev.model}` }));
              const note: Line = {
                id: ++lineIdRef.current,
                role: 'system',
                text: `Cloud is offline. Using local model (${ev.model}).`,
              };
              setLog((l) => {
                const idx = l.findIndex((x) => x.id === replyId);
                if (idx < 0) return [...l.slice(-60), note];
                return [...l.slice(0, idx), note, ...l.slice(idx)];
              });
            }
            else if (ev.type === 'error') {
              o.effort = 'easy';
              o.tools = 0;
            }

      
          };
          for (;;) {
            const { done, value } = await reader.read();
            if (done) break;
            const { text: chunk, events, rest } = splitStatusFrames(partial + dec.decode(value, { stream: true }));
            partial = rest;
            events.forEach(onEvent);
            if (chunk) feed(chunk);
          }
        } catch {
          if (runId !== runIdRef.current) return;
        } finally {
          orbRef.current.tools = 0;
        }
      for (const [url, req, headers] of full ? [] : routes) {
        try {
          for await (const { delta, model } of streamTokens(url, req, abort.signal, headers)) {
            if (!full) setStats((st) => ({ ...st, served: model || (req as { model: string }).model }));
            feed(delta);
          }
          break;
        } catch (e) {
          if (runId !== runIdRef.current) return;
          if (full) {
            orbRef.current.effort = 'easy';
            orbRef.current.tools = 0;
            go('idle');
            break;
          }

          // Insert the notice above the reply line that deltas fill.
          const note: Line = { id: ++lineIdRef.current, role: 'system', text: `Cloud unavailable, using local model (${(e as Error).message}).` };
          setLog((l) => {
            const idx = l.findIndex((x) => x.id === replyId);
            if (idx < 0) return [...l.slice(-60), note];
            return [...l.slice(0, idx), note, ...l.slice(idx)];
          });
        }
      }
      if (!full && runId === runIdRef.current) {
        orbRef.current.effort = 'easy';
        orbRef.current.tools = 0;
        go('idle');
        const note: Line = { id: ++lineIdRef.current, role: 'system', text: 'No model answered. Check OmniRoute and Ollama.' };
        setLog((l) => {
          const idx = l.findIndex((x) => x.id === replyId);
          if (idx < 0) return [...l.slice(-60), note];
          return l.map((x, i) => (i === idx ? note : x));
        });
      }
      speak(pending);
      await playing;

      if (runId !== runIdRef.current) return;


      orbRef.current.effort = 'easy';
      // History goes back to the cloud, so store it without the creator's name.
      historyRef.current.push({ role: 'assistant', content: cleanForSpeech(full) });
      awakeRef.current = Date.now() + FOLLOW_UP_MS;
      spokeAtRef.current = Date.now();
      setAwakeUntil(awakeRef.current);
      abortRef.current = null;
      resume();
    },
    [go, localModels, orbBeat, playBrowser, playKokoro, resume, say],
  );

  /** Speak a server event (fired reminder, morning brief) without asking the model. */
  const announce = useCallback(
    async (text: string) => {
      const runId = ++runIdRef.current;
      const s = settingsRef.current;
      const shown = cleanForSpeech(text, s.creator);
      say({ role: 'ultron', text: shown });
      if (meetingRef.current) return;
      spokenRef.current = shown;
      go('speaking');
      for (const part of shown.match(/[^.!?…]+[.!?…]*\s*/g) || [shown]) {
        if (runId !== runIdRef.current) return;
        if (s.engine !== 'browser') {
          const blob = await (s.engine === 'ultron'
            ? ultronSpeech(part)
            : synthesizeSpeech(part, { voiceId: s.kokoroVoice, speed: s.rate })).catch(() => null);
          if (runId !== runIdRef.current) return;
          if (blob) await playKokoro(blob, runId);
          else await playBrowser(part, runId);
        } else await playBrowser(part, runId);
      }
      spokeAtRef.current = Date.now();
      if (runId === runIdRef.current) resume();
    },
    [go, playBrowser, playKokoro, resume, say],
  );

  /** Shared by both ears: filter noise, apply the wake word, then answer. */
  const handleHeard = useCallback(
    async (raw: string) => {
      if (meetingRef.current) return;
      let said = raw.trim();
      console.info('[ultron] heard:', JSON.stringify(said));
      // Always listening: speaking over Ultron interrupts it (echo of its own
      // voice was already filtered out by the recognizer).
      if (phaseRef.current === 'thinking' || phaseRef.current === 'speaking') {
        if (!settingsRef.current.bargeIn) return;
        interrupt();
      }
      // "stop" / "wait" just silences Ultron (already done above); no reply.
      if (STOP_WORDS.test(said)) return resume();
      const ignore = (why: string) => {
        if (said) setLog((l) => [...l, { role: 'system', text: `Ignored “${said}” (${why}).` }]);
        resume();
      };
      // Whisper hallucinates short filler on near-silence; ignore it.
      if (said.length < 2 || /^(thank you\.?|you\.?|bye\.?|\.+)$/i.test(said)) return ignore('sounded like noise');
      if (settingsRef.current.wakeWord) {
        // ponytail: fuzzy list of how speech-to-text tends to mishear "Ultron".
        const WAKE = /\b(ultron|ultrons|ultran|altron|alltron|all tron|ul tron|ultra on)\b/i;
        // Only the first question needs the wake word; follow-ups within
        // FOLLOW_UP_MS of Ultron finishing a reply are heard directly.
        const awake = Date.now() < awakeRef.current;
        if (!awake && !WAKE.test(said)) return ignore('no “Ultron” wake word — turn it off in Settings to talk freely');
                  if (!awake) {
            orbRef.current.effort = 'easy';
            orbRef.current.tools = 0;
          }

        said = said.replace(new RegExp(`^.*?${WAKE.source}[,.!?]?\\s*`, 'i'), '') || 'Yes?';
      }
      await respond(said);
    },
        [interrupt, respond, 
    // orbBeat is no longer wired into the voice page's shared-orb state writes
    resume],
  );
  heardRef.current = (said) => void handleHeard(said);
  bargeRef.current = () => {
    interrupt();
    resume();
  };

  const finishUtterance = useCallback(async () => {
    go('thinking');
    const blob = await stopRecorder();
    console.info('[ultron] utterance recorded:', blob?.size ?? 0, 'bytes');
    if (!blob || blob.size < 2000) return resume();
    try {
      const { text } = await transcribeAudio(blob, 'utterance.webm');
      await handleHeard(text || '');
    } catch (e) {
      orbRef.current.effort = 'easy';
      orbRef.current.tools = 0;
      say({ role: 'system', text: `Didn't catch that: ${(e as Error).message}` });
      resume();
    }
  }, [go, handleHeard, orbBeat, resume, say, stopRecorder]);

  // ---------------------------------------------------------------- session
  const startMic = useCallback(async () => {
    if (meetingRef.current) return;
    if (streamRef.current || micStartingRef.current) return;
    const session = ++micSessionRef.current;
    micStartingRef.current = true;
    try {
      const stream = await navigator.mediaDevices.getUserMedia({
        audio: { echoCancellation: true, noiseSuppression: true, autoGainControl: true },
      });
      // The permission prompt may finish after the user turned the mic off.
      if (session !== micSessionRef.current || meetingRef.current) {
        stream.getTracks().forEach((t) => t.stop());
        return;
      }
      const ctx = ctxRef.current ?? new AudioContext();
      ctxRef.current = ctx;
      await ctx.resume().catch(() => undefined); // created suspended in some browsers
      if (session !== micSessionRef.current || meetingRef.current) {
        stream.getTracks().forEach((t) => t.stop());
        return;
      }
      const mic = ctx.createAnalyser();
      mic.fftSize = 1024;
      const source = ctx.createMediaStreamSource(stream);
      source.connect(mic);
      micSourceRef.current = source;
      streamRef.current = stream;
      micAnalyserRef.current = mic;
      vadRef.current.floor = 0.01;
      setMicOn(true);
      if (phaseRef.current === 'idle') resume();
    } catch (e) {
      if (session !== micSessionRef.current) return;
      orbRef.current.effort = 'easy';
      orbRef.current.tools = 0;
      say({ role: 'system', text: `Microphone unavailable: ${(e as Error).message}` });
    } finally {
      if (session === micSessionRef.current) micStartingRef.current = false;
    }
  }, [orbBeat, resume, say]);

  // Reminders, the morning brief, and the desktop shortcut's listen request.
  // While this page is listening it speaks events and the desktop app pauses
  // its own mic, so there are no double answers.
  useEffect(() => {
    const poll = () => {
      const listening = streamRef.current ? 1 : 0;
      fetch(`/v1/ultron/events?client=hud&listening=${listening}`, { headers: authHeaders() })
        .then((r) => (r.ok ? r.json() : null))
        .then((d) => {
          if (typeof d?.meeting_mode === 'boolean') {
            meetingRef.current = d.meeting_mode;
            setMeetingMode(d.meeting_mode);
          }
          if (typeof d?.on_battery === 'boolean') {
            onBatteryRef.current = d.on_battery;
            setOnBattery(d.on_battery);
            if (d.on_battery) setVibe(false);
          }
          if (d?.open_settings) {
            setShowSettings(true);
            setFocusQuick(true);
          }
          if (d?.listen && !meetingRef.current) void startMic();
          for (const ev of d?.events ?? []) {
            if (meetingRef.current) say({ role: 'ultron', text: cleanForSpeech(ev.text, settingsRef.current.creator) });
            else if (phaseRef.current === 'idle' || phaseRef.current === 'listening') void announce(ev.text);
            else say({ role: 'system', text: ev.text });
          }
        })
        .catch(() => undefined);
    };
    poll();
    const id = setInterval(poll, 4000);
    return () => clearInterval(id);
  }, [announce, say, startMic]);

  // The shortcut opens /ultron?listen=1: keep other query params, turn the mic on.
  useEffect(() => {
    const params = new URLSearchParams(location.search);
    if (params.get('listen') !== '1') return;
    params.delete('listen');
    const search = params.toString();
    navigate({ pathname: '/ultron', search: search ? `?${search}` : '' }, { replace: true });
    void startMic();
  }, [location.search, navigate, startMic]);

  // Hovering the orb and choosing Quick settings opens /ultron?settings=1.
  useEffect(() => {
    const params = new URLSearchParams(location.search);
    if (params.get('settings') !== '1') return;
    params.delete('settings');
    const search = params.toString();
    navigate({ pathname: '/ultron', search: search ? `?${search}` : '' }, { replace: true });
    setShowSettings(true);
    setFocusQuick(true);
  }, [location.search, navigate]);

  // A Quick action asks its question here, once, without pressing the mic.
  useEffect(() => {
    const params = new URLSearchParams(location.search);
    const ask = params.get('ask');
    if (ask === null) {
      handledAskRef.current = null;
      return;
    }
    if (handledAskRef.current === ask) return; // React Strict Mode runs effects twice
    handledAskRef.current = ask;
    params.delete('ask');
    const search = params.toString();
    navigate({ pathname: '/ultron', search: search ? `?${search}` : '' }, { replace: true });
    if (ask.trim()) void respond(ask);
  }, [location.search, navigate, respond]);

  // "Type a message" from Quick settings lands here with the text box focused.
  useEffect(() => {
    const params = new URLSearchParams(location.search);
    if (params.get('text') !== '1') return;
    params.delete('text');
    const search = params.toString();
    navigate({ pathname: '/ultron', search: search ? `?${search}` : '' }, { replace: true });
    setShowSettings(false);
    window.requestAnimationFrame(() => document.getElementById('jv-input')?.focus());
  }, [location.search, navigate]);

  const stopMic = useCallback(() => {
    micSessionRef.current += 1;
    micStartingRef.current = false;
    void stopRecorder(); // stops recording and aborts browser recognition
    streamRef.current?.getTracks().forEach((t) => t.stop());
    streamRef.current = null;
    try {
      micSourceRef.current?.disconnect();
    } catch {
      /* already disconnected */
    }
    micSourceRef.current = null;
    micAnalyserRef.current = null;
    setMicOn(false);
    setHeardLive('');
    awakeRef.current = 0;
    setAwakeUntil(0);
    if (phaseRef.current === 'listening') go('idle');
  }, [go, stopRecorder]);

  // Release the microphone when the tab is hidden, so background pages do not
  // hold the input device open while you listen to other things.
  useEffect(() => {
    const onVisibility = () => {
      if (document.hidden && streamRef.current) stopMic();
    };
    document.addEventListener('visibilitychange', onVisibility);
    return () => document.removeEventListener('visibilitychange', onVisibility);
  }, [stopMic]);

  useEffect(() => {
    if (!meetingMode) return;
    interrupt();
    speechSynthesis.cancel();
    stopMic();
    go('idle');
  }, [go, interrupt, meetingMode, stopMic]);

  const shutdown = useCallback(() => {
    interrupt();
    stopMic();
    void ctxRef.current?.close();
    ctxRef.current = null;
    outAnalyserRef.current = null;
    go('idle');
  }, [go, interrupt, stopMic]);

  /** Core / Space: start listening, stop listening, or interrupt a reply. */
  const onCore = useCallback(() => {
    if (meetingRef.current) {
      document.getElementById('jv-input')?.focus();
      return;
    }
    const p = phaseRef.current;
    if (p === 'thinking' || p === 'speaking') {
      interrupt();
      resume();
    } else if (streamRef.current || micStartingRef.current) stopMic();
    else void startMic();
  }, [interrupt, resume, startMic, stopMic]);

  const toggleMic = useCallback(() => {
    if (meetingRef.current) {
      document.getElementById('jv-input')?.focus();
      return;
    }
    if (streamRef.current || micStartingRef.current) stopMic();
    else void startMic();
  }, [startMic, stopMic]);

  const sendTyped = (e: React.FormEvent) => {
    e.preventDefault();
    const t = draft.trim();
    if (!t) return;
    if (/^(vibe|dance)$/i.test(t)) {
      setDraft('');
      if (onBatteryRef.current) {
        say({ role: 'system', text: 'Vibe mode works only on adapter power.' });
        return;
      }
      setVibe((v) => !v);
      return;
    }
    setDraft('');
    interrupt();
    void stopRecorder();
    void respond(t);
  };

  useEffect(() => {
    const onKey = (e: KeyboardEvent) => {
      const interactive =
        e.target instanceof Element && e.target.closest('button, a, input, textarea, select, [contenteditable]');
      if (!interactive && e.key === '/') {
        e.preventDefault();
        document.getElementById('jv-input')?.focus();
      } else if (e.code === 'Space' && !e.metaKey && !e.ctrlKey && !e.altKey && !e.shiftKey && !interactive) {
        e.preventDefault();
        onCore();
      } else if (e.key === 'Escape') {
        // The floating orb Quick settings panel handles its own Escape.
        if (document.querySelector('.orb-quick')) return;
        if (showSettings) setShowSettings(false);
        else if (actions) setActions(null);
        else {
          shutdown();
          navigate('/');
        }
      }
    };
    window.addEventListener('keydown', onKey);
    return () => window.removeEventListener('keydown', onKey);
  }, [actions, navigate, onCore, showSettings, shutdown]);

  useEffect(() => () => shutdown(), [shutdown]);

  useEffect(() => {
    const id = setInterval(() => setNow(new Date()), 1000);
    const loadVoices = () => setVoices(speechSynthesis.getVoices());
    loadVoices();
    speechSynthesis.addEventListener('voiceschanged', loadVoices);
    return () => {
      clearInterval(id);
      speechSynthesis.removeEventListener('voiceschanged', loadVoices);
    };
  }, []);

  useEffect(() => {
    logRef.current?.scrollTo({ top: logRef.current.scrollHeight });
  }, [log]);

  // ------------------------------------------------------- VAD + spectrum loop + shared orb state
  useEffect(() => {
    const buf = new Float32Array(1024);
    let raf = 0;

    const rms = (a: AnalyserNode | null) => {
      if (!a) return 0;
      a.getFloatTimeDomainData(buf);
      let s = 0;
      for (let i = 0; i < buf.length; i++) s += buf[i] * buf[i];
      return Math.sqrt(s / buf.length);
    };

    const frame = (t: number) => {
      raf = requestAnimationFrame(frame);
      const p = phaseRef.current;
      const micLevel = rms(micAnalyserRef.current);

      if (p === 'listening' && recorderRef.current) {
        const v = vadRef.current;
        const thr = Math.max(THRESHOLDS[settingsRef.current.sensitivity - 1] ?? 0.018, v.floor * 3);
        if (!v.speech) v.floor = v.floor * 0.98 + Math.min(micLevel, 0.05) * 0.02;
        if (micLevel > thr) {
          v.belowSince = 0;
          if (!v.aboveSince) v.aboveSince = t;
          if (!v.speech && t - v.aboveSince > ONSET_MS) {
            v.speech = true;
            v.speechStart = t;
          }
        } else {
          v.aboveSince = 0;
          if (!v.belowSince) v.belowSince = t;
        }
        if (v.speech && ((v.belowSince && t - v.belowSince > settingsRef.current.pauseMs) || t - v.speechStart > MAX_UTTERANCE_MS)) {
          void finishUtterance();
        } else if (!v.speech && t - v.recStart > IDLE_RECORDER_RESET_MS) {
          void stopRecorder().then(() => phaseRef.current === 'listening' && startRecorder());
        }
      }

      // Browser voices expose no audio stream, so animate a synthetic level.
      const speakingLevel = outAnalyserRef.current && sourceRef.current
        ? rms(outAnalyserRef.current) * 4
        : 0.35 + 0.25 * Math.sin(t / 90) * Math.sin(t / 233);
      const target = p === 'speaking' ? speakingLevel : p === 'listening' ? micLevel * 6 : 0;
      levelRef.current += (Math.min(target, 1) - levelRef.current) * 0.25;
      const lvl = levelRef.current;

      // Publish the shared orb state each frame. Demo comes from the store so
      // the Quick settings and Settings checkboxes both control it.
      setOrbState({
        phase: p,
        level: lvl,
        effort: orbRef.current.effort,
      });
      // Keep effort reset so the orb does not stay stuck in a hard state.
      orbRef.current.effort = 'easy';
      orbRef.current.tools = 0;
    };
    raf = requestAnimationFrame(frame);
    return () => cancelAnimationFrame(raf);
  }, [finishUtterance, startRecorder, stopRecorder]);

  // ------------------------------------------------------------------- view
  const accent = orbSettings.white ? '#e7ecf3' : ACCENTS[settings.accent].c;
  const statusText = meetingMode
    ? 'Meeting mode · text only'
    : {
        idle: 'Standby',
        listening:
          settings.wakeWord && now.getTime() >= awakeUntil
            ? 'Listening for “Ultron”'
            : settings.wakeWord
              ? `Listening · follow-up ${Math.max(0, Math.ceil((awakeUntil - now.getTime()) / 1000))}s`
              : 'Listening',
        thinking: 'Processing',
        speaking: 'Speaking',
      }[phase];
  const orbPx = orbSettings.size === 'small'
    ? 96
    : Math.round(Math.min(window.innerHeight, window.innerWidth) * orbSettings.size);
  const nearTop = orbOpen && (orbSettings.position === 'top-right' || orbSettings.position === 'top-left');
  const headerStyle: React.CSSProperties | undefined = nearTop
    ? {
        paddingRight: orbSettings.position === 'top-right' ? orbPx + 26 : undefined,
        paddingLeft: orbSettings.position === 'top-left' ? orbPx + 26 : undefined,
      }
    : undefined;

  return (
    <div className={`jv jv-${phase}${vibe ? ' jv-vibe' : ''}`} style={{ '--acc': accent } as React.CSSProperties}>
      <style>{CSS}</style>
      <div className="jv-grid" aria-hidden />

      <header className="jv-top" style={headerStyle}>
        <div>
          <div className="jv-brand">U·L·T·R·O·N</div>
          <div className="jv-sub">Neural interface · online</div>
        </div>
        <div className="jv-top-right">
          <div className="jv-clock" aria-label="Current time">
            <span>{now.toLocaleTimeString([], { hour: '2-digit', minute: '2-digit' })}</span>
            <small>{now.toLocaleDateString([], { weekday: 'short', day: 'numeric', month: 'short' })}</small>
          </div>
          <button className="jv-icon" onClick={openActions} aria-label="Activity log" title="Everything Ultron did">
            <History size={18} />
          </button>
          <button className="jv-icon" onClick={() => setShowSettings(true)} aria-label="Settings">
            <Settings2 size={18} />
          </button>
          <button
            className="jv-icon"
            onClick={() => {
              shutdown();
              navigate('/');
            }}
            aria-label="Exit voice mode (Esc)"
          >
            <X size={18} />
          </button>
        </div>
      </header>

      <main className="jv-stage">
        <aside className="jv-panel jv-log" aria-label="Transcript">
          <h2>Transcript</h2>
          <div ref={logRef} className="jv-log-body" aria-live="polite">
            {log.length === 0 && <p className="jv-hint">Press Space or tap the core, then speak. You can also type below.</p>}
            {log.map((l, i) => (
              <p key={l.id ?? i} className={`jv-line jv-${l.role}`}>
                <b>{l.role === 'user' ? 'You' : l.role === 'ultron' ? 'Ultron' : 'System'}</b>
                {l.text || <span className="jv-dots" aria-label="thinking">···</span>}
              </p>
            ))}
          </div>
        </aside>

        <div className="jv-core-wrap">
          <button
            className="jv-core"
            onClick={onCore}
            aria-label={meetingMode ? 'Type a message' : phase === 'idle' ? 'Start listening' : phase === 'listening' ? 'Stop listening' : 'Interrupt'}
          >
            <svg viewBox="0 0 400 400" className="jv-rings" aria-hidden>
              <g className="r1"><circle cx="200" cy="200" r="192" strokeWidth="9" strokeDasharray="1.4 5.3" opacity=".55" /></g>
              <g className="r1"><circle cx="200" cy="200" r="192" strokeWidth="16" strokeDasharray="2.5 98" /></g>
              <g className="r2"><circle cx="200" cy="200" r="172" strokeWidth="2.5" strokeDasharray="290 70" /></g>
              <g className="r3"><circle cx="200" cy="200" r="156" strokeWidth="7" strokeDasharray="38 13" opacity=".3" /></g>
              <g className="r4"><circle cx="200" cy="200" r="140" strokeWidth="1.5" strokeDasharray="210 230" /></g>
              <g className="r5"><circle cx="200" cy="200" r="124" strokeWidth="3" strokeDasharray="60 120" opacity=".8" /></g>
              <circle cx="200" cy="200" r="112" strokeWidth="1" opacity=".5" />
              <g className="jv-spin"><circle cx="200" cy="200" r="132" strokeWidth="4" strokeDasharray="90 740" /></g>
            </svg>
            <OrbVisual accentColor={accent} mode={settings.orb} white={orbSettings.white} />
          </button>
          <div className="jv-status" role="status">
            <span className="jv-dot" />
            {statusText}
          </div>
          <button
            type="button"
            className={`jv-mic-toggle${micOn ? ' on' : ''}`}
            onClick={toggleMic}
            disabled={meetingMode}
            aria-pressed={micOn}
            aria-label={meetingMode ? 'Microphone off in Meeting mode' : micOn ? 'Turn off mic' : 'Turn on mic'}
            title={
              meetingMode
                ? 'Microphone is off in Meeting mode'
                : micOn
                  ? 'Stop capture and release the microphone'
                  : 'Start the microphone'
            }
          >
            {micOn ? <MicOff size={14} /> : <Mic size={14} />}
            <span>{meetingMode ? 'Mic off · Meeting mode' : micOn ? 'Turn off mic' : 'Turn on mic'}</span>
          </button>
          <p className="jv-live" aria-live="polite">{heardLive && `“${heardLive}”`}</p>
        </div>

        <aside className="jv-panel jv-sys" aria-label="System status">
          <h2>System</h2>
          <dl>
            <dt>Brain</dt>
            <dd>{settings.model === 'ultron-free' ? 'Cloud · auto-fallback' : 'Local only'}</dd>
            <dt>Answered by</dt>
            <dd title={stats.served}>{stats.served}</dd>
            <dt>First word</dt>
            <dd>{stats.firstWord ? `${(stats.firstWord / 1000).toFixed(1)} s` : '—'}</dd>
            <dt>Ears</dt>
            <dd>{settings.ears === 'browser' ? `Browser · ${settings.lang}` : 'Whisper · local'}</dd>
            <dt>Voice</dt>
            <dd>{settings.engine === 'ultron' ? 'Ultron' : settings.engine === 'browser' ? pickBrowserVoice(settings.browserVoice)?.name.replace(/^Microsoft /, '') || 'Browser' : `Kokoro · ${settings.kokoroVoice}`}</dd>
            <dt>Wake word</dt>
            <dd>{settings.wakeWord ? 'First question only' : 'Off'}</dd>
          </dl>
          <h2 className="jv-sub-h">Today on this PC</h2>
          <dl>
            {apps.length === 0 && <dd className="jv-hint">Tracking… ask “what apps did I use today?”</dd>}
            {apps.map((a) => (
              <Fragment key={a.app}>
                <dt>{a.app}</dt>
                <dd>{a.minutes >= 60 ? `${Math.floor(a.minutes / 60)}h ${Math.round(a.minutes % 60)}m` : `${Math.round(a.minutes)} min`}</dd>
              </Fragment>
            ))}
          </dl>
          {bounty.active && (
            <>
              <h2 className="jv-sub-h">Bug bounty · {bounty.active}</h2>
              <div className="jv-sev-row">
                {(['critical', 'high', 'medium', 'low', 'info'] as const)
                  .filter((s) => bounty.counts?.[s])
                  .map((s) => (
                    <span key={s} className={`jv-sev jv-sev-${s}`}>{bounty.counts![s]} {s}</span>
                  ))}
                {!bounty.findings?.length && <span className="jv-hint">No findings yet</span>}
              </div>
              <ul className="jv-finds">
                {(bounty.findings ?? []).slice(0, 8).map((f, i) => (
                  <li key={i} className="jv-find">
                    <span className={`jv-sev-dot jv-sev-${f.severity}`} aria-label={f.severity} />
                    <span className="jv-find-title">{f.title}</span>
                    <span className="jv-find-target">{f.target}</span>
                  </li>
                ))}
              </ul>
            </>
          )}
        </aside>
      </main>

      <form className="jv-bar" onSubmit={sendTyped}>
        <button
          type="button"
          className={`jv-mic ${micOn ? 'on' : ''}`}
          onClick={toggleMic}
          disabled={meetingMode}
          aria-label={meetingMode ? 'Microphone off in Meeting mode' : micOn ? 'Turn off mic' : 'Turn on mic'}
          title={
            meetingMode
              ? 'Microphone is off in Meeting mode'
              : micOn
                ? 'Turn off mic'
                : 'Turn on mic'
          }
        >
          {meetingMode || !micOn ? <MicOff size={20} /> : <Mic size={20} />}
        </button>
        <label className="sr-only" htmlFor="jv-input">Message Ultron</label>
        <input
          id="jv-input"
          value={draft}
          onChange={(e) => setDraft(e.target.value)}
          placeholder={meetingMode ? 'Meeting mode · type only (mic off)…' : 'Type a command…'}
          autoComplete="off"
        />
        <button type="submit" className="jv-icon" aria-label="Send" disabled={!draft.trim()}>
          <Send size={18} />
        </button>
      </form>

      {actions && (
        <div className="jv-scrim" onClick={() => setActions(null)}>
          <aside className="jv-drawer jv-actions" role="dialog" aria-label="Activity log" onClick={(e) => e.stopPropagation()}>
            <div className="jv-drawer-head">
              <h2>Activity</h2>
              <button className="jv-icon" onClick={() => setActions(null)} aria-label="Close activity log">
                <X size={18} />
              </button>
            </div>
            <p className="jv-hint">Every tool Ultron used, newest first. Secrets and codes are hidden.</p>
            {actions.length === 0 && <p className="jv-hint">Nothing yet.</p>}
            <ol>
              {actions.map((a, i) => (
                <li key={i}>
                  <div>
                    <b>{a.tool}</b>
                    <time>
                      {new Date(a.ts * 1000).toLocaleString([], { day: 'numeric', month: 'short', hour: '2-digit', minute: '2-digit' })} · {a.channel}
                    </time>
                  </div>
                  {a.args !== '{}' && <code>{a.args}</code>}
                  <span>{a.result}</span>
                </li>
              ))}
            </ol>
          </aside>
        </div>
      )}

      {showSettings && (
        <div className="jv-scrim" onClick={() => setShowSettings(false)}>
          <aside className="jv-drawer" role="dialog" aria-label="Ultron settings" onClick={(e) => e.stopPropagation()}>
            <div className="jv-drawer-head">
              <h2>Settings</h2>
              <button className="jv-icon" onClick={() => setShowSettings(false)} aria-label="Close settings">
                <X size={18} />
              </button>
            </div>

            <fieldset id="jv-quick-settings" ref={quickSettingsRef}>
              <legend>Quick settings</legend>
              <p className="jv-hint">
                Choose the actions shown when you hover over the orb. “Quick settings” always opens this panel.
              </p>
              {quickActions.map((a) => (
                <label key={a.label} className="jv-check">
                  <input
                    type="checkbox"
                    checked={enabledQuick.includes(a.label)}
                    onChange={(e) => toggleQuickAction(a.label, e.target.checked)}
                  />
                  {a.label}
                </label>
              ))}
            </fieldset>

            <fieldset>
              <legend>Floating orb</legend>
              <label className="jv-check">
                <input
                  type="checkbox"
                  checked={orbOpen}
                  onChange={(e) => setOrbOpen(e.target.checked)}
                />
                Show orb on every page
              </label>
              <p className="jv-hint">
                The orb stays on after reload. Hide it when you need space; use the Show orb tab to bring it back.
              </p>
              {orbOpen && (
                <button
                  type="button"
                  className="jv-reset"
                  onClick={() => {
                    setShowSettings(false);
                    setOrbOpen(false);
                  }}
                >
                  Hide orb
                </button>
              )}
              <label>
                Orb accent
                <select
                  value={settings.accent}
                  disabled={orbSettings.white}
                  title="Turn off White orb to change the accent"
                  onChange={(e) => update({ accent: e.target.value as Accent })}
                >
                  <option value="ultron">Ultron red</option>
                  <option value="neon">Neon blue</option>
                  <option value="arc">Arc cyan</option>
                  <option value="crimson">Crimson</option>
                  <option value="gold">Gold</option>
                  <option value="emerald">Emerald</option>
                  <option value="violet">Violet</option>
                </select>
              </label>
              <label>
                Orb style
                <select
                  value={settings.orb}
                  onChange={(e) => update({ orb: e.target.value as Settings['orb'] })}
                >
                  <option value="neural">Neural orb</option>
                  <option value="classic">Classic orb</option>
                </select>
              </label>
              <label className="jv-check">
                <input
                  type="checkbox"
                  checked={orbSettings.white}
                  onChange={(e) => setWhiteOrb(e.target.checked)}
                />
                White orb
              </label>
              <label className="jv-check">
                <input
                  type="checkbox"
                  checked={orbDemo}
                  onChange={(e) => setOrbState({ demo: e.target.checked })}
                />
                Demo (tour every state)
              </label>
              <label>
                Orb position
                <select
                  value={orbSettings.position}
                  onChange={(e) => setOrbSettings({ position: e.target.value as typeof orbSettings.position })}
                >
                  {orbSettings.position === 'free' && <option value="free">Custom (drag)</option>}
                  <option value="top-right">Top right</option>
                  <option value="top-left">Top left</option>
                  <option value="bottom-right">Bottom right</option>
                  <option value="bottom-left">Bottom left</option>
                  <option value="center">Center</option>
                </select>
              </label>
              <label>
                Orb size
                <select
                  value={String(orbSettings.size)}
                  onChange={(e) =>
                    setOrbSettings({
                      size: e.target.value === 'small' ? 'small' : Number(e.target.value),
                    })
                  }
                >
                  <option value="small">Small 96px</option>
                  <option value="0.05">5%</option>
                  <option value="0.08">8%</option>
                  <option value="0.12">12%</option>
                  <option value="0.16">16%</option>
                  <option value="0.24">24%</option>
                  <option value="0.32">32%</option>
                </select>
              </label>
            </fieldset>

            <fieldset>
              <legend>Theme</legend>
              <div className="jv-swatches">
                {(Object.keys(ACCENTS) as Accent[]).map((k) => (
                  <button
                    key={k}
                    className={settings.accent === k ? 'on' : ''}
                    style={{ '--sw': ACCENTS[k].c } as React.CSSProperties}
                    onClick={() => update({ accent: k })}
                    aria-label={ACCENTS[k].label}
                    aria-pressed={settings.accent === k}
                  />
                ))}
              </div>
            </fieldset>

            <fieldset>
              <legend>Brain model</legend>
              <label>
                Model
                <select value={settings.model} onChange={(e) => update({ model: e.target.value })}>
                  <option value="ultron-free">Cloud first (fast, free, auto-fallback)</option>
                  {localModels.map((m) => (
                    <option key={m} value={m}>{m} (local)</option>
                  ))}
                  {settings.model !== 'ultron-free' && !localModels.includes(settings.model) && (
                    <option value={settings.model}>{settings.model} (local)</option>
                  )}
                </select>
              </label>
              <div className="jv-model-install">
                <input
                  value={installName}
                  onChange={(e) => setInstallName(e.target.value)}
                  placeholder="Ollama model, e.g. llama3.2:3b"
                  aria-label="Ollama model to install"
                />
                <button type="button" onClick={installOllamaModel} disabled={installingModel || !installName.trim()}>
                  {installingModel ? 'Installing…' : 'Install'}
                </button>
                <button type="button" className="jv-reset" onClick={loadLocalModels}>Refresh</button>
              </div>
              {modelStatus && <p className="jv-hint" role="status">{modelStatus}</p>}
            </fieldset>

            <fieldset>
              <legend>API keys</legend>
              <p className="jv-hint">
                Add more than one key for each provider. Ultron tries the first key, then the next key if one fails.
              </p>
              {cloudKeyProviders.map((provider) => (
                <div className="jv-key-provider" key={provider.id}>
                  <div className="jv-key-head">
                    <strong>{provider.label}</strong>
                    <span>{provider.count} key{provider.count === 1 ? '' : 's'}</span>
                  </div>
                  {provider.keys.map((entry) => (
                    <div className="jv-key-row" key={`${provider.id}-${entry.index}`}>
                      <span>•••• {entry.last4}</span>
                      <button
                        type="button"
                        className="jv-reset"
                        onClick={() => removeProviderKey(provider.id, entry.index)}
                        disabled={keyBusy === provider.id}
                      >
                        Remove
                      </button>
                    </div>
                  ))}
                  <div className="jv-key-add">
                    <input
                      type="password"
                      value={keyDrafts[provider.id] || ''}
                      onChange={(e) => setKeyDrafts((d) => ({ ...d, [provider.id]: e.target.value }))}
                      placeholder={`Add ${provider.label} key`}
                      aria-label={`Add ${provider.label} API key`}
                    />
                    <button
                      type="button"
                      className="jv-reset"
                      onClick={() => addProviderKey(provider.id)}
                      disabled={keyBusy === provider.id || !(keyDrafts[provider.id] || '').trim()}
                    >
                      Add
                    </button>
                  </div>
                </div>
              ))}
              {keyStatus && <p className="jv-hint" role="status">{keyStatus}</p>}
            </fieldset>

            <label>
              Speech recognition
              <select value={settings.ears} onChange={(e) => update({ ears: e.target.value as Settings['ears'] })}>
                <option value="browser">Instant (browser, live captions)</option>
                <option value="whisper">Private (local Whisper, slower)</option>
              </select>
            </label>

            <label>
              Language you speak
              <select value={settings.lang} onChange={(e) => update({ lang: e.target.value as Settings['lang'] })}>
                <option value="en-IN">English (India)</option>
                <option value="en-GB">English (UK)</option>
                <option value="en-US">English (US)</option>
                <option value="hi-IN">Hindi (Ultron replies in Hinglish)</option>
              </select>
            </label>

            <label>
              Voice engine
              <select value={settings.engine} onChange={(e) => update({ engine: e.target.value as Settings['engine'] })}>
                <option value="ultron">Ultron (deep, metallic)</option>
                <option value="browser">Instant (browser neural voices)</option>
                <option value="kokoro">Kokoro (local, slower)</option>
              </select>
            </label>

            {settings.engine === 'browser' ? (
              <label>
                Voice
                <select value={settings.browserVoice} onChange={(e) => update({ browserVoice: e.target.value })}>
                  <option value="">Auto (best British voice)</option>
                  {voices
                    .filter((v) => /^en/i.test(v.lang))
                    .map((v) => (
                      <option key={v.name} value={v.name}>
                        {v.name.replace(/^Microsoft /, '')} · {v.lang}
                      </option>
                    ))}
                </select>
              </label>
            ) : (
              <label>
                Voice
                <select value={settings.kokoroVoice} onChange={(e) => update({ kokoroVoice: e.target.value })}>
                  {KOKORO_VOICES.map(([id, name]) => (
                    <option key={id} value={id}>
                      {name}
                    </option>
                  ))}
                </select>
              </label>
            )}

            <label>
              Speaking speed <output>{settings.rate.toFixed(2)}×</output>
              <input type="range" min="0.7" max="1.5" step="0.05" value={settings.rate} onChange={(e) => update({ rate: Number(e.target.value) })} />
            </label>

            <label>
              Replies
              <select value={settings.replyStyle} onChange={(e) => update({ replyStyle: e.target.value as Settings['replyStyle'] })}>
                <option value="short">Short and snappy</option>
                <option value="detailed">Detailed</option>
              </select>
            </label>

            <label>
              Ultron calls you
              <input value={settings.callMe} onChange={(e) => update({ callMe: e.target.value })} placeholder="sir" />
            </label>

            <label>
              Created by (stays on this PC)
              <input value={settings.creator} onChange={(e) => update({ creator: e.target.value })} placeholder="Your name" />
            </label>

            <label>
              Pause before Ultron answers <output>{(settings.pauseMs / 1000).toFixed(1)} s</output>
              <input type="range" min="800" max="3000" step="100" value={settings.pauseMs} onChange={(e) => update({ pauseMs: Number(e.target.value) })} />
            </label>

            <label className="jv-check">
              <input type="checkbox" checked={settings.bargeIn} onChange={(e) => update({ bargeIn: e.target.checked })} />
              Interrupt Ultron by talking over it (best with headphones)
            </label>

            <label>
              Mic sensitivity <output>{['Noisy room', 'Low', 'Normal', 'High', 'Quiet room'][settings.sensitivity - 1]}</output>
              <input type="range" min="1" max="5" step="1" value={settings.sensitivity} onChange={(e) => update({ sensitivity: Number(e.target.value) })} />
            </label>

            <label className="jv-check">
              <input type="checkbox" checked={settings.wakeWord} onChange={(e) => update({ wakeWord: e.target.checked })} />
              Say “Ultron” to start (follow-ups within 30 s don’t need it)
            </label>

            <button className="jv-reset" onClick={() => update(DEFAULTS)}>
              Reset to defaults
            </button>
          </aside>
        </div>
      )}
    </div>
  );
}

const CSS = `
.jv{--bg:#070203;--panel:rgba(22,6,7,.72);--line:color-mix(in srgb,var(--acc) 28%,transparent);--text:#ffe8e4;--muted:#c49a95;
  position:fixed;inset:0;display:flex;flex-direction:column;overflow:hidden;color:var(--text);
  background:radial-gradient(ellipse at 50% 45%,color-mix(in srgb,var(--acc) 14%,#160405) 0%,var(--bg) 55%,#000 100%);
  font:15px/1.5 "Segoe UI Variable","Segoe UI",system-ui,sans-serif;-webkit-font-smoothing:antialiased}
.jv *{box-sizing:border-box}
.jv-grid{position:absolute;inset:0;pointer-events:none;
  background-image:linear-gradient(color-mix(in srgb,var(--acc) 6%,transparent) 1px,transparent 1px),linear-gradient(90deg,color-mix(in srgb,var(--acc) 6%,transparent) 1px,transparent 1px);
  background-size:56px 56px;mask-image:radial-gradient(ellipse at center,#000 25%,transparent 75%)}
.jv-top{position:relative;display:flex;flex-wrap:wrap;justify-content:space-between;align-items:center;gap:8px 12px;padding:18px 24px}
.jv-brand{font:600 20px/1 "Cascadia Mono",Consolas,ui-monospace,monospace;letter-spacing:.42em;color:var(--acc);text-shadow:0 0 14px color-mix(in srgb,var(--acc) 60%,transparent)}
.jv-sub{margin-top:6px;font:12px/1 "Cascadia Mono",Consolas,monospace;letter-spacing:.2em;text-transform:uppercase;color:var(--muted)}
.jv-top-right{display:flex;align-items:center;gap:10px}
.jv-clock{display:flex;flex-direction:column;align-items:flex-end;margin-right:8px;font-family:"Cascadia Mono",Consolas,monospace}
.jv-clock span{font-size:22px;letter-spacing:.06em}
.jv-clock small{font-size:12px;color:var(--muted);text-transform:uppercase;letter-spacing:.15em}
.jv-icon{display:grid;place-items:center;width:44px;height:44px;border:1px solid var(--line);border-radius:10px;background:transparent;color:var(--text);cursor:pointer;transition:background .2s,border-color .2s}
.jv-icon:hover:not(:disabled){background:color-mix(in srgb,var(--acc) 14%,transparent);border-color:var(--acc)}
.jv-icon:disabled{opacity:.4;cursor:default}
.jv button:focus-visible,.jv input:focus-visible,.jv select:focus-visible{outline:2px solid var(--acc);outline-offset:2px}
.jv-stage{position:relative;flex:1;min-height:0;display:grid;grid-template-columns:minmax(240px,1fr) auto minmax(240px,1fr);gap:24px;align-items:center;padding:0 24px}
.jv-panel{align-self:stretch;margin:12px 0;display:flex;flex-direction:column;min-height:0;padding:16px 18px;border:1px solid var(--line);border-radius:14px;background:var(--panel);backdrop-filter:blur(6px);position:relative}
.jv-panel::before,.jv-panel::after{content:"";position:absolute;width:14px;height:14px;border-color:var(--acc);border-style:solid}
.jv-panel::before{top:-1px;left:-1px;border-width:2px 0 0 2px;border-top-left-radius:14px}
.jv-panel::after{bottom:-1px;right:-1px;border-width:0 2px 2px 0;border-bottom-right-radius:14px}
.jv-panel h2{margin:0 0 12px;font:600 12px/1 "Cascadia Mono",Consolas,monospace;letter-spacing:.3em;text-transform:uppercase;color:var(--acc)}
.jv-log{max-height:calc(100vh - 190px)}
.jv-log-body{overflow-y:auto;display:flex;flex-direction:column;gap:12px;padding-right:6px;scrollbar-width:thin;scrollbar-color:var(--line) transparent}
.jv-line{margin:0;font-size:15px;line-height:1.55;overflow-wrap:anywhere}
.jv-line b{display:block;font:600 11px/1.6 "Cascadia Mono",Consolas,monospace;letter-spacing:.2em;text-transform:uppercase;color:var(--muted)}
.jv-ultron b{color:var(--acc)}
.jv-system{color:#ffb4a8;font-size:13px}
.jv-hint{margin:0;color:var(--muted);font-size:14px}
.jv-dots{animation:jv-blink 1s steps(2) infinite}
.jv-sys{align-self:center;margin:0;max-height:calc(100vh - 190px);overflow-y:auto}
.jv-sub-h{margin-top:18px!important}
.jv-sys .jv-hint{grid-column:1/-1;text-align:left;white-space:normal;font-size:13px}
.jv-sys dl{display:grid;grid-template-columns:auto 1fr;gap:10px 14px;margin:0;font-size:14px}
.jv-sys dt{color:var(--muted);font:12px/1.6 "Cascadia Mono",Consolas,monospace;letter-spacing:.12em;text-transform:uppercase}
.jv-sys dd{margin:0;text-align:right;overflow-wrap:anywhere}
.jv-sev-row{display:flex;flex-wrap:wrap;gap:6px;margin:2px 0 10px}
.jv-sev{font:600 10px/1 "Cascadia Mono",Consolas,monospace;letter-spacing:.08em;text-transform:uppercase;padding:4px 7px;border-radius:6px;border:1px solid currentColor;white-space:nowrap}
.jv-finds{list-style:none;margin:0;padding:0;display:flex;flex-direction:column;gap:7px;max-height:200px;overflow-y:auto;scrollbar-width:thin;scrollbar-color:var(--line) transparent}
.jv-find{display:grid;grid-template-columns:10px 1fr auto;align-items:center;gap:8px;font-size:12px}
.jv-find-title{overflow:hidden;text-overflow:ellipsis;white-space:nowrap}
.jv-find-target{color:var(--muted);font:11px/1.4 "Cascadia Mono",Consolas,monospace;max-width:120px;overflow:hidden;text-overflow:ellipsis;white-space:nowrap}
.jv-sev-dot{width:9px;height:9px;border-radius:50%;background:currentColor;box-shadow:0 0 8px currentColor}
.jv-sev-critical{color:#ff3b3b}
.jv-sev-high{color:#ff6b3d}
.jv-sev-medium{color:#ffb13d}
.jv-sev-low{color:#ffe14d}
.jv-sev-info{color:#8fb9c9}
.jv-core-wrap{display:flex;flex-direction:column;align-items:center;gap:14px}
.jv-core{position:relative;width:min(56vh,40vw,520px);aspect-ratio:1;padding:0;border:0;border-radius:50%;background:none;cursor:pointer}
.jv-rings{position:absolute;inset:0;width:100%;height:100%;fill:none;stroke:var(--acc);overflow:visible;filter:drop-shadow(0 0 6px color-mix(in srgb,var(--acc) 55%,transparent))}
.jv-rings g{transform-origin:200px 200px;will-change:transform}
.jv-canvas{position:absolute;inset:0;width:100%;height:100%}
.r1{animation:jv-rot 120s linear infinite}
.r2{animation:jv-rot 40s linear infinite reverse}
.r3{animation:jv-rot 70s linear infinite}
.r4{animation:jv-rot 22s linear infinite reverse}
.r5{animation:jv-rot 30s linear infinite}
.jv-spin{opacity:0;transition:opacity .3s}
.jv-thinking .jv-spin{opacity:1;animation:jv-rot 1.1s linear infinite}
.jv-thinking .r2,.jv-thinking .r4{animation-duration:6s}
.jv-idle .jv-rings{opacity:.12}
.jv-rings{transition:opacity .4s;opacity:.22}
.jv-vibe .jv-core{animation:jv-vibe .545s ease-in-out infinite}
.jv-vibe .jv-rings{opacity:.85;filter:drop-shadow(0 0 16px color-mix(in srgb,var(--acc) 75%,transparent))}
.jv-vibe .jv-dot{animation:jv-blink .545s ease-in-out infinite}
.jv-status{display:flex;align-items:center;gap:10px;font:600 13px/1 "Cascadia Mono",Consolas,monospace;letter-spacing:.35em;text-transform:uppercase;color:var(--acc)}
.jv-mic-toggle{display:inline-flex;align-items:center;gap:7px;height:32px;padding:0 12px;border-radius:999px;border:1px solid var(--line);background:var(--panel);color:var(--muted);font:600 11px/1 "Cascadia Mono",Consolas,monospace;letter-spacing:.08em;text-transform:uppercase;cursor:pointer;transition:all .2s}
.jv-mic-toggle:hover:not(:disabled){color:var(--text);border-color:var(--acc)}
.jv-mic-toggle.on{border-color:var(--acc);color:var(--acc);box-shadow:0 0 14px color-mix(in srgb,var(--acc) 30%,transparent)}
.jv-mic-toggle:disabled{opacity:.5;cursor:default}
.jv-live{min-height:1.6em;max-width:min(560px,80vw);margin:0;text-align:center;font-size:17px;color:var(--text);opacity:.9;overflow-wrap:anywhere}
.jv-dot{width:8px;height:8px;border-radius:50%;background:var(--acc);box-shadow:0 0 10px var(--acc)}
.jv-listening .jv-dot,.jv-speaking .jv-dot{animation:jv-blink 1.2s ease-in-out infinite}
.jv-bar{position:relative;display:flex;gap:10px;align-items:center;width:min(760px,calc(100% - 32px));margin:0 auto 22px;padding:8px;border:1px solid var(--line);border-radius:16px;background:var(--panel);backdrop-filter:blur(6px)}
.jv-bar input{flex:1;min-width:0;height:44px;padding:0 12px;border:0;background:transparent;color:var(--text);font:inherit;font-size:16px;line-height:1}
.jv-bar input::placeholder{color:var(--muted)}
.jv-bar input:focus-visible{outline:none}
.jv-bar:focus-within{border-color:var(--acc)}
.jv-mic{display:grid;place-items:center;width:48px;height:48px;border-radius:12px;border:1px solid var(--line);background:transparent;color:var(--muted);cursor:pointer;transition:all .2s}
.jv-mic.on{background:var(--acc);color:#001018;border-color:var(--acc);box-shadow:0 0 18px color-mix(in srgb,var(--acc) 60%,transparent)}
.jv-scrim{position:fixed;inset:0;background:rgba(0,0,0,.45);display:flex;justify-content:flex-end;z-index:10;animation:jv-fade .2s ease-out}
.jv-drawer{width:min(380px,100%);height:100%;overflow-y:auto;display:flex;flex-direction:column;gap:18px;padding:20px 22px;background:#0c0708;border-left:1px solid var(--line);animation:jv-slide .25s ease-out}
.jv-drawer-head{display:flex;justify-content:space-between;align-items:center}
.jv-actions{width:min(520px,100%)}
.jv-actions ol{list-style:none;margin:0;padding:0;display:flex;flex-direction:column;gap:10px}
.jv-actions li{display:flex;flex-direction:column;gap:4px;padding:10px 12px;border:1px solid var(--line);border-radius:8px;font-size:13px;line-height:1.45;color:var(--muted);overflow-wrap:anywhere}
.jv-actions li div{display:flex;justify-content:space-between;gap:8px}
.jv-actions b{color:var(--acc);font-weight:600}
.jv-actions time{font-size:12px}
.jv-actions code{font:12px/1.4 "Cascadia Mono",Consolas,monospace;color:var(--text,#cfe)}
.jv-drawer h2{margin:0;font:600 13px/1 "Cascadia Mono",Consolas,monospace;letter-spacing:.3em;text-transform:uppercase;color:var(--acc)}
.jv-drawer label,.jv-drawer fieldset{position:relative;display:flex;flex-direction:column;gap:8px;margin:0;padding:0;border:0;font-size:14px;color:var(--muted)}
.jv-drawer legend{margin-bottom:8px}
.jv-drawer output{position:absolute;right:0;top:0;color:var(--text)}
.jv-drawer select,.jv-drawer label>input:not([type]){height:44px;padding:0 10px;border:1px solid var(--line);border-radius:10px;background:#170c0d;color:var(--text);font-family:inherit;font-size:15px}
.jv-drawer input[type=range]{accent-color:var(--acc);height:28px}
.jv-check{flex-direction:row!important;align-items:center;gap:12px!important;min-height:44px;color:var(--text)!important}
.jv-check input{width:20px;height:20px;accent-color:var(--acc)}
.jv-swatches{display:flex;flex-wrap:wrap;gap:8px}
.jv-swatches button{width:40px;height:40px;border-radius:50%;border:2px solid transparent;background:var(--sw);cursor:pointer;box-shadow:0 0 12px color-mix(in srgb,var(--sw) 50%,transparent)}
.jv-swatches button.on{border-color:#fff}
.jv-reset{height:44px;border:1px solid var(--line);border-radius:10px;background:transparent;color:var(--muted);cursor:pointer}
.jv-reset:hover{color:var(--text);border-color:var(--acc)}
.jv-model-install{display:flex;gap:8px;align-items:center}
.jv-model-install input{flex:1;min-width:0;height:44px;padding:0 10px;border:1px solid var(--line);border-radius:10px;background:#170c0d;color:var(--text);font-family:inherit;font-size:15px}
.jv-model-install button{padding:0 14px;white-space:nowrap}
.jv-key-provider{display:flex;flex-direction:column;gap:7px;padding:10px 0;border-top:1px solid var(--line)}
.jv-key-provider:first-of-type{border-top:0}
.jv-key-head,.jv-key-row,.jv-key-add{display:flex;gap:8px;align-items:center}
.jv-key-head{justify-content:space-between}
.jv-key-head strong{color:var(--text);font-weight:600}
.jv-key-row{justify-content:space-between;font-family:"Cascadia Mono",Consolas,monospace;font-size:12px;color:var(--muted)}
.jv-key-row .jv-reset,.jv-key-add .jv-reset{min-height:32px;padding:0 10px;font-size:12px}
.jv-key-add input{flex:1;min-width:0;height:36px;padding:0 9px;border:1px solid var(--line);border-radius:8px;background:#170c0d;color:var(--text);font-family:inherit;font-size:13px}
.jv-key-add button{min-height:36px!important}
.sr-only{position:absolute;width:1px;height:1px;overflow:hidden;clip:rect(0 0 0 0)}
@keyframes jv-rot{to{transform:rotate(360deg)}}
@keyframes jv-vibe{0%,100%{transform:rotate(-2deg) scale(1)}25%{transform:rotate(2deg) scale(1.035)}50%{transform:rotate(-1deg) scale(1.01)}75%{transform:rotate(1.5deg) scale(1.04)}}
@keyframes jv-blink{50%{opacity:.35}}
@keyframes jv-fade{from{opacity:0}}
@keyframes jv-slide{from{transform:translateX(30px);opacity:0}}
@media (max-width:1023px){
  .jv-stage{grid-template-columns:1fr;grid-template-rows:auto 1fr;padding:0 16px;gap:8px}
  .jv-sys{display:none}
  .jv-log{order:2;max-height:min(28vh,calc(100vh - 420px));margin:0}
  .jv-core{width:min(62vw,40vh)}
  .jv-clock{display:none}
}
@media (max-width:600px){
  .jv-top{padding:14px 16px;gap:8px}
  .jv-brand{font-size:16px;letter-spacing:.28em}
  .jv-sub{font-size:10px;letter-spacing:.14em}
  .jv-top-right{gap:6px}
  .jv-icon{width:40px;height:40px}
  .jv-bar{margin-bottom:14px}
}
@media (max-width:480px){
  .jv-top{padding:12px 12px}
  .jv-brand{font-size:13px;letter-spacing:.18em}
  .jv-sub{font-size:9px;letter-spacing:.1em;margin-top:4px}
  .jv-top-right{gap:4px}
  .jv-icon{width:36px;height:36px}
  .jv-stage{padding:0 12px}
  .jv-panel{padding:12px 14px}
}
@media (prefers-reduced-motion:reduce){
  .jv-rings g,.jv-dots,.jv-dot,.jv-vibe .jv-core{animation:none!important}
  .jv-scrim,.jv-drawer{animation:none}
}
`;
