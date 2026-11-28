import React, { useCallback, useEffect, useRef, useState } from 'react';
import { Plus, RefreshCw } from 'lucide-react';
import { Issue, Task } from '../types';
import {
  getCronStatus,
  triggerCronRunNow,
  isIssueCompleted,
  fetchTrackedOrganizations,
  TrackedOrganization
} from '../api';
import { useLockBodyScroll } from '../hooks/useLockBodyScroll';
import { IssuePanel } from './IssuePanel';
import { ImportByLink } from './ImportByLink';
import { AddOrgDialog } from './AddOrgDialog';
import { buttonPrimary, buttonSecondary, field, pageTitle, panel } from './styles';

type Filters = {
  query: string;
  language: string;
  difficulty: string;
  license_status: string;
  sort_by: string;
  gsoc_org: string;
};

interface IssueInboxProps {
  issues: Issue[];
  tasks: Task[];
  loading: boolean;
  totalIssues: number;
  hasMore?: boolean;
  loadingMore?: boolean;
  /** Why the last request for issues failed. */
  loadError?: string | null;
  onLoadMore?: () => void;
  onSelectIssue: (issueId: string) => Promise<boolean>;
  onOpenDetails: (issue: Issue) => void;
  onCompleteIssue?: (issueId: string) => Promise<void> | void;
  onFilterChange: (filters: Partial<Filters> & { unassigned_only?: boolean; availability?: 'available' }) => void;
  onOpenMyWork: () => void;
  isAdmin?: boolean;
}

// Organizations always offered as filters, even before their first issues arrive.
const TARGET_ORGS: TrackedOrganization[] = [
  ['zulip', 'Zulip'],
  ['learningequality', 'Learning Equality'],
  ['rocketchat', 'Rocket.Chat'],
  ['circuitverse', 'CircuitVerse'],
  ['wikimedia', 'Wikimedia'],
].map(([id, label]) => ({ id, label, icon: '', is_default: true, issue_count: 0 }));
const RETIRED_ORGS = ['numfocus', 'psf', 'deepchem', 'kornia'];

const LEVELS: Record<string, string> = { beginner: 'Beginner', intermediate: 'Intermediate', advanced: 'Advanced' };

const isTaken = (issue: Issue) => {
  if (issue.has_open_pr || (issue.linked_pr_count ?? 0) > 0 || (issue.linked_prs?.length ?? 0) > 0) return true;
  if (issue.is_reserved || (issue.assignees?.length ?? 0) > 0) return true;
  if (issue.availability_status && issue.availability_status !== 'AVAILABLE') return true;
  const text = `${issue.title || ''} ${issue.body || ''}`;
  return /linked\s+a\s+pull\s+request/i.test(text) || /I(?:'ll|\s+will|'ve|\s+have)\s+open(?:ed)?\s+a\s+PR/i.test(text);
};

const timeAgo = (iso?: string | null) => {
  if (!iso) return null;
  const then = new Date(/Z|\+/.test(iso) ? iso : `${iso}Z`).getTime();
  if (Number.isNaN(then)) return null;
  const minutes = Math.max(0, Math.round((Date.now() - then) / 60000));
  if (minutes < 2) return 'just now';
  if (minutes < 120) return `${minutes} minutes ago`;
  const hours = Math.round(minutes / 60);
  return hours < 48 ? `${hours} hours ago` : `${Math.round(hours / 24)} days ago`;
};

