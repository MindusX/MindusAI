"""
project_inspector.py
====================
Analyse un projet avec backend (Flask, FastAPI, Django, Node/Express) et prépare son hébergement dynamique :

  inspect_project(files)  -> plan : pile détectée, commande de build, commande de démarrage, variables d'environnement
                             (générées par le système / à fournir par l'utilisateur / facultatives)
  deploy_files(files, plan) -> fichiers à ajouter ou corriger pour que Render puisse démarrer le projet
                             (requirements.txt avec gunicorn, Procfile, .env.example)
  is_dynamic(files)       -> True si le projet n'est pas un site statique (pas de index.html racine, mais un backend)

Aucune clé n'est jamais inventée : seuls les secrets purement techniques (SECRET_KEY...) sont générés au hasard ;
les clés de services (base de données, paiement, e-mail...) sont listées pour que l'utilisateur les renseigne lui-même.
"""

import json
import re
import secrets
from typing import Any, Dict, List, Optional

# Variables fournies par la plateforme ou sans intérêt pour l'utilisateur
_PLATFORM_VARS = {'PORT', 'PYTHON_VERSION', 'NODE_VERSION', 'RENDER', 'RENDER_EXTERNAL_URL', 'RENDER_EXTERNAL_HOSTNAME',
                  'RENDER_SERVICE_ID', 'RENDER_GIT_COMMIT', 'PATH', 'HOME', 'PWD', 'USER', 'LANG', 'PYTHONPATH', 'PYTHONUNBUFFERED',
                  'FLASK_APP', 'FLASK_ENV', 'FLASK_DEBUG', 'NODE_ENV', 'DEBUG', 'WEB_CONCURRENCY', 'TZ'}
# Secrets purement techniques : le système les génère au hasard (jamais une clé de service)
_AUTO_SECRET = re.compile(r"(?i)^(?:flask_|django_|app_|session_|jwt_|cookie_|csrf_|auth_)?(?:secret(?:_key)?|jwt_secret|session_secret|"
                          r"signing_key|encryption_key)$")

_ENV_PY = [
    re.compile(r"""os\.environ\[\s*['"]([A-Za-z_][A-Za-z0-9_]*)['"]\s*\]"""),                       # obligatoire
    re.compile(r"""os\.(?:environ\.get|getenv)\(\s*['"]([A-Za-z_][A-Za-z0-9_]*)['"]\s*(\))"""),      # sans valeur par défaut
    re.compile(r"""os\.(?:environ\.get|getenv)\(\s*['"]([A-Za-z_][A-Za-z0-9_]*)['"]\s*,"""),         # avec valeur par défaut (facultative)
]
_ENV_JS = [re.compile(r"process\.env\.([A-Za-z_][A-Za-z0-9_]*)"), re.compile(r"""process\.env\[\s*['"]([A-Za-z_][A-Za-z0-9_]*)['"]\s*\]""")]
_ENV_EXAMPLE = re.compile(r"(?m)^\s*(?:export\s+)?([A-Za-z_][A-Za-z0-9_]*)\s*=")


def _text(files: List[dict], path: str) -> Optional[str]:
    for f in files:
        if f.get('path') == path and f.get('encoding') != 'base64':
            return f.get('content') or ''
    return None


def _paths(files: List[dict]) -> List[str]:
    return [f.get('path', '') for f in files]


def has_index(files: List[dict]) -> bool:
    return 'index.html' in _paths(files)


def is_dynamic(files: List[dict]) -> bool:
    """Backend reconnu et pas de site statique à la racine."""
    if has_index(files):
        return False
    plan = inspect_project(files)
    return bool(plan.get('ok'))


def _requirements(files: List[dict]) -> List[str]:
    raw = _text(files, 'requirements.txt') or ''
    return [ln.strip() for ln in raw.splitlines() if ln.strip() and not ln.strip().startswith('#')]


def _has_req(reqs: List[str], name: str) -> bool:
    return any(re.split(r"[<>=!~\[;\s]", r.lower(), maxsplit=1)[0] == name for r in reqs)


