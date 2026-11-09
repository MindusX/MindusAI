"""
log_analyzer.py
===============
Comprend les logs d'un backend, qu'ils viennent du TEST LOCAL (backend_sandbox.py) ou de RENDER
(render_logs / deploy_doctor.py). Fonctions pures : aucune base de données, aucun réseau.

  strip_ansi(text)                 -> texte sans codes de couleur
  last_traceback(text)             -> dernière trace d'erreur Python complète (ou None)
  project_frames(trace, paths)     -> [(fichier_du_projet, ligne, fonction)] : où, DANS LE CODE DU PROJET, ça casse
  analyze(text, paths=None)        -> diagnostic : {kind, summary, exception, files, hints, signature, transient}
  crash_detected(text)             -> True si les logs montrent que le serveur ne démarre pas (inutile d'attendre)
  format_for_ai(analysis, log)     -> texte prêt à donner à l'IA qui corrige

Le diagnostic contient des « hints » : des conseils précis pour les erreurs que les IA génératrices font le plus
souvent (ex. Flask 2.3+ a supprimé `before_first_request`). Ils sont donnés à l'IA de correction avec les logs.
"""

import hashlib
import re
from typing import Dict, List, Optional, Tuple

_ANSI = re.compile(r'\x1b\[[0-9;?]*[ -/]*[@-~]')
_FRAME = re.compile(r'File "([^"]+)", line (\d+), in (\S+)')
_TRACE_START = 'Traceback (most recent call last):'
_CHAIN = ('During handling of the above exception', 'The above exception was the direct cause')


def strip_ansi(text: str) -> str:
    return _ANSI.sub('', text or '')


def _short(txt, n=300) -> str:
    return re.sub(r'\s+', ' ', str(txt or '')).strip()[:n]


# ============================================================
# TRACES PYTHON
# ============================================================
def last_traceback(text: str) -> Optional[str]:
    """Dernière trace d'erreur Python (de « Traceback » jusqu'à la ligne de l'exception), ou None."""
    lines = strip_ansi(text).splitlines()
    starts = [i for i, ln in enumerate(lines) if _TRACE_START in ln]
    if not starts:
        return None
    i = starts[-1]
    out = [lines[i].strip() if not lines[i].startswith((' ', '\t')) else lines[i]]
    j = i + 1
    while j < len(lines):
        ln = lines[j]
        if not ln.strip():
            j += 1
            continue
        if ln.startswith((' ', '\t')) or ln.lstrip().startswith(('File "', '^', '~')):
            out.append(ln)
            j += 1
            continue
        out.append(ln)                              # ligne de l'exception : fin de la trace
        # exceptions chaînées : on garde la trace courante seulement (la dernière est la vraie cause visible)
        if len(out) > 120:
            out = out[:20] + ['  ...'] + out[-60:]
        return '\n'.join(out)
        j += 1
    return '\n'.join(out[-80:])


def exception_line(trace: Optional[str]) -> str:
    if not trace:
        return ''
    for ln in reversed(trace.splitlines()):
        if ln.strip() and not ln.startswith((' ', '\t')):
            return ln.strip()
    return ''


def project_frames(trace: Optional[str], paths: List[str]) -> List[Tuple[str, int, str]]:
    """Trames de la trace qui sont dans NOS fichiers (le chemin chez Render ou en local est ramené au chemin du projet)."""
    if not trace or not paths:
        return []
    pset = set(paths)
    out = []
    for m in _FRAME.finditer(trace):
        raw = m.group(1).replace('\\', '/')
        if 'site-packages' in raw or '/lib/python' in raw or raw.startswith('<'):
            continue
        parts = [p for p in raw.split('/') if p]
        for k in range(len(parts)):
            cand = '/'.join(parts[k:])
            if cand in pset:
                out.append((cand, int(m.group(2)), m.group(3)))
                break
    return out


