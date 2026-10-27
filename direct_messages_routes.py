"""
Routes API pour la messagerie directe (Direct Messages) - Mindus Forge
Endpoints Flask pour la gestion des conversations et messages entre utilisateurs.
"""

import re
from functools import wraps
from urllib.parse import quote

from flask import Blueprint, request, jsonify, session, Response
import logging
from datetime import datetime

from handlers import login_required
from direct_messages_handlers import (
    search_users,
    get_or_create_direct_conversation,
    get_user_direct_conversations,
    get_direct_conversation_details,
    delete_direct_conversation_for_user,
    send_direct_message,
    get_conversation_messages,
    mark_conversation_as_read,
    get_unread_direct_message_count,
    get_unread_conversations_count,
    get_sync_state,
    touch_user_presence,
    # 🆕 médias
    send_media_message,
    get_attachment_for_user,
    read_attachment_bytes,
    media_limits,
    MEDIA_KINDS,
    MB,
)
# ============================================================
# ✅ CORRECTION : Ajout des imports manquants
# ============================================================
from models import db, User, DirectConversation, DirectMessage
from models_social import CALL_EVENT_PREFIX, MEDIA_EVENT_PREFIX

logger = logging.getLogger(__name__)

# Création du Blueprint
dm_bp = Blueprint('direct_messages', __name__, url_prefix='/api/messages')

def _is_reserved_content(text):
    """Les préfixes ::call:: et ::media:: sont réservés au serveur (cartes d'appel / de média)."""
    t = (text or '').lstrip()
    return t.startswith(CALL_EVENT_PREFIX) or t.startswith(MEDIA_EVENT_PREFIX)


def api_login_required(f):
    """Comme login_required, mais répond en JSON 401 (au lieu d'une redirection HTML) pour fetch()."""
    @wraps(f)
    def wrapper(*args, **kwargs):
        if not session.get('user_id'):
            return jsonify({'success': False, 'error': 'Not authenticated', 'code': 'auth'}), 401
        return f(*args, **kwargs)
    return wrapper



# ============================================================
# ROUTES DE RECHERCHE D'UTILISATEURS
# ============================================================

@dm_bp.route('/users/search', methods=['GET'])
@login_required
def api_search_users():
    """
    Recherche des utilisateurs par nom, username ou email.
    Utilisé pour la fonction "Nouveau message".
    
    Query params:
        q: Terme de recherche (minimum 2 caractères)
        limit: Nombre maximum de résultats (défaut: 20)
    """
    try:
        user_id = session.get('user_id')
        query = request.args.get('q', '').strip()
        limit = request.args.get('limit', 20, type=int)
        limit = min(limit, 50)  # Sécurité
        
        if not query or len(query) < 2:
            return jsonify({'success': True, 'users': [], 'message': 'Minimum 2 characters'})
        
        users = search_users(query, user_id, limit)
        
        return jsonify({
            'success': True,
            'users': users,
            'count': len(users)
        })
        
    except Exception as e:
        logger.error(f"❌ Erreur api_search_users: {e}")
        return jsonify({'success': False, 'error': str(e)}), 500


# ============================================================
# ROUTES POUR LES CONVERSATIONS
# ============================================================

@dm_bp.route('/conversations', methods=['GET'])
@login_required
def api_get_conversations():
    """
    Récupère toutes les conversations de l'utilisateur.
    Triées par le dernier message.
    """
    try:
        user_id = session.get('user_id')
        
        if not user_id:
            return jsonify({'success': False, 'error': 'User not authenticated'}), 401
        
        conversations = get_user_direct_conversations(user_id)
        
        return jsonify({
            'success': True,
            'conversations': conversations,
            'count': len(conversations)
        })
        
    except Exception as e:
        logger.error(f"❌ Erreur api_get_conversations: {e}")
        return jsonify({'success': False, 'error': str(e)}), 500


