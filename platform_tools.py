# -*- coding: utf-8 -*-
"""Outils du chat pour MANIPULER les plateformes Git (GitHub, GitLab, Bitbucket) et d'hébergement.

Lecture seule (toujours permis) :
  list_git_platforms, list_branches, list_commits, list_hosted_sites
Actions (uniquement sur demande claire de l'utilisateur — vérifié aussi côté serveur) :
  create_repository (TOUJOURS privé), create_branch, create_pull_request, redeploy_site, host_repository

Jamais : suppression, force-push, changement de visibilité d'un dépôt.
Chaque fonction retourne le format standard des outils : {'success','data','error','code',...}.
"""
import logging
import re
from datetime import datetime, timezone
from typing import Any, Dict, List, Optional

import git_providers

logger = logging.getLogger(__name__)

GIT_PLATFORMS = ('github', 'gitlab', 'bitbucket')
MUTATING = {'update_repositories', 'create_repository', 'create_branch', 'create_pull_request', 'redeploy_site', 'host_repository'}
MAX_HOST_FILES = 400


def _ok(data=None, platform=None):
    return {'success': True, 'data': data, 'error': None, 'platform': platform, 'action_url': None, 'action_label': None}


def _err(msg, code=None, data=None, platform=None):
    return {'success': False, 'data': data, 'error': msg, 'code': code, 'platform': platform,
            'action_url': None, 'action_label': None}


# ------------------------------------------------------------------ garde-fou : jamais d'action sur une simple question
_ACTION = re.compile(r"(?i)(\b(cr[ée]+\w*|ajout\w*|lance\w*|d[ée]ploie\w*|red[ée]ploie\w*|h[ée]berge\w*|ouvre\w*|ouvrir|publi\w*|"
                     r"pousse\w*|branche|merge\w*|fusionn\w*|fais|faire|mets?|mettre|cr[ée]er|create|open|deploy|host|redeploy|"
                     r"push|publish|make|add|launch|start|go|vas[- ]?y|oui|ok|okay|yes|d['’]accord|continu\w*|r[ée]essa\w*|relance\w*|"
                     r"modifi\w*|corrig\w*|am[ée]lior\w*|jou|maj|refais|refaire|transforme\w*|rends?|rendre|impl[ée]ment\w*|"
                     r"int[eèé]gr\w*|d[ée]velopp\w*|update|upgrade|fix|improve|change\w*|remplace\w*)\b|"
                     r"pull request|merge request)")


def action_allowed(tool_name: str, user_message: Optional[str]) -> Optional[str]:
    """None si l'action est permise ; sinon le message à renvoyer à l'IA. Sans message connu : permis (appel interne)."""
    if tool_name not in MUTATING or not user_message:
        return None
    text = user_message.strip()
    short_yes = len(text) <= 60 and re.match(r"(?i)^\W*(oui|ouais|ok|okay|yes|vas[- ]?y|go|d['’]accord|fais[- ]le|lance|c['’]est bon|parfait)\b", text)
    try:
        import repo_assistant
        question = repo_assistant.is_question_not_order(text)
    except Exception:
        question = '?' in text
    if (question and not short_yes) or not _ACTION.search(text):
        return ("ACTION REFUSÉE : le dernier message de l'utilisateur est une question ou n'ordonne pas cette action. "
                "Réponds à sa question sans rien modifier ; propose l'action et attends qu'il la demande clairement.")
    return None


# ------------------------------------------------------------------ accès aux plateformes Git
def _token(platform: str, user_id: int) -> str:
    import repo_editor
    return repo_editor._resolve_token(platform, user_id) or ''


def _connected_git(user_id: int) -> List[str]:
    return [p for p in GIT_PLATFORMS if _token(p, user_id)]


def _client(platform: str, user_id: int):
    tok = _token(platform, user_id)
    if not tok:
        raise git_providers.GitError(f'Connect {git_providers.PLATFORM_LABELS.get(platform, platform)} in Plugins first.')
    return git_providers.get_client(platform, tok)


