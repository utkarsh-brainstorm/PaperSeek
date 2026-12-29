import React from 'react';
import {
  Database,
  FileSpreadsheet,
  FolderKanban,
  LayoutDashboard,
  Layers,
  ListChecks,
  Moon,
  Plus,
  Search,
  Settings,
  Sun,
} from 'lucide-react';
import type { ActiveView, Project, RecentBatch } from '../types';

interface SidebarProps {
  activeView: ActiveView;
  onNavigate: (view: ActiveView) => void;
  projects: Project[];
  recentBatches: RecentBatch[];
  selectedProjectId: string | null;
  selectedBatchId: string | null;
  onSelectProject: (projectId: string) => void;
  onSelectBatch: (projectId: string, batchId: string) => void;
  onCreateProject: () => void;
  queueCount: number;
  failedCount: number;
  theme: 'light' | 'dark';
  onToggleTheme: () => void;
}

export const Sidebar: React.FC<SidebarProps> = ({
  activeView,
  onNavigate,
  projects,
  recentBatches,
  selectedProjectId,
  selectedBatchId,
  onSelectProject,
  onSelectBatch,
  onCreateProject,
  queueCount,
  failedCount,
  theme,
  onToggleTheme,
}) => {
  const navBtn = (
    active: boolean,
    icon: React.ReactNode,
    label: string,
    onClick: () => void,
    badge?: React.ReactNode
  ) => (
    <button
      onClick={onClick}
      className={`w-full flex items-center justify-between px-2.5 py-1.5 rounded-md text-sm font-medium transition-colors ${
        active
          ? 'bg-zinc-200/80 text-zinc-950 dark:bg-zinc-800 dark:text-zinc-50'
          : 'text-zinc-600 hover:bg-zinc-100 hover:text-zinc-900 dark:text-zinc-400 dark:hover:bg-zinc-800/60 dark:hover:text-zinc-100'
      }`}
    >
      <span className="flex items-center gap-2.5 truncate">
        {icon}
        <span className="truncate">{label}</span>
      </span>
      {badge}
    </button>
  );

  return (
    <aside className="w-64 shrink-0 border-r border-zinc-200 bg-zinc-50/80 dark:border-zinc-800 dark:bg-zinc-900/60 flex flex-col h-full select-none">
      {/* Brand */}
      <div className="h-14 px-4 flex items-center justify-between border-b border-zinc-200/80 dark:border-zinc-800/80">
        <div className="flex items-center gap-2.5">
          <img
            src="/paperseek-logo.svg"
            alt="PaperSeek"
            className="w-7 h-7 rounded-lg shadow-xs shrink-0"
          />
          <div>
            <div className="text-sm font-semibold tracking-tight text-zinc-900 dark:text-zinc-100 leading-none">
              PaperSeek
            </div>
            <div className="text-[11px] text-zinc-500 dark:text-zinc-400 mt-0.5">
              Local Document Engine
            </div>
          </div>
        </div>
        <button
          onClick={onToggleTheme}
          title={theme === 'dark' ? 'Switch to light theme' : 'Switch to dark theme'}
          className="p-1.5 rounded-md text-zinc-500 hover:text-zinc-900 hover:bg-zinc-200/60 dark:text-zinc-400 dark:hover:text-zinc-100 dark:hover:bg-zinc-800 transition-colors"
        >
          {theme === 'dark' ? <Sun className="w-4 h-4" /> : <Moon className="w-4 h-4" />}
        </button>
      </div>

      {/* Primary Nav */}
      <div className="p-2.5 space-y-1">
        {navBtn(
          activeView === 'search',
          <Search className="w-4 h-4 shrink-0" />,
          'Search',
          () => onNavigate('search'),
          <kbd className="text-[10px] font-mono px-1.5 py-0.5 rounded bg-zinc-200/80 text-zinc-600 dark:bg-zinc-800 dark:text-zinc-400">
            Ctrl+K
          </kbd>
        )}
        {navBtn(
          activeView === 'dashboard',
          <LayoutDashboard className="w-4 h-4 shrink-0" />,
          'Dashboard',
          () => onNavigate('dashboard')
        )}
        {navBtn(
          activeView === 'queue',
          <ListChecks className="w-4 h-4 shrink-0" />,
          'Processing Queue',
          () => onNavigate('queue'),
          queueCount > 0 ? (
            <span className="text-[11px] font-medium px-1.5 py-0.2 rounded-full bg-blue-100 text-blue-700 dark:bg-blue-950 dark:text-blue-300">
              {queueCount}
            </span>
          ) : failedCount > 0 ? (
            <span className="text-[11px] font-medium px-1.5 py-0.2 rounded-full bg-red-100 text-red-700 dark:bg-red-950 dark:text-red-300">
              {failedCount}
            </span>
          ) : null
        )}
        {navBtn(
          activeView === 'extract',
          <FileSpreadsheet className="w-4 h-4 shrink-0" />,
          'Data Extraction',
          () => onNavigate('extract')
        )}
        {navBtn(
          activeView === 'advanced',
          <Database className="w-4 h-4 shrink-0" />,
          'Advanced Mode',
          () => onNavigate('advanced')
        )}
      </div>

      {/* Projects */}
      <div className="px-2.5 pt-2 flex-1 overflow-y-auto space-y-5">
        <div>
          <div className="px-2 mb-1.5 flex items-center justify-between">
            <span className="text-[11px] font-semibold uppercase tracking-wider text-zinc-400 dark:text-zinc-500">
              Projects
            </span>
            <button
              onClick={onCreateProject}
              title="New project"
              className="p-0.5 rounded text-zinc-500 hover:text-zinc-900 hover:bg-zinc-200/70 dark:text-zinc-400 dark:hover:text-zinc-100 dark:hover:bg-zinc-800"
            >
              <Plus className="w-3.5 h-3.5" />
            </button>
          </div>
          <div className="space-y-0.5">
            {projects.length === 0 ? (
              <div className="px-2.5 py-2 text-xs text-zinc-400 dark:text-zinc-500">
                No projects yet
              </div>
            ) : (
              projects.map((p) =>
                navBtn(
                  activeView === 'project' && selectedProjectId === p.id,
                  <FolderKanban className="w-4 h-4 shrink-0" />,
                  p.name,
                  () => onSelectProject(p.id),
                  <span className="text-[11px] text-zinc-400 dark:text-zinc-500 tabular-nums">
                    {p.document_count}
                  </span>
                )
              )
            )}
          </div>
        </div>

        {/* Recent Batches */}
        {recentBatches.length > 0 && (
          <div>
            <div className="px-2 mb-1.5">
              <span className="text-[11px] font-semibold uppercase tracking-wider text-zinc-400 dark:text-zinc-500">
                Recent Batches
              </span>
            </div>
            <div className="space-y-0.5">
              {recentBatches.slice(0, 6).map((b) => (
                <button
                  key={b.id}
                  onClick={() => onSelectBatch(b.project_id, b.id)}
                  className={`w-full flex items-center justify-between px-2.5 py-1.5 rounded-md text-xs transition-colors ${
                    activeView === 'batch' && selectedBatchId === b.id
                      ? 'bg-zinc-200/80 text-zinc-950 font-medium dark:bg-zinc-800 dark:text-zinc-50'
                      : 'text-zinc-600 hover:bg-zinc-100 hover:text-zinc-900 dark:text-zinc-400 dark:hover:bg-zinc-800/60 dark:hover:text-zinc-100'
                  }`}
                >
                  <span className="flex items-center gap-2 truncate">
                    <Layers className="w-3.5 h-3.5 shrink-0 text-zinc-400" />
                    <span className="truncate">{b.name}</span>
                  </span>
                  <span className="text-[10px] text-zinc-400 dark:text-zinc-500 shrink-0 ml-1">
                    {b.page_count}p
                  </span>
                </button>
              ))}
            </div>
          </div>
        )}
      </div>

      {/* Footer Settings */}
      <div className="p-2.5 border-t border-zinc-200/80 dark:border-zinc-800/80">
        {navBtn(
          activeView === 'settings',
          <Settings className="w-4 h-4 shrink-0" />,
          'Settings & Backup',
          () => onNavigate('settings')
        )}
      </div>
    </aside>
  );
};
