# gunicorn.conf.py
import multiprocessing
import os

# Configuration des workers
workers = 2  # Réduit le nombre de workers pour économiser la mémoire
threads = 2  # 2 threads par worker
worker_class = 'gthread'
worker_connections = 1000

# Timeout (augmenté pour permettre le démarrage)
timeout = 120
graceful_timeout = 30
keepalive = 5

# Limites de mémoire
max_requests = 1000
max_requests_jitter = 100

# Bind
bind = f"0.0.0.0:{os.environ.get('PORT', '5000')}"

# Logging
accesslog = '-'
errorlog = '-'
loglevel = 'info'

# Sécurité
limit_request_line = 4094
limit_request_fields = 100
limit_request_field_size = 8190

# Pré-chargement (désactivé pour économiser la mémoire)
preload_app = False

# Délai de démarrage
worker_tmp_dir = '/dev/shm'
