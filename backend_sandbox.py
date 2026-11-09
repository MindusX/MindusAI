"""
backend_sandbox.py
==================
Fait TOURNER le backend généré (Flask, FastAPI, Django, Node/Express) sur une copie jetable, comme Render le ferait,
et lit ce qui se passe — AVANT de pousser quoi que ce soit chez Render.

  1. PLAN      project_inspector décide de la commande de démarrage (la même que celle envoyée à Render).
  2. INSTALL   environnement Python NEUF (pip install -r requirements.txt) : mêmes versions que Render, donc les mêmes
               erreurs (paquet inexistant, versions incompatibles, API supprimée par une nouvelle version...).
  3. IMPORT    l'application est importée : toute erreur de démarrage (ex. AttributeError: 'Flask' object has no
               attribute 'before_first_request') est lue AVEC sa trace complète.
  4. BOOT      le serveur est lancé (gunicorn, comme chez Render) et attend la première réponse.
  5. PROBE     la page d'accueil et TOUTES les routes GET sans paramètre sont appelées ; les fichiers CSS/JS de la page
               sont vérifiés ; chaque erreur 500 est rapportée avec la trace écrite dans les logs à ce moment-là.

Résultat : une liste de défauts au même format que forge_verifier (level, where, message, key, source='backend') que
backend_repair.py donne à l'IA pour corriger, puis on reteste.

SÉCURITÉ (important — ce module EXÉCUTE du code généré par une IA) :
  - environnement minimal : aucune variable du serveur Mindus n'est transmise (ni clés, ni base de données) ;
    les variables que le projet exige reçoivent des valeurs factices (base SQLite jetable, clés « test-... ») ;
  - dossier jetable supprimé à la fin, limites de temps / CPU / taille de fichier (prlimit), processus tués en groupe ;
  - isolation « strong » si le système autorise les espaces de noms (unshare : utilisateur + processus + RÉSEAU) :
    le code testé n'a alors AUCUN accès au réseau ni aux autres processus ; sinon isolation « basic » (voir ci-dessus,
    mais réseau ouvert). Les paquets sont installés en « roues précompilées » seulement (pas de setup.py exécuté) sauf
    en isolation strong ;
  - FORGE_BACKEND_TEST_REQUIRE_ISOLATION=1 : sans isolation strong, le test est sauté (recommandé si vous n'êtes pas sûr).
  - gunicorn.conf.py rend le serveur Mindus « non dumpable » : le code testé ne peut pas lire /proc/<pid>/environ.

Réglages (variables d'environnement) :
  FORGE_BACKEND_TEST=1                    active le test local (défaut 1)
  FORGE_BACKEND_TEST_REQUIRE_ISOLATION=0  1 = refuser de tourner sans isolation réseau
  FORGE_BACKEND_TEST_INSTALL_S=300        durée max de pip install
  FORGE_BACKEND_TEST_READY_S=45           durée max avant la première réponse du serveur
  FORGE_BACKEND_TEST_MAX_ROUTES=25        nombre de routes appelées
  FORGE_BACKEND_TEST_MEM_MB=3072          mémoire virtuelle max (0 = sans limite)
  FORGE_BACKEND_TEST_ALLOW_SDIST=         1 = autorise la compilation de paquets (défaut : oui seulement en isolation strong)
"""

import hashlib
import json
import logging
import os
import re
import secrets
import shutil
import subprocess
import sys
import tempfile
import time
from typing import Dict, List, Optional

import log_analyzer

logger = logging.getLogger(__name__)


# ============================================================
# RÉGLAGES
# ============================================================
def _env_int(name: str, default: int) -> int:
    try:
        return max(0, int(os.environ.get(name, default)))
    except (TypeError, ValueError):
        return default


def _flag(name: str, default: bool) -> bool:
    v = os.environ.get(name)
    if v is None or v == '':
        return default
    return v.strip().lower() not in ('0', 'false', 'no', 'off')


def enabled() -> bool:
    return _flag('FORGE_BACKEND_TEST', True)


_NS_FULL = ('--user', '--map-root-user', '--net', '--pid', '--fork', '--mount-proc')
_NS_NONET = ('--user', '--map-root-user', '--pid', '--fork', '--mount-proc')
_ns_cache: Dict[tuple, bool] = {}


