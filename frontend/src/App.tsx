import React, { useState, useEffect, useCallback, useRef, Suspense, lazy } from 'react';
import { Activity, GitBranch, Search, Share2, X } from 'lucide-react';

import { Issue, Task, PlatformSettings, AuditLog, SubscriptionInfo } from './types';
import * as api from './api';

import { Header } from './components/Header';
import { Sidebar } from './components/Sidebar';
import { IssueInbox } from './components/IssueInbox';
import { NotificationsPanel } from './components/NotificationsPanel';
import { MobileDrawer } from './components/MobileDrawer';
import { promptPWAInstall } from './registerSW';
import { describeTask } from './utils/workState';

// Lazy-loaded secondary views for high performance & minimal bundle size
const MyWork = lazy(() => import('./components/MyWork').then(m => ({ default: m.MyWork })));
const ActivityHistoryView = lazy(() => import('./components/ActivityHistoryView').then(m => ({ default: m.ActivityHistoryView })));
const BillingView = lazy(() => import('./components/BillingView').then(m => ({ default: m.BillingView })));
const SettingsView = lazy(() => import('./components/SettingsView').then(m => ({ default: m.SettingsView })));
const AdminConsoleView = lazy(() => import('./components/AdminConsoleView').then(m => ({ default: m.AdminConsoleView })));
const IssueDetailsModal = lazy(() => import('./components/IssueDetailsModal').then(m => ({ default: m.IssueDetailsModal })));
const UpgradeModal = lazy(() => import('./components/UpgradeModal').then(m => ({ default: m.UpgradeModal })));
const SupportUpiModal = lazy(() => import('./components/SupportUpiModal').then(m => ({ default: m.SupportUpiModal })));

function TabLoadingSkeleton() {
  return (
    <div className="w-full py-20 flex flex-col items-center justify-center space-y-3 animate-fade-in">
      <div className="h-8 w-8 animate-spin rounded-full border-2 border-line border-t-primary" />
      <span className="text-sm text-muted">Loading…</span>
    </div>
  );
}

