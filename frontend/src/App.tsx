import React, { useCallback, useEffect, useRef, useState } from 'react';
import { X } from 'lucide-react';
import { AdvancedView } from './components/AdvancedView';
import { ClustersView } from './components/ClustersView';
import { DashboardView } from './components/DashboardView';
import { DocumentPreviewModal } from './components/DocumentPreviewModal';
import { ProjectBatchView } from './components/ProjectBatchView';
import { QueueView } from './components/QueueView';
import { SearchWorkspace } from './components/SearchWorkspace';
import { SettingsView } from './components/SettingsView';
import { Sidebar } from './components/Sidebar';
import { api } from './services/api';
import type {
  ActiveView,
  Batch,
  DashboardData,
  DocumentItem,
  Project,
  RecentBatch,
} from './types';

export function App() {
  const [activeView, setActiveView] = useState<ActiveView>('search');
  const [theme, setTheme] = useState<'light' | 'dark'>(() => {
    return (localStorage.getItem('paperseek_theme') as 'light' | 'dark') || 'light';
  });

  const [projects, setProjects] = useState<Project[]>([]);
  const [recentBatches, setRecentBatches] = useState<RecentBatch[]>([]);
  const [batchesByProject, setBatchesByProject] = useState<Record<string, Batch[]>>({});
  const [dashboardData, setDashboardData] = useState<DashboardData | null>(null);

  const [selectedProjectId, setSelectedProjectId] = useState<string | null>(null);
  const [selectedBatchId, setSelectedBatchId] = useState<string | null>(null);
  const [batchDocuments, setBatchDocuments] = useState<DocumentItem[]>([]);

  const [searchScopeProjectId, setSearchScopeProjectId] = useState<string | null>(null);
  const [searchScopeBatchId, setSearchScopeBatchId] = useState<string | null>(null);
  const [clusterFocus, setClusterFocus] = useState<{
    tab: 'students' | 'types';
    clusterId?: string | null;
    docType?: string | null;
    query?: string;
  } | null>(null);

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

  const searchInputRef = useRef<HTMLInputElement | null>(null);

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
      setBatchDocuments(docs);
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

  // Load batches when a project is selected or search scope needs them
  useEffect(() => {
    projects.forEach((p) => {
      if (!batchesByProject[p.id]) {
        loadProjectBatches(p.id);
      }
    });
  }, [projects, batchesByProject, loadProjectBatches]);

  useEffect(() => {
    if (selectedProjectId) loadProjectBatches(selectedProjectId);
  }, [selectedProjectId, loadProjectBatches]);

  useEffect(() => {
    if (selectedBatchId) loadBatchDocs(selectedBatchId);
  }, [selectedBatchId, loadBatchDocs]);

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
          if (selectedProjectId) loadProjectBatches(selectedProjectId);
          if (selectedBatchId) loadBatchDocs(selectedBatchId);
        }
      } catch {
        // ignore transient poll error
      }
    }, intervalMs);
    return () => window.clearInterval(id);
  }, [queueCount, selectedProjectId, selectedBatchId, loadCoreData, loadProjectBatches, loadBatchDocs]);

  // Global keyboard shortcuts
  useEffect(() => {
    const onKeyDown = (e: KeyboardEvent) => {
      if ((e.ctrlKey || e.metaKey) && e.key.toLowerCase() === 'k') {
        e.preventDefault();
        setPreviewDoc(null);
        setActiveView('search');
        setTimeout(() => searchInputRef.current?.focus(), 30);
      } else if ((e.ctrlKey || e.metaKey) && e.key.toLowerCase() === 'o') {
        if (activeView === 'batch' && selectedBatchId) {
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
  }, [activeView, selectedBatchId, showNewProjectModal]);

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
    setSelectedProjectId(created.id);
    setSelectedBatchId(null);
    setActiveView('project');
  };

  const handleSelectProject = (projectId: string) => {
    setSelectedProjectId(projectId);
    setSelectedBatchId(null);
    setActiveView('project');
    loadProjectBatches(projectId);
  };

  const handleSelectBatch = (projectId: string, batchId: string) => {
    setSelectedProjectId(projectId);
    setSelectedBatchId(batchId);
    setActiveView('batch');
    loadProjectBatches(projectId);
    loadBatchDocs(batchId);
  };

  const refreshAllCurrent = async () => {
    await loadCoreData();
    if (selectedProjectId) await loadProjectBatches(selectedProjectId);
    if (selectedBatchId) await loadBatchDocs(selectedBatchId);
  };

  const selectedProject = projects.find((p) => p.id === selectedProjectId) || null;
  const projectBatches = selectedProjectId ? batchesByProject[selectedProjectId] || [] : [];
  const selectedBatch = projectBatches.find((b) => b.id === selectedBatchId) || null;

  return (
    <div className="h-screen w-screen overflow-hidden flex bg-zinc-50 text-zinc-900 dark:bg-zinc-950 dark:text-zinc-100">
      <Sidebar
        activeView={activeView}
        onNavigate={(v) => {
          setActiveView(v);
          if (v === 'search') {
            setTimeout(() => searchInputRef.current?.focus(), 30);
          }
        }}
        projects={projects}
        recentBatches={recentBatches}
        selectedProjectId={selectedProjectId}
        selectedBatchId={selectedBatchId}
        onSelectProject={handleSelectProject}
        onSelectBatch={handleSelectBatch}
        onCreateProject={() => setShowNewProjectModal(true)}
        queueCount={queueCount}
        failedCount={failedCount}
        theme={theme}
        onToggleTheme={handleToggleTheme}
      />

      <main className="flex-1 flex flex-col min-w-0 h-full overflow-hidden">
        {activeView === 'search' && (
          <SearchWorkspace
            projects={projects}
            batchesByProject={batchesByProject}
            initialProjectId={searchScopeProjectId}
            initialBatchId={searchScopeBatchId}
            searchInputRef={searchInputRef}
            onOpenResult={(documentId, pageNumber, query) =>
              setPreviewDoc({ documentId, pageNumber, query })
            }
            onOpenCluster={(projectId, target) => {
              setSelectedProjectId(projectId);
              setSelectedBatchId(null);
              loadProjectBatches(projectId);
              setClusterFocus(target);
              setActiveView('clusters');
            }}
          />
        )}

        {activeView === 'dashboard' && (
          <DashboardView
            data={dashboardData}
            onCreateProject={() => setShowNewProjectModal(true)}
            onOpenProject={handleSelectProject}
            onOpenSearch={() => {
              setActiveView('search');
              setTimeout(() => searchInputRef.current?.focus(), 30);
            }}
            onOpenDocument={(documentId) =>
              setPreviewDoc({ documentId, pageNumber: 1, query: '' })
            }
          />
        )}

        {(activeView === 'project' || activeView === 'batch') && selectedProject && (
          <ProjectBatchView
            mode={activeView}
            project={selectedProject}
            batches={projectBatches}
            selectedBatch={selectedBatch}
            documents={batchDocuments}
            onBackToDashboard={() => setActiveView('dashboard')}
            onSelectBatch={(bid) => handleSelectBatch(selectedProject.id, bid)}
            onBackToProject={() => {
              setSelectedBatchId(null);
              setActiveView('project');
            }}
            onOpenClusters={() => {
              setClusterFocus(null);
              setActiveView('clusters');
            }}
            onSearchScope={(pid, bid) => {
              setSearchScopeProjectId(pid);
              setSearchScopeBatchId(bid || null);
              setActiveView('search');
              setTimeout(() => searchInputRef.current?.focus(), 30);
            }}
            onOpenDocument={(documentId) =>
              setPreviewDoc({ documentId, pageNumber: 1, query: '' })
            }
            onRefresh={refreshAllCurrent}
            onProjectDeleted={() => {
              setSelectedProjectId(null);
              setSelectedBatchId(null);
              setActiveView('dashboard');
              loadCoreData();
            }}
            onBatchDeleted={() => {
              setSelectedBatchId(null);
              setActiveView('project');
              refreshAllCurrent();
            }}
          />
        )}

        {activeView === 'clusters' && selectedProject && (
          <ClustersView
            project={selectedProject}
            initialTab={clusterFocus?.tab}
            focusClusterId={clusterFocus?.clusterId || null}
            focusDocType={clusterFocus?.docType || null}
            initialSearchQuery={clusterFocus?.query || ''}
            onBackToProject={() => setActiveView('project')}
            onOpenPage={(documentId, pageNumber) =>
              setPreviewDoc({ documentId, pageNumber, query: '' })
            }
          />
        )}

        {activeView === 'queue' && (
          <QueueView
            onOpenDocument={(documentId) =>
              setPreviewDoc({ documentId, pageNumber: 1, query: '' })
            }
          />
        )}

        {activeView === 'advanced' && <AdvancedView projects={projects} />}

        {activeView === 'settings' && <SettingsView onThemeChange={setTheme} />}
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
            setSelectedProjectId(projectId);
            setSelectedBatchId(null);
            loadProjectBatches(projectId);
            setClusterFocus(target);
            setActiveView('clusters');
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