def _open(user_id: int, repository: str):
    """(client, nom complet, infos, plateforme) pour un dépôt désigné par son nom ou son contenu ; lève ValueError si ambigu."""
    import repo_assistant
    import repo_editor
    repo, cands = repo_assistant._resolve(user_id, repository)
    if repo is None:
        if not cands:
            raise ValueError(f"Aucun dépôt ne correspond à « {repository} ».")
        names = ', '.join(c.get('full_name') or c.get('name') for c in cands[:5])
        raise ValueError(f"Plusieurs dépôts pourraient correspondre ({names}) : demande à l'utilisateur lequel.")
    platform = (repo.get('platform') or 'github').lower()
    gh, _tok, full, info = repo_editor._open_repo(platform, user_id, None, repo.get('full_name') or repo.get('name'))
    return gh, full, info, platform


def _ago(iso: str) -> str:
    try:
        d = datetime.fromisoformat((iso or '').replace('Z', '+00:00'))
        if d.tzinfo is None:
            d = d.replace(tzinfo=timezone.utc)
        sec = max(0, int((datetime.now(timezone.utc) - d).total_seconds()))
    except Exception:
        return ''
    if sec < 90:
        return "à l'instant"
    if sec < 3600:
        return f'il y a {sec // 60} min'
    if sec < 86400:
        return f'il y a {sec // 3600} h'
    return f'il y a {sec // 86400} j'


def _wrap(fn, *args, **kw):
    try:
        return fn(*args, **kw)
    except ValueError as e:
        return _err(str(e), 'BAD_REQUEST')
    except git_providers.GitError as e:
        return _err(str(e), 'GIT_ERROR')
    except Exception as e:
        try:
            import repo_editor
            if isinstance(e, repo_editor.RepoEditFailed):
                return _err(str(e), 'GIT_ERROR')
        except Exception:
            pass
        logger.error(f'platform_tools.{getattr(fn, "__name__", "?")}: {e}', exc_info=True)
        return _err(f'Opération impossible : {str(e)[:300]}', 'INTERNAL_ERROR')


# ------------------------------------------------------------------ outils Git
def list_git_platforms(user_id: int) -> Dict[str, Any]:
    def run():
        out = []
        for p in GIT_PLATFORMS:
            tok = _token(p, user_id)
            row = {'platform': p, 'name': git_providers.PLATFORM_LABELS[p], 'connected': bool(tok)}
            if tok:
                try:
                    row['account'] = git_providers.get_client(p, tok).login()
                except Exception as e:
                    row['connected'] = False
                    row['problem'] = str(e)[:160]
            out.append(row)
        return _ok({'git_platforms': out, 'plugins_url': '/plugins',
                    'note': 'Les dépôts créés par Mindus sont toujours privés. Pour connecter une plateforme : page Plugins.'})
    return _wrap(run)


def create_repository(user_id: int, name: str = '', platform: str = '', description: str = '') -> Dict[str, Any]:
    def run():
        nm = (name or '').strip()
        if not nm:
            return _err("Précise le nom du nouveau dépôt.", 'MISSING_NAME')
        plat = (platform or '').lower().strip()
        if plat and plat not in GIT_PLATFORMS:
            return _err(f"Plateforme Git inconnue : {platform}. Choix : github, gitlab, bitbucket.", 'BAD_PLATFORM')
        connected = _connected_git(user_id)
        if not plat:
            if not connected:
                return _err("Aucune plateforme Git n'est connectée. Connecte GitHub, GitLab ou Bitbucket dans Plugins.", 'NOT_CONNECTED')
            if len(connected) > 1:
                return _ok({'needs_choice': True, 'platforms': connected,
                            'message': "Plusieurs plateformes Git sont connectées : demande laquelle utiliser, rien n'a été créé."})
            plat = connected[0]
        info = _client(plat, user_id).create_repository(nm, description)
        try:
            import repo_assistant
            repo_assistant._CACHE.pop(user_id, None)           # le nouveau dépôt doit apparaître tout de suite dans la liste
        except Exception:
            pass
        return _ok({'created': True, 'repository': info['full_name'], 'private': True, 'default_branch': info['default_branch'],
                    'url': info['url'], 'platform': plat}, platform=plat)
    return _wrap(run)


def list_branches(user_id: int, repository: str = '', limit: int = 30) -> Dict[str, Any]:
    def run():
        if not (repository or '').strip():
            return _err("Précise le dépôt.", 'MISSING_REPO')
        gh, full, info, plat = _open(user_id, repository)
        return _ok({'repository': full, 'default_branch': info.get('default_branch'),
                    'branches': gh.list_branches(full, max(1, min(int(limit or 30), 100)))}, platform=plat)
    return _wrap(run)


