"""
hosting_service.py
==================
Orchestration du plan d'hébergement :

  1. Nettoyage du nom + réservation en base (UNIQUE). Si pris -> variantes proposées.
  2. Enregistrement de la version (les fichiers restent chez nous).
  3. Création chez le fournisseur par API, puis déploiement.
  4. Test de santé, puis enregistrement de l'adresse réelle.
     Échec -> nouvelle tentative, puis essai chez un autre fournisseur CONNECTÉ (s'il y en a un).

Fournisseurs : Render (via un dépôt GitHub dédié), Vercel, Netlify, Cloudflare Pages (envoi direct des fichiers).
Un fournisseur est choisi par l'utilisateur ; sans choix, on prend le premier qu'il a connecté (voir pick_provider).
  5. Rollback = redéploiement d'une ancienne version stockée chez nous.
"""

import json
import logging
import os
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
    ADAPTERS, ProviderError, NameTakenError, PrivateSiteError, available_providers, provider_variant_name,
    PROVIDER_PREFERENCE, PROVIDER_LABELS,
)

logger = logging.getLogger(__name__)

# ---------- limites ----------
MAX_FILES = 200
MAX_TOTAL_BYTES = 5 * 1024 * 1024
MAX_ATTEMPTS_PER_PROVIDER = 2
RETRY_DELAY_S = 5
HEALTH_TIMEOUT_S = 300      # un static site Render met 1 à 3 min à builder
HEALTH_TIMEOUT_DYNAMIC_S = 900   # un backend (pip install + démarrage à froid) peut demander 5 à 10 min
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
def has_static_entry(files) -> bool:
    """Le site a-t-il un index.html à la racine (point d'entrée obligatoire d'un site statique) ?"""
    return any(isinstance(f, dict) and f.get('path') == 'index.html' for f in files or [])


_ENTRY_DIRS = ('public', 'dist', 'build', 'site', 'www', 'docs', 'src', 'static', 'templates', 'app')
_ENTRY_NAMES = ('home', 'main', 'accueil', 'landing', 'site', 'app', 'platform', 'plateforme', 'default')


def repair_static_entry(files: list) -> list:
    """L'IA n'a pas écrit index.html à la racine : on le retrouve au lieu d'échouer.
    1) un index.html dans un sous-dossier (public/, dist/...) remonte à la racine ;
    2) sinon la meilleure page .html devient index.html (copie, l'original reste)."""
    paths = [f['path'] for f in files]
    for d in _ENTRY_DIRS:
        if f'{d}/index.html' in paths:
            pre = d + '/'
            moved = [dict(f, path=f['path'][len(pre):]) if f['path'].startswith(pre) else f for f in files]
            names = [f['path'] for f in moved]
            if len(names) == len(set(names)):
                return moved
    pages = [f for f in files if f['path'].lower().endswith(('.html', '.htm')) and '/' not in f['path']]
    if not pages:
        pages = [f for f in files if f['path'].lower().endswith(('.html', '.htm'))]
    if pages:
        def rank(f):
            base = f['path'].rsplit('/', 1)[-1].rsplit('.', 1)[0].lower()
            return (0 if base in _ENTRY_NAMES else 1, -len(f.get('content') or ''))
        best = sorted(pages, key=rank)[0]
        return list(files) + [{'path': 'index.html', 'content': best['content']}]
    return files


def clean_files(files, require_index: bool = True) -> list:
    """Valide et normalise [{'path','content'}]. Lève ValueError si invalide.
    require_index=False pour un projet avec backend (pas de index.html à la racine)."""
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
        entry = {'path': path, 'content': content}
        if f.get('encoding') == 'base64':          # fichier binaire conservé tel quel (image, police...)
            entry['encoding'] = 'base64'
        out.append(entry)

    if require_index and 'index.html' not in seen:
        out = repair_static_entry(out)
        seen = {f['path'] for f in out}
    if require_index and 'index.html' not in seen:
        raise ValueError('Un site statique doit contenir un fichier index.html à la racine.')
    if require_index:
        try:
            import site_images, site_kit
            out, _i = site_images.ensure_images(out)             # au moins 5 images en ligne, sans image cassée (idempotent)
            out, _k = site_kit.apply_kit(out)                    # design pro + icônes + anti-débordement, idempotent
        except Exception as e:
            logger.warning(f"Kit de design ignoré: {e}")
    try:
        import forge_autofix
        out, _notes = forge_autofix.fix_text_encoding(out)       # texte lisible (UTF-8) + <meta charset> sur chaque page
    except Exception as e:
        logger.warning(f"Contrôle d'encodage ignoré: {e}")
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
class NotConnectedError(ProviderError):
    """L'utilisateur n'a pas connecté ce fournisseur dans les plugins."""


