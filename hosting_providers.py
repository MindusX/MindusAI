"""
hosting_providers.py
====================
Un « adaptateur » par fournisseur d'hébergement. Tous exposent les mêmes actions :

    create_project(name, files)   -> {'service_id', 'url', 'repo'}
    deploy(site, files)           -> {'deploy_id'}   (nouvelle version / rollback)
    read_url(service_id)          -> str | None
    health(url)                   -> bool            (un seul essai)

Le code métier (hosting_service.py) ne change pas quand on ajoute un fournisseur :
il suffit d'écrire un adaptateur et de l'ajouter à ADAPTERS.

Fournisseurs disponibles : Render, Vercel, Netlify, Cloudflare Pages.
  - Render n'héberge que depuis un dépôt Git : l'adaptateur pousse un snapshot dans un dépôt GitHub dédié.
  - Vercel, Netlify et Cloudflare Pages reçoivent les fichiers DIRECTEMENT par leur API (aucun dépôt Git
    nécessaire) : le déploiement est de quelques secondes. Les fichiers de référence restent chez nous
    (site_versions), donc modifier / revenir en arrière fonctionne partout de la même façon.

Render (sites statiques) :
  Render déploie depuis un dépôt Git. L'adaptateur pousse donc un SNAPSHOT exact
  des fichiers dans un dépôt GitHub dédié du compte de l'utilisateur
  (mindus-site-<nom>), puis crée un « static_site » Render pointant dessus.
  Les fichiers de référence restent dans notre base (site_versions).

Fiabilité :
  - toutes les requêtes passent par _req() : relances sur erreur réseau, 429 et 5xx ;
  - la création est idempotente : si un essai précédent a déjà créé le service
    (réponse perdue, timeout), il est repris au lieu d'être dupliqué.
"""

import base64
import hashlib
import io
import json
import logging
import mimetypes
import posixpath
import re
import secrets
import time
import zipfile

import requests

logger = logging.getLogger(__name__)


class ProviderError(Exception):
    """Erreur fournisseur (réseau, token, quota, refus...)."""


class PrivateSiteError(ProviderError):
    """Le fournisseur a publié le site mais le garde PRIVÉ (connexion requise) : personne ne peut le voir."""


_GATE_MARKERS = ('netlify.com/edge-access', 'this site is private', 'sign in with an invited netlify account')


class NameTakenError(ProviderError):
    """Le fournisseur refuse le nom (déjà pris chez lui)."""


class BaseAdapter:
    slug = 'base'
    label = 'Base'

    def create_project(self, name: str, files: list) -> dict:
        raise NotImplementedError

    def deploy(self, site, files: list) -> dict:
        raise NotImplementedError

    def read_url(self, service_id: str):
        raise NotImplementedError

    def read_repo_files(self, repo_full_name: str) -> list:
        """Fournisseurs sans dépôt Git : l'éditeur lit alors la dernière version enregistrée chez nous."""
        raise ProviderError("Ce fournisseur n'a pas de dépôt : la version enregistrée est utilisée.")

    def service_type(self, service_id: str):
        """Type du service chez le fournisseur ('static_site', 'web_service'...), ou None si inconnu."""
        return None

    def replace_service_for_backend(self, site) -> None:
        """Supprime le service statique (sans toucher au dépôt) pour recréer un service web sous le MÊME nom."""
        raise ProviderError('Ce fournisseur ne peut pas héberger un backend.')

    def delete_project(self, site) -> dict:
        return {'service': 'none', 'repo': 'none', 'errors': []}

    def health(self, url: str, lenient: bool = False) -> bool:
        """Site statique : HTTP 200. Backend (lenient=True) : toute réponse sous 500 prouve que le serveur tourne
        (la page d'accueil peut légitimement répondre 302 vers /login ou 404)."""
        try:
            r = requests.get(url, timeout=20, allow_redirects=True,
                             headers={'User-Agent': 'MindusForge-HealthCheck/1.0'})
            # Projet privé par défaut (Netlify...) : la page de connexion répond 200 mais le public ne verra jamais le site.
            try:
                head = (r.text or '')[:4000].lower()
                self.gated = (r.status_code in (401, 403) or any(m in str(r.url).lower() for m in _GATE_MARKERS)
                              or any(m in head for m in _GATE_MARKERS))
            except Exception:
                self.gated = False
            if self.gated and not lenient:
                return True
            if lenient:
                # Render renvoie 502/503 tant que le service démarre : on attend un vrai code applicatif
                routing = {str(k).lower(): str(v).lower() for k, v in r.headers.items()}.get('x-render-routing', '')
                return r.status_code < 500 and 'no-server' not in routing      # « no-server » : Render n'a pas encore de serveur
            return r.status_code == 200
        except requests.RequestException:
            return False


def _same_repo(a: str, b: str) -> bool:
    norm = lambda u: (u or '').strip().rstrip('/').removesuffix('.git').lower()
    return bool(a) and norm(a) == norm(b)


