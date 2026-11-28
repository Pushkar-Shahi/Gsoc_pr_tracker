import type { Issue } from '../types';

export interface Check {
  ok: boolean;
  text: string;
}

/** What is known, as of the last scan, about whether an issue is free to take. */
export function safeChecks(issue: Issue): Check[] {
  const assigned = (issue.assignees?.length ?? 0) > 0;
  const hasPr = Boolean(
    issue.has_open_pr || (issue.linked_pr_count ?? 0) > 0 || issue.linked_prs?.some((pr) => pr.state === 'open')
  );
  const license = issue.repository?.license_spdx;
  const checks: Check[] = [
    issue.state === 'open' ? { ok: true, text: 'The issue is open' } : { ok: false, text: 'The issue is closed' },
    assigned ? { ok: false, text: 'Someone is already assigned' } : { ok: true, text: 'Nobody is assigned' },
    hasPr ? { ok: false, text: 'A pull request is already open' } : { ok: true, text: 'No pull request found' },
  ];
  if (issue.license_status === 'VERIFIED_OSI') {
    checks.push({ ok: true, text: license && license !== 'NOASSERTION' ? `License: ${license}` : 'Open source license' });
  } else {
    checks.push({ ok: false, text: issue.license_status === 'NO_LICENSE' ? 'No license found' : 'License needs a look' });
  }
  if (issue.is_reserved) checks.push({ ok: false, text: issue.reservation_reason || 'Reserved by a maintainer' });
  if (issue.policy_status === 'ASSIGNMENT_REQUIRED') {
    checks.push({ ok: false, text: 'A maintainer has to assign you first' });
  } else if (issue.policy_status === 'policy_check_required') {
    checks.push({ ok: false, text: "Read the project's contribution rules" });
  }
  return checks;
}

export interface FitFactor {
  name: string;
  percent: number;
  strong: boolean;
  note: string;
}

/** The four parts of the ranking score in plain words. Null when the issue has not been scored. */
export function fitFactors(issue: Issue): FitFactor[] | null {
  const score = issue.ranking_breakdown;
  if (!score || typeof score.skill_match !== 'number') return null;
  const factor = (name: string, got: number, max: number, note: string): FitFactor => ({
    name,
    percent: Math.max(0, Math.min(100, Math.round((got / max) * 100))),
    strong: got / max >= 0.5,
    note,
  });
  const skills = score.matched_skills?.join(', ');
  const stars = issue.repository?.stars_count;
  const hours = issue.estimated_effort_hours;
  return [
    factor('Your skills', score.skill_match, 35,
      skills ? `You know ${skills}.` : score.skill_match > 0 ? 'Partly matches your skills.' : 'No match with your skills yet.'),
    factor('Clear description', score.clarity_score, 25,
      score.clarity_score >= 12.5 ? 'The task is explained well.' : 'Little detail. Ask a question first.'),
    factor('Healthy project', score.repo_health_score, 20,
      typeof stars === 'number' ? `${stars.toLocaleString()} stars.` : 'No project data yet.'),
    factor('Manageable size', score.effort_score, 20,
      hours ? `About ${hours} hours of work.` : 'Size not estimated.'),
  ];
}
