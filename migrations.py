"""
migrations.py - Migrations automatiques au démarrage de l'application.
✅ Ajoute les colonnes admin_status, validation_notes, validated_at, validated_by
🆕 NOUVEAU : Ajout de la table job_media et des colonnes branding pour job_offers
🆕🆕🆕 NOUVEAU : 
    - 13 nouveaux champs pour Subscription (AI Site + CV Analysis quotas)
    - Table credit_packs
    - Tables job_site_templates, job_site_presets
    - Table job_application_files
    - 11 nouveaux champs pour job_offers (AI Site + formulaire candidature)
    - Seed des 5 presets officiels
🆕🆕🆕🆕 NOUVEAU :
    - 4 colonnes de streaming sur job_site_templates
      (stream_buffer, stream_progress, chunk_count, stream_started_at)
🆕🆕🆕🆕🆕 NOUVEAU (PLUGINS) :
    - Table plugin_catalog (catalogue des plateformes externes)
    - Table user_plugin_connections (connexions user ↔ plateforme)
    - Index pour optimiser les requêtes
    - Support OAuth, API keys, PAT
🔧 CORRECTIF (20/09/2026) :
    - Seed des presets : ajout explicite de 'usage_count' pour éviter NotNullViolation
    - Rollback après chaque preset échoué pour éviter InFailedSqlTransaction
    - ALTER COLUMN SET DEFAULT 0 sur usage_count pour réparer les tables anciennes
    - Commit individuel par preset (plus granulaire, meilleure traçabilité)
🆕🆕🆕🆕🆕🆕 NOUVEAU (MODEL CATALOG — Phase 1) :
    - Colonnes is_free et tier sur api_providers
    - Colonne provider_model sur api_providers (nom technique du modèle)
    - Seed/upsert des 16 modèles du catalogue (source : model_catalog.py)
    - ALTER COLUMN SET DEFAULT sur tier pour réparer les anciennes lignes
"""

import logging
from sqlalchemy import text, inspect
from datetime import datetime, timedelta

logger = logging.getLogger(__name__)


# ============================================================
# 🆕🆕🆕 SEED : PRESETS OFFICIELS
# ============================================================
OFFICIAL_PRESETS = [
    {
        'name': 'Modern Dark',
        'slug': 'modern-dark',
        'description': 'Design sombre et moderne, parfait pour les startups tech.',
        'is_free': True,
        'preview_image_url': None,
        'preview_url': None,
        'html_template': '<div class="preset-modern-dark"><!-- Contenu injecté dynamiquement --></div>',
        'css_template': ':root { --primary: #3b82f6; --bg: #0a0a0a; }',
        'config_default': {'primary_color': '#3b82f6', 'bg_color': '#0a0a0a'}
    },
    {
        'name': 'Corporate Blue',
        'slug': 'corporate-blue',
        'description': 'Design professionnel bleu, idéal pour les entreprises.',
        'is_free': True,
        'preview_image_url': None,
        'preview_url': None,
        'html_template': '<div class="preset-corporate-blue"><!-- Contenu injecté dynamiquement --></div>',
        'css_template': ':root { --primary: #0a66c2; --bg: #ffffff; }',
        'config_default': {'primary_color': '#0a66c2', 'bg_color': '#ffffff'}
    },
    {
        'name': 'Minimal Light',
        'slug': 'minimal-light',
        'description': 'Design épuré et minimaliste, focus sur le contenu.',
        'is_free': True,
        'preview_image_url': None,
        'preview_url': None,
        'html_template': '<div class="preset-minimal-light"><!-- Contenu injecté dynamiquement --></div>',
        'css_template': ':root { --primary: #111111; --bg: #fafafa; }',
        'config_default': {'primary_color': '#111111', 'bg_color': '#fafafa'}
    },
    {
        'name': 'Creative Gradient',
        'slug': 'creative-gradient',
        'description': 'Design créatif avec dégradés colorés, pour les studios créatifs.',
        'is_free': False,  # Premium
        'preview_image_url': None,
        'preview_url': None,
        'html_template': '<div class="preset-creative-gradient"><!-- Contenu injecté dynamiquement --></div>',
        'css_template': ':root { --primary: #ec4899; --bg: linear-gradient(135deg, #667eea 0%, #764ba2 100%); }',
        'config_default': {'primary_color': '#ec4899', 'bg_color': '#667eea'}
    },
    {
        'name': 'Elegant Serif',
        'slug': 'elegant-serif',
        'description': 'Design élégant avec typographie serif, pour un look premium.',
        'is_free': False,  # Premium
        'preview_image_url': None,
        'preview_url': None,
        'html_template': '<div class="preset-elegant-serif"><!-- Contenu injecté dynamiquement --></div>',
        'css_template': ':root { --primary: #8b5a3c; --bg: #f5f0e8; font-family: Georgia, serif; }',
        'config_default': {'primary_color': '#8b5a3c', 'bg_color': '#f5f0e8'}
    }
]


# ============================================================
# 🆕🆕🆕 SEED : MODÈLES IA (source de vérité → api_providers)
# ============================================================
# ⚠️ Cette liste DOIT rester synchronisée avec model_catalog.py.
# En cas de divergence, model_catalog.py gagne (source runtime).
# Elle est dupliquée ici uniquement pour permettre le seed initial
# et le rattrapage des anciennes lignes api_providers.
# ------------------------------------------------------------------
MODELS_SEED = [
    # --- OpenAI ---
    {
        'id': 'gpt-4o-mini',
        'display_name': 'GPT-4o mini',
        'provider': 'openai',
        'provider_model': 'gpt-4o-mini',
        'base_url': 'https://api.openai.com/v1',
        'is_free': False,
        'tier': 'fast',
        'priority': 10,
    },
    {
        'id': 'gpt-4.1-mini',
        'display_name': 'GPT-4.1 mini',
        'provider': 'openai',
        'provider_model': 'gpt-4.1-mini',
        'base_url': 'https://api.openai.com/v1',
        'is_free': False,
        'tier': 'fast',
        'priority': 11,
    },
    {
        'id': 'gpt-4o',
        'display_name': 'GPT-4o',
        'provider': 'openai',
        'provider_model': 'gpt-4o',
        'base_url': 'https://api.openai.com/v1',
        'is_free': False,
        'tier': 'versatile',
        'priority': 20,
    },
    {
        'id': 'gpt-4.1',
        'display_name': 'GPT-4.1',
        'provider': 'openai',
        'provider_model': 'gpt-4.1',
        'base_url': 'https://api.openai.com/v1',
        'is_free': False,
        'tier': 'versatile',
        'priority': 21,
    },
    {
        'id': 'o1-preview',
        'display_name': 'o1-preview',
        'provider': 'openai',
        'provider_model': 'o1-preview',
        'base_url': 'https://api.openai.com/v1',
        'is_free': False,
        'tier': 'powerful',
        'priority': 40,
    },
    # --- Anthropic ---
    {
        'id': 'claude-haiku-4.5',
        'display_name': 'Claude Haiku 4.5',
        'provider': 'anthropic',
        'provider_model': 'claude-haiku-4-5',
        'base_url': 'https://api.anthropic.com/v1',
        'is_free': False,
        'tier': 'fast',
        'priority': 12,
    },
    {
        'id': 'claude-sonnet-4.5',
        'display_name': 'Claude Sonnet 4.5',
        'provider': 'anthropic',
        'provider_model': 'claude-sonnet-4-5',
        'base_url': 'https://api.anthropic.com/v1',
        'is_free': False,
        'tier': 'versatile',
        'priority': 22,
    },
    {
        'id': 'claude-opus-4.1',
        'display_name': 'Claude Opus 4.1',
        'provider': 'anthropic',
        'provider_model': 'claude-opus-4-1',
        'base_url': 'https://api.anthropic.com/v1',
        'is_free': False,
        'tier': 'powerful',
        'priority': 41,
    },
    # --- OpenRouter (Gemini) ---
    {
        'id': 'gemini-2.5-flash',
        'display_name': 'Gemini 2.5 Flash',
        'provider': 'openrouter',
        'provider_model': 'google/gemini-2.5-flash',
        'base_url': 'https://openrouter.ai/api/v1',
        'is_free': False,
        'tier': 'fast',
        'priority': 13,
    },
    {
        'id': 'gemini-2.5-pro',
        'display_name': 'Gemini 2.5 Pro',
        'provider': 'openrouter',
        'provider_model': 'google/gemini-2.5-pro',
        'base_url': 'https://openrouter.ai/api/v1',
        'is_free': False,
        'tier': 'versatile',
        'priority': 23,
    },
    # --- Groq (gratuits) ---
    {
        'id': 'free-llama-3.3-70b',
        'display_name': 'Llama 3.3 70B (Free)',
        'provider': 'groq',
        'provider_model': 'llama-3.3-70b-versatile',
        'base_url': 'https://api.groq.com/openai/v1',
        'is_free': True,
        'tier': 'free',
        'priority': 100,
    },
    {
        'id': 'free-mixtral-8x7b',
        'display_name': 'Mixtral 8x7B (Free)',
        'provider': 'groq',
        'provider_model': 'mixtral-8x7b-32768',
        'base_url': 'https://api.groq.com/openai/v1',
        'is_free': True,
        'tier': 'free',
        'priority': 101,
    },
    {
        'id': 'free-gemma-2-9b',
        'display_name': 'Gemma 2 9B (Free)',
        'provider': 'groq',
        'provider_model': 'gemma2-9b-it',
        'base_url': 'https://api.groq.com/openai/v1',
        'is_free': True,
        'tier': 'free',
        'priority': 102,
    },
    {
        'id': 'free-qwen-2.5-coder-32b',
        'display_name': 'Qwen 2.5 Coder 32B (Free)',
        'provider': 'groq',
        'provider_model': 'qwen-2.5-coder-32b-instruct',
        'base_url': 'https://api.groq.com/openai/v1',
        'is_free': True,
        'tier': 'free',
        'priority': 103,
    },
    # --- DeepSeek (gratuit) ---
    {
        'id': 'free-deepseek-chat',
        'display_name': 'DeepSeek Chat (Free)',
        'provider': 'deepseek',
        'provider_model': 'deepseek-chat',
        'base_url': 'https://api.deepseek.com/v1',
        'is_free': True,
        'tier': 'free',
        'priority': 104,
    },
]


