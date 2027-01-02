"""
hosting_routes.py
=================
Blueprint /api/hosting pour héberger les sites générés par Mindus Forge.

  GET  /api/hosting/check-name?name=...        -> disponibilité + variantes
  GET  /api/hosting/providers                  -> hébergeurs disponibles (Render, Vercel, Netlify, Cloudflare Pages) + connecté ou non
  POST /api/hosting/sites                      -> réserve le nom, déploie (202)
  GET  /api/hosting/sites                      -> mes sites
  GET  /api/hosting/sites/<id>                 -> statut (à interroger en boucle)
  POST /api/hosting/sites/<id>/redeploy        -> nouvelle version
  POST /api/hosting/sites/<id>/rollback        -> retour à une version stockée
  GET  /api/hosting/sites/<id>/versions        -> historique des versions
  POST /api/hosting/sites/<id>/edit            -> l'IA met le site à jour (202 + job)
  GET  /api/hosting/sites/<id>/edit/<job_id>   -> progression de la mise à jour
  GET  /api/hosting/sites/<id>/edit/latest     -> dernière mise à jour (reprise après rechargement)
  GET  /api/hosting/edit-jobs/active           -> mise à jour à montrer au retour de l'utilisateur
  DELETE /api/hosting/sites/<id>               -> retire le site (hébergement + plateforme), dépôt Git conservé
  GET  /api/hosting/sites/<id>/logs            -> LOGS RENDER (build + application) + diagnostic (?type=all|build|app&minutes=60&lines=120)
  GET  /api/hosting/sites/<id>/doctor          -> tours du docteur de déploiement (diagnostic, action, logs) ; ?logs=1 pour le détail
  POST /api/hosting/sites/<id>/doctor          -> lance la réparation automatique : lit les logs, l'IA corrige, redéploie jusqu'à la mise en ligne (202)
  GET  /s/<name>                               -> redirection vers l'adresse actuelle
"""

import logging
from functools import wraps

from datetime import datetime, timedelta

from flask import Blueprint, request, jsonify, session, current_app, redirect, abort, Response

from models import db
from models_hosting import HostedSite, SiteVersion, SiteEditJob
from hosting_providers import available_providers, PROVIDER_LABELS, PROVIDER_PREFERENCE
from hosting_service import (
    slugify_name, validate_slug, suggest_variants, reserve_name, clean_files,
    save_version, start_deploy, resolve_github_token, pick_provider, connected_providers,
)

logger = logging.getLogger(__name__)

hosting_bp = Blueprint('hosting', __name__)


def api_login_required(f):
    @wraps(f)
    def wrapper(*args, **kwargs):
        if not session.get('user_id'):
            return jsonify({'success': False, 'error': 'Non authentifié'}), 401
        return f(*args, **kwargs)
    return wrapper


def _err(msg, code=400, **extra):
    return jsonify({'success': False, 'error': msg, **extra}), code


def _is_busy(site) -> bool:
    """Déploiement réellement en cours (un statut figé depuis 20 min ne compte plus)."""
    return (site.status == 'deploying' and site.updated_at is not None
            and site.updated_at > datetime.utcnow() - timedelta(minutes=20))


EDIT_STALE_AFTER = timedelta(minutes=25)


def _running_edit(site_id):
    """Mise à jour réellement en cours pour ce site (une tâche figée depuis 25 min ne compte plus)."""
    return (SiteEditJob.query
            .filter(SiteEditJob.site_id == site_id, SiteEditJob.status == 'running',
                    SiteEditJob.updated_at > datetime.utcnow() - EDIT_STALE_AFTER)
            .order_by(SiteEditJob.id.desc()).first())


def _my_site(site_id):
    return HostedSite.query.filter_by(id=site_id, user_id=session.get('user_id')).first()


# ------------------------------------------------------------
@hosting_bp.route('/api/hosting/check-name', methods=['GET'])
@api_login_required
def check_name():
    slug = slugify_name(request.args.get('name', ''))
    problem = validate_slug(slug)
    if problem:
        return _err(problem, 400, slug=slug)
    taken = HostedSite.query.filter_by(name=slug).first() is not None
    return jsonify({
        'success': True, 'slug': slug, 'available': not taken,
        'suggestions': suggest_variants(slug) if taken else [],
    })


# ------------------------------------------------------------
@hosting_bp.route('/api/hosting/providers', methods=['GET'])
@api_login_required
def list_providers():
    """Hébergeurs proposés sur la page « Deploy a website », avec l'état de connexion de l'utilisateur."""
    user_id = session['user_id']
    try:
        connected = set(connected_providers(user_id))
    except Exception as e:
        logger.warning(f'hosting: connexions illisibles: {e}')
        connected = set()
    providers = [{'slug': s, 'label': PROVIDER_LABELS.get(s, s), 'connected': s in connected,
                  'needs_github': s == 'render'}
                 for s in PROVIDER_PREFERENCE if s in available_providers()]
    return jsonify({'success': True, 'providers': providers, 'default': pick_provider(user_id)})


