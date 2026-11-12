# -*- coding: utf-8 -*-
"""Carte locale d'un dépôt : AUCUN appel à une IA, AUCUN jeton consommé.

Principe : on télécharge les fichiers texte du dépôt (en parallèle, avec un délai maximum), on en extrait
pour chacun les symboles (fonctions, classes, routes, titres), les imports et le début du contenu, puis on
garde le tout en mémoire, indexé par (dépôt, commit). Ensuite :

  * search()            -> retrouve les fichiers pertinents pour une demande (BM25 + chemins + symboles + graphe d'imports)
  * select_for_edit()   -> choisit les fichiers à donner à l'IA pour une modification, dans un budget de caractères
  * overview()          -> résumé du dépôt (langages, dossiers, points d'entrée, routes) pour le décrire

Ainsi une IA gratuite à petite fenêtre peut travailler sur un dépôt de 100+ fichiers : elle ne reçoit que
les quelques fichiers utiles, choisis localement.
"""
import ast
import logging
import math
import os
import posixpath
import re
import threading
import time
import unicodedata
from collections import OrderedDict, defaultdict
from concurrent.futures import ThreadPoolExecutor

logger = logging.getLogger(__name__)

MAX_FILES = 450                       # fichiers texte lus au maximum
MAX_FILE_BYTES = 200_000              # au-delà un fichier n'est indexé que par son chemin
KEEP_CONTENT_BYTES = 80_000           # contenu gardé en mémoire (réutilisé pour l'édition) sous cette taille
MAX_TOTAL_KEPT = 8_000_000               # mémoire totale gardée par dépôt
FETCH_DEADLINE_S = float(os.environ.get('REPO_MAP_DEADLINE_S', '75'))
CACHE_SIZE = 6

BINARY_EXT = {'.png', '.jpg', '.jpeg', '.gif', '.webp', '.avif', '.ico', '.bmp', '.woff', '.woff2', '.ttf', '.otf',
              '.eot', '.pdf', '.zip', '.gz', '.mp4', '.webm', '.mp3', '.wav', '.ogg', '.mov', '.psd', '.sketch',
              '.exe', '.dll', '.so', '.bin', '.jar', '.pyc', '.class', '.wasm', '.db', '.sqlite', '.svgz'}
SKIP_DIRS = ('.git/', 'node_modules/', 'dist/', 'build/', '.next/', '.nuxt/', 'vendor/', '__pycache__/', 'venv/',
             '.venv/', 'coverage/', '.idea/', '.vscode/', 'target/')
SKIP_FILES = {'package-lock.json', 'yarn.lock', 'pnpm-lock.yaml', 'poetry.lock', 'composer.lock', 'Cargo.lock',
              'Gemfile.lock', '.DS_Store'}
KEY_FILES = ('readme.md', 'package.json', 'requirements.txt', 'pyproject.toml', 'index.html', 'app.py', 'main.py',
             'server.js', 'index.js', 'manage.py', 'wsgi.py', 'dockerfile', 'render.yaml', 'vercel.json', 'netlify.toml')
SOURCE_EXT = {'.py', '.js', '.jsx', '.ts', '.tsx', '.mjs', '.cjs', '.html', '.htm', '.css', '.scss', '.vue',
              '.svelte', '.php', '.rb', '.go', '.java', '.kt', '.cs', '.rs', '.c', '.cpp', '.h', '.sql', '.md',
              '.json', '.yml', '.yaml', '.toml', '.sh', '.jinja', '.j2'}
LANG_BY_EXT = {'.py': 'Python', '.js': 'JavaScript', '.jsx': 'JavaScript', '.mjs': 'JavaScript', '.cjs': 'JavaScript',
               '.ts': 'TypeScript', '.tsx': 'TypeScript', '.html': 'HTML', '.htm': 'HTML', '.css': 'CSS',
               '.scss': 'CSS', '.vue': 'Vue', '.svelte': 'Svelte', '.php': 'PHP', '.rb': 'Ruby', '.go': 'Go',
               '.java': 'Java', '.kt': 'Kotlin', '.cs': 'C#', '.rs': 'Rust', '.c': 'C', '.cpp': 'C++', '.sql': 'SQL',
               '.md': 'Markdown', '.json': 'JSON', '.yml': 'YAML', '.yaml': 'YAML', '.sh': 'Shell'}