def _build_adapter(slug: str, user_id: int, github_token: str):
    cls = ADAPTERS.get(slug)
    if not cls:
        raise ProviderError(f'Fournisseur non supporté : {slug}')

    from plugins_handlers import get_user_connection, get_connection_token
    label = PROVIDER_LABELS.get(slug, slug)
    conn = get_user_connection(user_id, slug)
    if slug in PLATFORM_KEY_ENV:
        # Jeton du compte de l'utilisateur, sinon jeton de la plateforme (aucune configuration pour l'utilisateur).
        key = get_connection_token(conn) if conn else platform_key(slug)
        if not key:
            raise NotConnectedError(f'Connect {label} in Plugins first.')
        return cls(key)
    if not conn:
        raise NotConnectedError(f'Connect {label} in Plugins first.')
    token = get_connection_token(conn)

    if slug == 'render':
        return cls(token, github_token)
    if slug == 'cloudflare':
        return cls(token, getattr(conn, 'account_id', None))
    if slug in ('vercel', 'netlify'):
        return cls(token)

    raise ProviderError(f'Fournisseur non configuré : {slug}')


# Hébergeurs statiques dont la PLATEFORME peut fournir le jeton (variable d'environnement sur Render) :
# l'utilisateur publie son site sans connecter de compte. Son propre jeton (Plugins) reste prioritaire.
PLATFORM_KEY_ENV = {
    'netlify': ('NETLIFY_AUTH_TOKEN', 'NETLIFY_API_TOKEN', 'NETLIFY_TOKEN'),
    'tiiny': ('TIINY_API_KEY',),
}


def platform_key(slug: str) -> str:
    for name in PLATFORM_KEY_ENV.get(slug, ()):
        v = (os.environ.get(name) or '').strip()
        if v:
            return v
    return ''


def platform_tiiny_key() -> str:
    return platform_key('tiiny')


def default_static_provider(connected: list):
    """Hébergeur utilisé pour publier un site statique sans demande précise : Netlify (gratuit), sinon TinyPages."""
    for slug in ('netlify', 'tiiny'):
        if slug in connected:
            return slug
    return None


def connected_providers(user_id: int) -> list:
    """Fournisseurs d'hébergement que l'utilisateur a connectés (ordre de préférence)."""
    from plugins_handlers import get_user_connection
    out = []
    for slug in PROVIDER_PREFERENCE:
        if slug not in ADAPTERS:
            continue
        try:
            if get_user_connection(user_id, slug) or platform_key(slug):
                out.append(slug)
        except Exception as e:
            logger.warning(f'hosting: connexion {slug} illisible: {e}')
    return out


def pick_provider(user_id: int, requested: str = None) -> str:
    """Le fournisseur demandé s'il existe ; sinon le premier connecté ; sinon Render (message « connectez-le » clair)."""
    req = (requested or '').strip().lower()
    if req in ADAPTERS:
        return req
    connected = connected_providers(user_id)
    return connected[0] if connected else 'render'


def resolve_github_token(user_id: int, fallback: str = None) -> str:
    try:
        from handlers import get_user_pat_token
        return get_user_pat_token(user_id, 'github') or fallback or ''
    except Exception:
        return fallback or ''


# ============================================================
# SANTÉ
# ============================================================
def private_site_note(provider: str, site=None) -> str:
    """Message clair quand l'hébergeur publie le site mais le garde privé (aucune API ne permet de le rendre public)."""
    if provider == 'netlify':
        name = (getattr(site, 'provider_project_name', None) or '').strip() or '<nom>'
        return ("Netlify garde ce site privé (réglage par défaut des nouveaux comptes). Pour le rendre public : "
                f"https://app.netlify.com/projects/{name}/configuration/general#project-visibility → Visitor access → Public. "
                "Pour tous les futurs sites : Team settings → General → Visitor access → Default project visibility → « Public for new projects ».")
    return f"{PROVIDER_LABELS.get(provider, provider)} garde ce site privé : rendez-le public dans les réglages du projet."


