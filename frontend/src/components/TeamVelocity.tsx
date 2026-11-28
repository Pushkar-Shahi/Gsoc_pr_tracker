import React, { useEffect, useState } from 'react';
import { fetchOrganizations, fetchTeamVelocity } from '../api';
import { TeamVelocityReport } from '../types';
import { panel } from './styles';

/** Team-wide pull request numbers for the active organization, shown folded at the end of My work. */
export const TeamVelocity: React.FC<{ refreshKey: number }> = ({ refreshKey }) => {
  const [report, setReport] = useState<TeamVelocityReport | null>(null);
  const [locked, setLocked] = useState(false);

  useEffect(() => {
    fetchOrganizations()
      .then((orgs) => {
        const active = orgs.find((org) => org.is_active) || orgs[0];
        if (!active) return;
        return fetchTeamVelocity(active.id)
          .then((next) => {
            setReport(next);
            setLocked(false);
          })
          .catch((err: any) => {
            if (err.code === 'TIER_UPGRADE_REQUIRED') setLocked(true);
          });
      })
      .catch(() => null);
  }, [refreshKey]);

  if (!report && !locked) return null;

  const stats: Array<[string, string, string]> = report
    ? [
        ['Merge rate', `${report.merge_rate_pct}%`, `${report.merged_prs} of ${report.total_prs} merged`],
        ['Checks passing', `${report.ci_pass_rate_pct}%`, `${report.open_prs} open pull requests`],
        ['Average time per pull request', `${report.avg_cycle_hours} h`, `${report.total_tasks} tasks`],
        ['Team members', String(report.seat_count), `${report.changes_requested_prs} waiting for changes`],
      ]
    : [];

  return (
    <details className={`${panel} px-5 py-3`}>
      <summary className="flex min-h-[44px] cursor-pointer items-center font-display text-lg font-bold">Team numbers</summary>
      {locked || !report ? (
        <p className="mb-2 rounded-lg bg-warn-soft px-4 py-3 text-sm text-warn">
          Upgrade to <strong>Engineering Team (₹300/mo)</strong> to see your team's pull request numbers.
        </p>
      ) : (
        <div className="mb-2 mt-2 flex flex-col gap-4">
          <dl className="grid grid-cols-2 gap-4 lg:grid-cols-4">
            {stats.map(([name, value, detail]) => (
              <div key={name}>
                <dt className="text-sm text-muted">{name}</dt>
                <dd className="font-display text-2xl font-bold">{value}</dd>
                <dd className="text-xs text-muted">{detail}</dd>
              </div>
            ))}
          </dl>
          {report.contributors.length > 0 && (
            <ul className="divide-y divide-line-soft border-t border-line">
              {report.contributors.slice(0, 6).map((person) => (
                <li key={person.user_id} className="flex flex-wrap justify-between gap-2 py-2.5 text-sm">
                  <span>
                    <strong>@{person.username}</strong> <span className="text-muted">{person.role}</span>
                  </span>
                  <span className="text-muted">
                    {person.tasks_count} tasks, {person.prs_opened} pull requests, {person.prs_merged} merged
                  </span>
                </li>
              ))}
            </ul>
          )}
        </div>
      )}
    </details>
  );
};
