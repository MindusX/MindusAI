from flask import Flask, request, jsonify, session
from flask_cors import CORS
from routes import init_routes
from gemini_routes import init_gemini_routes
import os
import logging
from dotenv import load_dotenv
import secrets

# Charger les variables d'environnement
load_dotenv()

# Configuration du logging
logging.basicConfig(
    level=logging.INFO,
    format='%(asctime)s - %(name)s - %(levelname)s - %(message)s'
)
logger = logging.getLogger(__name__)

app = Flask(__name__)

# Configuration CORS pour production
CORS(app, origins=[
    "https://mindusai.onrender.com",
    "http://localhost:5000",
    "http://localhost:3000"
], supports_credentials=True)

# Configuration de l'application
app.config['SECRET_KEY'] = os.environ.get('SECRET_KEY')
if not app.config['SECRET_KEY'] or app.config['SECRET_KEY'] == '"Mindusai.onrender.com nice"':
    # Générer une clé sécurisée si celle par défaut est utilisée
    app.config['SECRET_KEY'] = secrets.token_urlsafe(32)
    logger.warning("Clé SECRET_KEY régénérée pour plus de sécurité")

app.config['SESSION_COOKIE_SECURE'] = True
app.config['SESSION_COOKIE_HTTPONLY'] = True
app.config['SESSION_COOKIE_SAMESITE'] = 'Lax'
app.config['PERMANENT_SESSION_LIFETIME'] = int(os.environ.get('PERMANENT_SESSION_LIFETIME', 3600 * 24 * 7))

# Configuration OAuth
app.config['GITHUB_CLIENT_ID'] = os.environ.get('GITHUB_CLIENT_ID')
app.config['GITHUB_CLIENT_SECRET'] = os.environ.get('GITHUB_CLIENT_SECRET')
app.config['GITLAB_CLIENT_ID'] = os.environ.get('GITLAB_CLIENT_ID')
app.config['GITLAB_CLIENT_SECRET'] = os.environ.get('GITLAB_CLIENT_SECRET')
app.config['BITBUCKET_CLIENT_ID'] = os.environ.get('BITBUCKET_CLIENT_ID')
app.config['BITBUCKET_CLIENT_SECRET'] = os.environ.get('BITBUCKET_CLIENT_SECRET')

# Configuration Baserow
app.config['BASEROW_API_URL'] = os.environ.get('BASEROW_API_URL')
app.config['BASEROW_TOKEN'] = os.environ.get('BASEROW_TOKEN')
app.config['BASEROW_TABLE_ID'] = os.environ.get('BASEROW_TABLE_ID')

# URLs de redirection
app.config['OAUTH_REDIRECT_BASE'] = os.environ.get('OAUTH_REDIRECT_BASE', 'https://mindusai.onrender.com')
app.config['DASHBOARD_URL'] = os.environ.get('DASHBOARD_URL', 'https://mindusai.onrender.com/dashboard')

# Mode debug pour production = False
app.config['DEBUG'] = False

# Vérification de la configuration critique
required_vars = ['SECRET_KEY', 'GITHUB_CLIENT_ID', 'GITHUB_CLIENT_SECRET', 
                 'GITLAB_CLIENT_ID', 'GITLAB_CLIENT_SECRET',
                 'BASEROW_API_URL', 'BASEROW_TOKEN', 'BASEROW_TABLE_ID']

missing_vars = [var for var in required_vars if not os.environ.get(var)]
if missing_vars:
    logger.warning(f"Variables d'environnement manquantes: {missing_vars}")

# Initialiser les routes principales
init_routes(app)

# Initialiser les routes Gemini/IA
init_gemini_routes(app)

# Route racine pour vérification
@app.route('/')
def home():
    return jsonify({
        'status': 'online',
        'service': 'Mindus Forge API',
        'version': '2.0.0',
        'environment': 'production'
    })

if __name__ == '__main__':
    port = int(os.environ.get('PORT', 5000))
    app.run(host='0.0.0.0', port=port, debug=False)