def wait_until_healthy(adapter, url: str, dynamic: bool = False, on_tick=None) -> bool:
    """Attend que l'adresse publique réponde. `on_tick(secondes_écoulées)` (facultatif) permet d'afficher
    « en attente depuis X s » dans l'interface."""
    started = time.time()
    deadline = started + (HEALTH_TIMEOUT_DYNAMIC_S if dynamic else HEALTH_TIMEOUT_S)
    while time.time() < deadline:
        if (adapter.health(url, lenient=True) if dynamic else adapter.health(url)):
            return True
        if on_tick:
            try:
                on_tick(int(time.time() - started))
            except Exception:
                pass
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


def _doctor_on() -> bool:
    """Suivi des logs Render + correction automatique (deploy_doctor.py). FORGE_DEPLOY_DOCTOR=0 pour désactiver."""
    try:
        import deploy_doctor
        return deploy_doctor.enabled()
    except Exception as e:
        logger.warning(f'hosting: docteur de déploiement indisponible: {e}')
        return False


def _fail(site: HostedSite, message: str):
    site.status = 'failed'
    site.health_ok = False
    site.error_message = (message or 'Erreur inconnue')[:1000]
    db.session.commit()


def _commit_retry(site, **updates):
    """Écrit des champs du site et valide. La connexion à la base peut avoir été fermée PENDANT un long envoi/attente chez
    l'hébergeur (« SSL connection has been closed unexpectedly ») : on recommence sur une connexion neuve, sur l'objet relu,
    au lieu de déclarer « échec » alors que le site est déjà en ligne. Retourne le site (éventuellement relu)."""
    from sqlalchemy.exc import DBAPIError, OperationalError
    sid, last = site.id, None
    for attempt in range(1, 4):
        try:
            for k, v in updates.items():
                setattr(site, k, v)
            db.session.commit()
            return site
        except (OperationalError, DBAPIError) as e:
            last = e
            logger.warning(f'hosting: base de données indisponible (essai {attempt}): {str(e)[:120]}')
            try:
                db.session.rollback()
            except Exception:
                pass
            time.sleep(1.5 * attempt)
            site = HostedSite.query.get(sid)
            if site is None:
                break
    raise last or RuntimeError('commit impossible')


