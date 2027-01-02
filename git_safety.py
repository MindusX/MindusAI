"""
git_safety.py — Mindus Forge ne supprime JAMAIS un dépôt Git distant (GitHub, GitLab, Bitbucket, Gitea…).

Supprimer un fichier, une branche de travail ou une copie locale reste permis : seule la suppression du dépôt
(projet) lui-même est bloquée, quel que soit le jeton de l'utilisateur et ses permissions.
"""
import re
from urllib.parse import unquote, urlsplit

# Chemins qui désignent LE dépôt lui-même (rien après) : DELETE dessus = suppression du dépôt.
_REPO_ROOT = (
    re.compile(r'^(?:/api/v3)?/repos/[^/]+/[^/]+$'),          # GitHub, GitHub Enterprise
    re.compile(r'^/api/v1/repos/[^/]+/[^/]+$'),               # Gitea / Forgejo / Codeberg
    re.compile(r'^/api/v4/projects/[^/]+$'),                  # GitLab (id ou groupe%2Fprojet)
    re.compile(r'^/2\.0/repositories/[^/]+/[^/]+$'),          # Bitbucket Cloud
    re.compile(r'^/rest/api/[^/]+/projects/[^/]+/repos/[^/]+$'),  # Bitbucket Server
)
# Nom d'un outil (agent IA, plugin MCP) qui supprime un dépôt.
_TOOL = re.compile(r'(?:delete|destroy|remove|drop|wipe|purge)[a-z]*[_\-. ]*(?:a[_\-. ]?|the[_\-. ]?)?(?:git[a-z]*[_\-. ]*)?'
                   r'(?:repo(?:sitory|sitories|s)?|project)$|^(?:repo|repository)[_\-. ]*(?:delete|destroy|remove)$', re.I)

MESSAGE = ("Mindus Forge ne supprime pas les dépôts Git. Si vous voulez vraiment supprimer un dépôt, "
           "faites-le vous-même sur votre hébergeur Git.")


class RepositoryDeletionBlocked(Exception):
    def __init__(self):
        super().__init__(MESSAGE)


def is_repository_deletion(method: str, url: str) -> bool:
    if str(method).upper() != 'DELETE':
        return False
    path = urlsplit(str(url)).path.rstrip('/')
    # GitLab écrit « groupe%2Fprojet » : on compare le chemin encodé, puis décodé pour les autres.
    return any(p.match(path) for p in _REPO_ROOT) or any(p.match(unquote(path)) for p in _REPO_ROOT)


def check_request(method: str, url: str) -> None:
    if is_repository_deletion(method, url):
        raise RepositoryDeletionBlocked()


def is_repository_deletion_tool(name: str) -> bool:
    return bool(_TOOL.search(str(name or '').strip()))
