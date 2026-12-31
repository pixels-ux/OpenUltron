import { useState, useEffect, useCallback, useMemo, useRef } from 'react';
import {
  Palette,
  Globe,
  Cpu,
  Database,
  Info,
  Check,
  Sun,
  Moon,
  Monitor,
  Download,
  Upload,
  Trash2,
  Mic,
  Key,
  Search,
  Brain,
  RefreshCw,
  Pencil,
  ShieldCheck,
  Lock,
  Unlock,
  Eye,
  EyeOff,
  Wand2,
} from 'lucide-react';
import { useAppStore, type ThemeMode } from '../lib/store';
import { deviceTimeZone, listTimeZones, resolveTimeZone, utcOffsetLabel } from '../lib/timezone';
import {
  checkHealth,
  fetchSpeechHealth,
  fetchTtsHealth,
  getMemoryStats,
  getInferenceSource,
  setInferenceSource,
  getCloudKeyStatus,
  saveCloudKey,
  getCloudKeys,
  addCloudKey,
  removeCloudKey,
  reloadCloudEngine,
  fetchToolCredentialStatus,
  saveToolCredentials,
  deleteToolCredential,
  isTauri,
  authHeaders,
  getCallAssistant,
  getCallModels,
  getLocalModels,
  preloadModel,
  getCloudStatus,
  getToolPermissions,
  setToolPermission,
  checkVaultLogins,
  backupVault,
  restoreVault,
  getLoginHistory,
  buildMemoryBackend,
  getCallRecording,
  getTodos,
  addTodo,
  completeTodo,
  deleteTodo,
  markCallHeard,
  saveCallAssistantSettings,
  testCallAssistant,
  getFullAccess,
  setFullAccess,
  setFullAccessSettings,
  updateVault,
  getVaultHealth,
  setVaultLock,
  setVaultAutoLock,
  setVaultFieldLabels,
  testSavedLogin,
  checkSavedLoginSessions,
  importVaultCsv,
  getVaultBackups,
  setVaultBackups,
  runVaultBackup,
  verifyVaultBackup,
  resetBrowserProfile,
  clearLoginHistory,
  setTemporaryPermission,
  type CloudKeyProvider,
  type InferenceSource,
  type MemoryStats,
  type CallAssistantState,
  type TodoItem,
  type CallAssistantSettings,
  type CallMessage,
  type FullAccessState,
  type CloudStatus,
  type ToolPermissionsState,
  type LoginCheckResult,
  type LoginHistoryEntry,
  type FullAccessLogin,
  type PasswordHealthEntry,
  type SessionCheckResult,
  type SavedLoginTestResult,
  type VaultBackupState,
} from '../lib/api';
import { isAutoUpdateDisabled, setAutoUpdateDisabled } from '../components/Desktop/UpdateChecker';

const CLOUD_KEY_STATUS_CHANGED = 'openjarvis-cloud-key-status-changed';

function OllamaModelList() {
  const [models, setModels] = useState<Array<{ name: string; size: number }>>([]);
  const [loadingModel, setLoadingModel] = useState('');
  const [status, setStatus] = useState<Record<string, string>>({});
  useEffect(() => {
    let active = true;
    // The browser cannot call Ollama on port 11434 directly (CSP and CORS).
    // The local server lists the models for it.
    getLocalModels()
      .then(list => { if (active) setModels(list); })
      .catch(() => { if (active) setModels([]); });
    return () => { active = false; };
  }, []);
  const load = async (name: string) => {
    setLoadingModel(name);
    setStatus(s => ({ ...s, [name]: '' }));
    try {
      await preloadModel(name);
      setStatus(s => ({ ...s, [name]: 'Loaded' }));
    } catch (e: any) {
      setStatus(s => ({ ...s, [name]: e?.message || 'Could not load' }));
    } finally {
      setLoadingModel('');
    }
  };
  if (models.length === 0) return <span className="text-xs" style={{ color: 'var(--color-text-tertiary)' }}>No models loaded</span>;
  return (
    <div className="flex flex-wrap gap-1.5">
      {models.map(m => (
        <span key={m.name} className="flex items-center gap-1.5 px-2 py-0.5 rounded text-[10px]"
          style={{ background: 'var(--color-bg-tertiary)', color: 'var(--color-text)' }}>
          <span style={{ width: 6, height: 6, borderRadius: '50%', background: 'var(--color-success)', display: 'inline-block' }} />
          {m.name}{m.size > 0 ? ` (${(m.size / 1e9).toFixed(1)} GB)` : ''}
          {status[m.name] && status[m.name] !== 'Loaded' && (
            <span style={{ color: 'var(--color-error)' }}>{status[m.name]}</span>
          )}
          <button
            type="button"
            onClick={() => void load(m.name)}
            disabled={!!loadingModel}
            className="cursor-pointer underline disabled:opacity-50"
            style={{ color: 'var(--color-accent)' }}
          >
            {loadingModel === m.name ? 'Loading...' : status[m.name] === 'Loaded' ? 'Loaded' : 'Load'}
          </button>
        </span>
      ))}
    </div>
  );
}

function ApiKeyInput({
  keyName,
  placeholder,
  toolName,
}: {
  keyName: string;
  placeholder: string;
  toolName?: string;
}) {
  const [value, setValue] = useState('');
  const [saved, setSaved] = useState(false);
  const [hasKey, setHasKey] = useState(false);
  const [error, setError] = useState('');
  const desktopKeyStorage = isTauri();
  const serverToolStorage = !desktopKeyStorage && !!toolName;
  const canManage = desktopKeyStorage || serverToolStorage;

  const refresh = useCallback(async () => {
    if (!canManage) {
      setHasKey(false);
      return;
    }
    try {
      const status = desktopKeyStorage
        ? await getCloudKeyStatus()
        : await fetchToolCredentialStatus(toolName!);
      setHasKey(!!status[keyName]);
    } catch {
      setHasKey(false);
    }
  }, [canManage, desktopKeyStorage, keyName, toolName]);

  useEffect(() => {
    void refresh();
    window.addEventListener(CLOUD_KEY_STATUS_CHANGED, refresh);
    return () => window.removeEventListener(CLOUD_KEY_STATUS_CHANGED, refresh);
  }, [refresh]);

  const save = async (v: string) => {
    const next = v.trim();
    if (!next) return;
    setError('');
    try {
      if (desktopKeyStorage) {
        await saveCloudKey(keyName, next);
      } else if (toolName) {
        await saveToolCredentials(toolName, { [keyName]: next });
      } else {
        return;
      }
      setValue('');
      setHasKey(true);
      setSaved(true);
      window.dispatchEvent(new Event(CLOUD_KEY_STATUS_CHANGED));
      setTimeout(() => setSaved(false), 2000);
    } catch (e: any) {
      setError(e?.message || 'Failed to save API key');
    }
  };

  const remove = async () => {
    setError('');
    try {
      if (desktopKeyStorage) {
        await saveCloudKey(keyName, '');
      } else if (toolName) {
        await deleteToolCredential(toolName, keyName);
      } else {
        return;
      }
      setValue('');
      setHasKey(false);
      setSaved(true);
      window.dispatchEvent(new Event(CLOUD_KEY_STATUS_CHANGED));
      setTimeout(() => setSaved(false), 2000);
    } catch (e: any) {
      setError(e?.message || 'Failed to remove API key');
    }
  };

  return (
    <div className="flex items-center gap-2">
      <input
        type="password"
        value={value}
        onChange={e => setValue(e.target.value)}
        onBlur={() => { if (value.trim()) void save(value); }}
        placeholder={hasKey ? (desktopKeyStorage ? 'Saved in secure storage' : 'Saved by local server') : placeholder}
        disabled={!canManage}
        className="w-48 px-2 py-1 rounded text-xs"
        style={{ background: 'var(--color-bg)', border: '1px solid var(--color-border)', color: 'var(--color-text)' }} />
      {hasKey && (
        <button
          onClick={() => void remove()}
          className="px-2 py-1 rounded text-[10px] cursor-pointer"
          style={{ color: 'var(--color-error)', border: '1px solid var(--color-error)' }}
        >
          Remove
        </button>
      )}
      {saved && <span className="text-[10px]" style={{ color: 'var(--color-success)' }}>Saved</span>}
      {error && <span className="text-[10px]" style={{ color: 'var(--color-error)' }}>{error}</span>}
    </div>
  );
}

function CloudKeysManager() {
  const [providers, setProviders] = useState<CloudKeyProvider[]>([]);
  const [drafts, setDrafts] = useState<Record<string, string>>({});
  const [loading, setLoading] = useState(true);
  const [busy, setBusy] = useState<string | null>(null);
  const [error, setError] = useState('');
  const [notice, setNotice] = useState('');

  const refresh = useCallback(async () => {
    try {
      const data = await getCloudKeys();
      setProviders(data.providers);
      setError('');
    } catch (e: any) {
      setError(e?.message || 'Could not read API keys');
    } finally {
      setLoading(false);
    }
  }, []);

  useEffect(() => {
    void refresh();
  }, [refresh]);

  const flash = (message: string) => {
    setNotice(message);
    setTimeout(() => setNotice(''), 2000);
  };

  const save = async (provider: string) => {
    const value = (drafts[provider] || '').trim();
    if (!value) return;
    setBusy(provider);
    setError('');
    try {
      const data = await addCloudKey(provider, value);
      setProviders(data.providers);
      setDrafts((prev) => ({ ...prev, [provider]: '' }));
      window.dispatchEvent(new Event(CLOUD_KEY_STATUS_CHANGED));
      await reloadCloudEngine();
      flash('Key added');
    } catch (e: any) {
      setError(e?.message || 'Could not add API key');
    } finally {
      setBusy(null);
    }
  };

  const remove = async (provider: string, index: number) => {
    setBusy(provider);
    setError('');
    try {
      const data = await removeCloudKey(provider, index);
      setProviders(data.providers);
      window.dispatchEvent(new Event(CLOUD_KEY_STATUS_CHANGED));
      await reloadCloudEngine();
      flash('Key removed');
    } catch (e: any) {
      setError(e?.message || 'Could not remove API key');
    } finally {
      setBusy(null);
    }
  };

  if (loading) {
    return <span className="text-xs" style={{ color: 'var(--color-text-tertiary)' }}>Loading API keys...</span>;
  }

  return (
    <div>
      <div className="text-xs mb-3" style={{ color: 'var(--color-text-tertiary)' }}>
        Add one or more keys for each provider. Keys stay on this local server.
      </div>
      {error && (
        <div className="text-xs mb-2" style={{ color: 'var(--color-error)' }}>{error}</div>
      )}
      {notice && (
        <div className="text-xs mb-2" style={{ color: 'var(--color-success)' }}>{notice}</div>
      )}
      {providers.map((provider) => {
        const isBusy = busy === provider.id;
        return (
          <div
            key={provider.id}
            className="py-3"
            style={{ borderBottom: '1px solid var(--color-border-subtle)' }}
          >
            <div className="flex items-center gap-2 mb-2">
              <span style={{
                width: 6, height: 6, borderRadius: '50%', display: 'inline-block',
                background: provider.count > 0 ? 'var(--color-success)' : 'var(--color-text-tertiary)',
              }} />
              <span className="text-sm" style={{ color: 'var(--color-text)' }}>{provider.label}</span>
              <span className="text-[10px] px-1.5 py-0.5 rounded-full"
                style={{ background: 'var(--color-bg-tertiary)', color: 'var(--color-text-tertiary)' }}>
                {provider.count} {provider.count === 1 ? 'key' : 'keys'}
              </span>
            </div>

            {provider.keys.length > 0 && (
              <div className="flex flex-wrap gap-1.5 mb-2">
                {provider.keys.map((entry) => (
                  <span
                    key={`${provider.id}-${entry.index}`}
                    className="flex items-center gap-1 px-2 py-1 rounded-md text-[11px] font-mono"
                    style={{ background: 'var(--color-bg-secondary)', color: 'var(--color-text-secondary)', border: '1px solid var(--color-border)' }}
                  >
                    ••••{entry.last4}
                    <button
                      type="button"
                      onClick={() => void remove(provider.id, entry.index)}
                      disabled={isBusy}
                      title="Remove this key"
                      className="cursor-pointer"
                      style={{ color: 'var(--color-error)', opacity: isBusy ? 0.5 : 1 }}
                    >
                      <Trash2 size={10} />
                    </button>
                  </span>
                ))}
              </div>
            )}

            <div className="flex items-center gap-1.5">
              <div className="flex-1 flex items-center rounded-lg"
                style={{ background: 'var(--color-bg-secondary)', border: '1px solid var(--color-border)' }}>
                <Key size={12} className="ml-2.5 shrink-0" style={{ color: 'var(--color-text-tertiary)' }} />
                <input
                  type="password"
                  value={drafts[provider.id] || ''}
                  onChange={(e) => setDrafts((prev) => ({ ...prev, [provider.id]: e.target.value }))}
                  onKeyDown={(e) => {
                    if (e.key === 'Enter') {
                      e.preventDefault();
                      void save(provider.id);
                    }
                  }}
                  placeholder={provider.count > 0 ? 'Add another key' : 'Paste API key'}
                  disabled={isBusy}
                  className="flex-1 text-xs px-2 py-1.5 bg-transparent outline-none font-mono"
                  style={{ color: 'var(--color-text)' }}
                  autoComplete="off"
                />
              </div>
              <button
                type="button"
                onClick={() => void save(provider.id)}
                disabled={isBusy || !(drafts[provider.id] || '').trim()}
                className="px-2.5 py-1.5 rounded-lg text-[11px] cursor-pointer"
                style={{
                  background: 'var(--color-bg-tertiary)',
                  color: 'var(--color-text)',
                  border: '1px solid var(--color-border)',
                  opacity: isBusy || !(drafts[provider.id] || '').trim() ? 0.5 : 1,
                }}
              >
                {isBusy ? 'Saving' : 'Add'}
              </button>
            </div>
          </div>
        );
      })}
    </div>
  );
}

function Section({ title, children }: { title: string; children: React.ReactNode }) {
  return (
    <div
      className="rounded-xl p-5"
      style={{ background: 'var(--color-surface)', border: '1px solid var(--color-border)' }}
    >
      <h3 className="text-sm font-semibold mb-4" style={{ color: 'var(--color-text)' }}>
        {title}
      </h3>
      {children}
    </div>
  );
}

function SettingRow({ label, description, children }: { label: string; description?: string; children: React.ReactNode }) {
  return (
    <div className="flex items-center justify-between py-3" style={{ borderBottom: '1px solid var(--color-border-subtle)' }}>
      <div className="min-w-0">
        <div className="text-sm" style={{ color: 'var(--color-text)' }}>{label}</div>
        {description && (
          <div className="text-xs mt-0.5 break-words" style={{ color: 'var(--color-text-tertiary)' }}>{description}</div>
        )}
      </div>
      <div>{children}</div>
    </div>
  );
}

function formatCallTime(at: string): string {
  const d = new Date(at);
  return Number.isNaN(d.getTime()) ? at : d.toLocaleString();
}

