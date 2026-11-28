// Self-check for the rules behind "My work" and the issue panel. Run: npm run check
import assert from 'node:assert/strict';
import { describeTask, sortByGroup } from '../src/utils/workState.ts';
import { fitFactors, safeChecks } from '../src/utils/issueFacts.ts';

const task = (extra: object) => ({ id: 't', workflow_state: 'SELECTED', ...extra }) as any;
const brief = (extra: object) => {
  const { group, stage, action } = describeTask(task(extra));
  return [group, stage, action];
};

assert.deepEqual(brief({ workflow_state: 'ASSIGNMENT_REQUEST_REQUIRED' }), ['you', 0, 'request']);
assert.deepEqual(brief({ workflow_state: 'WAITING_FOR_MAINTAINER' }), ['waiting', 0, 'recheck']);
assert.deepEqual(brief({ workflow_state: 'READY_TO_WORK' }), ['progress', 0, 'prepare']);
assert.deepEqual(brief({ workflow_state: 'COLLABORATIVE_WORK' }), ['progress', 1, 'open']);
assert.deepEqual(brief({ workflow_state: 'ready_for_validation' }), ['progress', 2, 'validate']);
assert.deepEqual(brief({ workflow_state: 'VALIDATION_FAILED' }), ['you', 2, 'failure']);
assert.deepEqual(brief({ workflow_state: 'READY_TO_PUBLISH' }), ['you', 2, 'publish']);
assert.deepEqual(brief({ workflow_state: 'PR_CREATED', pr_number: 4 }), ['waiting', 3, 'view']);
assert.deepEqual(brief({ workflow_state: 'COLLABORATIVE_WORK', pr_number: 4, pr_review_status: 'CHANGES_REQUESTED' }), ['you', 3, 'comments']);
assert.deepEqual(brief({ workflow_state: 'TRACKING', pr_number: 4, pr_ci_status: 'failure' }), ['you', 3, 'view']);
assert.deepEqual(brief({ workflow_state: 'VALIDATION_FAILED', pr_number: 4 }), ['you', 2, 'failure']);
assert.deepEqual(brief({ workflow_state: 'MERGED_OR_CLOSED', pr_number: 4, pr_merged: true }), ['merged', 4, 'view']);
assert.deepEqual(brief({ workflow_state: 'MERGED_OR_CLOSED', pr_number: 4, pr_merged: false }), ['closed', 3, 'view']);
assert.deepEqual(brief({ workflow_state: 'CANCELLED' }), ['closed', 0, 'view']);
assert.equal(describeTask(task({ workflow_state: 'BLOCKED', blocked_reason: 'Issue closed upstream' })).status, 'Issue closed upstream');

const grouped = sortByGroup([
  task({ id: 'old', workflow_state: 'VALIDATION_FAILED', updated_at: '2026-01-01' }),
  task({ id: 'wait', workflow_state: 'WAITING_FOR_MAINTAINER', updated_at: '2026-03-01' }),
  task({ id: 'new', workflow_state: 'READY_TO_PUBLISH', updated_at: '2026-02-01' }),
]);
assert.deepEqual(grouped.map((g) => [g.id, g.tasks.map((t) => t.id)]), [['you', ['new', 'old']], ['waiting', ['wait']]]);

const issue = (extra: object) => ({
  state: 'open', assignees: [], license_status: 'VERIFIED_OSI', policy_status: 'ready',
  repository: { license_spdx: 'MIT', stars_count: 3200 }, estimated_effort_hours: 2, ...extra,
}) as any;

assert.ok(safeChecks(issue({})).every((c) => c.ok));
for (const bad of [
  { state: 'closed' }, { assignees: [{ login: 'a' }] }, { has_open_pr: true }, { linked_pr_count: 1 },
  { is_reserved: true }, { license_status: 'UNKNOWN' }, { license_status: 'NO_LICENSE' },
  { policy_status: 'ASSIGNMENT_REQUIRED' }, { policy_status: 'policy_check_required' },
]) {
  assert.ok(safeChecks(issue(bad)).some((c) => !c.ok), `should warn for ${JSON.stringify(bad)}`);
}

assert.equal(fitFactors(issue({})), null);
const factors = fitFactors(issue({
  ranking_breakdown: { skill_match: 0, clarity_score: 4, repo_health_score: 20, effort_score: 20, reasons: [] },
}))!;
assert.deepEqual(factors.map((f) => [f.name, f.percent, f.strong]), [
  ['Your skills', 0, false], ['Clear description', 16, false], ['Healthy project', 100, true], ['Manageable size', 100, true],
]);
assert.equal(factors[0].note, 'No match with your skills yet.');

console.log('work state checks passed');
