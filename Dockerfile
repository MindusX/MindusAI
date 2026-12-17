FROM python:3.11-slim

WORKDIR /app

# Optimisation: variables d'environnement pour réduire l'utilisation mémoire
ENV PYTHONUNBUFFERED=1
ENV PYTHONDONTWRITEBYTECODE=1
ENV PIP_NO_CACHE_DIR=1
ENV PIP_DISABLE_PIP_VERSION_CHECK=1

# Installer les dépendances système minimales
RUN apt-get update && apt-get install -y \
    gcc \
    libpq-dev \
    libffi-dev \
    nodejs \
    util-linux \
    --no-install-recommends \
    && rm -rf /var/lib/apt/lists/*

# util-linux : « unshare » et « prlimit » isolent et limitent le test local du backend généré (backend_sandbox.py).

# Dépendances Python (couche mise en cache : ne se refait que si requirements.txt change)
COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt

# ============================================================
# NAVIGATEUR POUR LES TESTS DE BOUT EN BOUT (forge_verifier.py)
# Chromium sans écran : le système ouvre le site généré (ordinateur + téléphone), l'IA regarde les captures.
# Si cette étape est retirée, l'application fonctionne toujours : l'étape « ouvrir dans un navigateur » est
# simplement marquée « skipped » (les autres contrôles continuent).
# nodejs (ci-dessus) sert uniquement à analyser la syntaxe JavaScript (node --check) ; le code généré n'est jamais exécuté.
# ============================================================
ENV PLAYWRIGHT_BROWSERS_PATH=/ms-playwright
RUN playwright install --with-deps chromium \
    && rm -rf /var/lib/apt/lists/*

# ============================================================
# CODE DE L'APPLICATION
# Tous les fichiers Python de la racine sont copiés automatiquement : plus aucun nom à ajouter ici
# quand un nouveau module est créé (request_planner.py, truth_guard.py, prompt_enhancer.py...).
# Les fichiers inutiles en production sont exclus par .dockerignore.
# ============================================================
COPY *.py ./

# Templates HTML (notifications_panel.html doit rester dans templates/ : il est inclus via {% include %}).
COPY templates/ ./templates/

# Fichiers statiques (CSS, JS, images, PWA)
COPY static/ ./static/

# ============================================================
# VÉRIFICATION AU BUILD : si un module importé par l'application manque, la construction
# de l'image échoue tout de suite (au lieu d'un plantage au démarrage sur Render).
# ============================================================
RUN python -W ignore - <<'PYCHECK'
import ast, glob, os, sys
local = {os.path.splitext(os.path.basename(p))[0] for p in glob.glob('*.py')}
missing = {}
for path in glob.glob('*.py'):
    try:
        tree = ast.parse(open(path, encoding='utf-8').read(), filename=path)
    except SyntaxError as e:          # fichier illisible : signalé, sans bloquer la construction
        print(f"ATTENTION : erreur de syntaxe dans {path} ligne {e.lineno}", file=sys.stderr)
        continue
    for node in ast.walk(tree):
        names = []
        if isinstance(node, ast.Import):
            names = [a.name.split('.')[0] for a in node.names]
        elif isinstance(node, ast.ImportFrom) and node.level == 0 and node.module:
            names = [node.module.split('.')[0]]
        for n in names:
            # un import qui ressemble à un module du projet (nom en minuscules avec « _ ») mais absent du dossier
            if n.startswith(('chat_', 'forge_', 'hosting_', 'plugins_', 'request_', 'truth_', 'prompt_', 'site_', 'git_', 'models_', 'project_')) and n not in local:
                missing.setdefault(n, set()).add(path)
if missing:
    for n, files in sorted(missing.items()):
        print(f"MODULE MANQUANT : {n}.py (importé par {', '.join(sorted(files))})", file=sys.stderr)
    sys.exit(1)
print(f"OK : {len(local)} modules Python copiés.")
PYCHECK

# ============================================================
# EXPOSER LE PORT
# ============================================================
EXPOSE 5000

# ============================================================
# COMMANDE DE DÉMARRAGE OPTIMISÉE
# ============================================================
# 1) python neon_to_supabase.py : migration Neon -> Supabase, UNE seule fois (si SUPABASE_DATABASE_URL est définie).
#    Aux redémarrages suivants il trouve le marqueur « terminé » et ne fait rien. Il ne bloque jamais le démarrage
#    (le « ; » enchaîne gunicorn même si la migration échoue : le site reste alors sur Neon).
# 2) exec gunicorn : le serveur (mêmes options qu'avant).
# workers=2, threads=4 (signalisation d appels par polling) pour économiser la mémoire
# timeout=120 pour éviter les timeouts au démarrage
# max-requests=20000 : recyclage rare (un recyclage tue les générations en cours ; le superviseur les reprend)
# max-requests-jitter=2000 pour étaler les redémarrages
CMD ["sh", "-c", "python neon_to_supabase.py; exec gunicorn --config gunicorn.conf.py --bind 0.0.0.0:5000 --workers 2 --threads 4 --timeout 120 --keep-alive 5 --max-requests 20000 --max-requests-jitter 2000 --worker-class gthread app:app"]
