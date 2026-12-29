import React, { useEffect, useMemo, useRef, useState } from 'react';
import {
  AlertTriangle,
  Check,
  ChevronLeft,
  ChevronRight,
  Copy,
  Download,
  Edit3,
  ExternalLink,
  FileText,
  Info,
  Link2,
  Loader2,
  RefreshCw,
  Search,
  Trash2,
  Users,
  X,
  ZoomIn,
  ZoomOut,
  RotateCcw,
} from 'lucide-react';
import { api } from '../services/api';
import type { DocumentDetail } from '../types';

interface DocumentPreviewModalProps {
  documentId: string;
  initialPage?: number;
  highlightQuery?: string;
  embedded?: boolean;
  onClose: () => void;
  onDeleted?: (documentId: string) => void;
  onChanged?: () => void;
  onOpenCluster?: (
    projectId: string,
    target: { tab: 'students' | 'types'; clusterId?: string | null; docType?: string | null }
  ) => void;
}

function escapeHtml(str: string): string {
  return str
    .replace(/&/g, '&amp;')
    .replace(/</g, '&lt;')
    .replace(/>/g, '&gt;');
}

function highlightTextHtml(text: string, query: string): string {
  const escaped = escapeHtml(text);
  const terms = query
    .trim()
    .split(/\s+/)
    .filter((t) => t.length >= 2);
  if (terms.length === 0) return escaped;
  const unique = Array.from(new Set([query.trim(), ...terms].filter((t) => t.length >= 2))).sort(
    (a, b) => b.length - a.length
  );
  const re = new RegExp(
    '(' + unique.map((t) => escapeHtml(t).replace(/[.*+?^${}()|[\]\\]/g, '\\$&')).join('|') + ')',
    'gi'
  );
  return escaped.replace(re, '<mark class="ps-highlight">$1</mark>');
}