@dm_bp.route('/conversations/start', methods=['POST'])
@login_required
def api_start_conversation():
    """
    Démarre une nouvelle conversation ou en récupère une existante.
    Envoie le premier message.
    
    Body:
        receiver_id: ID du destinataire
        message: Message initial (optionnel)
    """
    try:
        sender_id = session.get('user_id')
        data = request.get_json()
        
        receiver_id = data.get('receiver_id')
        initial_message = data.get('message', '').strip()

        if _is_reserved_content(initial_message):
            return jsonify({'success': False, 'error': 'Invalid message'}), 400
        
        if not receiver_id:
            return jsonify({'success': False, 'error': 'receiver_id is required'}), 400
        
        # Empêcher l'auto-envoi
        if int(receiver_id) == sender_id:
            return jsonify({'success': False, 'error': 'You cannot start a conversation with yourself'}), 400
        
        # Vérifier que le destinataire existe
        receiver = User.query.get(receiver_id)
        if not receiver:
            return jsonify({'success': False, 'error': 'User not found'}), 404
        
        # Récupérer ou créer la conversation
        conversation = get_or_create_direct_conversation(sender_id, receiver_id)
        
        if not conversation:
            return jsonify({'success': False, 'error': 'Failed to create conversation'}), 500
        
        # Si un message initial est fourni, l'envoyer
        sent_message = None
        if initial_message:
            sent_message = send_direct_message(sender_id, receiver_id, initial_message)
            
            if not sent_message:
                return jsonify({
                    'success': False, 
                    'error': 'Failed to send message',
                    'conversation': conversation
                }), 500
        
        return jsonify({
            'success': True,
            'conversation': conversation,
            'message': sent_message,
            'message_sent': bool(sent_message)
        })
        
    except Exception as e:
        logger.error(f"❌ Erreur api_start_conversation: {e}")
        import traceback
        traceback.print_exc()
        return jsonify({'success': False, 'error': str(e)}), 500


@dm_bp.route('/conversations/<conversation_uuid>', methods=['GET'])
@login_required
def api_get_conversation(conversation_uuid):
    """
    Récupère les détails d'une conversation spécifique.
    """
    try:
        user_id = session.get('user_id')
        
        if not user_id:
            return jsonify({'success': False, 'error': 'User not authenticated'}), 401
        
        conversation = get_direct_conversation_details(user_id, conversation_uuid)
        
        if not conversation:
            return jsonify({'success': False, 'error': 'Conversation not found'}), 404
        
        return jsonify({
            'success': True,
            'conversation': conversation
        })
        
    except Exception as e:
        logger.error(f"❌ Erreur api_get_conversation: {e}")
        return jsonify({'success': False, 'error': str(e)}), 500


@dm_bp.route('/conversations/<conversation_uuid>', methods=['DELETE'])
@login_required
def api_delete_conversation(conversation_uuid):
    """
    Supprime (soft-delete) une conversation pour l'utilisateur.
    """
    try:
        user_id = session.get('user_id')
        
        if not user_id:
            return jsonify({'success': False, 'error': 'User not authenticated'}), 401
        
        success = delete_direct_conversation_for_user(user_id, conversation_uuid)
        
        if success:
            return jsonify({'success': True, 'message': 'Conversation deleted'})
        else:
            return jsonify({'success': False, 'error': 'Conversation not found'}), 404
        
    except Exception as e:
        logger.error(f"❌ Erreur api_delete_conversation: {e}")
        return jsonify({'success': False, 'error': str(e)}), 500


# ============================================================
# ROUTES POUR LES MESSAGES
# ============================================================

@dm_bp.route('/conversations/<conversation_uuid>/messages', methods=['GET'])
@login_required
def api_get_messages(conversation_uuid):
    """
    Récupère les messages d'une conversation (paginé avec chargement infini).
    Marque les messages non lus comme lus automatiquement.
    
    Query params:
        limit: Nombre de messages (défaut: 50)
        before_id: ID du message avant lequel récupérer (pour la pagination)
    """
    try:
        user_id = session.get('user_id')
        
        if not user_id:
            return jsonify({'success': False, 'error': 'User not authenticated'}), 401
        
        limit = request.args.get('limit', 50, type=int)
        limit = min(limit, 100)  # Sécurité
        before_id = request.args.get('before_id', type=int)
        
        result = get_conversation_messages(
            conversation_uuid=conversation_uuid,
            user_id=user_id,
            limit=limit,
            before_id=before_id
        )
        
        if not result.get('success'):
            return jsonify(result), 404 if 'not found' in result.get('error', '') else 500
        
        return jsonify(result)
        
    except Exception as e:
        logger.error(f"❌ Erreur api_get_messages: {e}")
        import traceback
        traceback.print_exc()
        return jsonify({'success': False, 'error': str(e)}), 500