# ============================================================
# RENDER
# ============================================================
class RenderAdapter(BaseAdapter):
    slug = 'render'
    label = 'Render'
    API = 'https://api.render.com/v1'
    GITHUB = 'https://api.github.com'
    RETRY_STATUS = (429, 500, 502, 503, 504)

    def __init__(self, render_token: str, github_token: str):
        if not render_token:
            raise ProviderError("Render n'est pas connecté (plugin Render).")
        if not github_token:
            raise ProviderError(
                "Un token GitHub est nécessaire : Render déploie depuis un dépôt Git. "
                "Ajoutez votre token GitHub dans Paramètres ou Plugins."
            )
        self.render_token = render_token
        self.github_token = github_token

    # ---------- HTTP avec relances ----------
    def _req(self, method, url, **kw):
        """Requête avec relances (réseau, 429, 5xx) et attente croissante."""
        kw.setdefault('timeout', 30)
        last = None
        for i in range(4):
            wait = 0
            try:
                r = requests.request(method.upper(), url, **kw)
                if r.status_code not in self.RETRY_STATUS:
                    return r
                last = r
                try:
                    wait = min(float(r.headers.get('Retry-After', 0)), 15)
                except (TypeError, ValueError):
                    wait = 0
            except (requests.Timeout, requests.ConnectionError) as e:
                last = e
            if i < 3:
                time.sleep(max(wait, min(2 ** i, 8)))
        if hasattr(last, 'status_code'):
            return last
        raise ProviderError(f'Réseau indisponible : {last}')

    def _rh(self):
        return {
            'Authorization': f'Bearer {self.render_token}',
            'Accept': 'application/json',
            'Content-Type': 'application/json',
        }

    def _gh(self):
        return {
            'Authorization': f'token {self.github_token}',
            'Accept': 'application/vnd.github+json',
            'Content-Type': 'application/json',
        }

    @staticmethod
    def _repo_name(name: str) -> str:
        return f'mindus-site-{name}'

    # ---------- GitHub : snapshot exact des fichiers ----------
    def _github_login(self) -> str:
        r = self._req('get', f'{self.GITHUB}/user', headers=self._gh(), timeout=15)
        if r.status_code != 200:
            raise ProviderError(f'Token GitHub invalide (HTTP {r.status_code}).')
        return r.json()['login']

    def _ensure_repo(self, owner: str, repo: str) -> str:
        """Crée le dépôt privé s'il n'existe pas (avec un 1er commit). Retourne la branche."""
        r = self._req('get', f'{self.GITHUB}/repos/{owner}/{repo}', headers=self._gh(), timeout=15)
        if r.status_code == 200:
            return r.json().get('default_branch') or 'main'
        if r.status_code != 404:
            raise ProviderError(f'GitHub: accès au dépôt refusé (HTTP {r.status_code}).')
        c = self._req('post', f'{self.GITHUB}/user/repos', headers=self._gh(), timeout=20,
                      json={'name': repo, 'private': True, 'auto_init': True,
                            'description': 'Site généré par Mindus Forge'})
        if c.status_code == 422:
            # Créé entre-temps (relance après réponse perdue) : on le relit.
            again = self._req('get', f'{self.GITHUB}/repos/{owner}/{repo}', headers=self._gh(), timeout=15)
            if again.status_code == 200:
                return again.json().get('default_branch') or 'main'
        if c.status_code != 201:
            raise ProviderError(f'GitHub: création du dépôt impossible (HTTP {c.status_code}).')
        # Le premier commit d'un dépôt auto_init peut mettre un instant à apparaître.
        branch = c.json().get('default_branch') or 'main'
        for _ in range(5):
            ref = self._req('get', f'{self.GITHUB}/repos/{owner}/{repo}/git/ref/heads/{branch}',
                            headers=self._gh(), timeout=15)
            if ref.status_code == 200:
                break
            time.sleep(1.5)
        return branch

    def _push_snapshot(self, owner: str, repo: str, branch: str, files: list, msg: str) -> str:
        """Remplace TOUT le contenu de la branche par `files` (pas de fichiers fantômes)."""
        base = f'{self.GITHUB}/repos/{owner}/{repo}'
        ref = self._req('get', f'{base}/git/ref/heads/{branch}', headers=self._gh(), timeout=15)
        if ref.status_code != 200:
            raise ProviderError(f'GitHub: branche {branch} introuvable (HTTP {ref.status_code}).')
        parent = ref.json()['object']['sha']

        tree = []
        for f in files:
            b = self._req('post', f'{base}/git/blobs', headers=self._gh(), timeout=30,
                          json={'content': f['content'], 'encoding': f.get('encoding') or 'utf-8'})
            if b.status_code != 201:
                raise ProviderError(f"GitHub: échec d'envoi de {f['path']} (HTTP {b.status_code}).")
            tree.append({'path': f['path'], 'mode': '100644', 'type': 'blob', 'sha': b.json()['sha']})

        # Pas de base_tree : l'arbre est exactement la version demandée.
        t = self._req('post', f'{base}/git/trees', headers=self._gh(), timeout=30, json={'tree': tree})
        if t.status_code != 201:
            raise ProviderError(f"GitHub: construction de l'arbre impossible (HTTP {t.status_code}).")

        c = self._req('post', f'{base}/git/commits', headers=self._gh(), timeout=20,
                      json={'message': msg, 'tree': t.json()['sha'], 'parents': [parent]})
        if c.status_code != 201:
            raise ProviderError(f'GitHub: commit impossible (HTTP {c.status_code}).')
        sha = c.json()['sha']

        u = self._req('patch', f'{base}/git/refs/heads/{branch}', headers=self._gh(), timeout=20,
                      json={'sha': sha, 'force': True})
        if u.status_code != 200:
            raise ProviderError(f'GitHub: mise à jour de la branche impossible (HTTP {u.status_code}).')
        return sha

    # ---------- Render ----------
    def _owner_id(self) -> str:
        r = self._req('get', f'{self.API}/owners', headers=self._rh(), params={'limit': 20}, timeout=20)
        if r.status_code == 401:
            raise ProviderError('Token Render invalide ou expiré.')
        if r.status_code != 200:
            raise ProviderError(f'Render: impossible de lire le workspace (HTTP {r.status_code}).')
        data = r.json()
        if not data:
            raise ProviderError('Render: aucun workspace trouvé sur ce compte.')
        first = data[0]
        owner = first.get('owner', first) if isinstance(first, dict) else {}
        oid = owner.get('id')
        if not oid:
            raise ProviderError('Render: workspace illisible.')
        return oid

    @staticmethod
    def _extract_url(payload: dict):
        svc = payload.get('service', payload) if isinstance(payload, dict) else {}
        details = svc.get('serviceDetails') or {}
        url = details.get('url')
        if url:
            return url
        slug = svc.get('slug')
        return f'https://{slug}.onrender.com' if slug else None

    def _find_service(self, name: str, owner_id: str):
        """Service static_site de ce nom dans le workspace, ou None (reprise sans doublon)."""
        r = self._req('get', f'{self.API}/services', headers=self._rh(),
                      params={'name': name, 'ownerId': owner_id, 'limit': 20}, timeout=20)
        if r.status_code != 200:
            return None
        for item in r.json() or []:
            svc = item.get('service', item) if isinstance(item, dict) else {}
            if svc.get('name') == name and svc.get('type') in ('static_site', 'web_service'):
                return svc
        return None

    @staticmethod
    def _web_service_payload(name: str, owner_id: str, repo_url: str, branch: str, plan: dict) -> dict:
        """Corps de la requête Render pour un service web (backend). Les clés de services ne sont JAMAIS envoyées ici :
        seules les variables techniques (secret généré, version du langage) le sont ; le reste est saisi par l'utilisateur chez Render."""
        env = {**(plan.get('env_fixed') or {}), **(plan.get('env_auto') or {})}
        return {
            'type': 'web_service',
            'name': name,
            'ownerId': owner_id,
            'repo': repo_url,
            'branch': branch,
            'autoDeploy': 'yes',
            'envVars': [{'key': k, 'value': str(v)} for k, v in env.items()],
            'serviceDetails': {
                'runtime': plan.get('runtime') or 'python',
                'plan': 'free',
                'numInstances': 1,
                'envSpecificDetails': {
                    'buildCommand': plan.get('build_cmd') or '',
                    'startCommand': plan.get('start_cmd') or '',
                },
            },
        }

    def create_project(self, name: str, files: list, plan: dict = None) -> dict:
        owner_id = self._owner_id()
        gh_owner = self._github_login()
        repo = self._repo_name(name)
        branch = self._ensure_repo(gh_owner, repo)
        self._push_snapshot(gh_owner, repo, branch, files, f'Mindus Forge: version initiale de {name}')
        expected_repo = f'https://github.com/{gh_owner}/{repo}'
        result_repo = f'{gh_owner}/{repo}'

        # Reprise sans doublon : un essai précédent a peut-être déjà créé le service.
        existing = self._find_service(name, owner_id)
        if existing and _same_repo(existing.get('repo'), expected_repo):
            return {'service_id': existing.get('id'), 'url': self._extract_url(existing), 'repo': result_repo}

        if plan and plan.get('ok'):
            body = self._web_service_payload(name, owner_id, expected_repo, branch, plan)
        else:
            body = {
                'type': 'static_site',
                'name': name,
                'ownerId': owner_id,
                'repo': expected_repo,
                'branch': branch,
                'autoDeploy': 'yes',
                'serviceDetails': {
                    'buildCommand': 'echo "static site"',
                    'publishPath': '.',
                },
            }
        r = self._req('post', f'{self.API}/services', headers=self._rh(), timeout=45, json=body)
        if r.status_code in (200, 201):
            body = r.json()
            svc = body.get('service', body)
            return {'service_id': svc.get('id'), 'url': self._extract_url(body), 'repo': result_repo}

        text = (r.text or '')[:300].lower()

        # Réponse d'erreur alors que le service existe déjà chez nous (relance) : on l'adopte.
        existing = self._find_service(name, owner_id)
        if existing and _same_repo(existing.get('repo'), expected_repo):
            return {'service_id': existing.get('id'), 'url': self._extract_url(existing), 'repo': result_repo}

        if r.status_code == 409 or (
            r.status_code in (400, 422)
            and 'name' in text and any(k in text for k in ('already', 'taken', 'unique', 'exists', 'in use'))
        ):
            raise NameTakenError(f'Render refuse le nom « {name} » (déjà pris).')
        if r.status_code == 401:
            raise ProviderError('Token Render invalide ou expiré.')
        if r.status_code == 402:
            raise ProviderError('Render: limite du forfait atteinte (paiement requis).')
        raise ProviderError(f'Render: création du service refusée (HTTP {r.status_code}) {text[:150]}')

    def deploy(self, site, files: list) -> dict:
        if not site.provider_service_id or not site.repo_full_name:
            raise ProviderError('Site non créé chez Render : rien à redéployer.')
        gh_owner, repo = site.repo_full_name.split('/', 1)
        branch = self._ensure_repo(gh_owner, repo)
        self._push_snapshot(gh_owner, repo, branch, files, f'Mindus Forge: mise à jour {site.name}')

        deploy_id = None
        r = self._req('post', f'{self.API}/services/{site.provider_service_id}/deploys',
                      headers=self._rh(), timeout=30, json={'clearCache': 'do_not_clear'})
        if r.status_code in (200, 201, 202):
            deploy_id = (r.json() or {}).get('id')
        else:
            # autoDeploy se déclenche normalement tout seul sur le push.
            logger.warning(f'Render: déploiement manuel non lancé (HTTP {r.status_code}), autoDeploy attendu.')
        return {'deploy_id': deploy_id}

    # ---------- Lecture complète du dépôt (pour les mises à jour par l'IA) ----------
    TEXT_EXT = {'.html', '.htm', '.css', '.js', '.mjs', '.json', '.svg', '.txt', '.md', '.xml',
                '.webmanifest', '.csv', '.yml', '.yaml'}
    BINARY_EXT = {'.png', '.jpg', '.jpeg', '.gif', '.webp', '.avif', '.ico', '.bmp', '.woff', '.woff2',
                  '.ttf', '.otf', '.eot', '.pdf', '.mp4', '.webm', '.mp3', '.wav', '.zip'}
    MAX_REPO_FILES = 200
    MAX_REPO_BYTES = 5 * 1024 * 1024

    def read_repo_files(self, repo_full_name: str) -> list:
        """
        Lit TOUS les fichiers du dépôt du site. Retourne [{'path','content'}] ;
        les fichiers binaires (images, polices...) sont rendus en base64 avec
        'encoding': 'base64' pour être conservés tels quels lors du prochain envoi.
        """
        import base64
        if not repo_full_name or '/' not in repo_full_name:
            raise ProviderError('Dépôt GitHub inconnu pour ce site.')
        owner, repo = repo_full_name.split('/', 1)
        base = f'{self.GITHUB}/repos/{owner}/{repo}'

        info = self._req('get', base, headers=self._gh(), timeout=15)
        if info.status_code == 404:
            raise ProviderError(f'Le dépôt GitHub {repo_full_name} est introuvable.')
        if info.status_code != 200:
            raise ProviderError(f'GitHub: lecture du dépôt refusée (HTTP {info.status_code}).')
        branch = info.json().get('default_branch') or 'main'

        t = self._req('get', f'{base}/git/trees/{branch}', headers=self._gh(),
                      params={'recursive': '1'}, timeout=30)
        if t.status_code != 200:
            raise ProviderError(f'GitHub: lecture des fichiers impossible (HTTP {t.status_code}).')
        tree = t.json()
        if tree.get('truncated'):
            raise ProviderError('Le dépôt est trop volumineux pour être analysé automatiquement.')

        entries = [e for e in tree.get('tree', [])
                   if e.get('type') == 'blob'
                   and not e['path'].startswith('.git')
                   and not e['path'].startswith('node_modules/')]
        if len(entries) > self.MAX_REPO_FILES:
            raise ProviderError(f'Le dépôt contient trop de fichiers ({len(entries)}) pour une mise à jour automatique.')
        if sum(int(e.get('size') or 0) for e in entries) > self.MAX_REPO_BYTES:
            raise ProviderError('Le dépôt dépasse 5 Mo : mise à jour automatique impossible.')

        files = []
        for e in entries:
            b = self._req('get', f'{base}/git/blobs/{e["sha"]}', headers=self._gh(), timeout=30)
            if b.status_code != 200:
                raise ProviderError(f"GitHub: lecture de {e['path']} impossible (HTTP {b.status_code}).")
            raw = base64.b64decode(b.json().get('content') or '')
            ext = ('.' + e['path'].rsplit('.', 1)[-1].lower()) if '.' in e['path'].rsplit('/', 1)[-1] else ''
            as_text = None
            if ext not in self.BINARY_EXT:
                try:
                    if b'\x00' not in raw:
                        as_text = raw.decode('utf-8')
                except UnicodeDecodeError:
                    as_text = None
            if as_text is not None:
                files.append({'path': e['path'], 'content': as_text})
            else:
                files.append({'path': e['path'], 'content': base64.b64encode(raw).decode('ascii'),
                              'encoding': 'base64'})
        return files

    # ---------- Site statique -> service web (backend) en gardant la MÊME adresse ----------
    def service_type(self, service_id: str):
        r = self._req('get', f'{self.API}/services/{service_id}', headers=self._rh(), timeout=20)
        if r.status_code != 200:
            return None
        body = r.json() or {}
        svc = body.get('service', body) if isinstance(body, dict) else {}
        return svc.get('type')

    def replace_service_for_backend(self, site) -> None:
        """
        Render ne transforme pas un « static_site » en « web_service ». L'adresse dépend du NOM du service : on supprime
        l'ancien service statique (le dépôt GitHub est conservé) et on attend que Render libère le nom, pour que le
        nouveau service web reprenne exactement la même adresse.
        """
        import time
        name = site.provider_project_name or site.name
        owner_id = self._owner_id()
        r = self._req('delete', f'{self.API}/services/{site.provider_service_id}', headers=self._rh(), timeout=30)
        if r.status_code not in (200, 202, 204, 404):
            if r.status_code == 401:
                raise ProviderError('Token Render invalide ou expiré.')
            raise ProviderError(f'Render: impossible de remplacer le service statique (HTTP {r.status_code}).')
        deadline = time.time() + 75
        while time.time() < deadline:                      # attendre que le nom soit libéré
            if self._find_service(name, owner_id) is None:
                return
            time.sleep(3)
        logger.warning(f'Render: le nom « {name} » est encore occupé après 75 s ; la création réessaiera.')

    # ---------- Suppression définitive ----------
    def delete_project(self, site) -> dict:
        """
        Supprime le service Render PUIS le dépôt GitHub (créé par Mindus uniquement).
        Idempotent : « déjà supprimé » (404) compte comme un succès, on peut donc relancer.
        Retourne {'service': état, 'repo': état, 'errors': [...]}
        """
        out = {'service': 'none', 'repo': 'none', 'errors': []}

        if site.provider_service_id:
            r = self._req('delete', f'{self.API}/services/{site.provider_service_id}',
                          headers=self._rh(), timeout=30)
            if r.status_code in (200, 202, 204):
                out['service'] = 'deleted'
            elif r.status_code == 404:
                out['service'] = 'already_gone'
            elif r.status_code == 401:
                out['service'] = 'error'
                out['errors'].append('Token Render invalide ou expiré : le service Render n\'a pas été supprimé.')
            else:
                out['service'] = 'error'
                out['errors'].append(f'Render: suppression du service refusée (HTTP {r.status_code}).')
            if out['service'] == 'error':
                return out          # on ne touche pas au dépôt tant que Render n'est pas nettoyé

        if site.repo_full_name and '/' in site.repo_full_name:
            owner, repo = site.repo_full_name.split('/', 1)
            if not repo.startswith('mindus-site-'):
                out['repo'] = 'kept'   # sécurité : jamais un dépôt qui n'a pas été créé par Mindus Forge
            else:
                r = self._req('delete', f'{self.GITHUB}/repos/{owner}/{repo}', headers=self._gh(), timeout=30)
                if r.status_code == 204:
                    out['repo'] = 'deleted'
                elif r.status_code == 404:
                    out['repo'] = 'already_gone'
                elif r.status_code in (401, 403):
                    out['repo'] = 'error'
                    out['errors'].append(
                        "GitHub refuse la suppression du dépôt : votre token doit avoir la permission "
                        "« delete_repo ». Reconnectez GitHub avec cette permission puis réessayez.")
                else:
                    out['repo'] = 'error'
                    out['errors'].append(f'GitHub: suppression du dépôt impossible (HTTP {r.status_code}).')
        return out

    def read_url(self, service_id: str):
        r = self._req('get', f'{self.API}/services/{service_id}', headers=self._rh(), timeout=20)
        if r.status_code != 200:
            return None
        return self._extract_url(r.json())



