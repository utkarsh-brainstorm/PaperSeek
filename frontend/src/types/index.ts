export interface Project {
  id: string;
  name: string;
  description: string;
  folder_name: string;
  batch_count: number;
  document_count: number;
  page_count: number;
  created_at: string;
  updated_at: string;
}

export interface Batch {
  id: string;
  project_id: string;
  name: string;
  description: string;
  folder_name: string;
  document_count: number;
  page_count: number;
  indexed_pages: number;
  queued_count: number;
  processing_count: number;
  completed_count: number;
  failed_count: number;
  created_at: string;
  updated_at: string;
}

export interface DocumentItem {
  id: string;
  project_id: string;
  batch_id: string;
  original_filename: string;
  file_ext: string;
  file_size: number;
  file_hash: string;
  page_count: number;
  doc_type: string;
  doc_type_confidence: number;
  experimental_doc_type?: string;
  experimental_confidence?: number;
  doc_type_locked?: boolean;
  doc_type_source?: string;
  status: string;
  error_message: string;
  needs_review: boolean;
  quality_flags: string[];
  source_timestamp?: string;
  sequence_number?: number;
  sequence_code?: string;
  imported_at: string;
  processed_at: string;
  updated_at: string;
  first_page_id: string | null;
  first_thumbnail_url: string | null;
}

export interface EntityItem {
  id: string;
  document_id: string;
  page_id: string;
  field_name: string;
  original_value: string;
  normalized_value: string;
  source_text: string;
  confidence: number;
  verified: boolean;
}

export interface OcrRegion {
  text: string;
  confidence: number;
  bbox?: number[][];
}

export interface PageDetail {
  id: string;
  document_id: string;
  project_id: string;
  batch_id: string;
  page_number: number;
  source_timestamp?: string;
  sequence_number?: number;
  sequence_code?: string;
  width: number;
  height: number;
  blur_score: number;
  brightness_score: number;
  quality_flags: string[];
  ocr_status: string;
  image_url: string;
  thumbnail_url: string;
  original_text: string;
  corrected_text: string | null;
  effective_text: string;
  engine_name: string;
  engine_version: string;
  language_detected: string;
  avg_confidence: number;
  regions: OcrRegion[];
  processed_at: string;
  entities: EntityItem[];
}

export interface DocumentAssociation {
  id: string;
  related_document_id: string;
  related_filename: string;
  related_doc_type: string;
  signals: string[];
  confidence: number;
  status: string;
  needs_verification: boolean;
}

export interface DocumentDetail {
  document: DocumentItem;
  project_name: string;
  batch_name: string;
  student_cluster_id?: string | null;
  student_cluster_name?: string | null;
  pages: PageDetail[];
  entities: EntityItem[];
  associations: DocumentAssociation[];
}

export interface SearchResultItem {
  page_id: string;
  document_id: string;
  project_id: string;
  project_name: string;
  batch_id: string;
  batch_name: string;
  original_filename: string;
  doc_type: string;
  page_number: number;
  total_pages: number;
  sequence_number?: number;
  sequence_code?: string;
  source_timestamp?: string;
  student_cluster_id?: string | null;
  student_cluster_name?: string | null;
  thumbnail_url: string;
  image_url: string;
  snippet: string;
  match_score: number;
  raw_score: number;
  match_reasons: string[];
  matched_entities: string[];
  quality_flags: string[];
  avg_confidence: number;
}

export interface SearchResponse {
  query: string;
  total: number;
  limit: number;
  offset: number;
  latency_ms: number;
  results: SearchResultItem[];
}

export interface ImportFileResult {
  filename: string;
  status: string;
  document_id?: string | null;
  message: string;
}

export interface ImportResponse {
  batch_id: string;
  imported_count: number;
  duplicate_count: number;
  error_count: number;
  results: ImportFileResult[];
}

export interface ProcessingJob {
  id: string;
  document_id: string;
  project_id: string;
  batch_id: string;
  original_filename: string;
  project_name: string;
  batch_name: string;
  status: string;
  current_page: number;
  total_pages: number;
  attempts: number;
  error_message: string;
  logs: { ts: string; event: string; detail: string }[];
  created_at: string;
  started_at: string;
  finished_at: string;
  updated_at: string;
}