_APP_RX = re.compile(r"(?m)^(\w+)\s*(?::\s*[\w\.\[\]]+\s*)?=\s*(?:\w+\.)?(Flask|FastAPI|Quart|Sanic)\s*\(")
_FACTORY_RX = re.compile(r"(?m)^(?:async\s+)?def\s+(create_app|make_app|build_app|get_app)\s*\(")
_FACTORY_CALL_RX = re.compile(r"(?m)^(\w+)\s*=\s*(create_app|make_app|build_app|get_app)\s*\(")
_FRAMEWORK = {'Flask': 'flask', 'FastAPI': 'fastapi', 'Quart': 'flask', 'Sanic': 'flask'}
_ENTRY_ORDER = ['app.py', 'main.py', 'wsgi.py', 'asgi.py', 'run.py', 'application.py', 'server.py', 'index.py',
                'app/__init__.py', 'app/main.py', 'src/app.py', 'src/main.py', 'backend/app.py', 'backend/main.py',
                'api/index.py']


def _module_of(path: str) -> str:
    module = path[:-3].replace('/', '.')
    return module[:-9] if module.endswith('.__init__') else module


def _py_entry(files: List[dict]) -> Optional[Dict[str, str]]:
    """Trouve « module:variable » pour gunicorn, à N'IMPORTE QUEL niveau du projet (app.py, backend/main.py,
    app/__init__.py...). Reconnaît « app = Flask(...) », « app: FastAPI = FastAPI(...) », « app = create_app() »
    et la fabrique « def create_app() »."""
    all_py = [p for p in _paths(files) if p.endswith('.py') and '/tests/' not in '/' + p and not p.split('/')[-1].startswith('test_')
              and 'node_modules' not in p and '/migrations/' not in '/' + p and '/venv/' not in '/' + p and '/.venv/' not in '/' + p]
    ordered = [p for p in _ENTRY_ORDER if p in all_py] + sorted((p for p in all_py if p not in _ENTRY_ORDER),
                                                                key=lambda p: (p.count('/'), p))
    factory = None
    for path in ordered:
        code = _text(files, path)
        if not code:
            continue
        module = _module_of(path)
        m = _APP_RX.search(code)
        if m:
            return {'module': module, 'var': m.group(1), 'framework': _FRAMEWORK[m.group(2)], 'target': f"{module}:{m.group(1)}"}
        mc = _FACTORY_CALL_RX.search(code)
        if mc:                                              # app = create_app() : la variable existe au niveau du module
            fw = 'fastapi' if re.search(r'(?i)\bfastapi\b', code) else 'flask'
            return {'module': module, 'var': mc.group(1), 'framework': fw, 'target': f"{module}:{mc.group(1)}"}
        if factory is None:
            mf = _FACTORY_RX.search(code)
            if mf:
                fw = 'fastapi' if re.search(r'(?i)\bfastapi\b', code) else 'flask'
                factory = {'module': module, 'var': f'{mf.group(1)}()', 'framework': fw, 'target': f"{module}:{mf.group(1)}()"}
    return factory


def _django_wsgi(files: List[dict]) -> Optional[str]:
    if 'manage.py' not in _paths(files):
        return None
    for p in _paths(files):
        if p.endswith('/wsgi.py') and p.count('/') == 1:
            return p[:-3].replace('/', '.')
    return None


def _scan_env(files: List[dict]) -> Dict[str, bool]:
    """nom -> obligatoire ? (True = lu sans valeur par défaut)."""
    found: Dict[str, bool] = {}
    for f in files:
        path = f.get('path', '')
        if f.get('encoding') == 'base64':
            continue
        code = f.get('content') or ''
        if path.endswith('.py'):
            for i, rx in enumerate(_ENV_PY):
                for m in rx.finditer(code):
                    name = m.group(1)
                    required = i < 2
                    found[name] = found.get(name, False) or required
        elif path.endswith(('.js', '.mjs', '.cjs')) and 'node_modules' not in path:
            for rx in _ENV_JS:
                for m in rx.finditer(code):
                    found.setdefault(m.group(1), True)
        elif path in ('.env.example', '.env.sample', 'example.env'):
            for m in _ENV_EXAMPLE.finditer(code):
                found.setdefault(m.group(1), True)
    return found