def _run_deploy(app, site_id: int, version: int, user_id: int, github_token: str, report=None):
    """Déploie une version. `report(message)` (facultatif) reçoit, en anglais clair, ce que le système est en
    train de faire : l'interface l'affiche sous l'étape « Putting it online »."""
    def say(message: str):
        if report:
            try:
                report(message)
            except Exception:
                pass

    with app.app_context():
        try:
            site = HostedSite.query.get(site_id)
            ver = SiteVersion.query.filter_by(site_id=site_id, version=version).first()
            if not site or not ver:
                logger.error(f'hosting: site {site_id} / version {version} introuvable')
                return
            files = ver.files()
            say(f'Preparing {len(files)} file(s) for hosting')

            # Projet avec backend (pas de index.html) : service web Render, fichiers de démarrage ajoutés, attente plus longue.
            plan = None
            repaired_user_files = None
            try:
                import project_inspector
                if not project_inspector.has_index(files):
                    plan = project_inspector.inspect_project(files)
                    if not plan.get('ok'):
                        repaired, note = project_inspector.ensure_entrypoint(files)
                        if note:
                            say('Adding the missing start file: ' + note)
                            files = repaired
                            repaired_user_files = repaired
                            plan = project_inspector.inspect_project(files)
                    if plan.get('ok'):
                        say('Backend project detected: adding the start files')
                        files = project_inspector.deploy_files(files, plan)
                    else:
                        _fail(site, plan.get('reason') or 'Projet avec backend non reconnu.')
                        return
            except Exception as insp_err:
                logger.error(f'hosting: analyse du projet impossible: {insp_err}')
                plan = None
            dynamic = bool(plan and plan.get('ok'))

            site.status = 'deploying'
            site.error_message = None
            db.session.commit()

            last_error, first_error, preferred = None, None, site.provider
            user_files = repaired_user_files or ver.files()   # fichiers du projet SANS les ajouts de démarrage (corrigés par le docteur)
            for provider in (['render'] if dynamic else _provider_order(site.provider)):     # backend : Render seulement
                # Changement de fournisseur : on repart de zéro chez le nouveau.
                if site.provider != provider:
                    say(f'Switching to {PROVIDER_LABELS.get(provider, provider)}')
                    site.provider = provider
                    site.provider_service_id = None
                    site.provider_project_name = None
                    site.repo_full_name = None
                    site.public_url = None
                    db.session.commit()

                try:
                    adapter = _build_adapter(provider, user_id, github_token)
                except NotConnectedError as e:
                    # Un fournisseur non connecté n'est une erreur que si c'est CELUI que l'utilisateur a choisi.
                    logger.warning(f'hosting: {provider}: {e}')
                    if provider == preferred and not first_error:
                        first_error = str(e)
                    continue
                except ProviderError as e:
                    last_error = f'{provider}: {e}'
                    if provider == preferred and not first_error:
                        first_error = str(e)
                    logger.warning(f'hosting: {last_error}')
                    continue

                for attempt in range(1, MAX_ATTEMPTS_PER_PROVIDER + 1):
                    try:
                        label = PROVIDER_LABELS.get(provider, provider)
                        if attempt > 1:
                            say(f'Trying again on {label} (attempt {attempt})')
                        # Site STATIQUE déjà en ligne qui devient un backend : Render ne change pas le type d'un service.
                        # On remplace le service sous le MÊME nom -> la même adresse (https://<nom>.onrender.com).
                        if dynamic and provider == 'render' and site.provider_service_id:
                            try:
                                stype = adapter.service_type(site.provider_service_id)
                            except Exception as te:
                                logger.warning(f'hosting: type du service illisible: {te}')
                                stype = None
                            if stype == 'static_site':
                                say(f'Turning your static site into a backend service on {label} (same address)')
                                adapter.replace_service_for_backend(site)
                                site.provider_service_id = None
                                db.session.commit()
                        pushed_at = datetime.utcnow()           # le suivi ne lit que les déploiements / logs créés après cet instant
                        if not site.provider_service_id:
                            say(f'Creating your site on {label} and sending your files')
                            res = _create_with_name_fallback(adapter, site, files, plan if dynamic else None)
                            site = _commit_retry(site, provider_project_name=site.provider_project_name,
                                                 provider_service_id=res['service_id'],
                                                 repo_full_name=res.get('repo'), public_url=res.get('url'))
                        else:
                            say(f'Sending the new version of your files to {label}')
                            adapter.deploy(site, files)
                            fresh = adapter.read_url(site.provider_service_id)
                            if fresh:
                                site = _commit_retry(site, public_url=fresh)

                        if not site.public_url:
                            raise ProviderError("Le fournisseur n'a pas renvoyé d'adresse.")

                        # Backend sur Render : on SUIT le déploiement en lisant ses logs ; chaque erreur est diagnostiquée,
                        # corrigée par l'IA (correctif testé en local) et redéployée, jusqu'à la vraie mise en ligne.
                        if dynamic and provider == 'render' and _doctor_on():
                            import deploy_doctor
                            out = deploy_doctor.watch_and_heal(app, site, adapter, user_files, plan, version, say,
                                                               pushed_at, site.public_url)
                            version = out['version']
                            site.status = 'live'
                            site.health_ok = True
                            site.last_health_at = datetime.utcnow()
                            site.current_version = version
                            site.consecutive_failures = 0
                            site.error_message = None
                            db.session.commit()
                            logger.info(f'✅ hosting: {site.name} en ligne sur {site.public_url} '
                                        f"({len(out['fixed'])} correction(s) automatique(s))")
                            return

                        say(f'{label} is building your site. Waiting for it to answer')
                        _wait_label = label
                        _url = site.public_url
                        try:
                            db.session.commit()                 # libère la connexion à la base pendant l'attente
                        except Exception:
                            db.session.rollback()
                        if wait_until_healthy(
                                adapter, _url, dynamic=dynamic,
                                on_tick=lambda sec: say(f'{_wait_label} is building your site: waiting for it to answer '
                                                        f'({sec // 60} min {sec % 60:02d} s)' if sec >= 60 else
                                                        f'{_wait_label} is building your site: waiting for it to answer ({sec} s)')):
                            note = None
                            if getattr(adapter, 'gated', False) and not dynamic:
                                others = [p for p in connected_providers(user_id) if p != provider]
                                if others:
                                    raise PrivateSiteError(f'{label} garde ce site privé')
                                note = private_site_note(provider, site)
                                say(f'{label} keeps this site private: one click is needed to make it public')
                            site = _commit_retry(site, status='live', health_ok=True, last_health_at=datetime.utcnow(),
                                                 current_version=version, consecutive_failures=0, error_message=note)
                            logger.info(f'✅ hosting: {site.name} en ligne sur {site.public_url}')
                            return

                        raise ProviderError('Le site ne répond pas (test de santé échoué).')

                    except PrivateSiteError as e:
                        db.session.rollback()
                        last_error = f'{PROVIDER_LABELS.get(provider, provider)}: {e}'
                        if provider == preferred:
                            first_error = last_error
                        logger.warning(f'hosting: {last_error} : passage au fournisseur suivant')
                        break
                    except ProviderError as e:
                        db.session.rollback()
                        last_error = f'{PROVIDER_LABELS.get(provider, provider)}: {e}'
                        if provider == preferred:
                            first_error = last_error
                        logger.warning(f'hosting: {last_error} (essai {attempt})')
                        if type(e).__name__ == 'HealFailed':      # le docteur a déjà corrigé et redéployé : on ne rejoue pas à l'identique
                            break
                        if attempt < MAX_ATTEMPTS_PER_PROVIDER:
                            say(f'Attempt {attempt} did not work, trying again in a moment')
                            time.sleep(RETRY_DELAY_S)
                    except Exception as e:  # réseau, timeout...
                        db.session.rollback()
                        last_error = f'{PROVIDER_LABELS.get(provider, provider)}: {e}'
                        if provider == preferred:
                            first_error = last_error
                        logger.error(f'hosting: erreur inattendue {last_error} (essai {attempt})')
                        if attempt < MAX_ATTEMPTS_PER_PROVIDER:
                            time.sleep(RETRY_DELAY_S)

            site = HostedSite.query.get(site_id)
            _fail(site, first_error or last_error)

        except Exception as e:
            logger.error(f'❌ hosting: exception critique site {site_id}: {e}')
            try:
                db.session.rollback()
                site = HostedSite.query.get(site_id)
                if site:
                    _fail(site, str(e))
            except Exception:
                pass


