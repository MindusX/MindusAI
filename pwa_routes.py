"""
pwa_routes.py - Application installable (PWA) + page de téléchargement.

Routes :
  GET /manifest.webmanifest   manifeste de l'application
  GET /sw.js                  service worker (servi à la racine pour couvrir tout le site)
  GET /offline                page affichée hors connexion
  GET /download               page avec les boutons Android / iPhone / ordinateur

Variables d'environnement optionnelles (quand l'app sera publiée sur les stores) :
  ANDROID_STORE_URL   lien Google Play  -> le bouton Android ouvre le store
  IOS_STORE_URL       lien App Store    -> le bouton iPhone ouvre le store
  PWA_VERSION         à changer pour forcer la mise à jour du cache (défaut : 1)
"""
import os
from flask import Blueprint, current_app, jsonify, make_response, render_template

pwa_bp = Blueprint('pwa', __name__)

THEME_COLOR = '#0a0a0a'


def _pwa_version():
    return os.environ.get('PWA_VERSION', '2').strip() or '1'


@pwa_bp.route('/manifest.webmanifest')
def manifest():
    data = {
        'id': '/',
        'name': 'Mindus Forge',
        'short_name': 'Mindus Forge',
        'description': 'Generate complete projects from a single prompt.',
        'start_url': '/dashboard?source=pwa',
        'scope': '/',
        'display': 'standalone',
        'orientation': 'any',
        'background_color': THEME_COLOR,
        'theme_color': THEME_COLOR,
        'categories': ['productivity', 'developer', 'business'],
        'icons': [
            {'src': '/static/pwa/icon-192.png', 'sizes': '192x192', 'type': 'image/png', 'purpose': 'any'},
            {'src': '/static/pwa/icon-512.png', 'sizes': '512x512', 'type': 'image/png', 'purpose': 'any'},
            {'src': '/static/pwa/icon-maskable-512.png', 'sizes': '512x512', 'type': 'image/png', 'purpose': 'maskable'},
        ],
        'shortcuts': [
            {'name': 'Dashboard', 'url': '/dashboard?source=pwa',
             'icons': [{'src': '/static/pwa/icon-192.png', 'sizes': '192x192'}]},
            {'name': 'Messages', 'url': '/messages?source=pwa',
             'icons': [{'src': '/static/pwa/icon-192.png', 'sizes': '192x192'}]},
        ],
    }
    resp = make_response(jsonify(data))
    resp.headers['Content-Type'] = 'application/manifest+json; charset=utf-8'
    resp.headers['Cache-Control'] = 'public, max-age=3600'
    return resp


@pwa_bp.route('/sw.js')
def service_worker():
    path = os.path.join(current_app.static_folder, 'pwa', 'sw.js')
    with open(path, 'r', encoding='utf-8') as f:
        code = f.read().replace('__PWA_VERSION__', _pwa_version())
    resp = make_response(code)
    resp.headers['Content-Type'] = 'application/javascript; charset=utf-8'
    # Le navigateur doit toujours revérifier le service worker
    resp.headers['Cache-Control'] = 'no-cache, no-store, must-revalidate'
    resp.headers['Service-Worker-Allowed'] = '/'
    return resp


@pwa_bp.route('/offline')
def offline():
    return render_template('offline.html')


@pwa_bp.route('/download')
def download():
    return render_template(
        'download.html',
        android_store_url=os.environ.get('ANDROID_STORE_URL', '').strip(),
        ios_store_url=os.environ.get('IOS_STORE_URL', '').strip(),
    )