function FullAccessSection() {
  const [state, setState] = useState<FullAccessState | null>(null);
  const [error, setError] = useState('');
  const [busy, setBusy] = useState('');
  const [sure, setSure] = useState(false);
  const [pwName, setPwName] = useState('');
  const [pwUsername, setPwUsername] = useState('');
  const [pwSite, setPwSite] = useState('');
  const [pwValue, setPwValue] = useState('');
  const [perms, setPerms] = useState<ToolPermissionsState | null>(null);
  const [history, setHistory] = useState<LoginHistoryEntry[]>([]);
  const [checkResults, setCheckResults] = useState<LoginCheckResult[]>([]);
  const [checking, setChecking] = useState(false);
  const [backupPass, setBackupPass] = useState('');
  const [restorePass, setRestorePass] = useState('');
  const [vaultMsg, setVaultMsg] = useState('');
  const restoreRef = useRef<HTMLInputElement | null>(null);
  const csvRef = useRef<HTMLInputElement | null>(null);
  const [showPw, setShowPw] = useState(false);
  const [showEditPw, setShowEditPw] = useState(false);
  const [editing, setEditing] = useState('');
  const [editUsername, setEditUsername] = useState('');
  const [editSite, setEditSite] = useState('');
  const [editPassword, setEditPassword] = useState('');
  const [editUserField, setEditUserField] = useState('');
  const [editPassField, setEditPassField] = useState('');
  const [editNextButton, setEditNextButton] = useState('');
  const [testResult, setTestResult] = useState<(SavedLoginTestResult & { name: string }) | null>(null);
  const [health, setHealth] = useState<{ checked: number; entries: PasswordHealthEntry[] } | null>(null);
  const [healthBusy, setHealthBusy] = useState(false);
  const [lockDraft, setLockDraft] = useState('15');
  const [autoLockDraft, setAutoLockDraft] = useState('15');
  const [alwaysAskDraft, setAlwaysAskDraft] = useState('');
  const [sessionResults, setSessionResults] = useState<SessionCheckResult[]>([]);
  const [sessionBusy, setSessionBusy] = useState(false);
  const [backups, setBackups] = useState<VaultBackupState | null>(null);
  const [backupInterval, setBackupInterval] = useState('7');

  const load = useCallback(async () => {
    try {
      const [st, tp, hist, bk] = await Promise.all([
        getFullAccess(),
        getToolPermissions().catch(() => null),
        getLoginHistory(20).catch(() => []),
        getVaultBackups().catch(() => null),
      ]);
      setState(st);
      if (tp) setPerms(tp);
      setHistory(hist);
      if (bk) {
        setBackups(bk);
        setBackupInterval(String(bk.interval_days || 7));
      }
      setLockDraft(String(st.vault_lock_auto_minutes ?? 15));
      setAutoLockDraft(String(st.auto_lock_minutes ?? 15));
      setAlwaysAskDraft((st.always_ask_sites || []).join(', '));
      setError('');
    } catch (e: any) {
      setError(e?.message || 'Could not load Full access mode');
    }
  }, []);

  useEffect(() => {
    void load();
  }, [load]);

  const toggle = async (enabled: boolean) => {
    setBusy('toggle');
    setError('');
    try {
      setState(await setFullAccess(enabled, enabled && sure));
      if (!enabled) setSure(false);
    } catch (e: any) {
      setError(e?.message || 'Could not change Full access mode');
    } finally {
      setBusy('');
    }
  };

  const addPassword = async () => {
    const name = pwName.trim();
    if (!name || !pwValue) return;
    setBusy('vault');
    setError('');
    try {
      setState(await updateVault({
        action: 'set',
        name,
        value: pwValue,
        username: pwUsername.trim(),
        site: pwSite.trim(),
      }));
      setPwName('');
      setPwUsername('');
      setPwSite('');
      setPwValue('');
      setCheckResults([]);
    } catch (e: any) {
      setError(e?.message || 'Could not save the password');
    } finally {
      setBusy('');
    }
  };

  const removePassword = async (name: string) => {
    setBusy(`vault:${name}`);
    setError('');
    try {
      setState(await updateVault({ action: 'remove', name }));
      setCheckResults((prev) => prev.filter((r) => r.name !== name));
    } catch (e: any) {
      setError(e?.message || 'Could not remove the password');
    } finally {
      setBusy('');
    }
  };

  const pwStrength = (value: string): string => {
    if (!value) return '';
    let kinds = 0;
    if (/[a-z]/.test(value)) kinds += 1;
    if (/[A-Z]/.test(value)) kinds += 1;
    if (/[0-9]/.test(value)) kinds += 1;
    if (/[^A-Za-z0-9]/.test(value)) kinds += 1;
    if (value.length < 8 || kinds < 2) return 'Weak';
    if (value.length >= 16 && kinds >= 3) return 'Strong';
    return 'Good';
  };

  const newStrongPassword = (): string => {
    const sets = ['abcdefghijkmnopqrstuvwxyz', 'ABCDEFGHJKLMNPQRSTUVWXYZ', '23456789', '!@#$%^&*()-_=+'];
    const all = sets.join('');
    const bytes = new Uint32Array(18);
    crypto.getRandomValues(bytes);
    const chars = sets.map((set, i) => set[bytes[i] % set.length]);
    for (let i = sets.length; i < 18; i += 1) chars.push(all[bytes[i] % all.length]);
    for (let i = chars.length - 1; i > 0; i -= 1) {
      const j = bytes[i] % (i + 1);
      [chars[i], chars[j]] = [chars[j], chars[i]];
    }
    return chars.join('');
  };

  const generatePassword = () => {
    setPwValue(newStrongPassword());
    setShowPw(true);
  };

  const generateEditPassword = () => {
    setEditPassword(newStrongPassword());
    setShowEditPw(true);
  };

  const startEdit = (entry: FullAccessLogin) => {
    setEditing(entry.name);
    setEditUsername(entry.username || '');
    setEditSite(entry.site || '');
    setEditPassword('');
    setShowEditPw(false);
    setEditUserField(entry.field_labels?.username_field || '');
    setEditPassField(entry.field_labels?.password_field || '');
    setEditNextButton(entry.field_labels?.next_button || '');
    setTestResult(null);
  };

  const saveEdit = async () => {
    if (!editing) return;
    setBusy('edit');
    setError('');
    try {
      await updateVault({
        action: 'update',
        name: editing,
        username: editUsername.trim(),
        site: editSite.trim(),
        value: editPassword,
      });
      setState(await setVaultFieldLabels({
        name: editing,
        site: editSite.trim(),
        username_field: editUserField.trim(),
        password_field: editPassField.trim(),
        next_button: editNextButton.trim(),
      }));
      setVaultMsg(`Saved ${editing}.`);
      setEditing('');
      setEditPassword('');
      setHealth(null);
    } catch (e: any) {
      setError(e?.message || 'Could not save the saved login');
    } finally {
      setBusy('');
    }
  };

  const runTestLogin = async (name: string) => {
    setBusy(`test:${name}`);
    setError('');
    setVaultMsg('');
    try {
      const result = await testSavedLogin(name);
      setTestResult({ ...result, name });
      setHistory(await getLoginHistory(20).catch(() => []));
    } catch (e: any) {
      setError(e?.message || 'Could not test the saved login');
    } finally {
      setBusy('');
    }
  };

  const runHealthCheck = async () => {
    setHealthBusy(true);
    setError('');
    try {
      setHealth(await getVaultHealth());
    } catch (e: any) {
      setError(e?.message || 'Could not check password health');
    } finally {
      setHealthBusy(false);
    }
  };

  const toggleVaultLock = async () => {
    setBusy('lock');
    setError('');
    try {
      setState(await setVaultLock(!state?.vault_locked));
      setVaultMsg(state?.vault_locked ? 'Unlocked the vault.' : 'Locked the vault.');
    } catch (e: any) {
      setError(e?.message || 'Could not change the vault lock');
    } finally {
      setBusy('');
    }
  };

  const saveLockMinutes = async () => {
    setBusy('lock-min');
    setError('');
    try {
      setState(await setVaultAutoLock(Number(lockDraft) || 0));
      setVaultMsg('Saved the vault auto-lock time.');
    } catch (e: any) {
      setError(e?.message || 'Could not save the vault auto-lock time');
    } finally {
      setBusy('');
    }
  };

  const saveFullAccessSettings = async () => {
    setBusy('fa-settings');
    setError('');
    try {
      setState(await setFullAccessSettings({
        auto_lock_minutes: Number(autoLockDraft) || 0,
        always_ask_sites: alwaysAskDraft.split(',').map((s) => s.trim()).filter(Boolean),
      }));
      setVaultMsg('Saved Full access settings.');
    } catch (e: any) {
      setError(e?.message || 'Could not save Full access settings');
    } finally {
      setBusy('');
    }
  };

  const runSessionCheck = async () => {
    setSessionBusy(true);
    setError('');
    try {
      setSessionResults(await checkSavedLoginSessions());
      setHistory(await getLoginHistory(20).catch(() => []));
    } catch (e: any) {
      setError(e?.message || 'Could not check sign-in state');
    } finally {
      setSessionBusy(false);
    }
  };

  const importCsvFile = async (file: File) => {
    setBusy('csv');
    setError('');
    setVaultMsg('');
    try {
      const text = await file.text();
      const next = await importVaultCsv(text);
      setState(next);
      setVaultMsg(`Imported ${next.imported} login${next.imported === 1 ? '' : 's'}${next.skipped ? ` and skipped ${next.skipped}` : ''}.`);
      setCheckResults([]);
      setHealth(null);
    } catch (e: any) {
      setError(e?.message || 'Could not import the CSV file');
    } finally {
      setBusy('');
      if (csvRef.current) csvRef.current.value = '';
    }
  };

  const saveBackupSchedule = async (enabled: boolean) => {
    setBusy('backup-sched');
    setError('');
    setVaultMsg('');
    try {
      const next = await setVaultBackups({ enabled, interval_days: Number(backupInterval) || 7 });
      setBackups(next);
      setVaultMsg(enabled ? 'Scheduled encrypted backups are on.' : 'Scheduled encrypted backups are off.');
    } catch (e: any) {
      setError(e?.message || 'Could not save the backup schedule');
    } finally {
      setBusy('');
    }
  };

  const backupNow = async () => {
    setBusy('backup-now');
    setError('');
    setVaultMsg('');
    try {
      const next = await runVaultBackup();
      setBackups(next);
      setVaultMsg(next.last_result || 'Backup finished.');
    } catch (e: any) {
      setError(e?.message || 'Could not make the backup');
    } finally {
      setBusy('');
    }
  };

  const testBackupRestore = async () => {
    setBusy('backup-test');
    setError('');
    setVaultMsg('');
    try {
      const next = await verifyVaultBackup();
      setBackups(next);
      setVaultMsg(next.last_result || 'Restore test finished.');
    } catch (e: any) {
      setError(e?.message || 'Could not test the backup');
    } finally {
      setBusy('');
    }
  };

  const resetBrowser = async () => {
    if (!window.confirm('Reset the Ultron browser profile? This signs out of sites in the Ultron browser. Saved logins stay in the vault.')) return;
    setBusy('browser-reset');
    setError('');
    setVaultMsg('');
    try {
      setVaultMsg(await resetBrowserProfile());
    } catch (e: any) {
      setError(e?.message || 'Could not reset the browser profile');
    } finally {
      setBusy('');
    }
  };

  const clearHistory = async () => {
    setBusy('history');
    setError('');
    try {
      await clearLoginHistory();
      setHistory([]);
      setVaultMsg('Cleared login history.');
    } catch (e: any) {
      setError(e?.message || 'Could not clear login history');
    } finally {
      setBusy('');
    }
  };

  const allowTemporaryLogins = async () => {
    setBusy('perm:passwords');
    setError('');
    try {
      setPerms(await setTemporaryPermission('passwords', 15));
    } catch (e: any) {
      setError(e?.message || 'Could not allow saved logins for 15 minutes');
    } finally {
      setBusy('');
    }
  };

  const togglePermission = async (key: string, value: boolean) => {
    setBusy(`perm:${key}`);
    setError('');
    try {
      setPerms(await setToolPermission(key, value));
    } catch (e: any) {
      setError(e?.message || 'Could not save the tool permission');
    } finally {
      setBusy('');
    }
  };

  const runCheck = async () => {
    setChecking(true);
    setError('');
    setVaultMsg('');
    try {
      setCheckResults(await checkVaultLogins());
      setHistory(await getLoginHistory(20).catch(() => []));
    } catch (e: any) {
      setError(e?.message || 'Could not check saved logins');
    } finally {
      setChecking(false);
    }
  };

  const makeBackup = async () => {
    if (backupPass.length < 8) {
      setError('Use a backup passphrase of at least 8 characters.');
      return;
    }
    setBusy('backup');
    setError('');
    setVaultMsg('');
    try {
      const b64 = await backupVault(backupPass);
      const bin = atob(b64);
      const bytes = new Uint8Array(bin.length);
      for (let i = 0; i < bin.length; i += 1) bytes[i] = bin.charCodeAt(i);
      const url = URL.createObjectURL(new Blob([bytes], { type: 'application/octet-stream' }));
      const a = document.createElement('a');
      a.href = url;
      a.download = 'ultron-vault-backup.uvault';
      a.click();
      URL.revokeObjectURL(url);
      setBackupPass('');
      setVaultMsg('Backup file saved. Keep the passphrase safe; it cannot be recovered.');
    } catch (e: any) {
      setError(e?.message || 'Could not make the backup');
    } finally {
      setBusy('');
    }
  };

  const restoreFile = async (file: File) => {
    setBusy('restore');
    setError('');
    setVaultMsg('');
    try {
      const bytes = new Uint8Array(await file.arrayBuffer());
      let binary = '';
      for (let i = 0; i < bytes.length; i += 1) binary += String.fromCharCode(bytes[i]);
      const res = await restoreVault(btoa(binary), restorePass);
      const { restored, ...next } = res;
      setState(next);
      setRestorePass('');
      setVaultMsg(`Restored ${restored} login${restored === 1 ? '' : 's'}.`);
      setHistory(await getLoginHistory(20).catch(() => []));
      setCheckResults([]);
    } catch (e: any) {
      setError(e?.message || 'Could not restore the vault');
    } finally {
      setBusy('');
      if (restoreRef.current) restoreRef.current.value = '';
    }
  };

  const enabled = !!state?.enabled;
  const inputCls = 'text-xs px-2 py-1.5 rounded-lg outline-none';
  const inputStyle: React.CSSProperties = {
    background: 'var(--color-bg-secondary)',
    color: 'var(--color-text)',
    border: '1px solid var(--color-border)',
  };
  const btnCls = 'px-2.5 py-1.5 rounded-lg text-[11px] cursor-pointer disabled:opacity-50';
  const btnStyle: React.CSSProperties = {
    background: 'var(--color-bg-tertiary)',
    color: 'var(--color-text)',
    border: '1px solid var(--color-border)',
  };

  return (
    <>
      {error && (
        <div className="text-xs mb-2" style={{ color: 'var(--color-error)' }}>{error}</div>
      )}
      <div
        className="rounded-lg p-3 mb-3 text-xs"
        style={{
          background: 'var(--color-bg-secondary)',
          border: `1px solid ${enabled ? 'var(--color-error)' : 'var(--color-border)'}`,
        }}
      >
        <div
          className="font-medium mb-1"
          style={{ color: enabled ? 'var(--color-error)' : 'var(--color-text)' }}
        >
          {enabled ? 'Full access mode is ON' : 'Full access mode is OFF'}
        </div>
        <div className="mb-1.5" style={{ color: 'var(--color-text-secondary)' }}>
          With Full access mode on, Ultron can do all of this on this laptop without asking:
        </div>
        <ul className="list-disc pl-5 space-y-1" style={{ color: 'var(--color-text-secondary)' }}>
          {(state?.warnings || []).map((w) => (
            <li key={w}>{w}</li>
          ))}
        </ul>
      </div>
      {enabled ? (
        <SettingRow
          label="Turn off Full access mode"
          description="Risky actions ask you first again, and shell and password tools stop."
        >
          <button
            type="button"
            onClick={() => void toggle(false)}
            disabled={busy === 'toggle'}
            className={btnCls}
            style={btnStyle}
          >
            {busy === 'toggle' ? 'Turning off...' : 'Turn off'}
          </button>
        </SettingRow>
      ) : (
        <SettingRow
          label="Enable Full access mode"
          description="Read the warning list above before you turn this on."
        >
          <div className="flex flex-col items-end gap-1.5">
            <label
              className="flex items-center gap-1.5 text-xs cursor-pointer"
              style={{ color: 'var(--color-text-secondary)' }}
            >
              <input
                type="checkbox"
                checked={sure}
                onChange={(e) => setSure(e.target.checked)}
              />
              I read the warnings and I understand
            </label>
            <button
              type="button"
              onClick={() => void toggle(true)}
              disabled={!state || !sure || busy === 'toggle'}
              className={btnCls}
              style={{ ...btnStyle, color: 'var(--color-error)' }}
            >
              {busy === 'toggle' ? 'Turning on...' : 'Turn on Full access mode'}
            </button>
          </div>
        </SettingRow>
      )}
      <SettingRow
        label="Full access auto-lock"
        description="Turn Full access mode off after this many idle minutes. Use 0 to never auto-lock."
      >
        <div className="flex items-center gap-1.5">
          <input
            aria-label="Full access auto-lock minutes"
            type="number"
            min={0}
            max={1440}
            value={autoLockDraft}
            onChange={(e) => setAutoLockDraft(e.target.value)}
            className={`${inputCls} w-20`}
            style={inputStyle}
          />
          <button
            type="button"
            className={btnCls}
            style={btnStyle}
            disabled={busy === 'fa-settings'}
            onClick={() => void saveFullAccessSettings()}
          >
            Save
          </button>
        </div>
      </SettingRow>
      <SettingRow
        label="Always-ask sites"
        description="Banks and these sites still ask for your yes before filling a saved login, even in Full access mode. Separate with commas."
      >
        <div className="flex items-center gap-1.5">
          <input
            aria-label="Always-ask sites"
            value={alwaysAskDraft}
            onChange={(e) => setAlwaysAskDraft(e.target.value)}
            placeholder="mybank.com, work-bank.com"
            className={`${inputCls} w-56`}
            style={inputStyle}
            autoComplete="off"
          />
          <button
            type="button"
            className={btnCls}
            style={btnStyle}
            disabled={busy === 'fa-settings'}
            onClick={() => void saveFullAccessSettings()}
          >
            Save
          </button>
        </div>
      </SettingRow>
      <div className="py-3" style={{ borderBottom: '1px solid var(--color-border-subtle)' }}>
        <div className="text-sm" style={{ color: 'var(--color-text)' }}>Saved logins</div>
        <div className="text-xs mt-0.5 mb-2" style={{ color: 'var(--color-text-tertiary)' }}>
          Stored encrypted on this PC in Ultron's vault. Add the email or username and password for each account, like Gmail, Outlook or any website. Ultron fills them when Full access mode or the saved-logins permission is on.
        </div>
        {state && !state.vault_ready && (
          <div className="text-xs mb-2" style={{ color: 'var(--color-error)' }}>
            The vault needs the cryptography package. Install it with: uv sync --extra security-signing
          </div>
        )}
        {state && (
          <div className="flex flex-wrap items-center gap-1.5 mb-2 text-[11px]">
            <span
              className="px-2 py-1 rounded-md"
              style={{
                background: 'var(--color-bg-secondary)',
                color: state.vault_locked ? 'var(--color-error)' : 'var(--color-success)',
                border: '1px solid var(--color-border)',
              }}
            >
              {state.vault_locked ? `Vault locked${state.vault_lock_reason ? ` (${state.vault_lock_reason})` : ''}` : 'Vault unlocked'}
            </span>
            <button
              type="button"
              className={btnCls}
              style={btnStyle}
              disabled={busy === 'lock'}
              onClick={() => void toggleVaultLock()}
            >
              {state.vault_locked ? <Unlock size={10} className="inline mr-1" /> : <Lock size={10} className="inline mr-1" />}
              {state.vault_locked ? 'Unlock vault' : 'Lock vault'}
            </button>
            <label className="flex items-center gap-1" style={{ color: 'var(--color-text-secondary)' }}>
              Auto-lock (min)
              <input
                aria-label="Vault auto-lock minutes"
                type="number"
                min={0}
                max={1440}
                value={lockDraft}
                onChange={(e) => setLockDraft(e.target.value)}
                className={`${inputCls} w-16`}
                style={inputStyle}
              />
            </label>
            <button
              type="button"
              className={btnCls}
              style={btnStyle}
              disabled={busy === 'lock-min'}
              onClick={() => void saveLockMinutes()}
            >
              Save
            </button>
          </div>
        )}
        <div className="text-[11px] mb-2" style={{ color: 'var(--color-text-tertiary)' }}>
          For more than one account on the same site, add each with a different name, like "gmail work" and "gmail personal". CSV import reads Chrome, Apple Passwords or general CSV files on this PC only.
        </div>
        {editing && (
          <div className="rounded-lg p-2.5 mb-2 space-y-1.5" style={{ background: 'var(--color-bg-secondary)', border: '1px solid var(--color-border)' }}>
            <div className="text-xs" style={{ color: 'var(--color-text)' }}>Edit saved login: {editing}</div>
            <div className="flex flex-wrap gap-1.5">
              <input
                aria-label="Edit email or username"
                value={editUsername}
                onChange={(e) => setEditUsername(e.target.value)}
                placeholder="you@example.com"
                className={`${inputCls} w-48`}
                style={inputStyle}
                autoComplete="off"
              />
              <input
                aria-label="Edit site address"
                value={editSite}
                onChange={(e) => setEditSite(e.target.value)}
                placeholder="https://example.com"
                className={`${inputCls} w-44`}
                style={inputStyle}
                autoComplete="off"
              />
              <input
                aria-label="New password"
                type={showEditPw ? 'text' : 'password'}
                value={editPassword}
                onChange={(e) => setEditPassword(e.target.value)}
                placeholder="New password (leave empty to keep)"
                className={`${inputCls} w-56`}
                style={inputStyle}
                autoComplete="new-password"
              />
              <button
                type="button"
                className={btnCls}
                style={btnStyle}
                onClick={() => setShowEditPw((v) => !v)}
                title={showEditPw ? 'Hide password' : 'Show password'}
              >
                {showEditPw ? <EyeOff size={11} /> : <Eye size={11} />}
              </button>
              <button
                type="button"
                className={btnCls}
                style={btnStyle}
                onClick={generateEditPassword}
                title="Generate a strong password"
              >
                <Wand2 size={11} className="inline mr-1" />Generate
              </button>
              {editPassword && (
                <span
                  className="text-[11px]"
                  style={{
                    color: pwStrength(editPassword) === 'Weak'
                      ? 'var(--color-error)'
                      : pwStrength(editPassword) === 'Strong'
                        ? 'var(--color-success)'
                        : 'var(--color-text-secondary)',
                  }}
                >
                  {pwStrength(editPassword)}
                </span>
              )}
            </div>
            <div className="flex flex-wrap gap-1.5">
              <input
                aria-label="Username field label"
                value={editUserField}
                onChange={(e) => setEditUserField(e.target.value)}
                placeholder="Email field label (optional)"
                className={`${inputCls} w-44`}
                style={inputStyle}
                autoComplete="off"
              />
              <input
                aria-label="Password field label"
                value={editPassField}
                onChange={(e) => setEditPassField(e.target.value)}
                placeholder="Password field label (optional)"
                className={`${inputCls} w-44`}
                style={inputStyle}
                autoComplete="off"
              />
              <input
                aria-label="Next button label"
                value={editNextButton}
                onChange={(e) => setEditNextButton(e.target.value)}
                placeholder="Next button label (optional)"
                className={`${inputCls} w-44`}
                style={inputStyle}
                autoComplete="off"
              />
            </div>
            <div className="flex gap-1.5">
              <button type="button" className={btnCls} style={btnStyle} disabled={busy === 'edit'} onClick={() => void saveEdit()}>
                {busy === 'edit' ? 'Saving' : 'Save changes'}
              </button>
              <button type="button" className={btnCls} style={btnStyle} onClick={() => setEditing('')}>Cancel</button>
            </div>
          </div>
        )}
        {!!state?.vault_entries?.length && (
          <div className="flex flex-wrap gap-1.5 mb-2">
            {state.vault_entries.map((entry) => (
              <span
                key={entry.name}
                className="flex items-center gap-1 px-2 py-1 rounded-md text-[11px]"
                style={{ background: 'var(--color-bg-secondary)', color: 'var(--color-text-secondary)', border: '1px solid var(--color-border)' }}
                title={entry.username || entry.name}
              >
                <span className="flex flex-col leading-tight">
                  <span>{entry.name}</span>
                  {entry.username && (
                    <span className="text-[10px]" style={{ color: 'var(--color-text-tertiary)' }}>
                      {entry.username}
                    </span>
                  )}
                  {entry.site && (
                    <span className="text-[10px]" style={{ color: 'var(--color-text-tertiary)' }}>
                      {entry.site.replace(/^https?:\/\//, '')}
                    </span>
                  )}
                </span>
                <button
                  type="button"
                  onClick={() => startEdit(entry)}
                  title={`Edit ${entry.name}`}
                  className="cursor-pointer"
                  style={{ color: 'var(--color-text-secondary)' }}
                >
                  <Pencil size={10} />
                </button>
                <button
                  type="button"
                  onClick={() => void runTestLogin(entry.name)}
                  disabled={busy === `test:${entry.name}`}
                  title={`Test login for ${entry.name}`}
                  className="cursor-pointer disabled:opacity-50"
                  style={{ color: 'var(--color-text-secondary)' }}
                >
                  <RefreshCw size={10} className={busy === `test:${entry.name}` ? 'animate-spin' : ''} />
                </button>
                <button
                  type="button"
                  onClick={() => void removePassword(entry.name)}
                  disabled={busy === `vault:${entry.name}`}
                  title={`Remove ${entry.name}`}
                  className="cursor-pointer"
                  style={{ color: 'var(--color-error)' }}
                >
                  <Trash2 size={10} />
                </button>
              </span>
            ))}
          </div>
        )}
        {state?.vault_entries?.some((e) => e.login_steps?.length) && (
          <div className="mb-2 space-y-1">
            {state.vault_entries
              .filter((e) => e.login_steps?.length)
              .map((e) => (
                <details
                  key={`steps-${e.name}`}
                  className="text-[11px]"
                  style={{ color: 'var(--color-text-secondary)' }}
                >
                  <summary className="cursor-pointer">
                    Login steps for {e.name}{e.recipe ? ` · ${e.recipe}` : ''}
                  </summary>
                  <ol className="list-decimal pl-4 mt-1 space-y-0.5">
                    {(e.login_steps || []).map((step) => (
                      <li key={step}>{step}</li>
                    ))}
                  </ol>
                </details>
              ))}
          </div>
        )}
        <div className="flex flex-wrap items-center gap-1.5">
          <input
            aria-label="Password name"
            value={pwName}
            onChange={(e) => setPwName(e.target.value)}
            placeholder="gmail"
            className={`${inputCls} w-36`}
            style={inputStyle}
            autoComplete="off"
          />
          <input
            aria-label="Email or username"
            value={pwUsername}
            onChange={(e) => setPwUsername(e.target.value)}
            placeholder="you@example.com"
            className={`${inputCls} w-48`}
            style={inputStyle}
            autoComplete="off"
          />
          <input
            aria-label="Site address"
            value={pwSite}
            onChange={(e) => setPwSite(e.target.value)}
            placeholder="https://example.com"
            className={`${inputCls} w-44`}
            style={inputStyle}
            autoComplete="off"
          />
          <input
            aria-label="Password value"
            type={showPw ? 'text' : 'password'}
            value={pwValue}
            onChange={(e) => setPwValue(e.target.value)}
            placeholder="password"
            className={`${inputCls} w-48`}
            style={inputStyle}
            autoComplete="new-password"
          />
          <button
            type="button"
            className={btnCls}
            style={btnStyle}
            onClick={() => setShowPw((v) => !v)}
            title={showPw ? 'Hide password' : 'Show password'}
          >
            {showPw ? <EyeOff size={11} /> : <Eye size={11} />}
          </button>
          <button
            type="button"
            className={btnCls}
            style={btnStyle}
            onClick={generatePassword}
            title="Generate a strong password"
          >
            <Wand2 size={11} className="inline mr-1" />Generate
          </button>
          {pwValue && (
            <span
              className="text-[11px]"
              style={{
                color: pwStrength(pwValue) === 'Weak'
                  ? 'var(--color-error)'
                  : pwStrength(pwValue) === 'Strong'
                    ? 'var(--color-success)'
                    : 'var(--color-text-secondary)',
              }}
            >
              {pwStrength(pwValue)}
            </span>
          )}
          <button
            type="button"
            className={btnCls}
            style={btnStyle}
            disabled={busy === 'vault' || !pwName.trim() || !pwValue}
            onClick={() => void addPassword()}
          >
            {busy === 'vault' ? 'Saving' : 'Add login'}
          </button>
          <button
            type="button"
            className={btnCls}
            style={btnStyle}
            disabled={checking || !state?.vault_entries?.length}
            onClick={() => void runCheck()}
          >
            {checking ? 'Checking...' : 'Check saved logins'}
          </button>
          <button
            type="button"
            className={btnCls}
            style={btnStyle}
            disabled={healthBusy || !state?.vault_entries?.length}
            onClick={() => void runHealthCheck()}
          >
            <ShieldCheck size={11} className="inline mr-1" />
            {healthBusy ? 'Checking...' : 'Password health'}
          </button>
          <button
            type="button"
            className={btnCls}
            style={btnStyle}
            disabled={sessionBusy || !state?.vault_entries?.length}
            onClick={() => void runSessionCheck()}
          >
            {sessionBusy ? 'Checking...' : 'Check sign-in state'}
          </button>
          <input
            ref={csvRef}
            type="file"
            accept=".csv,text/csv"
            aria-label="Import CSV file"
            style={{ display: 'none' }}
            onChange={(e) => {
              const file = e.target.files?.[0];
              if (file) void importCsvFile(file);
            }}
          />
          <button
            type="button"
            className={btnCls}
            style={btnStyle}
            disabled={busy === 'csv' || !state?.vault_ready}
            onClick={() => csvRef.current?.click()}
          >
            <Upload size={11} className="inline mr-1" />
            {busy === 'csv' ? 'Importing...' : 'Import CSV'}
          </button>
        </div>
        {testResult && (
          <div className="mt-2 text-[11px] rounded-md px-2 py-1.5" style={{ background: 'var(--color-bg-secondary)', border: '1px solid var(--color-border)' }}>
            <span className="font-medium">{testResult.name}</span>
            {' · '}{testResult.result}{' · '}{formatCallTime(testResult.at)}
            <div style={{ color: 'var(--color-text-secondary)' }}>{testResult.reply}</div>
          </div>
        )}
        {!!sessionResults.length && (
          <div className="mt-2 space-y-1.5">
            {sessionResults.map((r) => (
              <div key={`session-${r.name}`} className="text-[11px] rounded-md px-2 py-1.5" style={{ background: 'var(--color-bg-secondary)', border: `1px solid ${r.status === 'signed_in' ? 'var(--color-border)' : 'var(--color-error)'}` }}>
                <span className="font-medium">{r.name}</span>{' · '}
                <span style={{ color: r.status === 'signed_in' ? 'var(--color-success)' : r.status === 'sign_in_needed' || r.status === 'error' ? 'var(--color-error)' : 'var(--color-text-secondary)' }}>
                  {r.status === 'signed_in' ? 'Signed in' : r.status === 'sign_in_needed' ? 'Sign-in needed' : r.status === 'waiting' ? 'Waiting for the sign-in window' : r.status === 'error' ? 'Error' : 'Not confirmed'}
                </span>
                {r.detail && <div style={{ color: 'var(--color-text-tertiary)' }}>{r.detail}</div>}
              </div>
            ))}
          </div>
        )}
        {health && (
          <div className="mt-2 space-y-1.5">
            <div className="text-[11px]" style={{ color: 'var(--color-text-secondary)' }}>
              Checked {health.checked} saved login{health.checked === 1 ? '' : 's'}.
            </div>
            {health.entries.length === 0 ? (
              <div className="text-[11px]" style={{ color: 'var(--color-success)' }}>No weak, reused or old passwords found.</div>
            ) : health.entries.map((h) => (
              <div key={`health-${h.name}`} className="text-[11px] rounded-md px-2 py-1.5" style={{ background: 'var(--color-bg-secondary)', border: '1px solid var(--color-error)' }}>
                <span className="font-medium">{h.name}</span>
                {h.username ? ` · ${h.username}` : ''} · {h.strength} · {h.issues.join(', ')}
              </div>
            ))}
          </div>
        )}
        {!!checkResults.length && (
          <div className="mt-2 space-y-1.5">
            {checkResults.map((r) => (
              <div key={r.name} className="text-[11px] rounded-md px-2 py-1.5" style={{ background: 'var(--color-bg-secondary)', border: `1px solid ${r.status === 'ok' ? 'var(--color-border)' : 'var(--color-error)'}` }}>
                <span className="font-medium">{r.name}</span>
                {' · '}
                <span style={{ color: r.status === 'ok' ? 'var(--color-success)' : 'var(--color-error)' }}>
                  {r.status === 'ok' ? 'Saved details look complete' : r.issues}
                </span>
                {r.recipe && <span style={{ color: 'var(--color-text-tertiary)' }}> · {r.recipe}</span>}
                {!!r.steps.length && (
                  <details className="mt-1">
                    <summary className="cursor-pointer" style={{ color: 'var(--color-text-secondary)' }}>Login steps</summary>
                    <ol className="list-decimal pl-4 mt-1 space-y-0.5" style={{ color: 'var(--color-text-secondary)' }}>
                      {r.steps.map((step) => <li key={step}>{step}</li>)}
                    </ol>
                  </details>
                )}
              </div>
            ))}
          </div>
        )}
        <div className="mt-3 rounded-lg p-2.5" style={{ background: 'var(--color-bg-secondary)', border: '1px solid var(--color-border)' }}>
          <div className="text-xs mb-1.5" style={{ color: 'var(--color-text-secondary)' }}>Backup and restore</div>
          <div className="flex flex-wrap items-center gap-1.5 mb-1.5">
            <input
              aria-label="Backup passphrase"
              type="password"
              value={backupPass}
              onChange={(e) => setBackupPass(e.target.value)}
              placeholder="Backup passphrase (8+ characters)"
              className={`${inputCls} w-56`}
              style={inputStyle}
              autoComplete="new-password"
            />
            <button
              type="button"
              className={btnCls}
              style={btnStyle}
              disabled={busy === 'backup' || backupPass.length < 8 || !state?.vault_entries?.length}
              onClick={() => void makeBackup()}
            >
              {busy === 'backup' ? 'Making backup...' : 'Download backup'}
            </button>
          </div>
          <div className="flex flex-wrap items-center gap-1.5">
            <input
              aria-label="Restore passphrase"
              type="password"
              value={restorePass}
              onChange={(e) => setRestorePass(e.target.value)}
              placeholder="Passphrase for the backup file"
              className={`${inputCls} w-56`}
              style={inputStyle}
              autoComplete="off"
            />
            <input
              ref={restoreRef}
              type="file"
              accept=".uvault,application/octet-stream"
              aria-label="Restore backup file"
              className="text-[11px]"
              style={{ color: 'var(--color-text-secondary)' }}
              disabled={busy === 'restore' || restorePass.length < 8}
              onChange={(e) => {
                const file = e.target.files?.[0];
                if (!file) return;
                if (restorePass.length < 8) {
                  setError('Type the backup passphrase first (8 or more characters).');
                  if (restoreRef.current) restoreRef.current.value = '';
                  return;
                }
                void restoreFile(file);
              }}
            />
            <button
              type="button"
              className={btnCls}
              style={btnStyle}
              disabled={busy === 'restore' || restorePass.length < 8}
              onClick={() => restoreRef.current?.click()}
            >
              {busy === 'restore' ? 'Restoring...' : 'Choose backup file'}
            </button>
          </div>
          <div className="mt-2 pt-2 space-y-1.5" style={{ borderTop: '1px solid var(--color-border-subtle)' }}>
            <div className="text-[11px]" style={{ color: 'var(--color-text-secondary)' }}>Scheduled local encrypted backups</div>
            <div className="flex flex-wrap items-center gap-1.5">
              <label className="flex items-center gap-1 text-[11px] cursor-pointer" style={{ color: 'var(--color-text-secondary)' }}>
                <input
                  type="checkbox"
                  checked={!!backups?.enabled}
                  disabled={busy.startsWith('backup-')}
                  onChange={(e) => void saveBackupSchedule(e.target.checked)}
                />
                Back up automatically every
              </label>
              <input
                aria-label="Backup interval days"
                type="number"
                min={1}
                max={90}
                value={backupInterval}
                onChange={(e) => setBackupInterval(e.target.value)}
                className={`${inputCls} w-16`}
                style={inputStyle}
              />
              <span className="text-[11px]" style={{ color: 'var(--color-text-secondary)' }}>days</span>
              <button
                type="button"
                className={btnCls}
                style={btnStyle}
                disabled={busy === 'backup-sched'}
                onClick={() => void saveBackupSchedule(!!backups?.enabled)}
              >
                Save schedule
              </button>
              <button
                type="button"
                className={btnCls}
                style={btnStyle}
                disabled={busy === 'backup-now' || !state?.vault_entries?.length}
                onClick={() => void backupNow()}
              >
                {busy === 'backup-now' ? 'Backing up...' : 'Back up now'}
              </button>
              <button
                type="button"
                className={btnCls}
                style={btnStyle}
                disabled={busy === 'backup-test' || !backups?.file_count}
                onClick={() => void testBackupRestore()}
              >
                {busy === 'backup-test' ? 'Testing...' : 'Test restore'}
              </button>
            </div>
            {backups && (
              <div className="text-[11px]" style={{ color: 'var(--color-text-tertiary)' }}>
                {backups.folder} · {backups.file_count} backup{backups.file_count === 1 ? '' : 's'}
                {backups.last_backup_at ? ` · last backup ${formatCallTime(backups.last_backup_at)}` : ''}
                {backups.last_result ? ` · ${backups.last_result}` : ''}
                {backups.last_restore_test_at ? ` · restore test ${backups.restore_test_ok ? 'passed' : 'failed'} at ${formatCallTime(backups.last_restore_test_at)}` : ''}
              </div>
            )}
          </div>
        </div>
        <div className="flex flex-wrap items-center gap-1.5 mt-2">
          <button
            type="button"
            className={btnCls}
            style={btnStyle}
            disabled={busy === 'browser-reset'}
            onClick={() => void resetBrowser()}
          >
            {busy === 'browser-reset' ? 'Resetting...' : 'Reset browser profile'}
          </button>
          <span className="text-[11px]" style={{ color: 'var(--color-text-tertiary)' }}>
            Signs out of sites in the Ultron browser. Saved logins stay safe.
          </span>
        </div>
        {vaultMsg && (
          <div className="text-[11px] mt-1.5" style={{ color: 'var(--color-text-secondary)' }}>{vaultMsg}</div>
        )}
        {!!history.length && (
          <div className="mt-3">
            <div className="flex items-center justify-between mb-1">
              <div className="text-xs" style={{ color: 'var(--color-text-secondary)' }}>
                Recent login activity · clears after 30 days
              </div>
              <button
                type="button"
                className={btnCls}
                style={btnStyle}
                disabled={busy === 'history'}
                onClick={() => void clearHistory()}
              >
                {busy === 'history' ? 'Clearing...' : 'Clear history'}
              </button>
            </div>
            <div className="space-y-0.5 text-[11px]" style={{ color: 'var(--color-text-tertiary)' }}>
              {history.slice(0, 8).map((h, i) => (
                <div key={`${h.at}-${i}`}>
                  <span style={{ color: 'var(--color-text-secondary)' }}>{h.name || h.site}</span>
                  {' · '}{h.result}{h.detail ? ` · ${h.detail}` : ''}{' · '}{formatCallTime(h.at)}
                </div>
              ))}
            </div>
          </div>
        )}
      </div>
      <div className="py-3" style={{ borderBottom: '1px solid var(--color-border-subtle)' }}>
        <div className="text-sm" style={{ color: 'var(--color-text)' }}>Tool permissions</div>
        <div className="text-xs mt-0.5 mb-2" style={{ color: 'var(--color-text-tertiary)' }}>
          Allow one risky area without turning on Full access mode. Full access mode still turns all of them on. The AI model cannot change these switches.
        </div>
        <div className="space-y-2">
          {(perms?.groups || []).map((g) => (
            <label key={g.key} className="flex items-start gap-2 text-xs cursor-pointer" style={{ color: 'var(--color-text-secondary)' }}>
              <input
                type="checkbox"
                checked={g.enabled}
                disabled={busy.startsWith('perm:')}
                onChange={(e) => void togglePermission(g.key, e.target.checked)}
                className="mt-0.5"
              />
              <span>
                <span style={{ color: 'var(--color-text)' }}>{g.label}</span>
                <span className="block text-[11px]" style={{ color: 'var(--color-text-tertiary)' }}>{g.description}</span>
              </span>
            </label>
          ))}
        </div>
        <div className="mt-2 flex flex-wrap items-center gap-1.5">
          <button
            type="button"
            className={btnCls}
            style={btnStyle}
            disabled={busy === 'perm:passwords' || enabled || !!perms?.groups.find((g) => g.key === 'passwords' && g.enabled && !g.temporary)}
            onClick={() => void allowTemporaryLogins()}
          >
            {busy === 'perm:passwords' ? 'Allowing...' : 'Allow saved logins for 15 minutes'}
          </button>
          <span className="text-[11px]" style={{ color: 'var(--color-text-tertiary)' }}>
            {perms?.temporary?.some((t) => t.key === 'passwords')
              ? `Saved logins allowed until ${formatCallTime(perms.temporary.find((t) => t.key === 'passwords')!.expires_at)}.`
              : 'Temporary access turns off by itself.'}
          </span>
        </div>
      </div>
    </>
  );
}

function TodosSection() {
  const [todos, setTodos] = useState<TodoItem[]>([]);
  const [text, setText] = useState('');
  const [due, setDue] = useState('');
  const [error, setError] = useState('');
  const [busy, setBusy] = useState(false);

  const load = useCallback(async () => {
    try {
      setTodos(await getTodos());
      setError('');
    } catch (e: any) {
      setError(e?.message || 'Could not load to-dos');
    }
  }, []);

  useEffect(() => {
    void load();
  }, [load]);

  const add = async () => {
    if (!text.trim() || busy) return;
    setBusy(true);
    setError('');
    try {
      setTodos(await addTodo(text.trim(), due.trim()));
      setText('');
      setDue('');
    } catch (e: any) {
      setError(e?.message || 'Could not add to-do');
    } finally {
      setBusy(false);
    }
  };

  const complete = async (id: number) => {
    setError('');
    try {
      setTodos(await completeTodo(id));
    } catch (e: any) {
      setError(e?.message || 'Could not complete to-do');
    }
  };

  const remove = async (id: number) => {
    setError('');
    try {
      setTodos(await deleteTodo(id));
    } catch (e: any) {
      setError(e?.message || 'Could not delete to-do');
    }
  };

  const inputCls = 'text-xs px-2 py-1.5 rounded-lg outline-none';
  const inputStyle: React.CSSProperties = {
    background: 'var(--color-bg-secondary)',
    color: 'var(--color-text)',
    border: '1px solid var(--color-border)',
  };
  const btnCls = 'px-2.5 py-1.5 rounded-lg text-[11px] cursor-pointer disabled:opacity-50';
  const btnStyle: React.CSSProperties = {
    background: 'var(--color-bg-tertiary)',
    color: 'var(--color-text)',
    border: '1px solid var(--color-border)',
  };

  return (
    <>
      {error && (
        <div className="text-xs mb-2" style={{ color: 'var(--color-error)' }}>{error}</div>
      )}
      <div className="flex flex-wrap items-center gap-1.5 mb-3">
        <input
          aria-label="New to-do"
          value={text}
          onChange={(e) => setText(e.target.value)}
          onKeyDown={(e) => { if (e.key === 'Enter') void add(); }}
          placeholder="New to-do"
          className={`${inputCls} flex-1 min-w-40`}
          style={inputStyle}
        />
        <input
          aria-label="Due date"
          value={due}
          onChange={(e) => setDue(e.target.value)}
          onKeyDown={(e) => { if (e.key === 'Enter') void add(); }}
          placeholder="Due: today, tomorrow, YYYY-MM-DD"
          className={`${inputCls} w-52`}
          style={inputStyle}
        />
        <button
          type="button"
          onClick={() => void add()}
          disabled={busy || !text.trim()}
          className={btnCls}
          style={btnStyle}
        >
          Add
        </button>
      </div>
      {todos.length === 0 ? (
        <div className="text-xs" style={{ color: 'var(--color-text-tertiary)' }}>
          No to-dos yet. Ask Ultron to add one, or type one here.
        </div>
      ) : (
        <div className="space-y-1.5">
          {todos.map((t) => (
            <div
              key={t.id}
              className="flex items-center gap-2 text-xs px-2 py-1.5 rounded"
              style={{ background: 'var(--color-bg-secondary)', border: '1px solid var(--color-border)' }}
            >
              <button
                type="button"
                aria-label={t.done ? `Completed ${t.text}` : `Complete ${t.text}`}
                disabled={t.done}
                onClick={() => void complete(t.id)}
                className="inline-flex items-center justify-center rounded cursor-pointer disabled:cursor-default"
                style={{
                  width: 16,
                  height: 16,
                  border: '1px solid var(--color-border)',
                  background: t.done ? 'var(--color-success)' : 'var(--color-bg)',
                  color: 'white',
                }}
              >
                {t.done && <Check size={11} />}
              </button>
              <span
                className="flex-1"
                style={{
                  color: t.done ? 'var(--color-text-tertiary)' : 'var(--color-text)',
                  textDecoration: t.done ? 'line-through' : 'none',
                }}
              >
                {t.text}
              </span>
              {t.due && (
                <span style={{ color: 'var(--color-text-tertiary)' }}>{t.due}</span>
              )}
              <button
                type="button"
                aria-label={`Delete ${t.text}`}
                onClick={() => void remove(t.id)}
                className="cursor-pointer"
                style={{ color: 'var(--color-text-tertiary)', background: 'transparent' }}
              >
                <Trash2 size={12} />
              </button>
            </div>
          ))}
        </div>
      )}
    </>
  );
}

function CallAssistantSection() {
  const [state, setState] = useState<CallAssistantState | null>(null);
  const [error, setError] = useState('');
  const [notice, setNotice] = useState('');
  const [busy, setBusy] = useState('');
  const [modelDraft, setModelDraft] = useState('');
  const [publicUrlDraft, setPublicUrlDraft] = useState('');
  const [models, setModels] = useState<string[]>([]);
  const [contactName, setContactName] = useState('');
  const [contactPhone, setContactPhone] = useState('');
  const [playingId, setPlayingId] = useState('');
  const [blockedDraft, setBlockedDraft] = useState('');
  const [forwardDraft, setForwardDraft] = useState('');
  const [notifyDraft, setNotifyDraft] = useState('');
  const [quietStartDraft, setQuietStartDraft] = useState('');
  const [quietEndDraft, setQuietEndDraft] = useState('');
  const [ownerDraft, setOwnerDraft] = useState('');
  const [greetingDraft, setGreetingDraft] = useState('');
  const [voicemailDraft, setVoicemailDraft] = useState('');
  const [testContact, setTestContact] = useState('');
  const [testMessage, setTestMessage] = useState('I am skipping dinner.');
  const [testQuestion, setTestQuestion] = useState('Is that okay?');
  const [testResult, setTestResult] = useState('');
  const [testing, setTesting] = useState(false);
  const [cloudStatus, setCloudStatus] = useState<CloudStatus | null>(null);

  useEffect(() => {
    const refresh = () => {
      getCloudStatus().then(setCloudStatus).catch(() => setCloudStatus(null));
    };
    refresh();
    const timer = window.setInterval(refresh, 15000);
    return () => window.clearInterval(timer);
  }, []);

  const load = useCallback(async (syncDrafts = false) => {
    try {
      const next = await getCallAssistant();
      setState(next);
      setError('');
      if (syncDrafts) {
        setModelDraft(next.settings.model || '');
        setPublicUrlDraft(next.settings.public_url || '');
        setForwardDraft(next.settings.forward_to || '');
        setNotifyDraft(next.settings.notify_phone || '');
        setQuietStartDraft(next.settings.quiet_start || '');
        setQuietEndDraft(next.settings.quiet_end || '');
        setOwnerDraft(next.settings.owner_name || '');
        setGreetingDraft(next.settings.greeting || '');
        setVoicemailDraft(next.settings.voicemail_prompt || '');
      }
    } catch (e: any) {
      setError(e?.message || 'Could not load call assistant');
    }
  }, []);

  useEffect(() => {
    void load(true);
    const timer = window.setInterval(() => {
      if (document.visibilityState === 'visible') void load(false);
    }, 12000);
    return () => window.clearInterval(timer);
  }, [load]);

  useEffect(() => {
    getCallModels()
      .then(setModels)
      .catch(() => setModels([]));
  }, []);

  const patch = async (
    key: string,
    body: Partial<CallAssistantSettings>,
  ): Promise<boolean> => {
    setBusy(key);
    setError('');
    setNotice('');
    try {
      const saved = await saveCallAssistantSettings(body);
      setState((prev) => (prev ? { ...prev, settings: saved } : prev));
      // Reset only the saved field, so other unsaved drafts stay.
      if ('model' in body) setModelDraft(saved.model || '');
      if ('public_url' in body) setPublicUrlDraft(saved.public_url || '');
      if ('forward_to' in body) setForwardDraft(saved.forward_to || '');
      if ('notify_phone' in body) setNotifyDraft(saved.notify_phone || '');
      if ('quiet_start' in body || 'quiet_end' in body) {
        setQuietStartDraft(saved.quiet_start || '');
        setQuietEndDraft(saved.quiet_end || '');
      }
      if ('owner_name' in body) setOwnerDraft(saved.owner_name || '');
      if ('greeting' in body) setGreetingDraft(saved.greeting || '');
      if ('voicemail_prompt' in body) setVoicemailDraft(saved.voicemail_prompt || '');
      setNotice('Saved');
      window.setTimeout(() => setNotice(''), 2000);
      void load(false);
      return true;
    } catch (e: any) {
      setError(e?.message || 'Could not save call assistant settings');
      return false;
    } finally {
      setBusy('');
    }
  };

  const contacts = state?.settings.contacts || {};
  const blocked = state?.settings.blocked || [];
  const messages = state?.messages || [];
  const contactEntries = Object.entries(contacts);
  const enabled = !!state?.settings.enabled;
  const takeMessages = state ? !!state.settings.take_messages : true;
  const localCalls = state ? state.settings.local_calls !== false : true;
  const setup = state?.setup;
  const localEnabled = setup?.local?.enabled !== false;
  const localWhatsappReady = localEnabled && !!setup?.local?.whatsapp_available;

  const copyWebhook = () => {
    if (!setup?.voice_webhook) return;
    void navigator.clipboard?.writeText(setup.voice_webhook).then(() => {
      setNotice('Webhook URL copied');
      window.setTimeout(() => setNotice(''), 2000);
    });
  };

  const addContact = async () => {
    const name = contactName.trim();
    const phone = contactPhone.trim();
    if (!name || !phone) return;
    const ok = await patch('contacts', { contacts: { ...contacts, [name]: phone } });
    if (ok) {
      setContactName('');
      setContactPhone('');
    }
  };

  const removeContact = (name: string) => {
    const next = { ...contacts };
    delete next[name];
    void patch('contacts', { contacts: next });
  };

  const addBlocked = () => {
    const phone = blockedDraft.trim();
    if (!phone) return;
    void patch('blocked', { blocked: [...blocked, phone] }).then((ok) => {
      if (ok) setBlockedDraft('');
    });
  };

  const removeBlocked = (phone: string) => {
    void patch('blocked', { blocked: blocked.filter((b) => b !== phone) });
  };

  const runTestCall = async () => {
    const who = testContact.trim();
    if (!who || !testMessage.trim()) return;
    setTesting(true);
    setError('');
    setTestResult('');
    try {
      const result = await testCallAssistant({
        contact: who,
        message: testMessage.trim(),
        question: testQuestion.trim(),
      });
      setTestResult(result);
      void load(false);
    } catch (e: any) {
      setError(e?.message || 'Could not place the test call');
    } finally {
      setTesting(false);
    }
  };

  const playRecording = async (message: CallMessage) => {
    if (!message.call_sid) return;
    setError('');
    setPlayingId(message.id);
    if (message.heard === false) {
      void markCallHeard(message.call_sid).then(() => load(false)).catch(() => undefined);
    }
    try {
      const blob = await getCallRecording(message.call_sid);
      const url = URL.createObjectURL(blob);
      const audio = new Audio(url);
      const done = () => {
        URL.revokeObjectURL(url);
        setPlayingId('');
      };
      audio.onended = done;
      audio.onerror = () => {
        done();
        setError('Could not play the recording');
      };
      await audio.play();
    } catch (e: any) {
      setPlayingId('');
      setError(e?.message || 'Could not play the recording');
    }
  };

  const inputCls = 'text-xs px-2 py-1.5 rounded-lg outline-none';
  const inputStyle: React.CSSProperties = {
    background: 'var(--color-bg-secondary)',
    color: 'var(--color-text)',
    border: '1px solid var(--color-border)',
  };
  const btnCls = 'px-2.5 py-1.5 rounded-lg text-[11px] cursor-pointer disabled:opacity-50';
  const btnStyle: React.CSSProperties = {
    background: 'var(--color-bg-tertiary)',
    color: 'var(--color-text)',
    border: '1px solid var(--color-border)',
  };

  return (
    <>
      {(error || notice) && (
        <div className="text-xs mb-2" style={{ color: error ? 'var(--color-error)' : 'var(--color-success)' }}>
          {error || notice}
        </div>
      )}
      {setup && (
        <div
          className="rounded-lg px-3 py-2 mb-3 text-xs"
          style={{ background: 'var(--color-bg-secondary)', border: '1px solid var(--color-border)' }}
        >
          <div className="flex items-center gap-2">
            <span
              style={{
                width: 7,
                height: 7,
                borderRadius: '50%',
                display: 'inline-block',
                background: setup.inbound_ready || localWhatsappReady
                  ? 'var(--color-success)'
                  : 'var(--color-error)',
              }}
            />
            <span style={{ color: 'var(--color-text)' }}>
              {setup.inbound_ready
                ? 'Twilio is ready to answer calls.'
                : localWhatsappReady
                  ? 'Local WhatsApp bridge is ready. Twilio is not set up.'
                  : 'No call answering is set up yet.'}
            </span>
          </div>
          {setup.missing.length > 0 && (
            <div className="mt-1" style={{ color: 'var(--color-text-tertiary)' }}>
              Twilio missing: {setup.missing.join(', ')}
            </div>
          )}
          <div className="mt-1.5 flex items-center gap-1.5 flex-wrap">
            <span style={{ color: 'var(--color-text-secondary)' }}>Twilio voice webhook:</span>
            <code
              className="px-1.5 py-0.5 rounded break-all"
              style={{ background: 'var(--color-bg)', color: 'var(--color-text)' }}
            >
              {setup.voice_webhook}
            </code>
            <button type="button" onClick={copyWebhook} className={btnCls} style={btnStyle}>
              Copy
            </button>
          </div>
          <div className="mt-1" style={{ color: 'var(--color-text-tertiary)' }}>
            {setup.outbound_ready
              ? 'Twilio outbound calls are ready.'
              : 'Twilio outbound calls need TWILIO_ACCOUNT_SID, TWILIO_PHONE_NUMBER and a Public URL.'}
          </div>
          <div className="mt-1" style={{ color: 'var(--color-text-tertiary)' }}>
            Local WhatsApp calls: {setup.local?.enabled === false
              ? 'off'
              : setup.local?.whatsapp_available
                ? 'bridge connected'
                : 'no bridge connected'}
          </div>
          <div className="mt-1" style={{ color: 'var(--color-text-tertiary)' }}>
            Normal phone calls: {setup.outbound_ready
              ? 'Twilio is ready.'
              : (setup.local?.normal_phone_note || 'Not set up. Normal phone calls need Twilio.')}
          </div>
          <div className="mt-1" style={{ color: 'var(--color-text-tertiary)' }}>
            Twilio check: python scripts/test_call_assistant.py check
          </div>
        </div>
      )}
      <SettingRow
        label="Answer calls"
        description="Answer incoming calls. Twilio handles normal phone calls. The local bridge handles WhatsApp calls. Off: calls are not answered."
      >
        <div className="flex items-center gap-3">
          <span className="text-xs" style={{ color: 'var(--color-text-secondary)' }}>
            {state ? (enabled ? 'On' : 'Off') : 'Loading...'}
          </span>
          <button
            type="button"
            role="switch"
            aria-label="Answer calls"
            aria-checked={enabled}
            disabled={!state || busy === 'enabled'}
            onClick={() => { if (state) void patch('enabled', { enabled: !enabled }); }}
            className="relative inline-flex h-6 w-11 items-center rounded-full transition-colors cursor-pointer disabled:opacity-50"
            style={{ background: enabled ? 'var(--color-accent)' : 'var(--color-bg-tertiary)' }}
          >
            <span
              className="inline-block h-5 w-5 rounded-full bg-white transition-transform"
              style={{ transform: enabled ? 'translateX(22px)' : 'translateX(2px)' }}
            />
          </button>
        </div>
      </SettingRow>

      <SettingRow
        label="Answer WhatsApp calls here"
        description="Answer incoming WhatsApp voice calls on this PC. This uses the connected WhatsApp bridge and the speech tools on this PC. Normal phone calls need Twilio."
      >
        <div className="flex items-center gap-3">
          <span className="text-xs" style={{ color: 'var(--color-text-secondary)' }}>
            {state ? (localCalls ? 'On' : 'Off') : 'Loading...'}
          </span>
          <button
            type="button"
            role="switch"
            aria-label="Answer WhatsApp calls here"
            aria-checked={localCalls}
            disabled={!state || busy === 'local_calls'}
            onClick={() => { if (state) void patch('local_calls', { local_calls: !localCalls }); }}
            className="relative inline-flex h-6 w-11 items-center rounded-full transition-colors cursor-pointer disabled:opacity-50"
            style={{ background: localCalls ? 'var(--color-accent)' : 'var(--color-bg-tertiary)' }}
          >
            <span
              className="inline-block h-5 w-5 rounded-full bg-white transition-transform"
              style={{ transform: localCalls ? 'translateX(22px)' : 'translateX(2px)' }}
            />
          </button>
        </div>
      </SettingRow>

      <SettingRow
        label="Take messages"
        description="Let callers leave a voicemail when they ask, the brain is slow, or the call reaches the turn limit."
      >
        <div className="flex items-center gap-3">
          <span className="text-xs" style={{ color: 'var(--color-text-secondary)' }}>
            {state ? (takeMessages ? 'On' : 'Off') : 'Loading...'}
          </span>
          <button
            type="button"
            role="switch"
            aria-label="Take messages"
            aria-checked={takeMessages}
            disabled={!state || busy === 'take_messages'}
            onClick={() => { if (state) void patch('take_messages', { take_messages: !takeMessages }); }}
            className="relative inline-flex h-6 w-11 items-center rounded-full transition-colors cursor-pointer disabled:opacity-50"
            style={{ background: takeMessages ? 'var(--color-accent)' : 'var(--color-bg-tertiary)' }}
          >
            <span
              className="inline-block h-5 w-5 rounded-full bg-white transition-transform"
              style={{ transform: takeMessages ? 'translateX(22px)' : 'translateX(2px)' }}
            />
          </button>
        </div>
      </SettingRow>

      <SettingRow
        label="Owner name"
        description="How Ultron names you to callers. Leave blank to keep it private."
      >
        <div className="flex items-center gap-1.5">
          <input
            aria-label="Owner name"
            value={ownerDraft}
            onChange={(e) => setOwnerDraft(e.target.value)}
            placeholder="Your name"
            className={`${inputCls} w-48`}
            style={inputStyle}
            autoComplete="off"
          />
          <button
            type="button"
            className={btnCls}
            style={btnStyle}
            disabled={!state || busy === 'owner_name' || ownerDraft.trim() === (state.settings.owner_name || '')}
            onClick={() => void patch('owner_name', { owner_name: ownerDraft.trim() })}
          >
            Save
          </button>
        </div>
      </SettingRow>

      <SettingRow
        label="Greeting"
        description="First words Ultron says when it answers a call."
      >
        <div className="flex items-center gap-1.5">
          <input
            aria-label="Greeting"
            value={greetingDraft}
            onChange={(e) => setGreetingDraft(e.target.value)}
            placeholder="Hello, this is Ultron. How can I help you today?"
            className={`${inputCls} w-72`}
            style={inputStyle}
            autoComplete="off"
          />
          <button
            type="button"
            className={btnCls}
            style={btnStyle}
            disabled={!state || busy === 'greeting' || greetingDraft.trim() === (state.settings.greeting || '')}
            onClick={() => void patch('greeting', { greeting: greetingDraft.trim() })}
          >
            Save
          </button>
        </div>
      </SettingRow>

      <SettingRow
        label="Voicemail prompt"
        description="Words Ultron says before the caller leaves a voicemail."
      >
        <div className="flex items-center gap-1.5">
          <input
            aria-label="Voicemail prompt"
            value={voicemailDraft}
            onChange={(e) => setVoicemailDraft(e.target.value)}
            placeholder="Please leave a message after the tone."
            className={`${inputCls} w-72`}
            style={inputStyle}
            autoComplete="off"
          />
          <button
            type="button"
            className={btnCls}
            style={btnStyle}
            disabled={!state || busy === 'voicemail_prompt' || voicemailDraft.trim() === (state.settings.voicemail_prompt || '')}
            onClick={() => void patch('voicemail_prompt', { voicemail_prompt: voicemailDraft.trim() })}
          >
            Save
          </button>
        </div>
      </SettingRow>

      <SettingRow
        label="Call model"
        description="Pick any model to answer calls. Cloud uses the cloud brain with local Ollama as the backup. Any installed Ollama model answers on this PC. Slow answers go to voicemail."
      >
        <select
          aria-label="Call model"
          value={modelDraft || 'ultron-free'}
          disabled={!state || busy === 'model'}
          onChange={(e) => {
            const value = e.target.value;
            setModelDraft(value);
            void patch('model', { model: value });
          }}
          className={`${inputCls} cursor-pointer max-w-[16rem]`}
          style={inputStyle}
        >
          <option value="ultron-free">Cloud (fast, free, local fallback)</option>
          {models.map((m) => (
            <option key={m} value={m}>{m} (local)</option>
          ))}
          {modelDraft && modelDraft !== 'ultron-free' && !models.includes(modelDraft) && (
            <option value={modelDraft}>{modelDraft} (local)</option>
          )}
        </select>
      </SettingRow>
      {(modelDraft || 'ultron-free') === 'ultron-free' && cloudStatus && !cloudStatus.cloud_available && (
        <div className="text-xs px-1 -mt-1" style={{ color: 'var(--color-text-tertiary)' }}>
          Cloud is offline. Local model {cloudStatus.local_model} answers instead.
        </div>
      )}

      <SettingRow
        label="Public URL"
        description="Public HTTPS address of this server (tunnel) for Twilio outbound calls, e.g. https://abc.trycloudflare.com. Set the Twilio Voice webhook to this URL + /webhooks/twilio/voice."
      >
        <div className="flex items-center gap-1.5">
          <input
            aria-label="Public URL"
            value={publicUrlDraft}
            onChange={(e) => setPublicUrlDraft(e.target.value)}
            placeholder="https://"
            className={`${inputCls} w-56`}
            style={inputStyle}
            autoComplete="off"
          />
          <button
            type="button"
            className={btnCls}
            style={btnStyle}
            disabled={!state || busy === 'public_url' || publicUrlDraft.trim().replace(/\/+$/, '') === (state.settings.public_url || '')}
            onClick={() => void patch('public_url', { public_url: publicUrlDraft.trim() })}
          >
            Save
          </button>
        </div>
      </SettingRow>

      <SettingRow
        label="Voice"
        description="Twilio Polly voice for normal phone calls. Local WhatsApp calls use the speech voice on this PC."
      >
        <select
          aria-label="Voice"
          value={state?.settings.voice || 'Polly.Matthew'}
          disabled={!state || busy === 'voice'}
          onChange={(e) => { const voice = e.target.value; void patch('voice', { voice }); }}
          className={`${inputCls} cursor-pointer max-w-[16rem]`}
          style={inputStyle}
        >
          {(setup?.voices || []).map((v) => (
            <option key={v.id} value={v.id}>
              {v.id.replace('Polly.', '')} ({v.language})
            </option>
          ))}
        </select>
      </SettingRow>

      <SettingRow
        label="Quiet hours"
        description="During these hours calls go straight to voicemail. Leave blank to answer all day."
      >
        <div className="flex items-center gap-1.5 flex-wrap">
          <input
            type="time"
            aria-label="Quiet start"
            value={quietStartDraft}
            onChange={(e) => setQuietStartDraft(e.target.value)}
            className={inputCls}
            style={inputStyle}
          />
          <span className="text-xs" style={{ color: 'var(--color-text-tertiary)' }}>to</span>
          <input
            type="time"
            aria-label="Quiet end"
            value={quietEndDraft}
            onChange={(e) => setQuietEndDraft(e.target.value)}
            className={inputCls}
            style={inputStyle}
          />
          <button
            type="button"
            className={btnCls}
            style={btnStyle}
            disabled={
              !state
              || busy === 'quiet'
              || (quietStartDraft === (state.settings.quiet_start || '')
                && quietEndDraft === (state.settings.quiet_end || ''))
            }
            onClick={() => void patch('quiet', { quiet_start: quietStartDraft, quiet_end: quietEndDraft })}
          >
            Save
          </button>
          {(!!state?.settings.quiet_start || !!state?.settings.quiet_end) && (
            <button
              type="button"
              className={btnCls}
              style={btnStyle}
              disabled={busy === 'quiet'}
              onClick={() => {
                setQuietStartDraft('');
                setQuietEndDraft('');
                void patch('quiet', { quiet_start: '', quiet_end: '' });
              }}
            >
              Clear
            </button>
          )}
        </div>
      </SettingRow>

      <SettingRow
        label="Forward number"
        description="Twilio calls go here when Answer calls is off. When it is on, Twilio callers who say urgent or emergency are connected to it too."
      >
        <div className="flex items-center gap-1.5">
          <input
            aria-label="Forward number"
            value={forwardDraft}
            onChange={(e) => setForwardDraft(e.target.value)}
            placeholder="+15551234567"
            className={`${inputCls} w-48 font-mono`}
            style={inputStyle}
            autoComplete="off"
          />
          <button
            type="button"
            className={btnCls}
            style={btnStyle}
            disabled={!state || busy === 'forward_to' || forwardDraft.trim() === (state.settings.forward_to || '')}
            onClick={() => void patch('forward_to', { forward_to: forwardDraft.trim() })}
          >
            Save
          </button>
        </div>
      </SettingRow>

      <SettingRow
        label="Alert phone"
        description="Send voicemail and late-answer alerts as SMS to this number from your Twilio number."
      >
        <div className="flex items-center gap-1.5">
          <input
            aria-label="Alert phone"
            value={notifyDraft}
            onChange={(e) => setNotifyDraft(e.target.value)}
            placeholder="+15551234567"
            className={`${inputCls} w-48 font-mono`}
            style={inputStyle}
            autoComplete="off"
          />
          <button
            type="button"
            className={btnCls}
            style={btnStyle}
            disabled={!state || busy === 'notify_phone' || notifyDraft.trim() === (state.settings.notify_phone || '')}
            onClick={() => void patch('notify_phone', { notify_phone: notifyDraft.trim() })}
          >
            Save
          </button>
        </div>
      </SettingRow>

      <div className="py-3" style={{ borderBottom: '1px solid var(--color-border-subtle)' }}>
        <div className="text-sm" style={{ color: 'var(--color-text)' }}>Contacts</div>
        <div className="text-xs mt-0.5 mb-2" style={{ color: 'var(--color-text-tertiary)' }}>
          Saved numbers for voice commands like “call mummy”. Use the full number with country code.
        </div>
        {contactEntries.length > 0 && (
          <div className="flex flex-wrap gap-1.5 mb-2">
            {contactEntries.map(([name, phone]) => (
              <span
                key={name}
                className="flex items-center gap-1 px-2 py-1 rounded-md text-[11px]"
                style={{ background: 'var(--color-bg-secondary)', color: 'var(--color-text-secondary)', border: '1px solid var(--color-border)' }}
              >
                {name}: {phone}
                <button
                  type="button"
                  onClick={() => removeContact(name)}
                  disabled={busy === 'contacts'}
                  title={`Remove ${name}`}
                  className="cursor-pointer"
                  style={{ color: 'var(--color-error)', opacity: busy === 'contacts' ? 0.5 : 1 }}
                >
                  <Trash2 size={10} />
                </button>
              </span>
            ))}
          </div>
        )}
        <div className="flex flex-wrap items-center gap-1.5">
          <input
            aria-label="Contact name"
            value={contactName}
            onChange={(e) => setContactName(e.target.value)}
            placeholder="Name (mummy)"
            className={`${inputCls} w-36`}
            style={inputStyle}
            autoComplete="off"
          />
          <input
            aria-label="Contact phone"
            value={contactPhone}
            onChange={(e) => setContactPhone(e.target.value)}
            onKeyDown={(e) => { if (e.key === 'Enter') { e.preventDefault(); void addContact(); } }}
            placeholder="+919876543210"
            className={`${inputCls} w-44 font-mono`}
            style={inputStyle}
            autoComplete="off"
          />
          <button
            type="button"
            className={btnCls}
            style={btnStyle}
            disabled={!state || busy === 'contacts' || !contactName.trim() || !contactPhone.trim()}
            onClick={() => void addContact()}
          >
            {busy === 'contacts' ? 'Saving' : 'Add'}
          </button>
        </div>
      </div>

      <div className="py-3" style={{ borderBottom: '1px solid var(--color-border-subtle)' }}>
        <div className="text-sm" style={{ color: 'var(--color-text)' }}>Blocked numbers</div>
        <div className="text-xs mt-0.5 mb-2" style={{ color: 'var(--color-text-tertiary)' }}>
          Calls from these numbers are refused. Outbound calls to them are refused too.
        </div>
        {blocked.length > 0 && (
          <div className="flex flex-wrap gap-1.5 mb-2">
            {blocked.map((phone) => (
              <span
                key={phone}
                className="flex items-center gap-1 px-2 py-1 rounded-md text-[11px] font-mono"
                style={{ background: 'var(--color-bg-secondary)', color: 'var(--color-text-secondary)', border: '1px solid var(--color-border)' }}
              >
                {phone}
                <button
                  type="button"
                  onClick={() => removeBlocked(phone)}
                  disabled={busy === 'blocked'}
                  title={`Unblock ${phone}`}
                  className="cursor-pointer"
                  style={{ color: 'var(--color-error)', opacity: busy === 'blocked' ? 0.5 : 1 }}
                >
                  <Trash2 size={10} />
                </button>
              </span>
            ))}
          </div>
        )}
        <div className="flex flex-wrap items-center gap-1.5">
          <input
            aria-label="Block phone"
            value={blockedDraft}
            onChange={(e) => setBlockedDraft(e.target.value)}
            onKeyDown={(e) => { if (e.key === 'Enter') { e.preventDefault(); addBlocked(); } }}
            placeholder="+919876543210"
            className={`${inputCls} w-44 font-mono`}
            style={inputStyle}
            autoComplete="off"
          />
          <button
            type="button"
            className={btnCls}
            style={btnStyle}
            disabled={!state || busy === 'blocked' || !blockedDraft.trim()}
            onClick={addBlocked}
          >
            {busy === 'blocked' ? 'Saving' : 'Block'}
          </button>
        </div>
      </div>

      <div className="py-3" style={{ borderBottom: '1px solid var(--color-border-subtle)' }}>
        <div className="text-sm" style={{ color: 'var(--color-text)' }}>Test call</div>
        <div className="text-xs mt-0.5 mb-2" style={{ color: 'var(--color-text-tertiary)' }}>
          Place a real outbound call. Uses Twilio, or the connected local WhatsApp bridge when Twilio is not set up.
        </div>
        <div className="flex flex-wrap items-center gap-1.5">
          <input
            aria-label="Test contact"
            value={testContact}
            onChange={(e) => setTestContact(e.target.value)}
            placeholder="mummy or +919876543210"
            list="call-contact-names"
            className={`${inputCls} w-44`}
            style={inputStyle}
            autoComplete="off"
          />
          <datalist id="call-contact-names">
            {contactEntries.map(([name]) => <option key={name} value={name} />)}
          </datalist>
          <input
            aria-label="Test message"
            value={testMessage}
            onChange={(e) => setTestMessage(e.target.value)}
            placeholder="Message to say"
            className={`${inputCls} w-56`}
            style={inputStyle}
            autoComplete="off"
          />
          <input
            aria-label="Test question"
            value={testQuestion}
            onChange={(e) => setTestQuestion(e.target.value)}
            placeholder="Yes or no question"
            className={`${inputCls} w-44`}
            style={inputStyle}
            autoComplete="off"
          />
          <button
            type="button"
            className={btnCls}
            style={btnStyle}
            disabled={testing || !testContact.trim() || !testMessage.trim()}
            onClick={() => void runTestCall()}
          >
            {testing ? 'Calling...' : 'Call now'}
          </button>
        </div>
        {testResult && (
          <div className="mt-2 text-xs" style={{ color: 'var(--color-text-secondary)' }}>{testResult}</div>
        )}
      </div>

      <div className="py-3">
        <div className="flex items-center justify-between gap-2 mb-2">
          <div>
            <div className="text-sm" style={{ color: 'var(--color-text)' }}>Voicemails & recent calls</div>
            <div className="text-xs mt-0.5" style={{ color: 'var(--color-text-tertiary)' }}>
              {messages.length === 0
                ? 'No calls or voicemails yet.'
                : `${messages.length} recent${state?.unheard ? `, ${state.unheard} new` : ''}`}
            </div>
          </div>
          <div className="flex items-center gap-1.5">
            {!!state?.unheard && (
              <button
                type="button"
                className={btnCls}
                style={btnStyle}
                disabled={busy === 'heard'}
                onClick={() => {
                  setBusy('heard');
                  void markCallHeard()
                    .then(() => load(false))
                    .catch(() => undefined)
                    .finally(() => setBusy(''));
                }}
              >
                Mark all heard
              </button>
            )}
            <button type="button" className={btnCls} style={btnStyle} onClick={() => void load(false)}>
              <span className="inline-flex items-center gap-1"><RefreshCw size={11} /> Refresh</span>
            </button>
          </div>
        </div>
        <div className="flex flex-col gap-2">
          {messages.map((m) => {
            const outbound = m.direction === 'outbound';
            const lastLine = [...(m.history || [])].reverse().find((h) => h.role === 'user')?.content;
            const detail = m.transcription || lastLine || '';
            return (
              <div
                key={m.id}
                className="rounded-lg px-3 py-2 text-xs"
                style={{ background: 'var(--color-bg-secondary)', border: '1px solid var(--color-border)' }}
              >
                <div className="flex items-center justify-between gap-2">
                  <span className="font-medium" style={{ color: 'var(--color-text)' }}>
                    {outbound
                      ? `Called ${m.caller || 'unknown'}`
                      : m.kind === 'call'
                        ? `Call from ${m.caller || 'unknown'}`
                        : `Voicemail from ${m.caller || 'unknown'}`}
                    {!outbound && m.heard === false && (
                      <span
                        className="ml-1.5 px-1.5 py-0.5 rounded-full text-[9px]"
                        style={{ background: 'var(--color-accent)', color: '#fff' }}
                      >
                        New
                      </span>
                    )}
                  </span>
                  <span style={{ color: 'var(--color-text-tertiary)' }}>{formatCallTime(m.at)}</span>
                </div>
                {outbound && m.message && (
                  <div className="mt-1" style={{ color: 'var(--color-text-secondary)' }}>Told them: “{m.message}”</div>
                )}
                {m.answer && (
                  <div
                    className="mt-1 font-medium"
                    style={{
                      color: m.answer === 'yes' ? 'var(--color-success)'
                        : m.answer === 'no' ? 'var(--color-error)'
                        : 'var(--color-text-secondary)',
                    }}
                  >
                    Answer: {m.answer === 'yes' ? 'Yes' : m.answer === 'no' ? 'No' : m.answer === 'unanswered' ? 'Not answered' : 'Unclear'}
                  </div>
                )}
                {detail && (
                  <div className="mt-1 break-words" style={{ color: 'var(--color-text-secondary)' }}>
                    {outbound ? 'They said: ' : ''}{detail}
                  </div>
                )}
                {!outbound && !detail && (
                  <div className="mt-1" style={{ color: 'var(--color-text-tertiary)' }}>No transcription yet.</div>
                )}
                {m.recording_url && (
                  <button
                    type="button"
                    onClick={() => void playRecording(m)}
                    disabled={playingId === m.id}
                    className="inline-block mt-1 underline cursor-pointer disabled:opacity-60"
                    style={{ color: 'var(--color-accent)' }}
                  >
                    {playingId === m.id ? 'Loading...' : 'Play recording'}
                  </button>
                )}
              </div>
            );
          })}
        </div>
      </div>
      <p className="text-xs mt-2" style={{ color: 'var(--color-text-tertiary)' }}>
        Calls use Twilio when it is set up. Local WhatsApp calls use the connected bridge on this PC. Normal phone calls without Twilio are not supported.
      </p>
    </>
  );
}

type MemoryStatus =
  | { kind: 'loading' }
  | { kind: 'ready'; stats: MemoryStats }
  | { kind: 'error'; message: string };

export function MemoryStatusRow({
  status,
  onRetry,
  onBuild,
  building = false,
  buildMessage = '',
}: {
  status: MemoryStatus;
  onRetry: () => void;
  onBuild?: () => void;
  building?: boolean;
  buildMessage?: string;
}) {
  const stats = status.kind === 'ready' ? status.stats : null;
  const description = status.kind === 'error'
    ? status.message
    : status.kind === 'loading'
      ? 'Checking memory backend...'
      : stats?.backend === 'none'
        ? 'Memory is not configured'
        : `${stats?.backend} backend — ${stats?.entries} entries`;
  const label = status.kind === 'loading'
    ? 'Checking...'
    : stats?.backend === 'none'
      ? 'Not configured'
      : stats
        ? `${stats.entries} entries`
        : 'Unavailable';

  return (
    <SettingRow label="Memory status" description={description}>
      <div className="flex items-center gap-2">
        <Brain size={14} style={{ color: stats && stats.backend !== 'none' ? 'var(--color-accent)' : 'var(--color-text-tertiary)' }} />
        <span className="text-xs whitespace-nowrap" style={{ color: 'var(--color-text-secondary)' }}>
          {label}
        </span>
        <button
          type="button"
          onClick={onRetry}
          disabled={status.kind === 'loading' || building}
          className="text-xs underline cursor-pointer whitespace-nowrap disabled:opacity-50"
          style={{ color: 'var(--color-accent)' }}
        >
          Check again
        </button>
        {status.kind === 'error' && onBuild && (
          <button
            type="button"
            onClick={onBuild}
            disabled={building}
            className="text-xs underline cursor-pointer whitespace-nowrap disabled:opacity-50"
            style={{ color: 'var(--color-accent)' }}
          >
            {building ? 'Building...' : 'Build memory backend'}
          </button>
        )}
      </div>
      {buildMessage && (
        <div className="text-[11px] mt-1 max-w-xs break-words" style={{ color: 'var(--color-text-tertiary)' }}>{buildMessage}</div>
      )}
    </SettingRow>
  );
}

const themeOptions: { value: ThemeMode; label: string; icon: typeof Sun }[] = [
  { value: 'light', label: 'Light', icon: Sun },
  { value: 'dark', label: 'Dark', icon: Moon },
  { value: 'system', label: 'System', icon: Monitor },
];

export function SettingsPage() {
  const settings = useAppStore((s) => s.settings);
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
  const timeZones = useMemo(listTimeZones, []);
  const updateSettings = useAppStore((s) => s.updateSettings);
  const conversations = useAppStore((s) => s.conversations);
  const serverInfo = useAppStore((s) => s.serverInfo);
  const [healthy, setHealthy] = useState<boolean | null>(null);
  const [speechBackendAvailable, setSpeechBackendAvailable] = useState<boolean | null>(null);
  const [ttsBackend, setTtsBackend] = useState<{ available: boolean; backend?: string; voice_id?: string } | null>(null);
  const [saved, setSaved] = useState(false);

  const [autoUpdateEnabled, setAutoUpdateEnabled] = useState(() => !isAutoUpdateDisabled());
  const [updateCheckState, setUpdateCheckState] = useState<'idle' | 'checking' | 'available' | 'latest'>('idle');

  const handleAutoUpdateToggle = useCallback((enabled: boolean) => {
    setAutoUpdateEnabled(enabled);
    setAutoUpdateDisabled(!enabled);
  }, []);

  const handleCheckNow = useCallback(async () => {
    if (!(window as any).__TAURI_INTERNALS__) return;
    setUpdateCheckState('checking');
    try {
      const { check } = await import('@tauri-apps/plugin-updater');
      const update = await check();
      setUpdateCheckState(update ? 'available' : 'latest');
      setTimeout(() => setUpdateCheckState('idle'), 4000);
    } catch {
      setUpdateCheckState('idle');
    }
  }, []);

  const [memoryStatus, setMemoryStatus] = useState<MemoryStatus>({ kind: 'loading' });
  const [memoryBuilding, setMemoryBuilding] = useState(false);
  const [memoryBuildMsg, setMemoryBuildMsg] = useState('');
  const memoryRequestId = useRef(0);
  const [memoryEnabled, setMemoryEnabled] = useState(() => {
    try { return localStorage.getItem('openjarvis-memory-enabled') !== 'false'; } catch { return true; }
  });
  const [memoryBackend, setMemoryBackend] = useState(() => {
    try { return localStorage.getItem('openjarvis-memory-backend') || 'sqlite'; } catch { return 'sqlite'; }
  });
  const [memoryTopK, setMemoryTopK] = useState(() => {
    try { return parseInt(localStorage.getItem('openjarvis-memory-top-k') || '5'); } catch { return 5; }
  });
  const [memoryMinScore, setMemoryMinScore] = useState(() => {
    try { return parseFloat(localStorage.getItem('openjarvis-memory-min-score') || '0.1'); } catch { return 0.1; }
  });
  const [memoryMaxTokens, setMemoryMaxTokens] = useState(() => {
    try { return parseInt(localStorage.getItem('openjarvis-memory-max-tokens') || '2048'); } catch { return 2048; }
  });

  const [srcKind, setSrcKind] = useState<InferenceSource['kind']>('ollama');
  const [customHost, setCustomHost] = useState('http://localhost:1234/v1');
  const [customModel, setCustomModel] = useState('');
  const [customEngine, setCustomEngine] = useState('lmstudio');
  const [customKey, setCustomKey] = useState('');
  const [srcMsg, setSrcMsg] = useState('');

  useEffect(() => {
    getInferenceSource().then((s) => {
      setSrcKind(s.kind);
      if (s.host) setCustomHost(s.host);
      if (s.model) setCustomModel(s.model);
      if (s.engine) setCustomEngine(s.engine);
    }).catch(() => {});
  }, []);

  const saveSource = useCallback(async () => {
    try {
      if (srcKind === 'custom') {
        await setInferenceSource({ kind: 'custom', host: customHost, model: customModel, engine: customEngine, apiKey: customKey || undefined });
      } else {
        await setInferenceSource({ kind: 'ollama' });
      }
      setSrcMsg('Saved — restart the app to apply.');
    } catch (e: any) {
      setSrcMsg(e?.message ?? 'Failed to save.');
    }
  }, [srcKind, customHost, customModel, customEngine, customKey]);

  const refreshMemoryStatus = useCallback(async () => {
    const requestId = ++memoryRequestId.current;
    setMemoryStatus({ kind: 'loading' });
    try {
      const stats = await getMemoryStats();
      if (requestId === memoryRequestId.current) {
        setMemoryStatus({ kind: 'ready', stats });
      }
    } catch (error) {
      if (requestId === memoryRequestId.current) {
        setMemoryStatus({
          kind: 'error',
          message: error instanceof Error ? error.message : String(error),
        });
      }
    }
  }, []);

  const buildMemoryBackendNow = useCallback(async () => {
    setMemoryBuilding(true);
    setMemoryBuildMsg('Building the memory backend...');
    try {
      const res = await buildMemoryBackend();
      setMemoryBuildMsg(res.detail || (res.built ? 'Built.' : 'Build failed.'));
      await refreshMemoryStatus();
    } catch (e: any) {
      setMemoryBuildMsg(e?.message || 'Could not build the memory backend');
    } finally {
      setMemoryBuilding(false);
    }
  }, [refreshMemoryStatus]);

  useEffect(() => {
    void refreshMemoryStatus();
    const onFocus = () => { void refreshMemoryStatus(); };
    window.addEventListener('focus', onFocus);
    return () => {
      window.removeEventListener('focus', onFocus);
      ++memoryRequestId.current;
    };
  }, [refreshMemoryStatus, settings.apiUrl]);

  useEffect(() => {
    checkHealth().then(setHealthy);
    fetchSpeechHealth()
      .then((h) => setSpeechBackendAvailable(h.available))
      .catch(() => setSpeechBackendAvailable(false));
    fetchTtsHealth()
      .then((h) => setTtsBackend(h))
      .catch(() => setTtsBackend({ available: false }));
  }, []);

  const showSaved = () => {
    setSaved(true);
    setTimeout(() => setSaved(false), 1500);
  };

  const handleExport = () => {
    const data = localStorage.getItem('openjarvis-conversations') || '{}';
    const blob = new Blob([data], { type: 'application/json' });
    const url = URL.createObjectURL(blob);
    const a = document.createElement('a');
    a.href = url;
    a.download = `openjarvis-export-${new Date().toISOString().slice(0, 10)}.json`;
    a.click();
    URL.revokeObjectURL(url);
  };

  const handleImport = () => {
    const input = document.createElement('input');
    input.type = 'file';
    input.accept = '.json';
    input.onchange = (e) => {
      const file = (e.target as HTMLInputElement).files?.[0];
      if (!file) return;
      const reader = new FileReader();
      reader.onload = (ev) => {
        try {
          const data = JSON.parse(ev.target?.result as string);
          if (data.version === 1) {
            localStorage.setItem('openjarvis-conversations', JSON.stringify(data));
            useAppStore.getState().loadConversations();
            showSaved();
          }
        } catch {}
      };
      reader.readAsText(file);
    };
    input.click();
  };

  const [confirmClear, setConfirmClear] = useState(false);
  const handleClear = () => {
    if (!confirmClear) {
      setConfirmClear(true);
      setTimeout(() => setConfirmClear(false), 3000);
      return;
    }
    localStorage.removeItem('openjarvis-conversations');
    useAppStore.getState().loadConversations();
    setConfirmClear(false);
    showSaved();
  };

  return (
    <div className="flex-1 overflow-y-auto px-6 py-10">
      <div className="max-w-2xl mx-auto">
        <header className="mb-6">
          <div className="flex items-center justify-between gap-3">
            <h1 className="text-lg font-semibold" style={{ color: 'var(--color-text)' }}>
              Settings
            </h1>
            {saved && (
              <span className="flex items-center gap-1 text-xs px-2 py-1 rounded-full" style={{
                background: 'var(--color-accent-subtle)',
                color: 'var(--color-success)',
              }}>
                <Check size={12} /> Saved
              </span>
            )}
          </div>
          <p className="text-sm mt-2 max-w-2xl" style={{ color: 'var(--color-text-secondary)' }}>
            App preferences — appearance, model defaults, keyboard shortcuts, and data management.
          </p>
        </header>

        <div className="flex flex-col gap-4">
          {/* Appearance */}
          <Section title="Appearance">
            <SettingRow label="Theme" description="Choose how Ultron looks">
              <div className="flex gap-1 p-0.5 rounded-lg" style={{ background: 'var(--color-bg-secondary)' }}>
                {themeOptions.map((opt) => {
                  const isActive = settings.theme === opt.value;
                  return (
                    <button
                      key={opt.value}
                      onClick={() => { updateSettings({ theme: opt.value }); showSaved(); }}
                      className="flex items-center gap-1.5 px-3 py-1.5 rounded-md text-xs font-medium transition-colors cursor-pointer"
                      style={{
                        background: isActive ? 'var(--color-surface)' : 'transparent',
                        color: isActive ? 'var(--color-text)' : 'var(--color-text-tertiary)',
                        boxShadow: isActive ? 'var(--shadow-sm)' : 'none',
                      }}
                    >
                      <opt.icon size={14} />
                      {opt.label}
                    </button>
                  );
                })}
              </div>
            </SettingRow>
            <SettingRow label="Font size">
              <select
                value={settings.fontSize}
                onChange={(e) => { updateSettings({ fontSize: e.target.value as any }); showSaved(); }}
                className="text-sm px-3 py-1.5 rounded-lg outline-none cursor-pointer"
                style={{
                  background: 'var(--color-bg-secondary)',
                  color: 'var(--color-text)',
                  border: '1px solid var(--color-border)',
                }}
              >
                <option value="small">Small</option>
                <option value="default">Default</option>
                <option value="large">Large</option>
              </select>
            </SettingRow>
            <SettingRow
              label="Time zone"
              description={`Dates and times in answers use this zone. Now: ${resolveTimeZone(settings.timeZone)} (${utcOffsetLabel(resolveTimeZone(settings.timeZone))})`}
            >
              <select
                aria-label="Time zone"
                value={settings.timeZone}
                onChange={(e) => { updateSettings({ timeZone: e.target.value }); showSaved(); }}
                className="text-sm px-3 py-1.5 rounded-lg outline-none cursor-pointer max-w-[14rem]"
                style={{
                  background: 'var(--color-bg-secondary)',
                  color: 'var(--color-text)',
                  border: '1px solid var(--color-border)',
                }}
              >
                <option value="">Automatic ({deviceTimeZone()})</option>
                {timeZones.map((zone) => (
                  <option key={zone} value={zone}>{zone}</option>
                ))}
              </select>
            </SettingRow>
          </Section>

          {/* Floating orb */}
          <Section title="Floating orb">
            <SettingRow
              label="Show floating orb"
              description="Show the draggable orb on every page. On by default."
            >
              <div className="flex items-center gap-3">
                {orbOpen && (
                  <button
                    type="button"
                    onClick={() => { setOrbOpen(false); showSaved(); }}
                    className="text-sm underline cursor-pointer"
                    style={{ color: 'var(--color-text-secondary)' }}
                  >
                    Hide orb
                  </button>
                )}
                <button
                  type="button"
                  role="switch"
                  aria-checked={orbOpen}
                  aria-label="Show floating orb"
                  onClick={() => { setOrbOpen(!orbOpen); showSaved(); }}
                  className="relative inline-flex h-6 w-11 items-center rounded-full transition-colors cursor-pointer"
                  style={{ background: orbOpen ? 'var(--color-accent)' : 'var(--color-bg-tertiary)' }}
                >
                  <span
                    className="inline-block h-5 w-5 rounded-full bg-white transition-transform"
                    style={{ transform: orbOpen ? 'translateX(22px)' : 'translateX(2px)' }}
                  />
                </button>
              </div>
            </SettingRow>
            <SettingRow
              label="White orb"
              description="Use the white orb look. Off by default."
            >
              <button
                type="button"
                role="switch"
                aria-checked={orbSettings.white}
                aria-label="White orb"
                onClick={() => { setWhiteOrb(!orbSettings.white); showSaved(); }}
                className="relative inline-flex h-6 w-11 items-center rounded-full transition-colors cursor-pointer"
                style={{ background: orbSettings.white ? 'var(--color-accent)' : 'var(--color-bg-tertiary)' }}
              >
                <span
                  className="inline-block h-5 w-5 rounded-full bg-white transition-transform"
                  style={{ transform: orbSettings.white ? 'translateX(22px)' : 'translateX(2px)' }}
                />
              </button>
            </SettingRow>
            <p className="text-xs mt-3" style={{ color: 'var(--color-text-tertiary)' }}>
              The orb stays on after reload. Hide it any time; use the Show orb tab to bring it back. Hover for Quick settings, right-click to unmute, left-click for Voice Mode.
            </p>
          </Section>

          {/* Connection */}
          <Section title="Connection">
            <SettingRow label="Server status" description={serverInfo ? `${serverInfo.engine} / ${serverInfo.model}` : 'Not connected'}>
              <div className="flex items-center gap-2">
                <span
                  className="w-2 h-2 rounded-full"
                  style={{ background: healthy === true ? 'var(--color-success)' : healthy === false ? 'var(--color-error)' : 'var(--color-text-tertiary)' }}
                />
                <span className="text-xs" style={{ color: 'var(--color-text-secondary)' }}>
                  {healthy === true ? 'Connected' : healthy === false ? 'Disconnected' : 'Checking...'}
                </span>
              </div>
            </SettingRow>
            <SettingRow label="API URL" description="Set if backend runs on a different port or host">
              <input
                type="text"
                value={settings.apiUrl}
                onChange={(e) => { updateSettings({ apiUrl: e.target.value }); showSaved(); }}
                placeholder="http://localhost:8000"
                className="text-sm px-3 py-1.5 rounded-lg outline-none w-56"
                style={{
                  background: 'var(--color-bg-secondary)',
                  color: 'var(--color-text)',
                  border: '1px solid var(--color-border)',
                }}
              />
            </SettingRow>
            <SettingRow label="API key" description="Required only if the server was started with an API key">
              <input
                type="password"
                value={settings.apiKey}
                onChange={(e) => { updateSettings({ apiKey: e.target.value }); showSaved(); }}
                placeholder="OPENJARVIS_API_KEY"
                autoComplete="off"
                className="text-sm px-3 py-1.5 rounded-lg outline-none w-56"
                style={{
                  background: 'var(--color-bg-secondary)',
                  color: 'var(--color-text)',
                  border: '1px solid var(--color-border)',
                }}
              />
            </SettingRow>
          </Section>

          {/* Inference source */}
          <Section title="Inference source">
            <SettingRow label="Source" description="Where the app runs models. Applies after restart.">
              <select
                value={srcKind}
                onChange={(e) => { setSrcKind(e.target.value as InferenceSource['kind']); setSrcMsg(''); }}
                className="text-sm px-3 py-1.5 rounded-lg outline-none w-56"
                style={{ background: 'var(--color-bg-secondary)', color: 'var(--color-text)', border: '1px solid var(--color-border)' }}
              >
                <option value="ollama">Bundled Ollama (default)</option>
                <option value="custom">Custom OpenAI-compatible server</option>
              </select>
            </SettingRow>
            {srcKind === 'custom' && (
              <>
                <SettingRow label="Server URL" description="e.g. LM Studio: http://localhost:1234/v1">
                  <input type="text" value={customHost} onChange={(e) => { setCustomHost(e.target.value); setSrcMsg(''); }} placeholder="http://localhost:1234/v1"
                    className="text-sm px-3 py-1.5 rounded-lg outline-none w-56"
                    style={{ background: 'var(--color-bg-secondary)', color: 'var(--color-text)', border: '1px solid var(--color-border)' }} />
                </SettingRow>
                <SettingRow label="Model" description="Model id served by your endpoint">
                  <input type="text" value={customModel} onChange={(e) => { setCustomModel(e.target.value); setSrcMsg(''); }} placeholder="qwen2.5-7b-instruct"
                    className="text-sm px-3 py-1.5 rounded-lg outline-none w-56"
                    style={{ background: 'var(--color-bg-secondary)', color: 'var(--color-text)', border: '1px solid var(--color-border)' }} />
                </SettingRow>
                <SettingRow label="Server type" description="OpenAI-compatible engine">
                  <select value={customEngine} onChange={(e) => { setCustomEngine(e.target.value); setSrcMsg(''); }}
                    className="text-sm px-3 py-1.5 rounded-lg outline-none w-56"
                    style={{ background: 'var(--color-bg-secondary)', color: 'var(--color-text)', border: '1px solid var(--color-border)' }}>
                    <option value="lmstudio">LM Studio</option>
                    <option value="vllm">vLLM</option>
                    <option value="sglang">SGLang</option>
                    <option value="llamacpp">llama.cpp</option>
                    <option value="mlx">MLX</option>
                  </select>
                </SettingRow>
                <SettingRow label="API key (optional)" description="Only if your server requires one">
                  <input type="password" value={customKey} onChange={(e) => { setCustomKey(e.target.value); setSrcMsg(''); }} placeholder="leave blank if none"
                    className="text-sm px-3 py-1.5 rounded-lg outline-none w-56"
                    style={{ background: 'var(--color-bg-secondary)', color: 'var(--color-text)', border: '1px solid var(--color-border)' }} />
                </SettingRow>
              </>
            )}
            <SettingRow label="" description={srcMsg}>
              <button onClick={saveSource}
                className="text-sm px-3 py-1.5 rounded-lg outline-none cursor-pointer"
                style={{ background: 'var(--color-accent, var(--color-bg-tertiary))', color: 'var(--color-text)', border: '1px solid var(--color-border)' }}>
                Save inference source
              </button>
            </SettingRow>
          </Section>

          {/* Models */}
          <Section title="Models">
            <SettingRow label="Local models (Ollama)" description="Models available for local inference">
              <OllamaModelList />
            </SettingRow>
            <div className="text-xs mt-2 px-1" style={{ color: 'var(--color-text-tertiary)' }}>
              Run <code className="px-1 py-0.5 rounded text-[11px]" style={{ background: 'var(--color-bg-tertiary)' }}>ollama pull &lt;model-name&gt;</code> in your terminal to add more models
            </div>
            <div className="text-xs mt-3 px-1" style={{ color: 'var(--color-text-tertiary)' }}>
              Add cloud API keys in the API Keys section below. You can add more than one key for each provider.
            </div>
          </Section>

          {/* API Keys */}
          <Section title="API Keys">
            <CloudKeysManager />
          </Section>

          {/* Tools */}
          <Section title="Tools">
            <SettingRow label="Web Search" description="Tavily key for web search tool">
              <ApiKeyInput keyName="TAVILY_API_KEY" placeholder="tvly-..." toolName="web_search" />
            </SettingRow>
          </Section>

          {/* Memory */}
          <Section title="Memory">
            <MemoryStatusRow
              status={memoryStatus}
              onRetry={() => { void refreshMemoryStatus(); }}
              onBuild={() => { void buildMemoryBackendNow(); }}
              building={memoryBuilding}
              buildMessage={memoryBuildMsg}
            />
            <SettingRow label="Use memory context" description="Automatically inject relevant memories into conversations">
              <button
                onClick={() => {
                  const next = !memoryEnabled;
                  setMemoryEnabled(next);
                  try { localStorage.setItem('openjarvis-memory-enabled', String(next)); } catch {}
                  showSaved();
                }}
                className="relative w-11 h-6 rounded-full transition-colors cursor-pointer"
                style={{
                  background: memoryEnabled ? 'var(--color-accent)' : 'var(--color-bg-tertiary)',
                }}
              >
                <span
                  className="absolute top-0.5 left-0.5 w-5 h-5 rounded-full transition-transform bg-white"
                  style={{
                    transform: memoryEnabled ? 'translateX(20px)' : 'translateX(0)',
                    boxShadow: '0 1px 3px rgba(0,0,0,0.2)',
                  }}
                />
              </button>
            </SettingRow>
            <SettingRow label="Memory backend" description="Which retrieval engine to use">
              <select
                value={memoryBackend}
                onChange={(e) => {
                  setMemoryBackend(e.target.value);
                  try { localStorage.setItem('openjarvis-memory-backend', e.target.value); } catch {}
                  showSaved();
                }}
                className="text-sm px-3 py-1.5 rounded-lg outline-none cursor-pointer"
                style={{
                  background: 'var(--color-bg-secondary)',
                  color: 'var(--color-text)',
                  border: '1px solid var(--color-border)',
                }}
              >
                <option value="sqlite">sqlite</option>
                <option value="faiss">faiss</option>
                <option value="bm25">bm25</option>
                <option value="colbert">colbert</option>
                <option value="hybrid">hybrid</option>
              </select>
            </SettingRow>
            <SettingRow label="Results to inject" description={`${memoryTopK}`}>
              <input
                type="range"
                min="1"
                max="20"
                step="1"
                value={memoryTopK}
                onChange={(e) => {
                  const v = parseInt(e.target.value);
                  setMemoryTopK(v);
                  try { localStorage.setItem('openjarvis-memory-top-k', String(v)); } catch {}
                  showSaved();
                }}
                className="w-32 cursor-pointer accent-[var(--color-accent)]"
              />
            </SettingRow>
            <SettingRow label="Min relevance score" description={`${memoryMinScore}`}>
              <input
                type="range"
                min="0"
                max="1"
                step="0.05"
                value={memoryMinScore}
                onChange={(e) => {
                  const v = parseFloat(e.target.value);
                  setMemoryMinScore(v);
                  try { localStorage.setItem('openjarvis-memory-min-score', String(v)); } catch {}
                  showSaved();
                }}
                className="w-32 cursor-pointer accent-[var(--color-accent)]"
              />
            </SettingRow>
            <SettingRow label="Max context tokens" description={`${memoryMaxTokens}`}>
              <input
                type="range"
                min="256"
                max="8192"
                step="256"
                value={memoryMaxTokens}
                onChange={(e) => {
                  const v = parseInt(e.target.value);
                  setMemoryMaxTokens(v);
                  try { localStorage.setItem('openjarvis-memory-max-tokens', String(v)); } catch {}
                  showSaved();
                }}
                className="w-32 cursor-pointer accent-[var(--color-accent)]"
              />
            </SettingRow>
          </Section>

          {/* Model defaults */}
          <Section title="Model Defaults">
            <SettingRow label="Temperature" description={`${settings.temperature}`}>
              <input
                type="range"
                min="0"
                max="2"
                step="0.1"
                value={settings.temperature}
                onChange={(e) => { updateSettings({ temperature: parseFloat(e.target.value) }); showSaved(); }}
                className="w-32 cursor-pointer accent-[var(--color-accent)]"
              />
            </SettingRow>
            <SettingRow label="Max tokens" description={`${settings.maxTokens}`}>
              <input
                type="range"
                min="256"
                max="32768"
                step="256"
                value={settings.maxTokens}
                onChange={(e) => { updateSettings({ maxTokens: parseInt(e.target.value) }); showSaved(); }}
                className="w-32 cursor-pointer accent-[var(--color-accent)]"
              />
            </SettingRow>
          </Section>

          {/* Speech */}
          <Section title="Speech">
            <SettingRow label="Speech-to-Text" description="Enable microphone input for voice dictation">
              <button
                onClick={() => { updateSettings({ speechEnabled: !settings.speechEnabled }); showSaved(); }}
                className="relative w-11 h-6 rounded-full transition-colors cursor-pointer"
                style={{
                  background: settings.speechEnabled ? 'var(--color-accent)' : 'var(--color-bg-tertiary)',
                }}
              >
                <span
                  className="absolute top-0.5 left-0.5 w-5 h-5 rounded-full transition-transform bg-white"
                  style={{
                    transform: settings.speechEnabled ? 'translateX(20px)' : 'translateX(0)',
                    boxShadow: '0 1px 3px rgba(0,0,0,0.2)',
                  }}
                />
              </button>
            </SettingRow>
            <SettingRow label="Text-to-Speech" description="Show a read-aloud button on assistant replies">
              <button
                onClick={() => { updateSettings({ voiceOutputEnabled: !settings.voiceOutputEnabled }); showSaved(); }}
                className="relative w-11 h-6 rounded-full transition-colors cursor-pointer"
                style={{
                  background: settings.voiceOutputEnabled ? 'var(--color-accent)' : 'var(--color-bg-tertiary)',
                }}
              >
                <span
                  className="absolute top-0.5 left-0.5 w-5 h-5 rounded-full transition-transform bg-white"
                  style={{
                    transform: settings.voiceOutputEnabled ? 'translateX(20px)' : 'translateX(0)',
                    boxShadow: '0 1px 3px rgba(0,0,0,0.2)',
                  }}
                />
              </button>
            </SettingRow>
            <SettingRow label="Speak replies automatically" description="Read every assistant reply aloud as soon as it finishes">
              <button
                onClick={() => { updateSettings({ voiceAutoplay: !settings.voiceAutoplay }); showSaved(); }}
                disabled={!settings.voiceOutputEnabled}
                className="relative w-11 h-6 rounded-full transition-colors cursor-pointer"
                style={{
                  background: settings.voiceAutoplay && settings.voiceOutputEnabled ? 'var(--color-accent)' : 'var(--color-bg-tertiary)',
                  opacity: settings.voiceOutputEnabled ? 1 : 0.4,
                  cursor: settings.voiceOutputEnabled ? 'pointer' : 'default',
                }}
              >
                <span
                  className="absolute top-0.5 left-0.5 w-5 h-5 rounded-full transition-transform bg-white"
                  style={{
                    transform: settings.voiceAutoplay && settings.voiceOutputEnabled ? 'translateX(20px)' : 'translateX(0)',
                    boxShadow: '0 1px 3px rgba(0,0,0,0.2)',
                  }}
                />
              </button>
            </SettingRow>
            <SettingRow label="Voice" description="Backend and voice used for spoken replies">
              <div className="flex items-center gap-2">
                <span
                  className="w-2 h-2 rounded-full"
                  style={{
                    background: ttsBackend?.available ? 'var(--color-success)' : 'var(--color-text-tertiary)',
                  }}
                />
                <span className="text-xs" style={{ color: 'var(--color-text-secondary)' }}>
                  {ttsBackend === null ? 'Checking...'
                    : ttsBackend.available ? `${ttsBackend.backend}${ttsBackend.voice_id ? ` / ${ttsBackend.voice_id}` : ''}`
                    : 'Not configured'}
                </span>
              </div>
            </SettingRow>
            <SettingRow label="Backend status" description="Requires Whisper, Deepgram, or another speech backend">
              <div className="flex items-center gap-2">
                <span
                  className="w-2 h-2 rounded-full"
                  style={{
                    background: speechBackendAvailable === true ? 'var(--color-success)'
                      : speechBackendAvailable === false ? 'var(--color-text-tertiary)'
                      : 'var(--color-text-tertiary)',
                  }}
                />
                <span className="text-xs" style={{ color: 'var(--color-text-secondary)' }}>
                  {speechBackendAvailable === null ? 'Checking...'
                    : speechBackendAvailable ? 'Available'
                    : 'Not configured'}
                </span>
              </div>
            </SettingRow>
            {!speechBackendAvailable && speechBackendAvailable !== null && (
              <div className="text-xs mt-2 px-1" style={{ color: 'var(--color-text-tertiary)' }}>
                Set up a speech backend to use voice input.
                See the <a href="https://pixels-ux.github.io/OpenUltron/user-guide/tools/" target="_blank" rel="noopener noreferrer" style={{ color: 'var(--color-accent)' }}>documentation</a> for details.
              </div>
            )}
          </Section>

          {/* Full access mode */}
          <Section title="Full access mode">
            <FullAccessSection />
          </Section>

          {/* Call assistant */}
          <Section title="Call assistant">
            <CallAssistantSection />
          </Section>

          {/* To-dos */}
          <Section title="To-dos">
            <TodosSection />
          </Section>

          {/* Data */}
          <Section title="Data">
            <SettingRow label="Conversations" description={`${conversations.length} stored locally`}>
              <div className="flex gap-2">
                <button
                  onClick={handleExport}
                  className="flex items-center gap-1.5 px-3 py-1.5 rounded-lg text-xs font-medium transition-colors cursor-pointer"
                  style={{ background: 'var(--color-bg-secondary)', color: 'var(--color-text-secondary)', border: '1px solid var(--color-border)' }}
                  onMouseEnter={(e) => (e.currentTarget.style.background = 'var(--color-bg-tertiary)')}
                  onMouseLeave={(e) => (e.currentTarget.style.background = 'var(--color-bg-secondary)')}
                >
                  <Download size={12} /> Export
                </button>
                <button
                  onClick={handleImport}
                  className="flex items-center gap-1.5 px-3 py-1.5 rounded-lg text-xs font-medium transition-colors cursor-pointer"
                  style={{ background: 'var(--color-bg-secondary)', color: 'var(--color-text-secondary)', border: '1px solid var(--color-border)' }}
                  onMouseEnter={(e) => (e.currentTarget.style.background = 'var(--color-bg-tertiary)')}
                  onMouseLeave={(e) => (e.currentTarget.style.background = 'var(--color-bg-secondary)')}
                >
                  <Upload size={12} /> Import
                </button>
              </div>
            </SettingRow>
            <SettingRow label="Clear all data" description="Permanently delete all conversations">
              <button
                onClick={handleClear}
                className="flex items-center gap-1.5 px-3 py-1.5 rounded-lg text-xs font-medium transition-colors cursor-pointer"
                style={{
                  color: confirmClear ? 'white' : 'var(--color-error)',
                  background: confirmClear ? 'var(--color-error)' : 'transparent',
                  border: '1px solid var(--color-error)',
                }}
                onMouseEnter={(e) => { if (!confirmClear) e.currentTarget.style.background = 'rgba(220,38,38,0.1)'; }}
                onMouseLeave={(e) => { if (!confirmClear) e.currentTarget.style.background = 'transparent'; }}
              >
                <Trash2 size={12} /> {confirmClear ? 'Click again to confirm' : 'Clear'}
              </button>
            </SettingRow>
          </Section>

          {/* Updates */}
          <Section title="Updates">
            <SettingRow label="Auto-update" description="Check for new desktop builds automatically every 30 minutes">
              <button
                onClick={() => handleAutoUpdateToggle(!autoUpdateEnabled)}
                className="relative inline-flex h-5 w-9 items-center rounded-full transition-colors"
                style={{ background: autoUpdateEnabled ? 'var(--color-accent)' : 'var(--color-bg-tertiary)', border: '1px solid var(--color-border)' }}
              >
                <span
                  className="inline-block h-3.5 w-3.5 rounded-full transition-transform"
                  style={{
                    background: 'white',
                    transform: autoUpdateEnabled ? 'translateX(18px)' : 'translateX(2px)',
                  }}
                />
              </button>
            </SettingRow>
            <SettingRow label="Check for updates" description="Manually check for a new version right now">
              <button
                onClick={handleCheckNow}
                className="flex items-center gap-1.5 px-3 py-1.5 rounded-lg text-xs font-medium transition-colors"
                style={{ background: 'var(--color-bg-tertiary)', border: '1px solid var(--color-border)', color: 'var(--color-text)', cursor: 'pointer' }}
                disabled={updateCheckState === 'checking'}
              >
                <RefreshCw size={12} className={updateCheckState === 'checking' ? 'animate-spin' : ''} />
                {updateCheckState === 'checking' && 'Checking...'}
                {updateCheckState === 'available' && 'Update available — see banner above'}
                {updateCheckState === 'latest' && 'Already up to date'}
                {updateCheckState === 'idle' && 'Check now'}
              </button>
            </SettingRow>
          </Section>

          {/* About */}
          <Section title="About">
            <div className="text-sm" style={{ color: 'var(--color-text-secondary)' }}>
              <p className="mb-2">
                <span className="font-semibold" style={{ color: 'var(--color-text)' }}>Ultron</span> — Programming abstractions for on-device AI.
              </p>
              <p className="text-xs" style={{ color: 'var(--color-text-tertiary)' }}>
                Part of Intelligence Per Watt, a research initiative at Stanford SAIL.
              </p>
              <div className="flex gap-3 mt-3 text-xs">
                <a
                  href="https://openjarvis.stanford.edu/"
                  target="_blank"
                  rel="noopener noreferrer"
                  style={{ color: 'var(--color-accent)' }}
                >
                  Project site
                </a>
                <a
                  href="https://pixels-ux.github.io/OpenUltron/"
                  target="_blank"
                  rel="noopener noreferrer"
                  style={{ color: 'var(--color-accent)' }}
                >
                  Documentation
                </a>
              </div>
            </div>
          </Section>
        </div>
      </div>
    </div>
  );
}
