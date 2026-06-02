from flask import Flask
from routes import init_routes
import os
import logging
from models import db
import re

logging.basicConfig(level=logging.INFO)
logger = logging.getLogger(__name__)

app = Flask(__name__)

app.config['SECRET_KEY'] = os.environ.get('SECRET_KEY', 'dev-key-change-in-production')
app.config['SESSION_COOKIE_SECURE'] = True
app.config['SESSION_COOKIE_HTTPONLY'] = True
app.config['SESSION_COOKIE_SAMESITE'] = 'Lax'
app.config['PERMANENT_SESSION_LIFETIME'] = 3600 * 24 * 7

# Configuration OAuth
app.config['GITHUB_CLIENT_ID'] = os.environ.get('GITHUB_CLIENT_ID')
app.config['GITHUB_CLIENT_SECRET'] = os.environ.get('GITHUB_CLIENT_SECRET')
app.config['GITLAB_CLIENT_ID'] = os.environ.get('GITLAB_CLIENT_ID')
app.config['GITLAB_CLIENT_SECRET'] = os.environ.get('GITLAB_CLIENT_SECRET')
app.config['BITBUCKET_CLIENT_ID'] = os.environ.get('BITBUCKET_CLIENT_ID')
app.config['BITBUCKET_CLIENT_SECRET'] = os.environ.get('BITBUCKET_CLIENT_SECRET')

# Configuration Stripe
app.config['STRIPE_SECRET_KEY'] = os.environ.get('STRIPE_SECRET_KEY')
app.config['STRIPE_PUBLISHABLE_KEY'] = os.environ.get('STRIPE_PUBLISHABLE_KEY')
app.config['STRIPE_WEBHOOK_SECRET'] = os.environ.get('STRIPE_WEBHOOK_SECRET')

# Vérification de la configuration Stripe
if not app.config.get('STRIPE_SECRET_KEY'):
    logger.warning("⚠️ STRIPE_SECRET_KEY manquante - Les paiements Stripe seront désactivés")
else:
    logger.info("✅ Clé API Stripe configurée")

# Configuration PostgreSQL avec Neon - Version corrigée SSL
database_url = os.environ.get('DATABASE_URL')
if database_url:
    # Correction 1: postgres:// -> postgresql://
    if database_url.startswith('postgres://'):
        database_url = database_url.replace('postgres://', 'postgresql://', 1)
        logger.info("Correction: postgres:// -> postgresql://")
    
    # Correction 2: sslmode=required -> sslmode=require
    if 'sslmode=required' in database_url:
        database_url = database_url.replace('sslmode=required', 'sslmode=require')
        logger.info("Correction: sslmode=required -> sslmode=require")
    
    # Correction 3: Ajouter des paramètres de timeout et keepalive pour éviter les déconnexions SSL
    if '?' in database_url:
        database_url += "&connect_timeout=10&keepalives_idle=5&keepalives_count=5&keepalives_interval=5"
    else:
        database_url += "?connect_timeout=10&keepalives_idle=5&keepalives_count=5&keepalives_interval=5"
    
    app.config['SQLALCHEMY_DATABASE_URI'] = database_url
    app.config['SQLALCHEMY_ENGINE_OPTIONS'] = {
        'pool_pre_ping': True,
        'pool_recycle': 300,
        'pool_size': 5,
        'max_overflow': 10,
        'connect_args': {
            'keepalives': 1,
            'keepalives_idle': 5,
            'keepalives_interval': 5,
            'keepalives_count': 5
        }
    }
    logger.info(f"Configuration PostgreSQL avec SSL fixée: {database_url[:80]}...")
else:
    logger.error("DATABASE_URL non trouvée dans les variables d'environnement")

app.config['SQLALCHEMY_TRACK_MODIFICATIONS'] = False

# Configuration Baserow (conservée pour compatibilité mais non utilisée avec PostgreSQL)
app.config['BASEROW_API_URL'] = os.environ.get('BASEROW_API_URL')
app.config['BASEROW_TOKEN'] = os.environ.get('BASEROW_TOKEN')
app.config['BASEROW_TABLE_ID'] = os.environ.get('BASEROW_TABLE_ID')
app.config['BASEROW_CHAT_TABLE_ID'] = os.environ.get('BASEROW_CHAT_TABLE_ID', '928131')
app.config['BASEROW_API_KEYS_TABLE_ID'] = os.environ.get('BASEROW_API_KEYS_TABLE_ID')

# Configuration DeepSeek (remplace Gemini)
app.config['DEEPSEEK_API_KEY'] = os.environ.get('DEEPSEEK_API_KEY')

# Configuration GitHub PAT pour les opérations d'écriture
app.config['GITHUB_PAT_TOKEN'] = os.environ.get('GITHUB_PAT_TOKEN')

# URLs de redirection
app.config['OAUTH_REDIRECT_BASE'] = os.environ.get('OAUTH_REDIRECT_BASE', 'http://localhost:5000')
app.config['DASHBOARD_URL'] = os.environ.get('DASHBOARD_URL', 'http://localhost:5000/dashboard')
app.config['BASE_URL'] = os.environ.get('BASE_URL', 'http://localhost:5000')

# Vérification de la configuration OAuth
required_vars = ['SECRET_KEY', 'GITHUB_CLIENT_ID', 'GITHUB_CLIENT_SECRET', 
                 'GITLAB_CLIENT_ID', 'GITLAB_CLIENT_SECRET',
                 'BITBUCKET_CLIENT_ID', 'BITBUCKET_CLIENT_SECRET']