# Mots vides (français + anglais) et petit dictionnaire FR -> EN : le code est presque toujours en anglais
_STOP = set('''le la les un une des du de d l et ou en au aux dans sur sous pour par avec sans que qui quoi dont ce cet cette
ces mon ma mes ton ta tes son sa ses notre nos votre vos leur leurs je tu il elle on nous vous ils elles est sont etre
avoir fait faire peux peut veux veut doit dois ajoute ajouter ajoutez mets mettre met modifie modifier change changer
depot repo repository projet fichier fichiers page code nouvelle nouveau nouvelles nouveaux fonctionnalite
the a an of to in on for and or with without is are be do does this that these those my your our please add make
update change modify file files project new feature want need also can could should would from into it its'''.split())
_FR_EN = {
    'connexion': 'login signin auth', 'connecter': 'login auth', 'authentification': 'auth login', 'inscription': 'signup register',
    'utilisateur': 'user', 'utilisateurs': 'user', 'mot de passe': 'password', 'motdepasse': 'password',
    'paiement': 'payment stripe checkout billing', 'facture': 'invoice billing', 'abonnement': 'subscription plan',
    'panier': 'cart basket', 'commande': 'order', 'produit': 'product', 'boutique': 'shop store',
    'contact': 'contact', 'formulaire': 'form', 'courriel': 'email mail', 'message': 'message', 'messages': 'message',
    'recherche': 'search', 'rechercher': 'search', 'tableau': 'table dashboard', 'bord': 'dashboard',
    'accueil': 'home index', 'apropos': 'about', 'tarif': 'pricing price', 'tarifs': 'pricing price',
    'bouton': 'button', 'menu': 'menu nav navbar', 'navigation': 'nav navbar', 'pied': 'footer', 'entete': 'header',
    'couleur': 'color theme', 'theme': 'theme dark', 'sombre': 'dark', 'langue': 'language lang i18n', 'traduction': 'i18n translate',
    'telechargement': 'download', 'televersement': 'upload', 'image': 'image img', 'images': 'image img',
    'base': 'database db', 'donnees': 'data database', 'modele': 'model', 'modeles': 'model', 'envoi': 'send',
    'notification': 'notification notify', 'notifications': 'notification notify', 'parametre': 'settings config',
    'parametres': 'settings config', 'profil': 'profile', 'admin': 'admin', 'administrateur': 'admin',
    'securite': 'security csrf auth', 'erreur': 'error exception', 'erreurs': 'error exception', 'test': 'test',
    'tests': 'test', 'api': 'api route endpoint', 'route': 'route endpoint', 'serveur': 'server', 'style': 'style css',
    'animation': 'animation transition', 'galerie': 'gallery', 'blog': 'blog post article', 'article': 'article post',
    'commentaire': 'comment', 'commentaires': 'comment', 'favoris': 'favorite bookmark', 'avis': 'review rating',
    'reservation': 'booking reservation', 'calendrier': 'calendar', 'carte': 'map', 'chat': 'chat message',
    'discussion': 'chat conversation', 'fichier': 'file', 'export': 'export', 'exporter': 'export', 'importer': 'import',
    'cle': 'key token', 'jeton': 'token', 'deploiement': 'deploy', 'deployer': 'deploy', 'hebergement': 'hosting deploy',
}


# ------------------------------------------------------------------ tokenisation
def _strip_accents(s: str) -> str:
    return ''.join(c for c in unicodedata.normalize('NFD', s) if unicodedata.category(c) != 'Mn')


def _stem(w: str) -> str:
    if len(w) > 5 and w.endswith('ies'):
        return w[:-3] + 'y'
    if len(w) > 5 and w.endswith('ing'):
        return w[:-3]
    if len(w) > 4 and w.endswith('es'):
        return w[:-2]
    if len(w) > 3 and w.endswith(('s', 'x')):
        return w[:-1]
    return w


def tokens(text: str, drop_stop: bool = True) -> list:
    out = []
    for raw in re.findall(r'[A-Za-zÀ-ÿ0-9]+', text or ''):
        for part in re.sub(r'([a-z0-9])([A-Z])', r'\1 \2', raw).split():
            w = _stem(_strip_accents(part.lower()))
            if len(w) >= 2 and not (drop_stop and w in _STOP):
                out.append(w)
    return out