# ============================================================
# BASE POUR LES FOURNISSEURS « ENVOI DIRECT DES FICHIERS »
# ============================================================
class DirectUploadAdapter(BaseAdapter):
    """Vercel / Netlify / Cloudflare : pas de dépôt Git, les fichiers partent directement vers l'API."""
    RETRY_STATUS = (429, 500, 502, 503, 504)
    NAME = 'Provider'

    def _req(self, method, url, **kw):
        """Requête avec relances (réseau, 429, 5xx) et attente croissante."""
        kw.setdefault('timeout', 30)
        last = None
        for i in range(4):
            wait = 0
            try:
                r = requests.request(method.upper(), url, **kw)
                if r.status_code not in self.RETRY_STATUS:
                    return r
                last = r
                try:
                    wait = min(float(r.headers.get('Retry-After', 0)), 15)
                except (TypeError, ValueError):
                    wait = 0
            except (requests.Timeout, requests.ConnectionError) as e:
                last = e
            if i < 3:
                time.sleep(max(wait, min(2 ** i, 8)))
        if hasattr(last, 'status_code'):
            return last
        raise ProviderError(f'{self.NAME}: network unavailable ({last})')

    @staticmethod
    def _raw(f: dict) -> bytes:
        if f.get('encoding') == 'base64':
            return base64.b64decode(f.get('content') or '')
        return (f.get('content') or '').encode('utf-8')

    @staticmethod
    def _clean_name(name: str, limit: int = 58) -> str:
        s = re.sub(r'[^a-z0-9-]+', '-', (name or '').lower())
        s = re.sub(r'-{2,}', '-', s).strip('-')
        return (s or 'mindus-site')[:limit].strip('-')

    @staticmethod
    def _snippet(r) -> str:
        try:
            return re.sub(r'\s+', ' ', r.text or '')[:200]
        except Exception:
            return ''


