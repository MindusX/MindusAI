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

import logging
import secrets
import time

import requests

logger = logging.getLogger(__name__)


class ProviderError(Exception):
    """Erreur fournisseur (réseau, token, quota, refus...)."""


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

    def health(self, url: str) -> bool:
        try:
            r = requests.get(url, timeout=15, allow_redirects=True,
                             headers={'User-Agent': 'MindusForge-HealthCheck/1.0'})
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
                          json={'content': f['content'], 'encoding': 'utf-8'})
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
            if svc.get('name') == name and svc.get('type') == 'static_site':
                return svc
        return None

    def create_project(self, name: str, files: list) -> dict:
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

        r = self._req('post', f'{self.API}/services', headers=self._rh(), timeout=45,
                      json={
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
                      })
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

    def read_url(self, service_id: str):
        r = self._req('get', f'{self.API}/services/{service_id}', headers=self._rh(), timeout=20)
        if r.status_code != 200:
            return None
        return self._extract_url(r.json())


# ============================================================
# REGISTRE
# ============================================================
# Pour ajouter un fournisseur : écrire un adaptateur + une entrée ici.
ADAPTERS = {
    'render': RenderAdapter,
}


def available_providers() -> list:
    return list(ADAPTERS.keys())


def provider_variant_name(name: str) -> str:
    """Nom alternatif côté fournisseur si le nôtre est refusé (notre nom reste inchangé)."""
    return f'{name[:55]}-{secrets.token_hex(2)}'