@dm_bp.route('/conversations/<conversation_uuid>/messages/send', methods=['POST'])
@login_required
def api_send_message(conversation_uuid):
    """
    Envoie un message dans une conversation existante.
    
    Body:
        content: Contenu du message
    """
    try:
        sender_id = session.get('user_id')
        data = request.get_json()
        
        content = data.get('content', '').strip()
        
        if not content:
            return jsonify({'success': False, 'error': 'Message content is required'}), 400

        if _is_reserved_content(content):
            return jsonify({'success': False, 'error': 'Invalid message'}), 400
        
        # Vérifier que la conversation existe et que l'utilisateur est participant
        conversation = get_direct_conversation_details(sender_id, conversation_uuid)
        
        if not conversation:
            return jsonify({'success': False, 'error': 'Conversation not found'}), 404
        
        # ============================================================
        # ✅ CORRECTION : Maintenant DirectConversation est importé
        # ============================================================
        conv_obj = DirectConversation.query.filter_by(
            conversation_uuid=conversation_uuid
        ).first()
        
        if not conv_obj:
            return jsonify({'success': False, 'error': 'Conversation not found'}), 404
        
        receiver_id = conv_obj.get_other_participant(sender_id)
        
        # Envoyer le message
        message = send_direct_message(sender_id, receiver_id, content)
        
        if not message:
            return jsonify({'success': False, 'error': 'Failed to send message'}), 500
        
        return jsonify({
            'success': True,
            'message': message
        })
        
    except Exception as e:
        logger.error(f"❌ Erreur api_send_message: {e}")
        import traceback
        traceback.print_exc()
        return jsonify({'success': False, 'error': str(e)}), 500


@dm_bp.route('/conversations/<conversation_uuid>/read', methods=['POST'])
@login_required
def api_mark_conversation_read(conversation_uuid):
    """
    Marque tous les messages d'une conversation comme lus.
    """
    try:
        user_id = session.get('user_id')
        
        if not user_id:
            return jsonify({'success': False, 'error': 'User not authenticated'}), 401
        
        count = mark_conversation_as_read(user_id, conversation_uuid)
        
        # Récupérer le nouveau total de messages non lus
        total_unread = get_unread_direct_message_count(user_id)
        
        return jsonify({
            'success': True,
            'marked_count': count,
            'total_unread': total_unread
        })
        
    except Exception as e:
        logger.error(f"❌ Erreur api_mark_conversation_read: {e}")
        return jsonify({'success': False, 'error': str(e)}), 500



# ============================================================
# 🆕 PHOTOS, VIDÉOS ET MESSAGES VOCAUX
# ============================================================

UPLOAD_ERRORS = {
    'invalid_kind': ('Invalid media type', 400),
    'empty': ('Empty file', 400),
    'too_large': ('File is too large', 413),
    'unsupported': ('Unsupported or corrupted file', 415),
    'self': ('You cannot send a message to yourself', 400),
    'not_found': ('User not found', 404),
    'rate_limited': ('Too many uploads, please wait a moment', 429),
    'quota': ('Storage quota reached', 413),
    'error': ('Failed to send the file', 500),
}

_EXT_BY_MIME = {
    'image/jpeg': 'jpg', 'image/png': 'png', 'image/gif': 'gif', 'image/webp': 'webp',
    'video/mp4': 'mp4', 'video/webm': 'webm',
    'audio/webm': 'webm', 'audio/ogg': 'ogg', 'audio/mp4': 'm4a', 'audio/mpeg': 'mp3', 'audio/wav': 'wav',
}
_RANGE_RE = re.compile(r'^bytes=(\d*)-(\d*)$')
_MAX_CHUNK = 4 * MB   # taille max d'une réponse partielle (garde la mémoire basse)


@dm_bp.route('/media/config', methods=['GET'])
@api_login_required
def api_media_config():
    """Limites d'envoi (en octets) pour permettre au navigateur de vérifier avant l'envoi."""
    return jsonify({'success': True, 'limits': media_limits(), 'kinds': list(MEDIA_KINDS)})


