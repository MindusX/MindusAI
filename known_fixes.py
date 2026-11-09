"""
known_fixes.py
==============
Corrections DÉTERMINISTES (sans IA) des erreurs classiques des projets générés par IA.
Elles passent AVANT l'appel à l'IA de réparation : plus rapides, gratuites et fiables.

  apply_known_fixes(files, error_text='') -> (nouveaux_fichiers, [descriptions])

  - error_text vide    : contrôle STATIQUE préventif (avant même de lancer le backend) ;
  - error_text rempli  : on n'applique que les corrections qui correspondent à l'erreur lue dans les logs.

Corrections actuelles :
  - sqlalchemy.exc.AmbiguousForeignKeysError : plusieurs clés étrangères relient deux modèles et la
    `db.relationship(...)` ne dit pas laquelle -> on ajoute `foreign_keys='Modèle.colonne'`.

Ne lève jamais d'exception : en cas de doute, les fichiers sont rendus inchangés (l'IA prendra le relais).
"""

import ast
import logging
import re
from typing import Dict, List, Optional, Tuple

logger = logging.getLogger(__name__)

_AMBIGUOUS_RE = re.compile(r"AmbiguousForeignKeysError|multiple foreign key paths linking the tables", re.I)


def _snake(name: str) -> str:
    s = re.sub(r'(.)([A-Z][a-z]+)', r'\1_\2', name)
    return re.sub(r'([a-z0-9])([A-Z])', r'\1_\2', s).lower()


def _call_name(node: ast.AST) -> str:
    f = getattr(node, 'func', None)
    if isinstance(f, ast.Attribute):
        return f.attr
    if isinstance(f, ast.Name):
        return f.id
    return ''


def _str_const(node: Optional[ast.AST]) -> Optional[str]:
    if isinstance(node, ast.Constant) and isinstance(node.value, str):
        return node.value
    return None


def _targets(stmt: ast.stmt) -> Tuple[Optional[str], Optional[ast.AST]]:
    """(nom de l'attribut, valeur) pour `x = ...` et `x: T = ...`."""
    if isinstance(stmt, ast.Assign) and len(stmt.targets) == 1 and isinstance(stmt.targets[0], ast.Name):
        return stmt.targets[0].id, stmt.value
    if isinstance(stmt, ast.AnnAssign) and isinstance(stmt.target, ast.Name) and stmt.value is not None:
        return stmt.target.id, stmt.value
    return None, None


def _fk_target_table(call: ast.Call) -> Optional[str]:
    """Table visée par un db.Column(..., db.ForeignKey('table.col'))."""
    parts = list(call.args) + [k.value for k in call.keywords]
    for a in parts:
        if isinstance(a, ast.Call) and _call_name(a) == 'ForeignKey' and a.args:
            ref = _str_const(a.args[0])
            if ref and '.' in ref:
                return ref.rsplit('.', 1)[0].split('.')[-1]
    return None


class _Model:
    def __init__(self, name: str, path: str, node: ast.ClassDef):
        self.name, self.path, self.node = name, path, node
        self.table = _snake(name)
        self.fks: List[Tuple[str, str]] = []                  # (colonne, table visée)
        self.rels: List[Tuple[str, str, ast.Call]] = []       # (attribut, classe cible, appel relationship)
        for stmt in node.body:
            attr, val = _targets(stmt)
            if not attr or not isinstance(val, ast.Call):
                continue
            if attr == '__tablename__':
                continue
            cname = _call_name(val)
            if cname in ('Column', 'mapped_column'):
                tgt = _fk_target_table(val)
                if tgt:
                    self.fks.append((attr, tgt))
            elif cname == 'relationship' and val.args:
                target = _str_const(val.args[0]) or (val.args[0].id if isinstance(val.args[0], ast.Name) else None)
                if target:
                    self.rels.append((attr, target.split('.')[-1], val))
        for stmt in node.body:
            if isinstance(stmt, ast.Assign) and len(stmt.targets) == 1 and isinstance(stmt.targets[0], ast.Name) \
                    and stmt.targets[0].id == '__tablename__':
                t = _str_const(stmt.value)
                if t:
                    self.table = t


def _collect(files: List[dict]) -> Dict[str, _Model]:
    models: Dict[str, _Model] = {}
    for f in files:
        if f.get('encoding') == 'base64' or not str(f.get('path', '')).endswith('.py'):
            continue
        try:
            tree = ast.parse(f['content'])
        except SyntaxError:
            continue
        for node in ast.walk(tree):
            if isinstance(node, ast.ClassDef):
                m = _Model(node.name, f['path'], node)
                if m.fks or m.rels:
                    models[node.name] = m
    return models


