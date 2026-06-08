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
    --no-install-recommends \
    && rm -rf /var/lib/apt/lists/*

# Copier les fichiers de dépendances
COPY requirements.txt .

# Installer les dépendances Python
RUN pip install --no-cache-dir -r requirements.txt

# Copier tous les fichiers de l'application
COPY app.py .
COPY routes.py .
COPY forge_engine.py .
COPY forge_routes.py .
COPY chat_engine.py .
COPY handlers.py .
COPY email_handlers.py .
COPY email_routes.py .
COPY file_namer.py .
COPY file_namer_integration.py .
COPY payments_handlers.py .
COPY payments_routes.py .
COPY explore_handlers.py .
COPY explore_routes.py .
COPY vip_routes.py .
COPY admin_routes.py .

# Modules pour la gestion dynamique des paramètres et clés API
COPY api_keys_routes.py .
COPY api_keys_handlers.py .
COPY settings_routes.py .
COPY settings_handlers.py .

# Modèle SQLAlchemy pour PostgreSQL
COPY models.py .

# Fichier de configuration Gunicorn
COPY gunicorn.conf.py .

# Templates HTML
COPY templates/ ./templates/

# Exposer le port
EXPOSE 5000

# OPTIMISATION: Utiliser gunicorn avec configuration réduite
# workers=2, threads=2 pour économiser la mémoire
# timeout=120 pour éviter les timeouts au démarrage
CMD ["gunicorn", "--config", "gunicorn.conf.py", "--bind", "0.0.0.0:5000", "--workers", "2", "--threads", "2", "--timeout", "120", "--worker-class", "gthread", "app:app"]
