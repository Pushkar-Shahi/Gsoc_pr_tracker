import React, { useState } from 'react';
import { AlertTriangle, Check, ChevronLeft, ExternalLink, Lock } from 'lucide-react';
import { Issue, Task } from '../types';
import { fitFactors, safeChecks } from '../utils/issueFacts';
import { buttonLink, buttonPrimary, buttonSecondary } from './styles';

interface IssuePanelProps {
  issue: Issue;
  task?: Task;
  isAdmin: boolean;
  isStarting: boolean;
  isHiding: boolean;
  onStart: () => void;
  onHide?: () => void;
  onOpenDetails: () => void;
  onOpenMyWork: () => void;
  /** Phones show the panel full screen and need a way back. */
  onBack: () => void;
}

/** Everything needed to decide on one issue. Give it `key={issue.id}` so it resets between issues. */
export const IssuePanel: React.FC<IssuePanelProps> = ({
  issue, task, isAdmin, isStarting, isHiding, onStart, onHide, onOpenDetails, onOpenMyWork, onBack,
}) => {
  const [confirmingHide, setConfirmingHide] = useState(false);
  const checks = safeChecks(issue);
  const safe = checks.every((check) => check.ok);
  const factors = fitFactors(issue);
  const started = Boolean(task || issue.active_task);
  const body = issue.ai_summary || issue.body || '';
  const summary = body.length > 360 ? `${body.slice(0, 360).trimEnd()}…` : body;
  const labels = (issue.labels || []).map((label) => (typeof label === 'object' ? label.name : label)).slice(0, 4);
  const checkedOn = issue.last_verified_at ? new Date(issue.last_verified_at).toLocaleDateString() : null;
  const steps = [
    ...(issue.policy_status === 'ASSIGNMENT_REQUIRED' ? ['You ask the maintainer to assign you'] : []),
    'A branch is created for you',
    'You write the fix in Antigravity',
    'Tests and a secret scan check your changes',
    'You open the pull request',
  ];

  const actions = started ? (
    <div className="flex flex-wrap items-center gap-3">
      <span role="status" className="font-bold text-ok">Added to My work</span>
      <button type="button" onClick={onOpenMyWork} className={buttonPrimary}>See your next step</button>
    </div>
  ) : confirmingHide ? (
    <div className="flex flex-wrap items-center gap-3">
      <span className="text-sm font-semibold">Hide this issue for good?</span>
      <button type="button" onClick={onHide} disabled={isHiding} className={buttonSecondary}>
        {isHiding ? 'Hiding…' : 'Yes, hide it'}
      </button>
      <button type="button" onClick={() => setConfirmingHide(false)} className={buttonLink}>Keep it</button>
    </div>
  ) : (
    <div className="flex flex-wrap items-center gap-3">
      <button type="button" onClick={onStart} disabled={isStarting} className={`${buttonPrimary} min-h-[48px] flex-1 px-6 text-base sm:flex-none`}>
        {isStarting ? 'Adding…' : 'Start working on this'}
      </button>
      {onHide && (
        <button type="button" onClick={() => setConfirmingHide(true)} className={`${buttonSecondary} min-h-[48px]`}>
          Hide this issue
        </button>
      )}
    </div>
  );

  return (
    <article aria-label="Selected issue" className="flex min-h-full flex-col lg:min-h-0">
      <div className="sticky top-0 z-10 bg-nav px-2 py-2 text-white lg:hidden">
        <button type="button" onClick={onBack} className="flex min-h-[44px] items-center gap-1 rounded-lg px-2 text-sm font-bold">
          <ChevronLeft className="h-5 w-5" aria-hidden="true" />
          Back to issues
        </button>
      </div>

      <div className="flex flex-1 flex-col gap-6 p-5 sm:p-6">
        <header className="flex flex-col gap-3">
          <div className="flex flex-wrap items-center justify-between gap-x-3 text-sm">
            <span className="flex min-w-0 items-center gap-1.5 break-all text-muted">
              {issue.repository?.is_private && <Lock className="h-3.5 w-3.5 shrink-0" aria-label="Private repository" />}
              {issue.repository?.full_name || 'Unknown repository'}, issue #{issue.issue_number}
            </span>
            <a href={issue.html_url} target="_blank" rel="noreferrer" className={buttonLink}>
              Read it on GitHub
              <ExternalLink className="h-3.5 w-3.5" aria-hidden="true" />
            </a>
          </div>
          <h2 className="break-words font-display text-2xl font-bold leading-snug">{issue.title}</h2>
          {summary && <p className="whitespace-pre-line break-words text-[15px] text-ink-soft">{summary}</p>}
          {labels.length > 0 && (
            <ul aria-label="Labels" className="flex flex-wrap gap-2">
              {labels.map((label) => (
                <li key={label} className="rounded-full border border-line px-3 py-1 text-xs text-muted">{label}</li>
              ))}
            </ul>
          )}
        </header>

        <div className="hidden lg:block">{actions}</div>

        <section className={`rounded-xl px-4 py-3.5 ${safe ? 'bg-ok-soft' : 'bg-warn-soft'}`}>
          <h3 className={`mb-2 text-[15px] font-bold ${safe ? 'text-ok' : 'text-warn'}`}>
            {safe ? 'Safe to start' : 'Check before you start'}
          </h3>
          <ul className="grid gap-x-4 gap-y-1.5 text-sm sm:grid-cols-2">
            {checks.map((check) => (
              <li key={check.text} className="flex items-start gap-2">
                {check.ok ? (
                  <Check className="mt-0.5 h-4 w-4 shrink-0 text-ok" strokeWidth={3} aria-label="Passed" />
                ) : (
                  <AlertTriangle className="mt-0.5 h-4 w-4 shrink-0 text-warn" aria-label="Warning" />
                )}
                <span className={check.ok ? '' : 'font-semibold'}>{check.text}</span>
              </li>
            ))}
          </ul>
          <p className="mt-2 text-xs text-muted">
            From the last scan{checkedOn ? ` on ${checkedOn}` : ''}. Open the issue on GitHub to confirm.
          </p>
        </section>

        <section className="flex flex-col gap-3">
          <div className="flex items-baseline justify-between gap-3">
            <h3 className="text-[15px] font-bold">Why it fits you</h3>
            {issue.ranking_score > 0 && <span className="text-sm font-bold">{Math.round(issue.ranking_score)} out of 100</span>}
          </div>
          {factors ? (
            factors.map((factor) => (
              <div key={factor.name} className="flex flex-wrap items-center gap-x-3.5 gap-y-1">
                <span className="w-36 text-sm font-semibold">{factor.name}</span>
                <span className="h-2 w-24 overflow-hidden rounded-full bg-track" aria-hidden="true">
                  <span className={`block h-2 ${factor.strong ? 'bg-ok' : 'bg-warn'}`} style={{ width: `${factor.percent}%` }} />
                </span>
                <span className="min-w-0 flex-1 basis-44 text-sm text-muted">{factor.note}</span>
              </div>
            ))
          ) : issue.ranking_breakdown?.reasons?.length ? (
            <ul className="list-disc pl-5 text-sm text-muted">
              {issue.ranking_breakdown.reasons.map((reason) => <li key={reason}>{reason}</li>)}
            </ul>
          ) : (
            <p className="text-sm text-muted">
              {issue.ranking_score > 0 ? 'The reasons behind this score have not been recorded.' : 'This issue has not been scored yet.'}
            </p>
          )}
        </section>

        <section className="flex flex-col gap-3 border-t border-line pt-5">
          <h3 className="text-[15px] font-bold">What happens after you start</h3>
          <ol>
            {steps.map((step, index) => (
              <li key={step} className="flex gap-3">
                <span className="flex flex-col items-center" aria-hidden="true">
                  <span className={`mt-1 h-3.5 w-3.5 rounded-full border-2 ${
                    index === 0 ? 'border-primary bg-primary' : index === steps.length - 1 ? 'border-merged' : 'border-line-strong'
                  }`} />
                  {index < steps.length - 1 && <span className="w-0.5 flex-1 bg-line-strong" />}
                </span>
                <span className={`text-sm ${index < steps.length - 1 ? 'pb-3.5' : ''}`}>
                  {step}
                  {step === 'A branch is created for you' && task?.branch_name && (
                    <span className="block break-all font-mono text-xs text-muted">{task.branch_name}</span>
                  )}
                </span>
              </li>
            ))}
          </ol>
          {!isAdmin && (
            <p className="text-sm text-muted">An admin runs the workspace, check and publishing steps on the server.</p>
          )}
          <div>
            <button type="button" onClick={onOpenDetails} className={buttonLink}>Project rules and full details</button>
          </div>
        </section>
      </div>

      <div className="sticky bottom-0 border-t border-line bg-surface px-4 py-3 pb-[max(0.75rem,env(safe-area-inset-bottom))] lg:hidden">
        {actions}
      </div>
    </article>
  );
};
