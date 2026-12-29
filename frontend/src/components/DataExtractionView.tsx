import React, { useEffect, useMemo, useState } from 'react';
import { FileSpreadsheet, Loader2, Play, RotateCcw } from 'lucide-react';
import { api } from '../services/api';
import type {
  DataExtractPreset,
  DataExtractPreviewResponse,
  VisualFilterGroup,
} from '../types';
import { RenderedDataTable } from './RenderedDataTable';
import { type QueryFieldOption, VisualQueryBuilder } from './VisualQueryBuilder';

interface DataExtractionViewProps {
  onOpenDocRef?: (refValue: string) => void;
}

export const DataExtractionView: React.FC<DataExtractionViewProps> = ({ onOpenDocRef }) => {
  const [presets, setPresets] = useState<DataExtractPreset[]>([]);
  const [projects, setProjects] = useState<Array<{ id: string; name: string }>>([]);
  const [batches, setBatches] = useState<Array<{ id: string; project_id: string; name: string }>>([]);
  const [loadingMeta, setLoadingMeta] = useState(true);

  const [selectedPresetId, setSelectedPresetId] = useState<string>('aadhar_records');
  const [projectId, setProjectId] = useState<string>('');
  const [batchId, setBatchId] = useState<string>('');
  const [selectedColumns, setSelectedColumns] = useState<string[]>([]);
  const [filterGroups, setFilterGroups] = useState<VisualFilterGroup[]>([]);
  const [sortCol, setSortCol] = useState<string>('');
  const [sortDir, setSortDir] = useState<'ASC' | 'DESC'>('ASC');
  const [limit, setLimit] = useState<number>(500);

  const [running, setRunning] = useState(false);
  const [exporting, setExporting] = useState(false);
  const [error, setError] = useState('');
  const [preview, setPreview] = useState<DataExtractPreviewResponse | null>(null);

  const activePreset = useMemo(
    () => presets.find((p) => p.id === selectedPresetId) || presets[0] || null,
    [presets, selectedPresetId]
  );

  const visibleBatches = useMemo(
    () => (projectId ? batches.filter((b) => b.project_id === projectId) : batches),
    [batches, projectId]
  );

  const builderFields: QueryFieldOption[] = useMemo(() => {
    if (!activePreset) return [];
    return activePreset.columns.map((c) => ({
      key: c.key,
      label: c.label,
      type: c.type,
      operators: c.operators,
    }));
  }, [activePreset]);

  useEffect(() => {
    let active = true;
    (async () => {
      setLoadingMeta(true);
      try {
        const res = await api.getDataExtractPresets();
        if (!active) return;
        setPresets(res.presets);
        setProjects(res.projects);
        setBatches(res.batches);
        if (res.presets.length > 0) {
          const initial = res.presets.find((p) => p.id === 'aadhar_records') || res.presets[0];
          setSelectedPresetId(initial.id);
          const defCols = initial.columns.filter((c) => c.default_selected).map((c) => c.key);
          setSelectedColumns(defCols.length > 0 ? defCols : initial.columns.map((c) => c.key));
        }
      } catch (err: any) {
        if (active) setError(err?.message || 'Failed to load extraction presets');
      } finally {
        if (active) setLoadingMeta(false);
      }
    })();
    return () => {
      active = false;
    };
  }, []);

  const handlePresetChange = (id: string) => {
    setSelectedPresetId(id);
    const p = presets.find((x) => x.id === id);
    if (p) {
      const defCols = p.columns.filter((c) => c.default_selected).map((c) => c.key);
      setSelectedColumns(defCols.length > 0 ? defCols : p.columns.map((c) => c.key));
    }
    setFilterGroups([]);
    setSortCol('');
    setPreview(null);
    setError('');
  };

  const toggleColumn = (key: string) => {
    setSelectedColumns((prev) =>
      prev.includes(key) ? (prev.length > 1 ? prev.filter((k) => k !== key) : prev) : [...prev, key]
    );
  };

  const runPreview = async () => {
    if (!activePreset) return;
    setRunning(true);
    setError('');
    try {
      const res = await api.previewDataExtract({
        preset: activePreset.id,
        project_id: projectId || null,
        batch_id: batchId || null,
        columns: selectedColumns,
        filter_groups: filterGroups,
        sort_col: sortCol || undefined,
        sort_dir: sortDir,
        limit,
      });
      setPreview(res);
    } catch (err: any) {
      setError(err?.message || 'Extraction failed');
    } finally {
      setRunning(false);
    }
  };

  const handleExportCsv = async () => {
    if (!activePreset) return;
    setExporting(true);
    setError('');
    try {
      const blob = await api.exportDataExtractCsv({
        preset: activePreset.id,
        project_id: projectId || null,
        batch_id: batchId || null,
        columns: selectedColumns,
        filter_groups: filterGroups,
        sort_col: sortCol || undefined,
        sort_dir: sortDir,
        limit: Math.max(limit, 5000),
      });
      const url = URL.createObjectURL(blob);
      const a = document.createElement('a');
      a.href = url;
      a.download = `paperseek_${activePreset.id}_report.csv`;
      a.click();
      URL.revokeObjectURL(url);
    } catch (err: any) {
      setError(err?.message || 'CSV export failed');
    } finally {
      setExporting(false);
    }
  };

  if (loadingMeta) {
    return (
      <div className="flex-1 flex items-center justify-center text-zinc-400">
        <Loader2 className="w-6 h-6 animate-spin" />
      </div>
    );
  }

  return (
    <div className="flex-1 overflow-y-auto px-6 py-6">
      <div className="max-w-6xl mx-auto space-y-5">
        {/* Header */}
        <div className="flex flex-wrap items-center justify-between gap-3">
          <div>
            <h1 className="text-lg font-semibold tracking-tight flex items-center gap-2">
              <FileSpreadsheet className="w-5 h-5 text-zinc-600 dark:text-zinc-300" />
              Data Extraction &amp; Clean Reports
            </h1>
            <p className="text-xs text-zinc-500 mt-0.5">
              Select a report dataset, pick columns and visual filters without writing SQL, and export clean CSV spreadsheets.
            </p>
          </div>
          <div className="flex items-center gap-2">
            <button
              type="button"
              onClick={() => {
                setProjectId('');
                setBatchId('');
                setFilterGroups([]);
                setSortCol('');
                if (activePreset) {
                  setSelectedColumns(
                    activePreset.columns.filter((c) => c.default_selected).map((c) => c.key)
                  );
                }
                setPreview(null);
              }}
              className="inline-flex items-center gap-1.5 px-3 py-1.5 rounded-lg text-xs border border-zinc-200 dark:border-zinc-700 hover:bg-zinc-100 dark:hover:bg-zinc-800"
            >
              <RotateCcw className="w-3.5 h-3.5" />
              Reset
            </button>
            <button
              type="button"
              disabled={running || !activePreset}
              onClick={runPreview}
              className="inline-flex items-center gap-1.5 px-4 py-1.5 rounded-lg text-xs font-medium bg-zinc-900 text-white dark:bg-zinc-100 dark:text-zinc-900 disabled:opacity-50"
            >
              {running ? <Loader2 className="w-3.5 h-3.5 animate-spin" /> : <Play className="w-3.5 h-3.5" />}
              Extract Table
            </button>
          </div>
        </div>

        {/* Step 1: Dataset & Scope */}
        <div className="rounded-xl border border-zinc-200 dark:border-zinc-800 bg-white dark:bg-zinc-900 p-4 space-y-4">
          <div className="grid grid-cols-1 md:grid-cols-3 gap-3">
            <div>
              <label className="block text-[11px] font-semibold uppercase tracking-wider text-zinc-500 mb-1">
                1. Report Dataset
              </label>
              <select
                value={selectedPresetId}
                onChange={(e) => handlePresetChange(e.target.value)}
                className="w-full px-3 py-2 rounded-lg border border-zinc-200 dark:border-zinc-700 bg-zinc-50 dark:bg-zinc-950 text-xs font-medium"
              >
                {presets.map((p) => (
                  <option key={p.id} value={p.id}>
                    {p.label}
                  </option>
                ))}
              </select>
              {activePreset && (
                <p className="text-[11px] text-zinc-400 mt-1">{activePreset.description}</p>
              )}
            </div>

            <div>
              <label className="block text-[11px] font-semibold uppercase tracking-wider text-zinc-500 mb-1">
                2. Project Filter
              </label>
              <select
                value={projectId}
                onChange={(e) => {
                  setProjectId(e.target.value);
                  setBatchId('');
                }}
                className="w-full px-3 py-2 rounded-lg border border-zinc-200 dark:border-zinc-700 bg-zinc-50 dark:bg-zinc-950 text-xs"
              >
                <option value="">All Projects</option>
                {projects.map((p) => (
                  <option key={p.id} value={p.id}>
                    {p.name}
                  </option>
                ))}
              </select>
            </div>

            <div>
              <label className="block text-[11px] font-semibold uppercase tracking-wider text-zinc-500 mb-1">
                3. Import Batch Filter
              </label>
              <select
                value={batchId}
                onChange={(e) => setBatchId(e.target.value)}
                className="w-full px-3 py-2 rounded-lg border border-zinc-200 dark:border-zinc-700 bg-zinc-50 dark:bg-zinc-950 text-xs"
              >
                <option value="">All Import Batches</option>
                {visibleBatches.map((b) => (
                  <option key={b.id} value={b.id}>
                    {b.name}
                  </option>
                ))}
              </select>
            </div>
          </div>

          {/* Step 2: Report Columns */}
          {activePreset && (
            <div className="pt-2 border-t border-zinc-100 dark:border-zinc-800 space-y-2">
              <div className="flex items-center justify-between gap-2">
                <span className="text-[11px] font-semibold uppercase tracking-wider text-zinc-500">
                  Columns to Include in Report ({selectedColumns.length}/{activePreset.columns.length})
                </span>
                <div className="flex items-center gap-2 text-[11px]">
                  <button
                    type="button"
                    onClick={() => setSelectedColumns(activePreset.columns.map((c) => c.key))}
                    className="text-zinc-600 dark:text-zinc-300 hover:underline"
                  >
                    Select All
                  </button>
                  <span className="text-zinc-300 dark:text-zinc-700">·</span>
                  <button
                    type="button"
                    onClick={() =>
                      setSelectedColumns(
                        activePreset.columns.filter((c) => c.default_selected).map((c) => c.key)
                      )
                    }
                    className="text-zinc-600 dark:text-zinc-300 hover:underline"
                  >
                    Essential Only
                  </button>
                </div>
              </div>
              <div className="flex flex-wrap gap-1.5">
                {activePreset.columns.map((col) => {
                  const checked = selectedColumns.includes(col.key);
                  return (
                    <button
                      key={col.key}
                      type="button"
                      onClick={() => toggleColumn(col.key)}
                      className={`px-2.5 py-1 rounded-full text-xs border transition-colors ${
                        checked
                          ? 'bg-zinc-900 text-white border-zinc-900 dark:bg-zinc-100 dark:text-zinc-900 dark:border-zinc-100 font-medium'
                          : 'bg-zinc-50 text-zinc-600 border-zinc-200 dark:bg-zinc-950 dark:text-zinc-400 dark:border-zinc-800 hover:border-zinc-400'
                      }`}
                    >
                      {col.label}
                    </button>
                  );
                })}
              </div>
            </div>
          )}

          {/* Step 3: Visual Filter Builder */}
          <div className="pt-2 border-t border-zinc-100 dark:border-zinc-800">
            <VisualQueryBuilder
              fields={builderFields}
              groups={filterGroups}
              onChange={setFilterGroups}
              title="Visual Filter Builder (AND / OR · Type-Aware)"
            />
          </div>

          {/* Sort & Row Limit */}
          <div className="pt-2 border-t border-zinc-100 dark:border-zinc-800 flex flex-wrap items-center gap-3 text-xs">
            <div className="flex items-center gap-2">
              <span className="text-zinc-500 font-medium">Sort By:</span>
              <select
                value={sortCol}
                onChange={(e) => setSortCol(e.target.value)}
                className="px-2.5 py-1 rounded-md border border-zinc-200 dark:border-zinc-700 bg-zinc-50 dark:bg-zinc-950 text-xs"
              >
                <option value="">Default Order</option>
                {activePreset?.columns.map((c) => (
                  <option key={c.key} value={c.key}>
                    {c.label}
                  </option>
                ))}
              </select>
              <select
                value={sortDir}
                onChange={(e) => setSortDir(e.target.value as 'ASC' | 'DESC')}
                className="px-2 py-1 rounded-md border border-zinc-200 dark:border-zinc-700 bg-zinc-50 dark:bg-zinc-950 text-xs"
              >
                <option value="ASC">Ascending</option>
                <option value="DESC">Descending</option>
              </select>
            </div>

            <div className="flex items-center gap-2 ml-auto">
              <span className="text-zinc-500 font-medium">Preview Rows:</span>
              <select
                value={limit}
                onChange={(e) => setLimit(Number(e.target.value))}
                className="px-2.5 py-1 rounded-md border border-zinc-200 dark:border-zinc-700 bg-zinc-50 dark:bg-zinc-950 text-xs"
              >
                <option value={200}>200 rows</option>
                <option value={500}>500 rows</option>
                <option value={2000}>2000 rows</option>
                <option value={5000}>5000 rows</option>
              </select>
            </div>
          </div>
        </div>

        {error && (
          <div className="p-3 rounded-xl border border-red-200 bg-red-50 text-red-700 dark:border-red-900 dark:bg-red-950/50 dark:text-red-300 text-xs">
            {error}
          </div>
        )}

        {/* Step 4: Rendered Table */}
        <RenderedDataTable
          columns={preview?.columns || []}
          rows={preview?.rows || []}
          truncated={preview?.truncated}
          onExportCsv={handleExportCsv}
          exportingCsv={exporting}
          onOpenDocRef={onOpenDocRef}
          emptyMessage='Choose your dataset & columns above, then click "Extract Table" to preview and export.'
        />
      </div>
    </div>
  );
};
