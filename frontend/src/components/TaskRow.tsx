import React, { useState } from 'react';
import * as api from '../api';
import { Task } from '../types';
import { Action, describeTask, STAGES, Tone } from '../utils/workState';
import { buttonLink, buttonPrimary, buttonSecondary, field } from './styles';

interface TaskRowProps {
  task: Task;
  isAdmin: boolean;
  onSyncItem: (taskId: string) => Promise<void>;
  onUntrackItem: (taskId: string) => Promise<void>;
  onRefreshTasks: () => Promise<void>;
  onNotify: (message: string) => void;
}

const TONES: Record<Tone, { text: string; dot: string; halo: string }> = {
  bad: { text: 'text-bad', dot: 'border-bad bg-bad', halo: 'ring-4 ring-bad-soft' },
  warn: { text: 'text-warn', dot: 'border-warn bg-warn', halo: 'ring-4 ring-warn-soft' },
  go: { text: 'text-link', dot: 'border-primary bg-primary', halo: 'ring-4 ring-primary-soft' },
  wait: { text: 'text-muted', dot: 'border-muted bg-muted', halo: 'ring-4 ring-track' },
  done: { text: 'text-merged', dot: 'border-merged bg-merged', halo: '' },
};

const LABELS: Record<Action, string> = {
  request: 'Review your request',
  recheck: 'Check again',
  rules: 'Read the rules',
  prepare: 'Prepare workspace',
  open: 'Open in Antigravity',
  validate: 'Run checks',
  failure: 'See what happened',
  publish: 'Open pull request',
  comments: 'Read the comments',
  view: 'View on GitHub',
};

const HELP: Partial<Record<Action, string>> = {
  request: "Read the comment below, edit it if you like, then post it on the project's issue.",
  recheck: 'Your request is waiting. Hold off writing code until a maintainer replies.',
  rules: "Open the issue and read the project's contributing guide before writing code.",
  prepare: 'This makes a copy of the code and a new branch on the server.',
  open: 'Write the change in your workspace, then run the checks.',
  validate: "Checks run the project's tests and a basic secret scan. Review your changes yourself too.",
  failure: 'Fix the problem in your workspace, then run the checks again.',
  publish: 'This opens a public pull request on GitHub. Review your changes first.',
  comments: 'Reply to the comments and push your update to the same branch.',
};

// These run code or git on the server, which only administrators may do.
const ADMIN_ACTIONS: Action[] = ['prepare', 'open', 'validate', 'publish'];

const Progress: React.FC<{ stage: number; tone: Tone }> = ({ stage, tone }) => {
  const done = tone === 'done';
  const line = done ? 'bg-merged' : 'bg-primary';
  return (
    <ol aria-label={done ? 'Progress: merged' : `Progress: ${STAGES[stage]} step`} className="grid grid-cols-5">
      {STAGES.map((label, index) => {
        const current = index === stage && !done;
        const passed = done || index < stage;
        return (
          <li key={label} aria-current={current ? 'step' : undefined} className="flex flex-col items-center gap-1.5">
            <span className="flex h-[22px] w-full items-center" aria-hidden="true">
              <span className={`h-[3px] flex-1 ${index === 0 ? '' : index <= stage ? line : 'bg-track'}`} />
              <span className={`h-3.5 w-3.5 rounded-full border-2 ${
                current ? `${TONES[tone].dot} ${TONES[tone].halo}` : passed ? `${done ? 'border-merged' : 'border-primary'} ${line}` : 'border-line-strong bg-surface'
              }`} />
              <span className={`h-[3px] flex-1 ${index === STAGES.length - 1 ? '' : index < stage ? line : 'bg-track'}`} />
            </span>
            <span className={`text-[13px] ${current ? `font-bold ${TONES[tone].text}` : 'text-muted'}`}>{label}</span>
          </li>
        );
      })}
    </ol>
  );
};