def _ns_ok(flags: tuple) -> bool:
    if flags in _ns_cache:
        return _ns_cache[flags]
    ok = False
    if shutil.which('unshare'):
        try:
            ok = subprocess.run(['unshare', *flags, 'true'], capture_output=True, timeout=8).returncode == 0
        except Exception:
            ok = False
    _ns_cache[flags] = ok
    return ok


def isolation() -> str:
    """'strong' : utilisateur + processus + réseau isolés ; 'basic' : environnement nettoyé et limites seulement."""
    return 'strong' if _ns_ok(_NS_FULL) else 'basic'


def available() -> tuple:
    """(True, '') si le test peut tourner ici, sinon (False, raison)."""
    if not enabled():
        return False, 'backend test turned off (FORGE_BACKEND_TEST=0)'
    if _flag('FORGE_BACKEND_TEST_REQUIRE_ISOLATION', False) and isolation() != 'strong':
        return False, 'no network isolation available on this server (FORGE_BACKEND_TEST_REQUIRE_ISOLATION=1)'
    try:
        import venv  # noqa: F401
    except Exception:
        return False, 'python venv module not available'
    return True, ''


def _issue(level: str, where: str, message: str, key: str = None, analysis: dict = None) -> dict:
    d = {'level': level, 'where': where, 'message': message, 'source': 'backend',
         'key': key or f'backend:{where}:{message[:80]}'}
    if analysis:
        d['analysis'] = analysis
    return d


def _short(txt, n=200) -> str:
    return re.sub(r'\s+', ' ', str(txt or '')).strip()[:n]


# ============================================================
# SCRIPTS EXÉCUTÉS DANS LE BAC À SABLE
# ============================================================
# Importe l'application et liste ses routes GET sans paramètre (Flask, FastAPI).
_ROUTES_HELPER = r'''
import sys, os, json, importlib, traceback
sys.path.insert(0, os.getcwd())
target = sys.argv[1]
mod_name, _, var = target.partition(':')
def out(d):
    sys.stdout.write('\n__MINDUS__' + json.dumps(d) + '\n'); sys.stdout.flush(); os._exit(0)
try:
    mod = importlib.import_module(mod_name)
    app = getattr(mod, var[:-2])() if var.endswith('()') else getattr(mod, var)
except BaseException:
    out({'ok': False, 'trace': traceback.format_exc()})
routes = []
try:
    if hasattr(app, 'url_map'):
        for r in app.url_map.iter_rules():
            if 'GET' in (r.methods or ()) and not r.arguments and r.endpoint != 'static':
                routes.append(r.rule)
    elif hasattr(app, 'routes'):
        for r in app.routes:
            p = getattr(r, 'path', '') or ''
            m = getattr(r, 'methods', None)
            if p and '{' not in p and (m is None or 'GET' in m) and p not in ('/openapi.json',):
                routes.append(p)
except BaseException:
    pass
out({'ok': True, 'routes': sorted(set(routes))[:80]})
'''

