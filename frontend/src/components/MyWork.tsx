import React, { useState } from 'react';
import { RefreshCw } from 'lucide-react';
import { Task } from '../types';
import { Group, sortByGroup } from '../utils/workState';
import { TaskRow } from './TaskRow';
import { TeamVelocity } from './TeamVelocity';
import { buttonPrimary, buttonSecondary, field, pageTitle, panel } from './styles';

interface MyWorkProps {
  tasks: Task[];
  isAdmin: boolean;
  isSyncing: boolean;
  onSyncAll: () => void;
  onTrackUrl: (url: string) => Promise<void>;
  onSyncItem: (taskId: string) => Promise<void>;
  onUntrackItem: (taskId: string) => Promise<void>;
  onImportAuthorPRs: (username?: string) => Promise<void>;
  onRefreshTasks: () => Promise<void>;
  onNotify: (message: string) => void;
  onFindIssues: () => void;
}

const DOTS: Record<Group, string> = {
  you: 'bg-bad', progress: 'bg-primary', waiting: 'bg-muted', merged: 'bg-merged', closed: 'bg-line-strong',
};

const savedUsername = () => {
  try {
    return localStorage.getItem('issuetopr_gh_user') || '';
  } catch {
    return '';
  }
};

export const MyWork: React.FC<MyWorkProps> = ({
  tasks, isAdmin, isSyncing, onSyncAll, onTrackUrl, onImportAuthorPRs, onFindIssues, ...rowActions
}) => {
  const [form, setForm] = useState<'track' | 'import' | null>(null);
  const [url, setUrl] = useState('');
  const [username, setUsername] = useState(savedUsername);
  const [search, setSearch] = useState('');
  const [busy, setBusy] = useState(false);

  const needle = search.trim().toLowerCase();
  const shown = needle
    ? tasks.filter((task) =>
        `${task.issue?.title} ${task.issue?.repository?.full_name} #${task.pr_number || task.issue?.issue_number}`
          .toLowerCase()
          .includes(needle))
    : tasks;
  const groups = sortByGroup(shown);

  const submit = async (event: React.FormEvent) => {
    event.preventDefault();
    setBusy(true);
    try {
      if (form === 'track') await onTrackUrl(url.trim());
      else await onImportAuthorPRs(username.trim());
      setUrl('');
      setForm(null);
    } catch {
      // The caller has already told the person what went wrong; keep the form open.
    } finally {
      setBusy(false);
    }
  };

  return (
    <div className="flex flex-col gap-7">
      <header className="flex flex-wrap items-end justify-between gap-4">
        <div>
          <h1 className={pageTitle}>My work</h1>
          <p className="mt-1.5 text-[15px] text-muted">Your issues and pull requests in one place. The ones waiting for you come first.</p>
        </div>
        <div className="flex flex-wrap gap-2.5">
          <button type="button" aria-expanded={form === 'track'} onClick={() => setForm(form === 'track' ? null : 'track')} className={buttonSecondary}>
            Track by link
          </button>
          <button type="button" aria-expanded={form === 'import'} onClick={() => setForm(form === 'import' ? null : 'import')} className={buttonSecondary}>
            Import my pull requests
          </button>
          <button type="button" onClick={onSyncAll} disabled={isSyncing} className={buttonSecondary}>
            <RefreshCw className={`h-4 w-4 ${isSyncing ? 'animate-spin' : ''}`} aria-hidden="true" />
            {isSyncing ? 'Updating…' : 'Update from GitHub'}
          </button>
        </div>
      </header>

      {form && (
        <form onSubmit={submit} className={`${panel} flex flex-col gap-2 p-4 sm:flex-row sm:items-end`}>
          {form === 'track' ? (
            <label key="track" className="flex flex-1 flex-col gap-1.5 text-sm font-semibold">
              GitHub issue or pull request link
              <input type="url" required autoFocus value={url} onChange={(event) => setUrl(event.target.value)}
                placeholder="https://github.com/zulip/zulip/pull/123" className={`${field} font-normal`} />
            </label>
          ) : (
            <label key="import" htmlFor="import-pr-username" className="flex flex-1 flex-col gap-1.5 text-sm font-semibold">
              GitHub username
              <input id="import-pr-username" name="github_username" type="text" required autoFocus value={username}
                onChange={(event) => setUsername(event.target.value)} className={`${field} font-normal`} />
            </label>
          )}
          <button type="submit" disabled={busy} className={buttonPrimary}>
            {busy ? 'Working…' : form === 'track' ? 'Track it' : 'Import'}
          </button>
        </form>
      )}

      {tasks.length > 5 && (
        <input type="search" aria-label="Search my work" value={search} onChange={(event) => setSearch(event.target.value)}
          placeholder="Search by title, repository or number" className={`${field} w-full`} />
      )}

      {groups.length === 0 ? (
        <div className="flex flex-col items-center gap-3 rounded-xl border-2 border-dashed border-line-strong px-6 py-14 text-center">
          <h2 className="font-display text-[22px] font-bold">{needle ? 'No match' : 'Nothing here yet'}</h2>
          <p className="max-w-md text-muted">
            {needle ? 'Try a different search.' : 'Pick an issue to start, or import pull requests you already opened.'}
          </p>
          {!needle && <button type="button" onClick={onFindIssues} className={buttonPrimary}>Find an issue</button>}
        </div>
      ) : (
        groups.map((group) => (
          <section key={group.id} className="flex flex-col gap-2.5">
            <h2 className="flex items-center gap-2.5 font-display text-[19px] font-bold">
              <span className={`h-2.5 w-2.5 rounded-full ${DOTS[group.id]}`} aria-hidden="true" />
              {group.name}
              <span className="font-sans text-sm font-normal text-muted">{group.tasks.length}</span>
            </h2>
            <div className={`${panel} overflow-hidden`}>
              {group.tasks.map((task) => (
                <TaskRow key={task.id} task={task} isAdmin={isAdmin} {...rowActions} />
              ))}
            </div>
          </section>
        ))
      )}

      <TeamVelocity refreshKey={tasks.length} />
    </div>
  );
};
