"""
Routes API pour la gestion des clés API.
Endpoints: GET, POST, DELETE.
"""

from flask import request, jsonify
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
            return jsonify({'success': False, 'error': 'Utilisateur non authentifié'}), 401
        
        if request.method == 'GET':
            keys = get_user_api_keys(app, user_id)
            return jsonify({'success': True, 'api_keys': keys})
        
        # POST - Créer une nouvelle clé
        try:
            data = request.get_json()
            name = data.get('name', '').strip()
            
            if not name:
                return jsonify({'success': False, 'error': 'Nom requis'}), 400
            
            # Générer la clé
            raw_key, hashed_key = generate_api_key('mf')
            
            # Scopes (par défaut: lecture seule)
            scopes = data.get('scopes', ['read'])
            
            # Sauvegarder dans Baserow
            key_record = create_api_key_in_baserow(app, user_id, name, hashed_key, scopes)
            
            if key_record:
                return jsonify({
                    'success': True,
                    'api_key': {
                        'id': key_record.get('id'),
                        'name': name,
                        'key': raw_key,  # On retourne la clé brute une seule fois
                        'created_at': key_record.get('Date_Creation'),
                        'scopes': scopes
                    }
                })
            else:
                return jsonify({'success': False, 'error': 'Erreur lors de la création'}), 500
                
        except Exception as e:
            logger.error(f"Erreur création clé API: {str(e)}")
            return jsonify({'success': False, 'error': str(e)}), 500
    
    @app.route('/api/user/api-keys/<int:key_id>', methods=['DELETE'])
    @login_required
    def delete_user_api_key(key_id):
        """Supprime une clé API."""
        user_id = session.get('user_id')
        
        if not user_id:
            return jsonify({'success': False, 'error': 'Utilisateur non authentifié'}), 401
        
        try:
            # Vérifier que la clé appartient bien à l'utilisateur
            keys = get_user_api_keys(app, user_id)
            key_ids = [k.get('id') for k in keys]
            
            if key_id not in key_ids:
                return jsonify({'success': False, 'error': 'Clé non trouvée'}), 404
            
            if delete_api_key_in_baserow(app, key_id):
                return jsonify({'success': True})
            else:
                return jsonify({'success': False, 'error': 'Erreur lors de la suppression'}), 500
                
        except Exception as e:
            logger.error(f"Erreur suppression clé API: {str(e)}")
            return jsonify({'success': False, 'error': str(e)}), 500
