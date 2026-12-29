import React, { useEffect, useState } from 'react';
import {
  AlertTriangle,
  Cpu,
  Database,
  Download,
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
} from '../types';

interface AdvancedViewProps {
  projects: Project[];
}

const SAMPLE_QUERIES = [
  {
    label: 'Extracted Aadhar Records',
    sql: `SELECT sequence_code, original_filename, cluster_name, extracted_name, dob, gender, aadhar_number, name_similarity, is_outlier, outlier_reason
FROM extracted_aadhar_records
ORDER BY sequence_code
LIMIT 200;`,
  },
  {
    label: 'Samagra Students vs Family',
    sql: `SELECT sequence_code, original_filename, cluster_name, family_id, member_index, member_name, samagra_member_id, role, first_name_similarity, combined_similarity
FROM extracted_samagra_members
ORDER BY sequence_code, member_index
LIMIT 300;`,
  },
  {
    label: 'Experimental Classifications',
    sql: `SELECT sequence_code, original_filename, predicted_label, confidence_score, model_version
FROM experimental_doc_predictions
ORDER BY confidence_score ASC
LIMIT 200;`,
  },
  {
    label: 'Outliers & Low Confidence',
    sql: `SELECT sequence_code, original_filename, cluster_name, extracted_name, aadhar_number, name_similarity, outlier_reason
FROM extracted_aadhar_records
WHERE is_outlier = 1 OR confidence_score < 80
ORDER BY name_similarity ASC;`,
  },
];