def list_commits(user_id: int, repository: str = '', branch: str = '', limit: int = 10) -> Dict[str, Any]:
    def run():
        if not (repository or '').strip():
            return _err("Précise le dépôt.", 'MISSING_REPO')
        gh, full, info, plat = _open(user_id, repository)
        br = (branch or '').strip() or info.get('default_branch') or ''
        commits = gh.list_commits(full, br, max(1, min(int(limit or 10), 30)))
        for c in commits:
            c['ago'] = _ago(c.get('date'))
        return _ok({'repository': full, 'branch': br, 'last_update': commits[0]['ago'] if commits else None, 'commits': commits,
                    'note': "Utilise « ago » pour dire depuis quand le dépôt a été modifié pour la dernière fois (dates en UTC)."},
                   platform=plat)
    return _wrap(run)


def create_branch(user_id: int, repository: str = '', branch: str = '', from_branch: str = '') -> Dict[str, Any]:
    def run():
        import unicodedata
        plain = unicodedata.normalize('NFKD', (branch or '').strip()).encode('ascii', 'ignore').decode()
        nm = re.sub(r'[^A-Za-z0-9._/-]+', '-', plain).strip('-/.')
        if not (repository or '').strip() or not nm:
            return _err("Précise le dépôt et le nom de la nouvelle branche.", 'MISSING_ARGS')
        gh, full, info, plat = _open(user_id, repository)
        base = (from_branch or '').strip() or info.get('default_branch') or 'main'
        if gh.branch_sha(full, nm):
            return _ok({'repository': full, 'branch': nm, 'created': False, 'note': 'Cette branche existe déjà.'}, platform=plat)
        gh.ensure_branch(full, nm, base)
        return _ok({'repository': full, 'branch': nm, 'from': base, 'created': True,
                    'note': "Pour y faire des modifications : update_repositories avec le paramètre branch, puis create_pull_request."},
                   platform=plat)
    return _wrap(run)


def create_pull_request(user_id: int, repository: str = '', head: str = '', base: str = '', title: str = '',
                        body: str = '') -> Dict[str, Any]:
    def run():
        if not (repository or '').strip() or not (head or '').strip():
            return _err("Précise le dépôt et la branche à fusionner (head).", 'MISSING_ARGS')
        gh, full, info, plat = _open(user_id, repository)
        target = (base or '').strip() or info.get('default_branch') or 'main'
        if head.strip() == target:
            return _err("La branche source et la branche cible sont identiques.", 'BAD_REQUEST')
        if not gh.branch_sha(full, head.strip()):
            return _err(f"La branche « {head} » n'existe pas dans {full}.", 'BRANCH_NOT_FOUND')
        pr = gh.create_pull_request(full, head.strip(), target, (title or f'Mise à jour : {head}').strip(), body or '')
        return _ok({'repository': full, 'head': head.strip(), 'base': target, 'url': pr['url'], 'number': pr['number'],
                    'note': "Demande de fusion ouverte : rien n'est fusionné tant que l'utilisateur ne l'accepte pas sur la plateforme."},
                   platform=plat)
    return _wrap(run)


# ------------------------------------------------------------------ outils d'hébergement
def list_hosted_sites(user_id: int, name: str = '') -> Dict[str, Any]:
    def run():
        from models_hosting import HostedSite
        q = HostedSite.query.filter_by(user_id=user_id)
        nm = (name or '').strip().lower()
        if nm:
            q = q.filter(HostedSite.name.ilike(f'%{nm}%'))
        sites = q.order_by(HostedSite.updated_at.desc()).limit(25).all()
        import hosting_service
        rows = []
        for s in sites:
            d = s.to_dict()
            rows.append({'name': d['name'], 'provider': d['provider'], 'url': d['public_url'], 'status': d['status'],
                         'version': d['current_version'], 'online': d['health_ok'], 'error': (d['error_message'] or '')[:200] or None,
                         'repo': s.repo_full_name, 'updated_at': (d['updated_at'] or '')[:16]})
        return _ok({'sites': rows, 'count': len(rows), 'connected_hosts': hosting_service.connected_providers(user_id),
                    'note': 'status : live = en ligne, deploying = en construction, failed = échec (voir « error »).'})
    return _wrap(run)