# ============================================================
# VERCEL
# ============================================================
class VercelAdapter(DirectUploadAdapter):
    slug = 'vercel'
    label = 'Vercel'
    NAME = 'Vercel'
    API = 'https://api.vercel.com'
    READY_TIMEOUT_S = 120

    def __init__(self, token: str):
        if not token:
            raise ProviderError('Connect Vercel in Plugins first (a Vercel token is needed).')
        self.token = token
        self._team = None            # None = pas encore cherché ; '' = compte personnel

    def _h(self):
        return {'Authorization': f'Bearer {self.token}', 'Content-Type': 'application/json'}

    def _params(self, extra=None):
        p = dict(extra or {})
        if self._team:
            p['teamId'] = self._team
        return p

    def _find_team(self):
        """Un token « scopé » à une équipe est refusé sur /v2/user : on prend alors la première équipe accessible."""
        if self._team is not None:
            return
        self._team = ''
        r = self._req('get', f'{self.API}/v2/user', headers=self._h(), timeout=20)
        if r.status_code == 401:
            raise ProviderError('Vercel token invalid or expired. Reconnect Vercel in Plugins.')
        if r.status_code == 403:
            t = self._req('get', f'{self.API}/v2/teams', headers=self._h(), timeout=20)
            if t.status_code == 200:
                teams = [x.get('id') for x in (t.json().get('teams') or []) if x.get('id')]
                if teams:
                    self._team = teams[0]

    @staticmethod
    def _err(r) -> str:
        try:
            e = r.json().get('error') or {}
            return f"{e.get('code', '')}: {e.get('message', '')}".strip(': ') or (r.text or '')[:200]
        except Exception:
            return (r.text or '')[:200]

    def _vfiles(self, files: list) -> list:
        out = []
        for f in files:
            if f.get('encoding') == 'base64':
                out.append({'file': f['path'], 'data': f['content'], 'encoding': 'base64'})
            else:
                out.append({'file': f['path'], 'data': f.get('content') or '', 'encoding': 'utf-8'})
        return out

    def _wait_ready(self, deployment_id: str) -> dict:
        deadline = time.time() + self.READY_TIMEOUT_S
        last = {}
        while time.time() < deadline:
            r = self._req('get', f'{self.API}/v13/deployments/{deployment_id}', headers=self._h(),
                          params=self._params(), timeout=20)
            if r.status_code == 200:
                last = r.json()
                state = last.get('readyState') or last.get('status')
                if state in ('READY', 'ERROR', 'CANCELED'):
                    return last
            time.sleep(2.5)
        return last

    def _deploy_files(self, name: str, files: list) -> dict:
        self._find_team()
        payload = {
            'name': name, 'files': self._vfiles(files), 'target': 'production',
            'projectSettings': {'framework': None, 'buildCommand': None, 'outputDirectory': None, 'installCommand': None},
        }
        r = self._req('post', f'{self.API}/v13/deployments', headers=self._h(), timeout=90,
                      params=self._params({'forceNew': '1', 'skipAutoDetectionConfirmation': '1'}), json=payload)
        if r.status_code == 401:
            raise ProviderError('Vercel token invalid or expired. Reconnect Vercel in Plugins.')
        if r.status_code == 402:
            raise ProviderError('Vercel: plan limit reached (payment required).')
        if r.status_code not in (200, 201):
            raise ProviderError(f'Vercel refused the deployment (HTTP {r.status_code}): {self._err(r)}')
        d = r.json()
        state = d.get('readyState') or d.get('status')
        if d.get('id') and state not in ('READY', 'ERROR', 'CANCELED'):
            d = self._wait_ready(d['id']) or d
            state = d.get('readyState') or d.get('status')
        if state in ('ERROR', 'CANCELED'):
            detail = d.get('errorMessage') or (d.get('error') or {}).get('message') or 'build failed'
            raise ProviderError(f'Vercel build failed ({state}): {detail}')
        return d

    @staticmethod
    def _public_host(d: dict, name: str) -> str:
        pat = re.compile(r'^' + re.escape(name) + r'(-[a-z0-9]{3,12})?\.vercel\.app$')
        aliases = [a for a in (d.get('alias') or []) if isinstance(a, str)]
        for a in sorted(aliases, key=len):
            if pat.match(a):
                return a
        return f'{name}.vercel.app'

    def create_project(self, name: str, files: list) -> dict:
        vname = self._clean_name(name, 100)
        d = self._deploy_files(vname, files)
        return {'service_id': vname, 'url': f'https://{self._public_host(d, vname)}', 'repo': None}

    def deploy(self, site, files: list) -> dict:
        vname = site.provider_service_id or site.provider_project_name or self._clean_name(site.name, 100)
        d = self._deploy_files(vname, files)
        return {'deploy_id': d.get('id')}

    def read_url(self, service_id: str):
        return None          # l'adresse ne change pas : on garde celle déjà enregistrée

    def delete_project(self, site) -> dict:
        out = {'service': 'none', 'repo': 'none', 'errors': []}
        name = site.provider_service_id or site.provider_project_name
        if not name:
            return out
        self._find_team()
        r = self._req('delete', f'{self.API}/v9/projects/{name}', headers=self._h(), params=self._params(), timeout=30)
        if r.status_code in (200, 202, 204):
            out['service'] = 'deleted'
        elif r.status_code == 404:
            out['service'] = 'already_gone'
        else:
            out['service'] = 'error'
            out['errors'].append(f'Vercel: deleting the project was refused (HTTP {r.status_code}).')
        return out


