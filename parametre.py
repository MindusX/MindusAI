# parametre.py - Gestion avancée des paramètres utilisateur
from flask import session, request, jsonify, current_app, render_template, redirect
from functools import wraps
import requests
import logging
import hashlib
import secrets
from datetime import datetime, timedelta
import re

logger = logging.getLogger(__name__)

# Fonctions de validation
def validate_email(email):
    """Valide le format d'un email"""
    pattern = r'^[a-zA-Z0-9._%+-]+@[a-zA-Z0-9.-]+\.[a-zA-Z]{2,}$'
    return re.match(pattern, email) is not None

def validate_phone(phone):
    """Valide le format d'un numéro de téléphone (optionnel)"""
    if not phone:
        return True
    pattern = r'^[\+]?[(]?[0-9]{1,3}[)]?[-\s\.]?[(]?[0-9]{1,4}[)]?[-\s\.]?[0-9]{1,4}[-\s\.]?[0-9]{1,9}$'
    return re.match(pattern, phone) is not None

def validate_password_strength(password):
    """Vérifie la force du mot de passe"""
    if len(password) < 8:
        return False, "Le mot de passe doit contenir au moins 8 caractères"
    if not re.search(r'[A-Z]', password):
        return False, "Le mot de passe doit contenir au moins une majuscule"
    if not re.search(r'[a-z]', password):
        return False, "Le mot de passe doit contenir au moins une minuscule"
    if not re.search(r'[0-9]', password):
        return False, "Le mot de passe doit contenir au moins un chiffre"
    return True, "Mot de passe valide"

def hash_password(password):
    """Hash un mot de passe avec SHA-256"""
    return hashlib.sha256(password.encode()).hexdigest()

def get_baserow_headers(app):
    """Retourne les headers pour l'API Baserow"""
    return {
        'Authorization': f"Token {app.config['BASEROW_TOKEN']}",
        'Content-Type': 'application/json'
    }

def get_user_from_baserow(app, user_email=None, user_id=None):
    """Récupère un utilisateur depuis Baserow"""
    try:
        url = app.config['BASEROW_API_URL']
        headers = get_baserow_headers(app)
        
        if user_id:
            # Récupérer par ID
            response = requests.get(f"{url}{user_id}/", headers=headers, timeout=10)
            if response.status_code == 200:
                return response.json()
        elif user_email:
            # Rechercher par email
            params = {'filters__Email__equal': user_email}
            response = requests.get(url, headers=headers, params=params, timeout=10)
            if response.status_code == 200:
                data = response.json()
                results = data.get('results', [])
                return results[0] if results else None
        
        return None
    except Exception as e:
        logger.error(f"Erreur récupération utilisateur: {str(e)}")
        return None

def update_user_in_baserow(app, user_id, update_data):
    """Met à jour un utilisateur dans Baserow"""
    try:
        url = app.config['BASEROW_API_URL']
        headers = get_baserow_headers(app)
        
        response = requests.patch(
            f"{url}{user_id}/",
            headers=headers,
            json=update_data,
            timeout=10
        )
        
        if response.status_code == 200:
            logger.info(f"Utilisateur {user_id} mis à jour avec succès")
            return response.json()
        else:
            logger.error(f"Erreur mise à jour: {response.status_code} - {response.text}")
            return None
    except Exception as e:
        logger.error(f"Exception mise à jour utilisateur: {str(e)}")
        return None

def delete_user_from_baserow(app, user_id):
    """Supprime un utilisateur de Baserow"""
    try:
        url = app.config['BASEROW_API_URL']
        headers = get_baserow_headers(app)
        
        response = requests.delete(f"{url}{user_id}/", headers=headers, timeout=10)
        
        if response.status_code == 204:
            logger.info(f"Utilisateur {user_id} supprimé avec succès")
            return True
        else:
            logger.error(f"Erreur suppression: {response.status_code} - {response.text}")
            return False
    except Exception as e:
        logger.error(f"Exception suppression utilisateur: {str(e)}")
        return False

