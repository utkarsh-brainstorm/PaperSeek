import React, { useEffect, useRef, useState } from 'react';
import {
  Archive,
  Check,
  CheckCircle2,
  Cpu,
  Download,
  FolderOpen,
  HardDrive,
  Info,
  Layers,
  Loader2,
  RefreshCw,
  ShieldCheck,
  Sparkles,
  Trash2,
  Upload,
} from 'lucide-react';
import { api } from '../services/api';
import type {
  AppSettings,
  ModelsStatusResponse,
  SnapshotImportResponse,
  SnapshotInspectResponse,
  StorageBreakdown,
} from '../types';

interface SettingsViewProps {
  onThemeChange: (theme: 'light' | 'dark') => void;
}

function formatBytes(bytes: number): string {
  if (!bytes || bytes <= 0) return '0 B';
  if (bytes < 1024) return `${bytes} B`;
  if (bytes < 1024 * 1024) return `${(bytes / 1024).toFixed(1)} KB`;
  if (bytes < 1024 * 1024 * 1024) return `${(bytes / (1024 * 1024)).toFixed(2)} MB`;
  return `${(bytes / (1024 * 1024 * 1024)).toFixed(2)} GB`;
}

export const SettingsView: React.FC<SettingsViewProps> = ({ onThemeChange }) => {
  const [settings, setSettings] = useState<AppSettings | null>(null);
  const [saving, setSaving] = useState(false);
  const [savedToast, setSavedToast] = useState(false);

  const [storage, setStorage] = useState<StorageBreakdown | null>(null);
  const [modelsInfo, setModelsInfo] = useState<ModelsStatusResponse | null>(null);
  const [emptyingTrash, setEmptyingTrash] = useState(false);

  const [setupPack, setSetupPack] = useState<'hi+en' | 'en'>('hi+en');
  const [setupHw, setSetupHw] = useState<'auto' | 'dedicated' | 'integrated' | 'cpu'>('auto');

  const [exportingSnapshot, setExportingSnapshot] = useState(false);
  const [snapshotInfo, setSnapshotInfo] = useState<{
    filename: string;
    path: string;
    size_bytes: number;
    counts?: Record<string, number>;
    download_url: string;
  } | null>(null);

  const snapshotInputRef = useRef<HTMLInputElement | null>(null);
  const [selectedSnapshotFile, setSelectedSnapshotFile] = useState<File | null>(null);
  const [selectedSnapshotPath, setSelectedSnapshotPath] = useState<string>('');
  const [inspecting, setInspecting] = useState(false);
  const [inspection, setInspection] = useState<SnapshotInspectResponse | null>(null);
  const [importMode, setImportMode] = useState<'merge' | 'mirror'>('merge');
  const [importingSnapshot, setImportingSnapshot] = useState(false);
  const [importSummary, setImportSummary] = useState<SnapshotImportResponse | null>(null);

  const loadAll = async () => {
    try {
      const [s, st, m] = await Promise.all([
        api.getSettings(),
        api.getStorageBreakdown(),
        api.getModelsStatus(),
      ]);
      setSettings(s);
      setSetupPack(s.ocr_lang === 'en' ? 'en' : 'hi+en');
      setSetupHw(s.hardware_mode || 'auto');
      setStorage(st);
      setModelsInfo(m);
    } catch (err) {
      console.error(err);
    }
  };

  useEffect(() => {
    loadAll();
  }, []);

  // Poll model setup progress while running
  useEffect(() => {
    if (modelsInfo?.setup_state?.status !== 'running') return;
    const t = window.setInterval(async () => {
      try {
        const m = await api.getModelsStatus();
        setModelsInfo(m);
        if (m.setup_state.status !== 'running') {
          const st = await api.getStorageBreakdown();
          setStorage(st);
        }
      } catch {
        // ignore
      }
    }, 1000);
    return () => window.clearInterval(t);
  }, [modelsInfo?.setup_state?.status]);

  const handleSave = async () => {
    if (!settings) return;
    setSaving(true);
    try {
      const updated = await api.updateSettings(settings);
      setSettings(updated);
      onThemeChange(updated.theme);
      setSavedToast(true);
      setTimeout(() => setSavedToast(false), 2500);
    } finally {
      setSaving(false);
    }
  };

  const handleSetupModels = async () => {
    try {
      await api.setupModels(setupPack, setupHw);
      const [m, s] = await Promise.all([api.getModelsStatus(), api.getSettings()]);
      setModelsInfo(m);
      setSettings(s);
    } catch (err: any) {
      alert(err?.message || 'Failed to start model setup');
    }
  };

  const handleDeleteModel = async (modelId: string) => {
    try {
      await api.deleteModel(modelId);
      const [m, st] = await Promise.all([api.getModelsStatus(), api.getStorageBreakdown()]);
      setModelsInfo(m);
      setStorage(st);
    } catch (err: any) {
      alert(err?.message || 'Could not remove model');
    }
  };

  const handleEmptyTrash = async () => {
    setEmptyingTrash(true);
    try {
      await api.emptyStorageTrash();
      setStorage(await api.getStorageBreakdown());
    } finally {
      setEmptyingTrash(false);
    }
  };

  const handleExportSnapshot = async () => {
    setExportingSnapshot(true);
    try {
      const res = await api.exportSnapshot();
      setSnapshotInfo(res);
      setStorage(await api.getStorageBreakdown());
    } catch (err: any) {
      alert(err?.message || 'Snapshot export failed');
    } finally {
      setExportingSnapshot(false);
    }
  };

  const handleInspectFile = async (file: File) => {
    setSelectedSnapshotFile(file);
    setSelectedSnapshotPath('');
    setImportSummary(null);
    setInspecting(true);
    try {
      const info = await api.inspectSnapshot(file);
      setInspection(info);
    } catch (err: any) {
      setInspection(null);
      alert(err?.message || 'Invalid snapshot ZIP');
    } finally {
      setInspecting(false);
    }
  };

  const handlePickNativeSnapshot = async () => {
    const picked = await window.pywebview?.api?.pick_snapshot_zip?.();
    if (!picked || picked.length === 0) return;
    setSelectedSnapshotFile(null);
    setSelectedSnapshotPath(picked[0]);
    setImportSummary(null);
    setInspecting(true);
    try {
      const info = await api.inspectSnapshotPath(picked[0]);
      setInspection(info);
    } catch (err: any) {
      setInspection(null);
      alert(err?.message || 'Invalid snapshot ZIP');
    } finally {
      setInspecting(false);
    }
  };

  const handleImportSnapshot = async () => {
    if (!inspection) return;
    if (
      importMode === 'mirror' &&
      !window.confirm(
        'Mirror mode replaces your current local workspace with the snapshot (your current data will be archived into trash). Continue?'
      )
    ) {
      return;
    }
    setImportingSnapshot(true);
    try {
      const res = selectedSnapshotPath
        ? await api.importSnapshotPath(selectedSnapshotPath, importMode)
        : selectedSnapshotFile
        ? await api.importSnapshot(selectedSnapshotFile, importMode)
        : null;
      if (res) {
        setImportSummary(res);
        setStorage(await api.getStorageBreakdown());
      }
    } catch (err: any) {
      alert(err?.message || 'Snapshot import failed');
    } finally {
      setImportingSnapshot(false);
    }
  };

  if (!settings) {
    return <div className="p-8 text-sm text-zinc-500">Loading settings...</div>;
  }

  const hasNativePicker = Boolean(window.pywebview?.api?.pick_snapshot_zip);
  const setupRunning = modelsInfo?.setup_state?.status === 'running';

  return (
    <div className="flex-1 overflow-y-auto px-6 py-6 select-text">
      <div className="max-w-3xl mx-auto space-y-8">
        <div>
          <h1 className="text-xl font-semibold tracking-tight text-zinc-900 dark:text-zinc-100">
            Settings, Models &amp; Backup Snapshot
          </h1>
          <p className="text-xs text-zinc-500 mt-0.5">
            All processing runs offline on your local machine with zero telemetry or cloud uploads.
          </p>
        </div>

        {/* OCR & Hardware Processing Settings */}
        <section className="p-5 rounded-xl border border-zinc-200 dark:border-zinc-800 bg-white dark:bg-zinc-900 space-y-4">
          <h2 className="text-sm font-semibold text-zinc-900 dark:text-zinc-100">
            OCR &amp; Document Processing
          </h2>

          <div className="grid grid-cols-1 sm:grid-cols-2 gap-4 text-xs">
            <div>
              <label className="block font-medium text-zinc-700 dark:text-zinc-300 mb-1">
                Primary OCR Engine
              </label>
              <select
                value={settings.ocr_engine}
                onChange={(e) => setSettings({ ...settings, ocr_engine: e.target.value })}
                className="w-full px-3 py-2 rounded-lg border border-zinc-200 dark:border-zinc-700 bg-zinc-50 dark:bg-zinc-950"
              >
                <option value="auto">Auto (PaddleOCR 3.x + Tesseract Fallback)</option>
                <option value="paddle">PaddleOCR 3.x Only</option>
                <option value="tesseract">Tesseract OCR (eng+hin)</option>
              </select>
            </div>

            <div>
              <label className="block font-medium text-zinc-700 dark:text-zinc-300 mb-1">
                OCR Languages
              </label>
              <select
                value={settings.ocr_lang}
                onChange={(e) => setSettings({ ...settings, ocr_lang: e.target.value })}
                className="w-full px-3 py-2 rounded-lg border border-zinc-200 dark:border-zinc-700 bg-zinc-50 dark:bg-zinc-950"
              >
                <option value="hi+en">Hindi + English (Mixed)</option>
                <option value="hi">Hindi (Devanagari + Numbers)</option>
                <option value="en">English Only</option>
              </select>
            </div>

            <div>
              <label className="block font-medium text-zinc-700 dark:text-zinc-300 mb-1">
                PDF Render DPI
              </label>
              <select
                value={settings.render_dpi}
                onChange={(e) => setSettings({ ...settings, render_dpi: Number(e.target.value) })}
                className="w-full px-3 py-2 rounded-lg border border-zinc-200 dark:border-zinc-700 bg-zinc-50 dark:bg-zinc-950"
              >
                <option value={150}>150 DPI (Fast)</option>
                <option value={200}>200 DPI (Balanced — Recommended)</option>
                <option value={300}>300 DPI (High Detail)</option>
              </select>
            </div>

            <div>
              <label className="block font-medium text-zinc-700 dark:text-zinc-300 mb-1">
                Interface Theme
              </label>
              <select
                value={settings.theme}
                onChange={(e) => {
                  const t = e.target.value as 'light' | 'dark';
                  setSettings({ ...settings, theme: t });
                  onThemeChange(t);
                }}
                className="w-full px-3 py-2 rounded-lg border border-zinc-200 dark:border-zinc-700 bg-zinc-50 dark:bg-zinc-950"
              >
                <option value="light">Light</option>
                <option value="dark">Dark</option>
              </select>
            </div>

            <div>
              <label className="block font-medium text-zinc-700 dark:text-zinc-300 mb-1">
                Hardware Acceleration Mode
              </label>
              <select
                value={settings.hardware_mode || 'auto'}
                onChange={(e) => {
                  const hm = e.target.value as 'auto' | 'dedicated' | 'integrated' | 'cpu';
                  setSettings({
                    ...settings,
                    hardware_mode: hm,
                    use_gpu: hm !== 'cpu',
                  });
                }}
                className="w-full px-3 py-2 rounded-lg border border-zinc-200 dark:border-zinc-700 bg-zinc-50 dark:bg-zinc-950"
              >
                <option value="auto">Auto (Dedicated GPU &gt; Integrated &gt; CPU)</option>
                <option value="dedicated">Dedicated GPU (NVIDIA CUDA)</option>
                <option value="integrated">Integrated GPU / Host Assisted</option>
                <option value="cpu">CPU Only</option>
              </select>
            </div>
          </div>

          {settings.hardware_profile && (
            <div className="p-3 rounded-lg bg-zinc-50 dark:bg-zinc-950 border border-zinc-200 dark:border-zinc-800 text-xs flex flex-wrap items-center justify-between gap-2">
              <div className="flex items-center gap-2">
                <Cpu className="w-4 h-4 text-zinc-500" />
                <span>
                  Active Hardware: <strong>{settings.hardware_profile.resolved_label}</strong>
                </span>
              </div>
              <div className="text-[11px] text-zinc-500">
                {settings.hardware_profile.has_dedicated_gpu && (
                  <span className="mr-3">
                    dGPU: {settings.hardware_profile.dedicated_gpu_name} (
                    {settings.hardware_profile.dedicated_gpu_vram_mb} MB)
                  </span>
                )}
                {settings.hardware_profile.has_integrated_gpu && (
                  <span>iGPU: {settings.hardware_profile.integrated_gpu_name}</span>
                )}
              </div>
            </div>
          )}

          <div className="space-y-2 pt-1 text-xs">
            <label className="flex items-center gap-2.5 cursor-pointer">
              <input
                type="checkbox"
                checked={settings.enable_preprocessing}
                onChange={(e) =>
                  setSettings({ ...settings, enable_preprocessing: e.target.checked })
                }
              />
              <span>Automatic image preprocessing (deskew, contrast enhancement, quality checks)</span>
            </label>
            <label className="flex items-center gap-2.5 cursor-pointer">
              <input
                type="checkbox"
                checked={Boolean(settings.enable_clustering)}
                onChange={(e) =>
                  setSettings({ ...settings, enable_clustering: e.target.checked })
                }
              />
              <span>
                Link &amp; cluster related student documents automatically after indexing (optional)
              </span>
            </label>

            <div className="mt-3 p-3.5 rounded-lg border border-amber-200 dark:border-amber-900/70 bg-amber-50/70 dark:bg-amber-950/30 space-y-2.5">
              <div className="flex items-center justify-between gap-2">
                <span className="font-semibold text-amber-900 dark:text-amber-200">
                  Experimental School Workflows (CPU ONNX Inference)
                </span>
                <span className="text-[10px] font-medium px-2 py-0.5 rounded-full bg-amber-100 text-amber-800 dark:bg-amber-900/60 dark:text-amber-200">
                  Experimental
                </span>
              </div>
              <p className="text-[11px] text-amber-800/90 dark:text-amber-300/90 leading-relaxed">
                This feature is designed for custom workflows in school document management, so users
                should not have high expectations from them.
              </p>
              <label className="flex items-center gap-2.5 cursor-pointer text-zinc-800 dark:text-zinc-200">
                <input
                  type="checkbox"
                  checked={Boolean(settings.enable_experimental_classifier)}
                  onChange={(e) =>
                    setSettings({
                      ...settings,
                      enable_experimental_classifier: e.target.checked,
                    })
                  }
                />
                <span>
                  Enable experimental 4-class document classifier (Aadhar / TC / Samagra / Marksheet,
                  0–100 confidence) after OCR on CPU
                </span>
              </label>
              <label className="flex items-center gap-2.5 cursor-pointer text-zinc-800 dark:text-zinc-200">
                <input
                  type="checkbox"
                  checked={Boolean(settings.enable_experimental_extractor)}
                  onChange={(e) =>
                    setSettings({
                      ...settings,
                      enable_experimental_extractor: e.target.checked,
                    })
                  }
                />
                <span>
                  Enable experimental structured table extraction for Aadhar &amp; Samagra documents
                  into SQLite
                </span>
              </label>
            </div>
          </div>

          <div className="pt-2 flex items-center gap-3">
            <button
              onClick={handleSave}
              disabled={saving}
              className="inline-flex items-center gap-1.5 px-4 py-2 rounded-lg text-xs font-medium bg-zinc-900 text-white dark:bg-zinc-100 dark:text-zinc-900"
            >
              {saving ? <Loader2 className="w-3.5 h-3.5 animate-spin" /> : <Check className="w-3.5 h-3.5" />}
              Save Settings
            </button>
            {savedToast && (
              <span className="text-xs text-emerald-600 dark:text-emerald-400">Saved!</span>
            )}
          </div>
        </section>

        {/* On-Demand Models & Compute Setup */}
        <section className="p-5 rounded-xl border border-zinc-200 dark:border-zinc-800 bg-white dark:bg-zinc-900 space-y-4">
          <div className="flex items-center justify-between gap-2">
            <div className="flex items-center gap-2">
              <Sparkles className="w-4 h-4 text-zinc-500" />
              <h2 className="text-sm font-semibold text-zinc-900 dark:text-zinc-100">
                On-Demand OCR Models &amp; Setup
              </h2>
            </div>
            {modelsInfo && (
              <span
                className={`text-[11px] font-medium px-2 py-0.5 rounded-full ${
                  modelsInfo.ready_for_hi_en || modelsInfo.ready_for_en
                    ? 'bg-emerald-50 text-emerald-700 dark:bg-emerald-950/60 dark:text-emerald-300'
                    : 'bg-amber-50 text-amber-700 dark:bg-amber-950/60 dark:text-amber-300'
                }`}
              >
                {modelsInfo.ready_for_hi_en
                  ? 'Hindi + English Models Ready'
                  : modelsInfo.ready_for_en
                  ? 'English Models Ready'
                  : 'Download Required Before First OCR'}
              </span>
            )}
          </div>

          <p className="text-xs text-zinc-500">
            The installer stays lightweight by downloading OCR models on demand after installation.
            Models are stored at{' '}
            <code className="px-1.5 py-0.5 rounded bg-zinc-100 dark:bg-zinc-800">
              {modelsInfo?.models_dir || '...'}
            </code>
          </p>

          <div className="grid grid-cols-1 sm:grid-cols-2 gap-3 text-xs">
            <div>
              <label className="block font-medium text-zinc-700 dark:text-zinc-300 mb-1">
                Model Language Pack
              </label>
              <select
                value={setupPack}
                onChange={(e) => setSetupPack(e.target.value as 'hi+en' | 'en')}
                className="w-full px-3 py-2 rounded-lg border border-zinc-200 dark:border-zinc-700 bg-zinc-50 dark:bg-zinc-950"
              >
                <option value="hi+en">Hindi + English Pack (~13 MB)</option>
                <option value="en">English Only Pack (~13 MB)</option>
              </select>
            </div>
            <div>
              <label className="block font-medium text-zinc-700 dark:text-zinc-300 mb-1">
                Target Compute Profile
              </label>
              <select
                value={setupHw}
                onChange={(e) =>
                  setSetupHw(e.target.value as 'auto' | 'dedicated' | 'integrated' | 'cpu')
                }
                className="w-full px-3 py-2 rounded-lg border border-zinc-200 dark:border-zinc-700 bg-zinc-50 dark:bg-zinc-950"
              >
                <option value="auto">Auto Detect (Recommended)</option>
                <option value="cpu">CPU Only</option>
                <option value="integrated">Integrated GPU</option>
                <option value="dedicated">Dedicated GPU (CUDA)</option>
              </select>
            </div>
          </div>

          {modelsInfo && (
            <div className="space-y-2 text-xs">
              {modelsInfo.models.map((m) => (
                <div
                  key={m.id}
                  className="p-3 rounded-lg border border-zinc-200 dark:border-zinc-800 bg-zinc-50 dark:bg-zinc-950 flex items-center justify-between gap-3"
                >
                  <div className="min-w-0">
                    <div className="font-medium text-zinc-900 dark:text-zinc-100 flex items-center gap-2">
                      <span>{m.title}</span>
                      <span
                        className={`text-[10px] px-1.5 py-0.5 rounded ${
                          m.installed
                            ? 'bg-emerald-100 text-emerald-800 dark:bg-emerald-950 dark:text-emerald-300'
                            : 'bg-zinc-200 text-zinc-600 dark:bg-zinc-800 dark:text-zinc-400'
                        }`}
                      >
                        {m.installed ? formatBytes(m.size_bytes) : `~${m.approx_mb} MB (Not downloaded)`}
                      </span>
                    </div>
                    <div className="text-[11px] text-zinc-500 mt-0.5 truncate">{m.description}</div>
                  </div>
                  {m.installed && (
                    <button
                      onClick={() => handleDeleteModel(m.id)}
                      title="Remove cached model from disk"
                      className="p-1.5 rounded-md text-zinc-400 hover:text-red-600 hover:bg-red-50 dark:hover:bg-red-950/40"
                    >
                      <Trash2 className="w-3.5 h-3.5" />
                    </button>
                  )}
                </div>
              ))}
            </div>
          )}

          <div className="flex flex-wrap items-center gap-3">
            <button
              onClick={handleSetupModels}
              disabled={setupRunning}
              className="inline-flex items-center gap-1.5 px-3.5 py-2 rounded-lg text-xs font-medium bg-zinc-900 text-white dark:bg-zinc-100 dark:text-zinc-900 disabled:opacity-60"
            >
              {setupRunning ? (
                <Loader2 className="w-3.5 h-3.5 animate-spin" />
              ) : (
                <Download className="w-3.5 h-3.5" />
              )}
              {setupRunning ? 'Setting up OCR Models...' : 'Download & Configure Selected Models'}
            </button>
            {modelsInfo?.setup_state?.message && (
              <span className="text-xs text-zinc-600 dark:text-zinc-400">
                {modelsInfo.setup_state.message}
                {modelsInfo.setup_state.status === 'error' && `: ${modelsInfo.setup_state.error}`}
              </span>
            )}
          </div>
        </section>

        {/* Storage Locations & Space Breakdown */}
        <section className="p-5 rounded-xl border border-zinc-200 dark:border-zinc-800 bg-white dark:bg-zinc-900 space-y-4">
          <div className="flex items-center justify-between">
            <div className="flex items-center gap-2">
              <HardDrive className="w-4 h-4 text-zinc-500" />
              <h2 className="text-sm font-semibold text-zinc-900 dark:text-zinc-100">
                Storage Directory &amp; Disk Space Used
              </h2>
            </div>
            <button
              onClick={loadAll}
              className="inline-flex items-center gap-1 text-xs text-zinc-500 hover:text-zinc-900 dark:hover:text-zinc-100"
            >
              <RefreshCw className="w-3.5 h-3.5" />
              Refresh
            </button>
          </div>

          {storage && (
            <div className="space-y-3 text-xs">
              <div className="grid grid-cols-1 sm:grid-cols-3 gap-3">
                <div className="p-3 rounded-lg bg-zinc-50 dark:bg-zinc-950 border border-zinc-200 dark:border-zinc-800">
                  <div className="text-[11px] text-zinc-500">Workspace &amp; Scans</div>
                  <div className="text-base font-semibold mt-0.5">
                    {formatBytes(storage.data_size_bytes)}
                  </div>
                  <div className="text-[10px] font-mono text-zinc-400 truncate mt-1" title={storage.data_dir}>
                    {storage.data_dir}
                  </div>
                </div>
                <div className="p-3 rounded-lg bg-zinc-50 dark:bg-zinc-950 border border-zinc-200 dark:border-zinc-800">
                  <div className="text-[11px] text-zinc-500">OCR Models</div>
                  <div className="text-base font-semibold mt-0.5">
                    {formatBytes(storage.models_size_bytes)}
                  </div>
                  <div className="text-[10px] font-mono text-zinc-400 truncate mt-1" title={storage.models_dir}>
                    {storage.models_dir}
                  </div>
                </div>
                <div className="p-3 rounded-lg bg-zinc-50 dark:bg-zinc-950 border border-zinc-200 dark:border-zinc-800">
                  <div className="text-[11px] text-zinc-500">Application Runtime</div>
                  <div className="text-base font-semibold mt-0.5">
                    {formatBytes(storage.install_size_bytes)}
                  </div>
                  <div className="text-[10px] font-mono text-zinc-400 truncate mt-1" title={storage.install_dir}>
                    {storage.install_dir}
                  </div>
                </div>
              </div>

              <div className="grid grid-cols-2 sm:grid-cols-4 gap-2 text-[11px] text-zinc-600 dark:text-zinc-400">
                <div className="px-2.5 py-1.5 rounded bg-zinc-50 dark:bg-zinc-950">
                  Projects: <strong>{formatBytes(storage.breakdown.projects_bytes)}</strong>
                </div>
                <div className="px-2.5 py-1.5 rounded bg-zinc-50 dark:bg-zinc-950">
                  SQLite Index: <strong>{formatBytes(storage.breakdown.database_bytes)}</strong>
                </div>
                <div className="px-2.5 py-1.5 rounded bg-zinc-50 dark:bg-zinc-950">
                  Backups: <strong>{formatBytes(storage.breakdown.backups_bytes)}</strong>
                </div>
                <div className="px-2.5 py-1.5 rounded bg-zinc-50 dark:bg-zinc-950 flex items-center justify-between gap-1">
                  <span>
                    Trash/Cache:{' '}
                    <strong>{formatBytes(storage.breakdown.trash_bytes + storage.breakdown.cache_bytes)}</strong>
                  </span>
                </div>
              </div>

              <div className="flex flex-wrap items-center justify-between gap-2 pt-1 text-[11px] text-zinc-500">
                <span>
                  Disk free space: <strong>{formatBytes(storage.disk_free_bytes)}</strong> · Combined PaperSeek usage:{' '}
                  <strong>{formatBytes(storage.total_app_and_data_bytes)}</strong>
                </span>
                {storage.breakdown.trash_bytes + storage.breakdown.cache_bytes > 0 && (
                  <button
                    onClick={handleEmptyTrash}
                    disabled={emptyingTrash}
                    className="inline-flex items-center gap-1 px-2.5 py-1 rounded border border-zinc-200 dark:border-zinc-700 hover:bg-zinc-100 dark:hover:bg-zinc-800 text-zinc-700 dark:text-zinc-300"
                  >
                    <Trash2 className="w-3 h-3" />
                    {emptyingTrash ? 'Clearing...' : 'Empty Trash & Export Cache'}
                  </button>
                )}
              </div>
            </div>
          )}
        </section>

        {/* Full App Snapshot Export & Smart Mirror / Merge */}
        <section className="p-5 rounded-xl border border-zinc-200 dark:border-zinc-800 bg-white dark:bg-zinc-900 space-y-5">
          <div className="flex items-center gap-2">
            <Layers className="w-4 h-4 text-zinc-500" />
            <h2 className="text-sm font-semibold text-zinc-900 dark:text-zinc-100">
              Portable App Snapshot (Mirror / Smart Merge)
            </h2>
          </div>

          <p className="text-xs text-zinc-500">
            Export a single portable snapshot containing your database, projects, batches, OCR indexes,
            thumbnails, clusters, and originals. Restore identically on another Linux/Windows machine
            (<strong>Mirror</strong>) or combine two machines without overwriting unique records (
            <strong>Smart Merge</strong>).
          </p>

          <div className="flex flex-wrap items-center gap-3">
            <button
              onClick={handleExportSnapshot}
              disabled={exportingSnapshot}
              className="inline-flex items-center gap-1.5 px-3.5 py-2 rounded-lg text-xs font-medium bg-zinc-900 text-white dark:bg-zinc-100 dark:text-zinc-900"
            >
              {exportingSnapshot ? (
                <Loader2 className="w-3.5 h-3.5 animate-spin" />
              ) : (
                <Archive className="w-3.5 h-3.5" />
              )}
              {exportingSnapshot ? 'Packing App Snapshot...' : 'Export Portable Snapshot (ZIP)'}
            </button>
            <a
              href="/api/export/metadata"
              download
              className="inline-flex items-center gap-1.5 px-3.5 py-2 rounded-lg text-xs font-medium border border-zinc-200 dark:border-zinc-700 hover:bg-zinc-50 dark:hover:bg-zinc-800"
            >
              <Download className="w-3.5 h-3.5" />
              Export All Metadata (CSV)
            </a>
          </div>

          {snapshotInfo && (
            <div className="p-3 rounded-lg bg-emerald-50 dark:bg-emerald-950/40 border border-emerald-200 dark:border-emerald-900 text-xs flex flex-wrap items-center justify-between gap-2">
              <div>
                <strong>{snapshotInfo.filename}</strong> ({formatBytes(snapshotInfo.size_bytes)})
                {snapshotInfo.counts && (
                  <span className="ml-2 text-emerald-700 dark:text-emerald-300">
                    · {snapshotInfo.counts.projects} projects, {snapshotInfo.counts.documents} docs,{' '}
                    {snapshotInfo.counts.pages} pages
                  </span>
                )}
              </div>
              <a
                href={snapshotInfo.download_url}
                download
                className="font-semibold underline text-emerald-700 dark:text-emerald-300"
              >
                Download Snapshot
              </a>
            </div>
          )}

          {/* Import / Mirror / Merge Snapshot */}
          <div className="pt-4 border-t border-zinc-100 dark:border-zinc-800 space-y-3">
            <div className="flex flex-wrap items-center justify-between gap-2">
              <div className="text-xs font-medium text-zinc-800 dark:text-zinc-200">
                Import Snapshot Archive
              </div>
              <div className="flex items-center gap-2">
                <input
                  ref={snapshotInputRef}
                  type="file"
                  accept=".zip"
                  className="hidden"
                  onChange={(e) => {
                    const f = e.target.files?.[0];
                    if (f) handleInspectFile(f);
                    e.target.value = '';
                  }}
                />
                <button
                  onClick={() =>
                    hasNativePicker
                      ? handlePickNativeSnapshot()
                      : snapshotInputRef.current?.click()
                  }
                  disabled={inspecting}
                  className="inline-flex items-center gap-1.5 px-3 py-1.5 rounded-lg text-xs font-medium border border-zinc-200 dark:border-zinc-700 hover:bg-zinc-50 dark:hover:bg-zinc-800"
                >
                  {inspecting ? (
                    <Loader2 className="w-3.5 h-3.5 animate-spin" />
                  ) : hasNativePicker ? (
                    <FolderOpen className="w-3.5 h-3.5" />
                  ) : (
                    <Upload className="w-3.5 h-3.5" />
                  )}
                  Select Snapshot ZIP
                </button>
              </div>
            </div>

            {inspection && (
              <div className="p-4 rounded-xl border border-zinc-200 dark:border-zinc-800 bg-zinc-50 dark:bg-zinc-950 space-y-3 text-xs">
                <div className="flex flex-wrap items-center justify-between gap-2">
                  <span className="font-semibold text-zinc-900 dark:text-zinc-100">
                    Snapshot Preview ({inspection.source_os} · Schema v{inspection.schema_version})
                  </span>
                  <span className="text-zinc-500">
                    {inspection.snapshot_counts.projects} projects ·{' '}
                    {inspection.snapshot_counts.documents} docs ·{' '}
                    {inspection.snapshot_counts.pages} pages
                  </span>
                </div>

                <div className="text-[11px] text-zinc-600 dark:text-zinc-400">
                  Smart Merge preview: <strong>{inspection.merge_preview.new_documents}</strong> new
                  documents to add, <strong>{inspection.merge_preview.duplicate_documents}</strong>{' '}
                  identical SHA-256 duplicates will be skipped cleanly.
                </div>

                <div className="grid grid-cols-1 sm:grid-cols-2 gap-2.5">
                  <label
                    onClick={() => setImportMode('merge')}
                    className={`cursor-pointer p-3 rounded-lg border transition-colors ${
                      importMode === 'merge'
                        ? 'border-zinc-900 dark:border-zinc-200 bg-white dark:bg-zinc-900'
                        : 'border-zinc-200 dark:border-zinc-800 opacity-75'
                    }`}
                  >
                    <div className="font-semibold flex items-center gap-1.5">
                      <input
                        type="radio"
                        name="snapMode"
                        checked={importMode === 'merge'}
                        onChange={() => setImportMode('merge')}
                      />
                      Smart Merge (Recommended)
                    </div>
                    <div className="text-[11px] text-zinc-500 mt-1">
                      Combines incoming projects/batches cleanly, skips duplicates, keeps local data.
                    </div>
                  </label>

                  <label
                    onClick={() => setImportMode('mirror')}
                    className={`cursor-pointer p-3 rounded-lg border transition-colors ${
                      importMode === 'mirror'
                        ? 'border-amber-600 dark:border-amber-500 bg-white dark:bg-zinc-900'
                        : 'border-zinc-200 dark:border-zinc-800 opacity-75'
                    }`}
                  >
                    <div className="font-semibold flex items-center gap-1.5 text-amber-700 dark:text-amber-300">
                      <input
                        type="radio"
                        name="snapMode"
                        checked={importMode === 'mirror'}
                        onChange={() => setImportMode('mirror')}
                      />
                      Mirror Machine
                    </div>
                    <div className="text-[11px] text-zinc-500 mt-1">
                      Replaces current workspace with exact snapshot clone (archives current to trash).
                    </div>
                  </label>
                </div>

                <button
                  onClick={handleImportSnapshot}
                  disabled={importingSnapshot}
                  className="inline-flex items-center gap-1.5 px-4 py-2 rounded-lg text-xs font-medium bg-zinc-900 text-white dark:bg-zinc-100 dark:text-zinc-900"
                >
                  {importingSnapshot ? (
                    <Loader2 className="w-3.5 h-3.5 animate-spin" />
                  ) : (
                    <CheckCircle2 className="w-3.5 h-3.5" />
                  )}
                  {importingSnapshot
                    ? 'Applying Snapshot...'
                    : importMode === 'mirror'
                    ? 'Apply Full Mirror'
                    : 'Run Smart Merge'}
                </button>
              </div>
            )}

            {importSummary && (
              <div className="p-3 rounded-lg bg-emerald-50 dark:bg-emerald-950/40 border border-emerald-200 dark:border-emerald-900 text-xs text-emerald-800 dark:text-emerald-200">
                {importSummary.mode === 'mirror' ? (
                  <span>
                    Mirror complete: restored <strong>{importSummary.projects}</strong> projects and{' '}
                    <strong>{importSummary.documents}</strong> documents ({importSummary.pages}{' '}
                    pages).
                  </span>
                ) : (
                  <span>
                    Smart Merge complete: added <strong>{importSummary.projects_added}</strong>{' '}
                    project(s), <strong>{importSummary.batches_added}</strong> batch(es),{' '}
                    <strong>{importSummary.documents_imported}</strong> document(s) (
                    {importSummary.pages_imported} pages), skipped{' '}
                    <strong>{importSummary.documents_skipped_duplicate}</strong> duplicate(s).
                  </span>
                )}
              </div>
            )}
          </div>
        </section>

        {/* Privacy & Open-Source Credits */}
        <section className="p-5 rounded-xl border border-zinc-200 dark:border-zinc-800 bg-white dark:bg-zinc-900 space-y-3 text-xs text-zinc-600 dark:text-zinc-400">
          <div className="flex items-center gap-2 text-zinc-900 dark:text-zinc-100 font-semibold text-sm">
            <ShieldCheck className="w-4 h-4 text-emerald-600" />
            Privacy &amp; Open-Source Credits
          </div>
          <p>
            PaperSeek binds strictly to{' '}
            <code className="px-1 bg-zinc-100 dark:bg-zinc-800 rounded">127.0.0.1</code> and keeps all
            documents, OCR indexes, and student records offline on your local disk.
          </p>
          <div className="pt-2 border-t border-zinc-100 dark:border-zinc-800 flex items-start gap-2">
            <Info className="w-4 h-4 text-zinc-400 shrink-0 mt-0.5" />
            <div>
              Built with open-source software: <strong>PaddleOCR &amp; PaddlePaddle</strong>,{' '}
              <strong>Tesseract OCR</strong>, <strong>PyMuPDF</strong>, <strong>OpenCV</strong>,{' '}
              <strong>Pillow</strong>, <strong>SQLite FTS5</strong>, <strong>RapidFuzz</strong>,{' '}
              <strong>FastAPI</strong>, <strong>pywebview</strong>, <strong>React</strong>,{' '}
              <strong>Tailwind CSS</strong>, and <strong>Lucide Icons</strong>.
            </div>
          </div>
        </section>
      </div>
    </div>
  );
};