# ------------------------------------------------------------
@hosting_bp.route('/api/hosting/sites', methods=['POST'])
@api_login_required
def create_site():
    data = request.get_json(silent=True) or {}
    user_id = session['user_id']

    slug = slugify_name(data.get('name', ''))
    problem = validate_slug(slug)
    if problem:
        return _err(problem, 400)

    requested = (data.get('provider') or '').strip().lower()
    if requested and requested not in available_providers():
        return _err(f'Fournisseur non supporté : {requested}', 400,
                    providers=available_providers())
    provider = pick_provider(user_id, requested)

    try:
        files = clean_files(data.get('files'))
    except ValueError as e:
        return _err(str(e), 400)

    site = reserve_name(user_id, slug, provider)
    if site is None:
        return _err('Ce nom est déjà pris.', 409, slug=slug, suggestions=suggest_variants(slug))

    try:
        version = save_version(site, files, note='Version initiale')
    except Exception as e:
        db.session.rollback()
        logger.error(f'hosting: save_version: {e}')
        db.session.delete(HostedSite.query.get(site.id))
        db.session.commit()
        return _err("Impossible d'enregistrer le site.", 500)

    github_token = resolve_github_token(user_id, session.get('access_token'))
    start_deploy(current_app._get_current_object(), site.id, version.version, user_id, github_token)

    return jsonify({
        'success': True, 'site': site.to_dict(),
        'status_url': f'/api/hosting/sites/{site.id}',
    }), 202


# ------------------------------------------------------------
@hosting_bp.route('/api/hosting/sites', methods=['GET'])
@api_login_required
def list_sites():
    sites = (HostedSite.query.filter_by(user_id=session['user_id'])
             .order_by(HostedSite.created_at.desc()).all())
    running = {}
    if sites:
        rows = (SiteEditJob.query
                .filter(SiteEditJob.site_id.in_([x.id for x in sites]), SiteEditJob.status == 'running',
                        SiteEditJob.updated_at > datetime.utcnow() - EDIT_STALE_AFTER).all())
        running = {j.site_id: j.id for j in rows}
    out = []
    for x in sites:
        d = x.to_dict()
        d['edit_job_id'] = running.get(x.id)          # mise à jour IA en cours (suivi après rechargement)
        out.append(d)
    return jsonify({'success': True, 'sites': out})


@hosting_bp.route('/api/hosting/sites/<int:site_id>', methods=['GET'])
@api_login_required
def get_site(site_id):
    site = _my_site(site_id)
    if not site:
        return _err('Site introuvable', 404)
    return jsonify({'success': True, 'site': site.to_dict()})


@hosting_bp.route('/api/hosting/sites/<int:site_id>/versions', methods=['GET'])
@api_login_required
def list_versions(site_id):
    site = _my_site(site_id)
    if not site:
        return _err('Site introuvable', 404)
    return jsonify({'success': True, 'versions': [
        {'version': v.version, 'note': v.note,
         'created_at': v.created_at.isoformat() if v.created_at else None,
         'is_current': v.version == site.current_version}
        for v in site.versions.all()
    ]})


# ------------------------------------------------------------
@hosting_bp.route('/api/hosting/sites/<int:site_id>/redeploy', methods=['POST'])
@api_login_required
def redeploy(site_id):
    site = _my_site(site_id)
    if not site:
        return _err('Site introuvable', 404)
    if _is_busy(site):
        return _err('Un déploiement est déjà en cours.', 409)

    data = request.get_json(silent=True) or {}
    try:
        files = clean_files(data.get('files'))
    except ValueError as e:
        return _err(str(e), 400)

    version = save_version(site, files, note=(data.get('note') or 'Mise à jour')[:255])
    github_token = resolve_github_token(site.user_id, session.get('access_token'))
    start_deploy(current_app._get_current_object(), site.id, version.version, site.user_id, github_token)
    return jsonify({'success': True, 'site': site.to_dict(), 'version': version.version}), 202


@hosting_bp.route('/api/hosting/sites/<int:site_id>/rollback', methods=['POST'])
@api_login_required
def rollback(site_id):
    site = _my_site(site_id)
    if not site:
        return _err('Site introuvable', 404)
    if _is_busy(site):
        return _err('Un déploiement est déjà en cours.', 409)

    data = request.get_json(silent=True) or {}
    try:
        target = int(data.get('version'))
    except (TypeError, ValueError):
        return _err('Numéro de version invalide.', 400)

    old = SiteVersion.query.filter_by(site_id=site.id, version=target).first()
    if not old:
        return _err('Version introuvable.', 404)

    # Le retour arrière est une NOUVELLE version identique à l'ancienne (historique conservé).
    version = save_version(site, old.files(), note=f'Retour à la version {target}')
    github_token = resolve_github_token(site.user_id, session.get('access_token'))
    start_deploy(current_app._get_current_object(), site.id, version.version, site.user_id, github_token)
    return jsonify({'success': True, 'site': site.to_dict(), 'version': version.version}), 202