def run_migrations(db):
    """
    Exécute les migrations automatiques au démarrage.
    Idempotente : peut être appelée à chaque redémarrage sans risque.
    """
    try:
        inspector = inspect(db.engine)
        tables = inspector.get_table_names()
        
        logger.info("=" * 60)
        logger.info("🔄 DÉMARRAGE DES MIGRATIONS AUTOMATIQUES")
        logger.info("=" * 60)
        
        # ============================================================
        # MIGRATION: Table licenses
        # ============================================================
        if 'licenses' not in tables:
            logger.info("🔄 Migration: Création de la table 'licenses'...")
            db.session.execute(text("""
                CREATE TABLE IF NOT EXISTS licenses (
                    id SERIAL PRIMARY KEY,
                    code VARCHAR(50) UNIQUE NOT NULL,
                    user_id INTEGER REFERENCES users(id) ON DELETE SET NULL,
                    status VARCHAR(20) DEFAULT 'unused',
                    assigned_plan VARCHAR(50),
                    created_at TIMESTAMP DEFAULT NOW(),
                    used_at TIMESTAMP
                );
                CREATE INDEX IF NOT EXISTS idx_license_code ON licenses(code);
                CREATE INDEX IF NOT EXISTS idx_license_user ON licenses(user_id);
                CREATE INDEX IF NOT EXISTS idx_license_status ON licenses(status);
                CREATE INDEX IF NOT EXISTS idx_license_created ON licenses(created_at);
            """))
            db.session.commit()
            logger.info("✅ Table 'licenses' créée")
        else:
            logger.info("✅ Table 'licenses' déjà présente")
        
        # ============================================================
        # MIGRATION: Table job_offers (avec colonnes admin + branding + AI Site)
        # ============================================================
        if 'job_offers' not in tables:
            logger.info("🔄 Migration: Création de la table 'job_offers'...")
            db.session.execute(text("""
                CREATE TABLE IF NOT EXISTS job_offers (
                    id SERIAL PRIMARY KEY,
                    user_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
                    title VARCHAR(255) NOT NULL,
                    company_name VARCHAR(255) NOT NULL,
                    company_logo_url TEXT,
                    location VARCHAR(255) NOT NULL,
                    work_model VARCHAR(50) NOT NULL DEFAULT 'On-site',
                    job_type VARCHAR(50) NOT NULL DEFAULT 'Full-time',
                    description TEXT NOT NULL,
                    responsibilities JSONB,
                    requirements JSONB,
                    benefits JSONB,
                    salary_min NUMERIC(10,2),
                    salary_max NUMERIC(10,2),
                    salary_currency VARCHAR(10) DEFAULT 'USD',
                    salary_visible BOOLEAN DEFAULT TRUE,
                    is_active BOOLEAN DEFAULT TRUE,
                    is_premium BOOLEAN DEFAULT FALSE,
                    views_count INTEGER DEFAULT 0,
                    applications_count INTEGER DEFAULT 0,
                    admin_status VARCHAR(20) DEFAULT 'pending',
                    validation_notes TEXT,
                    validated_at TIMESTAMP,
                    validated_by INTEGER REFERENCES users(id) ON DELETE SET NULL,
                    brand_color VARCHAR(20) DEFAULT '#0a66c2',
                    brand_secondary_color VARCHAR(20) DEFAULT '#f3f4f6',
                    company_tagline VARCHAR(255),
                    company_website VARCHAR(255),
                    company_size VARCHAR(50),
                    company_founded INTEGER,
                    company_industry VARCHAR(100),
                    about_company TEXT,
                    team_members JSONB,
                    culture_values JSONB,
                    faq JSONB,
                    video_url TEXT,
                    show_company_info BOOLEAN DEFAULT TRUE,
                    show_team BOOLEAN DEFAULT FALSE,
                    show_gallery BOOLEAN DEFAULT FALSE,
                    show_video BOOLEAN DEFAULT FALSE,
                    show_faq BOOLEAN DEFAULT FALSE,
                    custom_css TEXT,
                    ai_site_template_id INTEGER,
                    ai_site_enabled BOOLEAN NOT NULL DEFAULT FALSE,
                    ai_site_preset VARCHAR(50),
                    require_cv BOOLEAN NOT NULL DEFAULT FALSE,
                    require_cover_letter BOOLEAN NOT NULL DEFAULT FALSE,
                    require_portfolio BOOLEAN NOT NULL DEFAULT FALSE,
                    require_linkedin BOOLEAN NOT NULL DEFAULT FALSE,
                    require_github BOOLEAN NOT NULL DEFAULT FALSE,
                    custom_questions JSONB,
                    accepted_file_types JSONB,
                    max_file_size_mb INTEGER NOT NULL DEFAULT 5,
                    created_at TIMESTAMP DEFAULT NOW(),
                    updated_at TIMESTAMP DEFAULT NOW(),
                    expiry_date TIMESTAMP
                );
                CREATE INDEX IF NOT EXISTS idx_job_title ON job_offers(title);
                CREATE INDEX IF NOT EXISTS idx_job_location ON job_offers(location);
                CREATE INDEX IF NOT EXISTS idx_job_company ON job_offers(company_name);
                CREATE INDEX IF NOT EXISTS idx_job_is_active ON job_offers(is_active);
                CREATE INDEX IF NOT EXISTS idx_job_created_at ON job_offers(created_at);
                CREATE INDEX IF NOT EXISTS idx_job_user ON job_offers(user_id);
                CREATE INDEX IF NOT EXISTS idx_job_admin_status ON job_offers(admin_status);
                CREATE INDEX IF NOT EXISTS idx_job_ai_site_enabled ON job_offers(ai_site_enabled);
            """))
            db.session.commit()
            logger.info("✅ Table 'job_offers' créée (avec colonnes admin + branding + AI Site)")
        else:
            # Ajouter les colonnes manquantes
            logger.info("🔄 Vérification des colonnes de 'job_offers'...")
            columns = [col['name'] for col in inspector.get_columns('job_offers')]
            
            # Colonnes admin
            if 'admin_status' not in columns:
                logger.info("   ➕ Ajout de 'admin_status'...")
                db.session.execute(text("ALTER TABLE job_offers ADD COLUMN admin_status VARCHAR(20) DEFAULT 'pending';"))
                db.session.commit()
                db.session.execute(text("UPDATE job_offers SET admin_status = 'validated' WHERE admin_status IS NULL;"))
                db.session.commit()
                logger.info("   ✅ 'admin_status' ajoutée + offres existantes marquées 'validated'")
            
            if 'validation_notes' not in columns:
                logger.info("   ➕ Ajout de 'validation_notes'...")
                db.session.execute(text("ALTER TABLE job_offers ADD COLUMN validation_notes TEXT;"))
                db.session.commit()
                logger.info("   ✅ 'validation_notes' ajoutée")
            
            if 'validated_at' not in columns:
                logger.info("   ➕ Ajout de 'validated_at'...")
                db.session.execute(text("ALTER TABLE job_offers ADD COLUMN validated_at TIMESTAMP;"))
                db.session.commit()
                logger.info("   ✅ 'validated_at' ajoutée")
            
            if 'validated_by' not in columns:
                logger.info("   ➕ Ajout de 'validated_by'...")
                db.session.execute(text("ALTER TABLE job_offers ADD COLUMN validated_by INTEGER REFERENCES users(id) ON DELETE SET NULL;"))
                db.session.commit()
                logger.info("   ✅ 'validated_by' ajoutée")
            
            # Colonnes branding
            branding_columns = {
                'brand_color': "VARCHAR(20) DEFAULT '#0a66c2'",
                'brand_secondary_color': "VARCHAR(20) DEFAULT '#f3f4f6'",
                'company_tagline': "VARCHAR(255)",
                'company_website': "VARCHAR(255)",
                'company_size': "VARCHAR(50)",
                'company_founded': "INTEGER",
                'company_industry': "VARCHAR(100)",
                'about_company': "TEXT",
                'team_members': "JSONB",
                'culture_values': "JSONB",
                'faq': "JSONB",
                'video_url': "TEXT",
                'show_company_info': "BOOLEAN DEFAULT TRUE",
                'show_team': "BOOLEAN DEFAULT FALSE",
                'show_gallery': "BOOLEAN DEFAULT FALSE",
                'show_video': "BOOLEAN DEFAULT FALSE",
                'show_faq': "BOOLEAN DEFAULT FALSE",
                'custom_css': "TEXT"
            }
            
            for col_name, col_type in branding_columns.items():
                if col_name not in columns:
                    logger.info(f"   ➕ Ajout de '{col_name}'...")
                    db.session.execute(text(f"ALTER TABLE job_offers ADD COLUMN {col_name} {col_type};"))
                    db.session.commit()
                    logger.info(f"   ✅ '{col_name}' ajoutée")
            
            # ============================================================
            # 🆕🆕🆕 NOUVELLES COLONNES : AI SITE GENERATOR
            # ============================================================
            ai_site_columns = {
                'ai_site_template_id': "INTEGER",
                'ai_site_enabled': "BOOLEAN NOT NULL DEFAULT FALSE",
                'ai_site_preset': "VARCHAR(50)"
            }
            
            for col_name, col_type in ai_site_columns.items():
                if col_name not in columns:
                    logger.info(f"   ➕ Ajout de '{col_name}' (AI Site)...")
                    db.session.execute(text(f"ALTER TABLE job_offers ADD COLUMN {col_name} {col_type};"))
                    db.session.commit()
                    logger.info(f"   ✅ '{col_name}' ajoutée")
            
            # ============================================================
            # 🆕🆕🆕 NOUVELLES COLONNES : FORMULAIRE DE CANDIDATURE ENRICHI
            # ============================================================
            application_form_columns = {
                'require_cv': "BOOLEAN NOT NULL DEFAULT FALSE",
                'require_cover_letter': "BOOLEAN NOT NULL DEFAULT FALSE",
                'require_portfolio': "BOOLEAN NOT NULL DEFAULT FALSE",
                'require_linkedin': "BOOLEAN NOT NULL DEFAULT FALSE",
                'require_github': "BOOLEAN NOT NULL DEFAULT FALSE",
                'custom_questions': "JSONB",
                'accepted_file_types': "JSONB",
                'max_file_size_mb': "INTEGER NOT NULL DEFAULT 5"
            }
            
            for col_name, col_type in application_form_columns.items():
                if col_name not in columns:
                    logger.info(f"   ➕ Ajout de '{col_name}' (Formulaire)...")
                    db.session.execute(text(f"ALTER TABLE job_offers ADD COLUMN {col_name} {col_type};"))
                    db.session.commit()
                    logger.info(f"   ✅ '{col_name}' ajoutée")
            
            db.session.execute(text("CREATE INDEX IF NOT EXISTS idx_job_admin_status ON job_offers(admin_status);"))
            db.session.execute(text("CREATE INDEX IF NOT EXISTS idx_job_ai_site_enabled ON job_offers(ai_site_enabled);"))
            db.session.commit()
            logger.info("   ✅ Index 'idx_job_admin_status' et 'idx_job_ai_site_enabled' vérifiés")
        
        # ============================================================
        # MIGRATION: Table job_applications
        # ============================================================
        if 'job_applications' not in tables:
            logger.info("🔄 Migration: Création de la table 'job_applications'...")
            db.session.execute(text("""
                CREATE TABLE IF NOT EXISTS job_applications (
                    id SERIAL PRIMARY KEY,
                    job_offer_id INTEGER NOT NULL REFERENCES job_offers(id) ON DELETE CASCADE,
                    user_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
                    cover_letter TEXT,
                    status VARCHAR(50) DEFAULT 'pending',
                    recruiter_notes TEXT,
                    custom_answers JSONB,
                    ai_global_score INTEGER,
                    ai_global_summary TEXT,
                    applied_at TIMESTAMP DEFAULT NOW(),
                    updated_at TIMESTAMP DEFAULT NOW(),
                    UNIQUE(user_id, job_offer_id)
                );
                CREATE INDEX IF NOT EXISTS idx_application_job ON job_applications(job_offer_id);
                CREATE INDEX IF NOT EXISTS idx_application_user ON job_applications(user_id);
                CREATE INDEX IF NOT EXISTS idx_application_status ON job_applications(status);
                CREATE INDEX IF NOT EXISTS idx_application_applied_at ON job_applications(applied_at);
            """))
            db.session.commit()
            logger.info("✅ Table 'job_applications' créée")
        else:
            # Ajouter les colonnes AI manquantes
            columns = [col['name'] for col in inspector.get_columns('job_applications')]
            
            application_ai_columns = {
                'custom_answers': "JSONB",
                'ai_global_score': "INTEGER",
                'ai_global_summary': "TEXT"
            }
            
            for col_name, col_type in application_ai_columns.items():
                if col_name not in columns:
                    logger.info(f"   ➕ Ajout de '{col_name}' à job_applications...")
                    db.session.execute(text(f"ALTER TABLE job_applications ADD COLUMN {col_name} {col_type};"))
                    db.session.commit()
                    logger.info(f"   ✅ '{col_name}' ajoutée")
            
            logger.info("✅ Table 'job_applications' vérifiée")
        
        # ============================================================
        # 🆕🆕🆕 MIGRATION: Table job_media
        # ============================================================
        if 'job_media' not in tables:
            logger.info("🔄 Migration: Création de la table 'job_media'...")
            db.session.execute(text("""
                CREATE TABLE IF NOT EXISTS job_media (
                    id SERIAL PRIMARY KEY,
                    job_offer_id INTEGER NOT NULL REFERENCES job_offers(id) ON DELETE CASCADE,
                    media_type VARCHAR(50) NOT NULL,
                    image_data BYTEA,
                    image_mime_type VARCHAR(50),
                    external_url TEXT,
                    caption VARCHAR(255),
                    alt_text VARCHAR(255),
                    display_order INTEGER DEFAULT 0,
                    video_url TEXT,
                    video_thumbnail_url TEXT,
                    file_size INTEGER,
                    created_at TIMESTAMP DEFAULT NOW()
                );
                CREATE INDEX IF NOT EXISTS idx_job_media_job ON job_media(job_offer_id);
                CREATE INDEX IF NOT EXISTS idx_job_media_type ON job_media(media_type);
                CREATE INDEX IF NOT EXISTS idx_job_media_order ON job_media(display_order);
            """))
            db.session.commit()
            logger.info("✅ Table 'job_media' créée avec succès")
        else:
            logger.info("✅ Table 'job_media' déjà présente")
        
        # ============================================================
        # 🆕🆕🆕 MIGRATION: Table job_site_templates (AI SITE GENERATOR)
        # ============================================================
        if 'job_site_templates' not in tables:
            logger.info("🔄 Migration: Création de la table 'job_site_templates'...")
            db.session.execute(text("""
                CREATE TABLE IF NOT EXISTS job_site_templates (
                    id SERIAL PRIMARY KEY,
                    job_offer_id INTEGER NOT NULL REFERENCES job_offers(id) ON DELETE CASCADE,
                    user_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
                    user_prompt TEXT,
                    generated_html TEXT,
                    generated_css TEXT,
                    generated_config JSONB,
                    generation_status VARCHAR(50) NOT NULL DEFAULT 'pending',
                    generation_level VARCHAR(20) NOT NULL DEFAULT 'fast',
                    ai_model_used VARCHAR(100),
                    tokens_consumed INTEGER,
                    generation_time_ms INTEGER,
                    error_message TEXT,
                    is_customized BOOLEAN NOT NULL DEFAULT FALSE,
                    customization_count INTEGER NOT NULL DEFAULT 0,
                    version INTEGER NOT NULL DEFAULT 1,
                    parent_template_id INTEGER REFERENCES job_site_templates(id) ON DELETE SET NULL,
                    user_rating INTEGER,
                    stream_buffer TEXT DEFAULT '',
                    stream_progress INTEGER NOT NULL DEFAULT 0,
                    chunk_count INTEGER NOT NULL DEFAULT 0,
                    stream_started_at TIMESTAMP,
                    created_at TIMESTAMP DEFAULT NOW(),
                    updated_at TIMESTAMP DEFAULT NOW()
                );
                CREATE INDEX IF NOT EXISTS idx_site_template_job ON job_site_templates(job_offer_id);
                CREATE INDEX IF NOT EXISTS idx_site_template_user ON job_site_templates(user_id);
                CREATE INDEX IF NOT EXISTS idx_site_template_status ON job_site_templates(generation_status);
                CREATE INDEX IF NOT EXISTS idx_site_template_created ON job_site_templates(created_at);
                CREATE INDEX IF NOT EXISTS idx_site_template_parent ON job_site_templates(parent_template_id);
            """))
            db.session.commit()
            logger.info("✅ Table 'job_site_templates' créée avec succès (avec colonnes streaming)")
        else:
            # 🆕🆕🆕🆕 AJOUTER LES 4 COLONNES DE STREAMING SI MANQUANTES
            logger.info("🔄 Vérification des colonnes de 'job_site_templates'...")
            columns = [col['name'] for col in inspector.get_columns('job_site_templates')]
            
            streaming_columns = {
                'stream_buffer': "TEXT DEFAULT ''",
                'stream_progress': "INTEGER NOT NULL DEFAULT 0",
                'chunk_count': "INTEGER NOT NULL DEFAULT 0",
                'stream_started_at': "TIMESTAMP",
            }
            
            for col_name, col_type in streaming_columns.items():
                if col_name not in columns:
                    logger.info(f"   ➕ Ajout de '{col_name}' (streaming)...")
                    db.session.execute(text(
                        f"ALTER TABLE job_site_templates ADD COLUMN {col_name} {col_type};"
                    ))
                    db.session.commit()
                    logger.info(f"   ✅ '{col_name}' ajoutée")
                else:
                    logger.info(f"   ✅ '{col_name}' déjà présente")
        
        # ============================================================
        # 🆕🆕🆕 MIGRATION: Table job_site_presets
        # ============================================================
        if 'job_site_presets' not in tables:
            logger.info("🔄 Migration: Création de la table 'job_site_presets'...")
            db.session.execute(text("""
                CREATE TABLE IF NOT EXISTS job_site_presets (
                    id SERIAL PRIMARY KEY,
                    name VARCHAR(100) NOT NULL,
                    slug VARCHAR(50) NOT NULL UNIQUE,
                    description TEXT,
                    preview_image_url TEXT,
                    preview_url TEXT,
                    html_template TEXT NOT NULL,
                    css_template TEXT NOT NULL,
                    config_default JSONB,
                    is_free BOOLEAN NOT NULL DEFAULT TRUE,
                    is_official BOOLEAN NOT NULL DEFAULT TRUE,
                    usage_count INTEGER NOT NULL DEFAULT 0,
                    created_at TIMESTAMP DEFAULT NOW()
                );
                CREATE INDEX IF NOT EXISTS idx_preset_slug ON job_site_presets(slug);
                CREATE INDEX IF NOT EXISTS idx_preset_free ON job_site_presets(is_free);
                CREATE INDEX IF NOT EXISTS idx_preset_official ON job_site_presets(is_official);
                CREATE INDEX IF NOT EXISTS idx_preset_usage ON job_site_presets(usage_count);
            """))
            db.session.commit()
            logger.info("✅ Table 'job_site_presets' créée avec succès")
        else:
            logger.info("✅ Table 'job_site_presets' déjà présente")
        
        # ============================================================
        # 🆕🆕🆕 SEED: Insertion des 5 presets officiels
        # ============================================================
        # 🔧 CORRECTIF (20/09/2026) :
        # - Ajout explicite de 'usage_count' pour éviter NotNullViolation
        # - Rollback après chaque preset échoué pour éviter InFailedSqlTransaction
        # - ALTER COLUMN SET DEFAULT 0 sur usage_count pour réparer les tables anciennes
        # - Commit individuel par preset
        # ============================================================
        logger.info("=" * 60)
        logger.info("🔄 Seed: Insertion des presets officiels")
        logger.info("=" * 60)
        
        import json as json_module
        
        # Étape A : S'assurer que le DEFAULT 0 existe sur usage_count
        # (au cas où la table aurait été créée par une ancienne version sans DEFAULT)
        try:
            logger.info("   🔧 Vérification du DEFAULT sur usage_count...")
            db.session.execute(text("""
                ALTER TABLE job_site_presets 
                ALTER COLUMN usage_count SET DEFAULT 0
            """))
            db.session.commit()
            logger.info("   ✅ DEFAULT 0 appliqué sur usage_count")
        except Exception as alter_err:
            logger.warning(f"   ⚠️ Impossible d'appliquer le DEFAULT (peut-être déjà présent): {alter_err}")
            try:
                db.session.rollback()
            except Exception:
                pass
        
        # Étape B : Insérer chaque preset avec usage_count explicite
        presets_inserted = 0
        presets_skipped = 0
        presets_failed = 0
        
        for preset in OFFICIAL_PRESETS:
            try:
                result = db.session.execute(text("""
                    INSERT INTO job_site_presets 
                        (name, slug, description, preview_image_url, preview_url,
                         html_template, css_template, config_default, 
                         is_free, is_official, usage_count)
                    VALUES 
                        (:name, :slug, :description, :preview_image_url, :preview_url,
                         :html_template, :css_template, :config_default, 
                         :is_free, :is_official, :usage_count)
                    ON CONFLICT (slug) DO NOTHING
                """), {
                    'name': preset['name'],
                    'slug': preset['slug'],
                    'description': preset['description'],
                    'preview_image_url': preset['preview_image_url'],
                    'preview_url': preset['preview_url'],
                    'html_template': preset['html_template'],
                    'css_template': preset['css_template'],
                    'config_default': json_module.dumps(preset['config_default']),
                    'is_free': preset['is_free'],
                    'is_official': True,
                    'usage_count': 0,  # ✅ AJOUTÉ : explicite pour éviter NotNullViolation
                })
                
                # rowcount = 1 si inséré, 0 si conflit ignoré
                if result.rowcount > 0:
                    presets_inserted += 1
                    logger.info(f"   ✅ Preset inséré: {preset['slug']}")
                else:
                    presets_skipped += 1
                    logger.debug(f"   ℹ️ Preset déjà présent: {preset['slug']}")
                
                # ✅ Commit individuel après chaque preset
                db.session.commit()
                
            except Exception as e:
                presets_failed += 1
                logger.warning(f"   ⚠️ Erreur insertion preset {preset['slug']}: {e}")
                # ✅ CRUCIAL : rollback pour ne pas bloquer la transaction suivante
                try:
                    db.session.rollback()
                except Exception:
                    pass
                continue
        
        logger.info(f"✅ Presets: {presets_inserted} insérés, {presets_skipped} déjà présents, {presets_failed} échoués")
        logger.info("=" * 60)
        
        # ============================================================
        # 🆕🆕🆕 MIGRATION: Table job_application_files
        # ============================================================
        if 'job_application_files' not in tables:
            logger.info("🔄 Migration: Création de la table 'job_application_files'...")
            db.session.execute(text("""
                CREATE TABLE IF NOT EXISTS job_application_files (
                    id SERIAL PRIMARY KEY,
                    job_application_id INTEGER NOT NULL REFERENCES job_applications(id) ON DELETE CASCADE,
                    file_type VARCHAR(50) NOT NULL,
                    file_name VARCHAR(255) NOT NULL,
                    file_data BYTEA,
                    file_mime_type VARCHAR(100),
                    file_size INTEGER,
                    extracted_text TEXT,
                    ai_score INTEGER,
                    ai_matched_skills JSONB,
                    ai_missing_skills JSONB,
                    ai_summary TEXT,
                    ai_analyzed_at TIMESTAMP,
                    uploaded_at TIMESTAMP DEFAULT NOW()
                );
                CREATE INDEX IF NOT EXISTS idx_app_file_application ON job_application_files(job_application_id);
                CREATE INDEX IF NOT EXISTS idx_app_file_type ON job_application_files(file_type);
                CREATE INDEX IF NOT EXISTS idx_app_file_uploaded ON job_application_files(uploaded_at);
            """))
            db.session.commit()
            logger.info("✅ Table 'job_application_files' créée avec succès")
        else:
            logger.info("✅ Table 'job_application_files' déjà présente")
        
        # ============================================================
        # MIGRATIONS USERS
        # ============================================================
        if 'users' in tables:
            columns = [col['name'] for col in inspector.get_columns('users')]
            
            if 'preferred_generation_level' not in columns:
                logger.info("🔄 Ajout de 'preferred_generation_level' à users...")
                db.session.execute(text("ALTER TABLE users ADD COLUMN preferred_generation_level VARCHAR(20) DEFAULT 'fast';"))
                db.session.commit()
                logger.info("✅ 'preferred_generation_level' ajoutée")
            
            if 'avatar_data' not in columns:
                logger.info("🔄 Ajout de 'avatar_data' à users...")
                db.session.execute(text("ALTER TABLE users ADD COLUMN avatar_data BYTEA;"))
                db.session.commit()
                logger.info("✅ 'avatar_data' ajoutée")
            
            if 'avatar_mime_type' not in columns:
                logger.info("🔄 Ajout de 'avatar_mime_type' à users...")
                db.session.execute(text("ALTER TABLE users ADD COLUMN avatar_mime_type VARCHAR(50);"))
                db.session.commit()
                logger.info("✅ 'avatar_mime_type' ajoutée")

            # --- Inscription par e-mail + mot de passe ---
            for col, ddl in (
                ('password_hash', "VARCHAR(255)"),
                ('first_name', "VARCHAR(100)"),
                ('last_name', "VARCHAR(100)"),
                ('email_verified', "BOOLEAN NOT NULL DEFAULT TRUE"),
                ('failed_login_count', "INTEGER NOT NULL DEFAULT 0"),
                ('locked_until', "TIMESTAMP"),
            ):
                if col not in columns:
                    logger.info(f"🔄 Ajout de '{col}' à users...")
                    db.session.execute(text(f"ALTER TABLE users ADD COLUMN {col} {ddl};"))
                    db.session.commit()
                    logger.info(f"✅ '{col}' ajoutée")
            # Une seule inscription par adresse e-mail (comptes e-mail uniquement ; les comptes OAuth ne sont pas concernés)
            try:
                db.session.execute(text(
                    "CREATE UNIQUE INDEX IF NOT EXISTS uq_users_email_platform ON users (lower(email)) WHERE platform = 'email';"))
                db.session.commit()
            except Exception as idx_err:
                db.session.rollback()
                logger.warning(f"⚠️ Index unique e-mail non créé : {idx_err}")
        
        # ============================================================
        # MIGRATIONS USER_PROFILES
        # ============================================================
        if 'user_profiles' in tables:
            columns = [col['name'] for col in inspector.get_columns('user_profiles')]
            
            if 'cover_data' not in columns:
                logger.info("🔄 Ajout de 'cover_data' à user_profiles...")
                db.session.execute(text("ALTER TABLE user_profiles ADD COLUMN cover_data BYTEA;"))
                db.session.commit()
                logger.info("✅ 'cover_data' ajoutée")
            
            if 'cover_mime_type' not in columns:
                logger.info("🔄 Ajout de 'cover_mime_type' à user_profiles...")
                db.session.execute(text("ALTER TABLE user_profiles ADD COLUMN cover_mime_type VARCHAR(50);"))
                db.session.commit()
                logger.info("✅ 'cover_mime_type' ajoutée")
        
        # ============================================================
        # 🆕 MIGRATION: PROFIL AVANCÉ (style Facebook / LinkedIn)
        # ============================================================
        # - nouvelles colonnes de user_profiles (infos pro, contact, versions d'images)
        # - nouvelles colonnes de user_experiences (lieu, type de contrat)
        # - nouvelles tables : certifications, langues, distinctions, projets,
        #   liens, abonnés, vues de profil (définies dans profile_pro_models.py)
        # Bloc isolé : une erreur ici n'empêche pas les migrations suivantes.
        # ============================================================
        try:
            fresh = inspect(db.engine)
            fresh_tables = fresh.get_table_names()

            pro_columns = {
                'user_profiles': {
                    'pronouns': "VARCHAR(50)",
                    'category': "VARCHAR(120)",
                    'industry': "VARCHAR(120)",
                    'address': "VARCHAR(255)",
                    'contact_email': "VARCHAR(255)",
                    'whatsapp': "VARCHAR(50)",
                    'birthday': "DATE",
                    'show_birthday': "BOOLEAN DEFAULT FALSE",
                    'open_to_work': "BOOLEAN DEFAULT FALSE",
                    'open_to_work_titles': "VARCHAR(255)",
                    'open_to_work_details': "VARCHAR(255)",
                    'hiring': "BOOLEAN DEFAULT FALSE",
                    'cover_position_y': "INTEGER DEFAULT 50",
                    'avatar_updated_at': "TIMESTAMP",
                    'cover_updated_at': "TIMESTAMP",
                },
                'user_experiences': {
                    'location': "VARCHAR(255)",
                    'employment_type': "VARCHAR(50)",
                },
            }
            for table_name, wanted in pro_columns.items():
                if table_name not in fresh_tables:
                    continue
                existing = {col['name'] for col in fresh.get_columns(table_name)}
                for col_name, col_type in wanted.items():
                    if col_name in existing:
                        continue
                    logger.info(f"🔄 Ajout de '{col_name}' à {table_name}...")
                    db.session.execute(text(
                        f"ALTER TABLE {table_name} ADD COLUMN IF NOT EXISTS {col_name} {col_type};"
                    ))
                    db.session.commit()
                    logger.info(f"✅ '{col_name}' ajoutée à {table_name}")

            from profile_pro_models import PRO_TABLE_MODELS
            for model in PRO_TABLE_MODELS:
                if model.__tablename__ not in fresh_tables:
                    logger.info(f"🔄 Création de la table '{model.__tablename__}'...")
                    model.__table__.create(bind=db.engine, checkfirst=True)
                    logger.info(f"✅ Table '{model.__tablename__}' créée")
            logger.info("✅ Profil avancé : colonnes et tables vérifiées")
        except Exception as pro_err:
            db.session.rollback()
            logger.error(f"❌ Migration profil avancé : {pro_err}")

        # ============================================================
        # 🆕🆕🆕 MIGRATION: Table subscriptions (13 nouveaux champs)
        # ============================================================
        if 'subscriptions' in tables:
            logger.info("🔄 Vérification des colonnes de 'subscriptions'...")
            columns = [col['name'] for col in inspector.get_columns('subscriptions')]
            
            # Champs AI Site Generator
            ai_site_subscription_columns = {
                'ai_site_generations_monthly': "INTEGER NOT NULL DEFAULT 0",
                'ai_site_generations_used': "INTEGER NOT NULL DEFAULT 0",
                'ai_site_generations_reset_at': "TIMESTAMP",
                'ai_site_generations_lifetime': "INTEGER NOT NULL DEFAULT 0",
                'ai_site_generations_bonus': "INTEGER NOT NULL DEFAULT 0"
            }
            
            for col_name, col_type in ai_site_subscription_columns.items():
                if col_name not in columns:
                    logger.info(f"   ➕ Ajout de '{col_name}' à subscriptions...")
                    db.session.execute(text(f"ALTER TABLE subscriptions ADD COLUMN {col_name} {col_type};"))
                    db.session.commit()
                    logger.info(f"   ✅ '{col_name}' ajoutée")
            
            # Champs CV Analysis
            cv_analysis_subscription_columns = {
                'cv_analysis_monthly': "INTEGER NOT NULL DEFAULT 0",
                'cv_analysis_used': "INTEGER NOT NULL DEFAULT 0",
                'cv_analysis_reset_at': "TIMESTAMP",
                'cv_analysis_lifetime': "INTEGER NOT NULL DEFAULT 0",
                'cv_analysis_bonus': "INTEGER NOT NULL DEFAULT 0"
            }
            
            for col_name, col_type in cv_analysis_subscription_columns.items():
                if col_name not in columns:
                    logger.info(f"   ➕ Ajout de '{col_name}' à subscriptions...")
                    db.session.execute(text(f"ALTER TABLE subscriptions ADD COLUMN {col_name} {col_type};"))
                    db.session.commit()
                    logger.info(f"   ✅ '{col_name}' ajoutée")
            
            # Champs options débloquées
            feature_subscription_columns = {
                'remove_watermark': "BOOLEAN NOT NULL DEFAULT FALSE",
                'custom_domain_allowed': "BOOLEAN NOT NULL DEFAULT FALSE",
                'premium_templates_access': "BOOLEAN NOT NULL DEFAULT FALSE"
            }
            
            for col_name, col_type in feature_subscription_columns.items():
                if col_name not in columns:
                    logger.info(f"   ➕ Ajout de '{col_name}' à subscriptions...")
                    db.session.execute(text(f"ALTER TABLE subscriptions ADD COLUMN {col_name} {col_type};"))
                    db.session.commit()
                    logger.info(f"   ✅ '{col_name}' ajoutée")
            
            logger.info("✅ Tous les nouveaux champs de subscriptions vérifiés")
        
        # ============================================================
        # 🆕🆕🆕 MIGRATION: Table credit_packs
        # ============================================================
        if 'credit_packs' not in tables:
            logger.info("🔄 Migration: Création de la table 'credit_packs'...")
            db.session.execute(text("""
                CREATE TABLE IF NOT EXISTS credit_packs (
                    id SERIAL PRIMARY KEY,
                    user_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
                    pack_type VARCHAR(50) NOT NULL,
                    pack_category VARCHAR(20) NOT NULL,
                    credits_added INTEGER NOT NULL,
                    credits_consumed INTEGER NOT NULL DEFAULT 0,
                    stripe_payment_intent_id VARCHAR(255),
                    amount_paid_cents INTEGER NOT NULL DEFAULT 0,
                    currency VARCHAR(10) NOT NULL DEFAULT 'EUR',
                    is_used BOOLEAN NOT NULL DEFAULT FALSE,
                    used_at TIMESTAMP,
                    created_at TIMESTAMP DEFAULT NOW()
                );
                CREATE INDEX IF NOT EXISTS idx_credit_pack_user ON credit_packs(user_id);
                CREATE INDEX IF NOT EXISTS idx_credit_pack_category ON credit_packs(pack_category);
                CREATE INDEX IF NOT EXISTS idx_credit_pack_stripe ON credit_packs(stripe_payment_intent_id);
                CREATE INDEX IF NOT EXISTS idx_credit_pack_created ON credit_packs(created_at);
            """))
            db.session.commit()
            logger.info("✅ Table 'credit_packs' créée avec succès")
        else:
            logger.info("✅ Table 'credit_packs' déjà présente")
        
        # ============================================================
        # 🔗 MIGRATION: connexion à UNE plateforme Git par utilisateur (git_connections)
        # ============================================================
        if 'git_connections' not in tables:
            logger.info("🔄 Migration: Création de la table 'git_connections'...")
            db.session.execute(text("""
                CREATE TABLE IF NOT EXISTS git_connections (
                    id SERIAL PRIMARY KEY,
                    user_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
                    provider VARCHAR(20) NOT NULL,
                    provider_user_id VARCHAR(120) NOT NULL,
                    provider_username VARCHAR(200),
                    provider_name VARCHAR(200),
                    avatar_url VARCHAR(500),
                    access_token_enc TEXT NOT NULL,
                    refresh_token_enc TEXT,
                    expires_at TIMESTAMP,
                    scopes TEXT,
                    connected_at TIMESTAMP DEFAULT NOW(),
                    updated_at TIMESTAMP DEFAULT NOW(),
                    CONSTRAINT uq_git_connections_user UNIQUE (user_id),
                    CONSTRAINT uq_git_connections_identity UNIQUE (provider, provider_user_id)
                );
            """))
            db.session.commit()
            logger.info("✅ Table 'git_connections' créée")
        else:
            logger.info("✅ Table 'git_connections' déjà présente")

        # ============================================================
        # ✉️ MIGRATION: UNE adresse e-mail = UN compte (toutes plateformes confondues)
        # ============================================================
        try:
            dup = db.session.execute(text("""
                SELECT lower(email) AS e, COUNT(*) AS n FROM users
                WHERE email IS NOT NULL AND email <> ''
                GROUP BY lower(email) HAVING COUNT(*) > 1 ORDER BY n DESC LIMIT 20
            """)).fetchall()
            if dup:
                logger.warning(
                    f"⚠️ {len(dup)}+ adresse(s) e-mail sont partagées par plusieurs comptes : l'index unique N'EST PAS créé. "
                    "Les nouveaux comptes restent protégés par le contrôle applicatif. Liste complète : "
                    "GET /admin/api/duplicate-emails — fusionne ou désactive ces comptes, puis redémarre pour créer l'index.")
            else:
                db.session.execute(text(
                    "CREATE UNIQUE INDEX IF NOT EXISTS uq_users_email_lower ON users (lower(email)) "
                    "WHERE email IS NOT NULL AND email <> '';"))
                db.session.commit()
                logger.info("✅ Index unique 'uq_users_email_lower' en place")
        except Exception as email_idx_err:
            db.session.rollback()
            logger.warning(f"⚠️ Index unique des e-mails non créé : {email_idx_err}")

        # ============================================================
        # 💳 MIGRATION: portefeuille unique (credit_ledger) + coût IA (ai_cost_log)
        # ============================================================
        if 'credit_ledger' not in tables:
            logger.info("🔄 Migration: Création de la table 'credit_ledger'...")
            db.session.execute(text("""
                CREATE TABLE IF NOT EXISTS credit_ledger (
                    id SERIAL PRIMARY KEY,
                    user_id INTEGER REFERENCES users(id) ON DELETE SET NULL,
                    delta INTEGER NOT NULL,
                    balance_after INTEGER NOT NULL DEFAULT 0,
                    kind VARCHAR(20) NOT NULL,
                    reason VARCHAR(60) NOT NULL,
                    ref VARCHAR(120),
                    idem_key VARCHAR(160) UNIQUE,
                    meta TEXT,
                    created_at TIMESTAMP DEFAULT NOW()
                );
                CREATE INDEX IF NOT EXISTS idx_credit_ledger_user ON credit_ledger(user_id);
                CREATE INDEX IF NOT EXISTS idx_credit_ledger_created ON credit_ledger(created_at);
            """))
            db.session.commit()
            logger.info("✅ Table 'credit_ledger' créée")
        else:
            logger.info("✅ Table 'credit_ledger' déjà présente")

        if 'ai_cost_log' not in tables:
            logger.info("🔄 Migration: Création de la table 'ai_cost_log'...")
            db.session.execute(text("""
                CREATE TABLE IF NOT EXISTS ai_cost_log (
                    id SERIAL PRIMARY KEY,
                    user_id INTEGER,
                    action VARCHAR(40) NOT NULL DEFAULT 'unknown',
                    ref VARCHAR(120),
                    provider VARCHAR(40),
                    model VARCHAR(120),
                    prompt_tokens INTEGER NOT NULL DEFAULT 0,
                    completion_tokens INTEGER NOT NULL DEFAULT 0,
                    cost_eur DOUBLE PRECISION NOT NULL DEFAULT 0,
                    is_free_model BOOLEAN NOT NULL DEFAULT FALSE,
                    estimated BOOLEAN NOT NULL DEFAULT TRUE,
                    created_at TIMESTAMP DEFAULT NOW()
                );
                CREATE INDEX IF NOT EXISTS idx_ai_cost_user_created ON ai_cost_log(user_id, created_at);
                CREATE INDEX IF NOT EXISTS idx_ai_cost_action ON ai_cost_log(action);
                CREATE INDEX IF NOT EXISTS idx_ai_cost_created ON ai_cost_log(created_at);
            """))
            db.session.commit()
            logger.info("✅ Table 'ai_cost_log' créée")
        else:
            logger.info("✅ Table 'ai_cost_log' déjà présente")

        # ============================================================
        # 🆕🆕🆕🆕🆕 MIGRATION: Table plugin_catalog (PLUGINS)
        # ============================================================
        # Catalogue des plateformes externes (Vercel, Render, GitHub, etc.)
        # Cette table est seedée au démarrage par seed_plugin_catalog()
        # dans plugins_handlers.py (appelé depuis app.py).
        # ============================================================
        if 'plugin_catalog' not in tables:
            logger.info("🔄 Migration: Création de la table 'plugin_catalog'...")
            db.session.execute(text("""
                CREATE TABLE IF NOT EXISTS plugin_catalog (
                    id SERIAL PRIMARY KEY,
                    slug VARCHAR(64) UNIQUE NOT NULL,
                    name VARCHAR(128) NOT NULL,
                    description TEXT,
                    category VARCHAR(32) DEFAULT 'host',
                    icon_bg VARCHAR(16) DEFAULT '#111111',
                    icon_fg VARCHAR(16) DEFAULT '#ffffff',
                    logo_key VARCHAR(64),
                    is_popular BOOLEAN DEFAULT FALSE,
                    is_active BOOLEAN DEFAULT TRUE,
                    auth_type VARCHAR(32) DEFAULT 'oauth',
                    auth_url VARCHAR(512),
                    docs_url VARCHAR(512),
                    created_at TIMESTAMP DEFAULT NOW(),
                    updated_at TIMESTAMP DEFAULT NOW()
                );
                CREATE INDEX IF NOT EXISTS idx_plugin_slug ON plugin_catalog(slug);
                CREATE INDEX IF NOT EXISTS idx_plugin_category ON plugin_catalog(category);
                CREATE INDEX IF NOT EXISTS idx_plugin_popular ON plugin_catalog(is_popular);
                CREATE INDEX IF NOT EXISTS idx_plugin_active ON plugin_catalog(is_active);
            """))
            db.session.commit()
            logger.info("✅ Table 'plugin_catalog' créée avec succès")
        else:
            logger.info("✅ Table 'plugin_catalog' déjà présente")
        
        # ============================================================
        # 🆕🆕🆕🆕🆕 MIGRATION: Table user_plugin_connections (PLUGINS)
        # ============================================================
        # Connexions utilisateur ↔ plateforme (tokens OAuth / API keys / PAT)
        # Contrainte d'unicité (user_id, plugin_slug) → 1 connexion par plateforme.
        # ============================================================
        if 'user_plugin_connections' not in tables:
            logger.info("🔄 Migration: Création de la table 'user_plugin_connections'...")
            db.session.execute(text("""
                CREATE TABLE IF NOT EXISTS user_plugin_connections (
                    id SERIAL PRIMARY KEY,
                    user_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
                    plugin_slug VARCHAR(64) NOT NULL,
                    access_token TEXT,
                    refresh_token TEXT,
                    api_key TEXT,
                    token_expires_at TIMESTAMP,
                    account_id VARCHAR(128),
                    account_name VARCHAR(200),
                    account_avatar VARCHAR(512),
                    scopes VARCHAR(512),
                    is_active BOOLEAN DEFAULT TRUE,
                    last_used_at TIMESTAMP,
                    connected_at TIMESTAMP DEFAULT NOW(),
                    disconnected_at TIMESTAMP,
                    extra_config TEXT DEFAULT '{}',
                    CONSTRAINT uq_user_plugin UNIQUE (user_id, plugin_slug)
                );
                CREATE INDEX IF NOT EXISTS idx_upc_user ON user_plugin_connections(user_id);
                CREATE INDEX IF NOT EXISTS idx_upc_slug ON user_plugin_connections(plugin_slug);
                CREATE INDEX IF NOT EXISTS idx_upc_active ON user_plugin_connections(is_active);
                CREATE INDEX IF NOT EXISTS idx_upc_connected_at ON user_plugin_connections(connected_at);
            """))
            db.session.commit()
            logger.info("✅ Table 'user_plugin_connections' créée avec succès")
        else:
            logger.info("✅ Table 'user_plugin_connections' déjà présente")
        
        # ============================================================
        # 🔐 MIGRATION: Table user_two_factor (2FA Google Authenticator / TOTP)
        # ============================================================
        # 1 ligne par utilisateur : secret TOTP chiffré, codes de secours
        # hachés, compteur anti-bruteforce et anti-rejeu.
        # ============================================================
        if 'user_two_factor' not in tables:
            logger.info("🔄 Migration: Création de la table 'user_two_factor'...")
            db.session.execute(text("""
                CREATE TABLE IF NOT EXISTS user_two_factor (
                    id SERIAL PRIMARY KEY,
                    user_id INTEGER NOT NULL UNIQUE REFERENCES users(id) ON DELETE CASCADE,
                    secret_encrypted TEXT NOT NULL,
                    is_enabled BOOLEAN NOT NULL DEFAULT FALSE,
                    backup_codes_json TEXT DEFAULT '[]',
                    last_used_step BIGINT DEFAULT 0,
                    failed_attempts INTEGER DEFAULT 0,
                    locked_until TIMESTAMP,
                    created_at TIMESTAMP DEFAULT NOW(),
                    enabled_at TIMESTAMP
                );
                CREATE INDEX IF NOT EXISTS idx_user_two_factor_user ON user_two_factor(user_id);
            """))
            db.session.commit()
            logger.info("✅ Table 'user_two_factor' créée avec succès")
        else:
            logger.info("✅ Table 'user_two_factor' déjà présente")

        # ============================================================
        # 🆕🆕🆕🆕🆕🆕 MIGRATION: Colonnes is_free + tier + provider_model
        #                    sur api_providers (MODEL CATALOG — Phase 1)
        # ============================================================
        # Ces colonnes permettent à l'API /api/models et au backend de
        # filtrer/trier les modèles en DB (utile quand on branchera
        # model_catalog dans chat_engine et forge_engine).
        # ============================================================
        if 'api_providers' in tables:
            logger.info("🔄 Vérification des colonnes de 'api_providers'...")
            columns = [col['name'] for col in inspector.get_columns('api_providers')]
            
            # Colonne is_free
            if 'is_free' not in columns:
                logger.info("   ➕ Ajout de 'is_free' à api_providers...")
                db.session.execute(text(
                    "ALTER TABLE api_providers ADD COLUMN is_free BOOLEAN NOT NULL DEFAULT FALSE;"
                ))
                db.session.commit()
                logger.info("   ✅ 'is_free' ajoutée")
            else:
                logger.info("   ✅ 'is_free' déjà présente")
            
            # Colonne tier
            if 'tier' not in columns:
                logger.info("   ➕ Ajout de 'tier' à api_providers...")
                db.session.execute(text(
                    "ALTER TABLE api_providers ADD COLUMN tier VARCHAR(20) DEFAULT 'versatile';"
                ))
                db.session.commit()
                # Rattrapage des anciennes lignes (au cas où)
                try:
                    db.session.execute(text(
                        "UPDATE api_providers SET tier = 'versatile' WHERE tier IS NULL;"
                    ))
                    db.session.commit()
                except Exception:
                    db.session.rollback()
                logger.info("   ✅ 'tier' ajoutée")
            else:
                logger.info("   ✅ 'tier' déjà présente")
            
            # Colonne provider_model
            # (nom technique côté API du provider, ex: 'gpt-4o-mini')
            if 'provider_model' not in columns:
                logger.info("   ➕ Ajout de 'provider_model' à api_providers...")
                db.session.execute(text(
                    "ALTER TABLE api_providers ADD COLUMN provider_model VARCHAR(100);"
                ))
                db.session.commit()
                logger.info("   ✅ 'provider_model' ajoutée")
            else:
                logger.info("   ✅ 'provider_model' déjà présente")
            
            # S'assurer que le DEFAULT sur tier est bien 'versatile'
            try:
                db.session.execute(text(
                    "ALTER TABLE api_providers ALTER COLUMN tier SET DEFAULT 'versatile';"
                ))
                db.session.commit()
                logger.info("   ✅ DEFAULT 'versatile' appliqué sur tier")
            except Exception as tier_default_err:
                logger.warning(
                    f"   ⚠️ Impossible d'appliquer le DEFAULT sur tier "
                    f"(peut-être déjà présent): {tier_default_err}"
                )
                try:
                    db.session.rollback()
                except Exception:
                    pass
            
            logger.info("✅ Colonnes api_providers vérifiées")
        
        # ============================================================
        # 🆕🆕🆕 MIGRATION: Insertion/Upsert des providers + modèles
        # ============================================================
        # Étape A : Providers de base (rétro-compatible — ancienne version)
        # Étape B : Modèles du catalogue (nouvelle version)
        # ============================================================
        if 'api_providers' in tables:
            # --- Étape A : providers de base (compat ancienne logique) ---
            logger.info("🔄 Migration: Insertion des providers API par défaut...")
            try:
                db.session.execute(text("""
                    INSERT INTO api_providers (name, display_name, base_url, default_model, is_active, priority)
                    VALUES 
                        ('openrouter', 'OpenRouter', 'https://openrouter.ai/api/v1', 'openrouter/free', true, 1),
                        ('openai', 'OpenAI', 'https://api.openai.com/v1', 'gpt-3.5-turbo', true, 2),
                        ('anthropic', 'Anthropic Claude', 'https://api.anthropic.com/v1', 'claude-3-haiku-20240307', true, 3),
                        ('deepseek', 'DeepSeek', 'https://api.deepseek.com/v1', 'deepseek-chat', true, 4),
                        ('groq', 'Groq', 'https://api.groq.com/openai/v1', 'llama3-70b-8192', true, 5)
                    ON CONFLICT (name) DO NOTHING
                """))
                db.session.commit()
                logger.info("✅ Providers API par défaut insérés (compat)")
            except Exception as prov_err:
                logger.warning(f"⚠️ Erreur insertion providers API: {prov_err}")
                try:
                    db.session.rollback()
                except Exception:
                    pass
            
            # ============================================================
            # --- Étape B : Seed/Upsert des 16 modèles du catalogue ---
            # ============================================================
            # ⚠️ IMPORTANT : on utilise ON CONFLICT (name) → l'ID du provider
            # reste 'openai', 'anthropic', etc. On met à jour les colonnes
            # provider_model, is_free, tier et base_url.
            # ============================================================
            logger.info("🔄 Seed: Upsert des modèles du catalogue IA...")
            
            models_processed = 0
            models_failed = 0
            # On garde une trace des noms déjà présents pour info
            existing_provider_names = set()
            
            for model in MODELS_SEED:
                try:
                    # On stocke 'id' du catalogue dans 'name' (clé unique)
                    # et 'display_name' dans 'display_name'
                    result = db.session.execute(text("""
                        INSERT INTO api_providers 
                            (name, display_name, base_url, default_model,
                             provider_model, is_free, tier, is_active, priority)
                        VALUES 
                            (:name, :display_name, :base_url, :default_model,
                             :provider_model, :is_free, :tier, TRUE, :priority)
                        ON CONFLICT (name) DO UPDATE SET
                            display_name = EXCLUDED.display_name,
                            base_url = EXCLUDED.base_url,
                            default_model = EXCLUDED.default_model,
                            provider_model = EXCLUDED.provider_model,
                            is_free = EXCLUDED.is_free,
                            tier = EXCLUDED.tier,
                            is_active = TRUE,
                            priority = EXCLUDED.priority
                    """), {
                        'name': model['id'],
                        'display_name': model['display_name'],
                        'base_url': model['base_url'],
                        'default_model': model['provider_model'],
                        'provider_model': model['provider_model'],
                        'is_free': model['is_free'],
                        'tier': model['tier'],
                        'priority': model['priority'],
                    })
                    if result.rowcount > 0:
                        models_processed += 1
                except Exception as model_err:
                    models_failed += 1
                    logger.warning(
                        f"   ⚠️ Erreur upsert modèle {model['id']}: {model_err}"
                    )
                    try:
                        db.session.rollback()
                    except Exception:
                        pass
                    continue
            
            db.session.commit()
            logger.info(
                f"✅ Modèles catalogue: {models_processed} upsert(s), "
                f"{models_failed} échec(s)"
            )
            
            # ============================================================
            # Vérification finale : compter les modèles en DB
            # ============================================================
            try:
                total_models = db.session.execute(
                    text("SELECT COUNT(*) FROM api_providers WHERE is_active = TRUE")
                ).scalar()
                free_models = db.session.execute(
                    text("SELECT COUNT(*) FROM api_providers WHERE is_active = TRUE AND is_free = TRUE")
                ).scalar()
                logger.info(
                    f"📊 Modèles en DB: {total_models} actifs "
                    f"(dont {free_models} gratuits)"
                )
            except Exception as count_err:
                logger.warning(f"   ⚠️ Impossible de compter les modèles: {count_err}")
        
        # ============================================================
        # 🆕🆕🆕 MIGRATION: Initialiser les quotas pour users existants
        # ============================================================
        logger.info("🔄 Migration: Initialisation des quotas AI pour users existants...")
        try:
            # Initialiser les quotas selon le plan pour les subscriptions existantes
            # qui n'ont pas encore de quotas (reset_at NULL)
            result = db.session.execute(text("""
                UPDATE subscriptions
                SET 
                    ai_site_generations_reset_at = NOW() + INTERVAL '30 days',
                    cv_analysis_reset_at = NOW() + INTERVAL '30 days'
                WHERE 
                    ai_site_generations_reset_at IS NULL 
                    OR cv_analysis_reset_at IS NULL
            """))
            db.session.commit()
            logger.info(f"✅ {result.rowcount} subscriptions initialisées avec reset_at")
        except Exception as init_error:
            logger.warning(f"⚠️ Erreur initialisation quotas: {init_error}")
            try:
                db.session.rollback()
            except Exception:
                pass
        
        # ============================================================
        # 🆕🆕🆕🆕 MIGRATION: Nettoyer les générations bloquées
        # ============================================================
        # Si une génération est restée bloquée en 'generating' depuis >10 min
        # (crash serveur, redémarrage), on la marque comme 'failed'.
        logger.info("🔄 Migration: Nettoyage des générations bloquées...")
        try:
            result = db.session.execute(text("""
                UPDATE job_site_templates
                SET 
                    generation_status = 'failed',
                    error_message = COALESCE(error_message, 'Generation interrupted (server restart)'),
                    updated_at = NOW()
                WHERE 
                    generation_status = 'generating'
                    AND stream_started_at IS NOT NULL
                    AND stream_started_at < NOW() - INTERVAL '10 minutes'
            """))
            db.session.commit()
            logger.info(f"✅ {result.rowcount} génération(s) bloquée(s) marquée(s) comme échouée(s)")
        except Exception as cleanup_error:
            logger.warning(f"⚠️ Erreur nettoyage générations bloquées: {cleanup_error}")
            try:
                db.session.rollback()
            except Exception:
                pass
        
        logger.info("=" * 60)
        logger.info("✅ TOUTES LES MIGRATIONS SONT TERMINÉES")
        logger.info("=" * 60)
        
    except Exception as e:
        logger.error(f"❌ Erreur lors des migrations: {e}")
        import traceback
        traceback.print_exc()
        try:
            db.session.rollback()
        except:
            pass
