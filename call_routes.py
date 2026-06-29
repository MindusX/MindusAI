"""
Routes API pour les appels (audio, vidéo) - Mindus Forge.
Endpoints Flask pour la gestion des appels.
Version avec EasyCall Engine - Support du serveur de signalisation.
"""

from flask import Blueprint, request, jsonify, session
import logging
import os

from handlers import login_required
from call_handlers import (
    start_call,
    accept_call,
    reject_call,
    end_call,
    get_call_status,
    get_incoming_calls,
    get_call_history,
    cleanup_stale_calls
)
from models import db, User

logger = logging.getLogger(__name__)

# Création du Blueprint
call_bp = Blueprint('calls', __name__, url_prefix='/api/calls')


# ============================================================
# ROUTES D'APPEL
# ============================================================

@call_bp.route('/start', methods=['POST'])
@login_required
def api_start_call():
    """
    Démarre un nouvel appel.
    
    Body:
        callee_id: ID du destinataire
        call_type: 'audio' ou 'video' (défaut: 'video')
    """
    try:
        caller_id = session.get('user_id')
        data = request.get_json()
        
        callee_id = data.get('callee_id')
        call_type = data.get('call_type', 'video')
        
        if not callee_id:
            return jsonify({'success': False, 'error': 'callee_id is required'}), 400
        
        if call_type not in ['audio', 'video']:
            return jsonify({'success': False, 'error': 'call_type must be audio or video'}), 400
        
        # Vérifier que le destinataire existe
        callee = User.query.get(callee_id)
        if not callee:
            return jsonify({'success': False, 'error': 'User not found'}), 404
        
        # Démarrer l'appel
        call_session = start_call(caller_id, callee_id, call_type)
        
        if not call_session:
            return jsonify({'success': False, 'error': 'Failed to start call'}), 500
        
        return jsonify({
            'success': True,
            'call': call_session,
            'message': f'Call started with {callee.name or callee.username}'
        })
        
    except Exception as e:
        logger.error(f"❌ Erreur api_start_call: {e}")
        return jsonify({'success': False, 'error': str(e)}), 500


@call_bp.route('/<uuid:session_uuid>/accept', methods=['POST'])
@login_required
def api_accept_call(session_uuid):
    """
    Accepte un appel entrant.
    """
    try:
        user_id = session.get('user_id')
        
        call_session = accept_call(str(session_uuid), user_id)
        
        if not call_session:
            return jsonify({'success': False, 'error': 'Call not found or already handled'}), 404
        
        return jsonify({
            'success': True,
            'call': call_session,
            'message': 'Call accepted'
        })
        
    except Exception as e:
        logger.error(f"❌ Erreur api_accept_call: {e}")
        return jsonify({'success': False, 'error': str(e)}), 500


@call_bp.route('/<uuid:session_uuid>/reject', methods=['POST'])
@login_required
def api_reject_call(session_uuid):
    """
    Rejette un appel entrant.
    """
    try:
        user_id = session.get('user_id')
        
        success = reject_call(str(session_uuid), user_id)
        
        if not success:
            return jsonify({'success': False, 'error': 'Call not found or already handled'}), 404
        
        return jsonify({
            'success': True,
            'message': 'Call rejected'
        })
        
    except Exception as e:
        logger.error(f"❌ Erreur api_reject_call: {e}")
        return jsonify({'success': False, 'error': str(e)}), 500


@call_bp.route('/<uuid:session_uuid>/end', methods=['POST'])
@login_required
def api_end_call(session_uuid):
    """
    Termine un appel actif.
    """
    try:
        user_id = session.get('user_id')
        
        success = end_call(str(session_uuid), user_id)
        
        if not success:
            return jsonify({'success': False, 'error': 'Call not found or already ended'}), 404
        
        return jsonify({
            'success': True,
            'message': 'Call ended'
        })
        
    except Exception as e:
        logger.error(f"❌ Erreur api_end_call: {e}")
        return jsonify({'success': False, 'error': str(e)}), 500