export function App() {
  const [activeTab, setActiveTab] = useState<'issues' | 'work' | 'history' | 'billing' | 'settings' | 'admin'>('issues');
  const [isInstallable, setIsInstallable] = useState(false);
  const [isMobileDrawerOpen, setIsMobileDrawerOpen] = useState(false);
  const [planTier, setPlanTier] = useState<string>('pro');
  const [subscriptionInfo, setSubscriptionInfo] = useState<SubscriptionInfo | null>(null);
  const [upgradeModalOpen, setUpgradeModalOpen] = useState(false);
  const [upgradeReason, setUpgradeReason] = useState<string | undefined>(undefined);
  const [supportUpiModalOpen, setSupportUpiModalOpen] = useState(false);
  const [settingsSection, setSettingsSection] = useState<'github' | 'ai' | 'automation' | 'skills' | 'team' | 'workspace' | 'account'>('github');

  // iOS Safari "Add to Home Screen" detection
  const [showIosInstallGuide, setShowIosInstallGuide] = useState(() => {
    try {
      const isIos = /iPad|iPhone|iPod/.test(navigator.userAgent) && !(window as any).MSStream;
      const isStandalone = window.matchMedia('(display-mode: standalone)').matches || (navigator as any).standalone;
      const dismissed = localStorage.getItem('dismissed_ios_install_guide');
      return isIos && !isStandalone && !dismissed;
    } catch {
      return false;
    }
  });

  // Tracked Items & PRs
  const [tasks, setTasks] = useState<Task[]>([]);
  const [settings, setSettings] = useState<PlatformSettings | null>(null);
  const [auditLogs, setAuditLogs] = useState<AuditLog[]>([]);

  // Issue Finder State
  const [issues, setIssues] = useState<Issue[]>([]);
  const [totalIssues, setTotalIssues] = useState(0);
  const [loadingIssues, setLoadingIssues] = useState(false);
  const [loadingMoreIssues, setLoadingMoreIssues] = useState(false);
  const [issuesError, setIssuesError] = useState<string | null>(null);
  const [, setCurrentPage] = useState(1);
  const pageSize = 25;
  const [selectedIssueModal, setSelectedIssueModal] = useState<Issue | null>(null);
  const [issueFilters, setIssueFilters] = useState<Record<string, any>>({ availability: 'available', unassigned_only: true, sort_by: 'rank' });
  // The sign-in scan reads the filters from here. Depending on the state would restart the whole page load on every filter change.
  const latestIssueFilters = useRef(issueFilters);

  // Sync and UI state
  const [isSyncing, setIsSyncing] = useState(false);
  const [isNotificationsOpen, setIsNotificationsOpen] = useState(false);
  const [toastMessage, setToastMessage] = useState<string | null>(null);

  // Collapsible Sidebar State (persisted across sessions)
  const [isSidebarCollapsed, setIsSidebarCollapsed] = useState<boolean>(() => {
    try {
      return localStorage.getItem('issue_to_pr_sidebar_collapsed') === 'true';
    } catch {
      return false;
    }
  });

  const handleToggleSidebar = useCallback(() => {
    setIsSidebarCollapsed(prev => {
      const next = !prev;
      try {
        localStorage.setItem('issue_to_pr_sidebar_collapsed', String(next));
      } catch {}
      return next;
    });
  }, []);

  // Quick keyboard shortcut: Ctrl+B or Cmd+B to toggle sidebar
  useEffect(() => {
    const handleKeyDown = (e: KeyboardEvent) => {
      if ((e.metaKey || e.ctrlKey) && e.key.toLowerCase() === 'b') {
        e.preventDefault();
        handleToggleSidebar();
      }
    };
    window.addEventListener('keydown', handleKeyDown);
    return () => window.removeEventListener('keydown', handleKeyDown);
  }, [handleToggleSidebar]);

  // Notification read-tracking state persisted in localStorage
  const [readLogIds, setReadLogIds] = useState<Set<string>>(() => {
    try {
      const saved = localStorage.getItem('tracked_read_notification_ids');
      return saved ? new Set(JSON.parse(saved)) : new Set();
    } catch {
      return new Set();
    }
  });

  const showToast = (msg: string) => {
    setToastMessage(msg);
    setTimeout(() => setToastMessage(null), 4000);
  };

  // 1. Fetch initial platform settings, logs, tracked tasks, and subscription
  const loadInitialData = useCallback(async () => {
    // Each part loads on its own, so one failure does not blank the others.
    const load = <T,>(request: Promise<T>, apply: (value: T) => void) =>
      request.then(apply).catch((err: Error) => showToast(err.message));
    await Promise.all([
      load(api.fetchSettings(), setSettings),
      load(api.fetchAuditLogs(), setAuditLogs),
      load(api.fetchTasks(), setTasks),
      api.fetchSubscriptionInfo().then((sub) => {
        if (!sub) return;
        setSubscriptionInfo(sub);
        if (sub.tier) setPlanTier(sub.tier);
      }).catch(() => {}),
    ]);
  }, []);

  useEffect(() => {
    const urlParams = new URLSearchParams(window.location.search);
    if (urlParams.get('billing') === 'success') {
      showToast('🎉 Subscription confirmed! Welcome to Pro.');
      setActiveTab('billing');
      window.history.replaceState({}, document.title, window.location.pathname);
    } else if (urlParams.get('billing') === 'cancel') {
      showToast('Checkout was cancelled. No charges were made.');
      window.history.replaceState({}, document.title, window.location.pathname);
    }
  }, []);

  // Strict guard: ensure non-admin accounts can never stay on the Admin Console / God Mode tab
  useEffect(() => {
    if (activeTab === 'admin' && subscriptionInfo && !subscriptionInfo.is_admin) {
      setActiveTab('issues');
    }
  }, [activeTab, subscriptionInfo]);

  // 2. Fetch discovered issues for the Issue Finder
  const loadIssues = useCallback(async (filters: Record<string, any> = {}, size: number = 25) => {
    setLoadingIssues(true);
    setIssuesError(null);
    setCurrentPage(1);
    try {
      const res = await api.fetchIssues({
        page: 1,
        page_size: size,
        ...filters,
      });
      const fetched = res.items || [];
      setIssues(fetched);
      setTotalIssues(res.total || 0);
      return { count: fetched.length, total: res.total || 0 };
    } catch (err: any) {
      setIssues([]);
      setTotalIssues(0);
      setIssuesError(err.message);
      return { count: 0, total: 0 };
    } finally {
      setLoadingIssues(false);
    }
  }, []);

  // 3. Load next page of issues (Load More / Auto-load)
  const handleLoadMoreIssues = useCallback(async () => {
    if (loadingIssues || loadingMoreIssues) return;
    if (issues.length >= totalIssues) return;

    setLoadingMoreIssues(true);
    setIssuesError(null);
    const nextPage = Math.floor(issues.length / pageSize) + 1;
    try {
      const res = await api.fetchIssues({
        page: nextPage,
        page_size: pageSize,
        ...issueFilters,
      });
      if (res.items && res.items.length > 0) {
        setIssues(prev => {
          const existingIds = new Set(prev.map(i => i.id));
          const newItems = res.items.filter(i => !existingIds.has(i.id));
          return [...prev, ...newItems];
        });
        setCurrentPage(nextPage);
      }
      setTotalIssues(res.total || 0);
    } catch (err: any) {
      setIssuesError(err.message);
    } finally {
      setLoadingMoreIssues(false);
    }
  }, [loadingIssues, loadingMoreIssues, issues.length, totalIssues, pageSize, issueFilters]);

  const refreshTasks = useCallback(async () => {
    try {
      const tList = await api.fetchTasks();
      setTasks(tList);
    } catch (err: any) {
      showToast(err.message);
    }
  }, []);

  const hasAutoScannedRef = useRef(false);

  const runLoginDiscoveryScan = useCallback(async () => {
    if (hasAutoScannedRef.current) return;
    hasAutoScannedRef.current = true;
    try {
      sessionStorage.setItem('issuetopr_login_scan_ran', '1');
    } catch {}

    window.dispatchEvent(new CustomEvent('issuetopr-cron-started'));
    showToast('🔍 Auto-running 24/7 GSoC issue scan after sign-in...');
    try {
      const scanRes = await api.triggerCronRunNow();
      // Silently refresh issues without flashing or resetting cards
      api.fetchIssues({ page: 1, page_size: pageSize, ...latestIssueFilters.current }).then(freshRes => {
        if (freshRes.items && freshRes.items.length > 0) {
          setIssues(freshRes.items);
          setTotalIssues(freshRes.total || freshRes.items.length);
        }
      }).catch(() => {});
      window.dispatchEvent(new CustomEvent('issuetopr-cron-completed', { detail: scanRes }));
      const synced = scanRes?.last_issues_synced ?? scanRes?.discovered ?? 0;
      showToast(`✓ 24/7 GSoC scan complete: synced ${synced} open issues.`);
    } catch (err: any) {
      showToast(`Could not check for new issues: ${err.message}`);
      window.dispatchEvent(new CustomEvent('issuetopr-cron-completed', { detail: null }));
    }
  }, [loadIssues, pageSize]);

  useEffect(() => {
    let active = true;
    loadInitialData();
    loadIssues({ availability: 'available', unassigned_only: true, sort_by: 'rank' }).then((result) => {
      if (!active) return;
      let alreadyScanned = false;
      try {
        alreadyScanned = sessionStorage.getItem('issuetopr_login_scan_ran') === '1';
      } catch {}
      if (!alreadyScanned || result.count === 0) {
        void runLoginDiscoveryScan();
      }
    });

    // PWA Install listener
    const onInstallable = () => setIsInstallable(true);
    const onInstalled = () => setIsInstallable(false);
    window.addEventListener('pwa-installable', onInstallable);
    window.addEventListener('pwa-installed', onInstalled);

    // Background polling every 12 seconds to keep live states fresh
    const interval = setInterval(() => {
      api.fetchTasks().then(setTasks).catch(() => {});
      api.fetchAuditLogs().then(setAuditLogs).catch(() => {});
    }, 12000);

    return () => {
      active = false;
      clearInterval(interval);
      window.removeEventListener('pwa-installable', onInstallable);
      window.removeEventListener('pwa-installed', onInstalled);
    };
  }, [loadInitialData, loadIssues, runLoginDiscoveryScan]);

  const handleInstallPWA = async () => {
    const accepted = await promptPWAInstall();
    if (accepted) {
      showToast('✓ Installing IssueToPR PWA to your device...');
    }
  };

  // Track any new GitHub URL (Issue or PR)
  const handleTrackUrl = async (url: string) => {
    try {
      showToast('Querying GitHub & adding to tracker...');
      const task = await api.trackItem(url);
      setTasks(prev => {
        const idx = prev.findIndex(t => t.id === task.id);
        if (idx >= 0) {
          const updated = [...prev];
          updated[idx] = task;
          return updated;
        }
        return [task, ...prev];
      });
      showToast(`✓ Tracking ${task.issue?.repository?.full_name} #${task.pr_number || task.issue?.issue_number}`);
      api.fetchAuditLogs().then(setAuditLogs).catch(() => {});
    } catch (err: any) {
      showToast(`Track error: ${err.message}`);
      throw err;
    }
  };

  // Sync a single tracked item
  const handleSyncItem = async (taskId: string) => {
    try {
      const updated = await api.syncPRStatus(taskId);
      setTasks(prev => prev.map(t => t.id === updated.id ? updated : t));
      showToast(`✓ Synced live state for #${updated.pr_number || updated.issue?.issue_number}`);
      api.fetchAuditLogs().then(setAuditLogs).catch(() => {});
    } catch (err: any) {
      showToast(`Sync failed: ${err.message}`);
    }
  };

  // Untrack an item
  const handleUntrackItem = async (taskId: string) => {
    try {
      await api.untrackItem(taskId);
      setTasks(prev => prev.filter(t => t.id !== taskId));
      showToast('✓ Removed item from tracking');
      api.fetchAuditLogs().then(setAuditLogs).catch(() => {});
    } catch (err: any) {
      showToast(`Untrack failed: ${err.message}`);
    }
  };

  // Add an issue from Find issues to My work
  const handleSelectIssue = async (issueId: string) => {
    try {
      const task = await api.selectIssue(issueId);
      await refreshTasks();
      showToast(`Issue #${task.issue?.issue_number || ''} added to My work`);
      api.fetchAuditLogs().then(setAuditLogs).catch(() => {});
      return true;
    } catch (err: any) {
      const msg = err.message || '';
      if (err.status === 402 || /limit|quota/i.test(msg)) {
        setUpgradeReason(msg);
        setUpgradeModalOpen(true);
      } else {
        showToast(`Could not add the issue: ${msg}`);
      }
      return false;
    }
  };

  // Mark an issue as complete in finder
  const handleCompleteIssue = async (issueId: string) => {
    const target = issues.find(i => i.id === issueId);

    // 1. Immediate optimistic removal from UI state
    setIssues(prev => prev.filter(i => {
      if (i.id === issueId) return false;
      if (target?.html_url && i.html_url === target.html_url) return false;
      return true;
    }));
    setTotalIssues(prev => Math.max(0, prev - 1));

    // 2. Persist completion in localStorage & backend
    try {
      await api.completeIssue(issueId, target);
      showToast('✓ Issue marked as completed and removed from finder.');
      api.fetchAuditLogs().then(setAuditLogs).catch(() => {});
    } catch (err: any) {
      showToast(`Error: ${err.message}`);
      loadIssues(issueFilters);
    }
  };

  // Handle filter change in Issue Finder
  const handleFilterChange = (filters: Record<string, any>) => {
    latestIssueFilters.current = filters;
    setIssueFilters(filters);
    loadIssues(filters, pageSize);
  };

  // Import authored pull requests from GitHub
  const handleImportAuthorPRs = async (username?: string) => {
    try {
      showToast('Searching GitHub for your pull requests...');
      const res = await api.importAuthorPRs(username);
      if (res.tasks && res.tasks.length > 0) {
        setTasks(prev => {
          const importedIds = new Set(res.tasks!.map((t: any) => t.id || t.pr_url));
          const filtered = prev.filter(p => !importedIds.has(p.id) && !importedIds.has(p.pr_url));
          return [...res.tasks!, ...filtered];
        });
      } else {
        const updatedTasks = await api.fetchTasks();
        setTasks(updatedTasks);
      }
      showToast(`✓ Found ${res.found_on_github} PRs, imported ${res.imported} to dashboard!`);
      api.fetchAuditLogs().then(setAuditLogs).catch(() => {});
    } catch (err: any) {
      showToast(`Import failed: ${err.message}`);
      throw err;
    }
  };

  // Sync all tracked items with GitHub
  const handleSyncAll = async () => {
    setIsSyncing(true);
    showToast('Syncing all tracked PRs and issues with GitHub...');
    try {
      const res = await api.syncAllTracker();
      const updated = await api.fetchTasks();
      setTasks(updated);
      showToast(`✓ Synced ${res.total_active ?? (res.synced_prs + res.synced_issues)} tracked items!`);
      api.fetchAuditLogs().then(setAuditLogs).catch(() => {});
    } catch (err: any) {
      showToast(`Sync error: ${err.message}`);
    } finally {
      setIsSyncing(false);
    }
  };

  // Notifications: Mark all as read
  const handleMarkAllRead = () => {
    const allIds = new Set(auditLogs.map(l => l.id));
    setReadLogIds(allIds);
    try {
      localStorage.setItem('tracked_read_notification_ids', JSON.stringify([...allIds]));
    } catch {}
    showToast('✓ All notifications marked as read');
  };

  // Notifications: Clear all
  const handleClearAllNotifications = async () => {
    try {
      await api.clearAuditLogs();
      setAuditLogs([]);
      setReadLogIds(new Set());
      try {
        localStorage.removeItem('tracked_read_notification_ids');
      } catch {}
      showToast('✓ All notifications cleared');
    } catch (err: any) {
      showToast(`Failed to clear: ${err.message}`);
    }
  };

  // Notifications: Delete single
  const handleDeleteNotification = async (logId: string) => {
    try {
      await api.deleteAuditLog(logId);
      setAuditLogs(prev => prev.filter(l => l.id !== logId));
    } catch (err: any) {
      showToast(`Failed to delete notification: ${err.message}`);
    }
  };

  const needsYou = tasks.filter(t => describeTask(t).group === 'you').length;

  const mobileNav = [
    { id: 'issues', label: 'Find issues', Icon: Search, badge: 0 },
    { id: 'work', label: 'My work', Icon: GitBranch, badge: needsYou },
    { id: 'history', label: 'Activity', Icon: Activity, badge: 0 },
  ] as const;

  return (
    <div className="relative flex min-h-screen overflow-x-clip bg-ground font-sans text-ink">
        {toastMessage && (
          <div role="status" className="fixed bottom-24 right-4 z-[60] max-w-sm rounded-lg bg-nav px-4 py-3 text-sm text-white shadow-lg animate-fade-in sm:right-6 md:bottom-6">
            {toastMessage}
          </div>
        )}

        {/* Left menu (desktop) */}
        <div className={`hidden shrink-0 transition-all duration-300 ease-in-out md:block ${isSidebarCollapsed ? 'w-20' : 'w-60'}`}>
          <Sidebar
            activeTab={activeTab}
            setActiveTab={setActiveTab}
            needsYou={needsYou}
            onOpenSupportUpi={() => setSupportUpiModalOpen(true)}
            isCollapsed={isSidebarCollapsed}
            onToggleCollapse={handleToggleSidebar}
            subscriptionInfo={subscriptionInfo}
          />
        </div>

        {/* Main Content Area */}
        <div className="flex min-h-screen min-w-0 flex-1 flex-col">
          <Header
            activeTab={activeTab}
            setActiveTab={setActiveTab as any}
            onLock={api.logout}
            onOpenSupportUpi={() => setSupportUpiModalOpen(true)}
            onOpenTeamSettings={() => {
              setSettingsSection('team');
              setActiveTab('settings');
            }}
            isInstallable={isInstallable}
            onInstallPWA={handleInstallPWA}
            onToggleMobileMenu={() => setIsMobileDrawerOpen(prev => !prev)}
            planTier={planTier}
            subscriptionInfo={subscriptionInfo}
          />

          {/* Main Content Container */}
          <main className="mx-auto w-full max-w-7xl flex-1 px-4 py-6 pb-28 sm:px-8 md:pb-12">
            {api.isStaticDemo() && (
              <p className="mb-4 rounded-lg border border-line bg-warn-soft px-4 py-2 text-sm">
                Demo copy: nothing is saved to a server, and some of what you see is sample data.
              </p>
            )}
            <Suspense fallback={<TabLoadingSkeleton />}>
              {activeTab === 'issues' && (
                <IssueInbox
                  issues={issues}
                  tasks={tasks}
                  loading={loadingIssues}
                  loadingMore={loadingMoreIssues}
                  loadError={issuesError}
                  hasMore={issues.length < totalIssues}
                  onLoadMore={handleLoadMoreIssues}
                  totalIssues={totalIssues}
                  onSelectIssue={handleSelectIssue}
                  onOpenDetails={(issue) => setSelectedIssueModal(issue)}
                  onCompleteIssue={handleCompleteIssue}
                  onFilterChange={handleFilterChange}
                  onOpenMyWork={() => setActiveTab('work')}
                  isAdmin={Boolean(subscriptionInfo?.is_admin)}
                />
              )}

              {activeTab === 'work' && (
                <MyWork
                  tasks={tasks}
                  isAdmin={Boolean(subscriptionInfo?.is_admin)}
                  isSyncing={isSyncing}
                  onSyncAll={handleSyncAll}
                  onTrackUrl={handleTrackUrl}
                  onSyncItem={handleSyncItem}
                  onUntrackItem={handleUntrackItem}
                  onImportAuthorPRs={handleImportAuthorPRs}
                  onRefreshTasks={refreshTasks}
                  onNotify={showToast}
                  onFindIssues={() => setActiveTab('issues')}
                />
              )}

              {activeTab === 'history' && (
                <ActivityHistoryView logs={auditLogs} />
              )}

              {activeTab === 'billing' && (
                <BillingView />
              )}

              {activeTab === 'admin' && (
                <AdminConsoleView
                  subscriptionInfo={subscriptionInfo}
                  onSubscriptionUpdated={async (tier) => {
                    setPlanTier(tier);
                    const latest = await api.fetchSubscriptionInfo().catch(() => null);
                    if (latest) {
                      setSubscriptionInfo(latest);
                    }
                  }}
                />
              )}

              {activeTab === 'settings' && (
                <SettingsView
                  settings={settings}
                  initialSection={settingsSection}
                  onSettingsUpdated={(updated) => setSettings(updated)}
                  onSaveSettings={async (updated) => {
                    const res = await api.updateSettings(updated);
                    setSettings(res);
                    showToast('✓ Settings updated successfully');
                  }}
                />
              )}
            </Suspense>
          </main>

        {/* iOS Safari PWA Install Instruction Banner */}
        {showIosInstallGuide && (
          <aside aria-label="Install App" className="fixed bottom-20 left-4 right-4 z-50 flex items-start gap-3 rounded-xl bg-nav p-4 text-white shadow-lg animate-fade-in md:hidden">
            <Share2 className="mt-0.5 h-5 w-5 shrink-0" aria-hidden="true" />
            <div className="flex-1 space-y-1 text-sm">
              <div className="flex items-center justify-between font-bold">
                <span>Install the IssueToPR app</span>
                <button
                  type="button"
                  aria-label="Close"
                  onClick={() => {
                    setShowIosInstallGuide(false);
                    try { localStorage.setItem('dismissed_ios_install_guide', 'true'); } catch {}
                  }}
                  className="flex h-9 w-9 items-center justify-center rounded-lg text-nav-text"
                >
                  <X className="h-4 w-4" />
                </button>
              </div>
              <p className="text-nav-text">
                Tap the <strong>Share</strong> button in Safari, then choose <strong>Add to Home Screen</strong>.
              </p>
            </div>
          </aside>
        )}

        {/* Bottom menu (phones) */}
        <nav aria-label="Main" className="fixed bottom-0 left-0 right-0 z-40 grid grid-cols-3 gap-1 border-t border-line bg-surface px-2 pt-2 pb-[max(0.75rem,env(safe-area-inset-bottom))] md:hidden">
          {mobileNav.map(({ id, label, Icon, badge }) => (
            <button
              key={id}
              type="button"
              onClick={() => setActiveTab(id)}
              aria-current={activeTab === id ? 'page' : undefined}
              className={`flex min-h-[52px] flex-col items-center justify-center gap-0.5 rounded-lg text-xs ${
                activeTab === id ? 'bg-primary-soft font-bold text-link' : 'text-muted'
              }`}
            >
              <span className="relative">
                <Icon className="h-5 w-5" aria-hidden="true" />
                {badge > 0 && (
                  <span aria-label={`${badge} need you`} className="absolute -right-3 -top-1.5 flex h-4 min-w-4 items-center justify-center rounded-full bg-badge px-1 text-[10px] font-bold text-badge-ink">
                    {badge}
                  </span>
                )}
              </span>
              <span>{label}</span>
            </button>
          ))}
        </nav>

        {/* Mobile Slide-Over Navigation Drawer */}
        <MobileDrawer
          isOpen={isMobileDrawerOpen}
          onClose={() => setIsMobileDrawerOpen(false)}
          activeTab={activeTab}
          setActiveTab={setActiveTab as any}
          isInstallable={isInstallable}
          onInstallPWA={handleInstallPWA}
          onLock={api.logout}
          onOpenSupportUpi={() => setSupportUpiModalOpen(true)}
          onOpenTeamSettings={() => {
            setSettingsSection('team');
            setActiveTab('settings');
          }}
          planTier={planTier}
          subscriptionInfo={subscriptionInfo}
        />
      </div>

        {/* Lazy-Loaded Modals */}
        <Suspense fallback={null}>
          {selectedIssueModal && (
            <IssueDetailsModal
              issue={selectedIssueModal}
              onClose={() => setSelectedIssueModal(null)}
              onSelectIssue={(id) => {
                handleSelectIssue(id);
                setSelectedIssueModal(null);
              }}
              onCompleteIssue={(id) => {
                handleCompleteIssue(id);
                setSelectedIssueModal(null);
              }}
            />
          )}

          {/* Pro Upgrade & Quota Modal */}
          <UpgradeModal
            isOpen={upgradeModalOpen}
            onClose={() => setUpgradeModalOpen(false)}
            reason={upgradeReason}
            onNavigateToBilling={() => setActiveTab('billing')}
            subscriptionInfo={subscriptionInfo}
          />

          {/* Direct UPI Support / Donate Modal */}
          <SupportUpiModal
            isOpen={supportUpiModalOpen}
            onClose={() => setSupportUpiModalOpen(false)}
            onNavigateToBilling={() => setActiveTab('billing')}
            onPaymentSubmitted={(req) => {
              showToast(`✓ UPI Ref ${req.utr_number} (₹${req.amount_inr}) submitted!`);
            }}
          />
        </Suspense>

        {/* Notifications Drawer */}
        <NotificationsPanel
          isOpen={isNotificationsOpen}
          onClose={() => setIsNotificationsOpen(false)}
          logs={auditLogs}
          readLogIds={readLogIds}
          onMarkAllRead={handleMarkAllRead}
          onClearAll={handleClearAllNotifications}
          onDeleteLog={handleDeleteNotification}
          onNavigate={(tab) => {
            setActiveTab(tab as any);
            setIsNotificationsOpen(false);
          }}
        />
      </div>
  );
}

export default App;
