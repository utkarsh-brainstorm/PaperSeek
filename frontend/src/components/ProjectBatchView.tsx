import React, { useRef, useState } from 'react';
import {
  AlertTriangle,
  ArrowLeft,
  Download,
  Edit2,
  FileText,
  FolderOpen,
  Layers,
  Link2,
  ListOrdered,
  Loader2,
  Plus,
  RefreshCw,
  Search,
  Trash2,
  Upload,
} from 'lucide-react';
import { api } from '../services/api';
import type { Batch, DocumentItem, ImportResponse, Project } from '../types';

interface ProjectBatchViewProps {
  mode: 'project' | 'batch';
  project: Project;
  batches: Batch[];
  selectedBatch: Batch | null;
  documents: DocumentItem[];
  onBackToDashboard: () => void;
  onSelectBatch: (batchId: string) => void;
  onBackToProject: () => void;
  onOpenClusters: (projectId: string) => void;
  onSearchScope: (projectId: string, batchId?: string | null) => void;
  onOpenDocument: (documentId: string) => void;
  onRefresh: () => void;
  onProjectDeleted: () => void;
  onBatchDeleted: () => void;
}

export const ProjectBatchView: React.FC<ProjectBatchViewProps> = ({
  mode,
  project,
  batches,
  selectedBatch,
  documents,
  onBackToDashboard,
  onSelectBatch,
  onBackToProject,
  onOpenClusters,
  onSearchScope,
  onOpenDocument,
  onRefresh,
  onProjectDeleted,
  onBatchDeleted,
}) => {
  const fileInputRef = useRef<HTMLInputElement | null>(null);
  const [importing, setImporting] = useState(false);
  const [importResult, setImportResult] = useState<ImportResponse | null>(null);
  const [dragOver, setDragOver] = useState(false);

  const [creatingBatch, setCreatingBatch] = useState(false);
  const [newBatchName, setNewBatchName] = useState('');
  const [editingTitle, setEditingTitle] = useState(false);
  const [titleDraft, setTitleDraft] = useState('');
  const [confirmDelete, setConfirmDelete] = useState(false);
  const [resequencing, setResequencing] = useState(false);

  const [statusFilter, setStatusFilter] = useState('all');

  const handleResequence = async () => {
    setResequencing(true);
    try {
      await api.resequenceProject(project.id);
      onRefresh();
    } catch (err: any) {
      alert(err?.message || 'Resequencing failed');
    } finally {
      setResequencing(false);
    }
  };

  const handleCreateBatch = async (e: React.FormEvent) => {
    e.preventDefault();
    if (!newBatchName.trim()) return;
    await api.createBatch(project.id, newBatchName.trim());
    setNewBatchName('');
    setCreatingBatch(false);
    onRefresh();
  };

  const handleSaveRename = async () => {
    if (!titleDraft.trim()) return;
    if (mode === 'project') {
      await api.updateProject(project.id, { name: titleDraft.trim() });
    } else if (selectedBatch) {
      await api.updateBatch(selectedBatch.id, { name: titleDraft.trim() });
    }
    setEditingTitle(false);
    onRefresh();
  };

  const handleDeleteCurrent = async () => {
    if (mode === 'project') {
      await api.deleteProject(project.id);
      setConfirmDelete(false);
      onProjectDeleted();
    } else if (selectedBatch) {
      await api.deleteBatch(selectedBatch.id);
      setConfirmDelete(false);
      onBatchDeleted();
    }
  };

  const handleFilesSelected = async (files: FileList | File[]) => {
    if (!selectedBatch || files.length === 0) return;
    setImporting(true);
    setImportResult(null);
    try {
      const res = await api.importFiles(selectedBatch.id, files);
      setImportResult(res);
      onRefresh();
    } catch (err: any) {
      alert(err?.message || 'Import failed');
    } finally {
      setImporting(false);
    }
  };

  const handlePickNative = async (folder: boolean) => {
    if (!selectedBatch) return;
    const bridge = window.pywebview?.api;
    if (!bridge) return;
    const paths = folder
      ? await bridge.pick_folder?.()
      : await bridge.pick_files?.();
    if (!paths || paths.length === 0) return;
    setImporting(true);
    setImportResult(null);
    try {
      const res = await api.importPaths(selectedBatch.id, paths);
      setImportResult(res);
      onRefresh();
    } catch (err: any) {
      alert(err?.message || 'Import failed');
    } finally {
      setImporting(false);
    }
  };

  const hasNativeBridge = Boolean(window.pywebview?.api?.pick_files);

  if (mode === 'project') {
    return (
      <div className="flex-1 overflow-y-auto px-6 py-6">
        <div className="max-w-5xl mx-auto space-y-6">
          {/* Header */}
          <div className="flex flex-wrap items-start justify-between gap-4">
            <div className="space-y-1">
              <button
                onClick={onBackToDashboard}
                className="inline-flex items-center gap-1 text-xs text-zinc-500 hover:text-zinc-900 dark:hover:text-zinc-100"
              >
                <ArrowLeft className="w-3.5 h-3.5" />
                Dashboard
              </button>
              {editingTitle ? (
                <div className="flex items-center gap-2">
                  <input
                    value={titleDraft}
                    onChange={(e) => setTitleDraft(e.target.value)}
                    onKeyDown={(e) => e.key === 'Enter' && handleSaveRename()}
                    autoFocus
                    className="px-2.5 py-1 rounded-md border border-zinc-300 dark:border-zinc-700 bg-white dark:bg-zinc-900 text-lg font-semibold"
                  />
                  <button
                    onClick={handleSaveRename}
                    className="px-2.5 py-1 rounded-md text-xs bg-zinc-900 text-white dark:bg-zinc-100 dark:text-zinc-900"
                  >
                    Save
                  </button>
                  <button
                    onClick={() => setEditingTitle(false)}
                    className="px-2 py-1 text-xs text-zinc-500"
                  >
                    Cancel
                  </button>
                </div>
              ) : (
                <div className="flex items-center gap-2">
                  <h1 className="text-xl font-semibold tracking-tight text-zinc-900 dark:text-zinc-100">
                    {project.name}
                  </h1>
                  <button
                    onClick={() => {
                      setTitleDraft(project.name);
                      setEditingTitle(true);
                    }}
                    className="p-1 rounded text-zinc-400 hover:text-zinc-700 dark:hover:text-zinc-200"
                    title="Rename project"
                  >
                    <Edit2 className="w-3.5 h-3.5" />
                  </button>
                </div>
              )}
              <p className="text-xs text-zinc-500">
                {project.batch_count} batches · {project.document_count} documents ·{' '}
                {project.page_count} pages
              </p>
            </div>

            <div className="flex items-center gap-2">
              <button
                onClick={handleResequence}
                disabled={resequencing}
                title="Rebuild project sequence numbers chronologically by capture/modified date"
                className="inline-flex items-center gap-1.5 px-3 py-1.5 rounded-lg text-xs font-medium border border-zinc-200 dark:border-zinc-800 bg-white dark:bg-zinc-900 hover:bg-zinc-50 dark:hover:bg-zinc-800"
              >
                {resequencing ? (
                  <Loader2 className="w-3.5 h-3.5 animate-spin" />
                ) : (
                  <ListOrdered className="w-3.5 h-3.5" />
                )}
                Resequence
              </button>
              <button
                onClick={() => onOpenClusters(project.id)}
                className="inline-flex items-center gap-1.5 px-3 py-1.5 rounded-lg text-xs font-medium border border-zinc-200 dark:border-zinc-800 bg-white dark:bg-zinc-900 hover:bg-zinc-50 dark:hover:bg-zinc-800"
              >
                <Link2 className="w-3.5 h-3.5" />
                Clusters &amp; Links
              </button>
              <button
                onClick={() => onSearchScope(project.id, null)}
                className="inline-flex items-center gap-1.5 px-3 py-1.5 rounded-lg text-xs font-medium border border-zinc-200 dark:border-zinc-800 bg-white dark:bg-zinc-900 hover:bg-zinc-50 dark:hover:bg-zinc-800"
              >
                <Search className="w-3.5 h-3.5" />
                Search Project
              </button>
              <button
                onClick={() => setCreatingBatch(true)}
                className="inline-flex items-center gap-1.5 px-3 py-1.5 rounded-lg text-xs font-medium bg-zinc-900 text-white dark:bg-zinc-100 dark:text-zinc-900"
              >
                <Plus className="w-3.5 h-3.5" />
                New Batch
              </button>
              {!confirmDelete ? (
                <button
                  onClick={() => setConfirmDelete(true)}
                  className="p-1.5 rounded-lg border border-zinc-200 dark:border-zinc-800 text-red-600 hover:bg-red-50 dark:hover:bg-red-950/40"
                  title="Delete project"
                >
                  <Trash2 className="w-4 h-4" />
                </button>
              ) : (
                <div className="flex items-center gap-1.5 bg-red-50 dark:bg-red-950/50 border border-red-200 dark:border-red-900 px-2.5 py-1 rounded-lg">
                  <span className="text-xs text-red-700 dark:text-red-300">Delete project?</span>
                  <button
                    onClick={handleDeleteCurrent}
                    className="text-xs font-semibold px-2 py-0.5 rounded bg-red-600 text-white"
                  >
                    Confirm
                  </button>
                  <button
                    onClick={() => setConfirmDelete(false)}
                    className="text-xs text-zinc-500"
                  >
                    Cancel
                  </button>
                </div>
              )}
            </div>
          </div>

          {creatingBatch && (
            <form
              onSubmit={handleCreateBatch}
              className="p-4 rounded-xl border border-zinc-200 dark:border-zinc-800 bg-white dark:bg-zinc-900 flex items-center gap-3"
            >
              <input
                type="text"
                value={newBatchName}
                onChange={(e) => setNewBatchName(e.target.value)}
                placeholder="Batch name (e.g. Admission_Forms_Batch_01)"
                autoFocus
                className="flex-1 px-3 py-1.5 rounded-lg border border-zinc-300 dark:border-zinc-700 bg-zinc-50 dark:bg-zinc-950 text-sm"
              />
              <button
                type="submit"
                className="px-3.5 py-1.5 rounded-lg text-xs font-medium bg-zinc-900 text-white dark:bg-zinc-100 dark:text-zinc-900"
              >
                Create Batch
              </button>
              <button
                type="button"
                onClick={() => setCreatingBatch(false)}
                className="px-3 py-1.5 text-xs text-zinc-500"
              >
                Cancel
              </button>
            </form>
          )}

          {/* Batches Grid */}
          {batches.length === 0 ? (
            <div className="p-12 rounded-xl border border-dashed border-zinc-300 dark:border-zinc-800 text-center">
              <Layers className="w-8 h-8 text-zinc-400 mx-auto mb-2" />
              <p className="text-sm font-medium text-zinc-700 dark:text-zinc-300">
                No batches in this project yet
              </p>
              <p className="text-xs text-zinc-500 mt-1">
                Create a batch to import scanned PDFs and images.
              </p>
              <button
                onClick={() => setCreatingBatch(true)}
                className="mt-4 inline-flex items-center gap-1.5 px-3.5 py-2 rounded-lg text-xs font-medium bg-zinc-900 text-white dark:bg-zinc-100 dark:text-zinc-900"
              >
                <Plus className="w-3.5 h-3.5" />
                Create First Batch
              </button>
            </div>
          ) : (
            <div className="grid grid-cols-1 md:grid-cols-2 gap-4">
              {batches.map((b) => {
                const pending = b.queued_count + b.processing_count;
                return (
                  <button
                    key={b.id}
                    onClick={() => onSelectBatch(b.id)}
                    className="text-left p-4 rounded-xl border border-zinc-200 dark:border-zinc-800 bg-white dark:bg-zinc-900 hover:border-zinc-400 dark:hover:border-zinc-600 transition-all"
                  >
                    <div className="flex items-start justify-between">
                      <div className="font-semibold text-sm text-zinc-900 dark:text-zinc-100">
                        {b.name}
                      </div>
                      <Layers className="w-4 h-4 text-zinc-400" />
                    </div>
                    <div className="mt-3 grid grid-cols-3 gap-2 text-xs">
                      <div className="p-2 rounded-lg bg-zinc-50 dark:bg-zinc-950">
                        <div className="text-zinc-400 text-[10px]">Documents</div>
                        <div className="font-semibold text-zinc-900 dark:text-zinc-100">
                          {b.document_count}
                        </div>
                      </div>
                      <div className="p-2 rounded-lg bg-zinc-50 dark:bg-zinc-950">
                        <div className="text-zinc-400 text-[10px]">Indexed Pages</div>
                        <div className="font-semibold text-zinc-900 dark:text-zinc-100">
                          {b.indexed_pages} / {b.page_count}
                        </div>
                      </div>
                      <div className="p-2 rounded-lg bg-zinc-50 dark:bg-zinc-950">
                        <div className="text-zinc-400 text-[10px]">Status</div>
                        <div className="font-semibold text-zinc-900 dark:text-zinc-100">
                          {pending > 0
                            ? `${pending} active`
                            : b.failed_count > 0
                            ? `${b.failed_count} failed`
                            : 'Ready'}
                        </div>
                      </div>
                    </div>
                    <div className="mt-3 text-[11px] text-zinc-400">
                      Updated {new Date(b.updated_at).toLocaleString()}
                    </div>
                  </button>
                );
              })}
            </div>
          )}
        </div>
      </div>
    );
  }

  // Batch Detail View
  if (!selectedBatch) return null;

  const filteredDocs = documents.filter((d) => {
    if (statusFilter === 'all') return true;
    if (statusFilter === 'needs_review') return d.needs_review;
    return d.status === statusFilter;
  });

  return (
    <div className="flex-1 overflow-y-auto px-6 py-6">
      <div className="max-w-6xl mx-auto space-y-6">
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
            {editingTitle ? (
              <div className="flex items-center gap-2">
                <input
                  value={titleDraft}
                  onChange={(e) => setTitleDraft(e.target.value)}
                  onKeyDown={(e) => e.key === 'Enter' && handleSaveRename()}
                  autoFocus
                  className="px-2.5 py-1 rounded-md border border-zinc-300 dark:border-zinc-700 bg-white dark:bg-zinc-900 text-lg font-semibold"
                />
                <button
                  onClick={handleSaveRename}
                  className="px-2.5 py-1 rounded-md text-xs bg-zinc-900 text-white dark:bg-zinc-100 dark:text-zinc-900"
                >
                  Save
                </button>
                <button
                  onClick={() => setEditingTitle(false)}
                  className="px-2 py-1 text-xs text-zinc-500"
                >
                  Cancel
                </button>
              </div>
            ) : (
              <div className="flex items-center gap-2">
                <h1 className="text-xl font-semibold tracking-tight text-zinc-900 dark:text-zinc-100">
                  {selectedBatch.name}
                </h1>
                <button
                  onClick={() => {
                    setTitleDraft(selectedBatch.name);
                    setEditingTitle(true);
                  }}
                  className="p-1 rounded text-zinc-400 hover:text-zinc-700 dark:hover:text-zinc-200"
                >
                  <Edit2 className="w-3.5 h-3.5" />
                </button>
              </div>
            )}
            <p className="text-xs text-zinc-500">
              {selectedBatch.document_count} documents · {selectedBatch.indexed_pages} /{' '}
              {selectedBatch.page_count} indexed pages · {selectedBatch.failed_count} failed
            </p>
          </div>

          <div className="flex flex-wrap items-center gap-2">
            <a
              href={api.getBatchImagesDownloadUrl(selectedBatch.id)}
              download
              className="inline-flex items-center gap-1.5 px-3 py-1.5 rounded-lg text-xs font-medium border border-zinc-200 dark:border-zinc-800 bg-white dark:bg-zinc-900 hover:bg-zinc-50 dark:hover:bg-zinc-800"
            >
              <Download className="w-3.5 h-3.5" />
              Download Images (ZIP)
            </a>
            <button
              onClick={() => onSearchScope(project.id, selectedBatch.id)}
              className="inline-flex items-center gap-1.5 px-3 py-1.5 rounded-lg text-xs font-medium border border-zinc-200 dark:border-zinc-800 bg-white dark:bg-zinc-900 hover:bg-zinc-50 dark:hover:bg-zinc-800"
            >
              <Search className="w-3.5 h-3.5" />
              Search Batch
            </button>
            {hasNativeBridge && (
              <button
                onClick={() => handlePickNative(true)}
                disabled={importing}
                className="inline-flex items-center gap-1.5 px-3 py-1.5 rounded-lg text-xs font-medium border border-zinc-200 dark:border-zinc-800 bg-white dark:bg-zinc-900 hover:bg-zinc-50 dark:hover:bg-zinc-800"
              >
                <FolderOpen className="w-3.5 h-3.5" />
                Import Folder
              </button>
            )}
            <button
              onClick={() =>
                hasNativeBridge ? handlePickNative(false) : fileInputRef.current?.click()
              }
              disabled={importing}
              className="inline-flex items-center gap-1.5 px-3.5 py-1.5 rounded-lg text-xs font-medium bg-zinc-900 text-white dark:bg-zinc-100 dark:text-zinc-900"
            >
              {importing ? (
                <Loader2 className="w-3.5 h-3.5 animate-spin" />
              ) : (
                <Upload className="w-3.5 h-3.5" />
              )}
              Add Documents (Ctrl+O)
            </button>
            {!confirmDelete ? (
              <button
                onClick={() => setConfirmDelete(true)}
                className="p-1.5 rounded-lg border border-zinc-200 dark:border-zinc-800 text-red-600 hover:bg-red-50 dark:hover:bg-red-950/40"
                title="Delete batch"
              >
                <Trash2 className="w-4 h-4" />
              </button>
            ) : (
              <div className="flex items-center gap-1.5 bg-red-50 dark:bg-red-950/50 border border-red-200 dark:border-red-900 px-2.5 py-1 rounded-lg">
                <span className="text-xs text-red-700 dark:text-red-300">Delete batch?</span>
                <button
                  onClick={handleDeleteCurrent}
                  className="text-xs font-semibold px-2 py-0.5 rounded bg-red-600 text-white"
                >
                  Confirm
                </button>
                <button
                  onClick={() => setConfirmDelete(false)}
                  className="text-xs text-zinc-500"
                >
                  Cancel
                </button>
              </div>
            )}
          </div>
        </div>

        <input
          ref={fileInputRef}
          type="file"
          multiple
          accept=".pdf,.png,.jpg,.jpeg,.tiff,.tif,.webp,.zip"
          className="hidden"
          onChange={(e) => {
            if (e.target.files) handleFilesSelected(e.target.files);
            e.target.value = '';
          }}
        />

        {/* Drag & Drop Incremental Import Zone */}
        <div
          onDragOver={(e) => {
            e.preventDefault();
            setDragOver(true);
          }}
          onDragLeave={() => setDragOver(false)}
          onDrop={(e) => {
            e.preventDefault();
            setDragOver(false);
            if (e.dataTransfer.files?.length) {
              handleFilesSelected(e.dataTransfer.files);
            }
          }}
          onClick={() => fileInputRef.current?.click()}
          className={`cursor-pointer rounded-xl border-2 border-dashed p-5 text-center transition-colors ${
            dragOver
              ? 'border-zinc-900 bg-zinc-100 dark:border-zinc-200 dark:bg-zinc-900'
              : 'border-zinc-200 dark:border-zinc-800 bg-white/60 dark:bg-zinc-900/40 hover:border-zinc-300 dark:hover:border-zinc-700'
          }`}
        >
          <p className="text-xs font-medium text-zinc-700 dark:text-zinc-300">
            Drop PDFs or scanned images here, or click to add files incrementally
          </p>
          <p className="text-[11px] text-zinc-400 mt-0.5">
            Supports PDF, PNG, JPG, TIFF, WEBP, and PaperSeek Capture (.zip) bundles. Existing
            documents remain untouched; duplicates are automatically skipped.
          </p>
        </div>

        {importResult && (
          <div className="px-4 py-3 rounded-xl border border-zinc-200 dark:border-zinc-800 bg-white dark:bg-zinc-900 text-xs flex items-center justify-between">
            <span>
              Import complete: <strong>{importResult.imported_count}</strong> queued ·{' '}
              <strong>{importResult.duplicate_count}</strong> duplicate(s) skipped ·{' '}
              <strong>{importResult.error_count}</strong> error(s)
            </span>
            <button onClick={() => setImportResult(null)} className="text-zinc-400 hover:text-zinc-700">
              Dismiss
            </button>
          </div>
        )}

        {/* Filter bar */}
        <div className="flex items-center justify-between">
          <div className="flex items-center gap-2 text-xs">
            <span className="text-zinc-500">Filter:</span>
            {['all', 'COMPLETED', 'QUEUED', 'PROCESSING', 'FAILED', 'needs_review'].map((st) => (
              <button
                key={st}
                onClick={() => setStatusFilter(st)}
                className={`px-2.5 py-1 rounded-md font-medium ${
                  statusFilter === st
                    ? 'bg-zinc-900 text-white dark:bg-zinc-100 dark:text-zinc-900'
                    : 'bg-zinc-100 text-zinc-600 dark:bg-zinc-900 dark:text-zinc-400 hover:bg-zinc-200/70'
                }`}
              >
                {st === 'all' ? 'All' : st.replace('_', ' ')}
              </button>
            ))}
          </div>
          <button
            onClick={onRefresh}
            className="inline-flex items-center gap-1 text-xs text-zinc-500 hover:text-zinc-900 dark:hover:text-zinc-100"
          >
            <RefreshCw className="w-3.5 h-3.5" />
            Refresh
          </button>
        </div>

        {/* Documents Grid / List */}
        {filteredDocs.length === 0 ? (
          <div className="p-10 rounded-xl border border-zinc-200 dark:border-zinc-800 bg-white dark:bg-zinc-900 text-center text-xs text-zinc-500">
            No documents match the current filter.
          </div>
        ) : (
          <div className="grid grid-cols-1 md:grid-cols-2 lg:grid-cols-3 gap-4">
            {filteredDocs.map((doc) => (
              <div
                key={doc.id}
                onClick={() => onOpenDocument(doc.id)}
                className="cursor-pointer rounded-xl border border-zinc-200 dark:border-zinc-800 bg-white dark:bg-zinc-900 hover:border-zinc-400 dark:hover:border-zinc-600 overflow-hidden flex flex-col transition-all"
              >
                <div className="h-44 bg-zinc-100 dark:bg-zinc-950 border-b border-zinc-200 dark:border-zinc-800 flex items-center justify-center p-2 relative">
                  {doc.first_thumbnail_url ? (
                    <img
                      src={doc.first_thumbnail_url}
                      alt={doc.original_filename}
                      loading="lazy"
                      className="max-h-full max-w-full object-contain rounded"
                    />
                  ) : (
                    <FileText className="w-8 h-8 text-zinc-300 dark:text-zinc-700" />
                  )}
                  <span
                    className={`absolute top-2 right-2 text-[10px] font-semibold px-2 py-0.5 rounded-full ${
                      doc.status === 'COMPLETED'
                        ? 'bg-emerald-100 text-emerald-800 dark:bg-emerald-950 dark:text-emerald-300'
                        : doc.status === 'FAILED'
                        ? 'bg-red-100 text-red-800 dark:bg-red-950 dark:text-red-300'
                        : 'bg-blue-100 text-blue-800 dark:bg-blue-950 dark:text-blue-300'
                    }`}
                  >
                    {doc.status}
                  </span>
                </div>
                <div className="p-3 space-y-1.5">
                  <div className="flex items-center justify-between gap-2">
                    <div className="text-sm font-medium text-zinc-900 dark:text-zinc-100 truncate">
                      {doc.original_filename}
                    </div>
                  </div>
                  {doc.sequence_code && (
                    <div className="text-[10px] font-mono px-1.5 py-0.5 rounded bg-zinc-100 dark:bg-zinc-800 text-zinc-700 dark:text-zinc-300 truncate">
                      {doc.sequence_code}
                    </div>
                  )}
                  <div className="flex items-center justify-between text-xs text-zinc-500">
                    <span>
                      {doc.page_count} {doc.page_count === 1 ? 'page' : 'pages'} ·{' '}
                      {doc.doc_type.replace(/_/g, ' ')}
                    </span>
                    {doc.needs_review && (
                      <span className="inline-flex items-center gap-0.5 text-amber-600 dark:text-amber-400 text-[11px]">
                        <AlertTriangle className="w-3 h-3" />
                        Review
                      </span>
                    )}
                  </div>
                  {doc.error_message && (
                    <div className="text-[11px] text-red-600 truncate">{doc.error_message}</div>
                  )}
                </div>
              </div>
            ))}
          </div>
        )}
      </div>
    </div>
  );
};