def expand_query(text: str) -> list:
    """Mots de la demande + équivalents anglais des termes français courants."""
    base = tokens(text)
    extra = []
    flat = _strip_accents((text or '').lower())
    for fr, en in _FR_EN.items():
        if (' ' in fr and fr in flat) or fr in base or _stem(fr) in base:
            extra.extend(tokens(en))
    return base + [w for w in extra if w not in base]


# ------------------------------------------------------------------ extraction par fichier
_JS_SYM = [
    re.compile(r'^\s*(?:export\s+)?(?:default\s+)?(?:async\s+)?function\s*\*?\s*([A-Za-z_$][\w$]*)', re.M),
    re.compile(r'^\s*(?:export\s+)?(?:default\s+)?class\s+([A-Za-z_$][\w$]*)', re.M),
    re.compile(r'^\s*(?:export\s+)?(?:const|let|var)\s+([A-Za-z_$][\w$]*)\s*=\s*(?:async\s*)?(?:\([^)]*\)|[A-Za-z_$][\w$]*)\s*=>', re.M),
    re.compile(r'^\s*(?:export\s+)?(?:interface|type|enum)\s+([A-Za-z_$][\w$]*)', re.M),
]
_JS_ROUTE = re.compile(r'\b(?:app|router|server)\.(get|post|put|patch|delete|use)\s*\(\s*[\'"`]([^\'"`]+)', re.I)
_JS_IMPORT = re.compile(r'(?:import\s+(?:[^\'"]*?\s+from\s+)?|require\s*\(\s*|import\s*\(\s*)[\'"]([^\'"]+)[\'"]')
_HTML_ATTR = re.compile(r'\b(?:id|name)\s*=\s*[\'"]([^\'"]{2,40})[\'"]', re.I)
_HTML_LOCAL = re.compile(r'\b(?:src|href|action)\s*=\s*[\'"]([^\'"#?:]+?)[\'"]', re.I)
_HTML_HEAD = re.compile(r'<(title|h1|h2|h3)[^>]*>(.*?)</\1>', re.I | re.S)
_MD_HEAD = re.compile(r'^#{1,3}\s+(.+)$', re.M)
_PHP_SYM = re.compile(r'^\s*(?:abstract\s+|final\s+)?(?:function|class|interface|trait)\s+([A-Za-z_]\w*)', re.M)
_GENERIC_SYM = re.compile(r'^\s*(?:pub\s+)?(?:fn|func|def|class|struct|interface|enum|impl)\s+([A-Za-z_]\w*)', re.M)
_CSS_CLASS = re.compile(r'^\s*\.([A-Za-z_][\w-]{2,})', re.M)


def _py_info(src: str):
    symbols, routes, imports = [], [], []
    try:
        tree = ast.parse(src)
    except (SyntaxError, ValueError):
        for m in re.finditer(r'^\s*(?:async\s+)?(?:def|class)\s+([A-Za-z_]\w*)', src, re.M):
            symbols.append(m.group(1))
        for m in re.finditer(r'^\s*(?:from\s+([\w.]+)\s+import|import\s+([\w.]+))', src, re.M):
            imports.append(m.group(1) or m.group(2))
        return symbols, routes, imports, ''
    doc = (ast.get_docstring(tree) or '').strip().split('\n')[0][:160]
    for node in ast.walk(tree):
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
            symbols.append(node.name)
            for dec in getattr(node, 'decorator_list', []):
                if isinstance(dec, ast.Call) and dec.args and isinstance(dec.args[0], ast.Constant) \
                        and isinstance(dec.args[0].value, str) and isinstance(dec.func, ast.Attribute) \
                        and dec.func.attr in ('route', 'get', 'post', 'put', 'delete', 'patch', 'websocket'):
                    routes.append(dec.args[0].value)
        elif isinstance(node, ast.Import):
            imports.extend(a.name for a in node.names)
        elif isinstance(node, ast.ImportFrom):
            mod = ('.' * (node.level or 0)) + (node.module or '')
            imports.append(mod)
            for a in node.names:                                  # from pkg import module
                imports.append(f"{mod}.{a.name}".lstrip('.') if node.module else a.name)
    return symbols, routes, imports, doc


