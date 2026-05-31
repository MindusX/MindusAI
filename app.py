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

# Configuration PostgreSQL avec Neon
database_url = os.environ.get('DATABASE_URL')
if database_url:
    # Correction 1: postgres:// -> postgresql://
    if database_url.startswith('postgres://'):
        database_url = database_url.replace('postgres://', 'postgresql://', 1)
        logger.info("Correction: postgres:// -> postgresql://")
    
    # Correction 2: sslmode=required -> sslmode=require (problème critique)
    if 'sslmode=required' in database_url:
        database_url = database_url.replace('sslmode=required', 'sslmode=require')
        logger.info("Correction: sslmode=required -> sslmode=require")
    
    # Correction 3: Supprimer les paramètres SSL problématiques en dernier recours
    # Certaines versions de psycopg2 ne supportent pas bien tous les paramètres
    if 'sslmode=require' in database_url:
        # Garder uniquement le paramètre sslmode, c'est suffisant pour Neon
        pass
    
    app.config['SQLALCHEMY_DATABASE_URI'] = database_url
    logger.info(f"Configuration PostgreSQL: {database_url[:60]}...")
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

# URLs de redirection
app.config['OAUTH_REDIRECT_BASE'] = os.environ.get('OAUTH_REDIRECT_BASE', 'http://localhost:5000')
app.config['DASHBOARD_URL'] = os.environ.get('DASHBOARD_URL', 'http://localhost:5000/dashboard')

# Vérification de la configuration OAuth
required_vars = ['SECRET_KEY', 'GITHUB_CLIENT_ID', 'GITHUB_CLIENT_SECRET', 
                 'GITLAB_CLIENT_ID', 'GITLAB_CLIENT_SECRET',
                 'BITBUCKET_CLIENT_ID', 'BITBUCKET_CLIENT_SECRET']

missing_vars = [var for var in required_vars if not os.environ.get(var)]
if missing_vars:
    logger.warning(f"Variables d'environnement manquantes: {missing_vars}")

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

# Création des tables au démarrage (Neon)
with app.app_context():
    try:
        # Tester d'abord la connexion
        from sqlalchemy import text
        with db.engine.connect() as conn:
            conn.execute(text("SELECT 1"))
            logger.info("Connexion à PostgreSQL réussie !")
        
        # Créer les tables
        db.create_all()
        logger.info("Tables PostgreSQL créées/vérifiées avec succès")
        
        # Vérifier les tables créées
        from sqlalchemy import inspect
        inspector = inspect(db.engine)
        tables = inspector.get_table_names()
        logger.info(f"Tables existantes dans la base: {tables}")
        
    except Exception as e:
        logger.error(f"Erreur lors de la connexion/création des tables: {str(e)}")
        logger.error("Vérifie que l'URL DATABASE_URL est correcte et que Neon est accessible")

# Initialiser les routes
init_routes(app)

if __name__ == '__main__':
    app.run(host='0.0.0.0', port=5000, debug=False)
