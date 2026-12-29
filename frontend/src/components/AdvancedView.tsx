import React, { useEffect, useMemo, useState } from 'react';
import {
  AlertTriangle,
  Check,
  Copy,
  Database,
  Loader2,
  Play,
  RefreshCw,
  Sparkles,
  Table2,
  Terminal,
} from 'lucide-react';
import { api } from '../services/api';
import type {
  DbTableInfo,
  DbTableSchemaResponse,
  ExperimentalMlInfo,
  ExperimentalRunResponse,
  Project,
  SqlQueryResponse,
  VisualFilterGroup,
} from '../types';
import { RenderedDataTable } from './RenderedDataTable';
import {
  type QueryFieldOption,
  VisualQueryBuilder,
  visualGroupsToSqlWhere,
} from './VisualQueryBuilder';

interface AdvancedViewProps {
  projects: Project[];
  onOpenDocRef?: (refValue: string) => void;
}

export const AdvancedView: React.FC<AdvancedViewProps> = ({ projects, onOpenDocRef }) => {
  const [subTab, setSubTab] = useState<'sql' | 'ml'>('sql');

  // Table / Schema / Query state
  const [dbPath, setDbPath] = useState('');
  const [tables, setTables] = useState<DbTableInfo[]>([]);
  const [selectedTable, setSelectedTable] = useState<string>('');
  const [tableSchema, setTableSchema] = useState<DbTableSchemaResponse | null>(null);
  const [loadingTables, setLoadingTables] = useState(true);
  const [loadingSchema, setLoadingSchema] = useState(false);
  const [copiedSchema, setCopiedSchema] = useState(false);

  const [filterGroups, setFilterGroups] = useState<VisualFilterGroup[]>([]);
  const [sqlText, setSqlText] = useState('SELECT * FROM v_aadhar_report LIMIT 200;');
  const [queryResult, setQueryResult] = useState<SqlQueryResponse | null>(null);
  const [queryError, setQueryError] = useState('');
  const [runningSql, setRunningSql] = useState(false);
  const [exportingCsv, setExportingCsv] = useState(false);

  // ML status / manual run state
  const [mlInfo, setMlInfo] = useState<ExperimentalMlInfo | null>(null);
  const [loadingMl, setLoadingMl] = useState(false);
  const [targetProjectId, setTargetProjectId] = useState<string>('');
  const [runningPipeline, setRunningPipeline] = useState(false);
  const [pipelineResult, setPipelineResult] = useState<ExperimentalRunResponse | null>(null);

  const builderFields: QueryFieldOption[] = useMemo(() => {
    if (!tableSchema) return [];
    return tableSchema.columns.map((c) => ({
      key: c.name,
      label: `${c.name} (${c.type || 'TEXT'})`,
      type: c.type || 'TEXT',
    }));
  }, [tableSchema]);

  const handleSelectTable = async (tableName: string) => {
    setSelectedTable(tableName);
    setFilterGroups([]);
    setLoadingSchema(true);
    try {
      const schema = await api.getDbTableSchema(tableName);
      setTableSchema(schema);
      setSqlText(`SELECT *\nFROM "${tableName}"\nLIMIT 200;`);
    } catch (err) {
      console.error(err);
    } finally {
      setLoadingSchema(false);
    }
  };

  const loadTables = async () => {
    setLoadingTables(true);
    try {
      const res = await api.listDbTables();
      setDbPath(res.db_path);
      setTables(res.tables);
      if (!selectedTable && res.tables.length > 0) {
        const preferred =
          res.tables.find((t) => t.name === 'extracted_aadhar_records') || res.tables[0];
        handleSelectTable(preferred.name);
      }
    } catch (err) {
      console.error(err);
    } finally {
      setLoadingTables(false);
    }
  };

  const loadMlInfo = async () => {
    setLoadingMl(true);
    try {
      setMlInfo(await api.getExperimentalMlInfo());
    } catch (err) {
      console.error(err);
    } finally {
      setLoadingMl(false);
    }
  };

  useEffect(() => {
    loadTables();
    loadMlInfo();
  }, []);

  const applyVisualFiltersToSql = (nextGroups: VisualFilterGroup[]) => {
    setFilterGroups(nextGroups);
    if (!selectedTable) return;
    const whereClause = visualGroupsToSqlWhere(nextGroups, builderFields);
    const sql = whereClause
      ? `SELECT *\nFROM "${selectedTable}"\nWHERE ${whereClause}\nLIMIT 500;`
      : `SELECT *\nFROM "${selectedTable}"\nLIMIT 200;`;
    setSqlText(sql);
  };

  const handleRunSql = async () => {
    setRunningSql(true);
    setQueryError('');
    try {
      const res = await api.runSqlQuery(sqlText, 1000);
      setQueryResult(res);
    } catch (err: any) {
      setQueryError(err?.message || 'Query execution failed');
      setQueryResult(null);
    } finally {
      setRunningSql(false);
    }
  };

  const handleExportCsv = async () => {
    setExportingCsv(true);
    try {
      const blob = await api.exportSqlCsv(sqlText, 5000);
      const url = URL.createObjectURL(blob);
      const a = document.createElement('a');
      a.href = url;
      a.download = `paperseek_${selectedTable || 'query'}_export.csv`;
      a.click();
      URL.revokeObjectURL(url);
    } catch (err: any) {
      setQueryError(err?.message || 'CSV export failed');
    } finally {
      setExportingCsv(false);
    }
  };

  const handleCopySchema = async () => {
    if (!tableSchema) return;
    const colLines = tableSchema.columns
      .map((c) => `  ${c.name} ${c.type || 'TEXT'}${c.pk ? ' PRIMARY KEY' : ''}`)
      .join('\n');
    const txt = tableSchema.create_sql
      ? `${tableSchema.create_sql}\n\n-- Columns:\n${colLines}`
      : `${tableSchema.name}:\n${colLines}`;
    await navigator.clipboard.writeText(txt);
    setCopiedSchema(true);
    setTimeout(() => setCopiedSchema(false), 1800);
  };

  const handleRunExperimental = async () => {
    setRunningPipeline(true);
    setPipelineResult(null);
    try {
      const res = await api.runExperimentalPipeline({
        project_id: targetProjectId || null,
        run_classifier: true,
        run_extractor: true,
      });
      setPipelineResult(res);
      await loadTables();
      await loadMlInfo();
    } catch (err: any) {
      setQueryError(err?.message || 'Failed to run experimental pipeline');
    } finally {
      setRunningPipeline(false);
    }
  };

  return (
    <div className="flex-1 overflow-y-auto px-6 py-6">
      <div className="max-w-6xl mx-auto space-y-5">
        {/* Header */}
        <div className="flex flex-wrap items-center justify-between gap-3">
          <div>
            <h1 className="text-lg font-semibold tracking-tight flex items-center gap-2">
              <Database className="w-5 h-5 text-zinc-600 dark:text-zinc-300" />
              Advanced Mode
            </h1>
            <p className="text-xs text-zinc-500 font-mono truncate max-w-2xl">
              SQLite: {dbPath || 'paperseek.db'} (read-only explorer)
            </p>
          </div>
          <div className="flex items-center gap-2">
            <button
              type="button"
              onClick={() => setSubTab('sql')}
              className={`inline-flex items-center gap-1.5 px-3 py-1.5 rounded-lg text-xs font-medium border transition-colors ${
                subTab === 'sql'
                  ? 'bg-zinc-900 text-white border-zinc-900 dark:bg-zinc-100 dark:text-zinc-900 dark:border-zinc-100'
                  : 'border-zinc-200 dark:border-zinc-700 hover:bg-zinc-100 dark:hover:bg-zinc-800'
              }`}
            >
              <Terminal className="w-3.5 h-3.5" />
              SQL Explorer &amp; Builder
            </button>
            <button
              type="button"
              onClick={() => setSubTab('ml')}
              className={`inline-flex items-center gap-1.5 px-3 py-1.5 rounded-lg text-xs font-medium border transition-colors ${
                subTab === 'ml'
                  ? 'bg-zinc-900 text-white border-zinc-900 dark:bg-zinc-100 dark:text-zinc-900 dark:border-zinc-100'
                  : 'border-zinc-200 dark:border-zinc-700 hover:bg-zinc-100 dark:hover:bg-zinc-800'
              }`}
            >
              <Sparkles className="w-3.5 h-3.5" />
              ML Status &amp; Run
            </button>
          </div>
        </div>

        {subTab === 'sql' ? (
          <div className="grid grid-cols-1 lg:grid-cols-12 gap-5">
            {/* Left: Tables Selector + Schema Viewer & Copier */}
            <div className="lg:col-span-4 space-y-4">
              <div className="rounded-xl border border-zinc-200 dark:border-zinc-800 bg-white dark:bg-zinc-900 p-3.5 space-y-2.5">
                <div className="flex items-center justify-between">
                  <span className="text-[11px] font-semibold uppercase tracking-wider text-zinc-500">
                    Tables &amp; Views ({tables.length})
                  </span>
                  <button
                    type="button"
                    onClick={loadTables}
                    className="p-1 rounded text-zinc-400 hover:text-zinc-700 dark:hover:text-zinc-200"
                    title="Refresh tables"
                  >
                    <RefreshCw className={`w-3.5 h-3.5 ${loadingTables ? 'animate-spin' : ''}`} />
                  </button>
                </div>

                <select
                  value={selectedTable}
                  onChange={(e) => handleSelectTable(e.target.value)}
                  className="w-full px-2.5 py-2 rounded-lg border border-zinc-200 dark:border-zinc-700 bg-zinc-50 dark:bg-zinc-950 text-xs font-mono"
                >
                  {tables.map((t) => (
                    <option key={t.name} value={t.name}>
                      {t.name} ({t.row_count ?? 0} rows · {t.type})
                    </option>
                  ))}
                </select>
              </div>

              {/* Schema Viewer & Copier */}
              <div className="rounded-xl border border-zinc-200 dark:border-zinc-800 bg-white dark:bg-zinc-900 p-3.5 space-y-2.5">
                <div className="flex items-center justify-between gap-2">
                  <div className="flex items-center gap-1.5 text-xs font-semibold truncate">
                    <Table2 className="w-3.5 h-3.5 text-zinc-500 shrink-0" />
                    <span className="truncate font-mono">{selectedTable || 'Schema'}</span>
                  </div>
                  <button
                    type="button"
                    disabled={!tableSchema}
                    onClick={handleCopySchema}
                    className="inline-flex items-center gap-1 px-2 py-1 rounded text-[11px] border border-zinc-200 dark:border-zinc-700 hover:bg-zinc-100 dark:hover:bg-zinc-800 disabled:opacity-40"
                  >
                    {copiedSchema ? <Check className="w-3 h-3 text-emerald-500" /> : <Copy className="w-3 h-3" />}
                    {copiedSchema ? 'Copied' : 'Copy Schema'}
                  </button>
                </div>

                {loadingSchema ? (
                  <div className="py-6 flex justify-center text-zinc-400">
                    <Loader2 className="w-4 h-4 animate-spin" />
                  </div>
                ) : tableSchema ? (
                  <div className="space-y-2">
                    <div className="max-h-60 overflow-y-auto border border-zinc-100 dark:border-zinc-800 rounded-lg divide-y divide-zinc-100 dark:divide-zinc-800">
                      {tableSchema.columns.map((c) => (
                        <div
                          key={c.cid}
                          onClick={() => setSqlText((prev) => `${prev}${prev.endsWith(' ') ? '' : ' '}"${c.name}"`)}
                          title="Click to insert column into SQL editor"
                          className="px-2.5 py-1.5 flex items-center justify-between text-[11px] hover:bg-zinc-50 dark:hover:bg-zinc-800/50 cursor-pointer"
                        >
                          <span className="font-mono text-zinc-800 dark:text-zinc-200">
                            {c.name}
                            {c.pk ? <span className="ml-1 text-[9px] text-amber-600 font-sans">PK</span> : null}
                          </span>
                          <span className="font-mono text-[10px] text-zinc-400">{c.type || 'TEXT'}</span>
                        </div>
                      ))}
                    </div>
                    {tableSchema.create_sql && (
                      <pre className="p-2 rounded-lg bg-zinc-50 dark:bg-zinc-950 border border-zinc-200 dark:border-zinc-800 text-[10px] font-mono text-zinc-600 dark:text-zinc-400 overflow-x-auto max-h-28 select-text">
                        {tableSchema.create_sql}
                      </pre>
                    )}
                  </div>
                ) : null}
              </div>
            </div>

            {/* Right: Visual Filter Builder + SQL Query Editor + Results Table */}
            <div className="lg:col-span-8 space-y-4">
              <div className="rounded-xl border border-zinc-200 dark:border-zinc-800 bg-white dark:bg-zinc-900 p-4 space-y-4">
                <VisualQueryBuilder
                  fields={builderFields}
                  groups={filterGroups}
                  onChange={applyVisualFiltersToSql}
                  title="Visual Filter Builder (Syncs with SQL Editor)"
                />

                <div className="pt-2 border-t border-zinc-100 dark:border-zinc-800 space-y-2">
                  <div className="flex items-center justify-between">
                    <span className="text-[11px] font-semibold uppercase tracking-wider text-zinc-500">
                      SQL Query Editor (Read-Only)
                    </span>
                    <button
                      type="button"
                      disabled={runningSql}
                      onClick={handleRunSql}
                      className="inline-flex items-center gap-1.5 px-3.5 py-1.5 rounded-lg text-xs font-medium bg-zinc-900 text-white dark:bg-zinc-100 dark:text-zinc-900 disabled:opacity-50"
                    >
                      {runningSql ? <Loader2 className="w-3.5 h-3.5 animate-spin" /> : <Play className="w-3.5 h-3.5" />}
                      Run Query
                    </button>
                  </div>
                  <textarea
                    value={sqlText}
                    onChange={(e) => setSqlText(e.target.value)}
                    rows={5}
                    spellCheck={false}
                    className="w-full p-3 rounded-lg border border-zinc-200 dark:border-zinc-800 bg-zinc-50 dark:bg-zinc-950 font-mono text-xs text-zinc-900 dark:text-zinc-100 focus:outline-none focus:ring-2 focus:ring-zinc-900/10"
                  />
                </div>
              </div>

              {queryError && (
                <div className="p-3 rounded-xl border border-red-200 bg-red-50 text-red-700 dark:border-red-900 dark:bg-red-950/50 dark:text-red-300 text-xs font-mono">
                  {queryError}
                </div>
              )}

              <RenderedDataTable
                columns={queryResult?.columns || []}
                rows={queryResult?.rows || []}
                truncated={queryResult?.truncated}
                onExportCsv={handleExportCsv}
                exportingCsv={exportingCsv}
                onOpenDocRef={onOpenDocRef}
                emptyMessage='Pick a table or write a SELECT query, then click "Run Query".'
              />
            </div>
          </div>
        ) : (
          <div className="space-y-4">
            <div className="p-4 rounded-xl border border-amber-200 bg-amber-50/70 dark:border-amber-900/60 dark:bg-amber-950/30 flex items-start gap-3">
              <AlertTriangle className="w-4 h-4 text-amber-600 dark:text-amber-400 shrink-0 mt-0.5" />
              <div className="text-xs text-amber-900 dark:text-amber-200">
                <div className="font-semibold">Experimental School Document Workflow Note</div>
                <p className="mt-0.5">
                  {mlInfo?.disclaimer ||
                    'This feature is designed for custom workflows in school document management, so users should not have high expectations from it.'}
                </p>
              </div>
            </div>

            {loadingMl ? (
              <div className="py-10 flex justify-center text-zinc-400">
                <Loader2 className="w-5 h-5 animate-spin" />
              </div>
            ) : mlInfo ? (
              <div className="rounded-xl border border-zinc-200 dark:border-zinc-800 bg-white dark:bg-zinc-900 p-4 space-y-4">
                <div className="flex flex-wrap items-center justify-between gap-3">
                  <div>
                    <div className="text-xs font-semibold">Run Experimental CPU Pipeline</div>
                    <div className="text-[11px] text-zinc-500">
                      Runs CPU classification (skipping pre-labelled Android docs) and extracts Aadhar / Samagra fields into SQLite.
                    </div>
                  </div>
                  <div className="flex items-center gap-2">
                    <select
                      value={targetProjectId}
                      onChange={(e) => setTargetProjectId(e.target.value)}
                      className="px-2.5 py-1.5 rounded-lg border border-zinc-200 dark:border-zinc-700 bg-zinc-50 dark:bg-zinc-950 text-xs"
                    >
                      <option value="">All Projects</option>
                      {projects.map((p) => (
                        <option key={p.id} value={p.id}>
                          {p.name}
                        </option>
                      ))}
                    </select>
                    <button
                      type="button"
                      disabled={runningPipeline}
                      onClick={handleRunExperimental}
                      className="inline-flex items-center gap-1.5 px-3 py-1.5 rounded-lg text-xs font-medium bg-zinc-900 text-white dark:bg-zinc-100 dark:text-zinc-900 disabled:opacity-50"
                    >
                      {runningPipeline ? <Loader2 className="w-3.5 h-3.5 animate-spin" /> : <Play className="w-3.5 h-3.5" />}
                      Run Now
                    </button>
                  </div>
                </div>

                {pipelineResult && (
                  <div className="p-3 rounded-lg bg-emerald-50 dark:bg-emerald-950/40 border border-emerald-200 dark:border-emerald-900 text-xs">
                    Processed <strong>{pipelineResult.processed_pages}</strong> pages · Classified{' '}
                    <strong>{pipelineResult.classified}</strong> · Skipped pre-labelled{' '}
                    <strong>{pipelineResult.skipped_prelabeled ?? 0}</strong> · Aadhar rows{' '}
                    <strong>{pipelineResult.aadhar_records_upserted}</strong> · Samagra members{' '}
                    <strong>{pipelineResult.samagra_members_upserted}</strong>
                  </div>
                )}

                <div className="grid grid-cols-2 md:grid-cols-4 gap-3 text-xs">
                  <div className="p-3 rounded-lg border border-zinc-200 dark:border-zinc-800">
                    <div className="text-zinc-400 text-[11px]">Classifier ONNX</div>
                    <div className="font-semibold mt-0.5">{mlInfo.classifier_ready ? 'Ready (CPU)' : 'Missing'}</div>
                  </div>
                  <div className="p-3 rounded-lg border border-zinc-200 dark:border-zinc-800">
                    <div className="text-zinc-400 text-[11px]">Test Accuracy</div>
                    <div className="font-semibold mt-0.5">
                      {mlInfo.training_report?.classifier?.test_acc != null
                        ? `${(mlInfo.training_report.classifier.test_acc * 100).toFixed(2)}%`
                        : '—'}
                    </div>
                  </div>
                  <div className="p-3 rounded-lg border border-zinc-200 dark:border-zinc-800">
                    <div className="text-zinc-400 text-[11px]">Aadhar Records</div>
                    <div className="font-semibold mt-0.5">{mlInfo.db_stats.extracted_aadhar_records}</div>
                  </div>
                  <div className="p-3 rounded-lg border border-zinc-200 dark:border-zinc-800">
                    <div className="text-zinc-400 text-[11px]">Samagra Members</div>
                    <div className="font-semibold mt-0.5">
                      {mlInfo.db_stats.extracted_samagra_members} ({mlInfo.db_stats.extracted_samagra_students} students)
                    </div>
                  </div>
                </div>
              </div>
            ) : null}
          </div>
        )}
      </div>
    </div>
  );
};
