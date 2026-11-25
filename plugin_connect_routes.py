# -*- coding: utf-8 -*-
"""
plugin_connect_routes.py — Page de connexion dédiée d'un plugin + routes OAuth (« Install » comme dans ChatGPT).

  GET /plugins/connect/<slug>                    page de connexion (logo, permissions, bouton « Continuer »)
  GET /api/plugins/<slug>/oauth/start            redirige vers la page d'autorisation officielle de la plateforme
  GET /api/plugins/oauth/callback/<slug>         retour de la plateforme (échange du code, enregistrement)
  GET /api/plugins/<slug>/connect-info           mode de connexion (oauth / token) + permissions
  GET /api/plugins/oauth/setup                   (admin) état de configuration de chaque plateforme + adresses de retour
"""
import logging

from flask import Blueprint, jsonify, redirect, render_template, request, session
from handlers import login_required

import plugin_oauth
from plugins_config import get_plugin_config
from plugins_handlers import get_user_connection

logger = logging.getLogger(__name__)

plugin_connect_bp = Blueprint('plugin_connect', __name__)


def _uid():
    return session.get('user_id')


def _is_admin() -> bool:
    try:
        from handlers import is_admin_user
        return bool(_uid() and is_admin_user(_uid()))
    except Exception:
        return False


def _host_url() -> str:
    return request.host_url


# ------------------------------------------------------------------ page de connexion
@plugin_connect_bp.route('/plugins/connect/<slug>', methods=['GET'])
@login_required
def plugin_connect_page(slug):
    cfg = get_plugin_config(slug)
    if not cfg:
        return redirect('/plugins')
    info = plugin_oauth.connect_info(slug, cfg, _host_url())
    conn = None
    try:
        c = get_user_connection(_uid(), slug)
        if c and c.is_active:
            conn = {'account_name': c.account_name or '', 'connected_at': c.connected_at.strftime('%Y-%m-%d') if c.connected_at else ''}
    except Exception as e:
        logger.warning(f'plugin_connect_page({slug}): {e}')
    return render_template(
        'plugin_connect.html', info=info, connected=conn,
        return_to=plugin_oauth.safe_return_to(request.args.get('return_to')),
        popup=(request.args.get('popup') == '1'),
        error=(request.args.get('error') or '')[:80], is_admin=_is_admin())


# ------------------------------------------------------------------ étape 1 : vers la plateforme
@plugin_connect_bp.route('/api/plugins/<slug>/oauth/start', methods=['GET'])
@login_required
def plugin_oauth_start(slug):
    popup = request.args.get('popup') == '1'
    ret = plugin_oauth.safe_return_to(request.args.get('return_to'))
    try:
        url = plugin_oauth.start_authorization(session, _uid(), slug, _host_url(), ret, popup)
    except ValueError as e:
        code = str(e) or 'oauth_unavailable'
        return redirect(f'/plugins/connect/{slug}?error={code}' + ('&popup=1' if popup else ''))
    return redirect(url)


# ------------------------------------------------------------------ étape 2 : retour de la plateforme
@plugin_connect_bp.route('/api/plugins/oauth/callback/<slug>', methods=['GET'])
@login_required
def plugin_oauth_callback(slug):
    cfg = get_plugin_config(slug) or {}
    name = cfg.get('name') or slug
    try:
        res = plugin_oauth.complete_authorization(session, _uid(), slug, request.args.to_dict(), _host_url())
        return render_template('plugin_oauth_done.html', ok=True, slug=slug, name=name, account=res.get('account', ''),
                               return_to=res.get('return_to') or '/plugins', popup=res.get('popup', True), error='')
    except plugin_oauth.OAuthError as e:
        logger.warning(f'[PluginOAuth] {slug}: {e.code}')
        return render_template('plugin_oauth_done.html', ok=False, slug=slug, name=name, account='', return_to='/plugins',
                               popup=True, error=e.message or e.code), 400
    except Exception as e:                                                  # jamais de trace technique côté utilisateur
        logger.error(f'[PluginOAuth] callback {slug}: {type(e).__name__}: {e}')
        return render_template('plugin_oauth_done.html', ok=False, slug=slug, name=name, account='', return_to='/plugins',
                               popup=True, error='Something went wrong while connecting. Please try again.'), 500


# ------------------------------------------------------------------ infos JSON
@plugin_connect_bp.route('/api/plugins/<slug>/connect-info', methods=['GET'])
@login_required
def plugin_connect_info(slug):
    cfg = get_plugin_config(slug)
    if not cfg:
        return jsonify({'success': False, 'error': 'Unknown plugin'}), 404
    info = plugin_oauth.connect_info(slug, cfg, _host_url())
    if not _is_admin():
        info.pop('redirect_uri', None)
    return jsonify({'success': True, 'info': info})


@plugin_connect_bp.route('/api/plugins/oauth/setup', methods=['GET'])
@login_required
def plugin_oauth_setup():
    if not _is_admin():
        return jsonify({'success': False, 'error': 'Admin only'}), 403
    rows = plugin_oauth.setup_report(_host_url())
    return jsonify({'success': True, 'ready': sum(1 for r in rows if r['ready']), 'total': len(rows), 'providers': rows})