# ============================================================
# CONSEILS POUR LES ERREURS CLASSIQUES DES CODES GÉNÉRÉS PAR IA
# ============================================================
_HINTS = [
    (r"AmbiguousForeignKeysError|multiple foreign key paths linking the tables",
     "SQLAlchemy : DEUX clés étrangères (ou plus) relient les mêmes tables, donc chaque `db.relationship(...)` concernée DOIT préciser laquelle : "
     "`db.relationship('Choice', foreign_keys='Choice.question_id', back_populates='question')` (et côté enfant "
     "`question = db.relationship('Question', foreign_keys=[question_id], back_populates='choices')`). Corrige TOUTES les relations entre ces deux modèles, "
     "des deux côtés, et n'utilise pas `backref` quand il y a plusieurs clés étrangères."),
    (r"NoForeignKeysError|Could not determine join condition between parent/child tables .* there are no foreign keys",
     "SQLAlchemy : il manque une clé étrangère entre les deux tables : ajoute `db.Column(db.Integer, db.ForeignKey('table.id'))` sur le modèle enfant "
     "(le nom de table est en snake_case, ex. `question.id`), ou précise `primaryjoin=`."),
    (r"Multiple classes found for path|When initializing mapper .* expression .* failed to locate a name",
     "SQLAlchemy : un nom de modèle utilisé dans `relationship('Nom')` n'existe pas (ou existe deux fois) : le nom doit correspondre EXACTEMENT à une seule classe "
     "et tous les modèles doivent être importés avant le premier accès à la base."),
    (r"Table '.*' is already defined for this MetaData instance",
     "SQLAlchemy : une même table est définie deux fois (modèle dupliqué ou `db = SQLAlchemy()` créé en double) : garde un seul `db` partagé et une seule classe par table."),
    (r"Attribute name 'metadata' is reserved|Attribute name 'query' is reserved",
     "SQLAlchemy : `metadata` (ou `query`) est un nom réservé pour une colonne : renomme l'attribut (ex. `meta_data`)."),
    (r"CircularDependencyError",
     "SQLAlchemy : dépendance circulaire entre tables : ajoute `use_alter=True` sur une des ForeignKey, ou retire une des deux clés étrangères croisées."),
    (r"has no attribute 'before_first_request'|before_first_request",
     "Flask 2.3+ a SUPPRIMÉ `@app.before_first_request`. Supprime ce décorateur : exécute le code d'initialisation une seule fois, "
     "directement dans create_app() (ou au niveau du module) à l'intérieur de `with app.app_context():`, juste après avoir créé l'application."),
    (r"cannot import name '(?:escape|Markup)' from 'flask'",
     "`escape` et `Markup` ne sont plus dans flask : utilise `from markupsafe import escape, Markup`."),
    (r"cannot import name 'url_quote' from 'werkzeug\.urls'",
     "Werkzeug 3 a supprimé url_quote : utilise `from urllib.parse import quote`, ou fige des versions compatibles (Flask et Werkzeug 2.3.x)."),
    (r"has no attribute 'JSONEncoder'|flask\.json\.JSONEncoder",
     "`flask.json.JSONEncoder` n'existe plus : utilise `app.json.provider` / un `default=` personnalisé, ou le module json standard."),
    (r"'Engine' object has no attribute 'execute'|Engine.*has no attribute 'execute'",
     "SQLAlchemy 2.x a supprimé `engine.execute` : utilise `with engine.connect() as conn: conn.execute(text('...'))` (importer `text` de sqlalchemy)."),
    (r"Textual SQL expression .* should be explicitly declared as text",
     "SQLAlchemy 2.x : enveloppe le SQL brut avec `from sqlalchemy import text` puis `text('...')`."),
    (r"Can't load plugin: sqlalchemy\.dialects:postgres\b|dialect.*postgres\b",
     "L'URL de base de données commence par `postgres://` : remplace par `postgresql://` (`url = url.replace('postgres://', 'postgresql://', 1)`)."),
    (r"No module named 'psycopg2'|pg_config executable not found|Failed building wheel for psycopg2",
     "Utilise `psycopg2-binary` (pas `psycopg2`) dans requirements.txt : il n'a pas besoin de compilation."),
    (r"no such table|OperationalError.*no such table|relation \".*\" does not exist|UndefinedTable",
     "Les tables n'existent pas au démarrage : appelle `db.create_all()` dans `with app.app_context():` au démarrage de l'application, avant toute requête."),
    (r"unable to open database file",
     "Le fichier SQLite n'est pas dans un dossier accessible en écriture : utilise un chemin relatif simple (`sqlite:///app.db`) ou `/tmp/app.db`, "
     "et crée le dossier si besoin."),
    (r"Working outside of application context|RuntimeError: Working outside",
     "Du code qui utilise `db`, `current_app` ou `url_for` s'exécute hors contexte : enveloppe-le dans `with app.app_context():`."),
    (r"TemplateNotFound",
     "Un template Jinja est introuvable : les fichiers .html doivent être dans le dossier `templates/` à côté de l'application, avec exactement le nom utilisé."),
    (r"BuildError: Could not build url for endpoint",
     "Un `url_for('...')` pointe vers une fonction de vue qui n'existe pas (nom d'endpoint ou blueprint incorrect) : aligne les noms."),
    (r"Worker failed to boot|Application startup failed|Failed to find attribute '.*' in '.*'|Failed to parse '.*' as an attribute name",
     "Gunicorn n'arrive pas à charger l'application : vérifie que la commande de démarrage (module:variable) correspond au code, que l'import ne plante pas "
     "et que l'objet application est bien créé au niveau du module (ex. `app = create_app()`)."),
    (r"No module named '([\w\.]+)'",
     "Un module est importé mais absent : s'il est externe, ajoute-le dans requirements.txt (avec le NOM PyPI exact) ; s'il est local, crée le fichier ou corrige l'import."),
    (r"Could not find a version that satisfies the requirement|No matching distribution found",
     "Une dépendance de requirements.txt n'existe pas à cette version : corrige le nom ou la version (utilise des versions qui existent réellement, ou retire la contrainte)."),
    (r"ResolutionImpossible|conflicting dependencies|Cannot install .* because these package versions have conflicting",
     "Versions incompatibles entre dépendances : fige un jeu COHÉRENT (par ex. Flask 3.0.x + Werkzeug 3.0.x + Flask-SQLAlchemy 3.1.x + SQLAlchemy 2.0.x) ou retire les contraintes."),
    (r"Failed building wheel|error: subprocess-exited-with-error|Microsoft Visual C\+\+|gcc.*failed",
     "Un paquet doit être compilé et échoue : remplace-le par une alternative pure Python ou une version avec roue précompilée (ex. `-binary`)."),
    (r"Killed|Out of memory|MemoryError|out of memory",
     "Mémoire insuffisante (plan gratuit : 512 Mo) : utilise 1 worker gunicorn, retire les bibliothèques lourdes (pandas, numpy, torch...) si elles ne sont pas indispensables."),
    (r"Address already in use|No open ports detected|Port scan timeout",
     "Le serveur doit écouter sur `0.0.0.0:$PORT` (variable d'environnement PORT). Avec gunicorn c'est automatique via la commande de démarrage ; "
     "n'ouvre pas un second serveur et ne fixe pas un port en dur."),
    (r"IndentationError|SyntaxError|TabError",
     "Erreur de syntaxe Python : corrige le fichier indiqué à la ligne indiquée (indentation, parenthèse, guillemet)."),
    (r"Error: Cannot find module '([^']+)'",
     "Module Node introuvable : ajoute-le dans package.json (dependencies) ou corrige le chemin du `require`/`import`."),
]

