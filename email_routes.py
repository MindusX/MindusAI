"""
Email Routes - Routes API pour la gestion des emails
Contient uniquement les endpoints Flask
"""

from flask import request, jsonify, session
from handlers import login_required
from email_handlers import (
    get_user_email_from_baserow,
    save_user_email_to_baserow,
    sync_email_to_session,
    refresh_user_session_email,
    update_user_email
)
import logging
from email_registry import EmailAlreadyUsed

logger = logging.getLogger(__name__)


def init_email_routes(app):
    """Initialise toutes les routes de gestion des emails"""
    
    @app.route('/api/user/email', methods=['GET', 'PUT'])
    @login_required
    def user_email():
        """Récupère ou met à jour l'email de l'utilisateur"""
        user_id = session.get('user_id')
        
        if request.method == 'GET':
            # Rafraîchir l'email depuis Baserow
            refresh_user_session_email(app, session)
            
            user_email = session.get('user_email', '')
            is_noreply = '@users.noreply.github.com' in user_email if user_email else False
            
            logger.info(f"GET email - Email: {user_email if not is_noreply else 'None'}")
            
            return jsonify({
                'success': True,
                'email': user_email if not is_noreply else None,
                'has_custom_email': session.get('has_custom_email', False),
                'needs_update': is_noreply or not user_email
            })
        
        # PUT - Mettre à jour l'email
        try:
            data = request.get_json()
            new_email = data.get('email', '').strip()
            
            if not new_email or '@' not in new_email:
                return jsonify({'success': False, 'error': 'Invalid email address'}), 400
            
            if not user_id:
                return jsonify({'success': False, 'error': 'User not authenticated'}), 401

            # Un compte créé avec e-mail + mot de passe : l'adresse EST l'identifiant de connexion. Elle ne se change pas
            # d'un simple clic (il faudrait revérifier la nouvelle adresse) : on refuse plutôt que de casser la connexion.
            if session.get('account_platform') == 'email':
                return jsonify({'success': False, 'code': 'email_is_login',
                                'error': 'Your email address is your sign-in identifier and cannot be changed here.'}), 400

            # Cette fonction met à jour PostgreSQL ET la session (compte retrouvé par identifiant)
            try:
                success = update_user_email(app, session, user_id, None, new_email)
            except EmailAlreadyUsed:
                return jsonify({'success': False, 'code': 'email_in_use',
                                'error': 'This email address is already used by another account.'}), 409
            
            if success:
                logger.info(f"Email mis à jour avec succès: {new_email}")
                # Retourner l'email depuis la session (qui vient d'être mise à jour)
                return jsonify({'success': True, 'email': session.get('user_email')})
            else:
                return jsonify({'success': False, 'error': 'Error saving email'}), 500
                
        except Exception as e:
            logger.error(f"Error updating email: {str(e)}")
            return jsonify({'success': False, 'error': str(e)}), 500
    
    @app.route('/api/user/check-email')
    @login_required
    def check_user_email():
        """Vérifie si l'utilisateur a un email valide"""
        user_id = session.get('user_id')
        
        # Rafraîchir l'email depuis Baserow
        if user_id:
            refresh_user_session_email(app, session)
        
        user_email = session.get('user_email', '')
        has_custom_email = session.get('has_custom_email', False)
        
        is_noreply = '@users.noreply.github.com' in user_email if user_email else False
        needs_email = is_noreply or not user_email or user_email == ''
        
        logger.info(f"Check email - needs_email: {needs_email}, email: {user_email if not is_noreply else 'noreply'}")
        
        return jsonify({
            'needs_email': needs_email,
            'has_custom_email': has_custom_email,
            'current_email': user_email if user_email and not is_noreply else None
        })
    
    @app.route('/api/user/email/refresh')
    @login_required
    def refresh_email():
        """Force le rafraîchissement de l'email depuis Baserow"""
        user_id = session.get('user_id')
        
        if not user_id:
            return jsonify({'success': False, 'error': 'User not authenticated'}), 401
        
        success = refresh_user_session_email(app, session)
        
        if success:
            return jsonify({
                'success': True,
                'email': session.get('user_email'),
                'has_custom_email': session.get('has_custom_email', False)
            })
        else:
            return jsonify({'success': False, 'error': 'No email found'}), 404
    
    @app.route('/api/user/email/debug')
    @login_required
    def debug_email():
        """Route de debug pour voir l'email dans Baserow et la session"""
        user_id = session.get('user_id')
        
        if not user_id:
            return jsonify({'success': False, 'error': 'User not authenticated'}), 401
        
        from handlers import get_user_full_profile
        profile = get_user_full_profile(app, user_id)
        
        return jsonify({
            'user_id': user_id,
            'session_email': session.get('user_email'),
            'session_has_custom': session.get('has_custom_email', False),
            'baserow_profile': {
                'Email': profile.get('Email') if profile else None,
                'Custom_Email': profile.get('Custom_Email') if profile else None,
                'Email_Configured': profile.get('Email_Configured') if profile else None
            } if profile else None
        })
