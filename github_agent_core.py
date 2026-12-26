"""
github_agent_core.py — Validation des rapports envoyés par l'Action « Mindus Forge GitHub Agent ».
Sans Flask ni base de données (testable seul). Tout ce qui arrive d'un dépôt est considéré comme NON FIABLE.
"""
import json
import re

TASKS = ('code-review', 'security', 'quality', 'tests', 'bug-fix', 'develop', 'docs', 'explain', 'analyze')
STATUSES = ('running', 'success', 'partial', 'failed', 'skipped')
SEVERITIES = ('critical', 'high', 'medium', 'low', 'info')
MAX_REPORT_CHARS = 60_000
MAX_RUNS_PER_USER = 200

_UID = re.compile(r'^[A-Za-z0-9_.-]{8,80}$')
_REPO = re.compile(r'^[A-Za-z0-9](?:[A-Za-z0-9-]{0,38})/[A-Za-z0-9_.-]{1,100}$')
_GITHUB_URL = re.compile(r'^https://github\.com/[A-Za-z0-9_./-]{1,300}$')
_SECRET = re.compile(r'(mf_[A-Za-z0-9_-]{20,}|gh[pousr]_[A-Za-z0-9]{20,}|github_pat_\w{20,}|sk-[A-Za-z0-9_-]{20,}'
                     r'|AKIA[0-9A-Z]{16}|-----BEGIN [A-Z ]*PRIVATE KEY-----[\s\S]*?(?:-----END [A-Z ]*PRIVATE KEY-----|$))')


class ReportError(ValueError):
    def __init__(self, field, message):
        super().__init__(message)
        self.field = field


def scrub(value, limit):
    """Texte borné, sans secrets reconnus ni caractères de contrôle."""
    text = _SECRET.sub('[REDACTED]', str(value or ''))
    text = ''.join(c for c in text if c in '\n\t' or ord(c) >= 32)
    return text[:limit]


def _count(value):
    if isinstance(value, bool) or not isinstance(value, int) or value < 0:
        return 0
    return min(value, 10_000_000)


def _strings(value, items, limit):
    return [scrub(v, limit) for v in value[:items] if isinstance(v, str)] if isinstance(value, list) else []


def _url(value, field):
    if not value:
        return None
    if not isinstance(value, str) or not _GITHUB_URL.match(value) or '..' in value:
        raise ReportError(field, f'"{field}" must be a https://github.com/ URL')
    return value


def clean_report(raw):
    """Ne conserve que les champs connus du rapport."""
    raw = raw if isinstance(raw, dict) else {}
    tests = raw.get('tests') if isinstance(raw.get('tests'), dict) else {}
    findings = []
    for f in (raw.get('findings') or [])[:100] if isinstance(raw.get('findings'), list) else []:
        if not isinstance(f, dict):
            continue
        severity = f.get('severity') if f.get('severity') in SEVERITIES else 'info'
        findings.append({'severity': severity, 'path': scrub(f.get('path'), 300), 'line': _count(f.get('line')),
                         'title': scrub(f.get('title'), 200)})
    report = {
        'files_analyzed': _strings(raw.get('files_analyzed'), 300, 300),
        'files_modified': _strings(raw.get('files_modified'), 100, 300),
        'tests': {'executed': bool(tests.get('executed')), 'passed': _count(tests.get('passed')),
                  'failed': _count(tests.get('failed')), 'command': scrub(tests.get('command'), 200)},
        'findings': findings,
        'recommendations': _strings(raw.get('recommendations'), 30, 500),
    }
    while len(json.dumps(report)) > MAX_REPORT_CHARS and (report['files_analyzed'] or report['findings']):
        report['files_analyzed'] = report['files_analyzed'][:len(report['files_analyzed']) // 2]
        report['findings'] = report['findings'][:max(0, len(report['findings']) - 10)]
    return report


def clean_run(body):
    """Valide le corps de POST /api/v1/github-agent/runs. Lève ReportError."""
    if not isinstance(body, dict):
        raise ReportError('body', 'A JSON object is required')
    run_uid, repo = str(body.get('run_uid') or ''), str(body.get('repository') or '')
    if not _UID.match(run_uid):
        raise ReportError('run_uid', '"run_uid" must be 8 to 80 letters, digits, "-", "_" or "."')
    if not _REPO.match(repo):
        raise ReportError('repository', '"repository" must look like owner/name')
    if body.get('task') not in TASKS:
        raise ReportError('task', '"task" must be one of: ' + ', '.join(TASKS))
    if body.get('status') not in STATUSES:
        raise ReportError('status', '"status" must be one of: ' + ', '.join(STATUSES))
    return {
        'run_uid': run_uid, 'repository': repo, 'task': body['task'], 'status': body['status'],
        'run_url': _url(body.get('run_url'), 'run_url'), 'pr_url': _url(body.get('pr_url'), 'pr_url'),
        'model': scrub(body.get('model'), 100), 'summary': scrub(body.get('summary'), 4000),
        'requests': _count(body.get('requests')), 'credits_charged': _count(body.get('credits_charged')),
        'tokens': _count(body.get('tokens')), 'report': clean_report(body.get('report')),
    }