def _create_with_name_fallback(adapter, site: HostedSite, files: list, plan: dict = None) -> dict:
    """Notre nom d'abord ; si le fournisseur le refuse, il garde un nom alternatif de son côté."""
    name = site.provider_project_name or site.name
    for _ in range(3):
        try:
            res = adapter.create_project(name, files, plan) if plan else adapter.create_project(name, files)
            site.provider_project_name = name
            return res
        except NameTakenError:
            name = provider_variant_name(site.name)
    raise ProviderError('Le fournisseur refuse tous les noms essayés.')


# ============================================================
# POINTS D'ENTRÉE : FORGE (génération + mise en ligne) ET CHAT
# ============================================================
def reserve_available_name(user_id: int, name_hint: str, provider: str = 'render'):
    """
    Réserve un nom sans interaction (le système choisit une variante si besoin).
    Retourne le HostedSite, ou None si rien n'est disponible.
    """
    slug = slugify_name(name_hint)
    if validate_slug(slug):
        slug = f'site-{secrets.token_hex(3)}'
    candidates = [slug] + [f'{slug[:36]}-{i}' for i in range(2, 8)] + [
        f'{slug[:36]}-{secrets.token_hex(2)}' for _ in range(3)
    ]
    for cand in candidates:
        if validate_slug(cand):
            continue
        site = reserve_name(user_id, cand, provider)
        if site:
            return site
    return None