export const AdvancedView: React.FC<AdvancedViewProps> = ({ projects }) => {
  const [subTab, setSubTab] = useState<'sql' | 'ml'>('sql');

  // SQL Explorer state
  const [dbPath, setDbPath] = useState('');
  const [tables, setTables] = useState<DbTableInfo[]>([]);
  const [selectedTable, setSelectedTable] = useState<string>('');
  const [tableSchema, setTableSchema] = useState<DbTableSchemaResponse | null>(null);
  const [loadingTables, setLoadingTables] = useState(true);
  const [loadingSchema, setLoadingSchema] = useState(false);

  const [sqlText, setSqlText] = useState(SAMPLE_QUERIES[0].sql);
  const [queryResult, setQueryResult] = useState<SqlQueryResponse | null>(null);
  const [queryError, setQueryError] = useState('');
  const [runningSql, setRunningSql] = useState(false);
  const [exportingCsv, setExportingCsv] = useState(false);

  // ML Inspector & Runner state
  const [mlInfo, setMlInfo] = useState<ExperimentalMlInfo | null>(null);
  const [loadingMl, setLoadingMl] = useState(false);
  const [targetProjectId, setTargetProjectId] = useState<string>('');
  const [runningPipeline, setRunningPipeline] = useState(false);
  const [pipelineResult, setPipelineResult] = useState<ExperimentalRunResponse | null>(null);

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

  const handleSelectTable = async (tableName: string) => {
    setSelectedTable(tableName);
    setLoadingSchema(true);
    try {
      const schema = await api.getDbTableSchema(tableName);
      setTableSchema(schema);
    } catch (err) {
      console.error(err);
    } finally {
      setLoadingSchema(false);
    }
  };

  const handleRunSql = async (customSql?: string) => {
    const q = (customSql ?? sqlText).trim();
    if (!q) return;
    setRunningSql(true);
    setQueryError('');
    try {
      const res = await api.runSqlQuery(q, 500);
      setQueryResult(res);
    } catch (err: any) {
      setQueryError(err?.message || 'Query execution failed');
      setQueryResult(null);
    } finally {
      setRunningSql(false);
    }
  };

  const handleExportCsv = async () => {
    if (!sqlText.trim()) return;
    setExportingCsv(true);
    try {
      const blob = await api.exportSqlCsv(sqlText, 5000);
      const url = URL.createObjectURL(blob);
      const a = document.createElement('a');
      a.href = url;
      a.download = 'paperseek_query_export.csv';
      document.body.appendChild(a);
      a.click();
      a.remove();
      URL.revokeObjectURL(url);
    } catch (err: any) {
      alert(err?.message || 'CSV export failed');
    } finally {
      setExportingCsv(false);
    }
  };

  const handleRunExperimentalBatch = async () => {
    setRunningPipeline(true);
    setPipelineResult(null);
    try {
      const res = await api.runExperimentalPipeline({
        project_id: targetProjectId || null,
        run_classifier: Boolean(mlInfo?.classifier_ready),
        run_extractor: true,
      });
      setPipelineResult(res);
      await Promise.all([loadTables(), loadMlInfo()]);
    } catch (err: any) {
      alert(err?.message || 'Experimental batch execution failed');
    } finally {
      setRunningPipeline(false);
    }
  };

  return (
    <div className="flex-1 overflow-y-auto px-6 py-6 select-text">
      <div className="max-w-7xl mx-auto space-y-5">
        {/* Header */}
        <div className="flex flex-wrap items-start justify-between gap-4">
          <div>
            <h1 className="text-xl font-semibold tracking-tight text-zinc-900 dark:text-zinc-100 flex items-center gap-2">
              <Database className="w-5 h-5 text-zinc-500" />
              Advanced Mode &amp; SQLite Database Explorer
            </h1>
            <p className="text-xs text-zinc-500 mt-0.5">
              Inspect SQLite tables and schemas, execute custom read-only SQL queries, export CSV, and
              review experimental ML model parameters.
            </p>
          </div>
          <div className="flex items-center gap-2">
            <button
              onClick={() => setSubTab('sql')}
              className={`px-3.5 py-1.5 rounded-lg text-xs font-medium flex items-center gap-1.5 border ${
                subTab === 'sql'
                  ? 'bg-zinc-900 text-white border-zinc-900 dark:bg-zinc-100 dark:text-zinc-900 dark:border-zinc-100'
                  : 'border-zinc-200 dark:border-zinc-800 bg-white dark:bg-zinc-900 text-zinc-600 dark:text-zinc-300'
              }`}
            >
              <Terminal className="w-3.5 h-3.5" />
              SQLite &amp; Schemas
            </button>
            <button
              onClick={() => setSubTab('ml')}
              className={`px-3.5 py-1.5 rounded-lg text-xs font-medium flex items-center gap-1.5 border ${
                subTab === 'ml'
                  ? 'bg-zinc-900 text-white border-zinc-900 dark:bg-zinc-100 dark:text-zinc-900 dark:border-zinc-100'
                  : 'border-zinc-200 dark:border-zinc-800 bg-white dark:bg-zinc-900 text-zinc-600 dark:text-zinc-300'
              }`}
            >
              <Cpu className="w-3.5 h-3.5" />
              ML Parameters &amp; Experimental Runner
            </button>
          </div>
        </div>

        {/* Experimental Disclaimer Banner */}
        <div className="p-3.5 rounded-xl border border-amber-200 dark:border-amber-900/70 bg-amber-50/80 dark:bg-amber-950/30 flex items-start gap-2.5 text-xs text-amber-900 dark:text-amber-200">
          <AlertTriangle className="w-4 h-4 shrink-0 mt-0.5 text-amber-600 dark:text-amber-400" />
          <div>
            <strong>Experimental School Workflow Notice:</strong> These classification and structured
            extraction features are designed for custom workflows in school document management, so
            users should not have high expectations from them. Core PaperSeek search and FTS5 indexing
            always remain unaffected.
          </div>
        </div>

        {subTab === 'sql' ? (
          <div className="grid grid-cols-1 lg:grid-cols-12 gap-5">
            {/* Left: Table list */}
            <div className="lg:col-span-4 rounded-xl border border-zinc-200 dark:border-zinc-800 bg-white dark:bg-zinc-900 p-4 space-y-3">
              <div className="flex items-center justify-between">
                <h2 className="text-xs font-semibold uppercase tracking-wider text-zinc-500">
                  SQLite Tables ({tables.length})
                </h2>
                <button
                  onClick={loadTables}
                  className="p-1 rounded hover:bg-zinc-100 dark:hover:bg-zinc-800 text-zinc-500"
                  title="Refresh table counts"
                >
                  <RefreshCw className={`w-3.5 h-3.5 ${loadingTables ? 'animate-spin' : ''}`} />
                </button>
              </div>
              {dbPath && (
                <div className="text-[11px] font-mono text-zinc-500 break-all bg-zinc-50 dark:bg-zinc-950 p-2 rounded border border-zinc-200/70 dark:border-zinc-800">
                  {dbPath}
                </div>
              )}
              <div className="space-y-1 max-h-[340px] overflow-y-auto pr-1">
                {tables.map((t) => (
                  <button
                    key={t.name}
                    onClick={() => handleSelectTable(t.name)}
                    className={`w-full flex items-center justify-between px-2.5 py-2 rounded-lg text-xs text-left transition-colors ${
                      selectedTable === t.name
                        ? 'bg-zinc-900 text-white dark:bg-zinc-100 dark:text-zinc-900'
                        : 'hover:bg-zinc-100 dark:hover:bg-zinc-800 text-zinc-700 dark:text-zinc-300'
                    }`}
                  >
                    <span className="flex items-center gap-2 truncate font-mono">
                      <Table2 className="w-3.5 h-3.5 shrink-0 opacity-70" />
                      <span className="truncate">{t.name}</span>
                    </span>
                    <span className="text-[11px] opacity-75 tabular-nums">
                      {t.row_count ?? '—'}
                    </span>
                  </button>
                ))}
              </div>

              {/* Selected Table Schema */}
              {selectedTable && (
                <div className="pt-3 border-t border-zinc-200 dark:border-zinc-800 space-y-2">
                  <div className="flex items-center justify-between">
                    <span className="text-xs font-semibold text-zinc-800 dark:text-zinc-200">
                      Schema: <code>{selectedTable}</code>
                    </span>
                    <button
                      onClick={() => {
                        const q = `SELECT * FROM "${selectedTable}" LIMIT 100;`;
                        setSqlText(q);
                        handleRunSql(q);
                      }}
                      className="text-[11px] text-blue-600 dark:text-blue-400 hover:underline"
                    >
                      Query table
                    </button>
                  </div>
                  {loadingSchema ? (
                    <div className="py-4 text-xs text-zinc-400">Loading schema...</div>
                  ) : tableSchema ? (
                    <>
                      <div className="max-h-52 overflow-y-auto border border-zinc-200 dark:border-zinc-800 rounded-lg">
                        <table className="w-full text-[11px]">
                          <thead className="bg-zinc-50 dark:bg-zinc-950 text-zinc-500">
                            <tr>
                              <th className="text-left px-2 py-1">Column</th>
                              <th className="text-left px-2 py-1">Type</th>
                              <th className="text-left px-2 py-1">Key</th>
                            </tr>
                          </thead>
                          <tbody className="divide-y divide-zinc-100 dark:divide-zinc-800">
                            {tableSchema.columns.map((c) => (
                              <tr key={c.cid}>
                                <td className="px-2 py-1 font-mono text-zinc-800 dark:text-zinc-200">
                                  {c.name}
                                </td>
                                <td className="px-2 py-1 text-zinc-500">{c.type || 'TEXT'}</td>
                                <td className="px-2 py-1">
                                  {c.pk ? (
                                    <span className="px-1 py-0.2 rounded bg-blue-100 text-blue-700 dark:bg-blue-950 dark:text-blue-300 text-[10px]">
                                      PK
                                    </span>
                                  ) : c.notnull ? (
                                    <span className="text-[10px] text-zinc-400">NN</span>
                                  ) : (
                                    ''
                                  )}
                                </td>
                              </tr>
                            ))}
                          </tbody>
                        </table>
                      </div>
                      {tableSchema.create_sql && (
                        <pre className="p-2 rounded bg-zinc-50 dark:bg-zinc-950 border border-zinc-200 dark:border-zinc-800 text-[10px] font-mono text-zinc-600 dark:text-zinc-400 overflow-x-auto whitespace-pre-wrap">
                          {tableSchema.create_sql}
                        </pre>
                      )}
                    </>
                  ) : null}
                </div>
              )}
            </div>

            {/* Right: SQL Query Runner & Results */}
            <div className="lg:col-span-8 space-y-4">
              <div className="rounded-xl border border-zinc-200 dark:border-zinc-800 bg-white dark:bg-zinc-900 p-4 space-y-3">
                <div className="flex flex-wrap items-center justify-between gap-2">
                  <span className="text-xs font-semibold text-zinc-800 dark:text-zinc-200">
                    Custom SQL Query (Read-Only)
                  </span>
                  <div className="flex flex-wrap gap-1.5">
                    {SAMPLE_QUERIES.map((sq) => (
                      <button
                        key={sq.label}
                        onClick={() => {
                          setSqlText(sq.sql);
                          handleRunSql(sq.sql);
                        }}
                        className="px-2 py-1 rounded-md text-[11px] border border-zinc-200 dark:border-zinc-700 hover:bg-zinc-100 dark:hover:bg-zinc-800 text-zinc-600 dark:text-zinc-300"
                      >
                        {sq.label}
                      </button>
                    ))}
                  </div>
                </div>

                <textarea
                  value={sqlText}
                  onChange={(e) => setSqlText(e.target.value)}
                  rows={5}
                  spellCheck={false}
                  className="w-full p-3 rounded-lg border border-zinc-300 dark:border-zinc-700 bg-zinc-50 dark:bg-zinc-950 font-mono text-xs text-zinc-900 dark:text-zinc-100 focus:outline-none"
                  placeholder="SELECT * FROM extracted_aadhar_records LIMIT 50;"
                />

                <div className="flex flex-wrap items-center justify-between gap-2">
                  <div className="flex items-center gap-2">
                    <button
                      onClick={() => handleRunSql()}
                      disabled={runningSql}
                      className="inline-flex items-center gap-1.5 px-4 py-2 rounded-lg text-xs font-medium bg-zinc-900 text-white dark:bg-zinc-100 dark:text-zinc-900 disabled:opacity-60"
                    >
                      {runningSql ? (
                        <Loader2 className="w-3.5 h-3.5 animate-spin" />
                      ) : (
                        <Play className="w-3.5 h-3.5" />
                      )}
                      Execute SQL
                    </button>
                    <button
                      onClick={handleExportCsv}
                      disabled={exportingCsv}
                      className="inline-flex items-center gap-1.5 px-3.5 py-2 rounded-lg text-xs font-medium border border-zinc-200 dark:border-zinc-700 hover:bg-zinc-100 dark:hover:bg-zinc-800"
                    >
                      <Download className="w-3.5 h-3.5" />
                      {exportingCsv ? 'Exporting...' : 'Export Results as CSV'}
                    </button>
                  </div>
                  {queryResult && (
                    <span className="text-xs text-zinc-500">
                      Returned <strong>{queryResult.row_count}</strong> rows
                      {queryResult.truncated ? ` (capped at ${queryResult.limit})` : ''}
                    </span>
                  )}
                </div>

                {queryError && (
                  <div className="p-3 rounded-lg bg-red-50 dark:bg-red-950/50 border border-red-200 dark:border-red-900 text-xs text-red-700 dark:text-red-300 font-mono">
                    {queryError}
                  </div>
                )}
              </div>

              {/* Query Results Table */}
              {queryResult && (
                <div className="rounded-xl border border-zinc-200 dark:border-zinc-800 bg-white dark:bg-zinc-900 overflow-hidden">
                  <div className="overflow-x-auto max-h-[460px]">
                    <table className="w-full text-xs text-left">
                      <thead className="bg-zinc-50 dark:bg-zinc-950 border-b border-zinc-200 dark:border-zinc-800 sticky top-0">
                        <tr>
                          {queryResult.columns.map((col) => (
                            <th
                              key={col}
                              className="px-3 py-2 font-semibold font-mono text-[11px] text-zinc-600 dark:text-zinc-300 whitespace-nowrap"
                            >
                              {col}
                            </th>
                          ))}
                        </tr>
                      </thead>
                      <tbody className="divide-y divide-zinc-100 dark:divide-zinc-800">
                        {queryResult.rows.length === 0 ? (
                          <tr>
                            <td
                              colSpan={Math.max(1, queryResult.columns.length)}
                              className="px-3 py-6 text-center text-zinc-400"
                            >
                              Query returned 0 rows.
                            </td>
                          </tr>
                        ) : (
                          queryResult.rows.map((row, rIdx) => (
                            <tr key={rIdx} className="hover:bg-zinc-50/70 dark:hover:bg-zinc-800/40">
                              {row.map((val, cIdx) => (
                                <td
                                  key={cIdx}
                                  className="px-3 py-2 text-zinc-800 dark:text-zinc-200 max-w-xs truncate"
                                  title={val === null ? 'NULL' : String(val)}
                                >
                                  {val === null ? (
                                    <span className="text-zinc-400 italic">NULL</span>
                                  ) : (
                                    String(val)
                                  )}
                                </td>
                              ))}
                            </tr>
                          ))
                        )}
                      </tbody>
                    </table>
                  </div>
                </div>
              )}
            </div>
          </div>
        ) : (
          /* ML Parameters & Experimental Runner */
          <div className="space-y-5">
            <div className="p-5 rounded-xl border border-zinc-200 dark:border-zinc-800 bg-white dark:bg-zinc-900 space-y-4">
              <div className="flex flex-wrap items-center justify-between gap-3">
                <div className="flex items-center gap-2">
                  <Sparkles className="w-4 h-4 text-zinc-500" />
                  <h2 className="text-sm font-semibold">
                    Run Experimental Models on Existing Indexed Pages (CPU)
                  </h2>
                </div>
                <button
                  onClick={loadMlInfo}
                  className="text-xs text-zinc-500 hover:text-zinc-900 dark:hover:text-zinc-100 flex items-center gap-1"
                >
                  <RefreshCw className={`w-3.5 h-3.5 ${loadingMl ? 'animate-spin' : ''}`} />
                  Refresh ML Info
                </button>
              </div>

              <div className="flex flex-wrap items-center gap-3 text-xs">
                <select
                  value={targetProjectId}
                  onChange={(e) => setTargetProjectId(e.target.value)}
                  className="px-3 py-2 rounded-lg border border-zinc-200 dark:border-zinc-700 bg-zinc-50 dark:bg-zinc-950"
                >
                  <option value="">All Projects</option>
                  {projects.map((p) => (
                    <option key={p.id} value={p.id}>
                      {p.name}
                    </option>
                  ))}
                </select>
                <button
                  onClick={handleRunExperimentalBatch}
                  disabled={runningPipeline}
                  className="inline-flex items-center gap-1.5 px-4 py-2 rounded-lg font-medium bg-zinc-900 text-white dark:bg-zinc-100 dark:text-zinc-900 disabled:opacity-60"
                >
                  {runningPipeline ? (
                    <Loader2 className="w-3.5 h-3.5 animate-spin" />
                  ) : (
                    <Play className="w-3.5 h-3.5" />
                  )}
                  {runningPipeline
                    ? 'Running CPU Inference & Extraction...'
                    : 'Run Classifier & Structured Extractor'}
                </button>
              </div>

              {pipelineResult && (
                <div className="p-3 rounded-lg bg-emerald-50 dark:bg-emerald-950/40 border border-emerald-200 dark:border-emerald-900 text-xs text-emerald-800 dark:text-emerald-200">
                  Processed <strong>{pipelineResult.processed_pages}</strong> pages · Classified:{' '}
                  <strong>{pipelineResult.classified}</strong> · Aadhar rows upserted:{' '}
                  <strong>{pipelineResult.aadhar_records_upserted}</strong> · Samagra member rows
                  upserted: <strong>{pipelineResult.samagra_members_upserted}</strong>
                </div>
              )}
            </div>

            {mlInfo && (
              <div className="grid grid-cols-1 lg:grid-cols-2 gap-5">
                <div className="p-5 rounded-xl border border-zinc-200 dark:border-zinc-800 bg-white dark:bg-zinc-900 space-y-3 text-xs">
                  <h3 className="text-sm font-semibold">Runtime Model Status &amp; DB Counts</h3>
                  <div className="space-y-1.5">
                    <div>
                      Models directory:{' '}
                      <code className="text-[11px] bg-zinc-100 dark:bg-zinc-800 px-1.5 py-0.5 rounded">
                        {mlInfo.experimental_models_dir}
                      </code>
                    </div>
                    <div>
                      Classifier ONNX ready:{' '}
                      <strong>{mlInfo.classifier_ready ? 'Yes (CPU ONNX)' : 'Not trained yet'}</strong>
                    </div>
                    <div>
                      Extractor ONNX ready:{' '}
                      <strong>
                        Aadhar={mlInfo.extractor_ready.aadhar_onnx ? 'Yes' : 'No'}, Samagra=
                        {mlInfo.extractor_ready.samagra_onnx ? 'Yes' : 'No'}
                      </strong>
                    </div>
                    <div>
                      Extracted Aadhar rows:{' '}
                      <strong>{mlInfo.db_stats.extracted_aadhar_records}</strong>
                    </div>
                    <div>
                      Extracted Samagra members:{' '}
                      <strong>{mlInfo.db_stats.extracted_samagra_members}</strong> (Students flagged:{' '}
                      <strong>{mlInfo.db_stats.extracted_samagra_students}</strong>)
                    </div>
                  </div>
                  <pre className="p-3 rounded-lg bg-zinc-50 dark:bg-zinc-950 border border-zinc-200 dark:border-zinc-800 text-[11px] font-mono overflow-x-auto max-h-72">
                    {JSON.stringify(mlInfo.classifier_meta, null, 2)}
                  </pre>
                </div>

                <div className="p-5 rounded-xl border border-zinc-200 dark:border-zinc-800 bg-white dark:bg-zinc-900 space-y-3 text-xs">
                  <h3 className="text-sm font-semibold">Training Report &amp; Hyperparameters</h3>
                  <pre className="p-3 rounded-lg bg-zinc-50 dark:bg-zinc-950 border border-zinc-200 dark:border-zinc-800 text-[11px] font-mono overflow-x-auto max-h-96">
                    {JSON.stringify(
                      Object.keys(mlInfo.training_report || {}).length > 0
                        ? mlInfo.training_report
                        : mlInfo.extractor_meta,
                      null,
                      2
                    )}
                  </pre>
                </div>
              </div>
            )}
          </div>
        )}
      </div>
    </div>
  );
};