def inspect_project(files: List[dict]) -> Dict[str, Any]:
    """
    Retourne un plan d'hébergement :
      {'ok': bool, 'reason': str (si pas ok), 'stack': 'flask'|'fastapi'|'django'|'node', 'runtime': 'python'|'node',
       'build_cmd', 'start_cmd', 'env_auto': {nom: valeur générée}, 'env_fixed': {nom: valeur}, 'env_required': [noms],
       'env_optional': [noms], 'needs_gunicorn': bool}
    """
    files = files or []
    names = _paths(files)
    plan: Dict[str, Any] = {'ok': False, 'reason': '', 'env_auto': {}, 'env_fixed': {}, 'env_required': [], 'env_optional': []}

    pkg = _text(files, 'package.json')
    is_py = 'requirements.txt' in names or any(p.endswith('.py') for p in names)

    if is_py:
        reqs = _requirements(files)
        entry = _py_entry(files)
        wsgi = _django_wsgi(files)
        if wsgi or _has_req(reqs, 'django') and wsgi:
            plan.update(stack='django', target=f'{wsgi}:application')
            start = f"gunicorn {wsgi}:application --bind 0.0.0.0:$PORT --workers 2 --timeout 120"
        elif entry:
            plan.update(stack=entry['framework'], target=entry['target'])
            if entry['framework'] == 'fastapi':
                start = f"gunicorn {entry['target']} -k uvicorn.workers.UvicornWorker --bind 0.0.0.0:$PORT --workers 2 --timeout 120"
            else:
                start = f"gunicorn \"{entry['target']}\" --bind 0.0.0.0:$PORT --workers 2 --timeout 120" if '(' in entry['target'] \
                    else f"gunicorn {entry['target']} --bind 0.0.0.0:$PORT --workers 2 --timeout 120"
        else:
            plan['reason'] = ("Je n'ai pas trouvé le point d'entrée Python (un fichier app.py ou main.py contenant "
                              "app = Flask(...) ou app = FastAPI(...)).")
            return plan
        plan.update(runtime='python', build_cmd='pip install -r requirements.txt', start_cmd=start,
                    needs_gunicorn=not _has_req(reqs, 'gunicorn'),
                    needs_uvicorn=(plan['stack'] == 'fastapi' and not _has_req(reqs, 'uvicorn')),
                    needs_requirements=('requirements.txt' not in names))
        plan['env_fixed']['PYTHON_VERSION'] = '3.11.9'
    elif pkg is not None:
        try:
            data = json.loads(pkg)
        except Exception:
            plan['reason'] = "Le fichier package.json est illisible."
            return plan
        scripts = data.get('scripts') or {}
        deps = {**(data.get('dependencies') or {})}
        if 'start' not in scripts and not data.get('main'):
            plan['reason'] = "Le package.json n'a ni script « start » ni fichier principal."
            return plan
        start = 'npm start' if 'start' in scripts else f"node {data['main']}"
        plan.update(stack='node', runtime='node', build_cmd='npm install' + (' && npm run build' if 'build' in scripts else ''),
                    start_cmd=start, needs_gunicorn=False, needs_uvicorn=False, needs_requirements=False)
        if 'express' not in deps and 'fastify' not in deps and 'koa' not in deps and 'next' not in deps and 'start' not in scripts:
            plan['reason'] = "Aucun serveur Node reconnu (express, fastify, koa, next)."
            return plan
        plan['env_fixed']['NODE_VERSION'] = '20'
    else:
        plan['reason'] = "Je n'ai reconnu ni un projet Python (requirements.txt, app.py) ni un projet Node (package.json)."
        return plan

    # --- variables d'environnement ---
    scanned = _scan_env(files)
    for name, required in sorted(scanned.items()):
        if name in _PLATFORM_VARS or name in plan['env_fixed']:
            continue
        if _AUTO_SECRET.match(name):
            plan['env_auto'][name] = secrets.token_urlsafe(48)       # secret technique : généré au hasard
        elif required:
            plan['env_required'].append(name)
        else:
            plan['env_optional'].append(name)
    plan['ok'] = True
    return plan


