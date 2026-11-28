import type { Task } from '../types';

export type Group = 'you' | 'progress' | 'waiting' | 'merged' | 'closed';
export type Tone = 'bad' | 'warn' | 'go' | 'wait' | 'done';
export type Action =
  | 'request' | 'recheck' | 'rules' | 'prepare' | 'open' | 'validate' | 'failure' | 'publish' | 'comments' | 'view';

export const STAGES = ['Picked', 'Coding', 'Checks', 'Review', 'Merged'] as const;

export const GROUPS: ReadonlyArray<{ id: Group; name: string }> = [
  { id: 'you', name: 'Needs you' },
  { id: 'progress', name: 'In progress' },
  { id: 'waiting', name: 'Waiting on others' },
  { id: 'merged', name: 'Merged' },
  { id: 'closed', name: 'Closed' },
];

export interface WorkState {
  group: Group;
  /** Index into STAGES: how far along the task is. */
  stage: number;
  tone: Tone;
  status: string;
  action: Action | null;
}

const state = (group: Group, stage: number, tone: Tone, status: string, action: Action | null): WorkState =>
  ({ group, stage, tone, status, action });

// While these run (or after they fail) the checks matter more than an already open pull request.
const CHECK_STATES = new Set([
  'READY_FOR_VALIDATION', 'VALIDATING', 'VALIDATION_FAILED', 'READY_TO_PUBLISH', 'PUBLISHING', 'PUBLICATION_BLOCKED',
]);

/** Says where a task is, whose turn it is, and the one thing to do next. */
export function describeTask(task: Task): WorkState {
  const workflow = (task.workflow_state || '').toUpperCase();
  const prState = (task.pr_state || '').toLowerCase();
  const hasPr = Boolean(task.pr_number || task.pr_url);

  if (task.pr_merged || prState === 'merged') return state('merged', 4, 'done', 'Merged into the project', 'view');
  if (prState === 'closed' || ['MERGED_OR_CLOSED', 'COMPLETED', 'CANCELLED'].includes(workflow)) {
    const status = workflow === 'CANCELLED' ? 'Cancelled' : hasPr ? 'Closed without merging' : 'Closed';
    return state('closed', hasPr ? 3 : 0, 'wait', status, 'view');
  }

  if (hasPr && !CHECK_STATES.has(workflow)) {
    const review = (task.pr_review_status || '').toUpperCase();
    const ci = (task.pr_ci_status || '').toLowerCase();
    if (review === 'CHANGES_REQUESTED') return state('you', 3, 'warn', 'The maintainer asked for changes', 'comments');
    if (ci === 'failure') return state('you', 3, 'bad', 'Checks failed on GitHub', 'view');
    if (workflow === 'BLOCKED') return state('you', 3, 'bad', task.blocked_reason || 'Blocked', 'failure');
    if (review === 'APPROVED') return state('waiting', 3, 'wait', 'Approved, waiting to be merged', 'view');
    if (ci === 'pending') return state('waiting', 3, 'wait', 'Checks are running on GitHub', 'view');
    return state('waiting', 3, 'wait', ci === 'success' ? 'Checks passed, waiting for review' : 'Waiting for review', 'view');
  }

  switch (workflow) {
    case 'ASSIGNMENT_REQUEST_REQUIRED':
    case 'ASSIGNMENT_REQUIRED':
      return state('you', 0, 'warn', 'Ask the maintainer to assign you', 'request');
    case 'WAITING_FOR_MAINTAINER':
      return state('waiting', 0, 'wait', 'Waiting for a maintainer to assign you', 'recheck');
    case 'POLICY_REVIEW_REQUIRED':
      return state('you', 0, 'warn', "Read the project's rules before you start", 'rules');
    case 'BLOCKED':
      return state('you', 0, 'bad', task.blocked_reason || 'Blocked', 'failure');
    case 'TRACKING':
      return state('waiting', 0, 'wait', 'Watching this issue', 'view');
    case 'SELECTED':
    case 'READY_TO_WORK':
      return state('progress', 0, 'go', 'Ready to start', 'prepare');
    case 'PREPARING':
      return state('progress', 1, 'go', 'Preparing your workspace', null);
    case 'PREPARED':
    case 'WORKSPACE_PREPARED':
    case 'COLLABORATIVE_WORK':
      return state('progress', 1, 'go', 'Your workspace is ready', 'open');
    case 'READY_FOR_VALIDATION':
      return state('progress', 2, 'go', 'Ready for checks', 'validate');
    case 'VALIDATING':
      return state('progress', 2, 'go', 'Checks are running', null);
    case 'VALIDATION_FAILED':
      return state('you', 2, 'bad', 'Checks failed, so publishing is paused', 'failure');
    case 'READY_TO_PUBLISH':
      return state('you', 2, 'go', 'Checks passed. Ready to open a pull request', 'publish');
    case 'PUBLISHING':
      return state('progress', 2, 'go', 'Opening your pull request', null);
    case 'PUBLICATION_BLOCKED':
      return state('you', 2, 'bad', task.blocked_reason || 'Publishing was blocked', 'failure');
    default:
      return state('progress', 0, 'wait', workflow.replace(/_/g, ' ').toLowerCase() || 'Unknown step', 'view');
  }
}

/** Tasks in "My work" order: by group, newest first, empty groups left out. */
export function sortByGroup(tasks: Task[]) {
  return GROUPS.map((group) => ({
    ...group,
    tasks: tasks
      .filter((task) => describeTask(task).group === group.id)
      .sort((a, b) => (b.updated_at || '').localeCompare(a.updated_at || '')),
  })).filter((group) => group.tasks.length > 0);
}
