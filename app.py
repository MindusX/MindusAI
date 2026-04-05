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

# Configuration CORS pour production - PLUS PERMISSIF
CORS(app, origins=[
    "https://mindusai.onrender.com",
    "https://www.mindusai.onrender.com",
    "http://localhost:5000",
    "http://localhost:3000",
    "http://127.0.0.1:5000",
    "http://127.0.0.1:3000"
], supports_credentials=True, allow_headers=["Content-Type", "Authorization"], methods=["GET", "POST", "PUT", "DELETE", "OPTIONS"])

# Configuration de l'application
app.config['SECRET_KEY'] = os.environ.get('SECRET_KEY', secrets.token_urlsafe(32))
app.config['SESSION_COOKIE_SECURE'] = os.environ.get('SESSION_COOKIE_SECURE', 'False').lower() == 'true'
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
app.config['DEBUG'] = os.environ.get('FLASK_DEBUG', 'False').lower() == 'true'

# Vérification de la configuration critique
required_vars = ['SECRET_KEY', 'GITHUB_CLIENT_ID', 'GITHUB_CLIENT_SECRET', 
                 'GITLAB_CLIENT_ID', 'GITLAB_CLIENT_SECRET',
                 'BASEROW_API_URL', 'BASEROW_TOKEN', 'BASEROW_TABLE_ID']

missing_vars = [var for var in required_vars if not os.environ.get(var)]
if missing_vars:
    logger.warning(f"Variables d'environnement manquantes: {missing_vars}")

# Initialiser les routes principales (qui inclut maintenant parametre)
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

# Gestion des erreurs 404
@app.errorhandler(404)
def not_found(error):
    return jsonify({'error': 'Route non trouvée'}), 404

# Gestion des erreurs 500
@app.errorhandler(500)
def internal_error(error):
    logger.error(f"Erreur interne: {str(error)}")
    return jsonify({'error': 'Erreur interne du serveur'}), 500

if __name__ == '__main__':
    port = int(os.environ.get('PORT', 5000))
    app.run(host='0.0.0.0', port=port, debug=app.config['DEBUG'])
