"""
Routes API pour la gestion dynamique des paramètres utilisateur.
Endpoints: GET, PUT pour profil, notifications, préférences.
"""

from flask import request, jsonify, session
from handlers import login_required
from settings_handlers import (
    get_user_settings_from_baserow,
    update_user_settings_in_baserow,
    get_default_settings
)
import logging

logger = logging.getLogger(__name__)


def init_settings_routes(app):
    """Initialise les routes de gestion des paramètres."""
    
    @app.route('/api/user/profile', methods=['GET', 'PUT'])
    @login_required
    def user_profile():
        """Récupère ou met à jour le profil utilisateur."""
        user_id = session.get('user_id')
        user_baserow_id = session.get('user_id')
        
        if not user_id:
            return jsonify({'success': False, 'error': 'Non authentifié'}), 401
        
        if request.method == 'GET':
            settings = get_user_settings_from_baserow(app, user_baserow_id)
            
            if not settings:
                # Retourner les valeurs de session par défaut
                return jsonify({
                    'success': True,
                    'name': session.get('user_name', ''),
                    'username': session.get('user_name', ''),
                    'platform': session.get('user_platform', ''),
                    'email': session.get('user_email', ''),
                    'has_custom_email': session.get('has_custom_email', False),
                    'bio': session.get('user_bio', ''),
                    'website': session.get('user_website', ''),
                    'company': session.get('user_company', ''),
                    'location': session.get('user_location', ''),
                    'phone': session.get('user_phone', ''),
                    'email_notifications': session.get('email_notifications', True),
                    'push_notifications': session.get('push_notifications', True),
                    'two_factor_enabled': session.get('two_factor_enabled', False),
                    'default_model': session.get('default_model', 'openrouter/free'),
                    'theme': session.get('theme', 'light'),
                    'language': session.get('language', 'en'),
                    'code_editor_theme': session.get('code_editor_theme', 'vs-dark'),
                    'auto_save': session.get('auto_save', True),
                    'max_tokens': session.get('max_tokens', 4096),
                    'temperature': session.get('temperature', 0.7)
                })
            
            return jsonify({
                'success': True,
                'name': settings.get('Nom', ''),
                'username': settings.get('Pseudo', ''),
                'platform': settings.get('Plateforme', ''),
                'email': settings.get('Email', ''),
                'has_custom_email': settings.get('Email_Configured', False),
                'bio': settings.get('Bio', ''),
                'website': settings.get('Website', ''),
                'company': settings.get('Company', ''),
                'location': settings.get('Location', ''),
                'phone': settings.get('Phone', ''),
                'email_notifications': settings.get('Email_Notifications', True),
                'push_notifications': settings.get('Push_Notifications', True),
                'two_factor_enabled': settings.get('Two_Factor_Enabled', False),
                'default_model': settings.get('Default_Model', 'openrouter/free'),
                'theme': settings.get('Theme', 'light'),
                'language': settings.get('Language', 'en'),
                'code_editor_theme': settings.get('Code_Editor_Theme', 'vs-dark'),
                'auto_save': settings.get('Auto_Save', True),
                'max_tokens': settings.get('Max_Tokens', 4096),
                'temperature': settings.get('Temperature', 0.7)
            })
        
        # PUT - Mettre à jour le profil
        try:
            data = request.get_json()
            update_data = {}
            
            # Mapper les champs frontend -> Baserow
            field_mapping = {
                'name': 'Nom',
                'bio': 'Bio',
                'website': 'Website',
                'company': 'Company',
                'location': 'Location',
                'phone': 'Phone',
                'email_notifications': 'Email_Notifications',
                'push_notifications': 'Push_Notifications',
                'default_model': 'Default_Model',
                'theme': 'Theme',
                'language': 'Language',
                'code_editor_theme': 'Code_Editor_Theme',
                'auto_save': 'Auto_Save',
                'max_tokens': 'Max_Tokens',
                'temperature': 'Temperature'
            }
            
            for frontend_field, baserow_field in field_mapping.items():
                if frontend_field in data:
                    update_data[baserow_field] = data[frontend_field]
                    # Mettre à jour la session
                    session[frontend_field] = data[frontend_field]
            
            if update_data:
                success = update_user_settings_in_baserow(app, user_id, update_data)
                if success:
                    return jsonify({'success': True})
                else:
                    return jsonify({'success': False, 'error': 'Erreur sauvegarde'}), 500
            
            return jsonify({'success': True})
            
        except Exception as e:
            logger.error(f"Erreur mise à jour profil: {str(e)}")
            return jsonify({'success': False, 'error': str(e)}), 500
    
    @app.route('/api/user/notifications', methods=['GET', 'PUT'])
    @login_required
    def user_notifications():
        """Gère les préférences de notifications."""
        if request.method == 'GET':
            return jsonify({
                'success': True,
                'email_notifications': session.get('email_notifications', True),
                'push_notifications': session.get('push_notifications', True)
            })
        
        try:
            data = request.get_json()
            if 'email_notifications' in data:
                session['email_notifications'] = data['email_notifications']
            if 'push_notifications' in data:
                session['push_notifications'] = data['push_notifications']
            
            # Mettre à jour Baserow
            user_id = session.get('user_id')
            if user_id:
                update_data = {}
                if 'email_notifications' in data:
                    update_data['Email_Notifications'] = data['email_notifications']
                if 'push_notifications' in data:
                    update_data['Push_Notifications'] = data['push_notifications']
                update_user_settings_in_baserow(app, user_id, update_data)
            
            return jsonify({'success': True})
            
        except Exception as e:
            logger.error(f"Erreur mise à jour notifications: {str(e)}")
            return jsonify({'success': False, 'error': str(e)}), 500
    
    @app.route('/api/user/preferences', methods=['GET', 'PUT'])
    @login_required
    def user_preferences():
        """Gère les préférences utilisateur (thème, langue, éditeur)."""
        if request.method == 'GET':
            return jsonify({
                'success': True,
                'default_model': session.get('default_model', 'openrouter/free'),
                'theme': session.get('theme', 'light'),
                'language': session.get('language', 'en'),
                'code_editor_theme': session.get('code_editor_theme', 'vs-dark'),
                'auto_save': session.get('auto_save', True),
                'max_tokens': session.get('max_tokens', 4096),
                'temperature': session.get('temperature', 0.7)
            })
        
        try:
            data = request.get_json()
            preference_fields = ['default_model', 'theme', 'language', 'code_editor_theme', 'auto_save', 'max_tokens', 'temperature']
            
            update_data = {}
            for field in preference_fields:
                if field in data:
                    session[field] = data[field]
                    # Mapper pour Baserow
                    if field == 'default_model':
                        update_data['Default_Model'] = data[field]
                    elif field == 'theme':
                        update_data['Theme'] = data[field]
                    elif field == 'language':
                        update_data['Language'] = data[field]
                    elif field == 'code_editor_theme':
                        update_data['Code_Editor_Theme'] = data[field]
                    elif field == 'auto_save':
                        update_data['Auto_Save'] = data[field]
                    elif field == 'max_tokens':
                        update_data['Max_Tokens'] = data[field]
                    elif field == 'temperature':
                        update_data['Temperature'] = data[field]
            
            if update_data:
                user_id = session.get('user_id')
                if user_id:
                    update_user_settings_in_baserow(app, user_id, update_data)
            
            return jsonify({'success': True})
            
        except Exception as e:
            logger.error(f"Erreur mise à jour préférences: {str(e)}")
            return jsonify({'success': False, 'error': str(e)}), 500
    
    @app.route('/api/user/sessions')
    @login_required
    def user_sessions():
        """Récupère les sessions actives."""
        # Pour l'instant, retourner la session actuelle
        return jsonify({
            'success': True,
            'sessions': [{
                'id': 'current',
                'device': 'Current browser',
                'browser': request.user_agent.browser,
                'os': request.user_agent.platform,
                'ip': request.remote_addr,
                'last_active': datetime.utcnow().isoformat(),
                'current': True
            }]
        })
    
    @app.route('/api/user/revoke-session', methods=['POST'])
    @login_required
    def revoke_session():
        """Révoque une session (déconnexion à distance)."""
        # À implémenter avec une table de sessions
        return jsonify({'success': True, 'message': 'Session révoquée'})
    
    @app.route('/api/user/data-export', methods=['POST'])
    @login_required
    def export_user_data():
        """Exporte toutes les données utilisateur."""
        user_id = session.get('user_id')
        user_email = session.get('user_email')
        
        # Récupérer toutes les données
        user_settings = get_user_settings_from_baserow(app, user_id)
        api_keys = get_user_api_keys(app, user_id)
        
        export_data = {
            'user': {
                'id': user_id,
                'email': user_email,
                'name': session.get('user_name'),
                'platform': session.get('user_platform'),
                'created_at': session.get('created_at')
            },
            'settings': user_settings,
            'api_keys': api_keys,
            'export_date': datetime.utcnow().isoformat()
        }
        
        # Générer un fichier JSON et retourner l'URL
        # (implémentation simplifiée)
        return jsonify({
            'success': True,
            'download_url': '#',
            'message': 'Export feature coming soon'
        })
    
    @app.route('/api/user/delete-account', methods=['POST'])
    @login_required
    def delete_account():
        """Supprime le compte utilisateur."""
        confirmation = request.get_json().get('confirmation', '')
        
        if confirmation != 'DELETE':
            return jsonify({'success': False, 'error': 'Confirmation invalide'}), 400
        
        # À implémenter: suppression des données dans Baserow
        return jsonify({'success': True, 'redirect': '/auth/logout'})