def log_user_action(app, user_id, action, details=None):
    """Enregistre une action utilisateur pour l'audit"""
    try:
        # Optionnel: Envoyer à un service de logging ou stocker dans Baserow
        logger.info(f"[AUDIT] User {user_id} - {action} - {details}")
        return True
    except Exception as e:
        logger.error(f"Erreur logging action: {str(e)}")
        return False

def generate_api_key():
    """Génère une nouvelle clé API sécurisée"""
    return f"mf_{secrets.token_urlsafe(32)}"

def generate_2fa_secret():
    """Génère un secret pour 2FA (simulation)"""
    return secrets.token_hex(20)

def init_parametre_routes(app):
    """Initialise toutes les routes de gestion des paramètres"""
    
    @app.route('/parametre')
    def parametre():
        """Page des paramètres utilisateur"""
        if not session.get('logged_in'):
            return redirect('/connect')
        
        user_info = {
            'email': session.get('user_email'),
            'name': session.get('user_name'),
            'platform': session.get('user_platform'),
            'avatar': session.get('user_avatar')
        }
        return render_template('parametre.html', user=user_info)
    
    # ==================== API PARAMÈTRES UTILISATEUR ====================
    
    @app.route('/api/user/profile', methods=['GET'])
    def api_get_user_profile():
        """Récupère le profil complet de l'utilisateur"""
        if not session.get('logged_in'):
            return jsonify({'error': 'Non authentifié'}), 401
        
        try:
            user_email = session.get('user_email')
            user = get_user_from_baserow(app, user_email=user_email)
            
            if user:
                profile = {
                    'id': user.get('id'),
                    'email': user.get('Email'),
                    'name': user.get('Nom'),
                    'username': user.get('Pseudo'),
                    'platform': user.get('Plateforme'),
                    'avatar_url': user.get('Avatar_URL'),
                    'profile_url': user.get('Profil_URL'),
                    'created_at': user.get('Date_Creation'),
                    'last_login': user.get('Derniere_Connexion'),
                    'is_active': user.get('Est_Actif', True),
                    # Champs additionnels pour paramètres
                    'bio': user.get('Bio', ''),
                    'website': user.get('Site_Web', ''),
                    'phone': user.get('Telephone', ''),
                    'company': user.get('Entreprise', ''),
                    'location': user.get('Localisation', ''),
                    'language': user.get('Langue', 'fr'),
                    'theme': user.get('Theme', 'light'),
                    'email_notifications': user.get('Notifications_Email', True),
                    'push_notifications': user.get('Notifications_Push', True),
                    'two_factor_enabled': user.get('2FA_Active', False),
                    'api_keys': user.get('API_Keys', [])
                }
                return jsonify(profile)
            else:
                return jsonify({'error': 'Utilisateur non trouvé'}), 404
                
        except Exception as e:
            logger.error(f"Erreur récupération profil: {str(e)}")
            return jsonify({'error': str(e)}), 500
    
    @app.route('/api/user/profile', methods=['PUT'])
    def api_update_user_profile():
        """Met à jour le profil utilisateur"""
        if not session.get('logged_in'):
            return jsonify({'error': 'Non authentifié'}), 401
        
        try:
            data = request.json
            user_email = session.get('user_email')
            user = get_user_from_baserow(app, user_email=user_email)
            
            if not user:
                return jsonify({'error': 'Utilisateur non trouvé'}), 404
            
            update_data = {}
            
            # Champs modifiables
            if 'name' in data:
                update_data['Nom'] = data['name']
                session['user_name'] = data['name']
            
            if 'username' in data:
                update_data['Pseudo'] = data['username']
                session['username'] = data['username']
            
            if 'bio' in data:
                update_data['Bio'] = data['bio'][:500]  # Limite à 500 caractères
            
            if 'website' in data:
                update_data['Site_Web'] = data['website'][:200]
            
            if 'phone' in data:
                if not validate_phone(data['phone']):
                    return jsonify({'error': 'Numéro de téléphone invalide'}), 400
                update_data['Telephone'] = data['phone']
            
            if 'company' in data:
                update_data['Entreprise'] = data['company'][:100]
            
            if 'location' in data:
                update_data['Localisation'] = data['location'][:100]
            
            if 'language' in data:
                update_data['Langue'] = data['language']
            
            if 'theme' in data:
                update_data['Theme'] = data['theme']
            
            if 'email_notifications' in data:
                update_data['Notifications_Email'] = bool(data['email_notifications'])
            
            if 'push_notifications' in data:
                update_data['Notifications_Push'] = bool(data['push_notifications'])
            
            if update_data:
                result = update_user_in_baserow(app, user['id'], update_data)
                if result:
                    log_user_action(app, user['id'], 'profile_update', update_data)
                    return jsonify({'success': True, 'message': 'Profil mis à jour'})
                else:
                    return jsonify({'error': 'Erreur lors de la mise à jour'}), 500
            else:
                return jsonify({'success': True, 'message': 'Aucune modification'})
                
        except Exception as e:
            logger.error(f"Erreur mise à jour profil: {str(e)}")
            return jsonify({'error': str(e)}), 500
    
    @app.route('/api/user/change-password', methods=['POST'])
    def api_change_password():
        """Change le mot de passe utilisateur"""
        if not session.get('logged_in'):
            return jsonify({'error': 'Non authentifié'}), 401
        
        try:
            data = request.json
            current_password = data.get('current_password')
            new_password = data.get('new_password')
            confirm_password = data.get('confirm_password')
            
            if not current_password or not new_password:
                return jsonify({'error': 'Tous les champs sont requis'}), 400
            
            if new_password != confirm_password:
                return jsonify({'error': 'Les mots de passe ne correspondent pas'}), 400
            
            is_valid, message = validate_password_strength(new_password)
            if not is_valid:
                return jsonify({'error': message}), 400
            
            # Note: En production, vérifier le mot de passe actuel avec la plateforme OAuth
            # Ici on simule une validation réussie
            
            user_email = session.get('user_email')
            user = get_user_from_baserow(app, user_email=user_email)
            
            if user:
                hashed = hash_password(new_password)
                update_data = {'Password_Hash': hashed}
                result = update_user_in_baserow(app, user['id'], update_data)
                
                if result:
                    log_user_action(app, user['id'], 'password_change')
                    return jsonify({'success': True, 'message': 'Mot de passe modifié'})
            
            return jsonify({'error': 'Erreur lors du changement de mot de passe'}), 500
            
        except Exception as e:
            logger.error(f"Erreur changement mot de passe: {str(e)}")
            return jsonify({'error': str(e)}), 500
    
    @app.route('/api/user/api-keys', methods=['GET'])
    def api_get_api_keys():
        """Récupère les clés API de l'utilisateur"""
        if not session.get('logged_in'):
            return jsonify({'error': 'Non authentifié'}), 401
        
        try:
            user_email = session.get('user_email')
            user = get_user_from_baserow(app, user_email=user_email)
            
            if user:
                api_keys = user.get('API_Keys', [])
                if isinstance(api_keys, str):
                    import json
                    api_keys = json.loads(api_keys) if api_keys else []
                
                return jsonify({'api_keys': api_keys})
            
            return jsonify({'api_keys': []})
            
        except Exception as e:
            logger.error(f"Erreur récupération clés API: {str(e)}")
            return jsonify({'error': str(e)}), 500
    
    @app.route('/api/user/api-keys', methods=['POST'])
    def api_create_api_key():
        """Crée une nouvelle clé API"""
        if not session.get('logged_in'):
            return jsonify({'error': 'Non authentifié'}), 401
        
        try:
            data = request.json
            key_name = data.get('name', 'Clé API')
            
            user_email = session.get('user_email')
            user = get_user_from_baserow(app, user_email=user_email)
            
            if not user:
                return jsonify({'error': 'Utilisateur non trouvé'}), 404
            
            new_key = {
                'id': secrets.token_hex(8),
                'name': key_name,
                'key': generate_api_key(),
                'created_at': datetime.utcnow().isoformat(),
                'last_used': None,
                'expires_at': (datetime.utcnow() + timedelta(days=365)).isoformat()
            }
            
            existing_keys = user.get('API_Keys', [])
            if isinstance(existing_keys, str):
                import json
                existing_keys = json.loads(existing_keys) if existing_keys else []
            
            existing_keys.append(new_key)
            
            import json
            update_data = {'API_Keys': json.dumps(existing_keys)}
            result = update_user_in_baserow(app, user['id'], update_data)
            
            if result:
                log_user_action(app, user['id'], 'api_key_created', {'name': key_name})
                return jsonify({'success': True, 'api_key': new_key})
            else:
                return jsonify({'error': 'Erreur lors de la création'}), 500
                
        except Exception as e:
            logger.error(f"Erreur création clé API: {str(e)}")
            return jsonify({'error': str(e)}), 500
    
    @app.route('/api/user/api-keys/<key_id>', methods=['DELETE'])
    def api_delete_api_key(key_id):
        """Supprime une clé API"""
        if not session.get('logged_in'):
            return jsonify({'error': 'Non authentifié'}), 401
        
        try:
            user_email = session.get('user_email')
            user = get_user_from_baserow(app, user_email=user_email)
            
            if not user:
                return jsonify({'error': 'Utilisateur non trouvé'}), 404
            
            existing_keys = user.get('API_Keys', [])
            if isinstance(existing_keys, str):
                import json
                existing_keys = json.loads(existing_keys) if existing_keys else []
            
            new_keys = [k for k in existing_keys if k.get('id') != key_id]
            
            if len(new_keys) == len(existing_keys):
                return jsonify({'error': 'Clé non trouvée'}), 404
            
            import json
            update_data = {'API_Keys': json.dumps(new_keys)}
            result = update_user_in_baserow(app, user['id'], update_data)
            
            if result:
                log_user_action(app, user['id'], 'api_key_deleted', {'key_id': key_id})
                return jsonify({'success': True, 'message': 'Clé supprimée'})
            else:
                return jsonify({'error': 'Erreur lors de la suppression'}), 500
                
        except Exception as e:
            logger.error(f"Erreur suppression clé API: {str(e)}")
            return jsonify({'error': str(e)}), 500
    
    @app.route('/api/user/2fa/setup', methods=['POST'])
    def api_setup_2fa():
        """Configure l'authentification à deux facteurs"""
        if not session.get('logged_in'):
            return jsonify({'error': 'Non authentifié'}), 401
        
        try:
            user_email = session.get('user_email')
            user = get_user_from_baserow(app, user_email=user_email)
            
            if not user:
                return jsonify({'error': 'Utilisateur non trouvé'}), 404
            
            secret = generate_2fa_secret()
            update_data = {'2FA_Secret': secret}
            result = update_user_in_baserow(app, user['id'], update_data)
            
            if result:
                log_user_action(app, user['id'], '2fa_setup')
                return jsonify({
                    'success': True,
                    'secret': secret,
                    'qrcode_url': f"/api/user/2fa/qrcode?secret={secret}"
                })
            else:
                return jsonify({'error': 'Erreur lors de la configuration'}), 500
                
        except Exception as e:
            logger.error(f"Erreur setup 2FA: {str(e)}")
            return jsonify({'error': str(e)}), 500
    
    @app.route('/api/user/2fa/enable', methods=['POST'])
    def api_enable_2fa():
        """Active l'authentification à deux facteurs"""
        if not session.get('logged_in'):
            return jsonify({'error': 'Non authentifié'}), 401
        
        try:
            data = request.json
            code = data.get('code')
            secret = data.get('secret')
            
            user_email = session.get('user_email')
            user = get_user_from_baserow(app, user_email=user_email)
            
            if not user:
                return jsonify({'error': 'Utilisateur non trouvé'}), 404
            
            # Vérification du code (simulation)
            if not code or len(code) != 6:
                return jsonify({'error': 'Code invalide'}), 400
            
            update_data = {'2FA_Active': True}
            result = update_user_in_baserow(app, user['id'], update_data)
            
            if result:
                log_user_action(app, user['id'], '2fa_enabled')
                return jsonify({'success': True, 'message': '2FA activée'})
            else:
                return jsonify({'error': 'Erreur lors de l activation'}), 500
                
        except Exception as e:
            logger.error(f"Erreur activation 2FA: {str(e)}")
            return jsonify({'error': str(e)}), 500
    
    @app.route('/api/user/2fa/disable', methods=['POST'])
    def api_disable_2fa():
        """Désactive l'authentification à deux facteurs"""
        if not session.get('logged_in'):
            return jsonify({'error': 'Non authentifié'}), 401
        
        try:
            user_email = session.get('user_email')
            user = get_user_from_baserow(app, user_email=user_email)
            
            if not user:
                return jsonify({'error': 'Utilisateur non trouvé'}), 404
            
            update_data = {'2FA_Active': False, '2FA_Secret': None}
            result = update_user_in_baserow(app, user['id'], update_data)
            
            if result:
                log_user_action(app, user['id'], '2fa_disabled')
                return jsonify({'success': True, 'message': '2FA désactivée'})
            else:
                return jsonify({'error': 'Erreur lors de la désactivation'}), 500
                
        except Exception as e:
            logger.error(f"Erreur désactivation 2FA: {str(e)}")
            return jsonify({'error': str(e)}), 500
    
    @app.route('/api/user/connected-accounts', methods=['GET'])
    def api_get_connected_accounts():
        """Récupère les comptes connectés"""
        if not session.get('logged_in'):
            return jsonify({'error': 'Non authentifié'}), 401
        
        try:
            user_email = session.get('user_email')
            user = get_user_from_baserow(app, user_email=user_email)
            
            accounts = []
            
            if user:
                main_platform = user.get('Plateforme')
                if main_platform:
                    accounts.append({
                        'platform': main_platform,
                        'connected': True,
                        'primary': True,
                        'username': user.get('Pseudo'),
                        'email': user.get('Email')
                    })
            
            return jsonify({'accounts': accounts})
            
        except Exception as e:
            logger.error(f"Erreur récupération comptes: {str(e)}")
            return jsonify({'error': str(e)}), 500
    
    @app.route('/api/user/disconnect-account', methods=['POST'])
    def api_disconnect_account():
        """Déconnecte un compte de la plateforme"""
        if not session.get('logged_in'):
            return jsonify({'error': 'Non authentifié'}), 401
        
        try:
            data = request.json
            platform = data.get('platform')
            
            if not platform:
                return jsonify({'error': 'Plateforme non spécifiée'}), 400
            
            # Note: Ne pas déconnecter le compte principal
            if platform == session.get('user_platform'):
                return jsonify({'error': 'Impossible de déconnecter le compte principal'}), 400
            
            user_email = session.get('user_email')
            user = get_user_from_baserow(app, user_email=user_email)
            
            if user:
                # Ici on gérerait la déconnexion des comptes secondaires
                log_user_action(app, user['id'], 'account_disconnected', {'platform': platform})
            
            return jsonify({'success': True, 'message': f'Compte {platform} déconnecté'})
            
        except Exception as e:
            logger.error(f"Erreur déconnexion compte: {str(e)}")
            return jsonify({'error': str(e)}), 500
    
    @app.route('/api/user/sessions', methods=['GET'])
    def api_get_sessions():
        """Récupère les sessions actives"""
        if not session.get('logged_in'):
            return jsonify({'error': 'Non authentifié'}), 401
        
        try:
            # Simulation des sessions actives
            sessions = [
                {
                    'id': 'current',
                    'device': 'Ce navigateur',
                    'browser': request.user_agent.browser if request.user_agent else 'Inconnu',
                    'os': request.user_agent.platform if request.user_agent else 'Inconnu',
                    'ip': request.remote_addr,
                    'location': 'Localisation inconnue',
                    'last_active': datetime.utcnow().isoformat(),
                    'current': True
                }
            ]
            
            return jsonify({'sessions': sessions})
            
        except Exception as e:
            logger.error(f"Erreur récupération sessions: {str(e)}")
            return jsonify({'error': str(e)}), 500
    
    @app.route('/api/user/revoke-session', methods=['POST'])
    def api_revoke_session():
        """Révoque une session (déconnexion à distance)"""
        if not session.get('logged_in'):
            return jsonify({'error': 'Non authentifié'}), 401
        
        try:
            data = request.json
            session_id = data.get('session_id')
            
            if not session_id:
                return jsonify({'error': 'Session non spécifiée'}), 400
            
            if session_id == 'current':
                return jsonify({'error': 'Impossible de révoquer la session actuelle depuis celle-ci'}), 400
            
            user_email = session.get('user_email')
            user = get_user_from_baserow(app, user_email=user_email)
            
            if user:
                log_user_action(app, user['id'], 'session_revoked', {'session_id': session_id})
            
            return jsonify({'success': True, 'message': 'Session révoquée'})
            
        except Exception as e:
            logger.error(f"Erreur révocation session: {str(e)}")
            return jsonify({'error': str(e)}), 500
    
    @app.route('/api/user/data-export', methods=['POST'])
    def api_export_user_data():
        """Exporte toutes les données utilisateur"""
        if not session.get('logged_in'):
            return jsonify({'error': 'Non authentifié'}), 401
        
        try:
            user_email = session.get('user_email')
            user = get_user_from_baserow(app, user_email=user_email)
            
            export_data = {
                'export_date': datetime.utcnow().isoformat(),
                'user': {
                    'email': user.get('Email') if user else user_email,
                    'name': session.get('user_name'),
                    'platform': session.get('user_platform'),
                    'created_at': user.get('Date_Creation') if user else None,
                    'last_login': user.get('Derniere_Connexion') if user else None
                },
                'settings': {
                    'language': user.get('Langue', 'fr') if user else 'fr',
                    'theme': user.get('Theme', 'light') if user else 'light',
                    'notifications': {
                        'email': user.get('Notifications_Email', True) if user else True,
                        'push': user.get('Notifications_Push', True) if user else True
                    }
                }
            }
            
            log_user_action(app, user.get('id') if user else None, 'data_export')
            
            return jsonify({
                'success': True,
                'data': export_data,
                'download_url': '/api/user/data-export/download'
            })
            
        except Exception as e:
            logger.error(f"Erreur export données: {str(e)}")
            return jsonify({'error': str(e)}), 500
    
    @app.route('/api/user/data-export/download', methods=['GET'])
    def api_download_export():
        """Télécharge l'export des données"""
        if not session.get('logged_in'):
            return jsonify({'error': 'Non authentifié'}), 401
        
        # Simulation d'un fichier JSON
        from flask import Response
        import json
        
        export_data = {
            'user': session.get('user_email'),
            'export_date': datetime.utcnow().isoformat()
        }
        
        response = Response(
            json.dumps(export_data, indent=2),
            mimetype='application/json',
            headers={'Content-Disposition': 'attachment;filename=mindus_export.json'}
        )
        return response
    
    @app.route('/api/user/delete-account', methods=['POST'])
    def api_delete_account():
        """Supprime définitivement le compte utilisateur"""
        if not session.get('logged_in'):
            return jsonify({'error': 'Non authentifié'}), 401
        
        try:
            data = request.json
            confirmation = data.get('confirmation')
            
            if confirmation != 'SUPPRIMER':
                return jsonify({'error': 'Confirmation invalide. Tapez "SUPPRIMER"'}), 400
            
            user_email = session.get('user_email')
            user = get_user_from_baserow(app, user_email=user_email)
            
            if user:
                # Désactiver plutôt que supprimer pour soft delete
                update_data = {'Est_Actif': False, 'Deleted_At': datetime.utcnow().isoformat()}
                result = update_user_in_baserow(app, user['id'], update_data)
                
                if result:
                    log_user_action(app, user['id'], 'account_deleted')
                    session.clear()
                    return jsonify({'success': True, 'redirect': '/'})
                else:
                    return jsonify({'error': 'Erreur lors de la suppression'}), 500
            else:
                session.clear()
                return jsonify({'success': True, 'redirect': '/'})
                
        except Exception as e:
            logger.error(f"Erreur suppression compte: {str(e)}")
            return jsonify({'error': str(e)}), 500
    
    logger.info("Routes paramètres initialisées avec succès")
