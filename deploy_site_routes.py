"""
deploy_site_routes.py
=====================
Page /deploy-website : page simple (même style que /plugins) qui sert à
créer un site, le déployer et afficher le lien de mise en ligne.

Cette page ne contient AUCUNE logique serveur de déploiement : elle appelle
les endpoints qui existent déjà.

  POST /api/gemini/chat/extract-files            -> fichiers d'une réponse IA   (routes.py)
  GET  /api/hosting/check-name?name=...          -> disponibilité du nom        (hosting_routes.py)
  POST /api/hosting/sites                        -> réserve + déploie (202)     (hosting_routes.py)
  GET  /api/hosting/sites/<id>                   -> statut (polling)            (hosting_routes.py)
  GET  /api/hosting/sites                        -> mes sites                   (hosting_routes.py)
  POST /api/hosting/sites/<id>/redeploy          -> nouvelle version            (hosting_routes.py)
  GET  /s/<name>                                 -> lien stable                 (hosting_routes.py)

Enregistrement (app.py) :
    from deploy_site_routes import register_deploy_site_route
    register_deploy_site_route(app)
"""

import logging

from flask import render_template, redirect, url_for, session

logger = logging.getLogger(__name__)


def register_deploy_site_route(app):
    """Enregistre la route /deploy-website (page HTML)."""
    from handlers import login_required, is_admin_user

    # Évite un double enregistrement si la fonction est appelée deux fois.
    if 'deploy_site_page' in app.view_functions:
        return

    @app.route('/deploy-website')
    @login_required
    def deploy_site_page():
        """Page « Deploy a website » de Mindus Forge."""
        try:
            user_id = session.get('user_id')
            user_email = None

            try:
                from models import User
                if user_id:
                    user = User.query.get(user_id)
                    if user:
                        email = user.custom_email or user.email
                        if email and '@users.noreply.github.com' not in email:
                            user_email = email
            except Exception as e:
                logger.warning(f"[deploy_site_page] Impossible de charger l'email: {e}")

            if not user_email:
                user_email = session.get('user_email')

            user_info = {
                'id': user_id,
                'email': user_email,
                'name': session.get('user_name'),
                'platform': session.get('user_platform'),
                'avatar': session.get('user_avatar'),
                'username': session.get('username'),
                'is_admin': is_admin_user(user_id) if user_id else False,
            }

            return render_template('deploy_site.html', user=user_info)

        except Exception as e:
            logger.error(f"❌ Erreur dans deploy_site_page: {e}")
            import traceback
            traceback.print_exc()
            return redirect(url_for('dashboard'))

    logger.info("🌐✅ Route /deploy-website enregistrée")
