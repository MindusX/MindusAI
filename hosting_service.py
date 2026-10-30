"""
hosting_service.py
==================
Orchestration du plan d'hébergement :

  1. Nettoyage du nom + réservation en base (UNIQUE). Si pris -> variantes proposées.
  2. Enregistrement de la version (les fichiers restent chez nous).
  3. Création chez le fournisseur par API, puis déploiement.
  4. Test de santé, puis enregistrement de l'adresse réelle.
     Échec -> nouvelle tentative, puis essai chez un 2e fournisseur (s'il existe).
  5. Rollback = redéploiement d'une ancienne version stockée chez nous.
"""

import json
import logging
import re
import secrets
import threading
import time
import unicodedata
from datetime import datetime

from sqlalchemy.exc import IntegrityError

from models import db
from models_hosting import HostedSite, SiteVersion
from hosting_providers import (
    ADAPTERS, ProviderError, NameTakenError, available_providers, provider_variant_name,
)

logger = logging.getLogger(__name__)

# ---------- limites ----------
MAX_FILES = 200
MAX_TOTAL_BYTES = 5 * 1024 * 1024
MAX_ATTEMPTS_PER_PROVIDER = 2
RETRY_DELAY_S = 5
HEALTH_TIMEOUT_S = 300      # un static site Render met 1 à 3 min à builder
HEALTH_INTERVAL_S = 10

RESERVED_NAMES = {
    'www', 'api', 'admin', 'app', 'mail', 'static', 'assets', 'cdn', 'ftp', 'smtp',
    'mindus', 'forge', 'dashboard', 'login', 'support', 'help', 'status', 'blog',
}


# ============================================================
# NOM
# ============================================================
def slugify_name(raw: str) -> str:
    s = unicodedata.normalize('NFKD', raw or '').encode('ascii', 'ignore').decode()
    s = re.sub(r'[^a-z0-9]+', '-', s.lower()).strip('-')
    return s[:40].strip('-')


def validate_slug(slug: str):
    """Retourne None si OK, sinon un message d'erreur."""
    if len(slug) < 3:
        return 'Le nom doit contenir au moins 3 caractères (lettres, chiffres, tirets).'
    if slug in RESERVED_NAMES:
        return 'Ce nom est réservé.'
    return None


def suggest_variants(slug: str, count: int = 4) -> list:
    """Variantes libres (vérifiées en base)."""
    candidates = [f'{slug}-{i}' for i in range(2, 6)]
    candidates += [f'{slug}-{secrets.token_hex(2)}' for _ in range(4)]
    taken = {
        r.name for r in HostedSite.query.filter(HostedSite.name.in_(candidates)).all()
    }
    return [c for c in candidates if c not in taken][:count]


def is_name_available(slug: str) -> bool:
    return HostedSite.query.filter_by(name=slug).first() is None and slug not in RESERVED_NAMES


def reserve_name(user_id: int, slug: str, provider: str):
    """
    Réserve le nom (contrainte UNIQUE = arbitre final en cas de course).
    Retourne le HostedSite, ou None si le nom est déjà pris.
    """
    site = HostedSite(user_id=user_id, name=slug, provider=provider, status='reserved')
    db.session.add(site)
    try:
        db.session.commit()
        return site
    except IntegrityError:
        db.session.rollback()
        return None


# ============================================================
# FICHIERS / VERSIONS
# ============================================================
def clean_files(files) -> list:
    """Valide et normalise [{'path','content'}]. Lève ValueError si invalide."""
    if not isinstance(files, list) or not files:
        raise ValueError('Aucun fichier fourni.')
    if len(files) > MAX_FILES:
        raise ValueError(f'Trop de fichiers (max {MAX_FILES}).')

    out, total, seen = [], 0, set()
    for f in files:
        if not isinstance(f, dict):
            raise ValueError('Format de fichier invalide.')
        path = str(f.get('path', '')).strip().replace('\\', '/').lstrip('/')
        content = f.get('content')
        if not path or not isinstance(content, str):
            raise ValueError('Chaque fichier doit avoir un "path" et un "content" texte.')
        if '..' in path.split('/') or path.startswith('.git/') or path == '.git':
            raise ValueError(f'Chemin interdit : {path}')
        if path in seen:
            raise ValueError(f'Fichier en double : {path}')
        seen.add(path)
        total += len(content.encode('utf-8'))
        if total > MAX_TOTAL_BYTES:
            raise ValueError('Le site dépasse 5 Mo.')
        out.append({'path': path, 'content': content})

    if 'index.html' not in seen:
        raise ValueError('Un site statique doit contenir un fichier index.html à la racine.')
    return out


def save_version(site: HostedSite, files: list, note: str = None) -> SiteVersion:
    last = db.session.query(db.func.max(SiteVersion.version)).filter_by(site_id=site.id).scalar() or 0
    v = SiteVersion(
        site_id=site.id, version=last + 1,
        files_json=json.dumps(files, ensure_ascii=False), note=note,
    )
    db.session.add(v)
    db.session.commit()
    return v


