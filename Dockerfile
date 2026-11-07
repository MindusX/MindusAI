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
    --no-install-recommends \
    && rm -rf /var/lib/apt/lists/*

# Copier les fichiers de dépendances
COPY requirements.txt .

# Installer les dépendances Python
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
# COPIER TOUS LES FICHIERS DE L'APPLICATION
# ============================================================

# Fichiers principaux
COPY app.py .
COPY routes.py .
COPY handlers.py .
COPY models.py .
COPY models_core.py .
COPY models_api.py .
COPY models_social.py .
COPY models_jobs.py .
COPY migrations.py .
COPY git_tokens.py .
COPY deploy_site_routes.py .
COPY forge_credits.py .
COPY forge_jobs.py .
COPY forge_supervisor.py .
COPY forge_autofix.py .
COPY git_providers.py .
COPY ai_model_settings.py .
COPY request_planner.py .


# Tests de bout en bout, yeux de l'IA et modification des dépôts existants
COPY forge_edit_core.py .
COPY forge_verifier.py .
COPY repo_editor.py .

# Hébergement des sites générés (nom réservé, Render, surveillance)
COPY models_hosting.py .
COPY hosting_providers.py .
COPY hosting_service.py .
COPY hosting_routes.py .
COPY hosting_intent.py .
COPY hosting_monitor.py .
COPY site_design_rules.py .
COPY site_editor.py .
COPY site_editor_prompts.py .


# Moteurs
COPY forge_engine.py .
COPY forge_routes.py .
COPY chat_engine.py .
COPY generation_handlers.py .
COPY direct_messages_handlers.py .
COPY direct_messages_routes.py .
COPY call_handlers.py .
COPY call_routes.py .
COPY profile_routes.py .
COPY profile_handlers.py .
COPY license_handlers.py .
COPY job_handlers.py .
COPY jobs_routes.py .
COPY sso_routes.py .
COPY prompts_deploy.py .
COPY chat_tools.py .
COPY chat_tools_handlers.py .
COPY agent_engine.py .
COPY chat_stream_routes.py .
# Création de sites web depuis le chat (même système que « Deploy a website »)
COPY chat_site_builder.py .
COPY model_catalog.py .
COPY model_routes.py .
# IndpnsAI : garde le modèle Hugging Face éveillé + suivi de son état
COPY indpns_keepalive.py .
# ============================================================
# SYSTÈME DE NOTIFICATIONS (NOUVEAU)
# ============================================================
COPY notification_handlers.py .
COPY notification_routes.py .

# Paiements Stripe
COPY payments_handlers.py .
COPY payments_routes.py .

# Explore Hub
COPY explore_handlers.py .
COPY explore_routes.py .

# VIP Codes
COPY vip_routes.py .
COPY job_site_fallbacks.py .

# Administration
COPY admin_routes.py .
COPY admin_api_routes.py .

# Gestion des clés API (Providers)
COPY api_providers_handlers.py .

# Gestion des tokens personnels et API keys utilisateurs
COPY api_keys_handlers.py .
COPY api_keys_routes.py .
COPY api_public_routes.py .

# Paramètres utilisateurs
COPY settings_handlers.py .
COPY settings_routes.py .

# Email (si utilisé)
COPY email_handlers.py .
COPY email_routes.py .
COPY plugins_models.py .
COPY plugins_config.py .
COPY plugins_handlers.py .
COPY plugins_routes.py .

# Système de nommage intelligent
COPY file_namer.py .
COPY file_namer_integration.py .

# ============================================================
# 🔐 2FA - GOOGLE AUTHENTICATOR (TOTP)
# ============================================================
COPY twofa_models.py .
COPY twofa_handlers.py .
COPY twofa_routes.py .
COPY pwa_routes.py .
# Configuration Gunicorn
COPY gunicorn.conf.py .
COPY routes_translation.py .
COPY models_translation.py .
COPY translation_service.py .
COPY prewarm_translations.py .
COPY auto_translate_templates.py .
# auto_translate_templates.py
# DOSSIERS STATIQUES ET TEMPLATES
# ============================================================

# Templates HTML
COPY templates/ ./templates/

# Fichiers statiques (CSS, JS, images)
# ============================================================
# NOTE IMPORTANTE: Le fichier notifications_panel.html DOIT
# être placé dans le dossier templates/ car il est inclus
# via {% include 'notifications_panel.html' %}
# ============================================================
COPY static/ ./static/

# ============================================================
# EXPOSER LE PORT
# ============================================================
EXPOSE 5000

# ============================================================
# COMMANDE DE DÉMARRAGE OPTIMISÉE
# ============================================================
# workers=2, threads=4 (signalisation d appels par polling) pour économiser la mémoire
# timeout=120 pour éviter les timeouts au démarrage
# max-requests=20000 : recyclage rare (un recyclage tue les générations en cours ; le superviseur les reprend)
# max-requests-jitter=2000 pour étaler les redémarrages
CMD ["gunicorn", \
     "--config", "gunicorn.conf.py", \
     "--bind", "0.0.0.0:5000", \
     "--workers", "2", \
     "--threads", "4", \
     "--timeout", "120", \
     "--keep-alive", "5", \
     "--max-requests", "20000", \
     "--max-requests-jitter", "2000", \
     "--worker-class", "gthread", \
     "app:app"]