def analyze(path: str, content: str) -> dict:
    """Symboles, routes, imports (bruts), description courte d'un fichier. Ne plante jamais."""
    ext = posixpath.splitext(path.lower())[1]
    symbols, routes, imports, doc = [], [], [], ''
    try:
        if ext == '.py':
            symbols, routes, imports, doc = _py_info(content)
        elif ext in ('.js', '.jsx', '.ts', '.tsx', '.mjs', '.cjs', '.vue', '.svelte'):
            for rx in _JS_SYM:
                symbols += rx.findall(content)
            routes = [f'{m.group(1).upper()} {m.group(2)}' for m in _JS_ROUTE.finditer(content)]
            imports = _JS_IMPORT.findall(content)
        elif ext in ('.html', '.htm', '.jinja', '.j2'):
            heads = [re.sub(r'<[^>]+>|\s+', ' ', h[1]).strip() for h in _HTML_HEAD.findall(content)]
            symbols = [h for h in heads if h][:12] + _HTML_ATTR.findall(content)[:25]
            imports = _HTML_LOCAL.findall(content)
            doc = heads[0][:160] if heads else ''
        elif ext == '.md':
            symbols = [h.strip() for h in _MD_HEAD.findall(content)][:20]
            doc = symbols[0][:160] if symbols else ''
        elif ext == '.php':
            symbols = _PHP_SYM.findall(content)
        elif ext == '.css' or ext == '.scss':
            symbols = list(dict.fromkeys(_CSS_CLASS.findall(content)))[:25]
        elif ext in ('.go', '.rs', '.java', '.kt', '.cs', '.rb', '.c', '.cpp', '.h'):
            symbols = _GENERIC_SYM.findall(content)
        elif posixpath.basename(path.lower()) == 'package.json':
            import json
            data = json.loads(content)
            symbols = [str(data.get('name') or '')] + list((data.get('dependencies') or {}))[:25] \
                + list((data.get('scripts') or {}))[:10]
            doc = str(data.get('description') or '')[:160]
        elif posixpath.basename(path.lower()) == 'requirements.txt':
            symbols = [re.split(r'[<>=!~\[; ]', ln.strip())[0] for ln in content.splitlines()
                       if ln.strip() and not ln.startswith('#')][:40]
    except Exception as e:                                         # un fichier bizarre ne doit jamais bloquer
        logger.debug(f'repo_map.analyze {path}: {e}')
    symbols = [s for s in dict.fromkeys(str(x) for x in symbols) if s][:60]
    return {'symbols': symbols, 'routes': list(dict.fromkeys(routes))[:30], 'imports': imports[:60], 'doc': doc}