# ============================================================
# NETLIFY
# ============================================================
class NetlifyAdapter(DirectUploadAdapter):
    slug = 'netlify'
    label = 'Netlify'
    NAME = 'Netlify'
    API = 'https://api.netlify.com/api/v1'
    READY_TIMEOUT_S = 150

    def __init__(self, token: str):
        if not token:
            raise ProviderError('Connect Netlify in Plugins first (a Netlify token is needed).')
        self.token = token

    def _h(self, ctype='application/json'):
        return {'Authorization': f'Bearer {self.token}', 'Content-Type': ctype}

    @staticmethod
    def _zip(files: list) -> bytes:
        buf = io.BytesIO()
        with zipfile.ZipFile(buf, 'w', zipfile.ZIP_DEFLATED) as z:
            for f in files:
                z.writestr(f['path'], DirectUploadAdapter._raw(f))
        return buf.getvalue()

    def _site_url(self, site: dict, name: str) -> str:
        return site.get('ssl_url') or site.get('url') or f'https://{site.get("name") or name}.netlify.app'

    def _find_own_site(self, name: str):
        r = self._req('get', f'{self.API}/sites', headers=self._h(), params={'name': name, 'filter': 'all', 'per_page': 100}, timeout=30)
        if r.status_code == 200:
            for s in r.json() or []:
                if s.get('name') == name:
                    return s
        return None

    def _publish(self, site_id: str, files: list) -> dict:
        r = self._req('post', f'{self.API}/sites/{site_id}/deploys', headers=self._h('application/zip'),
                      data=self._zip(files), timeout=120)
        if r.status_code == 401:
            raise ProviderError('Netlify token invalid or expired. Reconnect Netlify in Plugins.')
        if r.status_code not in (200, 201):
            raise ProviderError(f'Netlify refused the deployment (HTTP {r.status_code}): {self._snippet(r)}')
        d = r.json()
        deadline = time.time() + self.READY_TIMEOUT_S
        while d.get('state') not in ('ready', 'error') and time.time() < deadline:
            time.sleep(2.5)
            g = self._req('get', f'{self.API}/deploys/{d.get("id")}', headers=self._h(), timeout=20)
            if g.status_code == 200:
                d = g.json()
        if d.get('state') == 'error':
            raise ProviderError(f'Netlify build failed: {d.get("error_message") or "unknown error"}')
        return d

    def create_project(self, name: str, files: list) -> dict:
        nname = self._clean_name(name, 63)
        r = self._req('post', f'{self.API}/sites', headers=self._h(), json={'name': nname}, timeout=40)
        if r.status_code == 401:
            raise ProviderError('Netlify token invalid or expired. Reconnect Netlify in Plugins.')
        if r.status_code in (200, 201):
            site = r.json()
        else:
            own = self._find_own_site(nname)          # reprise sans doublon (réponse perdue à l'essai précédent)
            if own:
                site = own
            elif r.status_code in (400, 409, 422):
                raise NameTakenError(f'Netlify refuses the name « {nname} » (already taken).')
            elif r.status_code == 402:
                raise ProviderError('Netlify: plan limit reached (payment required).')
            else:
                raise ProviderError(f'Netlify: could not create the site (HTTP {r.status_code}): {self._snippet(r)}')
        self._publish(site['id'], files)
        return {'service_id': site['id'], 'url': self._site_url(site, nname), 'repo': None}

    def deploy(self, site, files: list) -> dict:
        if not site.provider_service_id:
            raise ProviderError('Site not created at Netlify: nothing to redeploy.')
        d = self._publish(site.provider_service_id, files)
        return {'deploy_id': d.get('id')}

    def read_url(self, service_id: str):
        r = self._req('get', f'{self.API}/sites/{service_id}', headers=self._h(), timeout=20)
        if r.status_code != 200:
            return None
        s = r.json()
        return s.get('ssl_url') or s.get('url')

    def delete_project(self, site) -> dict:
        out = {'service': 'none', 'repo': 'none', 'errors': []}
        if not site.provider_service_id:
            return out
        r = self._req('delete', f'{self.API}/sites/{site.provider_service_id}', headers=self._h(), timeout=30)
        if r.status_code in (200, 204):
            out['service'] = 'deleted'
        elif r.status_code == 404:
            out['service'] = 'already_gone'
        else:
            out['service'] = 'error'
            out['errors'].append(f'Netlify: deleting the site was refused (HTTP {r.status_code}).')
        return out


