"""
Routes API pour la gestion des clés API.
Endpoints: GET, POST, DELETE.
"""

from flask import request, jsonify, session
from handlers import login_required
from api_keys_handlers import (
    generate_api_key, create_api_key_in_baserow,
    get_user_api_keys, delete_api_key_in_baserow,
    get_api_keys_table_info
)
import logging

logger = logging.getLogger(__name__)


def init_api_keys_routes(app):
    """Initialise les routes de gestion des clés API."""
    
    @app.route('/api/user/api-keys', methods=['GET', 'POST'])
    @login_required
    def user_api_keys():
        """Gère les clés API (liste et création)."""
        user_id = session.get('user_id')
        
        if not user_id:
            return jsonify({'success': False, 'error': 'User not authenticated'}), 401
        
        if request.method == 'GET':
            try:
                keys = get_user_api_keys(app, user_id)
                # Formater les clés pour le frontend
                formatted_keys = []
                for key in keys:
                    formatted_keys.append({
                        'id': key.get('id'),
                        'name': key.get('Nom'),
                        'created_at': key.get('Date_Creation'),
                        'last_used': key.get('Dernier_Acces'),
                        'status': key.get('Statut', 'active'),
                        'scopes': key.get('Scopes', 'read')
                    })
                return jsonify({'success': True, 'api_keys': formatted_keys})
            except Exception as e:
                logger.error(f"Error fetching API keys: {str(e)}")
                return jsonify({'success': False, 'error': str(e)}), 500
        
        # POST - Créer une nouvelle clé
        try:
            # Vérifier que les données JSON sont valides
            if not request.is_json:
                logger.error("Request is not JSON")
                return jsonify({'success': False, 'error': 'Content-Type must be application/json'}), 400
                
            data = request.get_json()
            if not data:
                logger.error("No JSON data received")
                return jsonify({'success': False, 'error': 'No data received'}), 400
            
            name = data.get('name', '').strip()
            
            if not name:
                return jsonify({'success': False, 'error': 'Name is required'}), 400
            
            # Scopes (par défaut: lecture seule)
            scopes = data.get('scopes', 'read')
            
            # Vérifier que les scopes sont valides
            valid_scopes = ['read', 'read,write', 'read,write,admin']
            if scopes not in valid_scopes and not scopes == 'read':
                scopes = 'read'
            
            # Vérifier que BASEROW_API_KEYS_TABLE_ID est configuré
            api_keys_table_id = app.config.get('BASEROW_API_KEYS_TABLE_ID')
            if not api_keys_table_id:
                logger.error("BASEROW_API_KEYS_TABLE_ID not configured in environment")
                return jsonify({
                    'success': False, 
                    'error': 'API Keys feature is not configured. Please contact support.'
                }), 500
            
            if not str(api_keys_table_id).strip():
                logger.error("BASEROW_API_KEYS_TABLE_ID is empty")
                return jsonify({
                    'success': False, 
                    'error': 'API Keys table ID is invalid. Please contact support.'
                }), 500
            
            logger.info(f"Creating API key for user {user_id} - Name: {name}, Scopes: {scopes}")
            
            # Générer la clé
            raw_key, hashed_key = generate_api_key('mf')
            
            logger.info(f"Generated key - Hash: {hashed_key[:20]}...")
            
            # Sauvegarder dans Baserow
            key_record = create_api_key_in_baserow(app, user_id, name, hashed_key, scopes)
            
            if key_record:
                logger.info(f"API key created successfully: ID={key_record.get('id')}")
                return jsonify({
                    'success': True,
                    'api_key': {
                        'id': key_record.get('id'),
                        'name': name,
                        'key': raw_key,  # La clé brute n'est retournée qu'une seule fois
                        'created_at': key_record.get('Date_Creation'),
                        'scopes': scopes
                    }
                })
            else:
                logger.error("Failed to create API key in Baserow")
                return jsonify({
                    'success': False, 
                    'error': 'Error creating API key in database. Please check Baserow configuration.'
                }), 500
                
        except Exception as e:
            logger.error(f"Error creating API key: {str(e)}")
            return jsonify({'success': False, 'error': str(e)}), 500
    
    @app.route('/api/user/api-keys/<int:key_id>', methods=['DELETE'])
    @login_required
    def delete_user_api_key(key_id):
        """Supprime une clé API."""
        user_id = session.get('user_id')
        
        if not user_id:
            return jsonify({'success': False, 'error': 'User not authenticated'}), 401
        
        try:
            # Vérifier que la clé appartient bien à l'utilisateur
            keys = get_user_api_keys(app, user_id)
            key_ids = [k.get('id') for k in keys]
            
            if key_id not in key_ids:
                logger.warning(f"User {user_id} attempted to delete non-owned key {key_id}")
                return jsonify({'success': False, 'error': 'API key not found'}), 404
            
            if delete_api_key_in_baserow(app, key_id):
                logger.info(f"API key {key_id} deleted by user {user_id}")
                return jsonify({'success': True})
            else:
                logger.error(f"Failed to delete API key {key_id}")
                return jsonify({'success': False, 'error': 'Error deleting API key'}), 500
                
        except Exception as e:
            logger.error(f"Error deleting API key: {str(e)}")
            return jsonify({'success': False, 'error': str(e)}), 500
    
    # Route de debug pour vérifier la configuration
    @app.route('/api/debug/api-keys-config')
    @login_required
    def debug_api_keys_config():
        """Route de debug pour vérifier la configuration des clés API."""
        user_id = session.get('user_id')
        
        # Récupérer les infos de la table
        table_info = get_api_keys_table_info(app)
        
        return jsonify({
            'success': True,
            'config': {
                'BASEROW_API_KEYS_TABLE_ID': app.config.get('BASEROW_API_KEYS_TABLE_ID'),
                'BASEROW_TABLE_ID': app.config.get('BASEROW_TABLE_ID'),
                'BASEROW_API_URL': app.config.get('BASEROW_API_URL'),
                'BASEROW_TOKEN_configured': bool(app.config.get('BASEROW_TOKEN')),
                'table_info': table_info
            },
            'user_id': user_id,
            'user_email': session.get('user_email'),
            'user_platform': session.get('user_platform')
        })
    
    # Route de test pour créer une clé sans validation d'email
    @app.route('/api/user/api-keys/test-create', methods=['POST'])
    @login_required
    def test_create_api_key():
        """Route de test pour créer une clé API sans validation préalable."""
        user_id = session.get('user_id')
        
        if not user_id:
            return jsonify({'success': False, 'error': 'User not authenticated'}), 401
        
        try:
            data = request.get_json() or {}
            name = data.get('name', f"Test_Key_{datetime.utcnow().strftime('%Y%m%d_%H%M%S')}")
            scopes = data.get('scopes', 'read')
            
            raw_key, hashed_key = generate_api_key('mf_test')
            
            key_record = create_api_key_in_baserow(app, user_id, name, hashed_key, scopes)
            
            if key_record:
                return jsonify({
                    'success': True,
                    'api_key': {
                        'id': key_record.get('id'),
                        'name': name,
                        'key': raw_key,
                        'created_at': key_record.get('Date_Creation'),
                        'scopes': scopes
                    }
                })
            else:
                return jsonify({'success': False, 'error': 'Failed to create test API key'}), 500
                
        except Exception as e:
            logger.error(f"Error creating test API key: {str(e)}")
            return jsonify({'success': False, 'error': str(e)}), 500