_TRANSIENT = re.compile(
    r"(?i)(internal error|we.ve encountered an issue|timed out waiting for the build|deploy canceled|"
    r"service unavailable|context deadline exceeded|failed to pull|toomanyrequests|connection reset by peer|"
    r"temporary failure in name resolution|read timed out|registry.*(?:unavailable|timeout))")

_CRASH = re.compile(
    r"(Worker failed to boot|Application startup failed|Booting worker with pid.*\n.*Traceback|"
    r"ModuleNotFoundError|ImportError|SyntaxError|IndentationError|AttributeError: .* has no attribute|"
    r"Error: Cannot find module|Exited with status [1-9]|Shutting down: Master|ERROR: Could not|"
    r"npm ERR!|Killed|Out of memory)")


def _hints_for(text: str) -> List[str]:
    out = []
    for rx, hint in _HINTS:
        if re.search(rx, text, re.I):
            if hint not in out:
                out.append(hint)
    return out[:4]


def crash_detected(text: str) -> bool:
    """Les logs montrent-ils que le serveur n'a pas démarré (trace d'erreur au démarrage, worker qui ne boote pas...) ?"""
    t = strip_ansi(text)
    return bool(_TRACE_START in t and _CRASH.search(t)) or bool(re.search(r'Worker failed to boot|Application startup failed|npm ERR!', t))