# ============================================================
# CLOUDFLARE PAGES (envoi direct, même protocole que « wrangler pages deploy »)
# ============================================================
class CloudflareAdapter(DirectUploadAdapter):
    slug = 'cloudflare'
    label = 'Cloudflare Pages'
    NAME = 'Cloudflare'
    API = 'https://api.cloudflare.com/client/v4'
    MAX_BATCH_BYTES = 20 * 1024 * 1024

    def __init__(self, token: str, account_id: str = None):
        if not token:
            raise ProviderError('Connect Cloudflare Pages in Plugins first (an API token is needed).')
        self.token = token
        self.account_id = (account_id or '').strip() or None

    def _h(self, bearer=None, json_body=True):
        h = {'Authorization': f'Bearer {bearer or self.token}'}
        if json_body:
            h['Content-Type'] = 'application/json'
        return h

    @staticmethod
    def _msg(r) -> str:
        try:
            errs = r.json().get('errors') or []
            return '; '.join(str(e.get('message')) for e in errs if e.get('message'))[:200] or (r.text or '')[:200]
        except Exception:
            return (r.text or '')[:200]

    def _account(self) -> str:
        if self.account_id:
            return self.account_id
        r = self._req('get', f'{self.API}/accounts', headers=self._h(), params={'per_page': 20}, timeout=20)
        if r.status_code in (401, 403):
            raise ProviderError('Cloudflare token invalid or without access to your account. '
                                'Create a token with « Cloudflare Pages: Edit » and « Account Settings: Read ».')
        res = (r.json().get('result') or []) if r.status_code == 200 else []
        if not res:
            raise ProviderError('Cloudflare: no account found for this token (add « Account Settings: Read »).')
        self.account_id = res[0].get('id')
        return self.account_id

    @staticmethod
    def _hash(raw: bytes, path: str) -> str:
        """Même empreinte que wrangler : blake3(base64(contenu) + extension), 32 premiers caractères hexadécimaux."""
        ext = posixpath.splitext(posixpath.basename(path))[1].lstrip('.')
        data = (base64.b64encode(raw).decode('ascii') + ext).encode('utf-8')
        try:
            import blake3
            return blake3.blake3(data).hexdigest()[:32]
        except ImportError:
            return hashlib.sha256(data).hexdigest()[:32]

    def _ensure_project(self, name: str) -> dict:
        acc = self._account()
        r = self._req('get', f'{self.API}/accounts/{acc}/pages/projects/{name}', headers=self._h(), timeout=30)
        if r.status_code == 200:
            return r.json().get('result') or {}
        c = self._req('post', f'{self.API}/accounts/{acc}/pages/projects', headers=self._h(), timeout=40,
                      json={'name': name, 'production_branch': 'main'})
        if c.status_code in (200, 201):
            return c.json().get('result') or {}
        if c.status_code in (401, 403):
            raise ProviderError('Cloudflare refused to create the project: the token needs « Cloudflare Pages: Edit ».')
        again = self._req('get', f'{self.API}/accounts/{acc}/pages/projects/{name}', headers=self._h(), timeout=30)
        if again.status_code == 200:
            return again.json().get('result') or {}
        raise ProviderError(f'Cloudflare: could not create the Pages project (HTTP {c.status_code}): {self._msg(c)}')

    def _upload(self, name: str, files: list) -> dict:
        acc = self._account()
        t = self._req('get', f'{self.API}/accounts/{acc}/pages/projects/{name}/upload-token', headers=self._h(), timeout=30)
        jwt = ((t.json().get('result') or {}).get('jwt')) if t.status_code == 200 else None
        if not jwt:
            raise ProviderError(f'Cloudflare: upload token refused (HTTP {t.status_code}): {self._msg(t)}')

        entries = {}                                   # hash -> (octets, type mime)
        manifest = {}
        for f in files:
            raw = self._raw(f)
            h = self._hash(raw, f['path'])
            manifest['/' + f['path']] = h
            entries[h] = (raw, mimetypes.guess_type(f['path'])[0] or 'application/octet-stream')

        hashes = list(entries)
        cm = self._req('post', f'{self.API}/pages/assets/check-missing', headers=self._h(jwt), json={'hashes': hashes}, timeout=30)
        missing = (cm.json().get('result') or hashes) if cm.status_code == 200 else hashes

        batch, size = [], 0

        def flush():
            nonlocal batch, size
            if not batch:
                return
            u = self._req('post', f'{self.API}/pages/assets/upload', headers=self._h(jwt), json=batch, timeout=120)
            if u.status_code not in (200, 201):
                raise ProviderError(f'Cloudflare: file upload failed (HTTP {u.status_code}): {self._msg(u)}')
            batch, size = [], 0

        for h in missing:
            raw, mime = entries[h]
            batch.append({'key': h, 'value': base64.b64encode(raw).decode('ascii'), 'metadata': {'contentType': mime}, 'base64': True})
            size += len(raw)
            if size >= self.MAX_BATCH_BYTES:
                flush()
        flush()
        self._req('post', f'{self.API}/pages/assets/upsert-hashes', headers=self._h(jwt), json={'hashes': hashes}, timeout=30)

        d = self._req('post', f'{self.API}/accounts/{acc}/pages/projects/{name}/deployments', headers=self._h(json_body=False),
                      files={'manifest': (None, json.dumps(manifest)), 'branch': (None, 'main')}, timeout=120)
        if d.status_code not in (200, 201):
            raise ProviderError(f'Cloudflare refused the deployment (HTTP {d.status_code}): {self._msg(d)}')
        return d.json().get('result') or {}

    def create_project(self, name: str, files: list) -> dict:
        cname = self._clean_name(name, 58)
        proj = self._ensure_project(cname)
        self._upload(cname, files)
        host = proj.get('subdomain') or f'{cname}.pages.dev'
        return {'service_id': cname, 'url': f'https://{host}', 'repo': None}

    def deploy(self, site, files: list) -> dict:
        cname = site.provider_service_id or self._clean_name(site.name, 58)
        d = self._upload(cname, files)
        return {'deploy_id': d.get('id')}

    def read_url(self, service_id: str):
        acc = self._account()
        r = self._req('get', f'{self.API}/accounts/{acc}/pages/projects/{service_id}', headers=self._h(), timeout=20)
        if r.status_code != 200:
            return None
        sub = (r.json().get('result') or {}).get('subdomain')
        return f'https://{sub}' if sub else None

    def delete_project(self, site) -> dict:
        out = {'service': 'none', 'repo': 'none', 'errors': []}
        if not site.provider_service_id:
            return out
        acc = self._account()
        r = self._req('delete', f'{self.API}/accounts/{acc}/pages/projects/{site.provider_service_id}', headers=self._h(), timeout=60)
        if r.status_code in (200, 204):
            out['service'] = 'deleted'
        elif r.status_code == 404:
            out['service'] = 'already_gone'
        else:
            out['service'] = 'error'
            out['errors'].append(f'Cloudflare: deleting the project was refused (HTTP {r.status_code}): {self._msg(r)}')
        return out


