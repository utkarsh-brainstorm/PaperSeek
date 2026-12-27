import React, { useEffect, useState } from 'react';
import {
  AlertCircle,
  CheckCircle2,
  Loader2,
  Pause,
  Play,
  RefreshCw,
  RotateCcw,
  XCircle,
} from 'lucide-react';
import { api } from '../services/api';
import type { ProcessingStatus } from '../types';

interface QueueViewProps {
  onOpenDocument: (documentId: string) => void;
}

export const QueueView: React.FC<QueueViewProps> = ({ onOpenDocument }) => {
  const [status, setStatus] = useState<ProcessingStatus | null>(null);
  const [busy, setBusy] = useState(false);

  const loadStatus = async () => {
    try {
      const data = await api.getProcessingStatus();
      setStatus(data);
    } catch (err) {
      console.error(err);
    }
  };

  useEffect(() => {
    loadStatus();
    const id = window.setInterval(loadStatus, 1800);
    return () => window.clearInterval(id);
  }, []);

  const togglePause = async () => {
    if (!status) return;
    setBusy(true);
    try {
      if (status.paused) await api.resumeProcessing();
      else await api.pauseProcessing();
      await loadStatus();
    } finally {
      setBusy(false);
    }
  };

  const retryFailed = async () => {
    setBusy(true);
    try {
      await api.retryFailedJobs();
      await loadStatus();
    } finally {
      setBusy(false);
    }
  };

  const cancelJob = async (jobId: string) => {
    await api.cancelJob(jobId);
    await loadStatus();
  };

  const retrySingle = async (docId: string) => {
    await api.reprocessDocument(docId);
    await loadStatus();
  };

  if (!status) {
    return <div className="p-8 text-sm text-zinc-500">Loading processing queue...</div>;
  }

  return (
    <div className="flex-1 overflow-y-auto px-6 py-6">
      <div className="max-w-5xl mx-auto space-y-6">
        <div className="flex flex-wrap items-center justify-between gap-4">
          <div>
            <h1 className="text-xl font-semibold tracking-tight text-zinc-900 dark:text-zinc-100">
              Processing Queue
            </h1>
            <p className="text-xs text-zinc-500 mt-0.5">
              Engine: <strong>{status.active_engine}</strong> · Hardware:{' '}
              <strong>{status.hardware_mode}</strong> ·{' '}
              <span className={status.gpu_loaded ? 'text-amber-600 dark:text-amber-400 font-medium' : 'text-emerald-600 dark:text-emerald-400'}>
                {status.gpu_loaded ? 'GPU Worker Active in VRAM' : 'GPU VRAM Released (0 MB)'}
              </span>
            </p>
          </div>
          <div className="flex items-center gap-2">
            {status.gpu_loaded && (
              <button
                onClick={async () => {
                  await api.releaseGpu();
                  await loadStatus();
                }}
                className="inline-flex items-center gap-1.5 px-3 py-1.5 rounded-lg text-xs font-medium border border-amber-200 dark:border-amber-900 text-amber-800 dark:text-amber-300 bg-amber-50 dark:bg-amber-950/40"
              >
                Free GPU VRAM
              </button>
            )}
            <button
              onClick={togglePause}
              disabled={busy}
              className="inline-flex items-center gap-1.5 px-3 py-1.5 rounded-lg text-xs font-medium border border-zinc-200 dark:border-zinc-800 bg-white dark:bg-zinc-900 hover:bg-zinc-50 dark:hover:bg-zinc-800"
            >
              {status.paused ? <Play className="w-3.5 h-3.5" /> : <Pause className="w-3.5 h-3.5" />}
              {status.paused ? 'Resume Queue' : 'Pause Queue'}
            </button>
            {status.failed_count > 0 && (
              <button
                onClick={retryFailed}
                disabled={busy}
                className="inline-flex items-center gap-1.5 px-3 py-1.5 rounded-lg text-xs font-medium bg-zinc-900 text-white dark:bg-zinc-100 dark:text-zinc-900"
              >
                <RotateCcw className="w-3.5 h-3.5" />
                Retry Failed ({status.failed_count})
              </button>
            )}
            <button
              onClick={loadStatus}
              className="p-1.5 rounded-lg border border-zinc-200 dark:border-zinc-800 text-zinc-500 hover:text-zinc-900"
            >
              <RefreshCw className="w-4 h-4" />
            </button>
          </div>
        </div>

        {/* Summary Counters */}
        <div className="grid grid-cols-2 sm:grid-cols-4 gap-3">
          <div className="p-3.5 rounded-xl border border-zinc-200 dark:border-zinc-800 bg-white dark:bg-zinc-900">
            <div className="text-xs text-zinc-500">Queued</div>
            <div className="text-xl font-semibold mt-1">{status.queued_count}</div>
          </div>
          <div className="p-3.5 rounded-xl border border-zinc-200 dark:border-zinc-800 bg-white dark:bg-zinc-900">
            <div className="text-xs text-zinc-500">Active</div>
            <div className="text-xl font-semibold mt-1 text-blue-600 dark:text-blue-400">
              {status.processing_count}
            </div>
          </div>
          <div className="p-3.5 rounded-xl border border-zinc-200 dark:border-zinc-800 bg-white dark:bg-zinc-900">
            <div className="text-xs text-zinc-500">Completed</div>
            <div className="text-xl font-semibold mt-1 text-emerald-600 dark:text-emerald-400">
              {status.completed_count}
            </div>
          </div>
          <div className="p-3.5 rounded-xl border border-zinc-200 dark:border-zinc-800 bg-white dark:bg-zinc-900">
            <div className="text-xs text-zinc-500">Failed</div>
            <div className="text-xl font-semibold mt-1 text-red-600 dark:text-red-400">
              {status.failed_count}
            </div>
          </div>
        </div>

        {/* Current Job Banner */}
        {status.current_job && (
          <div className="p-4 rounded-xl border border-blue-200 dark:border-blue-900 bg-blue-50/70 dark:bg-blue-950/30 flex items-center justify-between gap-4">
            <div className="flex items-center gap-3 min-w-0">
              <Loader2 className="w-5 h-5 animate-spin text-blue-600 shrink-0" />
              <div className="min-w-0">
                <div className="text-sm font-semibold text-zinc-900 dark:text-zinc-100 truncate">
                  Processing: {status.current_job.original_filename}
                </div>
                <div className="text-xs text-zinc-600 dark:text-zinc-400">
                  {status.current_job.project_name} · {status.current_job.batch_name} · Page{' '}
                  {status.current_job.current_page} of {status.current_job.total_pages || '?'}
                </div>
              </div>
            </div>
            <span className="text-xs font-medium px-2.5 py-1 rounded-full bg-blue-100 text-blue-800 dark:bg-blue-900 dark:text-blue-200">
              {status.current_job.status}
            </span>
          </div>
        )}

        {/* Jobs Table */}
        <div className="rounded-xl border border-zinc-200 dark:border-zinc-800 bg-white dark:bg-zinc-900 divide-y divide-zinc-100 dark:divide-zinc-800">
          {status.jobs.length === 0 ? (
            <div className="p-10 text-center text-xs text-zinc-500">
              Processing queue is empty. Import documents into a batch to begin indexing.
            </div>
          ) : (
            status.jobs.map((job) => (
              <div
                key={job.id}
                className="px-4 py-3 flex items-center justify-between gap-4 hover:bg-zinc-50/70 dark:hover:bg-zinc-800/30"
              >
                <div
                  onClick={() => onOpenDocument(job.document_id)}
                  className="flex items-center gap-3 min-w-0 cursor-pointer"
                >
                  {job.status === 'COMPLETED' ? (
                    <CheckCircle2 className="w-4 h-4 text-emerald-500 shrink-0" />
                  ) : job.status === 'FAILED' ? (
                    <AlertCircle className="w-4 h-4 text-red-500 shrink-0" />
                  ) : job.status === 'CANCELLED' ? (
                    <XCircle className="w-4 h-4 text-zinc-400 shrink-0" />
                  ) : (
                    <Loader2 className="w-4 h-4 animate-spin text-blue-500 shrink-0" />
                  )}
                  <div className="min-w-0">
                    <div className="text-sm font-medium text-zinc-900 dark:text-zinc-100 truncate">
                      {job.original_filename}
                    </div>
                    <div className="text-xs text-zinc-500 truncate">
                      {job.project_name} · {job.batch_name} · Page {job.current_page}/
                      {job.total_pages || '?'}
                      {job.error_message && (
                        <span className="text-red-500 ml-2">— {job.error_message}</span>
                      )}
                    </div>
                  </div>
                </div>

                <div className="flex items-center gap-2 shrink-0">
                  <span className="text-[11px] font-medium px-2 py-0.5 rounded-full bg-zinc-100 dark:bg-zinc-800 text-zinc-700 dark:text-zinc-300">
                    {job.status}
                  </span>
                  {(job.status === 'QUEUED' || job.status === 'IMPORTED') && (
                    <button
                      onClick={() => cancelJob(job.id)}
                      className="text-xs px-2 py-1 rounded border border-zinc-200 dark:border-zinc-700 hover:bg-zinc-100 dark:hover:bg-zinc-800"
                    >
                      Cancel
                    </button>
                  )}
                  {(job.status === 'FAILED' || job.status === 'CANCELLED') && (
                    <button
                      onClick={() => retrySingle(job.document_id)}
                      className="text-xs px-2 py-1 rounded border border-zinc-200 dark:border-zinc-700 hover:bg-zinc-100 dark:hover:bg-zinc-800"
                    >
                      Retry
                    </button>
                  )}
                </div>
              </div>
            ))
          )}
        </div>
      </div>
    </div>
  );
};