@dm_bp.route('/conversations/<conversation_uuid>/messages/upload', methods=['POST'])
@api_login_required
def api_upload_media(conversation_uuid):
    """
    Envoie une photo, une vidéo ou un message vocal (multipart/form-data).

    Champs :
        file         : le fichier
        kind         : image | video | voice
        caption      : légende (optionnel, photos/vidéos)
        duration_ms  : durée en millisecondes (vidéo / vocal, optionnel)
    """
    try:
        sender_id = session.get('user_id')
        limits = media_limits()

        # Refus rapide des requêtes énormes avant de lire le corps
        if request.content_length and request.content_length > max(limits.values()) + 2 * MB:
            return jsonify({'success': False, 'error': 'File is too large', 'code': 'too_large'}), 413

        kind = (request.form.get('kind') or '').strip().lower()
        if kind not in MEDIA_KINDS:
            return jsonify({'success': False, 'error': 'Invalid media type', 'code': 'invalid_kind'}), 400

        upload = request.files.get('file')
        if not upload:
            return jsonify({'success': False, 'error': 'No file provided', 'code': 'empty'}), 400

        conversation = get_direct_conversation_details(sender_id, conversation_uuid)
        if not conversation:
            return jsonify({'success': False, 'error': 'Conversation not found'}), 404
        conv_obj = DirectConversation.query.filter_by(conversation_uuid=conversation_uuid).first()
        if not conv_obj:
            return jsonify({'success': False, 'error': 'Conversation not found'}), 404
        receiver_id = conv_obj.get_other_participant(sender_id)

        data = upload.read(limits[kind] + 1)
        if len(data) > limits[kind]:
            return jsonify({'success': False, 'error': 'File is too large', 'code': 'too_large',
                            'max_bytes': limits[kind]}), 413

        message, err = send_media_message(
            sender_id, receiver_id, kind, data,
            filename=upload.filename,
            caption=request.form.get('caption'),
            duration_ms=request.form.get('duration_ms'),
            width=request.form.get('width'),
            height=request.form.get('height'),
        )
        if err:
            msg, status = UPLOAD_ERRORS.get(err, UPLOAD_ERRORS['error'])
            return jsonify({'success': False, 'error': msg, 'code': err}), status

        return jsonify({'success': True, 'message': message})

    except Exception as e:
        logger.error(f"❌ Erreur api_upload_media: {e}")
        import traceback
        traceback.print_exc()
        return jsonify({'success': False, 'error': 'Failed to send the file', 'code': 'error'}), 500


@dm_bp.route('/attachments/<int:attachment_id>', methods=['GET'])
@api_login_required
def api_get_attachment(attachment_id):
    """
    Sert une pièce jointe aux deux participants de la conversation uniquement.
    Gère les requêtes HTTP Range (indispensable pour lire/avancer dans une vidéo ou
    un vocal, notamment sur Safari / iPhone).

    Query params :
        thumb=1     : miniature (photos)
        download=1  : forcer le téléchargement
    """
    user_id = session.get('user_id')
    att = get_attachment_for_user(attachment_id, user_id)
    if not att:
        return jsonify({'success': False, 'error': 'Not found'}), 404

    want_thumb = request.args.get('thumb') == '1' and att.kind == 'image'
    headers = {
        'Accept-Ranges': 'bytes',
        'X-Content-Type-Options': 'nosniff',
        'Cache-Control': 'private, max-age=31536000, immutable',
        'Cross-Origin-Resource-Policy': 'same-origin',
        'Content-Security-Policy': "default-src 'none'; sandbox",
    }

    # --- miniature : petite, envoyée d'un bloc ---
    if want_thumb:
        body = read_attachment_bytes(att.id, thumb=True)
        if body:
            return Response(body, 200, headers=headers, mimetype=att.thumb_mime or 'image/jpeg')

    mime = att.mime_type
    total = int(att.size_bytes or 0)

    ext = _EXT_BY_MIME.get(mime, 'bin')
    base = att.filename or f"mindus-{att.kind}-{att.id}.{ext}"
    disposition = 'attachment' if request.args.get('download') == '1' else 'inline'
    headers['Content-Disposition'] = f"{disposition}; filename*=UTF-8''{quote(base)}"

    range_header = request.headers.get('Range')
    if range_header and total:
        m = _RANGE_RE.match(range_header.strip())
        if not m or (m.group(1) == '' and m.group(2) == ''):
            headers['Content-Range'] = f'bytes */{total}'
            return Response(status=416, headers=headers)
        if m.group(1) == '':                      # « les N derniers octets »
            start = max(total - int(m.group(2)), 0)
            end = total - 1
        else:
            start = int(m.group(1))
            end = int(m.group(2)) if m.group(2) else total - 1
        end = min(end, total - 1, start + _MAX_CHUNK - 1)
        if start >= total or start > end:
            headers['Content-Range'] = f'bytes */{total}'
            return Response(status=416, headers=headers)
        body = read_attachment_bytes(att.id, start=start, length=end - start + 1)
        headers['Content-Range'] = f'bytes {start}-{end}/{total}'
        return Response(body, 206, headers=headers, mimetype=mime)

    return Response(read_attachment_bytes(att.id), 200, headers=headers, mimetype=mime)


