import React, { useCallback, useEffect, useRef, useState } from 'react';
import { X } from 'lucide-react';
import { AdvancedView } from './components/AdvancedView';
import { ClustersView } from './components/ClustersView';
import { DashboardView } from './components/DashboardView';
import { DataExtractionView } from './components/DataExtractionView';
import { DocumentPreviewModal } from './components/DocumentPreviewModal';
import { ProjectBatchView } from './components/ProjectBatchView';
import { QueueView } from './components/QueueView';
import { SearchWorkspace } from './components/SearchWorkspace';
import { SettingsView } from './components/SettingsView';
import { Sidebar } from './components/Sidebar';
import { WorkspaceTabBar } from './components/WorkspaceTabBar';
import { api } from './services/api';
import type {
  ActiveView,
  Batch,
  DashboardData,
  DocumentItem,
  Project,
  RecentBatch,
  WorkspaceTab,
} from './types';

const VIEW_LABELS: Record<ActiveView, string> = {
  search: 'Search',
  dashboard: 'Dashboard',
  project: 'Project',
  batch: 'Batch',
  clusters: 'Clusters',
  queue: 'Queue',
  extract: 'Data Extraction',
  advanced: 'Advanced Mode',
  docview: 'Document',
  settings: 'Settings',
};

function makeTab(view: ActiveView = 'search', title?: string): WorkspaceTab {
  return {
    id: `tab_${Date.now().toString(36)}_${Math.random().toString(36).slice(2, 6)}`,
    title: title || VIEW_LABELS[view] || 'Search',
    activeView: view,
    selectedProjectId: null,
    selectedBatchId: null,
    searchScopeProjectId: null,
    searchScopeBatchId: null,
    clusterFocus: null,
  };
}

function getWindowId(): string {
  const sp = new URLSearchParams(window.location.search);
  return sp.get('window_id') || 'main';
}

