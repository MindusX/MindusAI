"""
hosting_monitor.py
==================
Surveillance et auto-réparation des sites hébergés. Un cycle toutes les
HOSTING_MONITOR_INTERVAL secondes (défaut 600) :

  1. REPRISE : un déploiement resté « deploying » (ou « reserved ») trop longtemps
     — redémarrage du serveur, thread perdu — est relancé depuis la dernière version.
  2. SANTÉ : chaque site « live » est testé. Après 3 échecs d'affilée il est
     redéployé automatiquement depuis la version stockée chez nous.

Plusieurs workers gunicorn peuvent lancer ce moniteur : un verrou PostgreSQL
(advisory lock) garantit qu'un seul exécute le cycle à la fois.
"""

import logging
import os
import threading
import time
from datetime import datetime, timedelta

from sqlalchemy import text

from models import db
from models_hosting import HostedSite, SiteVersion
from hosting_providers import BaseAdapter
from hosting_service import start_deploy, resolve_github_token

logger = logging.getLogger(__name__)

LOCK_KEY = 727_001
STUCK_AFTER = timedelta(minutes=20)
FAILURES_BEFORE_HEAL = 3
BATCH = 50

_started = False


def _latest_version(site_id: int):
    return (SiteVersion.query.filter_by(site_id=site_id)
            .order_by(SiteVersion.version.desc()).first())


def run_cycle(app):
    """Un cycle complet. Retourne (relancés, réparés)."""
    relaunched = healed = 0
    now = datetime.utcnow()

    # 1. Déploiements bloqués
    stuck = HostedSite.query.filter(
        HostedSite.status.in_(('deploying', 'reserved')),
        HostedSite.updated_at < now - STUCK_AFTER,
    ).limit(BATCH).all()
    for site in stuck:
        ver = _latest_version(site.id)
        if not ver:
            site.status = 'failed'
            site.error_message = 'Aucune version enregistrée.'
            db.session.commit()
            continue
        site.status = 'deploying'
        site.error_message = None
        db.session.commit()
        start_deploy(app, site.id, ver.version, site.user_id, resolve_github_token(site.user_id))
        relaunched += 1
        logger.warning(f'🔁 hosting: reprise du déploiement bloqué de {site.name}')

    # 2. Santé des sites en ligne (les moins récemment testés d'abord)
    live = (HostedSite.query.filter_by(status='live')
            .filter(HostedSite.public_url.isnot(None))
            .order_by(HostedSite.last_health_at.asc().nullsfirst())
            .limit(BATCH).all())
    checker = BaseAdapter()
    for site in live:
        cur = SiteVersion.query.filter_by(site_id=site.id, version=site.current_version).first() or _latest_version(site.id)
        dynamic = bool(cur and (cur.note or '').startswith('dynamic:'))      # projet avec backend (service web Render)
        # Backend : toute réponse sous 500 prouve que le serveur tourne (« / » peut rediriger vers /login ou répondre 404).
        ok = checker.health(site.public_url, lenient=dynamic)
        site.last_health_at = datetime.utcnow()
        if ok:
            site.health_ok = True
            site.consecutive_failures = 0
        else:
            site.health_ok = False
            site.consecutive_failures = (site.consecutive_failures or 0) + 1
            if dynamic:
                # Pas de redéploiement automatique d'un backend : une clé manquante ferait tourner des builds en boucle.
                # L'état « ne répond pas » est enregistré ; l'utilisateur corrige ses variables chez Render.
                site.consecutive_failures = min(site.consecutive_failures, FAILURES_BEFORE_HEAL)
                db.session.commit()
                continue
            if site.consecutive_failures >= FAILURES_BEFORE_HEAL:
                ver = SiteVersion.query.filter_by(
                    site_id=site.id, version=site.current_version).first() or _latest_version(site.id)
                if ver:
                    site.status = 'deploying'
                    site.consecutive_failures = 0
                    db.session.commit()
                    start_deploy(app, site.id, ver.version, site.user_id,
                                 resolve_github_token(site.user_id))
                    healed += 1
                    logger.warning(f'🩹 hosting: {site.name} ne répond plus, redéploiement automatique')
                    continue
        db.session.commit()
    return relaunched, healed


def _loop(app, interval: int):
    time.sleep(60)  # laisse l'application finir de démarrer
    while True:
        conn = None
        try:
            with app.app_context():
                conn = db.engine.connect()
                got = conn.execute(text('SELECT pg_try_advisory_lock(:k)'), {'k': LOCK_KEY}).scalar()
                if got:
                    try:
                        r, h = run_cycle(app)
                        if r or h:
                            logger.info(f'hosting monitor: {r} repris, {h} réparés')
                    finally:
                        conn.execute(text('SELECT pg_advisory_unlock(:k)'), {'k': LOCK_KEY})
        except Exception as e:
            logger.error(f'❌ hosting monitor: {e}')
            try:
                db.session.rollback()
            except Exception:
                pass
        finally:
            if conn is not None:
                try:
                    conn.close()
                except Exception:
                    pass
        time.sleep(interval)


def start_monitor(app):
    """Démarre le moniteur une seule fois par processus."""
    global _started
    if _started or os.environ.get('HOSTING_MONITOR', '1') == '0':
        return
    _started = True
    interval = max(60, int(os.environ.get('HOSTING_MONITOR_INTERVAL', '600')))
    threading.Thread(target=_loop, args=(app, interval), daemon=True, name='hosting-monitor').start()
    logger.info(f'🩺 hosting monitor démarré (toutes les {interval}s)')
