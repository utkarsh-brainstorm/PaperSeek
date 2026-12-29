from __future__ import annotations

from typing import Any
from pydantic import BaseModel, Field


class ProjectCreate(BaseModel):
    name: str = Field(min_length=1, max_length=120)
    description: str = Field(default="", max_length=500)


class ProjectUpdate(BaseModel):
    name: str | None = Field(default=None, min_length=1, max_length=120)
    description: str | None = Field(default=None, max_length=500)


class ProjectOut(BaseModel):
    id: str
    name: str
    description: str
    folder_name: str
    batch_count: int = 0
    document_count: int = 0
    page_count: int = 0
    created_at: str
    updated_at: str


class BatchCreate(BaseModel):
    name: str = Field(min_length=1, max_length=120)
    description: str = Field(default="", max_length=500)


class BatchUpdate(BaseModel):
    name: str | None = Field(default=None, min_length=1, max_length=120)
    description: str | None = Field(default=None, max_length=500)


class BatchOut(BaseModel):
    id: str
    project_id: str
    name: str
    description: str
    folder_name: str
    document_count: int = 0
    page_count: int = 0
    indexed_pages: int = 0
    queued_count: int = 0
    processing_count: int = 0
    completed_count: int = 0
    failed_count: int = 0
    created_at: str
    updated_at: str


class DocumentOut(BaseModel):
    id: str
    project_id: str
    batch_id: str
    original_filename: str
    file_ext: str
    file_size: int
    file_hash: str
    page_count: int
    doc_type: str
    doc_type_confidence: float
    experimental_doc_type: str = ""
    experimental_confidence: float = 0.0
    doc_type_locked: bool = False
    doc_type_source: str = "auto"
    status: str
    error_message: str
    needs_review: bool
    quality_flags: list[str]
    source_timestamp: str = ""
    sequence_number: int = 0
    sequence_code: str = ""
    imported_at: str
    processed_at: str
    updated_at: str
    first_page_id: str | None = None
    first_thumbnail_url: str | None = None


class ImportFileResult(BaseModel):
    filename: str
    status: str  # imported | duplicate | updated | skipped | error
    document_id: str | None = None
    message: str = ""


class ImportResponse(BaseModel):
    batch_id: str
    imported_count: int
    duplicate_count: int
    error_count: int
    results: list[ImportFileResult]


class ImportPathsRequest(BaseModel):
    paths: list[str]


class EntityOut(BaseModel):
    id: str
    document_id: str
    page_id: str
    field_name: str
    original_value: str
    normalized_value: str
    source_text: str
    confidence: float
    verified: bool


class PageDetailOut(BaseModel):
    id: str
    document_id: str
    project_id: str
    batch_id: str
    page_number: int
    source_timestamp: str = ""
    sequence_number: int = 0
    sequence_code: str = ""
    width: int
    height: int
    blur_score: float
    brightness_score: float
    quality_flags: list[str]
    ocr_status: str
    image_url: str
    thumbnail_url: str
    original_text: str
    corrected_text: str | None
    effective_text: str
    engine_name: str
    engine_version: str
    language_detected: str
    avg_confidence: float
    regions: list[dict[str, Any]]
    processed_at: str
    entities: list[EntityOut] = []


class DocumentDetailOut(BaseModel):
    document: DocumentOut
    project_name: str
    batch_name: str
    student_cluster_id: str | None = None
    student_cluster_name: str | None = None
    pages: list[PageDetailOut]
    entities: list[EntityOut]
    associations: list[dict[str, Any]] = []


class OcrCorrectionRequest(BaseModel):
    corrected_text: str


class SearchResultItem(BaseModel):
    page_id: str
    document_id: str
    project_id: str
    project_name: str
    batch_id: str
    batch_name: str
    original_filename: str
    doc_type: str
    page_number: int
    total_pages: int
    sequence_number: int = 0
    sequence_code: str = ""
    source_timestamp: str = ""
    student_cluster_id: str | None = None
    student_cluster_name: str | None = None
    thumbnail_url: str
    image_url: str
    snippet: str
    match_score: int  # 0..100 display score
    raw_score: float
    match_reasons: list[str]
    matched_entities: list[str]
    quality_flags: list[str]
    avg_confidence: float


class SearchResponse(BaseModel):
    query: str
    total: int
    limit: int
    offset: int
    latency_ms: float
    results: list[SearchResultItem]


class ProcessingStatusOut(BaseModel):
    worker_running: bool
    paused: bool
    active_engine: str
    hardware_mode: str
    gpu_loaded: bool = False
    queued_count: int
    processing_count: int
    completed_count: int
    failed_count: int
    current_job: dict[str, Any] | None = None
    jobs: list[dict[str, Any]] = []


class DashboardOut(BaseModel):
    total_projects: int
    total_batches: int
    total_documents: int
    total_pages: int
    indexed_pages: int
    queued_jobs: int
    processing_jobs: int
    failed_documents: int
    needs_review_documents: int
    recent_documents: list[dict[str, Any]]
    projects: list[ProjectOut]


class SettingsUpdate(BaseModel):
    ocr_engine: str | None = None
    ocr_lang: str | None = None
    hardware_mode: str | None = None  # auto | dedicated | integrated | cpu
    use_gpu: bool | None = None
    enable_preprocessing: bool | None = None
    enable_clustering: bool | None = None
    enable_experimental_classifier: bool | None = None
    enable_experimental_extractor: bool | None = None
    render_dpi: int | None = Field(default=None, ge=100, le=400)
    theme: str | None = None
    vlm_enabled: bool | None = None
    vlm_endpoint: str | None = None
    vlm_model: str | None = None


class SqlQueryRequest(BaseModel):
    sql: str = Field(min_length=1, max_length=20000)
    limit: int = Field(default=500, ge=1, le=5000)


class ExperimentalRunRequest(BaseModel):
    project_id: str | None = None
    batch_id: str | None = None
    run_classifier: bool = True
    run_extractor: bool = True


class DataExtractRequest(BaseModel):
    preset: str = Field(min_length=1, max_length=64)
    project_id: str | None = None
    batch_id: str | None = None
    columns: list[str] = Field(default_factory=list)
    filter_groups: list[dict[str, Any]] = Field(default_factory=list)
    sort_col: str = ""
    sort_dir: str = "ASC"
    limit: int = Field(default=500, ge=1, le=5000)


class ModelSetupRequest(BaseModel):
    language_pack: str = Field(default="hi+en")  # hi+en | hi | en
    hardware_mode: str = Field(default="auto")  # auto | dedicated | integrated | cpu


class SnapshotPathRequest(BaseModel):
    path: str
    mode: str = Field(default="merge")  # mirror | merge