# Tourne DANS l'espace isolé : lance le serveur, attend, appelle les pages, lit les logs, rend un JSON.
_DRIVER = r'''
import json, os, re, signal, socket, struct, subprocess, sys, time, http.client
try:
    import fcntl
except Exception:
    fcntl = None

cfg = json.loads(sys.argv[1])
PORT, PROJ, PY = cfg['port'], cfg['proj'], cfg['python']
LOG = cfg['log_path']
res = {'stage': 'ok', 'routes': [], 'assets': [], 'startup_ms': 0, 'log_tail': '', 'trace': ''}

def lo_up():
    try:
        s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        ifr = struct.pack('16sH22s', b'lo', 0, b'')
        flags = struct.unpack('16sH22s', fcntl.ioctl(s.fileno(), 0x8913, ifr))[1]
        fcntl.ioctl(s.fileno(), 0x8914, struct.pack('16sH22s', b'lo', flags | 1, b''))
    except Exception:
        pass
if cfg.get('netns') and fcntl:
    lo_up()

def finish():
    try:
        with open(LOG, 'rb') as f:
            data = f.read()
        res['log_tail'] = data[-14000:].decode('utf-8', 'replace')
    except Exception:
        pass
    sys.stdout.write('\n__MINDUS_RESULT__' + json.dumps(res) + '\n'); sys.stdout.flush()
    os._exit(0)

def read_from(off):
    try:
        with open(LOG, 'rb') as f:
            f.seek(off)
            return f.read().decode('utf-8', 'replace')
    except Exception:
        return ''

def size():
    try:
        return os.path.getsize(LOG)
    except Exception:
        return 0

LAST_LOC = ['']
def get(path, timeout=15):
    c = http.client.HTTPConnection('127.0.0.1', PORT, timeout=timeout)
    t = time.time()
    try:
        c.request('GET', path, headers={'User-Agent': 'MindusForge-Sandbox/1.0', 'Accept': 'text/html,application/json,*/*'})
        r = c.getresponse()
        LAST_LOC[0] = r.getheader('Location') or ''
        body = r.read(2500000 if cfg.get('snapshot') else 300000)
        return r.status, (r.getheader('Content-Type') or ''), body, int((time.time() - t) * 1000)
    finally:
        c.close()

open(LOG, 'wb').close()
env = os.environ.copy()

# ---- mode APERÇU : copie des pages et des fichiers réellement servis par l'application ----
import base64, posixpath
SNAP = {}
SNAP_TOTAL = [0]
SNAP_MAX = 6000000
def keep(path, st, ctype, body):
    if not cfg.get('snapshot'):
        return
    key = path.split('?')[0] or '/'
    if key != '/' and key.endswith('/'):
        key = key.rstrip('/')
    if st in (301, 302, 303, 307, 308):
        loc = LAST_LOC[0] or ''
        m = re.match(r'(?i)^(?:https?://[^/]+)?(/[^#]*)', loc)
        if m:
            SNAP[key] = ['__redirect__', m.group(1)]
        return
    if st != 200 or key in SNAP or len(SNAP) >= 150 or SNAP_TOTAL[0] + len(body) > SNAP_MAX:
        return
    SNAP[key] = [ctype.split(';')[0].strip() or 'application/octet-stream', base64.b64encode(body).decode('ascii')]
    SNAP_TOTAL[0] += len(body)

# ---- 1. IMPORT (trace propre si l'application ne se charge pas) ----
if cfg.get('target'):
    try:
        p = subprocess.run([PY, '-c', cfg['helper'], cfg['target']], cwd=PROJ, env=env, capture_output=True, timeout=60)
        raw = (p.stdout or b'').decode('utf-8', 'replace')
        err = (p.stderr or b'').decode('utf-8', 'replace')
        m = re.search(r'__MINDUS__(\{.*\})', raw)
        info = json.loads(m.group(1)) if m else None
        with open(LOG, 'ab') as f:
            f.write((err[-6000:]).encode('utf-8', 'replace'))
        if info is None:
            res.update(stage='import', trace=(err or raw)[-6000:] or 'the application did not load (no output)')
            finish()
        if not info.get('ok'):
            res.update(stage='import', trace=info.get('trace') or err[-6000:])
            finish()
        res['discovered'] = info.get('routes') or []
    except subprocess.TimeoutExpired:
        res.update(stage='import', trace='Timeout: importing the application took more than 60 seconds (blocking call at import time?)')
        finish()

# ---- 2. BOOT ----
logf = open(LOG, 'ab')
t0 = time.time()
proc = subprocess.Popen(cfg['start_cmd'], shell=True, cwd=PROJ, env=env, stdout=logf, stderr=subprocess.STDOUT,
                        start_new_session=True)

def stop():
    try:
        os.killpg(proc.pid, signal.SIGTERM)
        for _ in range(20):
            if proc.poll() is not None:
                break
            time.sleep(0.15)
        os.killpg(proc.pid, signal.SIGKILL)
    except Exception:
        pass

ready, first = False, None
deadline = t0 + cfg['ready_s']
while time.time() < deadline:
    if proc.poll() is not None:
        break
    try:
        first = get('/', 10)
        ready = True
        break
    except Exception:
        time.sleep(0.4)
res['startup_ms'] = int((time.time() - t0) * 1000)
if not ready:
    time.sleep(0.5)
    res['stage'] = 'boot_exit' if proc.poll() is not None else 'boot_timeout'
    res['exit_code'] = proc.poll()
    stop()
    finish()

# ---- 3. PROBE ----
paths = ['/']
for r in (res.get('discovered') or []):
    if r not in paths and not r.startswith('/static'):
        paths.append(r)
paths = paths[:cfg['max_routes']]
home_html = ''
for pth in paths:
    off = size()
    try:
        st, ctype, body, ms = first if (pth == '/' and first) else get(pth)
        time.sleep(0.15)
        entry = {'path': pth, 'status': st, 'ms': ms, 'type': ctype.split(';')[0]}
        keep(pth, st, ctype, body)
        if st >= 500:
            entry['log'] = read_from(off)[-5000:]
            entry['body'] = body[:400].decode('utf-8', 'replace')
        if pth == '/' and 'html' in ctype:
            home_html = body.decode('utf-8', 'replace')
    except Exception as e:
        entry = {'path': pth, 'status': 0, 'ms': 0, 'error': (type(e).__name__ + ': ' + str(e))[:200], 'log': read_from(off)[-3000:]}
    res['routes'].append(entry)
    if proc.poll() is not None:
        res['stage'] = 'crashed'
        res['exit_code'] = proc.poll()
        break

# fichiers CSS / JS de la page d'accueil
if home_html and res['stage'] == 'ok':
    seen = set()
    for ref in re.findall(r"""(?:href|src)\s*=\s*["']([^"'#]+)["']""", home_html, re.I):
        ref = ref.strip()
        if re.match(r'(?i)^(https?:)?//|^data:|^mailto:|^tel:|^javascript:', ref):
            continue
        clean = ref.split('?')[0]
        if not re.search(r'\.(css|js|mjs|png|jpe?g|svg|gif|webp|ico)$', clean, re.I):
            continue
        if not clean.startswith('/'):
            clean = '/' + clean
        if clean in seen or len(seen) >= 14:
            continue
        seen.add(clean)
        try:
            st, ctype, body, ms = get(clean, 10)
        except Exception as e:
            st = 0
        res['assets'].append({'path': clean, 'status': st})

# ---- mode APERÇU : on suit les liens des pages (même site) pour copier aussi les autres pages et tous les fichiers ----
BAD = re.compile(r'(?i)(logout|signout|sign-out|log-out|delete|remove|destroy|unsubscribe)')
def norm(base, ref):
    ref = (ref or '').strip()
    if not ref or re.match(r'(?i)^(https?:)?//|^data:|^mailto:|^tel:|^javascript:|^#', ref):
        return None
    ref = ref.split('#')[0].split('?')[0]
    if not ref:
        return None
    if not ref.startswith('/'):
        bdir = base if base.endswith('/') else (posixpath.dirname(base) or '/') + '/'
        ref = posixpath.normpath(posixpath.join(bdir, ref))
    return ref if ref.startswith('/') else '/' + ref
def refs_of(ctype, body):
    txt = body.decode('utf-8', 'replace')
    out = []
    if 'html' in ctype:
        out += re.findall(r"""(?:href|src|action|poster|data-src)\s*=\s*["']([^"']+)["']""", txt, re.I)
        for ss in re.findall(r"""srcset\s*=\s*["']([^"']+)["']""", txt, re.I):
            out += [x.strip().split(' ')[0] for x in ss.split(',') if x.strip()]
    if 'css' in ctype or 'html' in ctype:
        out += re.findall(r"""url\(\s*['\"]?([^'\")]+)['\"]?\s*\)""", txt)
    return out
if cfg.get('snapshot') and res['stage'] == 'ok' and proc.poll() is None:
    tried, queue, fetched = set(SNAP.keys()), [], 0
    def enqueue_from(key, ctype, body):
        for ref in refs_of(ctype, body):
            n = norm(key, ref)
            if n and n not in tried and not BAD.search(n):
                tried.add(n); queue.append(n)
    for k, (ct, b64) in list(SNAP.items()):
        if ct != '__redirect__':
            enqueue_from(k, ct, base64.b64decode(b64))
        else:
            n = norm('/', ct and b64)
            if n and n not in tried:
                tried.add(n); queue.append(n)
    t_end = time.time() + 70
    while queue and fetched < 90 and time.time() < t_end and proc.poll() is None:
        pth = queue.pop(0)
        fetched += 1
        try:
            st, ctype, body, ms = get(pth, 12)
        except Exception:
            continue
        keep(pth, st, ctype, body)
        key = pth.split('?')[0] or '/'
        if st == 200 and (key in SNAP):
            enqueue_from(key, ctype, body)
        elif st in (301, 302, 303, 307, 308) and key in SNAP:
            n = norm('/', SNAP[key][1])
            if n and n not in tried:
                tried.add(n); queue.append(n)
    res['snapshot'] = SNAP

stop()
finish()
'''


