import React from 'react';
import {
  AlertCircle,
  Clock,
  FileText,
  FolderKanban,
  Layers,
  Plus,
  Search,
} from 'lucide-react';
import type { DashboardData } from '../types';

interface DashboardViewProps {
  data: DashboardData | null;
  onCreateProject: () => void;
  onOpenProject: (projectId: string) => void;
  onOpenSearch: () => void;
  onOpenDocument: (documentId: string) => void;
}

export const DashboardView: React.FC<DashboardViewProps> = ({
  data,
  onCreateProject,
  onOpenProject,
  onOpenSearch,
  onOpenDocument,
}) => {
  if (!data) {
    return (
      <div className="p-8 text-sm text-zinc-500">Loading dashboard...</div>
    );
  }

  const metrics = [
    { label: 'Total Projects', value: data.total_projects, icon: FolderKanban },
    { label: 'Total Documents', value: data.total_documents, icon: FileText },
    {
      label: 'Indexed Pages',
      value: `${data.indexed_pages} / ${data.total_pages}`,
      icon: Layers,
    },
    {
      label: 'Processing Queue',
      value: data.queued_jobs + data.processing_jobs,
      icon: Clock,
    },
    {
      label: 'Failed Documents',
      value: data.failed_documents,
      icon: AlertCircle,
      alert: data.failed_documents > 0,
    },
  ];

  return (
    <div className="flex-1 overflow-y-auto px-6 py-6">
      <div className="max-w-6xl mx-auto space-y-8">
        {/* Header */}
        <div className="flex flex-wrap items-center justify-between gap-4">
          <div>
            <h1 className="text-xl font-semibold tracking-tight text-zinc-900 dark:text-zinc-100">
              Overview
            </h1>
            <p className="text-sm text-zinc-500 dark:text-zinc-400">
              Local workspace summary across all document projects and batches.
            </p>
          </div>
          <div className="flex items-center gap-2.5">
            <button
              onClick={onOpenSearch}
              className="inline-flex items-center gap-2 px-3.5 py-2 rounded-lg text-sm font-medium border border-zinc-200 dark:border-zinc-800 bg-white dark:bg-zinc-900 hover:bg-zinc-50 dark:hover:bg-zinc-800"
            >
              <Search className="w-4 h-4" />
              Search Documents
            </button>
            <button
              onClick={onCreateProject}
              className="inline-flex items-center gap-2 px-3.5 py-2 rounded-lg text-sm font-medium bg-zinc-900 text-white hover:bg-zinc-800 dark:bg-zinc-100 dark:text-zinc-900 dark:hover:bg-zinc-200"
            >
              <Plus className="w-4 h-4" />
              New Project
            </button>
          </div>
        </div>

        {/* Summary Metrics */}
        <div className="grid grid-cols-2 sm:grid-cols-3 lg:grid-cols-5 gap-3.5">
          {metrics.map((m) => {
            const Icon = m.icon;
            return (
              <div
                key={m.label}
                className="p-4 rounded-xl border border-zinc-200 dark:border-zinc-800 bg-white dark:bg-zinc-900"
              >
                <div className="flex items-center justify-between text-zinc-500 dark:text-zinc-400">
                  <span className="text-xs font-medium">{m.label}</span>
                  <Icon
                    className={`w-4 h-4 ${
                      m.alert ? 'text-red-500' : 'text-zinc-400 dark:text-zinc-500'
                    }`}
                  />
                </div>
                <div
                  className={`mt-2 text-2xl font-semibold tabular-nums ${
                    m.alert
                      ? 'text-red-600 dark:text-red-400'
                      : 'text-zinc-900 dark:text-zinc-100'
                  }`}
                >
                  {m.value}
                </div>
              </div>
            );
          })}
        </div>

        {/* Projects Grid */}
        <div>
          <div className="flex items-center justify-between mb-3">
            <h2 className="text-sm font-semibold text-zinc-900 dark:text-zinc-100">
              Projects
            </h2>
          </div>
          {data.projects.length === 0 ? (
            <div className="p-10 rounded-xl border border-dashed border-zinc-300 dark:border-zinc-800 text-center">
              <p className="text-sm font-medium text-zinc-700 dark:text-zinc-300">
                Create your first project to organize records
              </p>
              <p className="text-xs text-zinc-500 mt-1">
                For example: &ldquo;Student Records 2026&rdquo; or &ldquo;Admission Documents&rdquo;.
              </p>
              <button
                onClick={onCreateProject}
                className="mt-4 inline-flex items-center gap-1.5 px-3.5 py-2 rounded-lg text-xs font-medium bg-zinc-900 text-white dark:bg-zinc-100 dark:text-zinc-900"
              >
                <Plus className="w-3.5 h-3.5" />
                Create Project
              </button>
            </div>
          ) : (
            <div className="grid grid-cols-1 md:grid-cols-2 lg:grid-cols-3 gap-4">
              {data.projects.map((p) => (
                <button
                  key={p.id}
                  onClick={() => onOpenProject(p.id)}
                  className="text-left p-4 rounded-xl border border-zinc-200 dark:border-zinc-800 bg-white dark:bg-zinc-900 hover:border-zinc-400 dark:hover:border-zinc-600 transition-all group"
                >
                  <div className="flex items-start justify-between gap-2">
                    <div className="font-semibold text-sm text-zinc-900 dark:text-zinc-100 group-hover:underline">
                      {p.name}
                    </div>
                    <FolderKanban className="w-4 h-4 text-zinc-400 shrink-0" />
                  </div>
                  {p.description && (
                    <p className="text-xs text-zinc-500 mt-1 line-clamp-1">{p.description}</p>
                  )}
                  <div className="mt-4 pt-3 border-t border-zinc-100 dark:border-zinc-800 flex items-center justify-between text-xs text-zinc-500 dark:text-zinc-400">
                    <span>
                      {p.batch_count} {p.batch_count === 1 ? 'batch' : 'batches'} ·{' '}
                      {p.document_count} docs · {p.page_count} pages
                    </span>
                    <span className="text-[11px] text-zinc-400">
                      {new Date(p.updated_at).toLocaleDateString()}
                    </span>
                  </div>
                </button>
              ))}
            </div>
          )}
        </div>

        {/* Recently Added Documents */}
        <div>
          <h2 className="text-sm font-semibold text-zinc-900 dark:text-zinc-100 mb-3">
            Recently Added Documents
          </h2>
          {data.recent_documents.length === 0 ? (
            <p className="text-xs text-zinc-500">No documents imported yet.</p>
          ) : (
            <div className="rounded-xl border border-zinc-200 dark:border-zinc-800 bg-white dark:bg-zinc-900 divide-y divide-zinc-100 dark:divide-zinc-800">
              {data.recent_documents.map((doc) => (
                <button
                  key={doc.id}
                  onClick={() => onOpenDocument(doc.id)}
                  className="w-full px-4 py-3 flex items-center justify-between gap-4 hover:bg-zinc-50 dark:hover:bg-zinc-800/40 text-left transition-colors"
                >
                  <div className="flex items-center gap-3 min-w-0">
                    <FileText className="w-4 h-4 text-zinc-400 shrink-0" />
                    <div className="min-w-0">
                      <div className="text-sm font-medium text-zinc-900 dark:text-zinc-100 truncate">
                        {doc.original_filename}
                      </div>
                      <div className="text-xs text-zinc-500 truncate">
                        {doc.project_name} · {doc.batch_name} · {doc.page_count || 0} pages
                      </div>
                    </div>
                  </div>
                  <div className="flex items-center gap-3 shrink-0">
                    <span
                      className={`text-[11px] font-medium px-2 py-0.5 rounded-full ${
                        doc.status === 'COMPLETED'
                          ? 'bg-emerald-50 text-emerald-700 dark:bg-emerald-950/60 dark:text-emerald-300'
                          : doc.status === 'FAILED'
                          ? 'bg-red-50 text-red-700 dark:bg-red-950/60 dark:text-red-300'
                          : 'bg-blue-50 text-blue-700 dark:bg-blue-950/60 dark:text-blue-300'
                      }`}
                    >
                      {doc.status}
                    </span>
                    <span className="text-xs text-zinc-400 hidden sm:inline">
                      {new Date(doc.imported_at).toLocaleDateString()}
                    </span>
                  </div>
                </button>
              ))}
            </div>
          )}
        </div>
      </div>
    </div>
  );
};
