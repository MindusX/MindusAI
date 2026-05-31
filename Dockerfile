FROM python:3.11-slim

WORKDIR /app

# Installer les dépendances système
RUN apt-get update && apt-get install -y \
    gcc \
    && rm -rf /var/lib/apt/lists/*

# Copier les fichiers de dépendances
COPY requirements.txt .

# Installer les dépendances Python
RUN pip install --no-cache-dir -r requirements.txt

# Copier tous les fichiers de l'application
COPY app.py .
COPY routes.py .
COPY forge_engine.py .
COPY chat_engine.py .
COPY handlers.py .
COPY email_handlers.py .
COPY email_routes.py .

# Nouveaux modules pour la gestion dynamique des paramètres et clés API
COPY api_keys_routes.py .
COPY api_keys_handlers.py .
COPY settings_routes.py .
COPY settings_handlers.py .

COPY templates/ ./templates/

# Exposer le port
EXPOSE 5000

# Variables d'environnement
ENV PYTHONUNBUFFERED=1

# Commande de démarrage
CMD ["gunicorn", "--bind", "0.0.0.0:5000", "--worker-class", "gthread", "--workers", "4", "--threads", "2", "app:app"]
