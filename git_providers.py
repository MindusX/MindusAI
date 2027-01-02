"""
git_providers.py
================
UN client Git par plateforme, avec la MÊME interface : GitHub, GitLab, Bitbucket.

Sert à :
  - repo_editor.py : l'IA modifie un dépôt EXISTANT (lire l'arbre, lire les fichiers, UN seul commit)
  - forge_engine.py : pousser un projet généré (créer le dépôt si besoin, un commit)

Interface commune (tous les clients) :

    login()                                        -> nom du compte
    repo(full_name)                                -> {'full_name','default_branch','private','empty'}
    branch_sha(full_name, branch)                  -> sha du dernier commit, ou None
    ensure_branch(full_name, branch, default)      -> sha (crée la branche à partir de la branche par défaut)
    tree(full_name, sha)                           -> [{'path','size','sha','mode','ref'}]   (size=None : inconnue)
    blob(full_name, entry, max_bytes=None)         -> bytes, ou None si plus gros que max_bytes
    commit(full_name, branch, base_sha, changes, modes, message, existing)
                                                   -> sha du nouveau commit (jamais de force-push)
    commit_url(full_name, sha)                     -> lien du commit

    push_project(full_name_or_name, files, branch, message, workspace)   (GitLab / Bitbucket)
                                                   -> crée le dépôt s'il n'existe pas, puis un commit.

`changes` : {chemin: texte | ('base64', données) | None (suppression)}.

Authentification : git_tokens.git_auth_headers() (jeton GitHub « token », GitLab « Bearer »,
Bitbucket « Bearer » ou « Basic » pour un jeton de la forme « identifiant:mot_de_passe_ou_jeton_API »).
Tous les messages d'erreur sont en anglais, car ils sont affichés tels quels sur la carte « Deploy a website ».
"""

import base64
import git_safety
import logging
import os
import re
import time
from urllib.parse import quote

import requests

logger = logging.getLogger(__name__)

GITHUB_API = 'https://api.github.com'
GITLAB_BASE = (os.environ.get('GITLAB_BASE_URL') or 'https://gitlab.com').rstrip('/')
GITLAB_API = f'{GITLAB_BASE}/api/v4'
BITBUCKET_API = 'https://api.bitbucket.org/2.0'

MAX_TREE_PAGES = 40                       # 4000 entrées au plus (pages de 100)
RETRY_STATUS = (429, 500, 502, 503, 504)

PLATFORM_LABELS = {'github': 'GitHub', 'gitlab': 'GitLab', 'bitbucket': 'Bitbucket'}


class GitError(Exception):
    """Échec définitif : le message est destiné à l'utilisateur (rien n'a été modifié)."""


def slug_repo_name(name: str) -> str:
    s = re.sub(r'[^a-z0-9._-]+', '-', (name or '').strip().lower()).strip('-._')
    return (s or 'mindus-project')[:80]


# ============================================================
# BASE
# ============================================================
class GitClient:
    platform = ''
    label = ''

    def __init__(self, token: str):
        self.token = (token or '').strip()
        if not self.token:
            raise GitError(f'Connect {self.label or "your Git platform"} in Plugins first '
                           f'(a token is needed to read and update your repository).')
        self.h = self._headers()

    # ---------- HTTP ----------
    def _headers(self) -> dict:
        import git_tokens
        h = dict(git_tokens.git_auth_headers(self.platform, self.token))
        h['User-Agent'] = 'MindusForge-GitClient'
        return h

    def req(self, method, url, **kw):
        kw.setdefault('timeout', 25)
        headers = dict(self.h)
        headers.update(kw.pop('headers', None) or {})
        last = None
        git_safety.check_request(method, url)
        for attempt in range(3):
            try:
                r = requests.request(method, url, headers=headers, **kw)
                if r.status_code in RETRY_STATUS and attempt < 2:
                    try:
                        wait = min(float(r.headers.get('Retry-After', 0)), 10)
                    except (TypeError, ValueError):
                        wait = 0
                    time.sleep(max(wait, 2 * (attempt + 1)))
                    continue
                return r
            except requests.RequestException as e:
                last = e
                time.sleep(1.5)
        raise GitError(f'{self.label} is unreachable ({type(last).__name__}). Nothing was modified.')

    def _expired(self) -> GitError:
        return GitError(f'Your {self.label} token is invalid or expired. Reconnect {self.label} in Plugins, then try again.')

    # ---------- interface ----------
    def login(self) -> str:
        raise NotImplementedError

    def repo(self, full: str) -> dict:
        raise NotImplementedError

    def branch_sha(self, full: str, branch: str):
        raise NotImplementedError

    def ensure_branch(self, full: str, branch: str, default_branch: str) -> str:
        raise NotImplementedError

    def tree(self, full: str, sha: str) -> list:
        raise NotImplementedError

    def blob(self, full: str, entry: dict, max_bytes: int = None):
        raise NotImplementedError

    def commit(self, full: str, branch: str, base_sha: str, changes: dict, modes: dict, message: str,
               existing: set = None) -> str:
        raise NotImplementedError

    def commit_url(self, full: str, sha: str) -> str:
        raise NotImplementedError

    def list_branches(self, full: str, limit: int = 30) -> list:
        raise NotImplementedError

    def list_commits(self, full: str, branch: str = '', limit: int = 10) -> list:
        raise NotImplementedError

    def create_repository(self, name: str, description: str = '') -> dict:
        raise NotImplementedError

    def create_pull_request(self, full: str, head: str, base: str, title: str, body: str = '') -> dict:
        raise NotImplementedError