# ------------------------------------------------------------------ construction
class RepoMap:
    def __init__(self, full: str, sha: str):
        self.full, self.sha = full, sha
        self.files = {}               # path -> dict(size, lang, symbols, routes, doc, content, imports(raw), deps(resolved))
        self.importers = defaultdict(set)
        self.complete = True          # False si le délai de lecture a été atteint
        self.skipped_big = 0
        self.not_read = 0
        self._idf = {}
        self._docs = {}
        self._avgdl = 1.0
        self.built_at = time.time()
        self.deadline_s = FETCH_DEADLINE_S

    # ---- résolution des imports vers des chemins du dépôt
    def _resolve_all(self):
        paths = set(self.files)
        by_mod = defaultdict(list)                                # 'pkg.mod' et 'mod' -> chemins .py
        by_base = defaultdict(list)
        for p in paths:
            by_base[posixpath.basename(p)].append(p)
            if p.endswith('.py'):
                dotted = p[:-3].replace('/', '.')
                if dotted.endswith('.__init__'):
                    dotted = dotted[:-9]
                parts = dotted.split('.')
                for i in range(len(parts)):
                    by_mod['.'.join(parts[i:])].append(p)
        for p, f in self.files.items():
            deps = set()
            here = posixpath.dirname(p)
            for imp in f.get('imports_raw', []):
                if p.endswith('.py'):
                    name = imp.lstrip('.')
                    if name in by_mod:
                        deps.update(by_mod[name][:2])
                elif imp.startswith('.') or imp.startswith('/') or p.endswith(('.html', '.htm', '.jinja', '.j2')):
                    if imp.startswith(('http', '//', 'data:', 'mailto:')):
                        continue
                    base = posixpath.normpath(posixpath.join(here, imp)) if not imp.startswith('/') else imp.lstrip('/')
                    for cand in (base, base + '.js', base + '.jsx', base + '.ts', base + '.tsx', base + '.mjs',
                                 base + '/index.js', base + '/index.ts', base + '/index.tsx'):
                        if cand in paths:
                            deps.add(cand)
                            break
                    else:
                        if p.endswith(('.html', '.htm', '.jinja', '.j2')):          # templates Flask : 'login.html'
                            tail = posixpath.basename(imp)
                            for cand in by_base.get(tail, [])[:1]:
                                deps.add(cand)
            deps.discard(p)
            f['deps'] = sorted(deps)
            for d in deps:
                self.importers[d].add(p)
            f.pop('imports_raw', None)
        # une route Flask rend un template : relie le .py aux .html cités
        for p, f in self.files.items():
            if p.endswith('.py') and f.get('content'):
                for tpl in re.findall(r'render_template\(\s*[\'"]([^\'"]+)', f['content']):
                    for cand in by_base.get(posixpath.basename(tpl), [])[:1]:
                        if cand != p and cand not in f['deps']:
                            f['deps'].append(cand)
                            self.importers[cand].add(p)

    # ---- index BM25
    def _index(self):
        df = defaultdict(int)
        docs, total = {}, 0
        for p, f in self.files.items():
            tf = defaultdict(float)
            for t in tokens(p.replace('/', ' ').replace('.', ' ').replace('_', ' ').replace('-', ' '), drop_stop=False):
                tf[t] += 4.0
            for s in f['symbols'][:60]:
                for t in tokens(s, drop_stop=False):
                    tf[t] += 3.0
            for r in f['routes']:
                for t in tokens(r, drop_stop=False):
                    tf[t] += 3.0
            for t in tokens(f['doc']):
                tf[t] += 2.0
            content = f.get('content') or f.get('head') or ''
            for t in tokens(content[:60_000]):
                tf[t] += 1.0
            docs[p] = tf
            total += sum(tf.values())
            for t in tf:
                df[t] += 1
        n = max(1, len(docs))
        self._docs = docs
        self._avgdl = (total / n) or 1.0
        self._idf = {t: math.log(1 + (n - d + 0.5) / (d + 0.5)) for t, d in df.items()}

    def finish(self):
        self._resolve_all()
        self._index()
        return self

    # ---- recherche
    def search(self, query: str, limit: int = 12, expand_graph: bool = True) -> list:
        q = expand_query(query)
        if not q and not re.search(r'\w\.\w', query or ''):
            return []
        k1, b = 1.4, 0.75
        scores = {}
        for p, tf in self._docs.items():
            dl = sum(tf.values()) or 1.0
            s = 0.0
            for t in set(q):
                f = tf.get(t)
                if f:
                    s += self._idf.get(t, 0.0) * (f * (k1 + 1)) / (f + k1 * (1 - b + b * dl / self._avgdl))
            if s > 0:
                scores[p] = s
        # chemins cités explicitement dans la demande (« app.py », « templates/login.html »)
        low = (query or '').lower()
        for m in re.findall(r'[\w./-]+\.[a-z0-9]{1,5}\b', low):
            m = m.strip('./')
            for p in self.files:
                pl = p.lower()
                if pl == m or pl.endswith('/' + m):
                    scores[p] = scores.get(p, 0.0) + 60.0
        # nom de fichier cité sans extension (« le fichier handlers »)
        stems = {posixpath.splitext(posixpath.basename(p).lower())[0]: p for p in self.files}
        for w in set(re.findall(r'[a-z_][a-z0-9_]{3,}', low)):
            if w in stems and stems[w] not in scores:
                scores[stems[w]] = 8.0
            elif w in stems:
                scores[stems[w]] += 8.0
        if not scores:
            return []
        ranked = sorted(scores.items(), key=lambda kv: -kv[1])
        if expand_graph:                                               # voisins directs des meilleurs résultats
            top = ranked[0][1]
            for p, s in ranked[:5]:
                f = self.files[p]
                for nb in list(f.get('deps', []))[:6] + sorted(self.importers.get(p, []))[:4]:
                    boost = s * 0.28
                    if boost >= top * 0.15:
                        scores[nb] = max(scores.get(nb, 0.0), boost)
            ranked = sorted(scores.items(), key=lambda kv: -kv[1])
        out = []
        for p, s in ranked[:limit]:
            f = self.files[p]
            out.append({'path': p, 'score': round(s, 2), 'lang': f['lang'], 'size': f['size'],
                        'symbols': f['symbols'][:10], 'routes': f['routes'][:5], 'doc': f['doc'],
                        'lines': self._best_lines(f, q)})
        return out

    @staticmethod
    def _best_lines(f: dict, q: list, n: int = 3) -> list:
        content = f.get('content')
        if not content or not q:
            return []
        want = set(q)
        found = []
        for i, line in enumerate(content.splitlines(), 1):
            if len(line) > 400:
                continue
            hit = len(want & set(tokens(line)))
            if hit:
                found.append((hit, i, line.strip()[:160]))
        found.sort(key=lambda x: (-x[0], x[1]))
        return [{'n': i, 'text': t} for _, i, t in sorted(found[:n], key=lambda x: x[1])]

    # ---- sélection pour une modification
    def select_for_edit(self, instructions: str, budget_chars: int, max_files: int = 16, min_hits: int = 1) -> list:
        res = self.search(instructions, limit=max_files * 2)
        chosen, used = [], 0
        for r in res:
            f = self.files[r['path']]
            if f.get('content') is None:
                continue
            size = len(f['content'])
            if chosen and used + size > budget_chars:
                continue
            chosen.append(r['path'])
            used += size
            if len(chosen) >= max_files:
                break
        if len(chosen) < min_hits:
            return []
        # fichiers clés (README, config) seulement s'il reste de la place : ils aident l'IA à comprendre le projet
        for p, f in self.files.items():
            if '/' not in p and posixpath.basename(p).lower() in ('readme.md', 'package.json', 'requirements.txt') \
                    and p not in chosen and f.get('content') is not None and used + len(f['content']) <= budget_chars * 1.1:
                chosen.append(p)
                used += len(f['content'])
        return chosen

    def shortlist_text(self, instructions: str, limit: int = 40) -> tuple:
        """Liste courte lisible pour une IA : chemin + résumé en une ligne. Retourne (texte, [chemins])."""
        res = self.search(instructions, limit=limit)
        lines = []
        for r in res:
            info = ', '.join((r['routes'][:2] + r['symbols'][:6])[:8])
            lines.append(f"- {r['path']} ({r['lang']})" + (f" : {info[:140]}" if info else ''))
        return '\n'.join(lines), [r['path'] for r in res]

    # ---- description
    def overview(self) -> dict:
        langs = defaultdict(int)
        folders = defaultdict(int)
        for p, f in self.files.items():
            if f['lang']:
                langs[f['lang']] += 1
            folders[p.split('/')[0] if '/' in p else '(racine)'] += 1
        entry = [p for p in self.files if '/' not in p and posixpath.basename(p).lower() in KEY_FILES]
        routes = []
        for p, f in self.files.items():
            for r in f['routes']:
                routes.append(f'{r} ({p})')
        big = sorted(((p, f['size'] or 0) for p, f in self.files.items() if f['lang'] not in (None, 'Markdown', 'JSON')),
                     key=lambda x: -x[1])[:6]
        readme = ''
        for p, f in self.files.items():
            if posixpath.basename(p).lower() == 'readme.md' and f.get('content'):
                readme = re.sub(r'\s+', ' ', f['content'])[:600]
                break
        hubs = sorted(self.importers.items(), key=lambda kv: -len(kv[1]))[:5]
        return {'files': len(self.files), 'languages': dict(sorted(langs.items(), key=lambda kv: -kv[1])[:8]),
                'folders': dict(sorted(folders.items(), key=lambda kv: -kv[1])[:12]), 'entry_points': entry[:8],
                'routes': routes[:30], 'largest': [f'{p} ({s} o)' for p, s in big],
                'central_files': [f'{p} (utilisé par {len(v)})' for p, v in hubs if len(v) > 1],
                'readme': readme, 'complete': self.complete, 'commit': (self.sha or '')[:8]}