_WSGI_SHIM = '''"""Point d'entrée généré automatiquement : l'hébergeur démarre « wsgi:app »."""
from {module} import {var} as app  # noqa: F401
'''
_WSGI_SHIM_FACTORY = '''"""Point d'entrée généré automatiquement : l'hébergeur démarre « wsgi:app »."""
from {module} import {factory}

app = {factory}()
'''
_MIN_FLASK_APP = '''"""Point d'entrée généré automatiquement (le projet n'en avait pas)."""
import os

from flask import Flask, abort, render_template, send_from_directory

BASE_DIR = os.path.dirname(os.path.abspath(__file__))
app = Flask(__name__, static_folder=os.path.join(BASE_DIR, "static"), template_folder=os.path.join(BASE_DIR, "templates"))
app.config["SECRET_KEY"] = os.environ.get("SECRET_KEY", "change-me")


@app.route("/")
def home():
    for candidate in ("index.html", "home.html"):
        if os.path.exists(os.path.join(app.template_folder, candidate)):
            return render_template(candidate)
    return send_from_directory(BASE_DIR, "index.html") if os.path.exists(os.path.join(BASE_DIR, "index.html")) else abort(404)


@app.route("/health")
def health():
    return {"status": "ok"}


@app.route("/<path:page>")
def page(page):
    name = page if page.endswith(".html") else page + ".html"
    if os.path.exists(os.path.join(app.template_folder, name)):
        return render_template(name)
    abort(404)
'''


def looks_like_backend(files: List[dict]) -> bool:
    """Projet sans index.html à la racine qui contient du code serveur (Python ou Node) : il DOIT être démarrable."""
    if has_index(files):
        return False
    names = _paths(files)
    return any(p.endswith('.py') for p in names) or 'requirements.txt' in names or 'package.json' in names


def ensure_entrypoint(files: List[dict]):
    """
    Répare, SANS IA, un projet avec backend auquel il manque un point d'entrée démarrable.
    Retourne (fichiers, note) :
      - note == ''  : rien à réparer (déjà démarrable, ou pas un projet avec backend) ;
      - note != ''  : phrase décrivant ce qui a été ajouté (wsgi.py, requirements.txt, app.py minimal...) ;
      - le plan n'est toujours pas « ok » -> l'appelant peut demander une réparation à l'IA.
    Ne modifie jamais le code existant : il AJOUTE seulement des fichiers manquants.
    """
    files = [dict(f) for f in (files or [])]
    if not looks_like_backend(files):
        return files, ''
    if inspect_project(files).get('ok'):
        return files, ''
    names = set(_paths(files))
    py_files = [p for p in names if p.endswith('.py')]
    notes: List[str] = []

    def add(path: str, content: str):
        files.append({'path': path, 'content': content})
        names.add(path)

    # Node : package.json sans « start » -> on le complète avec « main » ou server.js / index.js / app.js
    pkg = _text(files, 'package.json')
    if pkg is not None and not py_files:
        try:
            data = json.loads(pkg)
        except Exception:
            return files, ''
        main = next((c for c in (data.get('main'), 'server.js', 'index.js', 'app.js', 'src/server.js', 'src/index.js') if c and c in names), None)
        if main and 'start' not in (data.get('scripts') or {}):
            data.setdefault('scripts', {})['start'] = f'node {main}'
            for f in files:
                if f['path'] == 'package.json':
                    f['content'] = json.dumps(data, indent=2, ensure_ascii=False) + '\n'
            notes.append(f'script « start » ajouté dans package.json ({main})')
        return files, ('; '.join(notes) if notes else '')

    # Python : une application Flask / FastAPI existe quelque part (dossier imbriqué, fabrique, nom inhabituel)
    entry = _py_entry(files)
    if entry is None:
        # Du code Flask/FastAPI existe-t-il quand même (ex. « application = Flask(...) » écrit autrement) ?
        for p in sorted(py_files, key=lambda x: (x.count('/'), x)):
            code = _text(files, p) or ''
            if re.search(r'(?m)^\s*(?:from\s+flask\s+import|import\s+flask)\b', code) and re.search(r'\bFlask\s*\(', code):
                mm = re.search(r'(?m)^\s*(\w+)\s*=\s*(?:\w+\.)?Flask\s*\(', code)
                if mm:
                    module = _module_of(p)
                    add('wsgi.py', _WSGI_SHIM.format(module=module, var=mm.group(1)))
                    notes.append(f'wsgi.py ajouté (application « {mm.group(1)} » trouvée dans {p})')
                    break
        if not notes:
            # Aucun serveur : si le projet a des gabarits / pages HTML, on ajoute un serveur Flask minimal qui les sert.
            has_pages = any(p.endswith('.html') for p in names)
            if has_pages or py_files or 'requirements.txt' in names:
                add('app.py', _MIN_FLASK_APP)
                notes.append('app.py minimal ajouté (le projet n\'avait aucun point d\'entrée)')
    else:
        # Application trouvée, mais hors des noms usuels : un wsgi.py à la racine donne un point d'entrée stable.
        if entry['module'] not in ('app', 'main', 'wsgi', 'application', 'server') and 'wsgi.py' not in names:
            if entry['var'].endswith('()'):
                add('wsgi.py', _WSGI_SHIM_FACTORY.format(module=entry['module'], factory=entry['var'][:-2]))
            else:
                add('wsgi.py', _WSGI_SHIM.format(module=entry['module'], var=entry['var']))
            notes.append('wsgi.py ajouté comme point d\'entrée')

    # requirements.txt manquant ou sans le framework utilisé
    reqs = _requirements(files)
    code_all = '\n'.join((_text(files, p) or '') for p in py_files)
    needed = []
    if re.search(r'(?m)^\s*(?:from|import)\s+flask\b', code_all) or 'Flask(' in code_all:
        needed.append('flask')
    if re.search(r'(?m)^\s*(?:from|import)\s+fastapi\b', code_all):
        needed.append('fastapi')
    if notes and 'app.py minimal' in ' '.join(notes) and 'flask' not in needed:
        needed.append('flask')
    missing = [n for n in needed if not _has_req(reqs, n)]
    if missing and notes:
        content = (_text(files, 'requirements.txt') or '').rstrip('\n')
        new = (content + '\n' if content else '') + '\n'.join(missing) + '\n'
        if 'requirements.txt' in names:
            for f in files:
                if f['path'] == 'requirements.txt':
                    f['content'] = new
        else:
            add('requirements.txt', new)
        notes.append('requirements.txt complété (' + ', '.join(missing) + ')')

    if notes and inspect_project(files).get('ok'):
        return files, '; '.join(notes)
    return files, ''


