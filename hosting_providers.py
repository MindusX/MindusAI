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


# ============================================================
# RENDER
# ============================================================
class RenderAdapter(BaseAdapter):
    slug = 'render'
    label = 'Render'
    API = 'https://api.render.com/v1'
    GITHUB = 'https://api.github.com'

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

    # ---------- helpers HTTP ----------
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
        r = requests.get(f'{self.GITHUB}/user', headers=self._gh(), timeout=15)
        if r.status_code != 200:
            raise ProviderError(f'Token GitHub invalide (HTTP {r.status_code}).')
        return r.json()['login']

    def _ensure_repo(self, owner: str, repo: str) -> str:
        """Crée le dépôt privé s'il n'existe pas (avec un 1er commit). Retourne la branche."""
        r = requests.get(f'{self.GITHUB}/repos/{owner}/{repo}', headers=self._gh(), timeout=15)
        if r.status_code == 200:
            return r.json().get('default_branch') or 'main'
        if r.status_code != 404:
            raise ProviderError(f'GitHub: accès au dépôt refusé (HTTP {r.status_code}).')
        c = requests.post(
            f'{self.GITHUB}/user/repos', headers=self._gh(), timeout=20,
            json={'name': repo, 'private': True, 'auto_init': True,
                  'description': 'Site généré par Mindus Forge'},
        )
        if c.status_code != 201:
            raise ProviderError(f'GitHub: création du dépôt impossible (HTTP {c.status_code}).')
        return c.json().get('default_branch') or 'main'

    def _push_snapshot(self, owner: str, repo: str, branch: str, files: list, msg: str) -> str:
        """Remplace TOUT le contenu de la branche par `files` (pas de fichiers fantômes)."""
        base = f'{self.GITHUB}/repos/{owner}/{repo}'
        ref = requests.get(f'{base}/git/ref/heads/{branch}', headers=self._gh(), timeout=15)
        if ref.status_code != 200:
            raise ProviderError(f'GitHub: branche {branch} introuvable (HTTP {ref.status_code}).')
        parent = ref.json()['object']['sha']

        tree = []
        for f in files:
            b = requests.post(
                f'{base}/git/blobs', headers=self._gh(), timeout=30,
                json={'content': f['content'], 'encoding': 'utf-8'},
            )
            if b.status_code != 201:
                raise ProviderError(f"GitHub: échec d'envoi de {f['path']} (HTTP {b.status_code}).")
            tree.append({'path': f['path'], 'mode': '100644', 'type': 'blob', 'sha': b.json()['sha']})

        # Pas de base_tree : l'arbre est exactement la version demandée.
        t = requests.post(f'{base}/git/trees', headers=self._gh(), timeout=30, json={'tree': tree})
        if t.status_code != 201:
            raise ProviderError(f'GitHub: construction de l\'arbre impossible (HTTP {t.status_code}).')

        c = requests.post(
            f'{base}/git/commits', headers=self._gh(), timeout=20,
            json={'message': msg, 'tree': t.json()['sha'], 'parents': [parent]},
        )
        if c.status_code != 201:
            raise ProviderError(f'GitHub: commit impossible (HTTP {c.status_code}).')
        sha = c.json()['sha']

        u = requests.patch(
            f'{base}/git/refs/heads/{branch}', headers=self._gh(), timeout=20,
            json={'sha': sha, 'force': True},
        )
        if u.status_code != 200:
            raise ProviderError(f'GitHub: mise à jour de la branche impossible (HTTP {u.status_code}).')
        return sha

    # ---------- Render ----------
    def _owner_id(self) -> str:
        r = requests.get(f'{self.API}/owners', headers=self._rh(), params={'limit': 20}, timeout=20)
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

    def create_project(self, name: str, files: list) -> dict:
        owner_id = self._owner_id()
        gh_owner = self._github_login()
        repo = self._repo_name(name)
        branch = self._ensure_repo(gh_owner, repo)
        self._push_snapshot(gh_owner, repo, branch, files, f'Mindus Forge: version initiale de {name}')

        r = requests.post(
            f'{self.API}/services', headers=self._rh(), timeout=45,
            json={
                'type': 'static_site',
                'name': name,
                'ownerId': owner_id,
                'repo': f'https://github.com/{gh_owner}/{repo}',
                'branch': branch,
                'autoDeploy': 'yes',
                'serviceDetails': {
                    'buildCommand': 'echo "static site"',
                    'publishPath': '.',
                },
            },
        )
        if r.status_code in (200, 201):
            body = r.json()
            svc = body.get('service', body)
            return {
                'service_id': svc.get('id'),
                'url': self._extract_url(body),
                'repo': f'{gh_owner}/{repo}',
            }

        text = (r.text or '')[:300].lower()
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
        self._push_snapshot(gh_owner, repo, branch, files, f'Mindus Forge: v{int(time.time())} {site.name}')

        deploy_id = None
        r = requests.post(
            f'{self.API}/services/{site.provider_service_id}/deploys',
            headers=self._rh(), timeout=30, json={'clearCache': 'do_not_clear'},
        )
        if r.status_code in (200, 201, 202):
            deploy_id = (r.json() or {}).get('id')
        else:
            # autoDeploy se déclenche normalement tout seul sur le push.
            logger.warning(f'Render: déploiement manuel non lancé (HTTP {r.status_code}), autoDeploy attendu.')
        return {'deploy_id': deploy_id}

    def read_url(self, service_id: str):
        r = requests.get(f'{self.API}/services/{service_id}', headers=self._rh(), timeout=20)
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