# ------------------------------------------------------------
# MISE À JOUR PAR L'IA
# ------------------------------------------------------------
@hosting_bp.route('/api/hosting/sites/<int:site_id>/edit', methods=['POST'])
@api_login_required
def edit_site(site_id):
    site = _my_site(site_id)
    if not site:
        return _err('Site introuvable', 404)
    if site.status != 'live' or not site.provider_service_id:
        return _err("Seul un site en ligne peut être mis à jour.", 409)
    if _is_busy(site) or _running_edit(site.id):
        return _err('Une mise à jour ou un déploiement est déjà en cours pour ce site.', 409)

    data = request.get_json(silent=True) or {}
    instructions = (data.get('instructions') or '').strip()
    if len(instructions) < 5:
        return _err('Décrivez la modification ou la fonctionnalité souhaitée.', 400)
    if len(instructions) > 4000:
        return _err('La demande est trop longue (4000 caractères maximum).', 400)

    user_id = session['user_id']
    try:
        from payments_handlers import get_user_credits
        if get_user_credits(user_id) <= 0:
            return jsonify({'success': False, 'error': 'No forge credits remaining. Please upgrade your plan.',
                            'code': 'INSUFFICIENT_CREDITS', 'upgrade_url': '/pricing'}), 402
    except Exception as e:
        logger.warning(f'hosting: vérification des crédits impossible: {e}')

    github_token = resolve_github_token(user_id, session.get('access_token'))
    if not github_token and site.provider == 'render':      # seul Render déploie depuis un dépôt GitHub
        return _err("Connectez GitHub (Plugins) : le dépôt du site doit être lu et mis à jour.", 400)

    from site_editor import start_edit
    model_id = (data.get('model_id') or '').strip() or None
    job = start_edit(current_app._get_current_object(), site.id, user_id, instructions, github_token, model_id)
    return jsonify({'success': True, 'job': job.to_dict()}), 202


@hosting_bp.route('/api/hosting/sites/<int:site_id>/edit/latest', methods=['GET'])
@api_login_required
def edit_latest(site_id):
    site = _my_site(site_id)
    if not site:
        return _err('Site introuvable', 404)
    job = SiteEditJob.query.filter_by(site_id=site.id).order_by(SiteEditJob.id.desc()).first()
    return jsonify({'success': True, 'job': job.to_dict() if job else None})


@hosting_bp.route('/api/hosting/sites/<int:site_id>/edit/<int:job_id>', methods=['GET'])
@api_login_required
def edit_status(site_id, job_id):
    site = _my_site(site_id)
    if not site:
        return _err('Site introuvable', 404)
    job = SiteEditJob.query.filter_by(id=job_id, site_id=site.id).first()
    if not job:
        return _err('Mise à jour introuvable', 404)
    d = job.to_dict()
    if job.status == 'running' and job.updated_at < datetime.utcnow() - EDIT_STALE_AFTER:
        d['status'], d['error'] = 'failed', "La mise à jour s'est interrompue. Votre site n'a pas été modifié."
    d['site'] = site.to_dict()
    return jsonify({'success': True, 'job': d})


@hosting_bp.route('/api/hosting/edit-jobs/active', methods=['GET'])
@api_login_required
def active_edit_job():
    """Dernière mise à jour par l'IA à montrer au retour de l'utilisateur : en cours, ou terminée
    sans qu'il l'ait vue (jusqu'à 6 h)."""
    uid = session['user_id']
    job = (SiteEditJob.query
           .filter(SiteEditJob.user_id == uid, SiteEditJob.seen.is_(False),
                   SiteEditJob.created_at > datetime.utcnow() - timedelta(hours=6))
           .order_by(SiteEditJob.id.desc()).first())
    if not job:
        return jsonify({'success': True, 'job': None})
    site = HostedSite.query.get(job.site_id)
    d = job.to_dict()
    if job.status == 'running' and job.updated_at < datetime.utcnow() - EDIT_STALE_AFTER:
        d['status'], d['error'] = 'failed', "La mise à jour s'est interrompue. Votre site n'a pas été modifié."
    d['site'] = site.to_dict() if site else None
    return jsonify({'success': True, 'job': d})


@hosting_bp.route('/api/hosting/edit-jobs/<int:job_id>/ack', methods=['POST'])
@api_login_required
def ack_edit_job(job_id):
    """Résultat vu par l'utilisateur : il ne lui sera plus remontré."""
    SiteEditJob.query.filter_by(id=job_id, user_id=session['user_id']).update({'seen': True})
    db.session.commit()
    return jsonify({'success': True})


