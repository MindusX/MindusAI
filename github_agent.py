"""
github_agent.py — Intégration de « Mindus Forge GitHub Agent » (GitHub Action) dans la plateforme.

• API (clé API, mêmes droits, quotas et enveloppe que le reste de /api/v1) :
    POST /api/v1/github-agent/runs              l'Action crée ou met à jour une exécution
    GET  /api/v1/github-agent/runs              liste
    GET  /api/v1/github-agent/runs/<id>         détail
• Web (session) : page /github-agent et ses deux routes internes.

L'IA elle-même passe par POST /api/v1/chat/completions : crédits, limites et coûts sont ceux déjà en place.
Ce module doit être importé AVANT app.register_blueprint(api_public_bp).
"""
import json
import logging
from datetime import datetime

from flask import Blueprint, g, jsonify, render_template, request, session

import api_public_routes as public
from github_agent_core import MAX_RUNS_PER_USER, STATUSES, TASKS, ReportError, clean_run

logger = logging.getLogger(__name__)
_TAG = 'GitHub Agent'
if not any(name == _TAG for name, _ in public.API_TAGS):
    public.API_TAGS.append((_TAG, 'Task status and reports sent by the Mindus Forge GitHub Action.'))


def _payload(run, detail=False):
    data = {
        'id': run.id, 'run_uid': run.run_uid, 'repository': run.repository, 'task': run.task, 'status': run.status,
        'run_url': run.run_url, 'pr_url': run.pr_url, 'model': run.model, 'requests': run.requests,
        'credits_charged': run.credits_charged, 'tokens': run.tokens,
        'created_at': run.created_at.isoformat() + 'Z' if run.created_at else None,
        'updated_at': run.updated_at.isoformat() + 'Z' if run.updated_at else None,
    }
    if detail:
        data['summary'] = run.summary or ''
        try:
            data['report'] = json.loads(run.report_json or '{}')
        except ValueError:
            data['report'] = {}
    return data


def _mine(user_id):
    from models import GitHubAgentRun
    return GitHubAgentRun.query.filter_by(user_id=user_id)


def save_run(user_id, clean):
    """Crée ou met à jour (idempotent sur run_uid). Retourne (exécution, créée)."""
    from models import GitHubAgentRun, db
    run = _mine(user_id).filter_by(run_uid=clean['run_uid']).first()
    created = run is None
    if created:
        run = GitHubAgentRun(user_id=user_id, run_uid=clean['run_uid'], created_at=datetime.utcnow())
    for field in ('repository', 'task', 'status', 'run_url', 'pr_url', 'model', 'summary', 'requests',
                  'credits_charged', 'tokens'):
        setattr(run, field, clean[field])
    run.report_json = json.dumps(clean['report'])
    run.updated_at = datetime.utcnow()
    try:
        if created:
            db.session.add(run)
        db.session.commit()
        if created:                                     # historique borné par compte
            for old in _mine(user_id).order_by(GitHubAgentRun.created_at.desc()).offset(MAX_RUNS_PER_USER).all():
                db.session.delete(old)
            db.session.commit()
    except Exception:
        db.session.rollback()
        raise
    return run, created


def _list(user_id, limit, offset, repository=''):
    from models import GitHubAgentRun
    query = _mine(user_id)
    if repository:
        query = query.filter_by(repository=repository)
    total = query.count()
    rows = query.order_by(GitHubAgentRun.created_at.desc()).offset(offset).limit(limit).all()
    return rows, total


_EXAMPLE = {'run_uid': 'gh-123456789-1', 'repository': 'octo/demo', 'task': 'code-review', 'status': 'success',
            'summary': '2 findings', 'requests': 3, 'credits_charged': 0, 'tokens': 5200,
            'report': {'findings': [{'severity': 'high', 'path': 'app.py', 'line': 12, 'title': 'SQL injection'}]}}


