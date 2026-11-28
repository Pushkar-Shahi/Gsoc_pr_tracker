import React, { useState } from 'react';
import { importIssue } from '../api';
import { Issue } from '../types';
import { buttonPrimary, buttonSecondary, field, panel } from './styles';

interface ImportByLinkProps {
  onImported: () => void;
  onOpenDetails: (issue: Issue) => void;
  onSelectIssue: (issueId: string) => Promise<boolean>;
}

/** Paste a GitHub issue link; it is checked and, if it qualifies, added to the list. */
export const ImportByLink: React.FC<ImportByLinkProps> = ({ onImported, onOpenDetails, onSelectIssue }) => {
  const [url, setUrl] = useState('');
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [started, setStarted] = useState(false);
  const [result, setResult] = useState<{ meets_all_conditions: boolean; conditions_checked: any; issue: Issue } | null>(null);

  const submit = async (event: React.FormEvent) => {
    event.preventDefault();
    if (!url.trim()) return;
    setBusy(true);
    setError(null);
    setResult(null);
    setStarted(false);
    try {
      const response = await importIssue(url.trim());
      setResult(response);
      if (response.meets_all_conditions) onImported();
    } catch (err: any) {
      setError((err.message || 'Could not check that link.').replace(/^Condition Validation Failed:\s*/i, ''));
    } finally {
      setBusy(false);
    }
  };

  const found = result?.conditions_checked;
  const facts: Array<[string, string]> = found
    ? [
        ['State', found.is_open ? 'Open' : 'Closed'],
        ['Assignee', found.is_unassigned ? 'Nobody' : 'Already assigned'],
        ['License', found.license_spdx || 'Not reported'],
        ['Your skills', found.skill_match?.length ? found.skill_match.join(', ') : 'No direct match'],
        ['Level', found.difficulty_estimate || 'Not estimated'],
        ['Rules', found.assignment_required ? 'Ask to be assigned first' : 'Ready to work on'],
        ...(result?.issue.repository?.gsoc_org_name
          ? [['GSoC organization', result.issue.repository.gsoc_org_name] as [string, string]]
          : []),
      ]
    : [];

  return (
    <section aria-label="Add an issue by link" className={`${panel} flex flex-col gap-3 p-4`}>
      <form onSubmit={submit} className="flex flex-col gap-2 sm:flex-row sm:items-end">
        <label className="flex flex-1 flex-col gap-1.5 text-sm font-semibold">
          GitHub issue link
          <input
            id="issue-import-url"
            name="issue_import_url"
            type="url"
            required
            autoFocus
            value={url}
            onChange={(event) => setUrl(event.target.value)}
            placeholder="https://github.com/zulip/zulip/issues/123"
            className={`${field} w-full font-normal`}
          />
        </label>
        <button type="submit" disabled={busy} className={buttonPrimary}>
          {busy ? 'Checking…' : 'Check and add'}
        </button>
      </form>

      {error && <p role="alert" className="rounded-lg bg-bad-soft px-4 py-3 text-sm text-bad">{error}</p>}

      {result && (
        <div role="status" className={`flex flex-col gap-3 rounded-lg px-4 py-3 text-sm ${result.meets_all_conditions ? 'bg-ok-soft' : 'bg-warn-soft'}`}>
          <p className={`font-bold ${result.meets_all_conditions ? 'text-ok' : 'text-warn'}`}>
            {result.meets_all_conditions ? 'Added to your list.' : 'Not added: it does not meet your conditions.'}
          </p>
          <dl className="grid gap-x-6 gap-y-1 sm:grid-cols-2">
            {facts.map(([name, value]) => (
              <div key={name} className="flex gap-2">
                <dt className="text-muted">{name}:</dt>
                <dd className="font-semibold">{value}</dd>
              </div>
            ))}
          </dl>
          {found.reasons?.length > 0 && (
            <ul className="list-disc pl-5">
              {found.reasons.map((reason: string) => <li key={reason}>{reason}</li>)}
            </ul>
          )}
          {result.meets_all_conditions && (
            <div className="flex flex-wrap gap-2">
              <button
                type="button"
                disabled={started}
                onClick={async () => setStarted(await onSelectIssue(result.issue.id))}
                className={buttonPrimary}
              >
                {started ? 'Added to My work' : 'Start working on this'}
              </button>
              <button type="button" onClick={() => onOpenDetails(result.issue)} className={buttonSecondary}>View details</button>
            </div>
          )}
        </div>
      )}
    </section>
  );
};