export interface ProcessingStatus {
  worker_running: boolean;
  paused: boolean;
  active_engine: string;
  hardware_mode: string;
  gpu_loaded?: boolean;
  queued_count: number;
  processing_count: number;
  completed_count: number;
  failed_count: number;
  current_job: ProcessingJob | null;
  jobs: ProcessingJob[];
}

export interface RecentBatch {
  id: string;
  project_id: string;
  name: string;
  project_name: string;
  document_count: number;
  page_count: number;
  updated_at: string;
}

export interface DashboardData {
  total_projects: number;
  total_batches: number;
  total_documents: number;
  total_pages: number;
  indexed_pages: number;
  queued_jobs: number;
  processing_jobs: number;
  failed_documents: number;
  needs_review_documents: number;
  recent_documents: {
    id: string;
    original_filename: string;
    doc_type: string;
    status: string;
    page_count: number;
    imported_at: string;
    project_id: string;
    batch_id: string;
    project_name: string;
    batch_name: string;
    first_page_id: string | null;
  }[];
  projects: Project[];
}

export interface HardwareProfile {
  cpu_name: string;
  cpu_cores: number;
  ram_total_mb: number;
  has_dedicated_gpu: boolean;
  dedicated_gpu_name: string;
  dedicated_gpu_vram_mb: number;
  has_integrated_gpu: boolean;
  integrated_gpu_name: string;
  paddle_cuda_available: boolean;
  requested_mode: 'auto' | 'dedicated' | 'integrated' | 'cpu';
  resolved_tier: 'dedicated' | 'integrated' | 'cpu';
  resolved_label: string;
  paddle_device: string;
}

export interface ClusterMember {
  document_id: string;
  page_id: string;
  page_number: number;
  doc_type: string;
  sequence_number?: number;
  sequence_code?: string;
  source_timestamp?: string;
  original_filename: string;
  batch_name: string;
  thumbnail_url: string;
  match_signals?: string[];
  confidence?: number;
}

export interface StudentCluster {
  id: string;
  cluster_name: string;
  admission_number: string;
  father_name: string;
  mother_name: string;
  date_of_birth: string;
  confidence: number;
  needs_verification: boolean;
  page_count: number;
  matched_page_ids?: string[];
  doc_checklist?: {
    Aadhar: boolean;
    TC: boolean;
    Marksheet: boolean;
    Samagra: boolean;
  };
  members: ClusterMember[];
}

export interface DocTypeGroup {
  doc_type: string;
  count: number;
  pages: ClusterMember[];
}

export interface ProjectClustersData {
  project_id: string;
  query?: string;
  student_clusters: StudentCluster[];
  doc_type_groups: DocTypeGroup[];
  summary?: { student_clusters: number; clustered_pages: number };
}

export interface AppSettings {
  ocr_engine: string;
  ocr_lang: string;
  hardware_mode: 'auto' | 'dedicated' | 'integrated' | 'cpu';
  use_gpu: boolean;
  enable_preprocessing: boolean;
  enable_clustering: boolean;
  enable_experimental_classifier?: boolean;
  enable_experimental_extractor?: boolean;
  render_dpi: number;
  theme: 'light' | 'dark';
  vlm_enabled: boolean;
  vlm_endpoint: string;
  vlm_model: string;
  data_dir?: string;
  hardware_profile?: HardwareProfile;
}

export type ActiveView =
  | 'search'
  | 'dashboard'
  | 'project'
  | 'batch'
  | 'clusters'
  | 'queue'
  | 'extract'
  | 'advanced'
  | 'docview'
  | 'settings';

export interface VisualConditionItem {
  _type: 'condition';
  id: string;
  joiner: 'AND' | 'OR';
  field: string;
  operator: string;
  value: string;
  value2: string;
  rhs_type: 'value' | 'column';
}

export interface VisualFilterGroup {
  _type: 'group';
  id: string;
  joiner: 'AND' | 'OR';
  items: Array<VisualConditionItem | VisualFilterGroup>;
}

export interface DataExtractColumn {
  key: string;
  label: string;
  type: 'text' | 'number' | string;
  operators: string[];
  default_selected: boolean;
}

export interface DataExtractPreset {
  id: string;
  label: string;
  description: string;
  columns: DataExtractColumn[];
}