def deploy_files(files: List[dict], plan: Dict[str, Any]) -> List[dict]:
    """Copie des fichiers + ajouts nécessaires au démarrage chez Render. N'écrase jamais le code de l'utilisateur."""
    out = [dict(f) for f in files]
    by_path = {f['path']: f for f in out}

    def put(path: str, content: str):
        if path in by_path:
            by_path[path]['content'] = content
        else:
            f = {'path': path, 'content': content}
            out.append(f)
            by_path[path] = f

    if plan.get('runtime') == 'python':
        reqs = (by_path.get('requirements.txt') or {}).get('content', '')
        lines = reqs.rstrip('\n')
        add = []
        if plan.get('needs_gunicorn'):
            add.append('gunicorn')
        if plan.get('needs_uvicorn'):
            add.append('uvicorn[standard]')
        if add or 'requirements.txt' not in by_path:
            put('requirements.txt', (lines + '\n' if lines else '') + '\n'.join(add) + ('\n' if add else ''))
        if 'Procfile' not in by_path:
            put('Procfile', f"web: {plan['start_cmd']}\n")
    if '.env.example' not in by_path:
        names = list(plan.get('env_auto', {})) + list(plan.get('env_required', [])) + list(plan.get('env_optional', []))
        if names:
            put('.env.example', '# Variables d\'environnement à renseigner chez l\'hébergeur (jamais dans le dépôt)\n' +
                '\n'.join(f"{n}=" for n in names) + '\n')
    return out


def env_summary(plan: Dict[str, Any]) -> Dict[str, Any]:
    """Partie du plan sans aucun secret : sûre à enregistrer et à afficher."""
    return {'stack': plan.get('stack'), 'env_required': list(plan.get('env_required', [])),
            'env_generated': list(plan.get('env_auto', {})), 'env_optional': list(plan.get('env_optional', []))}
