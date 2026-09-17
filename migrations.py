"""
migrations.py - Migrations automatiques au démarrage de l'application.
✅ Ajoute les colonnes admin_status, validation_notes, validated_at, validated_by
🆕 NOUVEAU : Ajout de la table job_media et des colonnes branding pour job_offers
"""

import logging
from sqlalchemy import text, inspect

logger = logging.getLogger(__name__)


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
        # MIGRATION: Table job_offers (avec colonnes admin + branding)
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
            """))
            db.session.commit()
            logger.info("✅ Table 'job_offers' créée (avec colonnes admin + branding)")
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
            
            # ============================================================
            # 🆕 NOUVELLES COLONNES : BRANDING & MINI-SITE
            # ============================================================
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
            
            db.session.execute(text("CREATE INDEX IF NOT EXISTS idx_job_admin_status ON job_offers(admin_status);"))
            db.session.commit()
            logger.info("   ✅ Index 'idx_job_admin_status' vérifié")
        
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
            logger.info("✅ Table 'job_applications' déjà présente")
        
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
        # MIGRATION: Insertion des providers API par défaut
        # ============================================================
        if 'api_providers' in tables:
            logger.info("🔄 Migration: Insertion des providers API par défaut...")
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
            logger.info("✅ Providers API par défaut insérés")
        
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