export interface DataExtractPreviewResponse {
  preset: string;
  columns: string[];
  column_keys: string[];
  rows: unknown[][];
  row_count: number;
  truncated: boolean;
  generated_sql: string;
}

export interface WorkspaceTab {
  id: string;
  title: string;
  activeView: ActiveView;
  selectedProjectId: string | null;
  selectedBatchId: string | null;
  searchScopeProjectId: string | null;
  searchScopeBatchId: string | null;
  clusterFocus: {
    tab: 'students' | 'types';
    clusterId?: string | null;
    docType?: string | null;
    query?: string;
  } | null;
  docTarget?: {
    documentId: string;
    pageNumber: number;
    title?: string;
  } | null;
}

export interface DbColumnInfo {
  cid: number;
  name: string;
  type: string;
  notnull: boolean;
  pk: boolean;
  default: string | null;
}

export interface DbTableInfo {
  name: string;
  type: string;
  row_count: number | null;
  column_count: number;
  columns: DbColumnInfo[];
  create_sql: string;
}

export interface DbTableSchemaResponse {
  name: string;
  type: string;
  create_sql: string;
  columns: { cid: number; name: string; type: string; notnull: number; dflt_value: string | null; pk: number }[];
  indexes: Record<string, any>[];
  preview: SqlQueryResponse;
}

export interface SqlQueryResponse {
  columns: string[];
  rows: any[][];
  row_count: number;
  truncated: boolean;
  limit: number;
}

export interface ExperimentalMlInfo {
  disclaimer: string;
  enabled_classifier: boolean;
  enabled_extractor: boolean;
  experimental_models_dir: string;
  classifier_ready: boolean;
  extractor_ready: { aadhar_onnx: boolean; samagra_onnx: boolean };
  classifier_meta: Record<string, any>;
  extractor_meta: Record<string, any>;
  training_report: Record<string, any>;
  db_stats: {
    experimental_predictions_by_label: Record<string, number>;
    extracted_aadhar_records: number;
    extracted_samagra_members: number;
    extracted_samagra_students: number;
  };
}

export interface ExperimentalRunResponse {
  processed_pages: number;
  classified: number;
  skipped_prelabeled?: number;
  aadhar_records_upserted: number;
  samagra_members_upserted: number;
}

export interface OcrModelInfo {
  id: string;
  title: string;
  description: string;
  approx_mb: number;
  packs: string[];
  required: boolean;
  installed: boolean;
  size_bytes: number;
  path: string;
}

export interface ModelsStatusResponse {
  models_dir: string;
  paddlex_home: string;
  total_size_bytes: number;
  ready_for_hi_en: boolean;
  ready_for_en: boolean;
  models: OcrModelInfo[];
  setup_state: {
    status: 'idle' | 'running' | 'completed' | 'error';
    progress: number;
    message: string;
    error: string;
    language_pack: string;
    hardware_mode: string;
  };
  hardware_profile: HardwareProfile;
}

export interface StorageBreakdown {
  install_dir: string;
  install_size_bytes: number;
  data_dir: string;
  data_size_bytes: number;
  models_dir: string;
  models_size_bytes: number;
  total_app_and_data_bytes: number;
  disk_free_bytes: number;
  disk_total_bytes: number;
  breakdown: {
    projects_bytes: number;
    database_bytes: number;
    backups_bytes: number;
    trash_bytes: number;
    cache_bytes: number;
    logs_bytes: number;
  };
  models: OcrModelInfo[];
}

export interface SnapshotInspectResponse {
  valid: boolean;
  source_os: string;
  created_at: string;
  schema_version: number;
  snapshot_counts: {
    projects: number;
    batches: number;
    documents: number;
    pages: number;
    student_clusters: number;
  };
  local_counts: {
    projects: number;
    batches: number;
    documents: number;
    pages: number;
  };
  merge_preview: {
    overlapping_projects: string[];
    new_documents: number;
    duplicate_documents: number;
  };
}

export interface SnapshotImportResponse {
  imported: boolean;
  mode: 'mirror' | 'merge';
  safety_backup?: string;
  projects?: number;
  batches?: number;
  documents?: number;
  pages?: number;
  projects_added?: number;
  batches_added?: number;
  documents_imported?: number;
  documents_skipped_duplicate?: number;
  pages_imported?: number;
  clusters_merged?: number;
}
