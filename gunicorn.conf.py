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
graceful_timeout = 30
keepalive = 5

# Limites de mémoire
max_requests = 1000
max_requests_jitter = 100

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