def _choose(owner: _Model, attr: str, target: _Model) -> Optional[Tuple[str, str]]:
    """Choisit LA clé étrangère voulue entre deux modèles. Retourne (classe_qui_porte_la_colonne, colonne) ou None."""
    on_owner = [c for c, t in owner.fks if t == target.table]       # owner -> target (plusieurs-à-un)
    on_target = [c for c, t in target.fks if t == owner.table]      # target -> owner (un-à-plusieurs)
    if len(on_owner) + len(on_target) < 2:
        return None                                                  # pas ambigu
    base = attr[:-1] if attr.endswith('s') else attr
    for col in on_owner:                                             # ex. `correct_choice` -> `correct_choice_id`
        if col in (attr + '_id', base + '_id'):
            return owner.name, col
    pref_t = _snake(owner.name) + '_id'                              # ex. Choice.question_id pour Question.choices
    if pref_t in on_target:
        return target.name, pref_t
    pref_o = _snake(target.name) + '_id'
    if pref_o in on_owner:
        return owner.name, pref_o
    if len(on_target) == 1 and not on_owner:
        return target.name, on_target[0]
    if len(on_owner) == 1 and not on_target:
        return owner.name, on_owner[0]
    return None


def _has_foreign_keys(call: ast.Call) -> bool:
    return any(k.arg in ('foreign_keys', 'primaryjoin', 'secondary') for k in call.keywords)


def _insert_kwarg(lines: List[str], call: ast.Call, text: str) -> bool:
    """Ajoute `, text` juste avant la parenthèse fermante de l'appel."""
    end_line = call.end_lineno - 1
    line = lines[end_line]
    raw = line.encode('utf-8')
    idx = call.end_col_offset - 1                                    # position (en octets) de la ')'
    if idx < 0 or idx >= len(raw) or raw[idx:idx + 1] != b')':
        return False
    before = raw[:idx].decode('utf-8').rstrip()
    sep = '' if before.endswith(('(', ',')) else ', '
    lines[end_line] = before + sep + text + raw[idx:].decode('utf-8')
    return True


def fix_ambiguous_foreign_keys(files: List[dict]) -> Tuple[List[dict], List[str]]:
    models = _collect(files)
    if not models:
        return files, []
    edits: Dict[str, List[Tuple[ast.Call, str]]] = {}
    notes: List[str] = []
    for m in models.values():
        for attr, target_name, call in m.rels:
            t = models.get(target_name)
            if not t or _has_foreign_keys(call):
                continue
            pick = _choose(m, attr, t)
            if not pick:
                continue
            owner_cls, col = pick
            edits.setdefault(m.path, []).append((call, f"foreign_keys='{owner_cls}.{col}'"))
            notes.append(f"{m.name}.{attr}: foreign_keys='{owner_cls}.{col}'")
    if not edits:
        return files, []
    out = []
    for f in files:
        todo = edits.get(f.get('path'))
        if not todo:
            out.append(f)
            continue
        lines = f['content'].split('\n')
        # de la fin vers le début : les positions des appels précédents restent valables
        for call, text in sorted(todo, key=lambda e: (e[0].end_lineno, e[0].end_col_offset), reverse=True):
            _insert_kwarg(lines, call, text)
        new_content = '\n'.join(lines)
        try:
            ast.parse(new_content)                                   # ne jamais livrer un fichier cassé
        except SyntaxError:
            logger.warning(f"known_fixes: correction annulée pour {f.get('path')} (syntaxe invalide)")
            out.append(f)
            continue
        nf = dict(f)
        nf['content'] = new_content
        out.append(nf)
    changed = [n for n in notes]
    return out, changed


def apply_known_fixes(files: List[dict], error_text: str = '') -> Tuple[List[dict], List[str]]:
    """Applique les corrections déterministes. Retourne (fichiers, descriptions) — descriptions vide = rien changé."""
    try:
        notes: List[str] = []
        current = list(files or [])
        if not error_text or _AMBIGUOUS_RE.search(error_text):
            current, n = fix_ambiguous_foreign_keys(current)
            if n:
                notes.append('SQLAlchemy ambiguous foreign keys fixed (' + '; '.join(n[:4]) + ')')
        return (current, notes) if notes else (files, [])
    except Exception as e:                                           # jamais d'exception vers l'appelant
        logger.error(f'known_fixes: erreur inattendue: {e}', exc_info=True)
        return files, []