# ============================================================
# GITHUB
# ============================================================
class GitHubClient(GitClient):
    platform = 'github'
    label = 'GitHub'

    def _headers(self) -> dict:
        return {'Authorization': f'token {self.token}', 'Accept': 'application/vnd.github+json',
                'User-Agent': 'MindusForge-GitClient'}

    def login(self) -> str:
        r = self.req('get', f'{GITHUB_API}/user')
        if r.status_code != 200:
            raise self._expired()
        return r.json().get('login') or ''

    def repo(self, full: str) -> dict:
        r = self.req('get', f'{GITHUB_API}/repos/{full}')
        if r.status_code == 404:
            raise GitError(f'The repository {full} was not found, or your GitHub token cannot access it '
                           f'(it needs the "repo" permission).')
        if r.status_code != 200:
            raise GitError(f'GitHub refused to open {full} (HTTP {r.status_code}).')
        info = r.json()
        perms = info.get('permissions') or {}
        if perms and not (perms.get('push') or perms.get('admin') or perms.get('maintain')):
            raise GitError(f'You do not have write access to {full}.')
        return {'full_name': info.get('full_name') or full, 'default_branch': info.get('default_branch') or 'main',
                'private': bool(info.get('private', True)), 'empty': int(info.get('size') or 0) == 0}

    def branch_sha(self, full, branch):
        r = self.req('get', f'{GITHUB_API}/repos/{full}/git/ref/heads/{quote(branch, safe="/")}')
        return r.json()['object']['sha'] if r.status_code == 200 else None

    def ensure_branch(self, full, branch, default_branch):
        sha = self.branch_sha(full, branch)
        if sha:
            return sha
        base = self.branch_sha(full, default_branch)
        if not base:
            raise GitError(f'The branch {default_branch} was not found (is the repository empty?).')
        c = self.req('post', f'{GITHUB_API}/repos/{full}/git/refs', json={'ref': f'refs/heads/{branch}', 'sha': base})
        if c.status_code not in (200, 201):
            raise GitError(f'Could not create the branch {branch} (HTTP {c.status_code}).')
        return base

    def tree(self, full, sha):
        c = self.req('get', f'{GITHUB_API}/repos/{full}/git/commits/{sha}')
        if c.status_code != 200:
            raise GitError(f'Could not read the repository (HTTP {c.status_code}).')
        t = self.req('get', f'{GITHUB_API}/repos/{full}/git/trees/{c.json()["tree"]["sha"]}',
                     params={'recursive': '1'}, timeout=40)
        if t.status_code != 200:
            raise GitError(f'Could not list the repository files (HTTP {t.status_code}).')
        data = t.json()
        if data.get('truncated'):
            raise GitError('This repository is too large to be analyzed automatically.')
        return [{'path': e['path'], 'size': int(e.get('size') or 0), 'sha': e['sha'],
                 'mode': e.get('mode') or '100644', 'ref': sha}
                for e in data.get('tree', []) if e.get('type') == 'blob']

    def blob(self, full, entry, max_bytes=None):
        r = self.req('get', f'{GITHUB_API}/repos/{full}/git/blobs/{entry["sha"]}', timeout=40)
        if r.status_code != 200:
            raise GitError(f'Could not read a file (HTTP {r.status_code}).')
        raw = base64.b64decode(r.json().get('content') or '')
        return None if (max_bytes and len(raw) > max_bytes) else raw

    def commit(self, full, branch, base_sha, changes, modes, message, existing=None):
        base = f'{GITHUB_API}/repos/{full}'
        c = self.req('get', f'{base}/git/commits/{base_sha}')
        if c.status_code != 200:
            raise GitError(f'GitHub: cannot read the current commit (HTTP {c.status_code}).')
        entries = []
        for path, val in changes.items():
            mode = (modes or {}).get(path, '100644')
            if val is None:
                entries.append({'path': path, 'mode': mode, 'type': 'blob', 'sha': None})
                continue
            payload = {'content': val[1], 'encoding': 'base64'} if isinstance(val, tuple) else {'content': val, 'encoding': 'utf-8'}
            b = self.req('post', f'{base}/git/blobs', json=payload, timeout=40)
            if b.status_code != 201:
                raise GitError(f'GitHub: could not upload {path} (HTTP {b.status_code}).')
            entries.append({'path': path, 'mode': mode, 'type': 'blob', 'sha': b.json()['sha']})
        t = self.req('post', f'{base}/git/trees', json={'base_tree': c.json()['tree']['sha'], 'tree': entries}, timeout=40)
        if t.status_code != 201:
            raise GitError(f'GitHub: could not build the new tree (HTTP {t.status_code}).')
        n = self.req('post', f'{base}/git/commits', json={'message': message, 'tree': t.json()['sha'], 'parents': [base_sha]})
        if n.status_code != 201:
            raise GitError(f'GitHub: could not create the commit (HTTP {n.status_code}).')
        sha = n.json()['sha']
        u = self.req('patch', f'{base}/git/refs/heads/{quote(branch, safe="/")}', json={'sha': sha, 'force': False})
        if u.status_code != 200:
            raise GitError('The branch changed while the AI was working (someone pushed). Nothing was overwritten: '
                           'run the update again.')
        return sha

    def commit_url(self, full, sha):
        return f'https://github.com/{full}/commit/{sha}'

    # ---------- plateforme : branches, historique, création, demande de fusion ----------
    def list_branches(self, full, limit=30):
        r = self.req('get', f'{GITHUB_API}/repos/{full}/branches', params={'per_page': min(limit, 100)})
        if r.status_code != 200:
            raise GitError(f'GitHub: could not list the branches (HTTP {r.status_code}).')
        return [{'name': b['name'], 'sha': (b.get('commit') or {}).get('sha', '')[:8]} for b in r.json()[:limit]]

    def list_commits(self, full, branch='', limit=10):
        params = {'per_page': min(limit, 50)}
        if branch:
            params['sha'] = branch
        r = self.req('get', f'{GITHUB_API}/repos/{full}/commits', params=params)
        if r.status_code != 200:
            raise GitError(f'GitHub: could not read the history (HTTP {r.status_code}).')
        return [{'sha': c['sha'][:8], 'message': (c['commit'].get('message') or '').split('\n')[0][:140],
                 'author': (c['commit'].get('author') or {}).get('name', ''),
                 'date': (c['commit'].get('author') or {}).get('date', ''), 'url': c.get('html_url', '')}
                for c in r.json()[:limit]]

    def create_repository(self, name, description=''):
        slug = slug_repo_name(name)
        r = self.req('post', f'{GITHUB_API}/user/repos', json={
            'name': slug, 'description': (description or 'Created with Mindus')[:300], 'private': True, 'auto_init': True}, timeout=40)
        if r.status_code == 422:
            raise GitError(f'A repository named "{slug}" already exists on your GitHub account (or the name is not allowed).')
        if r.status_code in (401, 403):
            raise GitError('GitHub refused to create the repository: the token needs the "repo" permission.')
        if r.status_code not in (200, 201):
            raise GitError(f'GitHub: could not create the repository (HTTP {r.status_code}).')
        info = r.json()
        return {'full_name': info.get('full_name'), 'default_branch': info.get('default_branch') or 'main', 'private': True,
                'url': info.get('html_url', '')}

    def create_pull_request(self, full, head, base, title, body=''):
        r = self.req('post', f'{GITHUB_API}/repos/{full}/pulls', json={
            'title': title[:200], 'head': head, 'base': base, 'body': (body or '')[:4000]}, timeout=40)
        if r.status_code == 422:
            msg = (r.json().get('errors') or [{}])[0].get('message') or r.json().get('message') or ''
            raise GitError(f'GitHub did not open the pull request: {msg[:200] or "no difference between the branches, or one already exists"}.')
        if r.status_code not in (200, 201):
            raise GitError(f'GitHub: could not open the pull request (HTTP {r.status_code}).')
        info = r.json()
        return {'url': info.get('html_url', ''), 'number': info.get('number')}