@call_bp.route('/<uuid:session_uuid>/status', methods=['GET'])
@login_required
def api_get_call_status(session_uuid):
    """
    Récupère l'état d'un appel.
    """
    try:
        user_id = session.get('user_id')
        
        call_status = get_call_status(str(session_uuid), user_id)
        
        if not call_status:
            return jsonify({'success': False, 'error': 'Call not found'}), 404
        
        return jsonify({
            'success': True,
            'call': call_status
        })
        
    except Exception as e:
        logger.error(f"❌ Erreur api_get_call_status: {e}")
        return jsonify({'success': False, 'error': str(e)}), 500


@call_bp.route('/incoming', methods=['GET'])
@login_required
def api_get_incoming_calls():
    """
    Récupère les appels entrants (ringing) pour l'utilisateur.
    """
    try:
        user_id = session.get('user_id')
        
        calls = get_incoming_calls(user_id)
        
        return jsonify({
            'success': True,
            'calls': calls,
            'count': len(calls)
        })
        
    except Exception as e:
        logger.error(f"❌ Erreur api_get_incoming_calls: {e}")
        return jsonify({'success': False, 'error': str(e)}), 500


@call_bp.route('/history', methods=['GET'])
@login_required
def api_get_call_history():
    """
    Récupère l'historique des appels de l'utilisateur.
    Inclut les appels manqués (missed).
    
    Query params:
        limit: Nombre maximum d'appels (défaut: 50)
    """
    try:
        user_id = session.get('user_id')
        limit = request.args.get('limit', 50, type=int)
        limit = min(limit, 100)
        
        history = get_call_history(user_id, limit)
        
        return jsonify({
            'success': True,
            'history': history,
            'count': len(history)
        })
        
    except Exception as e:
        logger.error(f"❌ Erreur api_get_call_history: {e}")
        return jsonify({'success': False, 'error': str(e)}), 500


@call_bp.route('/cleanup', methods=['POST'])
@login_required
def api_cleanup_calls():
    """
    Nettoie les appels expirés (admin uniquement).
    """
    try:
        user_id = session.get('user_id')
        
        # Vérifier que l'utilisateur est admin
        from handlers import is_admin_user
        if not is_admin_user(user_id):
            return jsonify({'success': False, 'error': 'Admin access required'}), 403
        
        cleaned = cleanup_stale_calls(minutes=5)
        
        return jsonify({
            'success': True,
            'cleaned_count': cleaned,
            'message': f'{cleaned} stale calls cleaned'
        })
        
    except Exception as e:
        logger.error(f"❌ Erreur api_cleanup_calls: {e}")
        return jsonify({'success': False, 'error': str(e)}), 500


# ============================================================
# ROUTE DE SIGNALISATION (WebSocket - EasyCall Engine)
# ============================================================

@call_bp.route('/signaling/info', methods=['GET'])
@login_required
def api_get_signaling_info():
    """
    Retourne les informations de connexion au serveur de signalisation.
    Configuration via variables d'environnement.
    
    Variables d'environnement:
        SIGNALING_URL: URL du serveur de signalisation (défaut: wss://easycall-signaling.onrender.com)
        
    Returns:
        signaling_url: URL WebSocket pour la signalisation
        user_id: ID de l'utilisateur connecté
    """
    try:
        user_id = session.get('user_id')
        
        if not user_id:
            return jsonify({'success': False, 'error': 'User not authenticated'}), 401
        
        # ============================================================
        # URL DU SERVEUR DE SIGNALISATION
        # ============================================================
        # Lecture depuis les variables d'environnement ou valeur par défaut
        signaling_url = os.environ.get(
            'SIGNALING_URL',
            'wss://easycall-signaling.onrender.com'
        )
        
        logger.info(f"🔗 Signaling URL: {signaling_url}")
        logger.info(f"👤 User ID: {user_id}")
        
        return jsonify({
            'success': True,
            'signaling_url': signaling_url,
            'user_id': user_id
        })
        
    except Exception as e:
        logger.error(f"❌ Erreur api_get_signaling_info: {e}")
        return jsonify({'success': False, 'error': str(e)}), 500


# ============================================================
# ROUTE DE TEST
# ============================================================

@call_bp.route('/test', methods=['GET'])
@login_required
def api_test_calls():
    """
    Route de test pour vérifier que le blueprint est bien enregistré.
    """
    return jsonify({
        'success': True,
        'message': 'Calls API is working!',
        'user_id': session.get('user_id')
    })
