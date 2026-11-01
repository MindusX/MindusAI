"""
forge_edit_core.py
==================
Briques PURES (sans Flask, sans base de données) partagées par :
  - site_editor.py   : mise à jour d'un site hébergé par l'IA
  - repo_editor.py   : modification d'un dépôt GitHub EXISTANT par l'IA
  - forge_verifier.py: boucle « tester -> regarder -> corriger »

Contenu : lecture de la réponse de l'IA (balises <<<FILE: ...>>>), contrôles de chaque fichier
(pas de raccourcis « reste inchangé », pas de fichier tronqué, CSS/JSON/HTML cohérents),
fusion avec le projet existant et calcul de ce qui a changé.
Le comportement est celui qui existait dans site_editor.py : il est seulement déplacé ici pour être réutilisé.
"""

import json
import posixpath
import re


class EditProblem(Exception):
    """La proposition de l'IA est refusée (message = motif, réutilisé pour la nouvelle tentative)."""


# ============================================================
# LECTURE DE LA RÉPONSE DE L'IA
# ============================================================
FILE_BLOCK_RE = re.compile(r'<<<FILE:[ \t]*(.+?)[ \t]*>>>[ \t]*\r?\n(.*?)\r?\n?<<<END FILE>>>', re.S)
DELETE_RE = re.compile(r'<<<DELETE:[ \t]*(.+?)[ \t]*>>>')
SUMMARY_RE = re.compile(r'<<<SUMMARY>>>\s*(.*?)\s*(?:<<<END SUMMARY>>>|<<<FILE:|<<<DELETE:|$)', re.S)


def parse_json(text: str) -> dict:
    t = (text or '').strip()
    i, j = t.find('{'), t.rfind('}')
    if i < 0 or j <= i:
        raise EditProblem("la réponse ne contient pas de JSON")
    try:
        data = json.loads(t[i:j + 1])
    except json.JSONDecodeError as e:
        raise EditProblem(f"JSON invalide ({e.msg}) : la réponse a peut-être été coupée, "
                          f"renvoie moins de fichiers ou des fichiers plus courts")
    if not isinstance(data, dict):
        raise EditProblem("la réponse n'est pas un objet JSON")
    return data


def parse_response(text: str) -> dict:
    """Réponse de l'IA -> {'summary', 'files': [{path, content}], 'deleted': [...]}.
    Format normal : balises <<<FILE: chemin>>> ... <<<END FILE>>> (aucun échappement possible à rater).
    Par tolérance, un ancien JSON {"summary","files","deleted"} reste accepté."""
    t = (text or '').strip()
    if '<<<FILE:' not in t and '<<<SUMMARY>>>' not in t:
        return parse_json(t)

    starts = re.findall(r'<<<FILE:[ \t]*(.+?)[ \t]*>>>', t)
    blocks = FILE_BLOCK_RE.findall(t)
    if len(blocks) < len(starts):
        done = {p.strip() for p, _ in blocks}
        cut = [p for p in starts if p.strip() not in done]
        raise EditProblem(f"la réponse a été coupée avant la fin de {cut[0] if cut else 'un fichier'} "
                          f"(balise <<<END FILE>>> manquante) ; renvoie les fichiers complets")
    summary = ''
    m = SUMMARY_RE.search(t)
    if m:
        summary = m.group(1).strip()
    return {
        'summary': summary,
        'files': [{'path': p.strip(), 'content': c} for p, c in blocks],
        'deleted': [d.strip() for d in DELETE_RE.findall(t)],
    }


# ============================================================
# CONTRÔLES
# ============================================================
PLACEHOLDER_RE = re.compile(
    r'(?i)^\s*(//|/\*|\*|#|<!--)\s*.*(rest of|the rest|reste d|unchanged|inchang|existing (code|styles?|content)|'
    r'(code|styles?|contenu) existant|same as (before|above)|identique|\.\.\.\s*(truncated|tronqu))'
)
REMOVAL_RE = re.compile(r'(?i)(supprim|retir|enl[eè]v|delete|remove|simplif|r[ée]duis|raccourci|shorten|vide)')
REF_RE = re.compile(r'''(?:href|src)\s*=\s*["']([^"'#?]+?)(?:[?#][^"']*)?["']''', re.I)
REF_EXT = ('.html', '.htm', '.css', '.js', '.mjs', '.json', '.svg', '.png', '.jpg', '.jpeg', '.gif',
           '.webp', '.ico', '.woff', '.woff2', '.pdf')


def norm_path(p) -> str:
    path = str(p or '').strip().replace('\\', '/').lstrip('/')
    if not path or '..' in path.split('/') or path.startswith('.git'):
        raise EditProblem(f"chemin interdit ou vide : « {p} »")
    return path


def missing_refs(path: str, content: str, all_paths: set) -> set:
    """Fichiers locaux référencés par une page HTML mais absents du projet."""
    if not path.lower().endswith(('.html', '.htm')):
        return set()
    missing = set()
    base = posixpath.dirname(path)
    for ref in REF_RE.findall(content):
        ref = ref.strip()
        if re.match(r'(?i)^(https?:|//|mailto:|tel:|data:|javascript:)', ref):
            continue
        if not ref.lower().endswith(REF_EXT):
            continue
        target = posixpath.normpath(ref.lstrip('/') if ref.startswith('/') else posixpath.join(base, ref))
        if target not in all_paths:
            missing.add(target)
    return missing