# ============================================================
# GITLAB
# ============================================================
class GitLabClient(GitClient):
    platform = 'gitlab'
    label = 'GitLab'

    @staticmethod
    def pid(full: str) -> str:
        return quote(str(full).strip('/'), safe='')

    def _headers(self) -> dict:
        return {'Authorization': f'Bearer {self.token}', 'User-Agent': 'MindusForge-GitClient'}

    def req(self, method, url, **kw):
        r = super().req(method, url, **kw)
        if r.status_code == 401 and 'Authorization' in self.h:
            # certains jetons personnels GitLab ne passent qu'avec l'en-tête PRIVATE-TOKEN
            self.h = {'PRIVATE-TOKEN': self.token, 'User-Agent': 'MindusForge-GitClient'}
            r = super().req(method, url, **kw)
        return r

    def login(self) -> str:
        r = self.req('get', f'{GITLAB_API}/user')
        if r.status_code != 200:
            raise self._expired()
        return r.json().get('username') or ''

    def repo(self, full: str) -> dict:
        r = self.req('get', f'{GITLAB_API}/projects/{self.pid(full)}')
        if r.status_code == 401:
            raise self._expired()
        if r.status_code == 404:
            raise GitError(f'The project {full} was not found, or your GitLab token cannot access it '
                           f'(it needs the "api" scope).')
        if r.status_code != 200:
            raise GitError(f'GitLab refused to open {full} (HTTP {r.status_code}).')
        info = r.json()
        perms = info.get('permissions') or {}
        levels = [((perms.get(k) or {}).get('access_level') or 0) for k in ('project_access', 'group_access')]
        if perms and max(levels) < 30:                         # 30 = Developer : droit d'écrire
            raise GitError(f'You do not have write access to {full} (Developer role or higher is required).')
        return {'full_name': info.get('path_with_namespace') or full,
                'default_branch': info.get('default_branch') or 'main',
                'private': info.get('visibility', 'private') != 'public',
                'empty': bool(info.get('empty_repo')), 'id': info.get('id')}

    def branch_sha(self, full, branch):
        r = self.req('get', f'{GITLAB_API}/projects/{self.pid(full)}/repository/branches/{quote(branch, safe="")}')
        return (r.json().get('commit') or {}).get('id') if r.status_code == 200 else None

    def ensure_branch(self, full, branch, default_branch):
        sha = self.branch_sha(full, branch)
        if sha:
            return sha
        base = self.branch_sha(full, default_branch)
        if not base:
            raise GitError(f'The branch {default_branch} was not found (is the project empty?).')
        c = self.req('post', f'{GITLAB_API}/projects/{self.pid(full)}/repository/branches',
                     params={'branch': branch, 'ref': default_branch})
        if c.status_code not in (200, 201):
            raise GitError(f'Could not create the branch {branch} (HTTP {c.status_code}).')
        return base

    def tree(self, full, sha):
        out, page = [], 1
        while page and page <= MAX_TREE_PAGES:
            r = self.req('get', f'{GITLAB_API}/projects/{self.pid(full)}/repository/tree',
                         params={'recursive': 'true', 'per_page': 100, 'page': page, 'ref': sha}, timeout=40)
            if r.status_code == 404:
                return out                                     # dépôt vide
            if r.status_code != 200:
                raise GitError(f'Could not list the project files (HTTP {r.status_code}).')
            for e in r.json():
                if e.get('type') == 'blob':
                    out.append({'path': e['path'], 'size': None, 'sha': e['id'], 'mode': e.get('mode') or '100644', 'ref': sha})
            nxt = (r.headers.get('X-Next-Page') or '').strip()
            page = int(nxt) if nxt.isdigit() else 0
        if page:
            raise GitError('This project is too large to be analyzed automatically.')
        return out

    def blob(self, full, entry, max_bytes=None):
        r = self.req('get', f'{GITLAB_API}/projects/{self.pid(full)}/repository/blobs/{entry["sha"]}/raw',
                     timeout=40, stream=True)
        try:
            if r.status_code != 200:
                raise GitError(f'Could not read a file (HTTP {r.status_code}).')
            if max_bytes:
                total, chunks = 0, []
                for chunk in r.iter_content(65536):
                    total += len(chunk)
                    if total > max_bytes:
                        return None
                    chunks.append(chunk)
                return b''.join(chunks)
            return r.content
        finally:
            r.close()

    def commit(self, full, branch, base_sha, changes, modes, message, existing=None):
        head = self.branch_sha(full, branch)
        if head and base_sha and head != base_sha:
            raise GitError('The branch changed while the AI was working (someone pushed). Nothing was overwritten: '
                           'run the update again.')
        existing = existing or set()
        actions = []
        for path, val in changes.items():
            if val is None:
                actions.append({'action': 'delete', 'file_path': path})
                continue
            act = {'action': 'update' if path in existing else 'create', 'file_path': path}
            if isinstance(val, tuple):
                act.update(content=val[1], encoding='base64')
            else:
                act.update(content=val, encoding='text')
            if (modes or {}).get(path) == '100755':
                act['execute_filemode'] = True
            actions.append(act)
        if not actions:
            raise GitError('Nothing to commit.')
        body = {'branch': branch, 'commit_message': message, 'actions': actions}
        c = self.req('post', f'{GITLAB_API}/projects/{self.pid(full)}/repository/commits', json=body, timeout=60)
        if c.status_code not in (200, 201):
            detail = ''
            try:
                detail = str(c.json().get('message') or '')[:160]
            except Exception:
                pass
            if c.status_code in (401, 403):
                raise GitError('GitLab refused the commit: your token needs the "api" scope and a Developer role. ' + detail)
            raise GitError(f'GitLab: could not create the commit (HTTP {c.status_code}). {detail}'.strip())
        return c.json().get('id') or ''

    def commit_url(self, full, sha):
        return f'{GITLAB_BASE}/{full}/-/commit/{sha}'

    # ---------- création + premier push ----------
    def ensure_project(self, name: str) -> dict:
        """Retourne {'full_name','default_branch','empty'} ; crée le projet privé s'il n'existe pas."""
        name = (name or '').strip().strip('/')
        if '/' in name:
            full = name
        else:
            full = f'{self.login()}/{slug_repo_name(name)}'
        r = self.req('get', f'{GITLAB_API}/projects/{self.pid(full)}')
        if r.status_code == 200:
            return self.repo(full)
        if r.status_code == 401:
            raise self._expired()
        leaf = full.split('/')[-1]
        c = self.req('post', f'{GITLAB_API}/projects', json={
            'name': leaf, 'path': slug_repo_name(leaf), 'visibility': 'private',
            'description': 'Generated by Mindus Forge'}, timeout=40)
        if c.status_code in (200, 201):
            info = c.json()
            return {'full_name': info.get('path_with_namespace') or full, 'default_branch': info.get('default_branch') or 'main',
                    'private': True, 'empty': True, 'id': info.get('id')}
        if c.status_code == 400 and 'taken' in c.text.lower():     # créé entre-temps
            return self.repo(full)
        raise GitError(f'GitLab: could not create the project (HTTP {c.status_code}) {c.text[:150]}')

    def push_project(self, name, files, branch='main', message='Mindus Forge', workspace=None):
        proj = self.ensure_project(name)
        full = proj['full_name']
        default = proj['default_branch']
        target, base = branch, None
        if not proj['empty']:
            base = self.branch_sha(full, branch)
            if not base and branch == 'main' and default != 'main':
                target, base = default, self.branch_sha(full, default)       # dépôt en « master »
            if not base:
                base = self.ensure_branch(full, branch, default)
        existing = set()
        if base:
            existing = {e['path'] for e in self.tree(full, base)}
        changes = {f['path']: (('base64', f['content']) if f.get('encoding') == 'base64' else f['content']) for f in files}
        sha = self.commit(full, target, base, changes, {}, message, existing)
        return {'success': True, 'commit_sha': sha, 'repo': full, 'branch': target, 'commit_url': self.commit_url(full, sha),
                'files_count': len(files)}

    # ---------- plateforme : branches, historique, création, demande de fusion ----------
    def list_branches(self, full, limit=30):
        r = self.req('get', f'{GITLAB_API}/projects/{self.pid(full)}/repository/branches', params={'per_page': min(limit, 100)})
        if r.status_code != 200:
            raise GitError(f'GitLab: could not list the branches (HTTP {r.status_code}).')
        return [{'name': b['name'], 'sha': (b.get('commit') or {}).get('id', '')[:8]} for b in r.json()[:limit]]

    def list_commits(self, full, branch='', limit=10):
        params = {'per_page': min(limit, 50)}
        if branch:
            params['ref_name'] = branch
        r = self.req('get', f'{GITLAB_API}/projects/{self.pid(full)}/repository/commits', params=params)
        if r.status_code != 200:
            raise GitError(f'GitLab: could not read the history (HTTP {r.status_code}).')
        return [{'sha': (c.get('id') or '')[:8], 'message': (c.get('title') or '')[:140], 'author': c.get('author_name', ''),
                 'date': c.get('committed_date') or c.get('created_at') or '', 'url': c.get('web_url', '')}
                for c in r.json()[:limit]]

    def create_repository(self, name, description=''):
        leaf = slug_repo_name(name.split('/')[-1])
        full = f'{self.login()}/{leaf}'
        if self.req('get', f'{GITLAB_API}/projects/{self.pid(full)}').status_code == 200:
            raise GitError(f'A project named "{leaf}" already exists on your GitLab account.')
        info = self.ensure_project(leaf)
        return {'full_name': info['full_name'], 'default_branch': info.get('default_branch') or 'main', 'private': True,
                'url': f"{GITLAB_BASE}/{info['full_name']}"}

    def create_pull_request(self, full, head, base, title, body=''):
        r = self.req('post', f'{GITLAB_API}/projects/{self.pid(full)}/merge_requests', json={
            'source_branch': head, 'target_branch': base, 'title': title[:200], 'description': (body or '')[:4000]}, timeout=40)
        if r.status_code == 409:
            raise GitError('A merge request already exists for these branches.')
        if r.status_code not in (200, 201):
            raise GitError(f'GitLab: could not open the merge request (HTTP {r.status_code}) {r.text[:150]}')
        info = r.json()
        return {'url': info.get('web_url', ''), 'number': info.get('iid')}