def _is_candidate(e: dict) -> bool:
    path = e['path']
    low = path.lower()
    if any(low.startswith(d) or ('/' + d) in low for d in SKIP_DIRS) or posixpath.basename(path) in SKIP_FILES:
        return False
    if low.endswith(('.min.js', '.min.css', '.map')):
        return False
    return posixpath.splitext(low)[1] not in BINARY_EXT


def _decode(raw: bytes):
    if raw is None or b'\x00' in raw:
        return None
    try:
        return raw.decode('utf-8')
    except UnicodeDecodeError:
        return None


def _priority(e: dict) -> tuple:
    p = e['path']
    ext = posixpath.splitext(p.lower())[1]
    key = 0 if (posixpath.basename(p).lower() in KEY_FILES and '/' not in p) else 1
    src = 0 if ext in SOURCE_EXT else 1
    return (key, src, p.count('/'), e.get('size') or 0)


def build(gh, full: str, sha: str, entries: list, workers: int = 8, reuse: dict = None,
          deadline_s: float = None) -> RepoMap:
    """Construit la carte. `reuse` : {chemin: contenu} déjà téléchargés (évite de les relire)."""
    rm = RepoMap(full, sha)
    rm.deadline_s = deadline_s or FETCH_DEADLINE_S
    deadline = time.time() + rm.deadline_s
    cand = [e for e in entries if _is_candidate(e)]
    cand.sort(key=_priority)
    todo = cand[:MAX_FILES]
    rm.not_read = max(0, len(cand) - len(todo))
    kept = [0]
    lock = threading.Lock()
    reuse = reuse or {}

    def one(e):
        p = e['path']
        ext = posixpath.splitext(p.lower())[1]
        size = e.get('size')
        info = {'size': size, 'lang': LANG_BY_EXT.get(ext), 'symbols': [], 'routes': [], 'doc': '', 'imports_raw': [],
                'content': None, 'head': ''}
        if size is not None and size > MAX_FILE_BYTES:
            rm.skipped_big += 1
            return p, info
        txt = reuse.get(p)
        if txt is None:
            if time.time() > deadline:
                rm.complete = False
                return p, info
            try:
                txt = _decode(gh.blob(full, e, max_bytes=MAX_FILE_BYTES))
            except Exception as err:
                logger.debug(f'repo_map: lecture de {p} impossible: {err}')
                return p, info
        if txt is None:
            return p, info
        a = analyze(p, txt)
        info.update(symbols=a['symbols'], routes=a['routes'], doc=a['doc'], imports_raw=a['imports'], size=len(txt))
        info['head'] = txt[:1500]
        with lock:
            if len(txt) <= KEEP_CONTENT_BYTES and kept[0] + len(txt) <= MAX_TOTAL_KEPT:
                kept[0] += len(txt)
                info['content'] = txt
        return p, info

    with ThreadPoolExecutor(max_workers=workers) as ex:
        for p, info in ex.map(one, todo):
            rm.files[p] = info
    for e in cand[MAX_FILES:]:                                         # au-delà du plafond : indexés par leur chemin
        rm.files[e['path']] = {'size': e.get('size'), 'lang': LANG_BY_EXT.get(posixpath.splitext(e['path'].lower())[1]),
                               'symbols': [], 'routes': [], 'doc': '', 'imports_raw': [], 'content': None, 'head': ''}
    return rm.finish()