# ============================================================
# EXÉCUTION DE SOUS-PROCESSUS
# ============================================================
def _limits_prefix(cpu_s: int, mem_mb: int) -> List[str]:
    """Limites via `prlimit` (sûr dans un programme à threads, contrairement à preexec_fn)."""
    if not shutil.which('prlimit'):
        return []
    p = ['prlimit', f'--cpu={cpu_s}', '--fsize=314572800', '--core=0']
    if mem_mb:
        p.append(f'--as={mem_mb * 1024 * 1024}')
    return p


def _run(cmd: List[str], cwd: str, env: dict, timeout: int, ns: tuple = (), cpu_s: int = 600, mem_mb: int = 0):
    """Lance une commande dans un nouveau groupe de processus. Retourne (code, sortie, expiré)."""
    full = (['unshare', *ns] if ns else []) + _limits_prefix(cpu_s, mem_mb) + cmd
    p = subprocess.Popen(full, cwd=cwd, env=env, stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                         start_new_session=True)
    try:
        out, _ = p.communicate(timeout=timeout)
        return p.returncode, (out or b'').decode('utf-8', 'replace'), False
    except subprocess.TimeoutExpired:
        try:
            os.killpg(p.pid, 9)
        except Exception:
            pass
        try:
            out, _ = p.communicate(timeout=5)
        except Exception:
            out = b''
        return -9, (out or b'').decode('utf-8', 'replace'), True