export const IssueInbox: React.FC<IssueInboxProps> = ({
  issues,
  tasks,
  loading,
  totalIssues,
  hasMore = false,
  loadingMore = false,
  loadError,
  onLoadMore,
  onSelectIssue,
  onOpenDetails,
  onCompleteIssue,
  onFilterChange,
  onOpenMyWork,
  isAdmin = false,
}) => {
  const [filters, setFilters] = useState<Filters>({
    query: '', language: '', difficulty: '', license_status: '', sort_by: 'rank', gsoc_org: '',
  });
  const [orgs, setOrgs] = useState<TrackedOrganization[]>(TARGET_ORGS);
  const [showImport, setShowImport] = useState(false);
  const [showAddOrg, setShowAddOrg] = useState(false);
  const [scanning, setScanning] = useState(false);
  const [notice, setNotice] = useState<string | null>(null);
  const [lastRun, setLastRun] = useState<string | null>(null);
  const [selectedId, setSelectedId] = useState<string | null>(null);
  const [panelOpen, setPanelOpen] = useState(false);
  const [startingId, setStartingId] = useState<string | null>(null);
  const [hidingId, setHidingId] = useState<string | null>(null);
  const [hiddenIds, setHiddenIds] = useState<Set<string>>(new Set());
  const sentinelRef = useRef<HTMLDivElement | null>(null);
  // A scan can finish after the filters have changed, so later reloads read the newest ones from here.
  const latestFilters = useRef(filters);
  useLockBodyScroll(panelOpen);

  const updateFilters = (changes: Partial<Filters>) => {
    latestFilters.current = { ...latestFilters.current, ...changes };
    setFilters(latestFilters.current);
  };

  const applyFilters = (changes: Partial<Filters> = {}) => {
    updateFilters(changes);
    onFilterChange({ ...latestFilters.current, availability: 'available', unassigned_only: true });
  };

  const loadOrgs = useCallback(async () => {
    try {
      const data = await fetchTrackedOrganizations();
      if (!Array.isArray(data?.organizations)) return;
      const merged = new Map(TARGET_ORGS.map((org) => [org.id, { ...org }]));
      for (const org of data.organizations) {
        const id = org.id.toLowerCase();
        if (RETIRED_ORGS.includes(id)) continue;
        const known = merged.get(id);
        merged.set(id, known ? { ...known, issue_count: org.issue_count ?? 0 } : org);
      }
      setOrgs(Array.from(merged.values()));
    } catch (err) {
      console.warn('Failed to load tracked organizations', err);
    }
  }, []);

  const loadScanStatus = useCallback(async () => {
    try {
      setLastRun((await getCronStatus()).last_run_at);
    } catch {
      // A missed status poll only leaves the "last checked" text as it was.
    }
  }, []);

  useEffect(() => {
    loadOrgs();
  }, [loadOrgs, isAdmin]);

  useEffect(() => {
    loadScanStatus();
    const poll = setInterval(loadScanStatus, 30000);
    const onStarted = () => setScanning(true);
    const onFinished = () => {
      setScanning(false);
      loadScanStatus();
      loadOrgs();
    };
    window.addEventListener('issuetopr-cron-started', onStarted);
    window.addEventListener('issuetopr-cron-completed', onFinished);
    return () => {
      clearInterval(poll);
      window.removeEventListener('issuetopr-cron-started', onStarted);
      window.removeEventListener('issuetopr-cron-completed', onFinished);
    };
  }, [loadScanStatus, loadOrgs]);

  // Load the next batch shortly before the end of the list scrolls into view.
  useEffect(() => {
    // After a failure, wait for the person to press the button instead of retrying forever.
    if (!hasMore || loadingMore || loading || loadError || !onLoadMore) return;
    const observer = new IntersectionObserver(
      (entries) => entries[0].isIntersecting && onLoadMore(),
      { rootMargin: '600px 0px' }
    );
    const sentinel = sentinelRef.current;
    if (sentinel) observer.observe(sentinel);
    return () => observer.disconnect();
  }, [hasMore, loadingMore, loading, loadError, onLoadMore]);

  useEffect(() => {
    if (!panelOpen) return;
    const onKey = (event: KeyboardEvent) => event.key === 'Escape' && setPanelOpen(false);
    window.addEventListener('keydown', onKey);
    return () => window.removeEventListener('keydown', onKey);
  }, [panelOpen]);

  const checkNow = async () => {
    setScanning(true);
    setNotice(null);
    try {
      const result = await triggerCronRunNow();
      const found = result.last_issues_synced ?? result.discovered ?? 0;
      setNotice(`Check finished: ${found} issues updated.`);
      await Promise.all([loadScanStatus(), loadOrgs()]);
      applyFilters();
    } catch (err: any) {
      setNotice(`Could not check for new issues: ${err.message}`);
    } finally {
      setScanning(false);
    }
  };

  const visible = issues.filter((issue) => !hiddenIds.has(issue.id) && !isIssueCompleted(issue) && !isTaken(issue));
  const selected = visible.find((issue) => issue.id === selectedId) || visible[0] || null;
  const checked = timeAgo(lastRun);

  const select = (id: string) => {
    setSelectedId(id);
    if (window.matchMedia('(max-width: 1023px)').matches) setPanelOpen(true);
  };

  const start = async (id: string) => {
    setStartingId(id);
    await onSelectIssue(id);
    setStartingId(null);
  };

  const hide = async (id: string) => {
    if (!onCompleteIssue) return;
    setHidingId(id);
    try {
      await onCompleteIssue(id);
      setHiddenIds((previous) => new Set(previous).add(id));
      setPanelOpen(false);
    } finally {
      setHidingId(null);
    }
  };

  const dropdown = (label: string, key: keyof Filters, options: Array<[string, string]>) => (
    <select
      id={`issue-filter-${key}`}
      name={key}
      aria-label={label}
      value={filters[key]}
      onChange={(event) => applyFilters({ [key]: event.target.value })}
      className={`${field} flex-1 sm:flex-none`}
    >
      {options.map(([value, text]) => <option key={value} value={value}>{text}</option>)}
    </select>
  );

  return (
    <div className="flex flex-col gap-5">
      <header className="flex flex-wrap items-end justify-between gap-4">
        <div>
          <h1 className={pageTitle}>Find an issue to work on</h1>
          <p className="mt-1.5 text-[15px] text-muted">
            Issues listed here looked open, unassigned and without a pull request.
            {checked ? ` Last checked ${checked}.` : ''}
          </p>
        </div>
        <div className="flex flex-wrap gap-2.5">
          <button type="button" aria-expanded={showImport} onClick={() => setShowImport(!showImport)} className={buttonSecondary}>
            Add an issue by link
          </button>
          <button type="button" onClick={checkNow} disabled={scanning} className={buttonSecondary}>
            <RefreshCw className={`h-4 w-4 ${scanning ? 'animate-spin' : ''}`} aria-hidden="true" />
            {scanning ? 'Checking…' : 'Check for new issues'}
          </button>
        </div>
      </header>

      {showImport && (
        <ImportByLink onImported={() => applyFilters()} onOpenDetails={onOpenDetails} onSelectIssue={onSelectIssue} />
      )}

      {notice && (
        <div role="status" className="flex items-center justify-between gap-3 rounded-lg bg-nav px-4 py-2 text-sm text-white">
          <span>{notice}</span>
          <button type="button" onClick={() => setNotice(null)} className="min-h-[36px] rounded-lg px-3 font-bold">Close</button>
        </div>
      )}

      <section aria-label="Search and filters" className="flex flex-col gap-3">
        <form
          onSubmit={(event) => {
            event.preventDefault();
            applyFilters();
          }}
          className="flex flex-wrap gap-2.5"
        >
          <input
            id="issue-search-query"
            name="issue_search_query"
            type="search"
            aria-label="Search issues"
            value={filters.query}
            onChange={(event) => updateFilters({ query: event.target.value })}
            placeholder="Search by title or repository, then press Enter"
            className={`${field} min-w-0 flex-[1_1_16rem]`}
          />
          {dropdown('Language', 'language', [
            ['', 'Any language'], ['Python', 'Python'], ['TypeScript', 'TypeScript'], ['JavaScript', 'JavaScript'], ['Go', 'Go'], ['Rust', 'Rust'],
          ])}
          {dropdown('Level', 'difficulty', [['', 'Any level'], ...Object.entries(LEVELS)])}
          {dropdown('License', 'license_status', [
            ['', 'Any license'], ['VERIFIED_OSI', 'Open source (verified)'], ['UNKNOWN', 'Needs a look'], ['NO_LICENSE', 'No license found'],
          ])}
        </form>
        <div role="group" aria-label="Organization" className="flex gap-2 overflow-x-auto pb-1">
          {[{ id: '', label: 'All', issue_count: 0 }, ...orgs].map((org) => {
            const active = filters.gsoc_org === org.id;
            return (
              <button
                key={org.id || 'all'}
                type="button"
                aria-pressed={active}
                onClick={() => applyFilters({ gsoc_org: org.id })}
                className={`min-h-[40px] shrink-0 rounded-full border px-4 text-sm font-semibold ${
                  active ? 'border-nav bg-nav text-white dark:border-primary dark:bg-primary' : 'border-line-strong bg-surface text-ink hover:bg-ground'
                }`}
              >
                {org.label}
                {org.issue_count > 0 && <span className="ml-1.5 font-normal opacity-75">{org.issue_count}</span>}
              </button>
            );
          })}
          <button type="button" onClick={() => setShowAddOrg(true)} className="flex min-h-[40px] shrink-0 items-center gap-1 rounded-full border border-dashed border-line-strong px-4 text-sm font-semibold text-link">
            <Plus className="h-4 w-4" aria-hidden="true" />
            Add organization
          </button>
        </div>
      </section>

      {!selected ? (
        loading ? (
          <p role="status" className="py-20 text-center text-muted">Looking for issues…</p>
        ) : loadError ? (
          <div role="alert" className="flex flex-col items-center gap-3 rounded-xl border-2 border-dashed border-line-strong px-6 py-14 text-center">
            <h2 className="font-display text-[22px] font-bold">Issues could not be loaded</h2>
            <p className="max-w-md text-muted">{loadError}</p>
            <button type="button" onClick={() => applyFilters()} className={buttonPrimary}>
              Try again
            </button>
          </div>
        ) : (
          <div className="flex flex-col items-center gap-3 rounded-xl border-2 border-dashed border-line-strong px-6 py-14 text-center">
            <h2 className="font-display text-[22px] font-bold">Nothing to show here yet</h2>
            <p className="max-w-md text-muted">
              Try another organization or fewer filters, or check for new issues. You can also add one you already found by its link.
            </p>
            <button
              type="button"
              onClick={() => applyFilters({ query: '', language: '', difficulty: '', license_status: '', gsoc_org: '' })}
              className={buttonPrimary}
            >
              Clear all filters
            </button>
          </div>
        )
      ) : (
        <div className="grid items-start gap-5 lg:grid-cols-2">
          <section aria-label="Issues" aria-busy={loading} className="flex min-w-0 flex-col gap-3">
            <div className={`${panel} overflow-hidden`}>
              <div className="flex items-center justify-between gap-3 border-b border-line px-4 py-2">
                <h2 className="text-sm font-bold">
                  {loading ? 'Refreshing…' : hasMore ? `${visible.length} of ${totalIssues.toLocaleString()} issues` : `${visible.length} ${visible.length === 1 ? 'issue' : 'issues'}`}
                </h2>
                <select
                  id="issue-sort-by"
                  name="sort_by"
                  aria-label="Sort issues"
                  value={filters.sort_by}
                  onChange={(event) => applyFilters({ sort_by: event.target.value })}
                  className={field}
                >
                  <option value="rank">Best fit first</option>
                  <option value="created">Newest first</option>
                  <option value="stars">Most stars first</option>
                </select>
              </div>
              <ul>
                {visible.map((issue) => {
                  const active = issue.id === selected.id;
                  const score = Math.round(issue.ranking_score ?? 0);
                  return (
                    <li key={issue.id} className="mobile-card-render border-b border-line-soft last:border-b-0">
                      <button
                        type="button"
                        aria-current={active || undefined}
                        onClick={() => select(issue.id)}
                        className={`flex w-full flex-col gap-1.5 px-4 py-4 text-left ${
                          active ? 'lg:bg-primary-soft lg:shadow-[inset_0_0_0_2px_var(--primary)]' : 'hover:bg-ground'
                        }`}
                      >
                        <span className="flex flex-wrap gap-x-3 text-[13px] text-muted">
                          <span className="break-all">{issue.repository?.full_name || 'Unknown repository'}</span>
                          {issue.repository?.primary_language && <span className="font-bold text-ink">{issue.repository.primary_language}</span>}
                        </span>
                        <span className="break-words text-base font-semibold leading-snug">{issue.title}</span>
                        <span className="flex flex-wrap items-center justify-between gap-2.5 text-[13px]">
                          <span className="flex flex-wrap gap-x-3.5 text-muted">
                            <span className={`font-bold ${issue.difficulty_estimate === 'beginner' ? 'text-ok' : 'text-warn'}`}>
                              {LEVELS[issue.difficulty_estimate] || 'Level unknown'}
                            </span>
                            {issue.estimated_effort_hours > 0 && <span>About {issue.estimated_effort_hours} hours</span>}
                          </span>
                          <span className="flex items-center gap-2">
                            <span className="h-1.5 w-[72px] overflow-hidden rounded-full bg-track" aria-hidden="true">
                              <span className="block h-1.5 bg-primary" style={{ width: `${score}%` }} />
                            </span>
                            <span className="font-bold">Fit {score}</span>
                          </span>
                        </span>
                      </button>
                    </li>
                  );
                })}
              </ul>
            </div>
            <div ref={sentinelRef} aria-hidden="true" />
            {loadError && <p role="alert" className="text-center text-sm text-bad">{loadError}</p>}
            {hasMore && (
              <button type="button" onClick={onLoadMore} disabled={loadingMore} className={buttonSecondary}>
                {loadingMore ? 'Loading more…' : loadError ? 'Try again' : 'Load more issues'}
              </button>
            )}
          </section>

          <div
            className={
              panelOpen
                ? 'fixed inset-0 z-50 overflow-y-auto bg-surface lg:sticky lg:inset-auto lg:top-20 lg:z-auto lg:max-h-[calc(100vh-6rem)] lg:rounded-xl lg:border lg:border-line'
                : 'hidden bg-surface lg:sticky lg:top-20 lg:block lg:max-h-[calc(100vh-6rem)] lg:overflow-y-auto lg:rounded-xl lg:border lg:border-line'
            }
          >
            <IssuePanel
              key={selected.id}
              issue={selected}
              task={tasks.find((task) => task.issue_id === selected.id)}
              isAdmin={isAdmin}
              isStarting={startingId === selected.id}
              isHiding={hidingId === selected.id}
              onStart={() => start(selected.id)}
              onHide={onCompleteIssue ? () => hide(selected.id) : undefined}
              onOpenDetails={() => {
                setPanelOpen(false);
                onOpenDetails(selected);
              }}
              onOpenMyWork={() => {
                setPanelOpen(false);
                onOpenMyWork();
              }}
              onBack={() => setPanelOpen(false)}
            />
          </div>
        </div>
      )}

      {showAddOrg && (
        <AddOrgDialog
          onClose={() => setShowAddOrg(false)}
          onAdded={async (owner) => {
            setShowAddOrg(false);
            await loadOrgs();
            applyFilters({ gsoc_org: owner });
          }}
        />
      )}
    </div>
  );
};