export function App() {
  const windowId = useRef(getWindowId()).current;
  const storageKey = `paperseek_window_tabs_${windowId}`;

  const [tabs, setTabs] = useState<WorkspaceTab[]>(() => {
    const sp = new URLSearchParams(window.location.search);
    const paramView = sp.get('view') as ActiveView | null;
    if (paramView && paramView in VIEW_LABELS) {
      return [makeTab(paramView)];
    }
    try {
      const saved = sessionStorage.getItem(storageKey);
      if (saved) {
        const parsed = JSON.parse(saved);
        if (Array.isArray(parsed) && parsed.length > 0) return parsed;
      }
    } catch {
      // ignore invalid session cache
    }
    return [makeTab('search', 'Search 1')];
  });

  const [activeTabId, setActiveTabId] = useState<string>(() => tabs[0]?.id || '');

  const [theme, setTheme] = useState<'light' | 'dark'>(() => {
    return (localStorage.getItem('paperseek_theme') as 'light' | 'dark') || 'light';
  });

  const [projects, setProjects] = useState<Project[]>([]);
  const [recentBatches, setRecentBatches] = useState<RecentBatch[]>([]);
  const [batchesByProject, setBatchesByProject] = useState<Record<string, Batch[]>>({});
  const [docsByBatch, setDocsByBatch] = useState<Record<string, DocumentItem[]>>({});
  const [dashboardData, setDashboardData] = useState<DashboardData | null>(null);

  const [queueCount, setQueueCount] = useState(0);
  const [failedCount, setFailedCount] = useState(0);

  const [previewDoc, setPreviewDoc] = useState<{
    documentId: string;
    pageNumber: number;
    query: string;
  } | null>(null);

  const [showNewProjectModal, setShowNewProjectModal] = useState(false);
  const [newProjName, setNewProjName] = useState('');
  const [newProjDesc, setNewProjDesc] = useState('');

  const searchInputRef = useRef<HTMLInputElement>(null);
  const bgSearchInputRef = useRef<HTMLInputElement>(null);

  const activeTab = tabs.find((t) => t.id === activeTabId) || tabs[0];

  // Persist open tabs per independent window in sessionStorage
  useEffect(() => {
    try {
      sessionStorage.setItem(storageKey, JSON.stringify(tabs));
    } catch {
      // ignore quota error
    }
  }, [tabs, storageKey]);

  const patchActiveTab = useCallback(
    (updater: (tab: WorkspaceTab) => WorkspaceTab) => {
      setTabs((prev) =>
        prev.map((t) => (t.id === (activeTab?.id || activeTabId) ? updater(t) : t))
      );
    },
    [activeTab?.id, activeTabId]
  );

  // Sync dark mode class
  useEffect(() => {
    const root = document.documentElement;
    if (theme === 'dark') root.classList.add('dark');
    else root.classList.remove('dark');
    localStorage.setItem('paperseek_theme', theme);
  }, [theme]);

  const loadCoreData = useCallback(async () => {
    try {
      const [projs, recent, dash] = await Promise.all([
        api.listProjects(),
        api.listRecentBatches(),
        api.getDashboard(),
      ]);
      setProjects(projs);
      setRecentBatches(recent);
      setDashboardData(dash);
      setQueueCount(dash.queued_jobs + dash.processing_jobs);
      setFailedCount(dash.failed_documents);
    } catch (err) {
      console.error('Failed to load workspace data', err);
    }
  }, []);

  const loadProjectBatches = useCallback(async (projectId: string) => {
    try {
      const batches = await api.listBatches(projectId);
      setBatchesByProject((prev) => ({ ...prev, [projectId]: batches }));
    } catch (err) {
      console.error(err);
    }
  }, []);

  const loadBatchDocs = useCallback(async (batchId: string) => {
    try {
      const docs = await api.listBatchDocuments(batchId);
      setDocsByBatch((prev) => ({ ...prev, [batchId]: docs }));
    } catch (err) {
      console.error(err);
    }
  }, []);

  useEffect(() => {
    loadCoreData();
    api
      .getSettings()
      .then((s) => {
        if (s.theme === 'dark' || s.theme === 'light') {
          setTheme(s.theme);
        }
      })
      .catch(() => {});
  }, [loadCoreData]);

  useEffect(() => {
    projects.forEach((p) => {
      if (!batchesByProject[p.id]) {
        loadProjectBatches(p.id);
      }
    });
  }, [projects, batchesByProject, loadProjectBatches]);

  useEffect(() => {
    if (activeTab?.selectedProjectId) loadProjectBatches(activeTab.selectedProjectId);
  }, [activeTab?.selectedProjectId, loadProjectBatches]);

  useEffect(() => {
    if (activeTab?.selectedBatchId) loadBatchDocs(activeTab.selectedBatchId);
  }, [activeTab?.selectedBatchId, loadBatchDocs]);

  // Background polling while jobs are queued/processing
  useEffect(() => {
    const intervalMs = queueCount > 0 ? 2500 : 8000;
    const id = window.setInterval(async () => {
      try {
        const st = await api.getProcessingStatus();
        const active = st.queued_count + st.processing_count;
        setQueueCount(active);
        setFailedCount(st.failed_count);
        if (active > 0 || queueCount > 0) {
          loadCoreData();
          if (activeTab?.selectedProjectId) loadProjectBatches(activeTab.selectedProjectId);
          if (activeTab?.selectedBatchId) loadBatchDocs(activeTab.selectedBatchId);
        }
      } catch {
        // ignore transient poll error
      }
    }, intervalMs);
    return () => window.clearInterval(id);
  }, [
    queueCount,
    activeTab?.selectedProjectId,
    activeTab?.selectedBatchId,
    loadCoreData,
    loadProjectBatches,
    loadBatchDocs,
  ]);

  // Global keyboard shortcuts
  useEffect(() => {
    const onKeyDown = (e: KeyboardEvent) => {
      if ((e.ctrlKey || e.metaKey) && e.key.toLowerCase() === 'k') {
        e.preventDefault();
        setPreviewDoc(null);
        patchActiveTab((t) => ({ ...t, activeView: 'search', title: 'Search' }));
        setTimeout(() => searchInputRef.current?.focus(), 30);
      } else if ((e.ctrlKey || e.metaKey) && e.key.toLowerCase() === 'o') {
        if (activeTab?.activeView === 'batch' && activeTab?.selectedBatchId) {
          e.preventDefault();
          const input = document.querySelector<HTMLInputElement>('input[type="file"]');
          input?.click();
        }
      } else if (e.key === 'Escape') {
        if (showNewProjectModal) setShowNewProjectModal(false);
      }
    };
    window.addEventListener('keydown', onKeyDown);
    return () => window.removeEventListener('keydown', onKeyDown);
  }, [activeTab?.activeView, activeTab?.selectedBatchId, showNewProjectModal, patchActiveTab]);

  const handleToggleTheme = () => {
    const next = theme === 'light' ? 'dark' : 'light';
    setTheme(next);
    api.updateSettings({ theme: next }).catch(() => {});
  };

  const handleCreateProjectSubmit = async (e: React.FormEvent) => {
    e.preventDefault();
    if (!newProjName.trim()) return;
    const created = await api.createProject(newProjName.trim(), newProjDesc.trim());
    setNewProjName('');
    setNewProjDesc('');
    setShowNewProjectModal(false);
    await loadCoreData();
    patchActiveTab((t) => ({
      ...t,
      selectedProjectId: created.id,
      selectedBatchId: null,
      activeView: 'project',
      title: created.name,
    }));
  };

  const handleSelectProject = (projectId: string) => {
    const proj = projects.find((p) => p.id === projectId);
    patchActiveTab((t) => ({
      ...t,
      selectedProjectId: projectId,
      selectedBatchId: null,
      activeView: 'project',
      title: proj?.name || 'Project',
    }));
    loadProjectBatches(projectId);
  };

  const handleSelectBatch = (projectId: string, batchId: string) => {
    const batch = (batchesByProject[projectId] || []).find((b) => b.id === batchId);
    patchActiveTab((t) => ({
      ...t,
      selectedProjectId: projectId,
      selectedBatchId: batchId,
      activeView: 'batch',
      title: batch?.name || 'Batch',
    }));
    loadProjectBatches(projectId);
    loadBatchDocs(batchId);
  };

  const refreshAllCurrent = async () => {
    await loadCoreData();
    if (activeTab?.selectedProjectId) await loadProjectBatches(activeTab.selectedProjectId);
    if (activeTab?.selectedBatchId) await loadBatchDocs(activeTab.selectedBatchId);
  };

  const handleOpenDocRefInNewTab = useCallback(
    async (refValue: string) => {
      try {
        const res = await api.resolveDocumentReference(refValue);
        if (!res.found || !res.document_id) {
          return;
        }
        const nt = makeTab('docview', res.title || refValue);
        nt.docTarget = {
          documentId: res.document_id,
          pageNumber: res.page_number || 1,
          title: res.title,
        };
        setTabs((prev) => [...prev, nt]);
        setActiveTabId(nt.id);
      } catch (err) {
        console.error('Failed to resolve document reference', err);
      }
    },
    []
  );

  const handleOpenNewWindow = async (tabToClone?: WorkspaceTab) => {
    const newWid = `win_${Date.now().toString(36)}_${Math.random().toString(36).slice(2, 5)}`;
    const view = tabToClone?.activeView || 'search';
    const title = `PaperSeek — ${tabToClone?.title || VIEW_LABELS[view] || 'Window'}`;

    if (tabToClone) {
      try {
        sessionStorage.setItem(
          `paperseek_window_tabs_${newWid}`,
          JSON.stringify([{ ...tabToClone, id: `tab_${newWid}` }])
        );
      } catch {
        // ignore
      }
    }

    if (window.pywebview?.api?.open_new_window) {
      const ok = await window.pywebview.api.open_new_window(newWid, title, view);
      if (ok) return;
    }
    const url = `${window.location.origin}/?window_id=${encodeURIComponent(newWid)}&view=${encodeURIComponent(view)}`;
    window.open(url, '_blank', 'noopener,noreferrer,width=1320,height=860');
  };

  return (
    <div className="h-screen w-screen overflow-hidden flex bg-zinc-50 text-zinc-900 dark:bg-zinc-950 dark:text-zinc-100">
      <Sidebar
        activeView={activeTab?.activeView || 'search'}
        onNavigate={(v) => {
          patchActiveTab((t) => ({ ...t, activeView: v, title: VIEW_LABELS[v] || t.title }));
          if (v === 'search') {
            setTimeout(() => searchInputRef.current?.focus(), 30);
          }
        }}
        projects={projects}
        recentBatches={recentBatches}
        selectedProjectId={activeTab?.selectedProjectId || null}
        selectedBatchId={activeTab?.selectedBatchId || null}
        onSelectProject={handleSelectProject}
        onSelectBatch={handleSelectBatch}
        onCreateProject={() => setShowNewProjectModal(true)}
        queueCount={queueCount}
        failedCount={failedCount}
        theme={theme}
        onToggleTheme={handleToggleTheme}
      />

      <main className="flex-1 flex flex-col min-w-0 h-full overflow-hidden">
        <WorkspaceTabBar
          tabs={tabs}
          activeTabId={activeTab?.id || activeTabId}
          onSelectTab={(id) => setActiveTabId(id)}
          onCreateTab={() => {
            const nt = makeTab('search', `Tab ${tabs.length + 1}`);
            setTabs((prev) => [...prev, nt]);
            setActiveTabId(nt.id);
          }}
          onCloseTab={(id) => {
            setTabs((prev) => {
              if (prev.length <= 1) return prev;
              const idx = prev.findIndex((t) => t.id === id);
              const next = prev.filter((t) => t.id !== id);
              if (id === (activeTab?.id || activeTabId)) {
                const pick = next[Math.max(0, idx - 1)] || next[0];
                setActiveTabId(pick.id);
              }
              return next;
            });
          }}
          onRenameTab={(id, title) =>
            setTabs((prev) => prev.map((t) => (t.id === id ? { ...t, title } : t)))
          }
          onOpenNewWindow={handleOpenNewWindow}
        />

        {/* Render each tab container independently so switching tabs preserves state without conflict */}
        {tabs.map((tab) => {
          const isCurrent = tab.id === (activeTab?.id || activeTabId);
          const tabProject = projects.find((p) => p.id === tab.selectedProjectId) || null;
          const tabBatches = tab.selectedProjectId ? batchesByProject[tab.selectedProjectId] || [] : [];
          const tabBatch = tabBatches.find((b) => b.id === tab.selectedBatchId) || null;
          const tabDocs = tab.selectedBatchId ? docsByBatch[tab.selectedBatchId] || [] : [];

          return (
            <div
              key={tab.id}
              className={
                isCurrent
                  ? 'flex-1 flex flex-col min-h-0 overflow-hidden'
                  : 'hidden'
              }
            >
              {tab.activeView === 'search' && (
                <SearchWorkspace
                  projects={projects}
                  batchesByProject={batchesByProject}
                  initialProjectId={tab.searchScopeProjectId}
                  initialBatchId={tab.searchScopeBatchId}
                  searchInputRef={isCurrent ? searchInputRef : bgSearchInputRef}
                  onOpenResult={(documentId, pageNumber, query) =>
                    setPreviewDoc({ documentId, pageNumber, query })
                  }
                  onOpenCluster={(projectId, target) => {
                    loadProjectBatches(projectId);
                    setTabs((prev) =>
                      prev.map((t) =>
                        t.id === tab.id
                          ? {
                              ...t,
                              selectedProjectId: projectId,
                              selectedBatchId: null,
                              clusterFocus: target,
                              activeView: 'clusters',
                              title: 'Clusters',
                            }
                          : t
                      )
                    );
                  }}
                />
              )}

              {tab.activeView === 'dashboard' && (
                <DashboardView
                  data={dashboardData}
                  onCreateProject={() => setShowNewProjectModal(true)}
                  onOpenProject={handleSelectProject}
                  onOpenSearch={() => {
                    patchActiveTab((t) => ({ ...t, activeView: 'search', title: 'Search' }));
                    setTimeout(() => searchInputRef.current?.focus(), 30);
                  }}
                  onOpenDocument={(documentId) =>
                    setPreviewDoc({ documentId, pageNumber: 1, query: '' })
                  }
                />
              )}

              {(tab.activeView === 'project' || tab.activeView === 'batch') && tabProject && (
                <ProjectBatchView
                  mode={tab.activeView}
                  project={tabProject}
                  batches={tabBatches}
                  selectedBatch={tabBatch}
                  documents={tabDocs}
                  onBackToDashboard={() =>
                    patchActiveTab((t) => ({ ...t, activeView: 'dashboard', title: 'Dashboard' }))
                  }
                  onSelectBatch={(bid) => handleSelectBatch(tabProject.id, bid)}
                  onBackToProject={() =>
                    patchActiveTab((t) => ({
                      ...t,
                      selectedBatchId: null,
                      activeView: 'project',
                      title: tabProject.name,
                    }))
                  }
                  onOpenClusters={() =>
                    patchActiveTab((t) => ({
                      ...t,
                      clusterFocus: null,
                      activeView: 'clusters',
                      title: `${tabProject.name} Clusters`,
                    }))
                  }
                  onSearchScope={(pid, bid) => {
                    patchActiveTab((t) => ({
                      ...t,
                      searchScopeProjectId: pid,
                      searchScopeBatchId: bid || null,
                      activeView: 'search',
                      title: 'Search',
                    }));
                    setTimeout(() => searchInputRef.current?.focus(), 30);
                  }}
                  onOpenDocument={(documentId) =>
                    setPreviewDoc({ documentId, pageNumber: 1, query: '' })
                  }
                  onRefresh={refreshAllCurrent}
                  onProjectDeleted={() => {
                    patchActiveTab((t) => ({
                      ...t,
                      selectedProjectId: null,
                      selectedBatchId: null,
                      activeView: 'dashboard',
                      title: 'Dashboard',
                    }));
                    loadCoreData();
                  }}
                  onBatchDeleted={() => {
                    patchActiveTab((t) => ({
                      ...t,
                      selectedBatchId: null,
                      activeView: 'project',
                      title: tabProject.name,
                    }));
                    refreshAllCurrent();
                  }}
                />
              )}

              {tab.activeView === 'clusters' && tabProject && (
                <ClustersView
                  project={tabProject}
                  initialTab={tab.clusterFocus?.tab}
                  focusClusterId={tab.clusterFocus?.clusterId || null}
                  focusDocType={tab.clusterFocus?.docType || null}
                  initialSearchQuery={tab.clusterFocus?.query || ''}
                  onBackToProject={() =>
                    patchActiveTab((t) => ({
                      ...t,
                      activeView: 'project',
                      title: tabProject.name,
                    }))
                  }
                  onOpenPage={(documentId, pageNumber) =>
                    setPreviewDoc({ documentId, pageNumber, query: '' })
                  }
                />
              )}

              {tab.activeView === 'queue' && (
                <QueueView
                  onOpenDocument={(documentId) =>
                    setPreviewDoc({ documentId, pageNumber: 1, query: '' })
                  }
                />
              )}

              {tab.activeView === 'extract' && (
                <DataExtractionView onOpenDocRef={handleOpenDocRefInNewTab} />
              )}

              {tab.activeView === 'advanced' && (
                <AdvancedView projects={projects} onOpenDocRef={handleOpenDocRefInNewTab} />
              )}

              {tab.activeView === 'docview' && tab.docTarget && (
                <DocumentPreviewModal
                  embedded
                  documentId={tab.docTarget.documentId}
                  initialPage={tab.docTarget.pageNumber}
                  onClose={() => {
                    setTabs((prev) => {
                      if (prev.length <= 1) {
                        return prev.map((t) =>
                          t.id === tab.id ? { ...t, activeView: 'search', title: 'Search', docTarget: null } : t
                        );
                      }
                      const idx = prev.findIndex((t) => t.id === tab.id);
                      const next = prev.filter((t) => t.id !== tab.id);
                      if (tab.id === (activeTab?.id || activeTabId)) {
                        const pick = next[Math.max(0, idx - 1)] || next[0];
                        setActiveTabId(pick.id);
                      }
                      return next;
                    });
                  }}
                  onChanged={refreshAllCurrent}
                  onOpenCluster={(projectId, target) => {
                    loadProjectBatches(projectId);
                    patchActiveTab((t) => ({
                      ...t,
                      selectedProjectId: projectId,
                      selectedBatchId: null,
                      clusterFocus: target,
                      activeView: 'clusters',
                      title: 'Clusters',
                    }));
                  }}
                />
              )}

              {tab.activeView === 'settings' && <SettingsView onThemeChange={setTheme} />}
            </div>
          );
        })}
      </main>

      {/* Document Preview Modal */}
      {previewDoc && (
        <DocumentPreviewModal
          documentId={previewDoc.documentId}
          initialPage={previewDoc.pageNumber}
          highlightQuery={previewDoc.query}
          onClose={() => setPreviewDoc(null)}
          onChanged={refreshAllCurrent}
          onOpenCluster={(projectId, target) => {
            loadProjectBatches(projectId);
            patchActiveTab((t) => ({
              ...t,
              selectedProjectId: projectId,
              selectedBatchId: null,
              clusterFocus: target,
              activeView: 'clusters',
              title: 'Clusters',
            }));
          }}
        />
      )}

      {/* New Project Modal */}
      {showNewProjectModal && (
        <div className="fixed inset-0 z-50 bg-black/50 backdrop-blur-xs flex items-center justify-center p-4">
          <form
            onSubmit={handleCreateProjectSubmit}
            className="w-full max-w-md rounded-2xl border border-zinc-200 dark:border-zinc-800 bg-white dark:bg-zinc-900 p-5 shadow-xl space-y-4"
          >
            <div className="flex items-center justify-between">
              <h2 className="text-base font-semibold">Create New Project</h2>
              <button
                type="button"
                onClick={() => setShowNewProjectModal(false)}
                className="p-1 rounded text-zinc-400 hover:text-zinc-700"
              >
                <X className="w-4 h-4" />
              </button>
            </div>
            <div className="space-y-3 text-xs">
              <div>
                <label className="block font-medium text-zinc-700 dark:text-zinc-300 mb-1">
                  Project Name
                </label>
                <input
                  type="text"
                  required
                  autoFocus
                  value={newProjName}
                  onChange={(e) => setNewProjName(e.target.value)}
                  placeholder="e.g. Student Records 2026"
                  className="w-full px-3 py-2 rounded-lg border border-zinc-300 dark:border-zinc-700 bg-zinc-50 dark:bg-zinc-950 text-sm"
                />
              </div>
              <div>
                <label className="block font-medium text-zinc-700 dark:text-zinc-300 mb-1">
                  Description (Optional)
                </label>
                <input
                  type="text"
                  value={newProjDesc}
                  onChange={(e) => setNewProjDesc(e.target.value)}
                  placeholder="Admission forms, birth certificates, TCs..."
                  className="w-full px-3 py-2 rounded-lg border border-zinc-300 dark:border-zinc-700 bg-zinc-50 dark:bg-zinc-950 text-sm"
                />
              </div>
            </div>
            <div className="flex justify-end gap-2 pt-1">
              <button
                type="button"
                onClick={() => setShowNewProjectModal(false)}
                className="px-3.5 py-2 rounded-lg text-xs border border-zinc-200 dark:border-zinc-700"
              >
                Cancel
              </button>
              <button
                type="submit"
                className="px-4 py-2 rounded-lg text-xs font-medium bg-zinc-900 text-white dark:bg-zinc-100 dark:text-zinc-900"
              >
                Create Project
              </button>
            </div>
          </form>
        </div>
      )}
    </div>
  );
}

export default App;
