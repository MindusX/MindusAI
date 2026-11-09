# gunicorn.conf.py
import multiprocessing
import os

# Configuration des workers - OPTIMISATION: moins de workers = moins de mémoire
workers = 2
threads = 4
worker_class = 'gthread'
worker_connections = 1000

# Timeout augmenté pour éviter les timeouts au démarrage
timeout = 120
graceful_timeout = 120
keepalive = 5

# Limites de mémoire
max_requests = 20000
max_requests_jitter = 2000

# Bind
port = os.environ.get('PORT', '5000')
bind = f"0.0.0.0:{port}"

# Logging
accesslog = '-'
errorlog = '-'
loglevel = 'info'

# Sécurité
limit_request_line = 4094
limit_request_fields = 100
limit_request_field_size = 8190

# Désactiver le pré-chargement pour économiser la mémoire
preload_app = False

# Dossier temporaire pour les workers
worker_tmp_dir = '/dev/shm'


# Sécurité : le serveur Mindus devient « non dumpable » (prctl PR_SET_DUMPABLE = 0). Le code généré par l'IA est
# parfois EXÉCUTÉ pour être testé (backend_sandbox.py) : ainsi il ne peut pas lire /proc/<pid>/environ (clés, base de
# données) du serveur. Hérité par tous les workers (fork sans exec). Sans effet hors Linux.
def on_starting(server):
    try:
        import ctypes
        ctypes.CDLL(None).prctl(4, 0, 0, 0, 0)
    except Exception:
        pass