def host_forge_project(app, user_id: int, task_id: int, name_hint: str, files: list,
                       github_token: str = None, provider: str = None):
    """
    Appelé par le moteur Forge, DANS son thread, après la génération.
    Ne lève jamais : un échec d'hébergement ne doit pas faire échouer la tâche Forge
    (le code est déjà généré et poussé sur le dépôt Git de l'utilisateur).
    Retourne le HostedSite (statut 'live' ou 'failed'), ou None.
    """
    try:
        with app.app_context():
            # Site statique (index.html) OU projet avec backend (Flask, FastAPI, Node...) : ce dernier ne tourne que sur Render.
            dynamic, dyn_error = False, ''
            try:
                clean = clean_files(files)
            except ValueError as static_err:
                clean = None
                try:
                    import project_inspector
                    raw = clean_files(files, require_index=False)
                    raw, _note = project_inspector.ensure_entrypoint(raw)       # point d'entrée manquant : ajouté par le système
                    plan0 = project_inspector.inspect_project(raw)
                    if plan0.get('ok'):
                        clean, dynamic = raw, True
                    else:
                        dyn_error = plan0.get('reason') or str(static_err)
                except ValueError as e2:
                    dyn_error = str(e2)
            chosen = 'render' if dynamic else pick_provider(user_id, provider)
            site = reserve_available_name(user_id, name_hint, chosen)
            if not site:
                logger.error(f'hosting: aucun nom disponible pour la tâche {task_id}')
                return None
            site.forge_task_id = task_id
            db.session.commit()
            if clean is None:
                _fail(site, f"Mise en ligne impossible : {dyn_error}")
                return site
            if dynamic and 'render' not in connected_providers(user_id):
                _fail(site, "Ce projet a un backend : il ne peut être mis en ligne que sur Render. Connectez Render dans Plugins, "
                            "puis utilisez le bouton « Héberger ».")
                return site

            ver = save_version(site, clean, note='Génération Forge')
            token = resolve_github_token(user_id, github_token)
            _run_deploy(app, site.id, ver.version, user_id, token)   # synchrone : on est déjà dans un thread
            # _run_deploy écrit dans SA propre session : sans ceci on relit l'état d'AVANT (« reserved ») alors que le
            # site est déjà « live » -> étape « Putting it online » en échec et test de l'adresse sauté.
            db.session.expire_all()
            return HostedSite.query.get(site.id)
    except Exception as e:
        logger.error(f'❌ hosting: host_forge_project tâche {task_id}: {e}')
        try:
            db.session.rollback()
        except Exception:
            pass
        return None


def host_project_for_chat(user_id: int, project_name: str, files, framework: str = 'static',
                          wait_url_s: int = 30, provider: str = 'render') -> dict:
    """
    Version « chat » (deploy_website sur Render / Netlify / Cloudflare Pages). Retourne tout de suite avec l'adresse :
    le site termine sa construction en arrière-plan.
    Format de retour identique à deploy_to_platform().
    """
    from flask import current_app, request

    provider = (provider or 'render').lower()
    label = PROVIDER_LABELS.get(provider, provider)
    if (framework or 'static').lower() not in ('static', 'html', 'vanilla'):
        return {'success': False,
                'error': f"{label} n'héberge ici que des sites statiques (HTML/CSS/JS). "
                         f"Framework demandé : {framework}."}
    try:
        files = clean_files(files)
    except ValueError as e:
        return {'success': False, 'error': str(e)}

    token = resolve_github_token(user_id)
    if provider == 'render' and not token:
        return {'success': False,
                'error': "Un token GitHub est nécessaire pour héberger sur Render "
                         "(le dépôt du site est créé automatiquement). Connectez GitHub dans /plugins."}

    site = reserve_available_name(user_id, project_name, provider)
    if not site:
        return {'success': False, 'error': "Impossible de réserver un nom pour ce site."}

    ver = save_version(site, files, note='Déploiement depuis le chat')
    start_deploy(current_app._get_current_object(), site.id, ver.version, user_id, token)

    deadline = time.time() + wait_url_s
    while time.time() < deadline:
        time.sleep(2)
        db.session.rollback()          # termine la transaction : relit l'état réel
        db.session.refresh(site)
        if site.public_url or site.status == 'failed':
            break

    if site.status == 'failed':
        return {'success': False, 'error': site.error_message or 'Déploiement échoué.'}

    try:
        stable = f'{request.host_url.rstrip("/")}/s/{site.name}'
    except Exception:
        stable = None
    wait_txt = '1 à 3 minutes' if provider == 'render' else 'quelques instants'
    return {
        'success': True,
        'url': site.public_url or stable,
        'deployment_id': str(site.id),
        'project_name': site.name,
        'state': 'building',
        'note': (f"Le site est en cours de construction chez {label} ({wait_txt}). "
                 f"Adresse stable : {stable}" if stable else
                 f"Le site est en cours de construction chez {label} ({wait_txt})."),
    }
