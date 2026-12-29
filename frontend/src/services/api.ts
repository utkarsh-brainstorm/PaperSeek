import type {
  AppSettings,
  Batch,
  DashboardData,
  DataExtractPreset,
  DataExtractPreviewResponse,
  DbTableInfo,
  DbTableSchemaResponse,
  DocumentDetail,
  DocumentItem,
  ExperimentalMlInfo,
  ExperimentalRunResponse,
  HardwareProfile,
  ImportResponse,
  ModelsStatusResponse,
  ProcessingStatus,
  Project,
  ProjectClustersData,
  RecentBatch,
  SearchResponse,
  SnapshotImportResponse,
  SnapshotInspectResponse,
  SqlQueryResponse,
  StorageBreakdown,
  VisualFilterGroup,
} from '../types';

declare global {
  interface Window {
    pywebview?: {
      api?: {
        pick_files?: () => Promise<string[]>;
        pick_folder?: () => Promise<string[]>;
        pick_snapshot_zip?: () => Promise<string[]>;
        open_new_window?: (winId: string, title?: string, initialView?: string) => Promise<boolean>;
      };
    };
  }
}

async function req<T>(url: string, init?: RequestInit): Promise<T> {
  const res = await fetch(url, init);
  if (!res.ok) {
    let msg = `Request failed (${res.status})`;
    try {
      const body = await res.json();
      if (body?.detail) msg = String(body.detail);
    } catch {
      // ignore
    }
    throw new Error(msg);
  }
  return res.json() as Promise<T>;
}