missing_vars = [var for var in required_vars if not os.environ.get(var)]
if missing_vars:
    logger.warning(f"Variables d'environnement manquantes: {missing_vars}")

# Vérification du token GitHub PAT
if not app.config.get('GITHUB_PAT_TOKEN'):
    logger.warning("⚠️ GITHUB_PAT_TOKEN manquant - Les opérations d'écriture GitHub échoueront")
    logger.warning("   Ajoutez GITHUB_PAT_TOKEN dans les secrets Render")
else:
    masked_token = app.config['GITHUB_PAT_TOKEN'][:10] + "..." if len(app.config['GITHUB_PAT_TOKEN']) > 10 else "***"
    logger.info(f"✅ Token GitHub PAT trouvé: {masked_token}")

# Vérification de la configuration PostgreSQL
if not app.config['SQLALCHEMY_DATABASE_URI']:
    logger.error("DATABASE_URL manquante - L'application ne peut pas fonctionner sans base de données PostgreSQL")
else:
    logger.info(f"Configuration PostgreSQL trouvée")

# Vérification de la configuration API Keys (conservée pour compatibilité)
if not app.config.get('BASEROW_API_KEYS_TABLE_ID'):
    logger.warning("BASEROW_API_KEYS_TABLE_ID manquante - La gestion des clés API utilise désormais PostgreSQL")
else:
    logger.info("Configuration des clés API Baserow ignorée (migration vers PostgreSQL)")

# Vérification de la clé DeepSeek
if not os.environ.get('DEEPSEEK_API_KEY'):
    logger.warning("DEEPSEEK_API_KEY manquante - La fonctionnalité de chat sera désactivée")
else:
    logger.info("Clé API DeepSeek trouvée")

# Initialisation de SQLAlchemy
db.init_app(app)

# Création des tables au démarrage (Neon) - Version sécurisée
with app.app_context():
    try:
        # Tester d'abord la connexion
        from sqlalchemy import text
        with db.engine.connect() as conn:
            conn.execute(text("SELECT 1"))
            logger.info("Connexion à PostgreSQL réussie !")
        
        # Créer les tables uniquement si elles n'existent pas
        db.create_all()
        logger.info("Tables PostgreSQL créées/vérifiées avec succès")
        
        # Vérifier les tables créées
        from sqlalchemy import inspect
        inspector = inspect(db.engine)
        tables = inspector.get_table_names()
        logger.info(f"Tables existantes dans la base: {tables}")
        
        # Vérifier que la table subscriptions a été créée
        if 'subscriptions' in tables:
            logger.info("✅ Table 'subscriptions' créée avec succès")
        else:
            logger.warning("⚠️ Table 'subscriptions' non trouvée - vérifier la migration")
        
    except Exception as e:
        # Ne pas bloquer l'application si les tables existent déjà
        logger.warning(f"Attention lors de la vérification/création des tables: {str(e)}")
        logger.info("L'application continue son démarrage...")

# Initialiser les routes principales
init_routes(app)

# Importer et enregistrer le blueprint pour la forge asynchrone
from forge_routes import forge_bp
app.register_blueprint(forge_bp)
logger.info("Blueprint Forge enregistré avec succès")

# Importer et enregistrer le blueprint pour les paiements Stripe
from payments_routes import payments_bp
app.register_blueprint(payments_bp)
logger.info("Blueprint Payments enregistré avec succès (préfixe /payments)")

# Vérifier que le système de nommage intelligent est disponible
try:
    from file_namer import ContentAnalyzer, FileNameGenerator, PromptEnhancer, post_process_files
    logger.info("✅ Système de nommage intelligent (file_namer) chargé avec succès")
    
    # Tester rapidement le système
    test_content = "def hello():\\n    return 'Hello World'"
    test_result = FileNameGenerator.generate_filename(test_content, 1)
    logger.info(f"   Test de nommage: {test_result['full_path']} (langue: {test_result['language']})")
    
except ImportError as e:
    logger.error(f"❌ Erreur lors du chargement du système de nommage: {e}")
    logger.error("   Vérifiez que le fichier file_namer.py est présent dans le répertoire")
except Exception as e:
    logger.warning(f"⚠️ Attention lors du test du système de nommage: {e}")

# Afficher la configuration finale
logger.info("=" * 60)
logger.info("🚀 MINDUS FORGE - DÉMARRAGE COMPLET")
logger.info("=" * 60)
logger.info(f"📡 Port: 5000")
logger.info(f"🐘 Base de données: PostgreSQL Neon")
logger.info(f"🔐 OAuth GitHub: {'✅' if app.config['GITHUB_CLIENT_ID'] else '❌'}")
logger.info(f"🔐 OAuth GitLab: {'✅' if app.config['GITLAB_CLIENT_ID'] else '❌'}")
logger.info(f"🔐 OAuth Bitbucket: {'✅' if app.config['BITBUCKET_CLIENT_ID'] else '❌'}")
logger.info(f"🤖 DeepSeek API: {'✅' if app.config['DEEPSEEK_API_KEY'] else '❌'}")
logger.info(f"📦 GitHub PAT: {'✅' if app.config['GITHUB_PAT_TOKEN'] else '❌'}")
logger.info(f"💳 Stripe: {'✅' if app.config['STRIPE_SECRET_KEY'] else '❌'}")
logger.info("=" * 60)

if __name__ == '__main__':
    app.run(host='0.0.0.0', port=5000, debug=False)
