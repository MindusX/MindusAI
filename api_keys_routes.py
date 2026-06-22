"""
Routes API pour la gestion des clés API.
Endpoints: GET, POST, DELETE.
AVEC NOTIFICATIONS POUR LA CRÉATION DE CLÉS API.
"""

from flask import request, jsonify, session
from handlers import login_required
from api_keys_handlers import (
    generate_api_key, create_api_key_in_baserow,
    get_user_api_keys, delete_api_key_in_baserow,
    get_api_keys_table_structure,
    create_api_key_notification  # 🔥 NOUVEAU IMPORT
)
from datetime import datetime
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
            if not request.is_json:
                return jsonify({'success': False, 'error': 'Content-Type must be application/json'}), 400
                
            data = request.get_json()
            if not data:
                return jsonify({'success': False, 'error': 'No data received'}), 400
            
            name = data.get('name', '').strip()
            
            if not name:
                return jsonify({'success': False, 'error': 'Name is required'}), 400
            
            scopes = data.get('scopes', 'read')
            
            # Vérifier la configuration
            api_keys_table_id = app.config.get('BASEROW_API_KEYS_TABLE_ID')
            if not api_keys_table_id:
                logger.error("BASEROW_API_KEYS_TABLE_ID not configured")
                return jsonify({
                    'success': False, 
                    'error': 'API Keys feature is not configured. Please set BASEROW_API_KEYS_TABLE_ID environment variable.'
                }), 500
            
            logger.info(f"Creating API key for user {user_id} - Name: {name}, Scopes: {scopes}")
            
            raw_key, hashed_key = generate_api_key('mf')
            
            key_record = create_api_key_in_baserow(app, user_id, name, hashed_key, scopes)
            
            if key_record:
                logger.info(f"API key created successfully: ID={key_record.get('id')}")
                
                # 🔥 LA NOTIFICATION EST DÉJÀ CRÉÉE DANS create_api_key_in_baserow
                # Mais on peut aussi la créer ici si on préfère
                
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
                logger.error("Failed to create API key in Baserow")
                return jsonify({
                    'success': False, 
                    'error': 'Error creating API key. Please check the database structure.'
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
            keys = get_user_api_keys(app, user_id)
            key_ids = [k.get('id') for k in keys]
            
            if key_id not in key_ids:
                return jsonify({'success': False, 'error': 'API key not found'}), 404
            
            if delete_api_key_in_baserow(app, key_id):
                return jsonify({'success': True})
            else:
                return jsonify({'success': False, 'error': 'Error deleting API key'}), 500
                
        except Exception as e:
            logger.error(f"Error deleting API key: {str(e)}")
            return jsonify({'success': False, 'error': str(e)}), 500
    
    # Route de debug pour voir la structure de la table
    @app.route('/api/debug/api-keys-structure')
    @login_required
    def debug_api_keys_structure():
        """Debug: Affiche la structure de la table des clés API."""
        try:
            structure = get_api_keys_table_structure(app)
            return jsonify({
                'success': True,
                'structure': structure,
                'user_id': session.get('user_id'),
                'user_email': session.get('user_email')
            })
        except Exception as e:
            return jsonify({'success': False, 'error': str(e)}), 500
    
    # Route de test simplifiée
    @app.route('/api/user/api-keys/test', methods=['POST'])
    @login_required
    def test_create_api_key():
        """Route de test pour diagnostiquer le problème."""
        user_id = session.get('user_id')
        
        if not user_id:
            return jsonify({'success': False, 'error': 'User not authenticated'}), 401
        
        try:
            from api_keys_handlers import get_table_fields
            import requests
            
            api_keys_table_id = app.config.get('BASEROW_API_KEYS_TABLE_ID')
            
            # Récupérer les champs de la table
            fields = get_table_fields(app, api_keys_table_id)
            
            # Tester la création avec différents formats
            test_results = {
                'table_id': api_keys_table_id,
                'fields': fields,
                'tests': []
            }
            
            # Test 1: Sans user_id
            raw_key, hashed_key = generate_api_key('test')
            url = f"https://api.baserow.io/api/database/rows/table/{api_keys_table_id}/"
            headers = {
                'Authorization': f"Token {app.config['BASEROW_TOKEN']}",
                'Content-Type': 'application/json'
            }
            
            data_no_user = {
                'Nom': 'Test_Key',
                'Hashed_Key': hashed_key,
                'Scopes': 'read',
                'Statut': 'active',
                'Date_Creation': datetime.utcnow().isoformat()
            }
            
            response = requests.post(url, headers=headers, json=data_no_user, timeout=30)
            test_results['tests'].append({
                'name': 'Sans user_id',
                'status': response.status_code,
                'response': response.text[:200] if response.text else None,
                'success': response.status_code in [200, 201]
            })
            
            return jsonify({
                'success': True,
                'test_results': test_results,
                'recommendation': 'Check the "fields" array to see what column names are expected. The user_id field might have a different name like "User" or "user" or be a link field.'
            })
            
        except Exception as e:
            return jsonify({'success': False, 'error': str(e)}), 500
