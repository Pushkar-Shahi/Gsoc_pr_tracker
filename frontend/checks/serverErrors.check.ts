// Self-check: a real build never makes data up when the server refuses or cannot be reached. Run: npm run check
import assert from 'node:assert/strict';
import { fileURLToPath } from 'node:url';
import { createServer } from 'vite';

const storage = new Map<string, string>([['issuetopr_github_token', 'left-over-from-an-old-version']]);
globalThis.localStorage = {
  getItem: (key: string) => storage.get(key) ?? null,
  setItem: (key: string, value: string) => void storage.set(key, String(value)),
  removeItem: (key: string) => void storage.delete(key),
} as Storage;

const json = (status: number, body: unknown) => () =>
  new Response(JSON.stringify(body), { status, headers: { 'content-type': 'application/json' } });
const refused = json(403, { detail: 'Only an admin can do that.' });
const offline = (): Response => { throw new TypeError('fetch failed'); };
let answer: () => Response = refused;
const requested: string[] = [];
globalThis.fetch = (async (url: unknown) => { requested.push(String(url)); return answer(); }) as typeof fetch;

const vite = await createServer({
  configFile: false,
  root: fileURLToPath(new URL('..', import.meta.url)),
  appType: 'custom',
  logLevel: 'silent',
  server: { middlewareMode: true, hmr: false, ws: false, watch: null },
  optimizeDeps: { noDiscovery: true },
});
const api: any = await vite.ssrLoadModule('/src/api.ts');

const link = 'https://github.com/owner/repo/issues/1';
const calls: Record<string, () => Promise<unknown>> = {
  fetchIssues: () => api.fetchIssues({}),
  fetchIssue: () => api.fetchIssue('x'),
  fetchLiveIssueAvailability: () => api.fetchLiveIssueAvailability('x'),
  importIssue: () => api.importIssue(link),
  reconcileIssues: () => api.reconcileIssues(),
  completeIssue: () => api.completeIssue('x'),
  deleteIssue: () => api.deleteIssue('x'),
  clearInboxIssues: () => api.clearInboxIssues(),
  fetchDiscoveryStatus: () => api.fetchDiscoveryStatus(),
  getCronStatus: () => api.getCronStatus(),
  triggerCronRunNow: () => api.triggerCronRunNow(),
  fetchTasks: () => api.fetchTasks(),
  fetchTask: () => api.fetchTask('x'),
  syncPRStatus: () => api.syncPRStatus('x'),
  fetchSettings: () => api.fetchSettings(),
  updateSettings: () => api.updateSettings({ github_token: 'typed-token', github_username: 'someone' }),
  fetchAuditLogs: () => api.fetchAuditLogs(),
  clearAuditLogs: () => api.clearAuditLogs(),
  deleteAuditLog: () => api.deleteAuditLog('x'),
  trackItem: () => api.trackItem(link),
  syncAllTracker: () => api.syncAllTracker(),
  untrackItem: () => api.untrackItem('x'),
  fetchTrackerStats: () => api.fetchTrackerStats(),
  removeAllTracked: () => api.removeAllTracked(),
  importAuthorPRs: () => api.importAuthorPRs('someone'),
  getRunners: () => api.getRunners(),
  registerRunner: () => api.registerRunner('laptop'),
  deleteRunner: () => api.deleteRunner('x'),
  loginWithPassword: () => api.loginWithPassword('long-enough-password', 'a@example.com'),
  signupWithEmail: () => api.signupWithEmail('a@example.com', 'long-enough-password'),
};

const problems: string[] = [];
for (const [reply, expected] of [[refused, /Only an admin can do that/], [offline, /Could not reach the server/]] as const) {
  for (const [name, call] of Object.entries(calls)) {
    answer = reply;
    requested.length = 0;
    try {
      await assert.rejects(call, expected);
      assert.ok(requested.every((url) => url.startsWith('/')), `asked ${requested.join(', ')}`);
    } catch (err: any) {
      problems.push(`${name} (${expected.source}): ${err.message.split('\n')[0]}`);
    }
  }
}

assert.deepEqual(problems, []);
assert.equal(storage.has('issuetopr_github_token'), false, 'the GitHub token is never kept in the browser');
assert.equal(storage.has('issuetopr_token') || [...storage.values()].some((v) => v.startsWith('client_session_')), false, 'no made-up sign-in');

// A sign-in the app invented is not accepted.
api.setAuthToken('client_session_1');
answer = offline;
assert.equal(await api.verifyAuth(), false);

// An empty answer from the server is an answer.
answer = json(200, { items: [], total: 0, page: 1, total_pages: 0, coverage_status: {} });
assert.deepEqual((await api.fetchIssues({})).items, []);
answer = json(200, []);
assert.deepEqual(await api.fetchAuditLogs(), []);

// The saved copy of My work is shown only when the server cannot be reached.
answer = json(200, [{ id: 'real' }]);
await api.fetchTasks();
answer = offline;
assert.deepEqual(await api.fetchTasks(), [{ id: 'real' }]);
answer = refused;
await assert.rejects(api.fetchTasks(), /Only an admin/);

// No payment details are built in.
answer = offline;
assert.equal((await api.fetchUpiConfig()).upi_vpa, '');

await vite.close();
console.log('server error checks passed');