def check_file(path: str, old, new: str, allow_shrink: bool):
    if not isinstance(new, str) or not new.strip():
        raise EditProblem(f"{path} est vide")
    low = path.lower()
    if old is not None:
        old_lines = set(old.splitlines())
        for line in new.splitlines():
            if line not in old_lines and PLACEHOLDER_RE.search(line):
                raise EditProblem(f"{path} contient un raccourci du type « reste inchangé » ; "
                                  f"renvoie le fichier COMPLET")
        if not allow_shrink and len(old) >= 1500 and len(new) < 0.35 * len(old):
            raise EditProblem(f"{path} est beaucoup plus court que l'original ({len(new)} contre {len(old)} "
                              f"caractères) : il semble tronqué ; renvoie le fichier COMPLET")
    if low.endswith(('.html', '.htm')) and ((old is not None and '</html>' in old.lower()) or path == 'index.html'):
        if '</html>' not in new.lower():
            raise EditProblem(f"{path} est incomplet (balise </html> manquante)")
    if low.endswith('.css') and new.count('{') != new.count('}'):
        raise EditProblem(f"{path} a des accolades non équilibrées")
    if low.endswith('.json'):
        try:
            json.loads(new)
        except ValueError:
            raise EditProblem(f"{path} n'est pas un JSON valide")


# ============================================================
# FUSION
# ============================================================
def merge_changes(text_files: list, binaries: list, ai: dict, instructions: str,
                  require_index: bool = True, extra_paths=None) -> dict:
    """Applique la réponse de l'IA au projet. Lève EditProblem si quelque chose ne va pas.

    require_index : True pour un site statique (index.html doit rester à la racine) ;
                    False pour un dépôt quelconque.
    extra_paths   : chemins qui existent dans le dépôt mais n'ont pas été chargés (gros fichiers,
                    images trop lourdes...) : ils comptent comme « existants » pour les liens.
    """
    originals = {f['path']: f['content'] for f in text_files}
    binary_paths = {f['path'] for f in binaries} | set(extra_paths or ())
    allow_shrink = bool(REMOVAL_RE.search(instructions or ''))

    ai_files = ai.get('files') or []
    if not isinstance(ai_files, list):
        raise EditProblem('« files » doit être une liste')
    deleted_in = ai.get('deleted') or []
    if not isinstance(deleted_in, list):
        raise EditProblem('« deleted » doit être une liste')

    current = dict(originals)
    changed, created, deleted = [], [], []
    seen = set()
    for item in ai_files:
        if not isinstance(item, dict):
            raise EditProblem('élément de « files » invalide')
        path = norm_path(item.get('path'))
        if path in seen:
            raise EditProblem(f'fichier renvoyé deux fois : {path}')
        seen.add(path)
        if path in binary_paths:
            raise EditProblem(f'{path} est un fichier binaire ou non fourni : ne le renvoie pas')
        new = item.get('content')
        old = originals.get(path)
        if isinstance(new, str):
            if old is not None and new.rstrip('\r\n') == old.rstrip('\r\n'):
                continue                               # identique : rien à faire
            if new and not new.endswith('\n') and (old is None or old.endswith('\n')):
                new += '\n'                            # fin de fichier propre
        check_file(path, old, new, allow_shrink)
        current[path] = new
        (created if old is None else changed).append(path)

    for d in deleted_in:
        path = norm_path(d)
        if require_index and path == 'index.html':
            raise EditProblem('index.html ne peut pas être supprimé')
        if path in current:
            del current[path]
            deleted.append(path)

    if require_index and 'index.html' not in current:
        raise EditProblem('index.html doit rester à la racine du projet')

    # Aucun NOUVEAU lien cassé (les liens déjà cassés avant la mise à jour ne sont pas notre affaire).
    all_new = set(current) | binary_paths
    all_old = set(originals) | binary_paths
    for path in changed + created:
        before = missing_refs(path, originals.get(path, ''), all_old) if path in originals else set()
        broken = missing_refs(path, current[path], all_new) - before
        if broken:
            raise EditProblem(f"{path} référence des fichiers qui n'existent pas : {', '.join(sorted(broken))}. "
                              f"Crée-les ou corrige les liens")

    return {'current': current, 'changed': changed, 'created': created, 'deleted': deleted,
            'summary': str(ai.get('summary') or '').strip()}


def diff_files(originals: dict, current: dict) -> dict:
    """Compare deux dictionnaires {chemin: contenu} -> {'changed', 'created', 'deleted'} (listes triées)."""
    changed = sorted(p for p in current if p in originals and current[p].rstrip('\r\n') != originals[p].rstrip('\r\n'))
    created = sorted(p for p in current if p not in originals)
    deleted = sorted(p for p in originals if p not in current)
    return {'changed': changed, 'created': created, 'deleted': deleted}