# ============================================================
# ADAPTATEURS (construction avec les tokens de l'utilisateur)
# ============================================================
def _build_adapter(slug: str, user_id: int, github_token: str):
    cls = ADAPTERS.get(slug)
    if not cls:
        raise ProviderError(f'Fournisseur non supporté : {slug}')

    if slug == 'render':
        from plugins_handlers import get_user_connection, get_connection_token
        conn = get_user_connection(user_id, 'render')
        if not conn:
            raise ProviderError("Connectez d'abord Render dans les plugins.")
        return cls(get_connection_token(conn), github_token)

    raise ProviderError(f'Fournisseur non configuré : {slug}')


def resolve_github_token(user_id: int, fallback: str = None) -> str:
    try:
        from handlers import get_user_pat_token
        return get_user_pat_token(user_id, 'github') or fallback or ''
    except Exception:
        return fallback or ''


# ============================================================
# SANTÉ
# ============================================================
def wait_until_healthy(adapter, url: str) -> bool:
    deadline = time.time() + HEALTH_TIMEOUT_S
    while time.time() < deadline:
        if adapter.health(url):
            return True
        time.sleep(HEALTH_INTERVAL_S)
    return False


# ============================================================
# DÉPLOIEMENT ASYNCHRONE
# ============================================================
def start_deploy(app, site_id: int, version: int, user_id: int, github_token: str):
    """Lance le déploiement d'une version dans un thread."""
    t = threading.Thread(
        target=_run_deploy, args=(app, site_id, version, user_id, github_token), daemon=True,
    )
    t.start()
    return t


def _provider_order(preferred: str) -> list:
    others = [p for p in available_providers() if p != preferred]
    return [preferred] + others if preferred in ADAPTERS else others


def _fail(site: HostedSite, message: str):
    site.status = 'failed'
    site.health_ok = False
    site.error_message = (message or 'Erreur inconnue')[:1000]
    db.session.commit()


def _run_deploy(app, site_id: int, version: int, user_id: int, github_token: str):
    with app.app_context():
        try:
            site = HostedSite.query.get(site_id)
            ver = SiteVersion.query.filter_by(site_id=site_id, version=version).first()
            if not site or not ver:
                logger.error(f'hosting: site {site_id} / version {version} introuvable')
                return
            files = ver.files()

            site.status = 'deploying'
            site.error_message = None
            db.session.commit()

            last_error = None
            for provider in _provider_order(site.provider):
                # Changement de fournisseur : on repart de zéro chez le nouveau.
                if site.provider != provider:
                    site.provider = provider
                    site.provider_service_id = None
                    site.provider_project_name = None
                    site.repo_full_name = None
                    site.public_url = None
                    db.session.commit()

                try:
                    adapter = _build_adapter(provider, user_id, github_token)
                except ProviderError as e:
                    last_error = f'{provider}: {e}'
                    logger.warning(f'hosting: {last_error}')
                    continue

                for attempt in range(1, MAX_ATTEMPTS_PER_PROVIDER + 1):
                    try:
                        if not site.provider_service_id:
                            res = _create_with_name_fallback(adapter, site, files)
                            site.provider_service_id = res['service_id']
                            site.repo_full_name = res.get('repo')
                            site.public_url = res.get('url')
                            db.session.commit()
                        else:
                            adapter.deploy(site, files)
                            fresh = adapter.read_url(site.provider_service_id)
                            if fresh:
                                site.public_url = fresh
                                db.session.commit()

                        if not site.public_url:
                            raise ProviderError("Le fournisseur n'a pas renvoyé d'adresse.")

                        if wait_until_healthy(adapter, site.public_url):
                            site.status = 'live'
                            site.health_ok = True
                            site.last_health_at = datetime.utcnow()
                            site.current_version = version
                            site.error_message = None
                            db.session.commit()
                            logger.info(f'✅ hosting: {site.name} en ligne sur {site.public_url}')
                            return

                        raise ProviderError('Le site ne répond pas (test de santé échoué).')

                    except ProviderError as e:
                        db.session.rollback()
                        last_error = f'{provider} (essai {attempt}): {e}'
                        logger.warning(f'hosting: {last_error}')
                        if attempt < MAX_ATTEMPTS_PER_PROVIDER:
                            time.sleep(RETRY_DELAY_S)
                    except Exception as e:  # réseau, timeout...
                        db.session.rollback()
                        last_error = f'{provider} (essai {attempt}): {e}'
                        logger.error(f'hosting: erreur inattendue {last_error}')
                        if attempt < MAX_ATTEMPTS_PER_PROVIDER:
                            time.sleep(RETRY_DELAY_S)

            site = HostedSite.query.get(site_id)
            _fail(site, last_error)

        except Exception as e:
            logger.error(f'❌ hosting: exception critique site {site_id}: {e}')
            try:
                db.session.rollback()
                site = HostedSite.query.get(site_id)
                if site:
                    _fail(site, str(e))
            except Exception:
                pass


def _create_with_name_fallback(adapter, site: HostedSite, files: list) -> dict:
    """Notre nom d'abord ; si le fournisseur le refuse, il garde un nom alternatif de son côté."""
    name = site.provider_project_name or site.name
    for _ in range(3):
        try:
            res = adapter.create_project(name, files)
            site.provider_project_name = name
            return res
        except NameTakenError:
            name = provider_variant_name(site.name)
    raise ProviderError('Le fournisseur refuse tous les noms essayés.')