def redeploy_site(user_id: int, name: str = '') -> Dict[str, Any]:
    def run():
        from flask import current_app
        import hosting_service
        from chat_tools_handlers import _find_hosted_site
        site = _find_hosted_site(user_id, name)
        if not site:
            return _err("Aucun site hébergé de ce nom : utilise list_hosted_sites pour voir les noms exacts.", 'SITE_NOT_FOUND')
        if site.status == 'deploying':
            return _ok({'site': site.name, 'started': False, 'note': 'Un déploiement est déjà en cours pour ce site.'})
        if not (site.current_version or 0):
            return _err("Ce site n'a encore aucune version enregistrée à redéployer.", 'NO_VERSION')
        hosting_service.start_deploy(current_app._get_current_object(), site.id, site.current_version, user_id,
                                     hosting_service.resolve_github_token(user_id))
        return _ok({'site': site.name, 'started': True, 'version': site.current_version, 'provider': site.provider,
                    'note': "Redéploiement lancé en arrière-plan (1 à 3 minutes selon l'hébergeur). Vérifie ensuite avec list_hosted_sites."},
                   platform=site.provider)
    return _wrap(run)


def host_repository(user_id: int, repository: str = '', provider: str = '', project_name: str = '') -> Dict[str, Any]:
    """Publie un dépôt qui contient un SITE STATIQUE (index.html à la racine) chez un hébergeur connecté. Lecture du dépôt seule."""
    def run():
        import hosting_service
        import repo_editor
        from chat_tools_handlers import handle_deploy_website
        if not (repository or '').strip():
            return _err("Précise le dépôt à héberger.", 'MISSING_REPO')
        gh, full, info, plat = _open(user_id, repository)
        connected = hosting_service.connected_providers(user_id)
        prov = (provider or '').strip().lower() or hosting_service.default_static_provider(connected) or (connected[0] if connected else '')
        if not prov:
            return _err("Aucun hébergeur n'est connecté. Connecte Netlify (gratuit), Render ou Cloudflare Pages dans Plugins.", 'NOT_CONNECTED')
        if info.get('empty'):
            return _err("Ce dépôt est vide : il n'y a rien à héberger.", 'EMPTY_REPO')
        branch = info.get('default_branch') or 'main'
        entries = gh.tree(full, gh.branch_sha(full, branch))
        if 'index.html' not in {e['path'] for e in entries}:
            return _err("Ce dépôt n'est pas un site statique (pas de index.html à la racine). Seuls les sites statiques peuvent être "
                        "hébergés ainsi ; pour un backend, utilise le déploiement Render depuis Plugins.", 'NOT_STATIC')
        cand = [e for e in entries if repo_editor._is_text_candidate(e)]
        if len(cand) > MAX_HOST_FILES:
            return _err(f"Trop de fichiers pour un site statique ({len(cand)}).", 'TOO_MANY_FILES')
        files = repo_editor._fetch(gh, full, cand) + repo_editor._fetch_assets(gh, full, entries)
        name = (project_name or '').strip() or full.split('/')[-1]
        res = handle_deploy_website(user_id, platform=prov, project_name=name, files=files, framework='static')
        if isinstance(res, dict) and res.get('success'):
            res.setdefault('data', {})
            if isinstance(res['data'], dict):
                res['data']['source_repository'] = full
        return res
    return _wrap(run)


