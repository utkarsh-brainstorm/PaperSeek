import React, { useEffect, useRef, useState } from 'react';
import {
  AlertTriangle,
  Download,
  FileText,
  Filter,
  Layers,
  Loader2,
  Search,
  Sparkles,
  Users,
  X,
} from 'lucide-react';
import { api } from '../services/api';
import type { Batch, Project, SearchResultItem } from '../types';

interface SearchWorkspaceProps {
  projects: Project[];
  batchesByProject: Record<string, Batch[]>;
  initialProjectId?: string | null;
  initialBatchId?: string | null;
  searchInputRef: React.RefObject<HTMLInputElement>;
  onOpenResult: (documentId: string, pageNumber: number, query: string) => void;
  onOpenCluster?: (
    projectId: string,
    target: { tab: 'students' | 'types'; clusterId?: string | null; docType?: string | null }
  ) => void;
}

const DOC_TYPES = [
  { value: 'all', label: 'All Types' },
  { value: 'transfer_certificate', label: 'Transfer Certificate' },
  { value: 'marksheet', label: 'Marksheet' },
  { value: 'migration_certificate', label: 'Migration Certificate' },
  { value: 'birth_certificate', label: 'Birth Certificate' },
  { value: 'admission_form', label: 'Admission Form' },
  { value: 'identity_document', label: 'Identity Document (Aadhaar/ID)' },
  { value: 'samagra_id', label: 'Samagra ID' },
  { value: 'address_proof', label: 'Address Proof' },
  { value: 'other', label: 'Other' },
];

const EXAMPLE_QUERIES = [
  'Rahul Sharma',
  'Mahesh Sharma',
  '2012',
  'Kannod',
  'जन्म प्रमाण पत्र',
  'transfer certificate',
];