# ============================================================
# TINYPAGES / TIINY HOST (sites statiques, envoi d'un ZIP — aucun dépôt Git)
# ============================================================
class TiinyAdapter(DirectUploadAdapter):
    """Tiiny Host : le site est envoyé en ZIP (index.html à la racine) et publié sur une adresse *.tiiny.site.
    Clé API : compte de l'utilisateur (plugin « tiiny ») ou clé de la plateforme (variable TIINY_API_KEY)."""
    slug = 'tiiny'
    label = 'TinyPages'
    NAME = 'TinyPages'
    API = 'https://ext.tiiny.host/v1/upload'

    def __init__(self, token: str):
        if not token:
            raise ProviderError('Connect TinyPages in Plugins first (an API key is needed).')
        self.token = token.strip()

    def _h(self):
        return {'x-api-key': self.token, 'Accept': 'application/json'}

    def _zip(self, files: list) -> bytes:
        buf = io.BytesIO()
        with zipfile.ZipFile(buf, 'w', zipfile.ZIP_DEFLATED) as z:
            for f in files:
                z.writestr(f['path'], self._raw(f))
        return buf.getvalue()

    @staticmethod
    def _link(r) -> str:
        """Adresse publiée, lue de façon tolérante dans la réponse."""
        try:
            body = r.json()
        except Exception:
            body = {}
        cands = []
        for scope in (body, body.get('data') if isinstance(body, dict) else None):
            if isinstance(scope, dict):
                for k in ('link', 'url', 'domain', 'site', 'siteUrl', 'subdomain'):
                    v = scope.get(k)
                    if isinstance(v, str) and v.strip():
                        cands.append(v.strip())
        if not cands:
            return ''
        v = cands[0]
        if not re.match(r'^https?://', v, re.I):
            if '.' not in v:
                v += '.tiiny.site'
            v = 'https://' + v
        return v.rstrip('/')

    @staticmethod
    def _domain(url: str) -> str:
        return re.sub(r'^https?://', '', url or '').strip('/')

    def _check(self, r):
        if r.status_code in (401, 403):
            raise ProviderError('TinyPages refused the API key (invalid, or your plan has no API access).')
        if r.status_code == 429:
            raise ProviderError('TinyPages: too many requests, try again in a minute.')
        if r.status_code not in (200, 201):
            raise ProviderError(f'TinyPages refused the upload (HTTP {r.status_code}): {self._snippet(r)}')

    def create_project(self, name: str, files: list) -> dict:
        r = self._req('post', self.API, headers=self._h(), timeout=120,
                      files={'files': ('site.zip', self._zip(files), 'application/zip')})
        self._check(r)
        url = self._link(r)
        if not url:
            raise ProviderError('TinyPages published the site but returned no address.')
        return {'service_id': self._domain(url), 'url': url, 'repo': None}

    def deploy(self, site, files: list) -> dict:
        domain = site.provider_service_id
        if not domain:
            made = self.create_project(site.name, files)
            return {'deploy_id': made['service_id'], 'url': made['url']}
        r = self._req('put', self.API, headers=self._h(), timeout=120,
                      data={'domain': domain},
                      files={'files': ('site.zip', self._zip(files), 'application/zip')})
        self._check(r)
        return {'deploy_id': domain}

    def read_url(self, service_id: str):
        return f'https://{service_id}' if service_id else None


# ============================================================
# REGISTRE
# ============================================================
# Pour ajouter un fournisseur : écrire un adaptateur + une entrée ici.
ADAPTERS = {
    'render': RenderAdapter,
    'vercel': VercelAdapter,
    'netlify': NetlifyAdapter,
    'cloudflare': CloudflareAdapter,
    'tiiny': TiinyAdapter,
}

# Ordre de préférence quand l'utilisateur laisse le système choisir (parmi ceux qu'il a connectés).
PROVIDER_PREFERENCE = ['netlify', 'vercel', 'cloudflare', 'render', 'tiiny']
PROVIDER_LABELS = {'render': 'Render', 'vercel': 'Vercel', 'netlify': 'Netlify', 'cloudflare': 'Cloudflare Pages', 'tiiny': 'TinyPages'}


def available_providers() -> list:
    return list(ADAPTERS.keys())


def provider_variant_name(name: str) -> str:
    """Nom alternatif côté fournisseur si le nôtre est refusé (notre nom reste inchangé)."""
    return f'{name[:55]}-{secrets.token_hex(2)}'