export const DocumentPreviewModal: React.FC<DocumentPreviewModalProps> = ({
  documentId,
  initialPage = 1,
  highlightQuery = '',
  embedded = false,
  onClose,
  onDeleted,
  onChanged,
  onOpenCluster,
}) => {
  const [detail, setDetail] = useState<DocumentDetail | null>(null);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState('');
  const [pageIndex, setPageIndex] = useState(Math.max(0, initialPage - 1));
  const [zoom, setZoom] = useState(1);
  const pinchStartDistRef = useRef<number | null>(null);
  const pinchStartZoomRef = useRef<number>(1);
  const viewerScrollRef = useRef<HTMLDivElement | null>(null);
  const [tab, setTab] = useState<'ocr' | 'entities'>('ocr');

  const [inDocQuery, setInDocQuery] = useState(highlightQuery);
  const inDocSearchRef = useRef<HTMLInputElement | null>(null);

  const [editingOcr, setEditingOcr] = useState(false);
  const [draftOcr, setDraftOcr] = useState('');
  const [savingOcr, setSavingOcr] = useState(false);
  const [copiedOcr, setCopiedOcr] = useState(false);
  const [confirmDelete, setConfirmDelete] = useState(false);
  const [actionBusy, setActionBusy] = useState(false);

  const loadDetail = async () => {
    setLoading(true);
    setError('');
    try {
      const data = await api.getDocumentDetail(documentId);
      setDetail(data);
      const targetIdx = Math.min(
        Math.max(0, initialPage - 1),
        Math.max(0, data.pages.length - 1)
      );
      setPageIndex(targetIdx);
    } catch (err: any) {
      setError(err?.message || 'Failed to load document');
    } finally {
      setLoading(false);
    }
  };

  useEffect(() => {
    loadDetail();
  }, [documentId]);

  useEffect(() => {
    const handleKey = (e: KeyboardEvent) => {
      if (e.key === 'Escape') {
        e.preventDefault();
        onClose();
      } else if ((e.ctrlKey || e.metaKey) && e.key.toLowerCase() === 'f') {
        e.preventDefault();
        setTab('ocr');
        setTimeout(() => inDocSearchRef.current?.focus(), 20);
      } else if (e.key === 'ArrowRight' && !editingOcr && document.activeElement?.tagName !== 'INPUT') {
        setPageIndex((i) => (detail ? Math.min(detail.pages.length - 1, i + 1) : i));
      } else if (e.key === 'ArrowLeft' && !editingOcr && document.activeElement?.tagName !== 'INPUT') {
        setPageIndex((i) => Math.max(0, i - 1));
      }
    };
    window.addEventListener('keydown', handleKey);
    return () => window.removeEventListener('keydown', handleKey);
  }, [detail, editingOcr, onClose]);

  const currentPage = detail?.pages[pageIndex] || null;

  useEffect(() => {
    setEditingOcr(false);
    setDraftOcr(currentPage?.effective_text || '');
  }, [currentPage?.id]);

  const highlightedOcrHtml = useMemo(() => {
    if (!currentPage?.effective_text) return '';
    return highlightTextHtml(currentPage.effective_text, inDocQuery);
  }, [currentPage?.effective_text, inDocQuery]);

  const handleSaveOcr = async () => {
    if (!currentPage) return;
    setSavingOcr(true);
    try {
      await api.correctPageOcr(currentPage.id, draftOcr);
      setEditingOcr(false);
      await loadDetail();
      onChanged?.();
    } catch (err: any) {
      alert(err?.message || 'Failed to save OCR correction');
    } finally {
      setSavingOcr(false);
    }
  };

  const handleOpenOriginal = async () => {
    try {
      await api.openOriginalDocument(documentId);
    } catch (err: any) {
      alert(err?.message || 'Could not open file in system viewer');
    }
  };

  const handleReprocess = async () => {
    setActionBusy(true);
    try {
      await api.reprocessDocument(documentId);
      await loadDetail();
      onChanged?.();
    } finally {
      setActionBusy(false);
    }
  };

  const handleDelete = async () => {
    setActionBusy(true);
    try {
      await api.deleteDocument(documentId);
      onDeleted?.(documentId);
      onChanged?.();
      onClose();
    } catch (err: any) {
      alert(err?.message || 'Delete failed');
    } finally {
      setActionBusy(false);
    }
  };

  return (
    <div
      className={
        embedded
          ? 'flex-1 flex flex-col min-h-0 overflow-hidden bg-white dark:bg-zinc-950'
          : 'fixed inset-0 z-50 bg-black/60 backdrop-blur-xs flex items-center justify-center p-3 md:p-6'
      }
    >
      <div
        className={
          embedded
            ? 'w-full h-full flex flex-col overflow-hidden'
            : 'w-full h-full max-w-7xl bg-white dark:bg-zinc-950 border border-zinc-200 dark:border-zinc-800 rounded-2xl shadow-2xl overflow-hidden flex flex-col'
        }
      >
        {/* Top Bar */}
        <div className="h-14 px-4 border-b border-zinc-200 dark:border-zinc-800 flex items-center justify-between gap-4 shrink-0 bg-zinc-50/70 dark:bg-zinc-900/70">
          <div className="flex items-center gap-3 min-w-0">
            <FileText className="w-4 h-4 text-zinc-500 shrink-0" />
            <div className="min-w-0">
              <div className="text-sm font-semibold text-zinc-900 dark:text-zinc-100 truncate">
                {detail?.document.original_filename || 'Loading document...'}
              </div>
              {detail && (
                <div className="text-[11px] text-zinc-500 dark:text-zinc-400 truncate flex items-center gap-1.5">
                  <span>
                    {detail.project_name} · {detail.batch_name} ·{' '}
                    {detail.document.doc_type.replace(/_/g, ' ')}
                  </span>
                  {(currentPage?.sequence_code || detail.document.sequence_code) && (
                    <code className="px-1.5 py-0.5 rounded bg-zinc-200/70 dark:bg-zinc-800 text-zinc-700 dark:text-zinc-200 font-mono text-[10px]">
                      {currentPage?.sequence_code || detail.document.sequence_code}
                    </code>
                  )}
                  {detail.document.experimental_doc_type && (
                    <span className="px-1.5 py-0.5 rounded bg-amber-100 text-amber-800 dark:bg-amber-950/60 dark:text-amber-300 font-medium text-[10px]">
                      Exp: {detail.document.experimental_doc_type} (
                      {Math.round(detail.document.experimental_confidence || 0)}%)
                    </span>
                  )}
                </div>
              )}
            </div>
          </div>

          <div className="flex items-center gap-2 shrink-0">
            {detail?.student_cluster_id && detail?.student_cluster_name && onOpenCluster && (
              <button
                type="button"
                onClick={() => {
                  onOpenCluster(detail.document.project_id, {
                    tab: 'students',
                    clusterId: detail.student_cluster_id,
                  });
                  onClose();
                }}
                title={`Go to student cluster: ${detail.student_cluster_name}`}
                className="inline-flex items-center gap-1.5 px-3 py-1.5 rounded-lg text-xs font-medium bg-blue-50 text-blue-700 border border-blue-200 hover:bg-blue-100 dark:bg-blue-950/60 dark:text-blue-300 dark:border-blue-900 dark:hover:bg-blue-900/60 transition-colors"
              >
                <Users className="w-3.5 h-3.5" />
                <span className="truncate max-w-[150px]">{detail.student_cluster_name}</span>
              </button>
            )}
            {currentPage && (
              <a
                href={api.getPageDownloadUrl(currentPage.id)}
                download
                title="Download current page as image"
                className="inline-flex items-center gap-1.5 px-3 py-1.5 rounded-lg text-xs font-medium border border-zinc-200 dark:border-zinc-800 bg-white dark:bg-zinc-900 hover:bg-zinc-100 dark:hover:bg-zinc-800 transition-colors"
              >
                <Download className="w-3.5 h-3.5" />
                Save Image
              </a>
            )}
            {detail && detail.pages.length > 1 && (
              <a
                href={api.getDocumentImagesDownloadUrl(documentId)}
                download
                title="Download all pages as uncompressed ZIP of images"
                className="inline-flex items-center gap-1.5 px-3 py-1.5 rounded-lg text-xs font-medium border border-zinc-200 dark:border-zinc-800 bg-white dark:bg-zinc-900 hover:bg-zinc-100 dark:hover:bg-zinc-800 transition-colors"
              >
                <Download className="w-3.5 h-3.5" />
                All Images (ZIP)
              </a>
            )}
            <button
              onClick={handleOpenOriginal}
              className="inline-flex items-center gap-1.5 px-3 py-1.5 rounded-lg text-xs font-medium bg-zinc-900 text-white hover:bg-zinc-800 dark:bg-zinc-100 dark:text-zinc-900 dark:hover:bg-zinc-200 transition-colors"
            >
              <ExternalLink className="w-3.5 h-3.5" />
              Open Original
            </button>
            <button
              onClick={handleReprocess}
              disabled={actionBusy}
              title="Reprocess OCR"
              className="p-1.5 rounded-lg border border-zinc-200 dark:border-zinc-800 text-zinc-600 dark:text-zinc-300 hover:bg-zinc-100 dark:hover:bg-zinc-800"
            >
              <RefreshCw className={`w-4 h-4 ${actionBusy ? 'animate-spin' : ''}`} />
            </button>
            {!confirmDelete ? (
              <button
                onClick={() => setConfirmDelete(true)}
                title="Delete document"
                className="p-1.5 rounded-lg border border-zinc-200 dark:border-zinc-800 text-red-600 hover:bg-red-50 dark:hover:bg-red-950/40"
              >
                <Trash2 className="w-4 h-4" />
              </button>
            ) : (
              <div className="flex items-center gap-1 bg-red-50 dark:bg-red-950/60 border border-red-200 dark:border-red-900 rounded-lg px-2 py-1">
                <span className="text-[11px] text-red-700 dark:text-red-300 font-medium">
                  Delete?
                </span>
                <button
                  onClick={handleDelete}
                  className="text-[11px] font-semibold px-1.5 py-0.5 rounded bg-red-600 text-white hover:bg-red-700"
                >
                  Confirm
                </button>
                <button
                  onClick={() => setConfirmDelete(false)}
                  className="text-[11px] px-1 text-zinc-600 dark:text-zinc-300"
                >
                  Cancel
                </button>
              </div>
            )}
            <button
              onClick={onClose}
              title="Close (Esc)"
              className="p-1.5 rounded-lg text-zinc-500 hover:text-zinc-900 dark:hover:text-zinc-100 hover:bg-zinc-100 dark:hover:bg-zinc-800"
            >
              <X className="w-5 h-5" />
            </button>
          </div>
        </div>

        {/* Body */}
        {loading ? (
          <div className="flex-1 flex items-center justify-center">
            <Loader2 className="w-6 h-6 animate-spin text-zinc-400" />
          </div>
        ) : error ? (
          <div className="flex-1 flex items-center justify-center text-sm text-red-600">{error}</div>
        ) : detail ? (
          <div className="flex-1 flex flex-col lg:flex-row min-h-0">
            {/* Left: Full Resolution Page Viewer */}
            <div className="lg:w-[60%] bg-zinc-100 dark:bg-zinc-900 flex flex-col min-h-0 border-b lg:border-b-0 lg:border-r border-zinc-200 dark:border-zinc-800">
              {/* Viewer Toolbar */}
              <div className="h-11 px-3 border-b border-zinc-200 dark:border-zinc-800 flex items-center justify-between bg-white/70 dark:bg-zinc-950/70 shrink-0">
                <div className="flex items-center gap-1.5">
                  <button
                    onClick={() => setPageIndex((i) => Math.max(0, i - 1))}
                    disabled={pageIndex <= 0}
                    className="p-1 rounded hover:bg-zinc-200/70 dark:hover:bg-zinc-800 disabled:opacity-35"
                  >
                    <ChevronLeft className="w-4 h-4" />
                  </button>
                  <span className="text-xs font-medium text-zinc-700 dark:text-zinc-300 tabular-nums px-1">
                    Page {detail.pages.length > 0 ? pageIndex + 1 : 0} of {detail.pages.length}
                  </span>
                  <button
                    onClick={() => setPageIndex((i) => Math.min(detail.pages.length - 1, i + 1))}
                    disabled={pageIndex >= detail.pages.length - 1}
                    className="p-1 rounded hover:bg-zinc-200/70 dark:hover:bg-zinc-800 disabled:opacity-35"
                  >
                    <ChevronRight className="w-4 h-4" />
                  </button>
                </div>

                <div className="flex items-center gap-1">
                  <button
                    onClick={() => setZoom((z) => Math.max(0.4, +(z - 0.2).toFixed(2)))}
                    className="p-1.5 rounded hover:bg-zinc-200/70 dark:hover:bg-zinc-800 text-zinc-600 dark:text-zinc-300"
                    title="Zoom out"
                  >
                    <ZoomOut className="w-4 h-4" />
                  </button>
                  <span className="text-xs tabular-nums w-12 text-center text-zinc-600 dark:text-zinc-400">
                    {Math.round(zoom * 100)}%
                  </span>
                  <button
                    onClick={() => setZoom((z) => Math.min(3, +(z + 0.2).toFixed(2)))}
                    className="p-1.5 rounded hover:bg-zinc-200/70 dark:hover:bg-zinc-800 text-zinc-600 dark:text-zinc-300"
                    title="Zoom in"
                  >
                    <ZoomIn className="w-4 h-4" />
                  </button>
                  <button
                    onClick={() => setZoom(1)}
                    className="p-1.5 rounded hover:bg-zinc-200/70 dark:hover:bg-zinc-800 text-zinc-600 dark:text-zinc-300"
                    title="Reset zoom"
                  >
                    <RotateCcw className="w-3.5 h-3.5" />
                  </button>
                </div>
              </div>

              {/* Image Scroll Area with Pinch-to-Zoom & Trackpad/Ctrl+Wheel Zoom */}
              <div
                ref={viewerScrollRef}
                onWheel={(e) => {
                  if (e.ctrlKey || e.metaKey) {
                    e.preventDefault();
                    const delta = e.deltaY < 0 ? 0.15 : -0.15;
                    setZoom((z) => Math.min(4, Math.max(0.4, +(z + delta).toFixed(2))));
                  }
                }}
                onTouchStart={(e) => {
                  if (e.touches.length === 2) {
                    const dx = e.touches[0].clientX - e.touches[1].clientX;
                    const dy = e.touches[0].clientY - e.touches[1].clientY;
                    pinchStartDistRef.current = Math.hypot(dx, dy);
                    pinchStartZoomRef.current = zoom;
                  }
                }}
                onTouchMove={(e) => {
                  if (e.touches.length === 2 && pinchStartDistRef.current) {
                    e.preventDefault();
                    const dx = e.touches[0].clientX - e.touches[1].clientX;
                    const dy = e.touches[0].clientY - e.touches[1].clientY;
                    const dist = Math.hypot(dx, dy);
                    const scale = dist / Math.max(10, pinchStartDistRef.current);
                    const next = Math.min(4, Math.max(0.4, +(pinchStartZoomRef.current * scale).toFixed(2)));
                    setZoom(next);
                  }
                }}
                onTouchEnd={() => {
                  pinchStartDistRef.current = null;
                }}
                className="flex-1 overflow-auto p-4 flex items-start justify-center touch-pan-x touch-pan-y"
              >
                {currentPage ? (
                  <img
                    src={currentPage.image_url}
                    alt={`Page ${currentPage.page_number}`}
                    onDoubleClick={() => setZoom((z) => (z > 1.1 ? 1 : 1.75))}
                    style={{
                      transform: `scale(${zoom})`,
                      transformOrigin: 'top center',
                    }}
                    className="max-w-full rounded shadow-md bg-white transition-transform duration-100 select-none"
                  />
                ) : (
                  <div className="text-xs text-zinc-500 py-12">
                    No rendered pages available yet. Processing status: {detail.document.status}
                  </div>
                )}
              </div>

              {/* Multi-page Thumbnail Strip */}
              {detail.pages.length > 1 && (
                <div className="h-20 px-3 border-t border-zinc-200 dark:border-zinc-800 bg-white/80 dark:bg-zinc-950/80 flex items-center gap-2 overflow-x-auto shrink-0">
                  {detail.pages.map((pg, idx) => (
                    <button
                      key={pg.id}
                      onClick={() => setPageIndex(idx)}
                      className={`h-14 w-11 shrink-0 rounded border overflow-hidden relative ${
                        idx === pageIndex
                          ? 'border-zinc-900 dark:border-zinc-100 ring-2 ring-zinc-900/20 dark:ring-zinc-100/20'
                          : 'border-zinc-200 dark:border-zinc-800 opacity-70 hover:opacity-100'
                      }`}
                    >
                      <img
                        src={pg.thumbnail_url}
                        alt={`P${pg.page_number}`}
                        className="w-full h-full object-cover"
                      />
                      <span className="absolute bottom-0 right-0 bg-black/70 text-white text-[9px] px-1">
                        {pg.page_number}
                      </span>
                    </button>
                  ))}
                </div>
              )}
            </div>

            {/* Right: OCR Text & Entities */}
            <div className="lg:w-[40%] flex flex-col min-h-0 bg-white dark:bg-zinc-950">
              {/* Tabs */}
              <div className="h-11 px-4 border-b border-zinc-200 dark:border-zinc-800 flex items-center justify-between shrink-0">
                <div className="flex items-center gap-4">
                  <button
                    onClick={() => setTab('ocr')}
                    className={`h-11 text-xs font-semibold border-b-2 transition-colors ${
                      tab === 'ocr'
                        ? 'border-zinc-900 text-zinc-900 dark:border-zinc-100 dark:text-zinc-100'
                        : 'border-transparent text-zinc-500 hover:text-zinc-800 dark:hover:text-zinc-200'
                    }`}
                  >
                    OCR Text
                  </button>
                  <button
                    onClick={() => setTab('entities')}
                    className={`h-11 text-xs font-semibold border-b-2 transition-colors flex items-center gap-1.5 ${
                      tab === 'entities'
                        ? 'border-zinc-900 text-zinc-900 dark:border-zinc-100 dark:text-zinc-100'
                        : 'border-transparent text-zinc-500 hover:text-zinc-800 dark:hover:text-zinc-200'
                    }`}
                  >
                    Entities & Metadata
                    {detail.entities.length > 0 && (
                      <span className="px-1.5 py-0.2 rounded-full text-[10px] bg-zinc-100 dark:bg-zinc-800">
                        {detail.entities.length}
                      </span>
                    )}
                  </button>
                </div>

                {currentPage && (
                  <div className="text-[11px] text-zinc-400">
                    Conf: {Math.round(currentPage.avg_confidence * 100)}%
                  </div>
                )}
              </div>

              {tab === 'ocr' ? (
                <div className="flex-1 flex flex-col min-h-0 p-4 space-y-3">
                  {/* Search inside OCR text (Ctrl+F) */}
                  <div className="flex items-center gap-2">
                    <div className="relative flex-1">
                      <Search className="w-3.5 h-3.5 text-zinc-400 absolute left-2.5 top-2.5" />
                      <input
                        ref={inDocSearchRef}
                        type="text"
                        value={inDocQuery}
                        onChange={(e) => setInDocQuery(e.target.value)}
                        placeholder="Find in OCR text (Ctrl+F)..."
                        className="w-full pl-8 pr-3 py-1.5 text-xs rounded-lg border border-zinc-200 dark:border-zinc-800 bg-zinc-50 dark:bg-zinc-900 focus:outline-none focus:border-zinc-400"
                      />
                    </div>
                    {currentPage && !editingOcr && (
                      <>
                        <button
                          onClick={async () => {
                            try {
                              await navigator.clipboard.writeText(currentPage.effective_text || '');
                              setCopiedOcr(true);
                              setTimeout(() => setCopiedOcr(false), 1800);
                            } catch {
                              // ignore clipboard restrictions
                            }
                          }}
                          className="inline-flex items-center gap-1 px-2.5 py-1.5 rounded-lg text-xs font-medium border border-zinc-200 dark:border-zinc-800 hover:bg-zinc-100 dark:hover:bg-zinc-800"
                          title="Copy full OCR text"
                        >
                          {copiedOcr ? <Check className="w-3.5 h-3.5 text-emerald-500" /> : <Copy className="w-3.5 h-3.5" />}
                          {copiedOcr ? 'Copied' : 'Copy'}
                        </button>
                        <button
                          onClick={() => {
                            setDraftOcr(currentPage.effective_text);
                            setEditingOcr(true);
                          }}
                          className="inline-flex items-center gap-1 px-2.5 py-1.5 rounded-lg text-xs font-medium border border-zinc-200 dark:border-zinc-800 hover:bg-zinc-100 dark:hover:bg-zinc-800"
                        >
                          <Edit3 className="w-3.5 h-3.5" />
                          Correct OCR
                        </button>
                      </>
                    )}
                  </div>

                  {currentPage?.quality_flags && currentPage.quality_flags.length > 0 && (
                    <div className="flex items-center gap-2 px-3 py-2 rounded-lg bg-amber-50 dark:bg-amber-950/40 border border-amber-200 dark:border-amber-900 text-xs text-amber-800 dark:text-amber-300">
                      <AlertTriangle className="w-4 h-4 shrink-0" />
                      <span>
                        Quality flags: {currentPage.quality_flags.join(', ').replace(/_/g, ' ')}
                      </span>
                    </div>
                  )}

                  {editingOcr ? (
                    <div className="flex-1 flex flex-col min-h-0 space-y-2">
                      <textarea
                        value={draftOcr}
                        onChange={(e) => setDraftOcr(e.target.value)}
                        className="flex-1 w-full p-3 text-xs font-mono leading-relaxed rounded-lg border border-zinc-300 dark:border-zinc-700 bg-zinc-50 dark:bg-zinc-900 focus:outline-none resize-none"
                      />
                      <div className="flex items-center justify-between">
                        <span className="text-[11px] text-zinc-400">
                          Original OCR text is preserved separately.
                        </span>
                        <div className="flex items-center gap-2">
                          <button
                            onClick={() => setEditingOcr(false)}
                            className="px-3 py-1.5 rounded-lg text-xs border border-zinc-200 dark:border-zinc-800"
                          >
                            Cancel
                          </button>
                          <button
                            onClick={handleSaveOcr}
                            disabled={savingOcr}
                            className="inline-flex items-center gap-1 px-3 py-1.5 rounded-lg text-xs font-medium bg-zinc-900 text-white dark:bg-zinc-100 dark:text-zinc-900"
                          >
                            <Check className="w-3.5 h-3.5" />
                            {savingOcr ? 'Saving...' : 'Save & Re-index'}
                          </button>
                        </div>
                      </div>
                    </div>
                  ) : (
                    <div className="flex-1 overflow-y-auto rounded-lg border border-zinc-200 dark:border-zinc-800 bg-zinc-50/60 dark:bg-zinc-900/40 p-3.5 select-text cursor-text">
                      {currentPage?.effective_text ? (
                        <pre
                          className="whitespace-pre-wrap font-sans text-xs leading-relaxed text-zinc-800 dark:text-zinc-200 select-text cursor-text"
                          dangerouslySetInnerHTML={{ __html: highlightedOcrHtml }}
                        />
                      ) : (
                        <div className="text-xs text-zinc-400 italic">
                          No OCR text extracted for this page yet.
                        </div>
                      )}
                    </div>
                  )}

                  {currentPage?.corrected_text !== null && currentPage?.corrected_text !== undefined && (
                    <div className="text-[11px] text-emerald-600 dark:text-emerald-400">
                      Includes manual OCR correction (indexed for search).
                    </div>
                  )}
                </div>
              ) : (
                <div className="flex-1 overflow-y-auto p-4 space-y-5">
                  {/* Extracted Entities */}
                  <div>
                    <h4 className="text-xs font-semibold uppercase tracking-wider text-zinc-400 mb-2">
                      Extracted Entities
                    </h4>
                    {detail.entities.length === 0 ? (
                      <p className="text-xs text-zinc-500">No structured entities detected.</p>
                    ) : (
                      <div className="space-y-1.5">
                        {detail.entities.map((ent) => (
                          <div
                            key={ent.id}
                            className="flex items-center justify-between px-3 py-2 rounded-lg border border-zinc-200 dark:border-zinc-800 bg-zinc-50/60 dark:bg-zinc-900/40 text-xs"
                          >
                            <div>
                              <div className="text-[11px] text-zinc-400 uppercase">
                                {ent.field_name.replace(/_/g, ' ')}
                              </div>
                              <div className="font-medium text-zinc-900 dark:text-zinc-100">
                                {ent.original_value}
                              </div>
                            </div>
                            <span className="text-[11px] text-zinc-400">
                              {Math.round(ent.confidence * 100)}%
                            </span>
                          </div>
                        ))}
                      </div>
                    )}
                  </div>

                  {/* Related Candidate Documents */}
                  {detail.associations.length > 0 && (
                    <div>
                      <h4 className="text-xs font-semibold uppercase tracking-wider text-zinc-400 mb-2 flex items-center gap-1.5">
                        <Link2 className="w-3.5 h-3.5" />
                        Possible Related Student Documents
                      </h4>
                      <div className="space-y-1.5">
                        {detail.associations.map((a) => (
                          <div
                            key={a.id}
                            className="px-3 py-2 rounded-lg border border-zinc-200 dark:border-zinc-800 text-xs space-y-1"
                          >
                            <div className="flex items-center justify-between">
                              <span className="font-medium text-zinc-900 dark:text-zinc-100 truncate">
                                {a.related_filename}
                              </span>
                              <span className="text-[11px] text-zinc-500">
                                {Math.round(a.confidence * 100)}% match
                              </span>
                            </div>
                            <div className="flex items-center justify-between text-[11px] text-zinc-500">
                              <span>Signals: {a.signals.join(', ')}</span>
                              {a.needs_verification && (
                                <span className="text-amber-600 dark:text-amber-400 font-medium">
                                  Needs review
                                </span>
                              )}
                            </div>
                          </div>
                        ))}
                      </div>
                    </div>
                  )}

                  {/* Technical Metadata */}
                  <div>
                    <h4 className="text-xs font-semibold uppercase tracking-wider text-zinc-400 mb-2 flex items-center gap-1.5">
                      <Info className="w-3.5 h-3.5" />
                      Document Metadata
                    </h4>
                    <dl className="grid grid-cols-2 gap-2 text-xs">
                      <div className="p-2 rounded bg-zinc-50 dark:bg-zinc-900">
                        <dt className="text-zinc-400 text-[11px]">Status</dt>
                        <dd className="font-medium">{detail.document.status}</dd>
                      </div>
                      <div className="p-2 rounded bg-zinc-50 dark:bg-zinc-900">
                        <dt className="text-zinc-400 text-[11px]">OCR Engine</dt>
                        <dd className="font-medium">
                          {currentPage?.engine_name || '—'} {currentPage?.engine_version || ''}
                        </dd>
                      </div>
                      <div className="p-2 rounded bg-zinc-50 dark:bg-zinc-900">
                        <dt className="text-zinc-400 text-[11px]">Pages</dt>
                        <dd className="font-medium">{detail.document.page_count}</dd>
                      </div>
                      <div className="p-2 rounded bg-zinc-50 dark:bg-zinc-900">
                        <dt className="text-zinc-400 text-[11px]">File Size</dt>
                        <dd className="font-medium">
                          {(detail.document.file_size / 1024).toFixed(1)} KB
                        </dd>
                      </div>
                    </dl>
                  </div>
                </div>
              )}
            </div>
          </div>
        ) : null}
      </div>
    </div>
  );
};
