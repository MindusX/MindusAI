"""
Routes API pour la gestion des clés API.
Endpoints: GET, POST, DELETE.
"""

from flask import request, jsonify, session
from handlers import login_required
from api_keys_handlers import (
    generate_api_key, create_api_key_in_baserow,
    get_user_api_keys, delete_api_key_in_baserow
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
        
        # POST - Créer une nouvelle clé
        try:
            data = request.get_json()
            name = data.get('name', '').strip()
            
            if not name:
                return jsonify({'success': False, 'error': 'Name is required'}), 400
            
            # Scopes (par défaut: lecture seule)
            scopes = data.get('scopes', 'read')
            
            # Générer la clé
            raw_key, hashed_key = generate_api_key('mf')
            
            # Sauvegarder dans Baserow
            key_record = create_api_key_in_baserow(app, user_id, name, hashed_key, scopes)
            
            if key_record:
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
                return jsonify({'success': False, 'error': 'Error creating API key'}), 500
                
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
                return jsonify({'success': False, 'error': 'API key not found'}), 404
            
            if delete_api_key_in_baserow(app, key_id):
                return jsonify({'success': True})
            else:
                return jsonify({'success': False, 'error': 'Error deleting API key'}), 500
                
        except Exception as e:
            logger.error(f"Error deleting API key: {str(e)}")
            return jsonify({'success': False, 'error': str(e)}), 500