# ------------------------------------------------------------
# SUPPRESSION DÉFINITIVE
# ------------------------------------------------------------
@hosting_bp.route('/api/hosting/sites/<int:site_id>', methods=['DELETE'])
@api_login_required
def delete_site_route(site_id):
    site = _my_site(site_id)
    if not site:
        return _err('Site introuvable', 404)
    if (request.get_json(silent=True) or {}).get('confirm') is not True:
        return _err('Confirmation requise pour une suppression définitive.', 400)
    if _is_busy(site) or _running_edit(site.id):
        return _err('Un déploiement ou une mise à jour est en cours : réessayez dans un instant.', 409)

    user_id = session['user_id']
    github_token = resolve_github_token(user_id, session.get('access_token'))
    from site_editor import delete_site
    result = delete_site(site, user_id, github_token)
    if not result['success']:
        return jsonify(result), 502
    return jsonify(result), 200


# ------------------------------------------------------------
# LOGS RENDER + DOCTEUR DE DÉPLOIEMENT
# ------------------------------------------------------------
@hosting_bp.route('/api/hosting/sites/<int:site_id>/logs', methods=['GET'])
@api_login_required
def site_logs(site_id):
    """Logs actuels du service chez Render (build + application), secrets masqués, avec diagnostic de l'erreur."""
    site = _my_site(site_id)
    if not site:
        return _err('Site introuvable', 404)
    kind = request.args.get('type', 'all')
    try:
        minutes = int(request.args.get('minutes', 60))
        lines = int(request.args.get('lines', 120))
    except ValueError:
        return _err('Paramètres invalides', 400)
    import deploy_doctor
    out = deploy_doctor.read_logs(site, session['user_id'], kind=kind, minutes=minutes, lines=lines)
    if not out['ok']:
        return _err(out['error'] or 'Logs indisponibles', 502, deploys=out.get('deploys', []))
    return jsonify({'success': True, **out})


@hosting_bp.route('/api/hosting/sites/<int:site_id>/doctor', methods=['GET'])
@api_login_required
def doctor_status(site_id):
    site = _my_site(site_id)
    if not site:
        return _err('Site introuvable', 404)
    import deploy_doctor
    from models_hosting import DeployLog
    with_logs = request.args.get('logs') == '1'
    rows = (DeployLog.query.filter_by(site_id=site.id).order_by(DeployLog.id.desc()).limit(12).all())
    return jsonify({'success': True, 'status': site.status, 'message': site.error_message,
                    'rounds': [r.to_dict(with_logs=with_logs) for r in reversed(rows)]})


@hosting_bp.route('/api/hosting/sites/<int:site_id>/doctor', methods=['POST'])
@api_login_required
def doctor_start(site_id):
    site = _my_site(site_id)
    if not site:
        return _err('Site introuvable', 404)
    if (site.provider or '') != 'render' or not site.provider_service_id:
        return _err("La réparation automatique ne fonctionne que pour un backend hébergé chez Render.", 400)
    if _running_edit(site.id):
        return _err('Une mise à jour est en cours : réessayez dans un instant.', 409)
    import deploy_doctor
    if not deploy_doctor.start_heal(current_app._get_current_object(), site.id, session['user_id']):
        return _err('Une réparation est déjà en cours pour ce site.', 409)
    return jsonify({'success': True, 'status': 'deploying',
                    'message': 'Réparation lancée : lecture des logs Render, correction par l\'IA et redéploiement.'}), 202


# ------------------------------------------------------------
@hosting_bp.route('/s/<name>', methods=['GET'])
def site_redirect(name):
    """
    Routeur : renvoie vers l'adresse actuelle du site (aucune coupure quand
    le fournisseur ou l'adresse change). 302 tant que l'adresse peut bouger ;
    passer à 301 une fois le domaine définitif en place.
    """
    site = HostedSite.query.filter_by(name=slugify_name(name)).first()
    if not site:
        abort(404)
    if site.status == 'live' and site.public_url:
        return redirect(site.public_url, code=302)
    if site.status in ('reserved', 'deploying'):
        html = ('<!doctype html><meta charset="utf-8"><meta http-equiv="refresh" content="15">'
                '<meta name="viewport" content="width=device-width,initial-scale=1">'
                '<title>Mise en ligne en cours</title>'
                '<body style="font-family:system-ui;text-align:center;padding:15vh 1rem">'
                '<h1>Ce site est en cours de mise en ligne…</h1>'
                '<p>Cela prend généralement 1 à 3 minutes. Cette page se rafraîchit toute seule.</p></body>')
        return Response(html, status=202, mimetype='text/html')
    abort(404)