# ============================================================
# BITBUCKET
# ============================================================
class BitbucketClient(GitClient):
    platform = 'bitbucket'
    label = 'Bitbucket'

    def login(self) -> str:
        r = self.req('get', f'{BITBUCKET_API}/user')
        if r.status_code != 200:
            raise self._expired()
        d = r.json()
        return d.get('username') or d.get('nickname') or d.get('display_name') or ''

    def default_workspace(self) -> str:
        r = self.req('get', f'{BITBUCKET_API}/workspaces', params={'role': 'member', 'pagelen': 20})
        if r.status_code == 200:
            vals = r.json().get('values') or []
            pick = (vals[0] if vals else {}).get('slug')
            if pick:
                return pick
        return self.login()

    @staticmethod
    def _p(path: str) -> str:
        return quote(path, safe='/')

    def repo(self, full: str) -> dict:
        r = self.req('get', f'{BITBUCKET_API}/repositories/{full}')
        if r.status_code == 401:
            raise self._expired()
        if r.status_code in (403, 404):
            raise GitError(f'The repository {full} was not found, or your Bitbucket token cannot access it '
                           f'(it needs the "Repositories: Read/Write" permissions).')
        if r.status_code != 200:
            raise GitError(f'Bitbucket refused to open {full} (HTTP {r.status_code}).')
        info = r.json()
        main = (info.get('mainbranch') or {}).get('name')
        return {'full_name': info.get('full_name') or full, 'default_branch': main or 'main',
                'private': bool(info.get('is_private', True)), 'empty': not main and int(info.get('size') or 0) == 0}

    def branch_sha(self, full, branch):
        r = self.req('get', f'{BITBUCKET_API}/repositories/{full}/refs/branches/{quote(branch, safe="")}')
        return (r.json().get('target') or {}).get('hash') if r.status_code == 200 else None

    def ensure_branch(self, full, branch, default_branch):
        sha = self.branch_sha(full, branch)
        if sha:
            return sha
        base = self.branch_sha(full, default_branch)
        if not base:
            raise GitError(f'The branch {default_branch} was not found (is the repository empty?).')
        c = self.req('post', f'{BITBUCKET_API}/repositories/{full}/refs/branches',
                     json={'name': branch, 'target': {'hash': base}})
        if c.status_code not in (200, 201):
            raise GitError(f'Could not create the branch {branch} (HTTP {c.status_code}).')
        return base

    def tree(self, full, sha):
        out, pages = [], 0
        url = f'{BITBUCKET_API}/repositories/{full}/src/{sha}/'
        params = {'max_depth': 25, 'pagelen': 100}
        while url and pages < MAX_TREE_PAGES:
            r = self.req('get', url, params=params, timeout=40)
            if r.status_code == 404:
                return out
            if r.status_code != 200:
                raise GitError(f'Could not list the repository files (HTTP {r.status_code}).')
            data = r.json()
            for e in data.get('values', []):
                if e.get('type') == 'commit_file':
                    out.append({'path': e['path'], 'size': int(e.get('size') or 0), 'sha': (e.get('commit') or {}).get('hash') or sha,
                                'mode': '100644', 'ref': sha})
            url, params, pages = data.get('next'), None, pages + 1
        if url:
            raise GitError('This repository is too large to be analyzed automatically.')
        return out

    def blob(self, full, entry, max_bytes=None):
        r = self.req('get', f'{BITBUCKET_API}/repositories/{full}/src/{entry["ref"]}/{self._p(entry["path"])}',
                     timeout=40, stream=True)
        try:
            if r.status_code != 200:
                raise GitError(f'Could not read a file (HTTP {r.status_code}).')
            if max_bytes:
                total, chunks = 0, []
                for chunk in r.iter_content(65536):
                    total += len(chunk)
                    if total > max_bytes:
                        return None
                    chunks.append(chunk)
                return b''.join(chunks)
            return r.content
        finally:
            r.close()

    def commit(self, full, branch, base_sha, changes, modes, message, existing=None):
        files, data = [], [('message', message[:900]), ('branch', branch)]
        if base_sha:
            data.append(('parents', base_sha))
        for path, val in changes.items():
            if val is None:
                data.append(('files', path))                   # suppression
                continue
            raw = base64.b64decode(val[1]) if isinstance(val, tuple) else val.encode('utf-8')
            files.append(('/' + path, (posixname(path), raw, 'application/octet-stream')))
        if not files and len(data) <= 3:
            raise GitError('Nothing to commit.')
        c = self.req('post', f'{BITBUCKET_API}/repositories/{full}/src', data=data, files=files or None, timeout=90)
        if c.status_code in (200, 201):
            sha = ''
            loc = c.headers.get('Location') or ''
            m = re.search(r'/commit/([0-9a-f]{7,40})', loc)
            if m:
                sha = m.group(1)
            if not sha:
                sha = self.branch_sha(full, branch) or ''
            return sha
        if c.status_code in (401, 403):
            raise GitError('Bitbucket refused the commit: your token needs the "Repositories: Write" permission.')
        if c.status_code in (409, 400) and base_sha:
            raise GitError('The branch changed while the AI was working (someone pushed). Nothing was overwritten: '
                           'run the update again.')
        raise GitError(f'Bitbucket: could not create the commit (HTTP {c.status_code}). {c.text[:150]}')

    def commit_url(self, full, sha):
        return f'https://bitbucket.org/{full}/commits/{sha}'

    # ---------- création + premier push ----------
    def ensure_repository(self, name: str, workspace: str = None) -> dict:
        name = (name or '').strip().strip('/')
        if '/' in name:
            workspace, name = name.split('/', 1)
        workspace = (workspace or '').strip() or self.default_workspace()
        slug = slug_repo_name(name)
        full = f'{workspace}/{slug}'
        r = self.req('get', f'{BITBUCKET_API}/repositories/{full}')
        if r.status_code == 200:
            return self.repo(full)
        if r.status_code == 401:
            raise self._expired()
        c = self.req('post', f'{BITBUCKET_API}/repositories/{full}', json={
            'scm': 'git', 'is_private': True, 'name': name, 'description': 'Generated by Mindus Forge'}, timeout=40)
        if c.status_code in (200, 201):
            return {'full_name': full, 'default_branch': 'main', 'private': True, 'empty': True}
        if c.status_code in (401, 403):
            raise GitError('Bitbucket refused to create the repository: your token needs the "Repositories: Admin" '
                           'permission, or the workspace name is wrong.')
        raise GitError(f'Bitbucket: could not create the repository (HTTP {c.status_code}) {c.text[:150]}')

    def push_project(self, name, files, branch='main', message='Mindus Forge', workspace=None):
        repo = self.ensure_repository(name, workspace)
        full = repo['full_name']
        target, base = branch, None
        if not repo['empty']:
            base = self.branch_sha(full, branch)
            if not base and branch == 'main' and repo['default_branch'] != 'main':
                target = repo['default_branch']
                base = self.branch_sha(full, target)
        changes = {f['path']: (('base64', f['content']) if f.get('encoding') == 'base64' else f['content']) for f in files}
        sha = self.commit(full, target, base, changes, {}, message)
        return {'success': True, 'commit_sha': sha, 'repo': full, 'branch': target, 'commit_url': self.commit_url(full, sha),
                'files_count': len(files)}

    # ---------- plateforme : branches, historique, création, demande de fusion ----------
    def list_branches(self, full, limit=30):
        r = self.req('get', f'{BITBUCKET_API}/repositories/{full}/refs/branches', params={'pagelen': min(limit, 100)})
        if r.status_code != 200:
            raise GitError(f'Bitbucket: could not list the branches (HTTP {r.status_code}).')
        return [{'name': b['name'], 'sha': (b.get('target') or {}).get('hash', '')[:8]} for b in r.json().get('values', [])[:limit]]

    def list_commits(self, full, branch='', limit=10):
        url = f'{BITBUCKET_API}/repositories/{full}/commits' + (f'/{quote(branch, safe="")}' if branch else '')
        r = self.req('get', url, params={'pagelen': min(limit, 50)})
        if r.status_code != 200:
            raise GitError(f'Bitbucket: could not read the history (HTTP {r.status_code}).')
        return [{'sha': (c.get('hash') or '')[:8], 'message': (c.get('message') or '').split('\n')[0][:140],
                 'author': (c.get('author') or {}).get('raw', ''), 'date': c.get('date', ''),
                 'url': ((c.get('links') or {}).get('html') or {}).get('href', '')} for c in r.json().get('values', [])[:limit]]

    def create_repository(self, name, description=''):
        slug = slug_repo_name(name.split('/')[-1])
        ws = name.split('/')[0] if '/' in name else self.default_workspace()
        if self.req('get', f'{BITBUCKET_API}/repositories/{ws}/{slug}').status_code == 200:
            raise GitError(f'A repository named "{slug}" already exists in your Bitbucket workspace.')
        info = self.ensure_repository(slug, ws)
        return {'full_name': info['full_name'], 'default_branch': info.get('default_branch') or 'main', 'private': True,
                'url': f"https://bitbucket.org/{info['full_name']}"}

    def create_pull_request(self, full, head, base, title, body=''):
        r = self.req('post', f'{BITBUCKET_API}/repositories/{full}/pullrequests', json={
            'title': title[:200], 'description': (body or '')[:4000],
            'source': {'branch': {'name': head}}, 'destination': {'branch': {'name': base}}}, timeout=40)
        if r.status_code not in (200, 201):
            raise GitError(f'Bitbucket: could not open the pull request (HTTP {r.status_code}) {r.text[:150]}')
        info = r.json()
        return {'url': ((info.get('links') or {}).get('html') or {}).get('href', ''), 'number': info.get('id')}


def posixname(path: str) -> str:
    return path.rsplit('/', 1)[-1] or 'file'


# ============================================================
# FABRIQUE
# ============================================================
CLIENTS = {'github': GitHubClient, 'gitlab': GitLabClient, 'bitbucket': BitbucketClient}


def supported_platforms() -> list:
    return list(CLIENTS)


def get_client(platform: str, token: str) -> GitClient:
    cls = CLIENTS.get((platform or '').lower())
    if not cls:
        raise GitError(f'Unsupported Git platform: {platform or "unknown"}.')
    return cls(token)


def repo_name_pattern(platform: str) -> str:
    """Expression régulière d'un nom de dépôt valide pour la plateforme (GitLab accepte les sous-groupes)."""
    if (platform or '').lower() == 'gitlab':
        return r'^[A-Za-z0-9_.-]+(/[A-Za-z0-9_.-]+){0,5}$'
    return r'^[A-Za-z0-9_.-]+(/[A-Za-z0-9_.-]+)?$'
