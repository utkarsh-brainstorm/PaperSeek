import React, { useState } from 'react';
import { ExternalLink, Plus, X } from 'lucide-react';
import type { WorkspaceTab } from '../types';

interface WorkspaceTabBarProps {
  tabs: WorkspaceTab[];
  activeTabId: string;
  onSelectTab: (tabId: string) => void;
  onCreateTab: () => void;
  onCloseTab: (tabId: string) => void;
  onRenameTab: (tabId: string, title: string) => void;
  onOpenNewWindow: (tabToClone?: WorkspaceTab) => void;
}

export const WorkspaceTabBar: React.FC<WorkspaceTabBarProps> = ({
  tabs,
  activeTabId,
  onSelectTab,
  onCreateTab,
  onCloseTab,
  onRenameTab,
  onOpenNewWindow,
}) => {
  const [editingId, setEditingId] = useState<string | null>(null);
  const [draftTitle, setDraftTitle] = useState('');

  const commitRename = () => {
    if (editingId && draftTitle.trim()) {
      onRenameTab(editingId, draftTitle.trim());
    }
    setEditingId(null);
  };

  return (
    <div className="h-10 shrink-0 px-3 border-b border-zinc-200 dark:border-zinc-800 bg-zinc-100/70 dark:bg-zinc-900/90 flex items-center gap-1.5 overflow-x-auto select-none">
      {tabs.map((tab) => {
        const isActive = tab.id === activeTabId;
        const isEditing = editingId === tab.id;
        return (
          <div
            key={tab.id}
            onClick={() => onSelectTab(tab.id)}
            onDoubleClick={() => {
              setEditingId(tab.id);
              setDraftTitle(tab.title);
            }}
            title="Click to switch tab · Double-click to rename"
            className={`group flex items-center gap-1.5 px-2.5 py-1 rounded-lg text-xs border cursor-pointer max-w-[200px] shrink-0 transition-colors ${
              isActive
                ? 'bg-white dark:bg-zinc-950 border-zinc-300 dark:border-zinc-700 text-zinc-900 dark:text-zinc-100 font-medium shadow-2xs'
                : 'bg-transparent border-transparent text-zinc-500 hover:bg-zinc-200/70 dark:text-zinc-400 dark:hover:bg-zinc-800/70'
            }`}
          >
            {isEditing ? (
              <input
                type="text"
                autoFocus
                value={draftTitle}
                onClick={(e) => e.stopPropagation()}
                onChange={(e) => setDraftTitle(e.target.value)}
                onBlur={commitRename}
                onKeyDown={(e) => {
                  if (e.key === 'Enter') commitRename();
                  if (e.key === 'Escape') setEditingId(null);
                }}
                className="w-28 bg-zinc-100 dark:bg-zinc-800 px-1 rounded text-xs outline-none"
              />
            ) : (
              <span className="truncate">{tab.title}</span>
            )}

            <button
              type="button"
              onClick={(e) => {
                e.stopPropagation();
                onOpenNewWindow(tab);
              }}
              title="Open this tab in an independent window"
              className="opacity-0 group-hover:opacity-100 p-0.5 rounded text-zinc-400 hover:text-zinc-800 dark:hover:text-zinc-200 transition-opacity"
            >
              <ExternalLink className="w-3 h-3" />
            </button>

            {tabs.length > 1 && (
              <button
                type="button"
                onClick={(e) => {
                  e.stopPropagation();
                  onCloseTab(tab.id);
                }}
                title="Close tab"
                className="p-0.5 rounded text-zinc-400 hover:text-red-600 dark:hover:text-red-400"
              >
                <X className="w-3 h-3" />
              </button>
            )}
          </div>
        );
      })}

      <button
        type="button"
        onClick={onCreateTab}
        title="Open new workspace tab"
        className="inline-flex items-center gap-1 px-2 py-1 rounded-lg text-xs text-zinc-600 dark:text-zinc-300 hover:bg-zinc-200/80 dark:hover:bg-zinc-800 shrink-0"
      >
        <Plus className="w-3.5 h-3.5" />
        New Tab
      </button>

      <div className="ml-auto flex items-center gap-1 shrink-0">
        <button
          type="button"
          onClick={() => onOpenNewWindow(tabs.find((t) => t.id === activeTabId))}
          title="Open independent PaperSeek window"
          className="inline-flex items-center gap-1.5 px-2.5 py-1 rounded-lg text-[11px] font-medium border border-zinc-200 dark:border-zinc-700 bg-white dark:bg-zinc-950 text-zinc-700 dark:text-zinc-200 hover:bg-zinc-50 dark:hover:bg-zinc-800"
        >
          <ExternalLink className="w-3 h-3" />
          New Window
        </button>
      </div>
    </div>
  );
};