# ------------------------------------------------------------------ schémas + exécution
def tools_definition() -> List[Dict[str, Any]]:
    def fn(name, desc, props, required=None):
        params = {"type": "object", "properties": props}
        if required:
            params["required"] = required
        return {"type": "function", "function": {"name": name, "description": desc, "parameters": params}}

    s = lambda d: {"type": "string", "description": d}
    return [
        fn("list_git_platforms", "Dit quelles plateformes Git (GitHub, GitLab, Bitbucket) sont connectées et avec quel compte. Lecture seule.", {}),
        fn("list_branches", "Liste les branches d'un dépôt de l'utilisateur. Lecture seule.",
           {"repository": s("Nom ou description du dépôt"), "limit": {"type": "integer", "description": "Défaut 30"}}, ["repository"]),
        fn("list_commits", ("Historique récent d'un dépôt (messages, auteurs, « ago » = depuis combien de temps). À utiliser pour répondre à "
                            "« quand le dépôt a-t-il été mis à jour ? » ou « qu'est-ce qui a changé ? ». Lecture seule."),
           {"repository": s("Nom ou description du dépôt"), "branch": s("Branche (vide = par défaut)"),
            "limit": {"type": "integer", "description": "Défaut 10, max 30"}}, ["repository"]),
        fn("list_hosted_sites", "Liste les sites hébergés de l'utilisateur (hébergeur, adresse, statut en ligne / en construction / échec, version). Lecture seule.",
           {"name": s("Filtre par nom (vide = tous)")}),
        fn("create_repository", ("CRÉE un nouveau dépôt Git PRIVÉ vide. À n'appeler QUE si l'utilisateur demande clairement de créer un dépôt. "
                                 "Si plusieurs plateformes Git sont connectées et qu'il n'a pas choisi, demande-lui."),
           {"name": s("Nom du dépôt"), "platform": s("github, gitlab ou bitbucket (vide = la seule connectée)"),
            "description": s("Description courte (optionnel)")}, ["name"]),
        fn("create_branch", "CRÉE une branche dans un dépôt (à partir de la branche par défaut). Seulement sur demande claire de l'utilisateur.",
           {"repository": s("Nom ou description du dépôt"), "branch": s("Nom de la nouvelle branche"),
            "from_branch": s("Branche de départ (vide = par défaut)")}, ["repository", "branch"]),
        fn("create_pull_request", ("OUVRE une demande de fusion (pull request / merge request) d'une branche vers une autre. Ne fusionne rien. "
                                   "Seulement sur demande claire de l'utilisateur."),
           {"repository": s("Nom ou description du dépôt"), "head": s("Branche contenant les changements"),
            "base": s("Branche cible (vide = par défaut)"), "title": s("Titre"), "body": s("Description")}, ["repository", "head"]),
        fn("redeploy_site", "REDÉPLOIE la dernière version enregistrée d'un site hébergé. Seulement sur demande claire de l'utilisateur.",
           {"name": s("Nom du site hébergé (vide = le plus récent)")}),
        fn("host_repository", ("HÉBERGE en ligne (public) un dépôt qui contient un site statique (index.html à la racine) chez un hébergeur connecté "
                               "(Netlify par défaut). Ne modifie pas le dépôt. Seulement sur demande claire de l'utilisateur."),
           {"repository": s("Nom ou description du dépôt"), "provider": s("netlify, render, cloudflare... (vide = par défaut)"),
            "project_name": s("Nom du site (vide = nom du dépôt)")}, ["repository"]),
    ]


TOOL_NAMES = {'list_git_platforms', 'list_branches', 'list_commits', 'list_hosted_sites', 'create_repository',
              'create_branch', 'create_pull_request', 'redeploy_site', 'host_repository'}


def execute(tool_name: str, args: Dict[str, Any], user_id: int, user_message: Optional[str] = None) -> Optional[Dict[str, Any]]:
    """Résultat si l'outil est un des nôtres, sinon None."""
    if tool_name not in TOOL_NAMES:
        return None
    refusal = action_allowed(tool_name, user_message)
    if refusal:
        logger.warning(f'platform_tools: {tool_name} refusé (message non directif)')
        return _err(refusal, 'NOT_REQUESTED')
    a = args or {}
    if tool_name == 'list_git_platforms':
        return list_git_platforms(user_id)
    if tool_name == 'list_branches':
        return list_branches(user_id, a.get('repository') or '', a.get('limit') or 30)
    if tool_name == 'list_commits':
        return list_commits(user_id, a.get('repository') or '', a.get('branch') or '', a.get('limit') or 10)
    if tool_name == 'list_hosted_sites':
        return list_hosted_sites(user_id, a.get('name') or '')
    if tool_name == 'create_repository':
        return create_repository(user_id, a.get('name') or '', a.get('platform') or '', a.get('description') or '')
    if tool_name == 'create_branch':
        return create_branch(user_id, a.get('repository') or '', a.get('branch') or '', a.get('from_branch') or '')
    if tool_name == 'create_pull_request':
        return create_pull_request(user_id, a.get('repository') or '', a.get('head') or '', a.get('base') or '',
                                   a.get('title') or '', a.get('body') or '')
    if tool_name == 'redeploy_site':
        return redeploy_site(user_id, a.get('name') or '')
    if tool_name == 'host_repository':
        return host_repository(user_id, a.get('repository') or '', a.get('provider') or '', a.get('project_name') or '')
    return None