# ============================================================
# DIAGNOSTIC
# ============================================================
def _kind(text: str, exc: str) -> str:
    t = text
    if re.search(r'Could not find a version|No matching distribution|ResolutionImpossible|conflicting dependencies', t):
        return 'pip'
    if re.search(r'Failed building wheel|subprocess-exited-with-error|npm ERR!', t) and not exc:
        return 'build'
    if re.search(r'Worker failed to boot|Application startup failed', t) and not exc:
        return 'boot'
    if re.search(r'(?i)out of memory|MemoryError|\bKilled\b', t):
        return 'memory'
    if re.search(r'No open ports detected|Port scan timeout', t):
        return 'port'
    if exc.startswith(('ModuleNotFoundError', 'ImportError')):
        return 'import'
    if exc.startswith(('SyntaxError', 'IndentationError', 'TabError')):
        return 'syntax'
    if exc:
        return 'runtime'
    if _TRANSIENT.search(t):
        return 'platform'
    return 'unknown'


def _normalize(s: str) -> str:
    s = re.sub(r'0x[0-9a-fA-F]+', '0x', s)
    s = re.sub(r'\d+', 'N', s)
    s = re.sub(r"/[\w\-./]*?/(site-packages|project)/", '/', s)
    return s


def analyze(text: str, paths: Optional[List[str]] = None) -> Dict:
    """
    Diagnostic d'un extrait de logs :
      kind       pip | build | boot | memory | port | import | syntax | runtime | platform | unknown
      summary    une phrase courte (anglais clair, affichable à l'utilisateur)
      exception  la ligne d'exception (ex. « AttributeError: 'Flask' object has no attribute ... »)
      trace      la trace complète (ou '')
      files      [(fichier, ligne, fonction)] dans le code du projet
      hints      conseils pour l'IA de correction
      signature  empreinte stable : la même erreur qui revient donne la même signature
      transient  True si c'est probablement un incident passager de la plateforme (on relance sans modifier le code)
    """
    clean = strip_ansi(text or '')
    trace = last_traceback(clean)
    exc = exception_line(trace)
    kind = _kind(clean, exc)
    frames = project_frames(trace, paths or [])
    if not exc:
        # pip / npm / gunicorn : première ligne d'erreur parlante
        for ln in clean.splitlines():
            if re.search(r'(?i)^\s*(ERROR|npm ERR!|\[ERROR\]|Error:)', ln) and len(ln.strip()) > 12:
                exc = ln.strip()
        if not exc:
            tail = [ln.strip() for ln in clean.splitlines() if ln.strip()]
            exc = tail[-1] if tail else ''
    where = f" in {frames[-1][0]} line {frames[-1][1]}" if frames else ''
    summary = _short(f'{exc}{where}', 220) or 'unknown error'
    sig_src = f"{kind}|{_normalize(exc)}|{frames[-1][0] if frames else ''}"
    return {
        'kind': kind,
        'summary': summary,
        'exception': exc,
        'trace': trace or '',
        'files': frames,
        'hints': _hints_for(clean),
        'signature': hashlib.sha1(sig_src.encode('utf-8', 'ignore')).hexdigest()[:12],
        'transient': kind == 'platform' and not trace,
    }


def tail_lines(text: str, n: int = 80, max_chars: int = 9000) -> str:
    lines = [ln for ln in strip_ansi(text).splitlines() if ln.strip()]
    out = '\n'.join(lines[-n:])
    return out[-max_chars:]


def format_for_ai(analysis: Dict, log_text: str, source: str = 'Render') -> str:
    """Bloc de texte donné à l'IA de correction : diagnostic + conseils + fin des logs."""
    parts = [f"## ERREUR TROUVÉE DANS LES LOGS ({source})", f"Type : {analysis.get('kind')}", f"Résumé : {analysis.get('summary')}"]
    if analysis.get('files'):
        parts.append('Endroits du projet concernés : ' + ', '.join(f"{p}:{ln} ({fn})" for p, ln, fn in analysis['files'][-4:]))
    if analysis.get('trace'):
        parts.append('Trace complète :\n' + analysis['trace'][-4000:])
    if analysis.get('hints'):
        parts.append('## CONSEILS POUR CETTE ERREUR\n' + '\n'.join('- ' + h for h in analysis['hints']))
    parts.append(f'## FIN DES LOGS ({source})\n' + tail_lines(log_text, 60, 6000))
    return '\n\n'.join(parts)