export const TaskRow: React.FC<TaskRowProps> = ({ task, isAdmin, onSyncItem, onUntrackItem, onRefreshTasks, onNotify }) => {
  const work = describeTask(task);
  const [open, setOpen] = useState(false);
  const [busy, setBusy] = useState(false);
  const [confirmRemove, setConfirmRemove] = useState(false);
  const [comment, setComment] = useState(task.draft_assignment_comment || '');

  const issueUrl = task.issue?.html_url;
  const url = task.pr_url || issueUrl || task.upstream_url;
  const repo = task.issue?.repository?.full_name || url?.match(/github\.com\/([^/]+\/[^/]+)/)?.[1] || 'Unknown repository';
  const number = task.pr_number || task.issue?.issue_number;
  const title = task.issue?.title || `Pull request #${number}`;
  const failed = task.validation_results?.commands?.filter((command) => !command.passed) || [];
  const report = task.diff_security_report;

  /** Runs one server action, then reloads the tasks so the row shows the real result. */
  const run = async (action: () => Promise<string | undefined>) => {
    setBusy(true);
    try {
      const message = await action();
      if (message) onNotify(message);
    } catch (err: any) {
      onNotify(err.message || 'That did not work.');
    } finally {
      await onRefreshTasks();
      setBusy(false);
    }
  };

  const runChecks = () =>
    run(async () => {
      const result = await api.runValidation(task.id);
      if (!result.passed) setOpen(true);
      return result.message;
    });

  const direct: Partial<Record<Action, () => void>> = {
    recheck: () => run(async () => {
      await api.recheckAssignment(task.id);
      return 'Checked for a reply.';
    }),
    prepare: () => run(async () => {
      await api.prepareWorkspace(task.id);
      return 'Your workspace is ready.';
    }),
    open: () => run(async () => (await api.openInAntigravity(task.id)).message),
    validate: runChecks,
  };

  const primary = () => {
    const action = work.action;
    if (!action) return null;
    const style = work.group === 'you' || work.group === 'progress' ? buttonPrimary : buttonSecondary;
    if (action === 'view' || action === 'rules') {
      return url ? (
        <a href={action === 'rules' ? issueUrl || url : url} target="_blank" rel="noreferrer" className={`${style} w-full`}>
          {LABELS[action]}
        </a>
      ) : null;
    }
    const handler = direct[action];
    const blocked = ADMIN_ACTIONS.includes(action) && !isAdmin;
    return (
      <button
        type="button"
        disabled={busy || blocked}
        aria-expanded={handler ? undefined : open}
        onClick={handler || (() => setOpen(!open))}
        className={`${style} w-full`}
      >
        {busy ? 'Working…' : LABELS[action]}
      </button>
    );
  };

  const blockedNote = work.action && ADMIN_ACTIONS.includes(work.action) && !isAdmin;

  return (
    <article className="flex flex-col gap-3.5 border-b border-line-soft px-5 py-4 last:border-b-0">
      <div className="flex flex-wrap items-center gap-x-7 gap-y-3.5">
        <div className="min-w-0 flex-[2_1_18rem]">
          <p className="break-all text-[13px] text-muted">{repo}{number ? `, #${number}` : ''}</p>
          <h3 className="mt-0.5 break-words text-base font-semibold leading-snug">{title}</h3>
          <p className={`mt-1 text-sm font-bold ${TONES[work.tone].text}`}>{work.status}</p>
        </div>
        <div className="min-w-0 flex-[3_1_20rem]">
          <Progress stage={work.stage} tone={work.tone} />
        </div>
        <div className="flex w-full flex-col gap-1.5 sm:w-48">
          {primary()}
          {work.action === 'open' && (
            <button type="button" disabled={busy || !isAdmin} onClick={runChecks} className={`${buttonSecondary} w-full`}>
              Run checks
            </button>
          )}
          <button type="button" aria-expanded={open} onClick={() => setOpen(!open)} className={`${buttonLink} min-h-[36px] justify-center`}>
            {open ? 'Hide details' : 'Details'}
          </button>
        </div>
      </div>

      {blockedNote && <p className="text-sm text-muted">Only an admin can run this step on the server.</p>}

      {open && (
        <div className="flex flex-col gap-3 rounded-lg bg-ground px-4 py-3.5 text-sm">
          {work.action && HELP[work.action] && <p>{HELP[work.action]}</p>}

          {work.action === 'request' && (
            <>
              <textarea
                aria-label="Comment to post on the issue"
                rows={4}
                value={comment}
                onChange={(event) => setComment(event.target.value)}
                className={`${field} py-2`}
              />
              <div>
                <button
                  type="button"
                  disabled={busy || !comment.trim() || !isAdmin}
                  onClick={() => run(async () => {
                    await api.approveAssignment(task.id, comment.trim());
                    return 'Your request was submitted.';
                  })}
                  className={buttonPrimary}
                >
                  Post comment on GitHub
                </button>
                {!isAdmin && <p className="mt-2 text-muted">Only an admin can post from this server. You can copy the text and post it yourself.</p>}
              </div>
            </>
          )}

          {work.action === 'recheck' && task.draft_assignment_comment && (
            <blockquote className="whitespace-pre-wrap rounded-lg border border-line bg-surface px-3 py-2">{task.draft_assignment_comment}</blockquote>
          )}

          {work.action === 'failure' && (
            <>
              {task.blocked_reason && <p className="font-semibold">{task.blocked_reason}</p>}
              {report?.secrets_detected?.length ? <p className="text-bad">Possible secrets: {report.secrets_detected.join(', ')}</p> : null}
              {report?.unrelated_files?.length ? <p className="text-bad">{report.unrelated_files.join(', ')}</p> : null}
              {failed.map((command) => (
                <div key={command.command}>
                  <p className="break-all font-mono text-xs">{command.command} (exit code {command.exit_code})</p>
                  <pre className="mt-1 max-h-56 overflow-auto whitespace-pre-wrap rounded-lg bg-nav p-3 font-mono text-xs text-nav-text">
                    {`${command.stdout}\n${command.stderr}`.trim().slice(-2000) || 'No output.'}
                  </pre>
                </div>
              ))}
              {task.worktree_path && isAdmin && (
                <div>
                  <button type="button" disabled={busy} onClick={runChecks} className={buttonPrimary}>Run checks again</button>
                </div>
              )}
            </>
          )}

          {work.action === 'publish' && isAdmin && (
            <div>
              <button
                type="button"
                disabled={busy}
                onClick={() => run(async () => (await api.publishPR(task.id)).message)}
                className={buttonPrimary}
              >
                Post pull request on GitHub
              </button>
            </div>
          )}

          {task.pr_review_comments?.map((review, index) => (
            <blockquote key={review.id || index} className="rounded-lg border border-line bg-surface px-3 py-2">
              <p className="font-bold">@{review.author}</p>
              <p className="whitespace-pre-wrap break-words">{review.body}</p>
            </blockquote>
          ))}

          {task.branch_name && <p className="break-all font-mono text-xs text-muted">{task.branch_name}</p>}

          <div className="flex flex-wrap items-center gap-x-5 border-t border-line pt-1">
            <button type="button" disabled={busy} onClick={() => run(async () => { await onSyncItem(task.id); return undefined; })} className={buttonLink}>
              Update from GitHub
            </button>
            {issueUrl && <a href={issueUrl} target="_blank" rel="noreferrer" className={buttonLink}>Open issue</a>}
            {task.pr_url && task.pr_url !== issueUrl && (
              <a href={task.pr_url} target="_blank" rel="noreferrer" className={buttonLink}>Open pull request</a>
            )}
            {confirmRemove ? (
              <span className="flex flex-wrap items-center gap-x-4">
                <button type="button" onClick={() => onUntrackItem(task.id)} className={`${buttonLink} text-bad`}>Yes, remove it</button>
                <button type="button" onClick={() => setConfirmRemove(false)} className={buttonLink}>Keep it</button>
              </span>
            ) : (
              <button type="button" onClick={() => setConfirmRemove(true)} className={`${buttonLink} text-bad`}>Remove from My work</button>
            )}
          </div>
        </div>
      )}
    </article>
  );
};