# ============================================================
# ROUTES POUR LES NOTIFICATIONS ET COMPTEURS
# ============================================================

@dm_bp.route('/unread-count', methods=['GET'])
@login_required
def api_get_unread_count():
    """
    Récupère le nombre total de messages non lus pour l'utilisateur.
    Utilisé pour la bulle de notification de la barre de navigation.
    """
    try:
        user_id = session.get('user_id')
        
        if not user_id:
            return jsonify({'success': False, 'error': 'User not authenticated'}), 401
        
        count = get_unread_direct_message_count(user_id)
        
        return jsonify({
            'success': True,
            'count': count
        })
        
    except Exception as e:
        logger.error(f"❌ Erreur api_get_unread_count: {e}")
        return jsonify({'success': False, 'error': str(e)}), 500


@dm_bp.route('/unread-conversations', methods=['GET'])
@login_required
def api_get_unread_conversations_count():
    """
    Récupère le nombre de messages non lus par conversation.
    Utilisé pour afficher les badges sur la liste des conversations.
    """
    try:
        user_id = session.get('user_id')
        
        if not user_id:
            return jsonify({'success': False, 'error': 'User not authenticated'}), 401
        
        unread_map = get_unread_conversations_count(user_id)
        
        return jsonify({
            'success': True,
            'unread_map': unread_map
        })
        
    except Exception as e:
        logger.error(f"❌ Erreur api_get_unread_conversations_count: {e}")
        return jsonify({'success': False, 'error': str(e)}), 500


# ============================================================
# SYNCHRONISATION LÉGÈRE + PRÉSENCE
# ============================================================

@dm_bp.route('/sync', methods=['GET'])
@login_required
def api_sync():
    """
    Appelée toutes les quelques secondes par la page messagerie.

    Query params:
        conv:  UUID de la conversation ouverte (optionnel)
        after: id du dernier message déjà affiché dans cette conversation
    """
    try:
        user_id = session.get('user_id')
        if not user_id:
            return jsonify({'success': False, 'error': 'User not authenticated'}), 401

        result = get_sync_state(
            user_id,
            conversation_uuid=request.args.get('conv') or None,
            after_id=request.args.get('after', 0, type=int) or 0
        )
        return jsonify(result), (200 if result.get('success') else 500)
    except Exception as e:
        logger.error(f"❌ Erreur api_sync: {e}")
        return jsonify({'success': False, 'error': str(e)}), 500


@dm_bp.route('/presence/ping', methods=['POST'])
@login_required
def api_presence_ping():
    """Heartbeat de présence : permet d'afficher « En ligne » aux autres utilisateurs."""
    user_id = session.get('user_id')
    if not user_id:
        return jsonify({'success': False, 'error': 'User not authenticated'}), 401
    return jsonify({'success': bool(touch_user_presence(user_id))})


# ============================================================
# ROUTE DE TEST POUR LA MESSAGERIE
# ============================================================

@dm_bp.route('/test', methods=['GET'])
@login_required
def api_test_dm():
    """
    Route de test pour vérifier que le blueprint est bien enregistré.
    """
    return jsonify({
        'success': True,
        'message': 'Direct Messages API is working!',
        'user_id': session.get('user_id')
    })
