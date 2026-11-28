"""Earlier versions saved hand-written issues under real repository names. Existing databases may still hold them."""

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.models import Issue
from app.services.discovery_service import retire_issue

# Made-up GitHub id -> made-up title. A row counts only while both match: a real scan may since have written over it.
SAMPLE_ISSUES = {
    6363715530: 'Improve Sidekiq worker concurrency and job monitoring documentation',
    6363715531: 'Export pagination formatting for multi-volume DjVu indexes',
    6363715532: 'Responsive table view for workshop attendee rosters on mobile screens',
    6363715533: 'Campaign dashboard timeline date range filter boundary edge case',
    6363715534: 'CSV export formatting for student article contribution character counts',
    6363715535: 'OCR proofreading text overlay alignment on rotated scanned book pages',
    6363715536: 'Workshop certificate generation preview in PDF viewer modal',
    6363715537: 'Campaign report: rebuilding a published report fails with unhandled exception',
    6363715538: 'Round evaluation score distribution bar chart rendering in juror panel',
    6411254188: "bug(layout-editor): theme refinements like 'change it to dark' are ignored with AI providers",
    6411254189: 'Secure token request helper swallows API errors and hangs connection',
    6411254190: 'Unsafe null destructuring in auth credentials parser on guest logins',
    6420284631: 'Scheduled messages are sent to the old topic after the topic is resolved or renamed',
    6420284632: 'Optimize message rendering performance in web app stream view',
    6420284633: 'Make Redis DB index configurable via REDIS_DB setting',
    6420284634: 'Improve mobile web app responsive view on tablet portrait orientation',
    6420284635: 'Fix avatar fallback image initials calculation for non-Latin usernames',
    6420284636: 'Stream settings permissions audit logging for channel archivals',
    6422411851: 'Fix typo in PropertiesPanel prop name panleBodyData across desktop and child components',
    6422411852: 'Potential v1 auto-layout issue: downstream devices placement offset',
    6422411853: 'Custom wire color selector preview in circuit component toolbar',
    6422610048: 'ActiveRecord::QueryCanceled statement timeout optimization on simulator circuits index',
    6422610049: 'Add export to Verilog netlist validation for nested sub-circuits',
    6422610050: 'Canvas grid snapping precision on high DPI retina displays',
    6422610051: 'User profile starred circuits pagination and sorting by date',
    6432954219: 'Navigation sidebar accessibility and theme variations',
    6432954220: 'Omnichannel live chat widget auto-reconnect on WebSocket drops',
    6432954221: 'Add rate limiting retry headers for incoming webhook integrations',
    6432954222: 'Markdown table code block rendering padding alignment in message list',
    6433233795: 'kolibri-server source package build aborts on `tests/`, which the orig tarball excludes',
    6433233796: 'Improve sync retry logic on intermittent network disconnects',
    6433233797: 'Theme contrast ratio compliance for high-contrast accessibility mode',
    6433233798: 'Offline content sync progress calculation for interrupted large zip bundles',
    6433233799: 'Search index tokenization optimization for multilingual metadata',
    6433233800: 'Add accessible tooltip announcement for screen readers on icon buttons',
    6433233801: 'Channel language_exists and languages actions optimization in content API',
    6433233802: 'Channel export metadata validation for EPUB preview rendering in editor',
}


async def remove_sample_issues(db: AsyncSession) -> None:
    rows = (await db.execute(select(Issue).where(Issue.github_id.in_(list(SAMPLE_ISSUES))))).scalars().all()
    for issue in rows:
        if issue.title == SAMPLE_ISSUES[issue.github_id]:
            await retire_issue(db, issue, "This was sample text, not a real GitHub issue")
    await db.commit()