export const SearchWorkspace: React.FC<SearchWorkspaceProps> = ({
  projects,
  batchesByProject,
  initialProjectId = null,
  initialBatchId = null,
  searchInputRef,
  onOpenResult,
  onOpenCluster,
}) => {
  const [query, setQuery] = useState('');
  const [projectId, setProjectId] = useState<string>(initialProjectId || '');
  const [batchId, setBatchId] = useState<string>(initialBatchId || '');
  const [docType, setDocType] = useState<string>('all');
  const [status, setStatus] = useState<string>('all');

  const [results, setResults] = useState<SearchResultItem[]>([]);
  const [total, setTotal] = useState(0);
  const [latencyMs, setLatencyMs] = useState<number | null>(null);
  const [loading, setLoading] = useState(false);
  const [hasSearched, setHasSearched] = useState(false);
  const [offset, setOffset] = useState(0);
  const limit = 24;

  const timerRef = useRef<number | null>(null);

  useEffect(() => {
    if (initialProjectId !== undefined && initialProjectId !== null) {
      setProjectId(initialProjectId);
    }
  }, [initialProjectId]);

  useEffect(() => {
    if (initialBatchId !== undefined && initialBatchId !== null) {
      setBatchId(initialBatchId);
    }
  }, [initialBatchId]);

  const runSearch = async (q: string, nextOffset = 0, append = false) => {
    const trimmed = q.trim();
    if (!trimmed) {
      setResults([]);
      setTotal(0);
      setLatencyMs(null);
      setHasSearched(false);
      return;
    }
    setLoading(true);
    try {
      const res = await api.search({
        q: trimmed,
        projectId: projectId || null,
        batchId: batchId || null,
        docType,
        status,
        limit,
        offset: nextOffset,
      });
      setResults((prev) => (append ? [...prev, ...res.results] : res.results));
      setTotal(res.total);
      setLatencyMs(res.latency_ms);
      setOffset(nextOffset);
      setHasSearched(true);
    } catch (err) {
      console.error(err);
    } finally {
      setLoading(false);
    }
  };

  useEffect(() => {
    if (timerRef.current) window.clearTimeout(timerRef.current);
    timerRef.current = window.setTimeout(() => {
      runSearch(query, 0, false);
    }, 180);
    return () => {
      if (timerRef.current) window.clearTimeout(timerRef.current);
    };
  }, [query, projectId, batchId, docType, status]);

  const availableBatches = projectId ? batchesByProject[projectId] || [] : [];

  const formatDocType = (dt: string) =>
    dt.replace(/_/g, ' ').replace(/\b\w/g, (c) => c.toUpperCase());

  return (
    <div className="flex flex-col h-full">
      {/* Sticky Search Header */}
      <div className="border-b border-zinc-200 dark:border-zinc-800 bg-white/90 dark:bg-zinc-950/90 backdrop-blur-sm px-6 py-4 space-y-3">
        <div className="max-w-5xl mx-auto">
          <div className="relative flex items-center">
            <Search className="w-5 h-5 text-zinc-400 absolute left-3.5 pointer-events-none" />
            <input
              ref={searchInputRef}
              type="text"
              value={query}
              onChange={(e) => setQuery(e.target.value)}
              onKeyDown={(e) => {
                if (e.key === 'Enter') {
                  if (timerRef.current) window.clearTimeout(timerRef.current);
                  runSearch(query, 0, false);
                }
              }}
              placeholder="Search names, father's name, dates, numbers, addresses, Hindi or English phrases..."
              className="w-full pl-11 pr-20 py-3 rounded-xl border border-zinc-300 dark:border-zinc-700 bg-white dark:bg-zinc-900 text-base text-zinc-900 dark:text-zinc-100 placeholder:text-zinc-400 focus:outline-none focus:ring-2 focus:ring-zinc-900/15 dark:focus:ring-zinc-100/20 focus:border-zinc-400 dark:focus:border-zinc-500 shadow-xs transition-all"
            />
            <div className="absolute right-3 flex items-center gap-1.5">
              {loading && <Loader2 className="w-4 h-4 animate-spin text-zinc-400" />}
              {query && (
                <button
                  onClick={() => setQuery('')}
                  className="p-1 rounded-md text-zinc-400 hover:text-zinc-700 dark:hover:text-zinc-200 hover:bg-zinc-100 dark:hover:bg-zinc-800"
                  title="Clear search"
                >
                  <X className="w-4 h-4" />
                </button>
              )}
            </div>
          </div>

          {/* Scope & Filters Row */}
          <div className="mt-2.5 flex flex-wrap items-center justify-between gap-2 text-xs">
            <div className="flex flex-wrap items-center gap-2">
              <span className="inline-flex items-center gap-1 text-zinc-500 dark:text-zinc-400 mr-1">
                <Filter className="w-3.5 h-3.5" />
                Scope:
              </span>
              <select
                value={projectId}
                onChange={(e) => {
                  setProjectId(e.target.value);
                  setBatchId('');
                }}
                className="px-2.5 py-1 rounded-md border border-zinc-200 dark:border-zinc-800 bg-zinc-50 dark:bg-zinc-900 text-zinc-700 dark:text-zinc-300 focus:outline-none"
              >
                <option value="">All Projects</option>
                {projects.map((p) => (
                  <option key={p.id} value={p.id}>
                    {p.name}
                  </option>
                ))}
              </select>

              {projectId && (
                <select
                  value={batchId}
                  onChange={(e) => setBatchId(e.target.value)}
                  className="px-2.5 py-1 rounded-md border border-zinc-200 dark:border-zinc-800 bg-zinc-50 dark:bg-zinc-900 text-zinc-700 dark:text-zinc-300 focus:outline-none"
                >
                  <option value="">All Batches in Project</option>
                  {availableBatches.map((b) => (
                    <option key={b.id} value={b.id}>
                      {b.name}
                    </option>
                  ))}
                </select>
              )}

              <select
                value={docType}
                onChange={(e) => setDocType(e.target.value)}
                className="px-2.5 py-1 rounded-md border border-zinc-200 dark:border-zinc-800 bg-zinc-50 dark:bg-zinc-900 text-zinc-700 dark:text-zinc-300 focus:outline-none"
              >
                {DOC_TYPES.map((dt) => (
                  <option key={dt.value} value={dt.value}>
                    {dt.label}
                  </option>
                ))}
              </select>

              <select
                value={status}
                onChange={(e) => setStatus(e.target.value)}
                className="px-2.5 py-1 rounded-md border border-zinc-200 dark:border-zinc-800 bg-zinc-50 dark:bg-zinc-900 text-zinc-700 dark:text-zinc-300 focus:outline-none"
              >
                <option value="all">Any Status</option>
                <option value="COMPLETED">Completed</option>
                <option value="needs_review">Needs Review</option>
              </select>
            </div>

            {hasSearched && (
              <div className="flex items-center gap-3 text-zinc-500 dark:text-zinc-400">
                <span>
                  Found <strong className="text-zinc-900 dark:text-zinc-100">{total}</strong> matching{' '}
                  {total === 1 ? 'page' : 'pages'}
                  {latencyMs !== null && ` (${latencyMs} ms)`}
                </span>
                {total > 0 && (
                  <a
                    href={api.getSearchExportUrl({
                      q: query.trim(),
                      projectId: projectId || null,
                      batchId: batchId || null,
                      docType,
                    })}
                    className="inline-flex items-center gap-1 px-2 py-1 rounded-md border border-zinc-200 dark:border-zinc-700 hover:bg-zinc-100 dark:hover:bg-zinc-800 text-zinc-700 dark:text-zinc-300"
                  >
                    <Download className="w-3 h-3" />
                    CSV
                  </a>
                )}
              </div>
            )}
          </div>
        </div>
      </div>

      {/* Results Body */}
      <div className="flex-1 overflow-y-auto px-6 py-6">
        <div className="max-w-5xl mx-auto">
          {!hasSearched ? (
            <div className="py-16 text-center max-w-lg mx-auto">
              <div className="w-12 h-12 rounded-2xl bg-zinc-100 dark:bg-zinc-900 border border-zinc-200 dark:border-zinc-800 flex items-center justify-center mx-auto mb-4">
                <Sparkles className="w-5 h-5 text-zinc-600 dark:text-zinc-300" />
              </div>
              <h2 className="text-lg font-semibold text-zinc-900 dark:text-zinc-100">
                Find documents, not files
              </h2>
              <p className="mt-1.5 text-sm text-zinc-500 dark:text-zinc-400">
                Search across scanned PDFs and images in Hindi and English. Every matching page is
                shown visually so you can inspect it immediately.
              </p>
              <div className="mt-6 flex flex-wrap justify-center gap-2">
                {EXAMPLE_QUERIES.map((ex) => (
                  <button
                    key={ex}
                    onClick={() => setQuery(ex)}
                    className="px-3 py-1.5 rounded-lg text-xs font-medium border border-zinc-200 dark:border-zinc-800 bg-white dark:bg-zinc-900 text-zinc-700 dark:text-zinc-300 hover:border-zinc-400 dark:hover:border-zinc-600 transition-colors"
                  >
                    {ex}
                  </button>
                ))}
              </div>
            </div>
          ) : results.length === 0 && !loading ? (
            <div className="py-16 text-center">
              <FileText className="w-10 h-10 text-zinc-300 dark:text-zinc-700 mx-auto mb-3" />
              <p className="text-sm font-medium text-zinc-700 dark:text-zinc-300">
                No matching pages found for &ldquo;{query}&rdquo;
              </p>
              <p className="text-xs text-zinc-500 dark:text-zinc-400 mt-1">
                Try fewer keywords, a partial name, a date/number, or widen your project/batch scope.
              </p>
            </div>
          ) : (
            <>
              {/* TWO-COLUMN VISUAL RESULT GRID */}
              <div className="grid grid-cols-1 md:grid-cols-2 gap-5">
                {results.map((item) => (
                  <div
                    key={item.page_id}
                    onClick={() => onOpenResult(item.document_id, item.page_number, query)}
                    className="group cursor-pointer rounded-xl border border-zinc-200 dark:border-zinc-800 bg-white dark:bg-zinc-900 overflow-hidden hover:border-zinc-400 dark:hover:border-zinc-600 hover:shadow-md transition-all flex flex-col"
                  >
                    {/* Large Scanned Page Thumbnail */}
                    <div className="relative bg-zinc-100 dark:bg-zinc-950 border-b border-zinc-200 dark:border-zinc-800 aspect-[4/3] overflow-hidden flex items-center justify-center p-2">
                      <img
                        src={item.thumbnail_url}
                        alt={`${item.original_filename} page ${item.page_number}`}
                        loading="lazy"
                        className="max-h-full max-w-full object-contain rounded shadow-xs group-hover:scale-[1.015] transition-transform duration-200"
                      />
                      <div className="absolute top-2.5 right-2.5 px-2 py-0.5 rounded-md text-[11px] font-semibold bg-zinc-900/85 text-white dark:bg-zinc-100/90 dark:text-zinc-900 backdrop-blur-xs">
                        Match: {item.match_score}%
                      </div>
                      {item.quality_flags.length > 0 && (
                        <div
                          className="absolute top-2.5 left-2.5 px-2 py-0.5 rounded-md text-[11px] font-medium bg-amber-100/95 text-amber-800 dark:bg-amber-950/90 dark:text-amber-300 flex items-center gap-1"
                          title={`Quality flags: ${item.quality_flags.join(', ')}`}
                        >
                          <AlertTriangle className="w-3 h-3" />
                          {item.quality_flags[0].replace('_', ' ')}
                        </div>
                      )}
                    </div>

                    {/* Card Details */}
                    <div className="p-3.5 space-y-2 flex-1 flex flex-col justify-between select-text">
                      <div>
                        <div className="flex items-start justify-between gap-2">
                          <h3 className="text-sm font-semibold text-zinc-900 dark:text-zinc-100 truncate">
                            {item.original_filename}
                          </h3>
                          <span className="shrink-0 text-[10px] font-medium px-2 py-0.5 rounded-full bg-zinc-100 text-zinc-600 dark:bg-zinc-800 dark:text-zinc-300">
                            {formatDocType(item.doc_type)}
                          </span>
                        </div>
                        <div className="mt-0.5 text-xs text-zinc-500 dark:text-zinc-400 flex items-center gap-1.5 flex-wrap">
                          <span className="font-medium text-zinc-700 dark:text-zinc-300">
                            Page {item.page_number}
                            {item.total_pages > 1 ? ` of ${item.total_pages}` : ''}
                          </span>
                          {item.sequence_code && (
                            <>
                              <span>·</span>
                              <code className="text-[10px] px-1.5 py-0.5 rounded bg-zinc-100 dark:bg-zinc-800 text-zinc-700 dark:text-zinc-300">
                                {item.sequence_code}
                              </code>
                            </>
                          )}
                          <span>·</span>
                          <span className="truncate">{item.batch_name}</span>
                          {!projectId && (
                            <>
                              <span>·</span>
                              <span className="truncate text-zinc-400">{item.project_name}</span>
                            </>
                          )}
                        </div>
                      </div>

                      {item.matched_entities.length > 0 && (
                        <div className="flex flex-wrap gap-1">
                          {item.matched_entities.slice(0, 2).map((ent, idx) => (
                            <span
                              key={idx}
                              className="text-[11px] px-1.5 py-0.5 rounded bg-emerald-50 text-emerald-700 dark:bg-emerald-950/60 dark:text-emerald-300 truncate max-w-full"
                            >
                              {ent}
                            </span>
                          ))}
                        </div>
                      )}

                      {item.snippet && (
                        <p
                          className="text-xs text-zinc-600 dark:text-zinc-400 line-clamp-3 leading-relaxed"
                          dangerouslySetInnerHTML={{ __html: item.snippet }}
                        />
                      )}

                      {onOpenCluster && (
                        <div className="pt-2 border-t border-zinc-100 dark:border-zinc-800/80 flex flex-wrap items-center gap-1.5">
                          {item.student_cluster_id && item.student_cluster_name && (
                            <button
                              type="button"
                              onClick={(e) => {
                                e.stopPropagation();
                                onOpenCluster(item.project_id, {
                                  tab: 'students',
                                  clusterId: item.student_cluster_id,
                                });
                              }}
                              title={`Open student cluster: ${item.student_cluster_name}`}
                              className="inline-flex items-center gap-1 text-[11px] font-medium px-2 py-0.5 rounded-md bg-blue-50 text-blue-700 hover:bg-blue-100 dark:bg-blue-950/60 dark:text-blue-300 dark:hover:bg-blue-900/60 transition-colors"
                            >
                              <Users className="w-3 h-3" />
                              <span className="truncate max-w-[160px]">{item.student_cluster_name}</span>
                            </button>
                          )}
                          <button
                            type="button"
                            onClick={(e) => {
                              e.stopPropagation();
                              onOpenCluster(item.project_id, {
                                tab: 'types',
                                docType: item.doc_type,
                              });
                            }}
                            title={`Open ${formatDocType(item.doc_type)} document-type cluster`}
                            className="inline-flex items-center gap-1 text-[11px] font-medium px-2 py-0.5 rounded-md border border-zinc-200 dark:border-zinc-700 bg-zinc-50 hover:bg-zinc-100 dark:bg-zinc-950 dark:hover:bg-zinc-800 text-zinc-700 dark:text-zinc-300 transition-colors"
                          >
                            <Layers className="w-3 h-3" />
                            <span>{formatDocType(item.doc_type)} Cluster</span>
                          </button>
                        </div>
                      )}
                    </div>
                  </div>
                ))}
              </div>

              {results.length < total && (
                <div className="mt-6 text-center">
                  <button
                    onClick={() => runSearch(query, offset + limit, true)}
                    disabled={loading}
                    className="px-4 py-2 rounded-lg text-sm font-medium border border-zinc-300 dark:border-zinc-700 bg-white dark:bg-zinc-900 text-zinc-800 dark:text-zinc-200 hover:bg-zinc-50 dark:hover:bg-zinc-800 disabled:opacity-50"
                  >
                    {loading ? 'Loading...' : `Load more (${total - results.length} remaining)`}
                  </button>
                </div>
              )}
            </>
          )}
        </div>
      </div>
    </div>
  );
};
