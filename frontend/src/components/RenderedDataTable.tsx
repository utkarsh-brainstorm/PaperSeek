import React, { useMemo, useState } from 'react';
import { ArrowDown, ArrowUp, Check, Copy, Download, ExternalLink, Search, X } from 'lucide-react';

interface RenderedDataTableProps {
  columns: string[];
  rows: unknown[][];
  truncated?: boolean;
  onExportCsv?: () => void;
  exportingCsv?: boolean;
  emptyMessage?: string;
  onOpenDocRef?: (refValue: string) => void;
}

const DOC_REF_COL_RE = /^(sequence_code|sequence id|document_id|page_id|original_filename|source file|document name)$/i;

function escapeCsvCell(val: unknown): string {
  const s = val === null || val === undefined ? '' : String(val);
  if (s.includes(',') || s.includes('"') || s.includes('\n')) {
    return `"${s.replace(/"/g, '""')}"`;
  }
  return s;
}

export const RenderedDataTable: React.FC<RenderedDataTableProps> = ({
  columns,
  rows,
  truncated = false,
  onExportCsv,
  exportingCsv = false,
  emptyMessage = 'Run extraction or query to render rows here.',
  onOpenDocRef,
}) => {
  const [rowFilter, setRowFilter] = useState('');
  const [sortColIdx, setSortColIdx] = useState<number | null>(null);
  const [sortDir, setSortDir] = useState<'ASC' | 'DESC'>('ASC');
  const [copiedCell, setCopiedCell] = useState<string | null>(null);
  const [copiedCsv, setCopiedCsv] = useState(false);

  const filteredAndSortedRows = useMemo(() => {
    const q = rowFilter.trim().toLowerCase();
    let list = rows;
    if (q) {
      list = rows.filter((row) =>
        row.some((cell) => cell !== null && cell !== undefined && String(cell).toLowerCase().includes(q))
      );
    }
    if (sortColIdx !== null && sortColIdx >= 0 && sortColIdx < columns.length) {
      const idx = sortColIdx;
      const mult = sortDir === 'ASC' ? 1 : -1;
      list = [...list].sort((a, b) => {
        const av = a[idx];
        const bv = b[idx];
        if (av === null || av === undefined) return 1 * mult;
        if (bv === null || bv === undefined) return -1 * mult;
        const an = Number(av);
        const bn = Number(bv);
        if (!Number.isNaN(an) && !Number.isNaN(bn) && av !== '' && bv !== '') {
          return (an - bn) * mult;
        }
        return String(av).localeCompare(String(bv)) * mult;
      });
    }
    return list;
  }, [rows, rowFilter, sortColIdx, sortDir, columns.length]);

  const handleSortClick = (idx: number) => {
    if (sortColIdx === idx) {
      setSortDir((prev) => (prev === 'ASC' ? 'DESC' : 'ASC'));
    } else {
      setSortColIdx(idx);
      setSortDir('ASC');
    }
  };

  const handleCopyCsv = async () => {
    const lines: string[] = [];
    if (columns.length > 0) {
      lines.push(columns.map(escapeCsvCell).join(','));
    }
    for (const r of filteredAndSortedRows) {
      lines.push(r.map(escapeCsvCell).join(','));
    }
    await navigator.clipboard.writeText(lines.join('\n'));
    setCopiedCsv(true);
    setTimeout(() => setCopiedCsv(false), 1800);
  };

  const handleCopyCell = async (rIdx: number, cIdx: number, val: unknown) => {
    const txt = val === null || val === undefined ? '' : String(val);
    if (!txt) return;
    await navigator.clipboard.writeText(txt);
    const key = `${rIdx}:${cIdx}`;
    setCopiedCell(key);
    setTimeout(() => setCopiedCell((cur) => (cur === key ? null : cur)), 1000);
  };

  return (
    <div className="rounded-xl border border-zinc-200 dark:border-zinc-800 bg-white dark:bg-zinc-900 overflow-hidden flex flex-col">
      {/* Table toolbar */}
      <div className="px-3.5 py-2.5 border-b border-zinc-200 dark:border-zinc-800 flex flex-wrap items-center justify-between gap-2 bg-zinc-50/70 dark:bg-zinc-950/60">
        <div className="flex items-center gap-3">
          <span className="text-xs font-medium text-zinc-700 dark:text-zinc-200">
            {filteredAndSortedRows.length.toLocaleString()} rows · {columns.length} cols
            {truncated ? ' (truncated)' : ''}
          </span>
          {rows.length > 0 && (
            <div className="relative">
              <Search className="w-3.5 h-3.5 text-zinc-400 absolute left-2.5 top-1/2 -translate-y-1/2 pointer-events-none" />
              <input
                type="text"
                value={rowFilter}
                onChange={(e) => setRowFilter(e.target.value)}
                placeholder="Quick filter rendered rows…"
                className="pl-8 pr-6 py-1 rounded-md border border-zinc-200 dark:border-zinc-700 bg-white dark:bg-zinc-900 text-xs w-52 focus:outline-none focus:ring-1 focus:ring-zinc-400"
              />
              {rowFilter && (
                <button
                  type="button"
                  onClick={() => setRowFilter('')}
                  className="absolute right-1.5 top-1/2 -translate-y-1/2 text-zinc-400 hover:text-zinc-700"
                >
                  <X className="w-3 h-3" />
                </button>
              )}
            </div>
          )}
        </div>

        <div className="flex items-center gap-2">
          <button
            type="button"
            disabled={columns.length === 0 || filteredAndSortedRows.length === 0}
            onClick={handleCopyCsv}
            className="inline-flex items-center gap-1.5 px-2.5 py-1.5 rounded-lg text-xs font-medium border border-zinc-200 dark:border-zinc-700 hover:bg-zinc-100 dark:hover:bg-zinc-800 disabled:opacity-40"
          >
            {copiedCsv ? <Check className="w-3.5 h-3.5 text-emerald-500" /> : <Copy className="w-3.5 h-3.5" />}
            {copiedCsv ? 'Copied CSV' : 'Copy CSV'}
          </button>
          {onExportCsv && (
            <button
              type="button"
              disabled={exportingCsv || columns.length === 0}
              onClick={onExportCsv}
              className="inline-flex items-center gap-1.5 px-3 py-1.5 rounded-lg text-xs font-medium bg-zinc-900 text-white dark:bg-zinc-100 dark:text-zinc-900 disabled:opacity-40"
            >
              <Download className="w-3.5 h-3.5" />
              {exportingCsv ? 'Exporting…' : 'Export CSV'}
            </button>
          )}
        </div>
      </div>

      {/* Table body */}
      {columns.length === 0 ? (
        <div className="p-10 text-center text-xs text-zinc-400">{emptyMessage}</div>
      ) : (
        <div className="overflow-auto max-h-[520px]">
          <table className="w-full text-xs border-collapse">
            <thead className="bg-zinc-50 dark:bg-zinc-950 sticky top-0 z-10 border-b border-zinc-200 dark:border-zinc-800">
              <tr>
                <th className="px-2.5 py-2 text-left text-[10px] font-medium text-zinc-400 w-10">#</th>
                {columns.map((col, idx) => (
                  <th
                    key={`${col}-${idx}`}
                    onClick={() => handleSortClick(idx)}
                    title={`Click to sort by ${col}`}
                    className="px-3 py-2 text-left font-semibold text-zinc-700 dark:text-zinc-200 whitespace-nowrap cursor-pointer select-none hover:bg-zinc-100 dark:hover:bg-zinc-900"
                  >
                    <span className="inline-flex items-center gap-1">
                      {col}
                      {sortColIdx === idx &&
                        (sortDir === 'ASC' ? (
                          <ArrowUp className="w-3 h-3 text-zinc-500" />
                        ) : (
                          <ArrowDown className="w-3 h-3 text-zinc-500" />
                        ))}
                    </span>
                  </th>
                ))}
              </tr>
            </thead>
            <tbody className="divide-y divide-zinc-100 dark:divide-zinc-800/80">
              {filteredAndSortedRows.length === 0 ? (
                <tr>
                  <td colSpan={columns.length + 1} className="p-8 text-center text-zinc-400">
                    No matching rows.
                  </td>
                </tr>
              ) : (
                filteredAndSortedRows.map((row, rIdx) => (
                  <tr
                    key={rIdx}
                    className="hover:bg-zinc-50/90 dark:hover:bg-zinc-800/35 transition-colors"
                  >
                    <td className="px-2.5 py-1.5 text-[10px] text-zinc-400 font-mono">{rIdx + 1}</td>
                    {row.map((cell, cIdx) => {
                      const isCopied = copiedCell === `${rIdx}:${cIdx}`;
                      const cellStr = cell === null || cell === undefined ? '' : String(cell);
                      const isDocRef = Boolean(onOpenDocRef && cellStr && DOC_REF_COL_RE.test(columns[cIdx] || ''));
                      return (
                        <td
                          key={cIdx}
                          onClick={isDocRef ? undefined : () => handleCopyCell(rIdx, cIdx, cell)}
                          title={isDocRef ? `Open "${cellStr}" in new tab` : 'Click to copy cell value'}
                          className={`px-3 py-1.5 max-w-[280px] truncate select-text ${
                            isDocRef
                              ? 'text-blue-600 dark:text-blue-400'
                              : isCopied
                                ? 'bg-emerald-50 dark:bg-emerald-950/50 text-emerald-700 dark:text-emerald-300 cursor-copy'
                                : 'text-zinc-800 dark:text-zinc-200 cursor-copy'
                          }`}
                        >
                          {cellStr === '' ? (
                            <span className="text-zinc-300 dark:text-zinc-600">—</span>
                          ) : isDocRef ? (
                            <button
                              type="button"
                              onClick={(e) => {
                                e.stopPropagation();
                                onOpenDocRef?.(cellStr);
                              }}
                              className="inline-flex items-center gap-1 hover:underline font-medium text-left max-w-full truncate"
                            >
                              <span className="truncate">{cellStr}</span>
                              <ExternalLink className="w-3 h-3 shrink-0 opacity-70" />
                            </button>
                          ) : (
                            cellStr
                          )}
                        </td>
                      );
                    })}
                  </tr>
                ))
              )}
            </tbody>
          </table>
        </div>
      )}
    </div>
  );
};