# ------------------------------------------------------------------ cache (par dépôt + commit)
_CACHE = OrderedDict()
_CACHE_LOCK = threading.Lock()
_BUILDING = {}


def get_map(gh, full: str, sha: str, entries: list, reuse: dict = None, deadline_s: float = None) -> RepoMap:
    """Carte du dépôt à ce commit. `deadline_s` : temps maximum de téléchargement (court pour une simple description).
    Une carte incomplète déjà en cache est complétée (sans retélécharger ce qu'elle contient) si on a droit à plus de temps."""
    want = deadline_s or FETCH_DEADLINE_S
    key = (full.lower(), sha or '')
    with _CACHE_LOCK:
        hit = _CACHE.get(key) if sha else None
        if hit is not None and (hit.complete or hit.deadline_s >= want):
            _CACHE.move_to_end(key)
            return hit
        guard = _BUILDING.setdefault(key, threading.Lock())
    with guard:                                                        # deux demandes simultanées ne construisent qu'une fois
        with _CACHE_LOCK:
            hit = _CACHE.get(key) if sha else None
            if hit is not None and (hit.complete or hit.deadline_s >= want):
                return hit
        have = {p: f['content'] for p, f in hit.files.items() if f.get('content') is not None} if hit else None
        rm = build(gh, full, sha, entries, reuse={**(reuse or {}), **(have or {})}, deadline_s=want)
        with _CACHE_LOCK:
            if sha:
                _CACHE[key] = rm
                while len(_CACHE) > CACHE_SIZE:
                    _CACHE.popitem(last=False)
            _BUILDING.pop(key, None)
        return rm