def _free_port() -> int:
    import socket
    with socket.socket() as s:
        s.bind(('127.0.0.1', 0))
        return s.getsockname()[1]


def _dummy_value(name: str, workdir: str) -> str:
    n = name.upper()
    if re.search(r'DATABASE|DB_URL|SQLALCHEMY|POSTGRES|MYSQL|SQLITE', n):
        return f'sqlite:///{workdir}/test.db'
    if re.search(r'(URL|URI|ENDPOINT|HOST)$', n):
        return 'http://127.0.0.1:9'
    if 'EMAIL' in n or 'MAIL_FROM' in n:
        return 'test@example.com'
    if n.endswith('PORT'):
        return '587'
    if n.endswith(('DEBUG', 'ENABLED')):
        return 'false'
    return 'test-' + n.lower()


def _start_cmd(plan: dict, port: int) -> str:
    cmd = plan.get('start_cmd') or ''
    cmd = cmd.replace('0.0.0.0:$PORT', f'127.0.0.1:{port}').replace('$PORT', str(port))
    cmd = re.sub(r'--workers\s+\d+', '--workers 1', cmd)
    return cmd


# ============================================================
# BAC À SABLE
# ============================================================
class Sandbox:
    """Un dossier jetable + un environnement Python réutilisé d'un tour de test à l'autre (si requirements.txt ne change pas)."""

    def __init__(self, plan_override: dict = None, report=None):
        self.root = tempfile.mkdtemp(prefix='forge-bt-')
        self.proj = os.path.join(self.root, 'proj')
        self.venv = os.path.join(self.root, 'venv')
        self.home = os.path.join(self.root, 'home')
        os.makedirs(self.home, exist_ok=True)
        self.plan_override = plan_override or {}
        self.report = report or (lambda *a, **k: None)
        self._req_hash = None
        self.mode = isolation()

    def close(self):
        shutil.rmtree(self.root, ignore_errors=True)

    # ---------- fichiers ----------
    def _write(self, files: List[dict]):
        shutil.rmtree(self.proj, ignore_errors=True)
        os.makedirs(self.proj, exist_ok=True)
        base = os.path.realpath(self.proj)
        for f in files:
            path = os.path.normpath(os.path.join(base, f['path'].replace('\\', '/').lstrip('/')))
            if not path.startswith(base + os.sep):
                continue                                           # jamais en dehors du dossier du projet
            os.makedirs(os.path.dirname(path), exist_ok=True)
            if f.get('encoding') == 'base64':
                import base64
                with open(path, 'wb') as fh:
                    fh.write(base64.b64decode(f.get('content') or ''))
            else:
                with open(path, 'w', encoding='utf-8', newline='') as fh:
                    fh.write(f.get('content') or '')

    # ---------- environnement ----------
    def _env(self, plan: dict, port: int) -> dict:
        vbin = os.path.join(self.venv, 'bin')
        env = {
            'PATH': f'{vbin}:/usr/local/bin:/usr/bin:/bin',
            'HOME': self.home, 'TMPDIR': os.path.join(self.root, 'tmp'), 'LANG': 'C.UTF-8',
            'PYTHONUNBUFFERED': '1', 'PYTHONDONTWRITEBYTECODE': '1', 'VIRTUAL_ENV': self.venv,
            'PORT': str(port), 'PIP_DISABLE_PIP_VERSION_CHECK': '1', 'PIP_NO_INPUT': '1',
            'PIP_CACHE_DIR': os.path.join(self.root, 'pipcache'),
        }
        os.makedirs(env['TMPDIR'], exist_ok=True)
        for k, v in {**(plan.get('env_fixed') or {}), **(plan.get('env_auto') or {})}.items():
            if k not in ('PYTHON_VERSION', 'NODE_VERSION'):
                env[k] = str(v)
        for name in plan.get('env_required') or []:           # exigées par le code : valeur factice (jamais une vraie clé)
            env.setdefault(name, _dummy_value(name, self.root))
        env.setdefault('SECRET_KEY', secrets.token_urlsafe(32))
        return env

    # ---------- installation ----------
    def _install_python(self, plan: dict, env: dict, budget_s: int) -> Optional[dict]:
        """None si tout va bien, sinon un résultat {'ran', 'reason', 'issues'}."""
        req = open(os.path.join(self.proj, 'requirements.txt'), encoding='utf-8').read() \
            if os.path.exists(os.path.join(self.proj, 'requirements.txt')) else ''
        h = hashlib.sha1(req.encode()).hexdigest()
        if h == self._req_hash and os.path.isdir(self.venv):
            return None
        shutil.rmtree(self.venv, ignore_errors=True)
        self.report('test', 'now', 'Creating a clean Python environment and installing the requirements (like Render does)')
        code, out, timed_out = _run([sys.executable, '-m', 'venv', self.venv], self.root, env, 120)
        if code != 0:
            return {'ran': False, 'reason': 'could not create a Python environment: ' + _short(out, 150), 'issues': []}
        pip = os.path.join(self.venv, 'bin', 'pip')
        sdist_ok = _flag('FORGE_BACKEND_TEST_ALLOW_SDIST', self.mode == 'strong')
        ns = _NS_NONET if _ns_ok(_NS_NONET) else ()
        base = [pip, 'install', '-r', 'requirements.txt', '--disable-pip-version-check', '--no-input', '--progress-bar', 'off']
        limit = min(budget_s, _env_int('FORGE_BACKEND_TEST_INSTALL_S', 300))
        code, out, timed_out = _run(base + ([] if sdist_ok else ['--only-binary=:all:']), self.proj, env, limit, ns)
        if timed_out:
            return {'ran': False, 'reason': f'installing the requirements took more than {limit} s (test skipped)', 'issues': [], 'log': out[-3000:]}
        if code != 0 and not sdist_ok and re.search(r'No matching distribution|Could not find a version|--only-binary', out):
            return {'ran': False, 'issues': [], 'log': out[-3000:],
                    'reason': 'a dependency has no pre-built wheel and compiling packages is not allowed here (test skipped)'}
        if code != 0:
            a = log_analyzer.analyze(out, ['requirements.txt'])
            msg = f"pip install -r requirements.txt failed: {a['summary']}"
            return {'ran': True, 'reason': '', 'log': out[-6000:], 'stats': {'stage': 'install'},
                    'issues': [_issue('blocking', 'requirements.txt', msg, f"backend:pip:{a['signature']}", a)]}
        self._req_hash = h
        return None

    # ---------- un tour de test ----------
    def run(self, files: List[dict], budget_s: int = 240, snapshot: bool = False) -> dict:
        """Retourne {'ran', 'reason', 'issues', 'log', 'stats'}. Ne lève jamais d'exception."""
        started = time.time()
        try:
            return self._run_inner(files, budget_s, started, snapshot)
        except Exception as e:
            logger.error(f'backend_sandbox: erreur inattendue: {e}', exc_info=True)
            return {'ran': False, 'reason': f'unexpected error in the test environment: {_short(e, 120)}', 'issues': [], 'log': '', 'stats': {}}

    def _run_inner(self, files: List[dict], budget_s: int, started: float, snapshot: bool = False) -> dict:
        import project_inspector
        files = [dict(f) for f in files or []]
        if project_inspector.has_index(files):
            return {'ran': False, 'reason': 'static website: no backend to run', 'issues': [], 'log': '', 'stats': {}}
        plan = project_inspector.inspect_project(files)
        if not plan.get('ok'):
            return {'ran': False, 'reason': plan.get('reason') or 'backend not recognized', 'issues': [], 'log': '', 'stats': {}}
        plan.update(self.plan_override)
        full = project_inspector.deploy_files(files, plan)          # + gunicorn / Procfile : exactement ce que Render recevra
        paths = [f['path'] for f in full]
        self._write(full)
        port = _free_port()
        env = self._env(plan, port)
        stats = {'isolation': self.mode, 'stack': plan.get('stack')}

        if plan.get('runtime') == 'node':
            if not shutil.which('npm'):
                return {'ran': False, 'reason': 'npm is not installed on this server: Node backends are not tested locally', 'issues': [], 'log': '', 'stats': stats}
            self.report('test', 'now', 'Installing the Node dependencies')
            ns = _NS_NONET if _ns_ok(_NS_NONET) else ()
            flags = ['--no-audit', '--no-fund'] + ([] if self.mode == 'strong' else ['--ignore-scripts'])
            code, out, to = _run(['npm', 'install', *flags], self.proj, env, min(budget_s, 300), ns)
            if to:
                return {'ran': False, 'reason': 'npm install took too long (test skipped)', 'issues': [], 'log': out[-3000:], 'stats': stats}
            if code != 0:
                a = log_analyzer.analyze(out, ['package.json'])
                return {'ran': True, 'reason': '', 'log': out[-6000:], 'stats': {**stats, 'stage': 'install'},
                        'issues': [_issue('blocking', 'package.json', f"npm install failed: {a['summary']}", f"backend:npm:{a['signature']}", a)]}
            if 'npm run build' in (plan.get('build_cmd') or ''):
                code, out, to = _run(['npm', 'run', 'build'], self.proj, env, 240, ())
                if code != 0 and not to:
                    a = log_analyzer.analyze(out, paths)
                    return {'ran': True, 'reason': '', 'log': out[-6000:], 'stats': {**stats, 'stage': 'build'},
                            'issues': [_issue('blocking', 'package.json', f"npm run build failed: {a['summary']}", f"backend:build:{a['signature']}", a)]}
            target = None
        else:
            bad = self._install_python(plan, env, budget_s)
            if bad is not None:
                bad.setdefault('stats', stats)
                return bad
            target = plan.get('target')

        # ---- démarrage + appels, dans l'espace isolé ----
        self.report('test', 'now', 'Starting the server and calling its pages')
        log_path = os.path.join(self.root, 'server.log')
        cfg = {'port': port, 'proj': self.proj, 'python': os.path.join(self.venv, 'bin', 'python'),
               'start_cmd': _start_cmd(plan, port), 'target': target, 'helper': _ROUTES_HELPER, 'log_path': log_path,
               'ready_s': _env_int('FORGE_BACKEND_TEST_READY_S', 45),
               'max_routes': _env_int('FORGE_BACKEND_TEST_MAX_ROUTES', 25),
               'netns': self.mode == 'strong', 'snapshot': bool(snapshot)}
        left = max(60, int(budget_s - (time.time() - started)))
        ns = _NS_FULL if self.mode == 'strong' else ()
        code, out, timed_out = _run([sys.executable, '-c', _DRIVER, json.dumps(cfg)], self.proj, env,
                                    min(left, cfg['ready_s'] + 160), ns, cpu_s=400,
                                    mem_mb=_env_int('FORGE_BACKEND_TEST_MEM_MB', 3072))
        m = re.search(r'__MINDUS_RESULT__(\{.*\})', out, re.S)
        if timed_out or not m:
            return {'ran': False, 'reason': 'the test run did not finish in time or could not start: ' + _short(out[-300:], 200),
                    'issues': [], 'log': out[-3000:], 'stats': stats}
        res = json.loads(m.group(1))
        out = self._interpret(res, paths, stats, plan)
        if snapshot:
            out['snapshot'] = res.get('snapshot') or {}
        return out

    # ---------- lecture du résultat ----------
    def _interpret(self, res: dict, paths: List[str], stats: dict, plan: dict) -> dict:
        issues: List[dict] = []
        log = res.get('log_tail') or ''
        stage = res.get('stage')
        stats = {**stats, 'stage': stage, 'startup_ms': res.get('startup_ms')}

        def from_trace(text: str, title: str, level='blocking', route: str = None):
            a = log_analyzer.analyze(text, paths)
            where = a['files'][-1][0] if a['files'] else (route or 'backend')
            loc = f" ({a['files'][-1][0]}:{a['files'][-1][1]})" if a['files'] else ''
            issues.append(_issue(level, where, f"{title}: {a['exception'] or a['summary']}{loc}",
                                 f"backend:{a['signature']}", a))

        if stage == 'import':
            from_trace(res.get('trace') or log, 'the application crashes when it is loaded')
        elif stage in ('boot_exit', 'boot_timeout', 'crashed'):
            title = {'boot_exit': 'the server stops right after starting',
                     'boot_timeout': f"the server does not answer after {_env_int('FORGE_BACKEND_TEST_READY_S', 45)} s",
                     'crashed': 'the server crashed while it was being called'}[stage]
            from_trace(log, title)
            if stage == 'boot_timeout' and not any(i['analysis']['trace'] for i in issues if i.get('analysis')):
                issues[-1]['message'] += (' — it must listen on 0.0.0.0:$PORT (gunicorn does this) and must not '
                                          'block at start-up')
        routes = res.get('routes') or []
        ok_routes = 0
        for r in routes:
            st = r.get('status', 0)
            if st and st < 500:
                ok_routes += 1
                continue
            text = (r.get('log') or '') or (r.get('body') or '')
            if r.get('error'):
                issues.append(_issue('blocking', r['path'], f"GET {r['path']} gives no answer: {r['error']}",
                                     f"backend:noanswer:{r['path']}"))
            else:
                from_trace(text, f"GET {r['path']} answers HTTP {st}", route=r['path'])
        if routes and routes[0].get('path') == '/' and routes[0].get('status') == 404 and ok_routes <= 1:
            issues.append(_issue('warning', '/', 'the home page "/" answers 404 (no route for "/")', 'backend:home404'))
        for a in res.get('assets') or []:
            if a['status'] == 404 or a['status'] == 0:
                heavy = a['path'].lower().endswith(('.css', '.js', '.mjs'))
                issues.append(_issue('blocking' if heavy else 'warning', a['path'],
                                     f"the page links to {a['path']} but the server answers {a['status'] or 'no answer'} "
                                     f"(file missing or wrong path, e.g. not inside the static/ folder)",
                                     f"backend:asset:{a['path']}"))
        stats.update(routes=len(routes), routes_ok=ok_routes)
        return {'ran': True, 'reason': '', 'issues': issues, 'log': log, 'stats': stats}