export const api = {
  getDashboard: () => req<DashboardData>('/api/dashboard'),

  // Projects
  listProjects: () => req<Project[]>('/api/projects'),
  createProject: (name: string, description = '') =>
    req<Project>('/api/projects', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ name, description }),
    }),
  updateProject: (id: string, data: { name?: string; description?: string }) =>
    req<Project>(`/api/projects/${id}`, {
      method: 'PATCH',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify(data),
    }),
  deleteProject: (id: string) =>
    req<{ deleted: boolean }>(`/api/projects/${id}`, { method: 'DELETE' }),

  // Batches
  listRecentBatches: () => req<RecentBatch[]>('/api/batches/recent'),
  listBatches: (projectId: string) => req<Batch[]>(`/api/projects/${projectId}/batches`),
  getBatch: (batchId: string) => req<Batch>(`/api/batches/${batchId}`),
  createBatch: (projectId: string, name: string, description = '') =>
    req<Batch>(`/api/projects/${projectId}/batches`, {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ name, description }),
    }),
  updateBatch: (batchId: string, data: { name?: string; description?: string }) =>
    req<Batch>(`/api/batches/${batchId}`, {
      method: 'PATCH',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify(data),
    }),
  deleteBatch: (batchId: string) =>
    req<{ deleted: boolean }>(`/api/batches/${batchId}`, { method: 'DELETE' }),

  // Documents & Import
  listBatchDocuments: (batchId: string, status = 'all', docType = 'all') => {
    const params = new URLSearchParams();
    if (status && status !== 'all') params.set('status', status);
    if (docType && docType !== 'all') params.set('doc_type', docType);
    return req<DocumentItem[]>(`/api/batches/${batchId}/documents?${params.toString()}`);
  },
  importFiles: async (batchId: string, files: FileList | File[]): Promise<ImportResponse> => {
    const fd = new FormData();
    Array.from(files).forEach((f) => fd.append('files', f));
    return req<ImportResponse>(`/api/batches/${batchId}/import`, {
      method: 'POST',
      body: fd,
    });
  },
  importPaths: (batchId: string, paths: string[]) =>
    req<ImportResponse>(`/api/batches/${batchId}/import-paths`, {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ paths }),
    }),
  getDocumentDetail: (documentId: string) =>
    req<DocumentDetail>(`/api/documents/${documentId}`),
  deleteDocument: (documentId: string) =>
    req<{ deleted: boolean }>(`/api/documents/${documentId}`, { method: 'DELETE' }),
  reprocessDocument: (documentId: string) =>
    req<{ queued: boolean }>(`/api/documents/${documentId}/reprocess`, { method: 'POST' }),
  openOriginalDocument: (documentId: string) =>
    req<{ opened: boolean }>(`/api/documents/${documentId}/open`, { method: 'POST' }),
  correctPageOcr: (pageId: string, corrected_text: string) =>
    req<{ updated: boolean; effective_text: string }>(`/api/pages/${pageId}/ocr`, {
      method: 'PATCH',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ corrected_text }),
    }),

  // Search
  search: (params: {
    q: string;
    projectId?: string | null;
    batchId?: string | null;
    docType?: string | null;
    status?: string | null;
    limit?: number;
    offset?: number;
  }) => {
    const sp = new URLSearchParams();
    sp.set('q', params.q);
    if (params.projectId) sp.set('project_id', params.projectId);
    if (params.batchId) sp.set('batch_id', params.batchId);
    if (params.docType && params.docType !== 'all') sp.set('doc_type', params.docType);
    if (params.status && params.status !== 'all') sp.set('status', params.status);
    if (params.limit) sp.set('limit', String(params.limit));
    if (params.offset) sp.set('offset', String(params.offset));
    return req<SearchResponse>(`/api/search?${sp.toString()}`);
  },
  getSearchExportUrl: (params: {
    q: string;
    projectId?: string | null;
    batchId?: string | null;
    docType?: string | null;
  }) => {
    const sp = new URLSearchParams();
    sp.set('q', params.q);
    if (params.projectId) sp.set('project_id', params.projectId);
    if (params.batchId) sp.set('batch_id', params.batchId);
    if (params.docType && params.docType !== 'all') sp.set('doc_type', params.docType);
    return `/api/search/export?${sp.toString()}`;
  },

  // Processing queue
  getProcessingStatus: () => req<ProcessingStatus>('/api/processing/status'),
  pauseProcessing: () => req<{ paused: boolean }>('/api/processing/pause', { method: 'POST' }),
  resumeProcessing: () => req<{ paused: boolean }>('/api/processing/resume', { method: 'POST' }),
  retryFailedJobs: (batchId?: string) =>
    req<{ retried: number }>(
      `/api/processing/retry-failed${batchId ? `?batch_id=${encodeURIComponent(batchId)}` : ''}`,
      { method: 'POST' }
    ),
  cancelJob: (jobId: string) =>
    req<{ cancelled: boolean }>(`/api/processing/jobs/${jobId}/cancel`, { method: 'POST' }),

  // Settings, Hardware, Clustering & Backup
  getHardware: () => req<HardwareProfile>('/api/hardware'),
  getProjectClusters: (projectId: string, q?: string) => {
    const qs = q && q.trim() ? `?q=${encodeURIComponent(q.trim())}` : '';
    return req<ProjectClustersData>(`/api/projects/${projectId}/clusters${qs}`);
  },
  rebuildProjectClusters: (projectId: string) =>
    req<ProjectClustersData>(`/api/projects/${projectId}/clusters/rebuild`, {
      method: 'POST',
    }),
  verifyCluster: (clusterId: string, verified = true) =>
    req<{ updated: boolean }>(`/api/projects/clusters/${clusterId}/verify?verified=${verified}`, {
      method: 'PATCH',
    }),
  getSettings: () => req<AppSettings>('/api/settings'),
  updateSettings: (payload: Partial<AppSettings>) =>
    req<AppSettings>('/api/settings', {
      method: 'PATCH',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify(payload),
    }),
  createBackup: () =>
    req<{ created: boolean; filename: string; path: string; size_bytes: number; download_url: string }>(
      '/api/backup',
      { method: 'POST' }
    ),

  // Sequences, Downloads & GPU Memory
  resequenceProject: (projectId: string) =>
    req<{ resequenced: boolean; updated_documents: number; updated_pages: number; max_sequence: number }>(
      `/api/projects/${projectId}/resequence`,
      { method: 'POST' }
    ),
  releaseGpu: () =>
    req<{ released: boolean; gpu_loaded: boolean }>('/api/processing/release-gpu', { method: 'POST' }),
  getPageDownloadUrl: (pageId: string) => `/api/pages/${pageId}/download`,
  getDocumentImagesDownloadUrl: (documentId: string) => `/api/documents/${documentId}/download-images`,
  getBatchImagesDownloadUrl: (batchId: string) => `/api/batches/${batchId}/download-images`,
  getClustersDownloadUrl: (
    projectId: string,
    opts?: { mode?: 'students' | 'types' | 'all'; clusterId?: string; docType?: string }
  ) => {
    const sp = new URLSearchParams();
    if (opts?.mode) sp.set('mode', opts.mode);
    if (opts?.clusterId) sp.set('cluster_id', opts.clusterId);
    if (opts?.docType) sp.set('doc_type', opts.docType);
    const qs = sp.toString();
    return `/api/projects/${projectId}/clusters/download${qs ? `?${qs}` : ''}`;
  },

  // Portable App Snapshot (Mirror / Merge)
  exportSnapshot: () =>
    req<{
      created: boolean;
      filename: string;
      path: string;
      size_bytes: number;
      counts: Record<string, number>;
      download_url: string;
    }>('/api/snapshot/export', { method: 'POST' }),
  inspectSnapshot: async (file: File): Promise<SnapshotInspectResponse> => {
    const fd = new FormData();
    fd.append('file', file);
    return req<SnapshotInspectResponse>('/api/snapshot/inspect', { method: 'POST', body: fd });
  },
  inspectSnapshotPath: (path: string) =>
    req<SnapshotInspectResponse>('/api/snapshot/inspect-path', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ path }),
    }),
  importSnapshot: async (file: File, mode: 'mirror' | 'merge'): Promise<SnapshotImportResponse> => {
    const fd = new FormData();
    fd.append('mode', mode);
    fd.append('file', file);
    return req<SnapshotImportResponse>('/api/snapshot/import', { method: 'POST', body: fd });
  },
  importSnapshotPath: (path: string, mode: 'mirror' | 'merge') =>
    req<SnapshotImportResponse>('/api/snapshot/import-path', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ path, mode }),
    }),

  // Storage & On-Demand Models
  getStorageBreakdown: () => req<StorageBreakdown>('/api/storage'),
  emptyStorageTrash: () =>
    req<{ emptied: boolean; freed_bytes: number }>('/api/storage/empty-trash', { method: 'POST' }),
  getModelsStatus: () => req<ModelsStatusResponse>('/api/models/status'),
  setupModels: (language_pack: string, hardware_mode: string) =>
    req<ModelsStatusResponse['setup_state']>('/api/models/setup', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ language_pack, hardware_mode }),
    }),
  deleteModel: (modelId: string) =>
    req<{ deleted: boolean }>(`/api/models/${encodeURIComponent(modelId)}`, { method: 'DELETE' }),

  // Advanced Mode & Experimental ML
  listDbTables: () =>
    req<{ db_path: string; tables: DbTableInfo[]; disclaimer: string }>('/api/advanced/tables'),
  getDbTableSchema: (tableName: string) =>
    req<DbTableSchemaResponse>(`/api/advanced/tables/${encodeURIComponent(tableName)}/schema`),
  runSqlQuery: (sql: string, limit = 500) =>
    req<SqlQueryResponse>('/api/advanced/query', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ sql, limit }),
    }),
  exportSqlCsv: async (sql: string, limit = 5000): Promise<Blob> => {
    const res = await fetch('/api/advanced/query/export', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ sql, limit }),
    });
    if (!res.ok) {
      throw new Error(`CSV export failed (${res.status})`);
    }
    return res.blob();
  },
  getExperimentalMlInfo: () => req<ExperimentalMlInfo>('/api/advanced/ml-info'),
  runExperimentalPipeline: (payload: {
    project_id?: string | null;
    batch_id?: string | null;
    run_classifier?: boolean;
    run_extractor?: boolean;
  }) =>
    req<ExperimentalRunResponse>('/api/advanced/run-experimental', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify(payload),
    }),

  // Beginner-Friendly Data Extraction
  resolveDocumentReference: (ref: string) =>
    req<{ found: boolean; document_id?: string; page_number?: number; title?: string }>(
      `/api/advanced/resolve-doc-ref?ref=${encodeURIComponent(ref)}`
    ),
  getDataExtractPresets: () =>
    req<{
      presets: DataExtractPreset[];
      projects: Array<{ id: string; name: string }>;
      batches: Array<{ id: string; project_id: string; name: string }>;
    }>('/api/advanced/data-extract/presets'),
  previewDataExtract: (payload: {
    preset: string;
    project_id?: string | null;
    batch_id?: string | null;
    columns: string[];
    filter_groups: VisualFilterGroup[];
    sort_col?: string;
    sort_dir?: 'ASC' | 'DESC';
    limit?: number;
  }) =>
    req<DataExtractPreviewResponse>('/api/advanced/data-extract/preview', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify(payload),
    }),
  exportDataExtractCsv: async (payload: {
    preset: string;
    project_id?: string | null;
    batch_id?: string | null;
    columns: string[];
    filter_groups: VisualFilterGroup[];
    sort_col?: string;
    sort_dir?: 'ASC' | 'DESC';
    limit?: number;
  }): Promise<Blob> => {
    const res = await fetch('/api/advanced/data-extract/export', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify(payload),
    });
    if (!res.ok) {
      throw new Error(`CSV export failed (${res.status})`);
    }
    return res.blob();
  },
};
