FROM python:3.11-slim

WORKDIR /app

# Installer les dépendances système (gcc est nécessaire pour psycopg2-binary)
RUN apt-get update && apt-get install -y \
    gcc \
    libpq-dev \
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

# Nouveaux modules pour la gestion dynamique des paramètres et clés API
COPY api_keys_routes.py .
COPY api_keys_handlers.py .
COPY settings_routes.py .
COPY settings_handlers.py .

# Modèle SQLAlchemy pour PostgreSQL
COPY models.py .

# Templates HTML
COPY templates/ ./templates/

# Exposer le port
EXPOSE 5000

# Variables d'environnement
ENV PYTHONUNBUFFERED=1

# Commande de démarrage avec Gunicorn
CMD ["gunicorn", "--bind", "0.0.0.0:5000", "--worker-class", "gthread", "--workers", "4", "--threads", "2", "app:app"]
