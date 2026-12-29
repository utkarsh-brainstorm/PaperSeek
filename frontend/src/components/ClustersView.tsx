import React, { useEffect, useRef, useState } from 'react';
import {
  ArrowLeft,
  Check,
  CheckCircle2,
  Download,
  FolderTree,
  Layers,
  Link2,
  Loader2,
  RefreshCw,
  Search,
  Users,
  X,
} from 'lucide-react';
import { api } from '../services/api';
import type { Project, ProjectClustersData } from '../types';

interface ClustersViewProps {
  project: Project;
  initialTab?: 'students' | 'types';
  focusClusterId?: string | null;
  focusDocType?: string | null;
  initialSearchQuery?: string;
  onBackToProject: () => void;
  onOpenPage: (documentId: string, pageNumber: number) => void;
}

export const ClustersView: React.FC<ClustersViewProps> = ({
  project,
  initialTab = 'students',
  focusClusterId = null,
  focusDocType = null,
  initialSearchQuery = '',
  onBackToProject,
  onOpenPage,
}) => {
  const [data, setData] = useState<ProjectClustersData | null>(null);
  const [loading, setLoading] = useState(true);
  const [searching, setSearching] = useState(false);
  const [rebuilding, setRebuilding] = useState(false);
  const [enableClustering, setEnableClustering] = useState(false);
  const [tab, setTab] = useState<'students' | 'types'>(initialTab);
  const [searchQuery, setSearchQuery] = useState(initialSearchQuery);
  const [highlightedClusterId, setHighlightedClusterId] = useState<string | null>(focusClusterId);
  const [highlightedDocType, setHighlightedDocType] = useState<string | null>(focusDocType);

  const clusterRefs = useRef<Record<string, HTMLDivElement | null>>({});
  const typeRefs = useRef<Record<string, HTMLDivElement | null>>({});

  useEffect(() => {
    setTab(initialTab);
    setHighlightedClusterId(focusClusterId);
    setHighlightedDocType(focusDocType);
    if (initialSearchQuery !== undefined) {
      setSearchQuery(initialSearchQuery);
    }
  }, [initialTab, focusClusterId, focusDocType, initialSearchQuery, project.id]);

  const loadData = async (q = searchQuery) => {
    if (!data) setLoading(true);
    else setSearching(true);
    try {
      const [clustersRes, settingsRes] = await Promise.all([
        api.getProjectClusters(project.id, q),
        api.getSettings(),
      ]);
      setData(clustersRes);
      setEnableClustering(Boolean(settingsRes.enable_clustering));
    } catch (err) {
      console.error(err);
    } finally {
      setLoading(false);
      setSearching(false);
    }
  };

  // Automatic debounced search as user types (by name, entity, filename, sequence, or OCR content)
  useEffect(() => {
    const timer = window.setTimeout(() => {
      loadData(searchQuery);
    }, 180);
    return () => window.clearTimeout(timer);
  }, [project.id, searchQuery]);

  // Smoothly scroll focused cluster/doc-type into view after data arrives
  useEffect(() => {
    if (loading || !data) return;
    if (tab === 'students' && highlightedClusterId) {
      const el = clusterRefs.current[highlightedClusterId];
      if (el) {
        setTimeout(() => el.scrollIntoView({ behavior: 'smooth', block: 'center' }), 60);
      }
    } else if (tab === 'types' && highlightedDocType) {
      const el = typeRefs.current[highlightedDocType];
      if (el) {
        setTimeout(() => el.scrollIntoView({ behavior: 'smooth', block: 'center' }), 60);
      }
    }
  }, [loading, data, tab, highlightedClusterId, highlightedDocType]);

  const handleToggleAutoCluster = async (checked: boolean) => {
    setEnableClustering(checked);
    await api.updateSettings({ enable_clustering: checked });
    if (checked && (!data || data.student_clusters.length === 0)) {
      await handleRebuild();
    }
  };

  const handleRebuild = async () => {
    setRebuilding(true);
    try {
      await api.rebuildProjectClusters(project.id);
      await loadData(searchQuery);
    } catch (err: any) {
      alert(err?.message || 'Clustering failed');
    } finally {
      setRebuilding(false);
    }
  };

  const handleVerifyCluster = async (clusterId: string) => {
    await api.verifyCluster(clusterId, true);
    await loadData(searchQuery);
  };

  const formatDocType = (dt: string) =>
    dt.replace(/_/g, ' ').replace(/\b\w/g, (c) => c.toUpperCase());

  return (
    <div className="flex-1 overflow-y-auto px-6 py-6 select-text">
      <div className="max-w-6xl mx-auto space-y-5">
        {/* Header */}
        <div className="flex flex-wrap items-start justify-between gap-4">
          <div className="space-y-1">
            <button
              onClick={onBackToProject}
              className="inline-flex items-center gap-1 text-xs text-zinc-500 hover:text-zinc-900 dark:hover:text-zinc-100"
            >
              <ArrowLeft className="w-3.5 h-3.5" />
              {project.name}
            </button>
            <h1 className="text-xl font-semibold tracking-tight text-zinc-900 dark:text-zinc-100 flex items-center gap-2">
              <Link2 className="w-5 h-5 text-zinc-500" />
              Document Links &amp; Clusters
            </h1>
            <p className="text-xs text-zinc-500">
              Link pages belonging to the same student across certificates/forms, or browse all
              children by document type.
            </p>
          </div>

          <div className="flex flex-wrap items-center gap-3">
            <label className="inline-flex items-center gap-2 px-3 py-1.5 rounded-lg border border-zinc-200 dark:border-zinc-800 bg-white dark:bg-zinc-900 text-xs cursor-pointer">
              <input
                type="checkbox"
                checked={enableClustering}
                onChange={(e) => handleToggleAutoCluster(e.target.checked)}
              />
              <span>Auto-link on import</span>
            </label>
            <a
              href={api.getClustersDownloadUrl(project.id, {
                mode: tab === 'students' ? 'students' : 'types',
              })}
              download
              className="inline-flex items-center gap-1.5 px-3 py-1.5 rounded-lg text-xs font-medium border border-zinc-200 dark:border-zinc-800 bg-white dark:bg-zinc-900 hover:bg-zinc-50 dark:hover:bg-zinc-800"
            >
              <Download className="w-3.5 h-3.5" />
              {tab === 'students' ? 'Download Student ZIP' : 'Download Doc-Type ZIP'}
            </a>
            <button
              onClick={handleRebuild}
              disabled={rebuilding}
              className="inline-flex items-center gap-1.5 px-3.5 py-2 rounded-lg text-xs font-medium bg-zinc-900 text-white dark:bg-zinc-100 dark:text-zinc-900 disabled:opacity-60"
            >
              {rebuilding ? (
                <Loader2 className="w-3.5 h-3.5 animate-spin" />
              ) : (
                <RefreshCw className="w-3.5 h-3.5" />
              )}
              {rebuilding ? 'Linking Documents...' : 'Build / Refresh Clusters'}
            </button>
          </div>
        </div>

        {/* Cluster Name & Content Search Bar */}
        <div className="relative">
          <Search className="w-4 h-4 text-zinc-400 absolute left-3.5 top-1/2 -translate-y-1/2 pointer-events-none" />
          <input
            type="text"
            value={searchQuery}
            onChange={(e) => setSearchQuery(e.target.value)}
            placeholder="Search clusters automatically by student name, admission no., parent name, sequence code, or document OCR text..."
            className="w-full pl-10 pr-20 py-2.5 rounded-xl border border-zinc-200 dark:border-zinc-800 bg-white dark:bg-zinc-900 text-xs text-zinc-900 dark:text-zinc-100 placeholder:text-zinc-400 focus:outline-none focus:ring-2 focus:ring-zinc-900/10 dark:focus:ring-zinc-100/15"
          />
          <div className="absolute right-2.5 top-1/2 -translate-y-1/2 flex items-center gap-1.5">
            {searching && <Loader2 className="w-3.5 h-3.5 animate-spin text-zinc-400" />}
            {searchQuery && (
              <button
                onClick={() => setSearchQuery('')}
                title="Clear cluster search"
                className="p-1 rounded-md text-zinc-400 hover:text-zinc-700 dark:hover:text-zinc-200"
              >
                <X className="w-3.5 h-3.5" />
              </button>
            )}
          </div>
        </div>

        {/* Sub-tabs */}
        <div className="border-b border-zinc-200 dark:border-zinc-800 flex items-center justify-between gap-4">
          <div className="flex items-center gap-6">
            <button
              onClick={() => setTab('students')}
              className={`pb-2.5 text-xs font-semibold border-b-2 flex items-center gap-1.5 transition-colors ${
                tab === 'students'
                  ? 'border-zinc-900 text-zinc-900 dark:border-zinc-100 dark:text-zinc-100'
                  : 'border-transparent text-zinc-500 hover:text-zinc-800 dark:hover:text-zinc-200'
              }`}
            >
              <Users className="w-3.5 h-3.5" />
              Student Clusters ({data?.student_clusters.length || 0})
            </button>
            <button
              onClick={() => setTab('types')}
              className={`pb-2.5 text-xs font-semibold border-b-2 flex items-center gap-1.5 transition-colors ${
                tab === 'types'
                  ? 'border-zinc-900 text-zinc-900 dark:border-zinc-100 dark:text-zinc-100'
                  : 'border-transparent text-zinc-500 hover:text-zinc-800 dark:hover:text-zinc-200'
              }`}
            >
              <FolderTree className="w-3.5 h-3.5" />
              By Document Type ({data?.doc_type_groups.length || 0})
            </button>
          </div>
          {(highlightedClusterId || highlightedDocType) && (
            <button
              onClick={() => {
                setHighlightedClusterId(null);
                setHighlightedDocType(null);
              }}
              className="pb-2 text-[11px] text-zinc-500 hover:text-zinc-900 dark:hover:text-zinc-200"
            >
              Clear focus highlight
            </button>
          )}
        </div>

        {loading ? (
          <div className="py-12 flex items-center justify-center text-zinc-400">
            <Loader2 className="w-6 h-6 animate-spin" />
          </div>
        ) : !data ? null : tab === 'students' ? (
          data.student_clusters.length === 0 ? (
            <div className="p-10 rounded-xl border border-dashed border-zinc-300 dark:border-zinc-800 text-center space-y-3">
              <Users className="w-8 h-8 text-zinc-400 mx-auto" />
              <div className="text-sm font-medium">
                {searchQuery
                  ? `No student clusters match "${searchQuery}"`
                  : 'No student clusters built yet'}
              </div>
              <p className="text-xs text-zinc-500 max-w-md mx-auto">
                {searchQuery
                  ? 'Try another student name, keyword, number, or clear the cluster filter.'
                  : 'Document linking is optional so standard indexing stays fast. Click Build / Refresh Clusters to group related pages by student across all batches in this project.'}
              </p>
              {!searchQuery && (
                <button
                  onClick={handleRebuild}
                  disabled={rebuilding}
                  className="inline-flex items-center gap-1.5 px-3.5 py-2 rounded-lg text-xs font-medium bg-zinc-900 text-white dark:bg-zinc-100 dark:text-zinc-900"
                >
                  <Link2 className="w-3.5 h-3.5" />
                  Build Clusters Now
                </button>
              )}
            </div>
          ) : (
            <div className="space-y-4">
              {data.student_clusters.map((cl) => {
                const isFocused = highlightedClusterId === cl.id;
                const matchedSet = new Set(cl.matched_page_ids || []);
                return (
                  <div
                    key={cl.id}
                    ref={(el) => {
                      clusterRefs.current[cl.id] = el;
                    }}
                    className={`p-4 rounded-xl border bg-white dark:bg-zinc-900 space-y-3 transition-all ${
                      isFocused
                        ? 'border-blue-500 ring-2 ring-blue-500/20 dark:border-blue-400'
                        : 'border-zinc-200 dark:border-zinc-800'
                    }`}
                  >
                    <div className="flex flex-wrap items-center justify-between gap-3">
                      <div>
                        <div className="flex items-center gap-2 flex-wrap">
                          <h3 className="text-sm font-semibold text-zinc-900 dark:text-zinc-100">
                            {cl.cluster_name}
                          </h3>
                          <span className="text-[11px] px-2 py-0.5 rounded-full bg-zinc-100 dark:bg-zinc-800 text-zinc-600 dark:text-zinc-300">
                            {cl.page_count} {cl.page_count === 1 ? 'page' : 'pages'}
                          </span>
                          {matchedSet.size > 0 && (
                            <span className="text-[11px] px-2 py-0.5 rounded-full bg-emerald-50 text-emerald-700 dark:bg-emerald-950/60 dark:text-emerald-300">
                              {matchedSet.size} content match{matchedSet.size > 1 ? 'es' : ''}
                            </span>
                          )}
                          <span className="text-[11px] text-zinc-400">
                            {Math.round(cl.confidence * 100)}% confidence
                          </span>
                        </div>
                        <div className="mt-1 text-xs text-zinc-500 flex flex-wrap gap-x-4 gap-y-1">
                          {cl.admission_number && <span>Adm/Roll: {cl.admission_number}</span>}
                          {cl.father_name && <span>Father: {cl.father_name}</span>}
                          {cl.mother_name && <span>Mother: {cl.mother_name}</span>}
                          {cl.date_of_birth && <span>DOB: {cl.date_of_birth}</span>}
                        </div>
                        {cl.doc_checklist && (
                          <div className="mt-1.5 flex items-center gap-1.5 flex-wrap">
                            {(['Aadhar', 'TC', 'Marksheet', 'Samagra'] as const).map((docKey) => {
                              const present = Boolean(cl.doc_checklist?.[docKey]);
                              return (
                                <span
                                  key={docKey}
                                  title={`${docKey}: ${present ? 'Present' : 'Missing'}`}
                                  className={`inline-flex items-center gap-1 px-1.5 py-0.5 rounded text-[10px] font-medium border ${
                                    present
                                      ? 'bg-emerald-50 text-emerald-700 border-emerald-200 dark:bg-emerald-950/50 dark:text-emerald-300 dark:border-emerald-900'
                                      : 'bg-zinc-50 text-zinc-400 border-zinc-200 dark:bg-zinc-950 dark:text-zinc-600 dark:border-zinc-800'
                                  }`}
                                >
                                  <span
                                    className={`w-1.5 h-1.5 rounded-full ${
                                      present ? 'bg-emerald-500' : 'bg-zinc-300 dark:bg-zinc-700'
                                    }`}
                                  />
                                  {docKey}
                                </span>
                              );
                            })}
                          </div>
                        )}
                      </div>

                      <div className="flex items-center gap-2">
                        <a
                          href={api.getClustersDownloadUrl(project.id, { clusterId: cl.id })}
                          download
                          className="inline-flex items-center gap-1 px-2.5 py-1 rounded-lg text-xs font-medium border border-zinc-200 dark:border-zinc-800 hover:bg-zinc-50 dark:hover:bg-zinc-800"
                        >
                          <Download className="w-3 h-3" />
                          ZIP
                        </a>
                        {cl.needs_verification ? (
                          <button
                            onClick={() => handleVerifyCluster(cl.id)}
                            className="inline-flex items-center gap-1 px-2.5 py-1 rounded-lg text-xs font-medium bg-amber-50 text-amber-800 border border-amber-200 dark:bg-amber-950/50 dark:text-amber-300 dark:border-amber-900 hover:bg-amber-100"
                          >
                            <Check className="w-3.5 h-3.5" />
                            Verify Link
                          </button>
                        ) : (
                          <span className="inline-flex items-center gap-1 text-xs text-emerald-600 dark:text-emerald-400">
                            <CheckCircle2 className="w-3.5 h-3.5" />
                            Linked
                          </span>
                        )}
                      </div>
                    </div>

                    <div className="grid grid-cols-2 sm:grid-cols-3 md:grid-cols-4 lg:grid-cols-5 gap-3">
                      {cl.members.map((m) => (
                        <div
                          key={m.page_id}
                          onClick={() => onOpenPage(m.document_id, m.page_number)}
                          className={`cursor-pointer rounded-lg border bg-zinc-50 dark:bg-zinc-950 overflow-hidden hover:border-zinc-400 transition-all ${
                            matchedSet.has(m.page_id)
                              ? 'border-emerald-500 ring-1 ring-emerald-500/30'
                              : 'border-zinc-200 dark:border-zinc-800'
                          }`}
                        >
                          <div className="h-32 flex items-center justify-center p-1.5 bg-zinc-100 dark:bg-zinc-950">
                            <img
                              src={m.thumbnail_url}
                              alt={`${m.original_filename} p${m.page_number}`}
                              loading="lazy"
                              className="max-h-full max-w-full object-contain rounded"
                            />
                          </div>
                          <div className="p-2 text-[11px] space-y-0.5">
                            <div className="font-medium text-zinc-800 dark:text-zinc-200 truncate">
                              {formatDocType(m.doc_type)}
                            </div>
                            <div className="text-zinc-500 truncate">
                              p.{m.page_number} · {m.original_filename}
                            </div>
                            {m.sequence_code && (
                              <div className="text-[10px] font-mono text-zinc-400 truncate">
                                {m.sequence_code}
                              </div>
                            )}
                          </div>
                        </div>
                      ))}
                    </div>
                  </div>
                );
              })}
            </div>
          )
        ) : data.doc_type_groups.length === 0 ? (
          <div className="p-10 rounded-xl border border-dashed border-zinc-300 dark:border-zinc-800 text-center space-y-2 text-xs text-zinc-500">
            <FolderTree className="w-8 h-8 text-zinc-400 mx-auto" />
            <div className="text-sm font-medium text-zinc-700 dark:text-zinc-300">
              {searchQuery
                ? `No document-type clusters match "${searchQuery}"`
                : 'No categorized pages found'}
            </div>
          </div>
        ) : (
          <div className="space-y-5">
            {data.doc_type_groups.map((grp) => {
              const isFocused = highlightedDocType === grp.doc_type;
              return (
                <div
                  key={grp.doc_type}
                  ref={(el) => {
                    typeRefs.current[grp.doc_type] = el;
                  }}
                  className={`p-4 rounded-xl border bg-white dark:bg-zinc-900 space-y-3 transition-all ${
                    isFocused
                      ? 'border-blue-500 ring-2 ring-blue-500/20 dark:border-blue-400'
                      : 'border-zinc-200 dark:border-zinc-800'
                  }`}
                >
                  <div className="flex items-center justify-between">
                    <h3 className="text-sm font-semibold text-zinc-900 dark:text-zinc-100 flex items-center gap-2">
                      <Layers className="w-4 h-4 text-zinc-400" />
                      {formatDocType(grp.doc_type)}
                    </h3>
                    <div className="flex items-center gap-3">
                      <span className="text-xs text-zinc-500">{grp.count} pages</span>
                      <a
                        href={api.getClustersDownloadUrl(project.id, { mode: 'types', docType: grp.doc_type })}
                        download
                        className="inline-flex items-center gap-1 px-2.5 py-1 rounded-lg text-xs font-medium border border-zinc-200 dark:border-zinc-800 hover:bg-zinc-50 dark:hover:bg-zinc-800"
                      >
                        <Download className="w-3 h-3" />
                        Download ZIP
                      </a>
                    </div>
                  </div>
                  <div className="grid grid-cols-2 sm:grid-cols-3 md:grid-cols-5 lg:grid-cols-6 gap-3">
                    {grp.pages.map((p) => (
                      <div
                        key={p.page_id}
                        onClick={() => onOpenPage(p.document_id, p.page_number)}
                        className="cursor-pointer rounded-lg border border-zinc-200 dark:border-zinc-800 bg-zinc-50 dark:bg-zinc-950 overflow-hidden hover:border-zinc-400 transition-all"
                      >
                        <div className="h-28 flex items-center justify-center p-1 bg-zinc-100 dark:bg-zinc-950">
                          <img
                            src={p.thumbnail_url}
                            alt={`${p.original_filename} p${p.page_number}`}
                            loading="lazy"
                            className="max-h-full max-w-full object-contain rounded"
                          />
                        </div>
                        <div className="p-1.5 text-[11px] truncate text-zinc-600 dark:text-zinc-400">
                          p.{p.page_number} · {p.original_filename}
                        </div>
                      </div>
                    ))}
                  </div>
                </div>
              );
            })}
          </div>
        )}
      </div>
    </div>
  );
};