# ============================================================
# UTILISATION SIMPLE
# ============================================================
def run_backend_test(files: List[dict], report=None, budget_s: int = 240, plan_override: dict = None) -> dict:
    """Un test complet, puis nettoyage. Retourne {'ran','reason','issues','log','stats'}."""
    ok, why = available()
    if not ok:
        return {'ran': False, 'reason': why, 'issues': [], 'log': '', 'stats': {}}
    sb = Sandbox(plan_override, report)
    try:
        return sb.run(files, budget_s)
    finally:
        sb.close()


def run_preview_snapshot(files: List[dict], report=None, budget_s: int = 260) -> dict:
    """
    APERÇU d'un projet avec backend : le projet est démarré UNE FOIS dans le bac à sable isolé, ses pages et ses fichiers
    sont copiés (page d'accueil, liens internes, CSS, JS, images), puis le serveur est arrêté et le dossier supprimé.
    Aucun code généré ne reste en train de tourner sur le serveur Mindus.
    Retourne {'ran', 'reason', 'issues', 'snapshot': {chemin: [type, base64] | ['__redirect__', chemin]}, ...}.
    """
    ok, why = available()
    if not ok:
        return {'ran': False, 'reason': why, 'issues': [], 'log': '', 'stats': {}, 'snapshot': {}}
    sb = Sandbox(None, report)
    try:
        return sb.run(files, budget_s, snapshot=True)
    finally:
        sb.close()