@public.endpoint(
    'POST', '/github-agent/runs', tag=_TAG, scope='write', status=200,
    summary='Create or update a GitHub Agent run',
    description='Called by the GitHub Action to publish status and report. Idempotent on "run_uid". '
                'Credit and token figures are informational; billing is done by the chat endpoint.',
    body={'required': True, 'fields': [
        {'name': 'run_uid', 'type': 'string', 'required': True, 'description': 'Unique id of the run.'},
        {'name': 'repository', 'type': 'string', 'required': True, 'description': 'owner/name'},
        {'name': 'task', 'type': 'string', 'required': True, 'description': ', '.join(TASKS)},
        {'name': 'status', 'type': 'string', 'required': True, 'description': ', '.join(STATUSES)},
        {'name': 'report', 'type': 'object', 'required': False, 'description': 'Files, tests, findings, recommendations.'},
    ], 'example': _EXAMPLE},
    response={'id': 1, 'created': True},
)
def github_agent_save_run():
    try:
        clean = clean_run(public._json_body())
    except ReportError as e:
        raise public.ApiValidationError(str(e), details={'field': e.field})
    run, created = save_run(g.api_user.id, clean)
    return public.api_success({'id': run.id, 'created': created})


@public.endpoint(
    'GET', '/github-agent/runs', tag=_TAG, scope='read', testable=True, paginated=True,
    summary='List your GitHub Agent runs',
    params=[public._LIMIT, public._OFFSET,
            public._P('repository', 'query', 'string', 'Filter on owner/name.')],
    response={'runs': []},
)
def github_agent_list_runs():
    limit, offset = public._page_args()
    rows, total = _list(g.api_user.id, limit, offset, (request.args.get('repository') or '').strip())
    return public.api_success({'runs': [_payload(r) for r in rows]},
                              meta=public._page_meta(limit, offset, total))


@public.endpoint(
    'GET', '/github-agent/runs/{run_id}', tag=_TAG, scope='read', errors=(404,),
    summary='Get one GitHub Agent run',
    params=[public._P('run_id', 'path', 'integer', 'Run id.', required=True)],
    response={'id': 1},
)
def github_agent_get_run(run_id):
    run = _mine(g.api_user.id).filter_by(id=run_id).first()
    if not run:
        return public.api_error('Run not found', status_code=404, error_code='NOT_FOUND')
    return public.api_success(_payload(run, detail=True))


# ============================================================
# PAGE WEB (session du site)
# ============================================================
github_agent_web_bp = Blueprint('github_agent_web', __name__)


@github_agent_web_bp.route('/github-agent')
def page():
    from handlers import login_required

    @login_required
    def render():
        from models import User
        return render_template('github_agent.html', user=User.query.get(session['user_id']))

    return render()


def _session_user():
    return session.get('user_id')


@github_agent_web_bp.route('/api/github-agent/runs')
def web_runs():
    if not _session_user():
        return jsonify({'error': 'login required'}), 401
    rows, total = _list(_session_user(), 50, 0)
    return jsonify({'runs': [_payload(r) for r in rows], 'total': total})


@github_agent_web_bp.route('/api/github-agent/runs/<int:run_id>', methods=['GET', 'DELETE'])
def web_run(run_id):
    if not _session_user():
        return jsonify({'error': 'login required'}), 401
    # L'en-tête personnalisé impose une requête « preflight » : un autre site ne peut pas supprimer à votre place.
    if request.method == 'DELETE' and request.headers.get('X-Requested-With') != 'mindus-forge':
        return jsonify({'error': 'forbidden'}), 403
    run = _mine(_session_user()).filter_by(id=run_id).first()
    if not run:
        return jsonify({'error': 'not found'}), 404
    if request.method == 'DELETE':
        from models import db
        db.session.delete(run)
        db.session.commit()
        return jsonify({'deleted': True})
    return jsonify(_payload(run, detail=True))


def init_github_agent(app):
    """À appeler une fois au démarrage, avant l'enregistrement de api_public_bp."""
    app.register_blueprint(github_agent_web_bp)
