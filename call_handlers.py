"""
Handlers pour la gestion des appels audio / vidéo - Mindus Forge.

ARCHITECTURE AUTONOME
---------------------
Toute la signalisation WebRTC (offre SDP, réponse SDP, candidats ICE, état des
médias) transite par la plateforme elle-même : API Flask + base de données
(table ``call_signals``). Il n'y a plus aucun serveur de signalisation externe
(ni WebSocket Node, ni service tiers) et cela fonctionne avec plusieurs workers
Gunicorn puisque l'état est partagé via la base.

Les flux audio / vidéo, eux, circulent en pair-à-pair (WebRTC chiffré DTLS-SRTP)
entre les deux navigateurs. Pour traverser les NAT, WebRTC a besoin d'un serveur
STUN/TURN : voir ``build_ice_config`` (configurable par variables d'environnement,
y compris avec votre propre serveur coturn).

Cycle de vie d'un appel (CallSession.status) :
    ringing  -> active   (le destinataire décroche)
    ringing  -> rejected (le destinataire refuse)
    ringing  -> missed   (l'appelant annule ou personne ne répond)
    active   -> ended    (l'un des deux raccroche / connexion perdue)
"""

import base64
import hashlib
import hmac
import json
import logging
import os
import threading
import time
import uuid
from datetime import datetime, timedelta
from typing import Any, Dict, List, Optional, Tuple

from models import db, User, CallSession, CallSignal, Notification, DirectConversation, DirectMessage
from models_social import CALL_EVENT_PREFIX
from notification_handlers import create_notification

logger = logging.getLogger(__name__)

# ============================================================
# CONSTANTES
# ============================================================
RING_TIMEOUT_SECONDS = 60          # sonnerie max avant "appel manqué" (60 s : réseaux mobiles / international)
ACTIVE_STALE_SECONDS = 90          # appel actif sans aucun sondage -> terminé (tolère les coupures réseau brèves)
TOUCH_INTERVAL_SECONDS = 10        # fréquence max d'écriture du "heartbeat"
SIGNAL_RETENTION_SECONDS = 3600    # purge des signaux orphelins
MAX_SIGNAL_PAYLOAD_BYTES = 64 * 1024
MAX_SIGNALS_PER_CALL = 600
ALLOWED_SIGNAL_KINDS = ('offer', 'answer', 'candidate', 'media')
ALLOWED_CALL_TYPES = ('audio', 'video')


def generate_room_name() -> str:
    """Nom de room logique (conservé pour compatibilité avec la table existante)."""
    return f"call_{uuid.uuid4().hex[:12]}"


def _now() -> datetime:
    return datetime.utcnow()


def _display_name(user: Optional[User]) -> str:
    if not user:
        return 'User'
    return user.name or user.username or 'User'


# ============================================================
# CONFIGURATION ICE (STUN / TURN)
# ============================================================
# Cache des identifiants TURN récupérés auprès d'un fournisseur (évite 1 requête externe par appel)
_ICE_CACHE: Dict[str, Any] = {'at': 0.0, 'servers': None, 'provider': None}
_ICE_LOCK = threading.Lock()
ICE_CACHE_SECONDS = 20 * 60
ICE_CREDENTIAL_TTL = 3600
_turn_warning_logged = False

DEFAULT_PUBLIC_STUN = [
    'stun:stun.l.google.com:19302',
    'stun:stun1.l.google.com:19302',
    'stun:stun.cloudflare.com:3478',
]


def _normalize_ice_servers(raw: Any) -> List[Dict[str, Any]]:
    """Accepte les formats des différents fournisseurs et renvoie [{urls, username?, credential?}]."""
    if isinstance(raw, dict):
        raw = raw.get('iceServers') or raw.get('ice_servers') or [raw]
    servers: List[Dict[str, Any]] = []
    for item in raw or []:
        if not isinstance(item, dict):
            continue
        urls = item.get('urls') or item.get('url')
        if not urls:
            continue
        entry: Dict[str, Any] = {'urls': urls}
        if item.get('username') and item.get('credential'):
            entry['username'] = item['username']
            entry['credential'] = item['credential']
        servers.append(entry)
    return servers


def _detect_turn_provider() -> str:
    provider = os.environ.get('CALL_TURN_PROVIDER', '').strip().lower()
    if provider in ('metered', 'twilio', 'cloudflare', 'static'):
        return provider
    if os.environ.get('METERED_API_KEY') and os.environ.get('METERED_DOMAIN'):
        return 'metered'
    if os.environ.get('TWILIO_ACCOUNT_SID') and os.environ.get('TWILIO_AUTH_TOKEN'):
        return 'twilio'
    if os.environ.get('CLOUDFLARE_TURN_KEY_ID') and os.environ.get('CLOUDFLARE_TURN_API_TOKEN'):
        return 'cloudflare'
    return 'static'


def _fetch_provider_ice_servers(provider: str) -> Optional[List[Dict[str, Any]]]:
    """Demande des serveurs STUN/TURN (avec identifiants temporaires) à un fournisseur géré."""
    import requests
    try:
        if provider == 'metered':
            domain = os.environ['METERED_DOMAIN'].replace('https://', '').replace('http://', '').strip('/')
            resp = requests.get(f"https://{domain}/api/v1/turn/credentials",
                                params={'apiKey': os.environ['METERED_API_KEY']}, timeout=6)
        elif provider == 'twilio':
            sid = os.environ['TWILIO_ACCOUNT_SID']
            resp = requests.post(f"https://api.twilio.com/2010-04-01/Accounts/{sid}/Tokens.json",
                                 auth=(os.environ.get('TWILIO_API_KEY_SID', sid),
                                       os.environ.get('TWILIO_API_KEY_SECRET', os.environ['TWILIO_AUTH_TOKEN'])),
                                 data={'Ttl': ICE_CREDENTIAL_TTL}, timeout=6)
        elif provider == 'cloudflare':
            key_id = os.environ['CLOUDFLARE_TURN_KEY_ID']
            resp = requests.post(
                f"https://rtc.live.cloudflare.com/v1/turn/keys/{key_id}/credentials/generate-ice-servers",
                headers={'Authorization': f"Bearer {os.environ['CLOUDFLARE_TURN_API_TOKEN']}",
                         'Content-Type': 'application/json'},
                json={'ttl': ICE_CREDENTIAL_TTL}, timeout=6)
        else:
            return None
        resp.raise_for_status()
        servers = _normalize_ice_servers(resp.json())
        return servers or None
    except Exception as e:
        logger.warning(f"⚠️ Fournisseur TURN '{provider}' indisponible: {e}")
        return None


def _managed_ice_servers() -> Optional[List[Dict[str, Any]]]:
    provider = _detect_turn_provider()
    if provider == 'static':
        return None
    with _ICE_LOCK:
        fresh = (time.time() - _ICE_CACHE['at']) < ICE_CACHE_SECONDS
        if fresh and _ICE_CACHE['provider'] == provider and _ICE_CACHE['servers']:
            return _ICE_CACHE['servers']
    servers = _fetch_provider_ice_servers(provider)
    with _ICE_LOCK:
        if servers:
            _ICE_CACHE.update({'at': time.time(), 'servers': servers, 'provider': provider})
            return servers
        # le fournisseur ne répond pas : on réutilise le dernier lot connu s'il existe
        if _ICE_CACHE['servers'] and _ICE_CACHE['provider'] == provider:
            return _ICE_CACHE['servers']
    return None


def build_ice_config(user_id: Optional[int] = None) -> Dict[str, Any]:
    """
    Construit la configuration ICE envoyée aux navigateurs.

    ⚠️ APPELS INTERNATIONAUX : un serveur TURN est indispensable. Sans lui, les appels
    ne passent que lorsque les deux personnes ont un réseau « simple » ; entre pays,
    sur les réseaux mobiles (4G/5G, CGNAT) ou derrière un pare-feu d'entreprise, ils
    échouent souvent. Trois façons d'en avoir un (voir aussi le guide d'installation) :

    A) Fournisseur géré (le plus simple, aucun serveur à maintenir) :
        CALL_TURN_PROVIDER      metered | twilio | cloudflare   (auto-détecté si les clés sont présentes)
        - Metered    : METERED_DOMAIN, METERED_API_KEY
        - Twilio     : TWILIO_ACCOUNT_SID, TWILIO_AUTH_TOKEN
        - Cloudflare : CLOUDFLARE_TURN_KEY_ID, CLOUDFLARE_TURN_API_TOKEN
        Les identifiants temporaires sont demandés au fournisseur et mis en cache 20 min.

    B) Votre propre serveur coturn :
        CALL_TURN_URLS        ex: "turn:turn.mondomaine.com:3478?transport=udp,
                                   turn:turn.mondomaine.com:3478?transport=tcp,
                                   turns:turn.mondomaine.com:443?transport=tcp"
        CALL_TURN_SECRET      secret partagé coturn ("use-auth-secret") -> identifiants temporaires (1 h)
        ou CALL_TURN_USERNAME + CALL_TURN_CREDENTIAL (identifiants statiques)

    Autres variables (optionnelles) :
        CALL_STUN_URLS        STUN personnalisés (séparés par des virgules)
        CALL_USE_PUBLIC_STUN  "1" (défaut) : STUN publics Google/Cloudflare si aucun STUN configuré
        CALL_FORCE_RELAY      "1" : force le passage par TURN (diagnostic / réseaux très restrictifs)
    """
    global _turn_warning_logged
    ice_servers: List[Dict[str, Any]] = []

    stun_urls = [u.strip() for u in os.environ.get('CALL_STUN_URLS', '').split(',') if u.strip()]
    turn_urls = [u.strip() for u in os.environ.get('CALL_TURN_URLS', '').split(',') if u.strip()]

    managed = _managed_ice_servers()
    if managed:
        ice_servers.extend(managed)
    else:
        if stun_urls:
            ice_servers.append({'urls': stun_urls})
        elif os.environ.get('CALL_USE_PUBLIC_STUN', '1') != '0':
            ice_servers.append({'urls': list(DEFAULT_PUBLIC_STUN)})

        if turn_urls:
            secret = os.environ.get('CALL_TURN_SECRET', '')
            username = os.environ.get('CALL_TURN_USERNAME', '')
            credential = os.environ.get('CALL_TURN_CREDENTIAL', '')

            if secret:
                expiry = int(time.time()) + 3600
                username = f"{expiry}:{user_id or 'anon'}"
                digest = hmac.new(secret.encode('utf-8'), username.encode('utf-8'), hashlib.sha1).digest()
                credential = base64.b64encode(digest).decode('utf-8')

            if username and credential:
                ice_servers.append({'urls': turn_urls, 'username': username, 'credential': credential})
            else:
                logger.warning("CALL_TURN_URLS défini mais sans identifiants TURN : serveur TURN ignoré")

    has_turn = any('username' in s for s in ice_servers)
    if not has_turn and not _turn_warning_logged:
        _turn_warning_logged = True
        logger.warning(
            "⚠️ Aucun serveur TURN configuré : les appels internationaux / réseaux mobiles risquent d'échouer. "
            "Configurez CALL_TURN_PROVIDER (metered | twilio | cloudflare) ou CALL_TURN_URLS."
        )

    return {
        'iceServers': ice_servers,
        'iceTransportPolicy': 'relay' if os.environ.get('CALL_FORCE_RELAY') == '1' else 'all',
        'has_turn': has_turn,
        'ttl_seconds': ICE_CACHE_SECONDS,
    }


# ============================================================
# ÉVÈNEMENTS D'APPEL DANS LA CONVERSATION (style Messenger)
# ============================================================
def _post_call_event(call: CallSession, outcome: str) -> None:
    """
    Insère une carte « appel » dans la conversation des deux utilisateurs.
    outcome : 'missed' | 'declined' | 'ended'
    Le contenu est préfixé par ::call:: et rendu par le client (traduit).
    """
    try:
        p1, p2 = sorted((call.caller_id, call.callee_id))
        conversation = DirectConversation.query.filter_by(
            participant1_id=p1, participant2_id=p2
        ).first()

        if not conversation:
            conversation = DirectConversation(
                participant1_id=p1, participant2_id=p2,
                created_at=_now(), updated_at=_now()
            )
            db.session.add(conversation)
            db.session.flush()

        # Un évènement d'appel doit être visible par les deux personnes
        conversation.participant1_deleted = False
        conversation.participant2_deleted = False

        content = CALL_EVENT_PREFIX + json.dumps({
            't': call.call_type,
            'o': outcome,
            'd': int(call.duration_seconds or 0),
        })

        db.session.add(DirectMessage(
            conversation_id=conversation.id,
            sender_id=call.caller_id,
            content=content,
            created_at=_now()
        ))
        conversation.last_message_preview = content[:255]
        conversation.last_message_at = _now()
        conversation.updated_at = _now()
        db.session.commit()
    except Exception as e:
        db.session.rollback()
        logger.error(f"❌ Erreur _post_call_event: {e}")


def _dismiss_incoming_notification(call: CallSession) -> None:
    """Marque comme lue la notification « appel entrant » une fois l'appel résolu."""
    try:
        Notification.query.filter(
            Notification.user_id == call.callee_id,
            Notification.type == 'incoming_call',
            Notification.link == f'/calls/{call.session_uuid}',
            Notification.is_read == False  # noqa: E712
        ).update({'is_read': True, 'read_at': _now()}, synchronize_session=False)
        db.session.commit()
    except Exception as e:
        db.session.rollback()
        logger.warning(f"⚠️ _dismiss_incoming_notification: {e}")


def _purge_signals(call_uuid: str) -> None:
    try:
        CallSignal.query.filter_by(call_uuid=call_uuid).delete(synchronize_session=False)
        db.session.commit()
    except Exception as e:
        db.session.rollback()
        logger.warning(f"⚠️ _purge_signals: {e}")


def _finalize_call(call: CallSession, new_status: str, ended_at: Optional[datetime] = None) -> None:
    """
    Point unique de clôture d'un appel : statut, durée, évènement de chat,
    notification d'appel manqué, purge de la signalisation.
    Idempotent : ne fait rien si l'appel est déjà terminé.
    """
    if call.status in ('ended', 'rejected', 'missed'):
        return

    previous_status = call.status
    call.status = new_status
    call.ended_at = ended_at or _now()
    if previous_status == 'active' and call.started_at:
        call.duration_seconds = int((call.ended_at - call.started_at).total_seconds())
    db.session.commit()

    outcome = {'ended': 'ended', 'rejected': 'declined', 'missed': 'missed'}[new_status]
    _post_call_event(call, outcome)
    _dismiss_incoming_notification(call)
    _purge_signals(call.session_uuid)

    if new_status == 'missed':
        caller = User.query.get(call.caller_id)
        caller_name = _display_name(caller)
        try:
            create_notification(
                user_id=call.callee_id,
                notification_type='missed_call',
                title=f'📵 Missed {call.call_type} call',
                message=f'You missed a {call.call_type} call from {caller_name}.',
                link='/calls',
                extra_data={'call_uuid': call.session_uuid, 'caller_id': call.caller_id,
                            'caller_name': caller_name, 'call_type': call.call_type}
            )
        except Exception as e:
            logger.warning(f"⚠️ Notification appel manqué: {e}")

    logger.info(f"📴 Appel {call.session_uuid} -> {new_status} (durée: {call.duration_seconds}s)")


def _expire_if_needed(call: CallSession) -> bool:
    """Applique les délais d'expiration. Retourne True si l'appel a été clôturé."""
    now = _now()
    if call.status == 'ringing' and call.created_at and \
            (now - call.created_at).total_seconds() > RING_TIMEOUT_SECONDS:
        _finalize_call(call, 'missed')
        return True
    if call.status == 'active':
        last = call.updated_at or call.started_at or call.created_at
        if last and (now - last).total_seconds() > ACTIVE_STALE_SECONDS:
            # la fin réelle est le dernier signe de vie, pas l'instant du nettoyage
            _finalize_call(call, 'ended', ended_at=last)
            return True
    return False


def _touch(call: CallSession) -> None:
    """Heartbeat : prouve que l'appel est encore suivi par au moins un participant."""
    try:
        last = call.updated_at or call.created_at
        if not last or (_now() - last).total_seconds() >= TOUCH_INTERVAL_SECONDS:
            call.updated_at = _now()
            db.session.commit()
    except Exception as e:
        db.session.rollback()
        logger.warning(f"⚠️ _touch: {e}")


def _expire_calls_for_user(user_id: int) -> None:
    """Clôture les appels périmés d'un utilisateur (nettoyage « paresseux »)."""
    try:
        calls = CallSession.query.filter(
            db.or_(CallSession.caller_id == user_id, CallSession.callee_id == user_id),
            CallSession.status.in_(['ringing', 'active'])
        ).all()
        for call in calls:
            _expire_if_needed(call)
    except Exception as e:
        db.session.rollback()
        logger.error(f"❌ _expire_calls_for_user: {e}")


def _get_call(session_uuid: str) -> Optional[CallSession]:
    return CallSession.query.filter_by(session_uuid=str(session_uuid)).first()


# ============================================================
# API MÉTIER
# ============================================================
def start_call(caller_id: int, callee_id: int, call_type: str = 'video') -> Tuple[Optional[Dict[str, Any]], Optional[str]]:
    """
    Initie un appel.
    Retourne (call_dict, None) ou (None, code_erreur) avec code_erreur dans :
    'invalid', 'not_found', 'self', 'busy', 'already_in_call', 'error'.
    """
    try:
        if call_type not in ALLOWED_CALL_TYPES:
            return None, 'invalid'
        if caller_id == callee_id:
            return None, 'self'

        caller = User.query.get(caller_id)
        callee = User.query.get(callee_id)
        if not caller or not callee:
            return None, 'not_found'

        _expire_calls_for_user(caller_id)
        _expire_calls_for_user(callee_id)

        # Appel déjà en cours entre ces deux personnes (dans un sens ou dans l'autre) ?
        existing = CallSession.query.filter(
            db.or_(
                db.and_(CallSession.caller_id == caller_id, CallSession.callee_id == callee_id),
                db.and_(CallSession.caller_id == callee_id, CallSession.callee_id == caller_id)
            ),
            CallSession.status.in_(['ringing', 'active'])
        ).first()
        if existing:
            return existing.to_dict(caller_id), None

        # Occupé ailleurs ?
        caller_busy = CallSession.query.filter(
            db.or_(CallSession.caller_id == caller_id, CallSession.callee_id == caller_id),
            CallSession.status.in_(['ringing', 'active'])
        ).first()
        if caller_busy:
            return None, 'already_in_call'

        callee_busy = CallSession.query.filter(
            db.or_(CallSession.caller_id == callee_id, CallSession.callee_id == callee_id),
            CallSession.status.in_(['ringing', 'active'])
        ).first()
        if callee_busy:
            return None, 'busy'

        call = CallSession(
            session_uuid=str(uuid.uuid4()),
            caller_id=caller_id,
            callee_id=callee_id,
            status='ringing',
            call_type=call_type,
            room_name=generate_room_name(),
            created_at=_now(),
            updated_at=_now()
        )
        db.session.add(call)
        db.session.commit()
        logger.info(f"📞 Appel initié: {caller_id} -> {callee_id} ({call_type})")

        # Notification persistante (cloche) pour un destinataire qui n'est pas sur la page
        caller_name = _display_name(caller)
        try:
            create_notification(
                user_id=callee_id,
                notification_type='incoming_call',
                title=f"{'📹' if call_type == 'video' else '📞'} Incoming {call_type} call",
                message=f'{caller_name} is calling you.',
                link=f'/calls/{call.session_uuid}',
                extra_data={'call_uuid': call.session_uuid, 'caller_id': caller_id,
                            'caller_name': caller_name, 'call_type': call_type}
            )
        except Exception as e:
            logger.warning(f"⚠️ Notification appel entrant: {e}")

        return call.to_dict(caller_id), None

    except Exception as e:
        db.session.rollback()
        logger.error(f"❌ Erreur start_call: {e}")
        return None, 'error'


def accept_call(session_uuid: str, user_id: int) -> Optional[Dict[str, Any]]:
    """Le destinataire décroche."""
    try:
        call = _get_call(session_uuid)
        if not call or call.callee_id != user_id:
            return None
        if _expire_if_needed(call):
            return None
        if call.status == 'active':       # idempotent (double clic)
            return call.to_dict(user_id)
        if call.status != 'ringing':
            return None

        call.status = 'active'
        call.started_at = _now()
        call.updated_at = _now()
        db.session.commit()
        _dismiss_incoming_notification(call)
        logger.info(f"✅ Appel {session_uuid} accepté par user {user_id}")
        return call.to_dict(user_id)
    except Exception as e:
        db.session.rollback()
        logger.error(f"❌ Erreur accept_call: {e}")
        return None


def reject_call(session_uuid: str, user_id: int) -> bool:
    """Le destinataire refuse."""
    try:
        call = _get_call(session_uuid)
        if not call or call.callee_id != user_id or call.status != 'ringing':
            return False
        _finalize_call(call, 'rejected')
        return True
    except Exception as e:
        db.session.rollback()
        logger.error(f"❌ Erreur reject_call: {e}")
        return False


def end_call(session_uuid: str, user_id: int) -> Optional[str]:
    """
    Raccroche. Retourne le statut final ('ended' | 'missed' | 'rejected') ou None.
    - appel actif                        -> ended
    - appelant pendant la sonnerie       -> missed (annulation)
    - destinataire pendant la sonnerie   -> rejected
    """
    try:
        call = _get_call(session_uuid)
        if not call or not call.is_participant(user_id):
            return None

        if call.status == 'active':
            _finalize_call(call, 'ended')
        elif call.status == 'ringing':
            _finalize_call(call, 'missed' if user_id == call.caller_id else 'rejected')
        return call.status
    except Exception as e:
        db.session.rollback()
        logger.error(f"❌ Erreur end_call: {e}")
        return None


def get_call_status(session_uuid: str, user_id: int) -> Optional[Dict[str, Any]]:
    try:
        call = _get_call(session_uuid)
        if not call or not call.is_participant(user_id):
            return None
        _expire_if_needed(call)
        return call.to_dict(user_id)
    except Exception as e:
        logger.error(f"❌ Erreur get_call_status: {e}")
        return None


def get_incoming_calls(user_id: int) -> List[Dict[str, Any]]:
    """Appels entrants en cours de sonnerie pour l'utilisateur."""
    try:
        _expire_calls_for_user(user_id)
        calls = CallSession.query.filter_by(
            callee_id=user_id, status='ringing'
        ).order_by(CallSession.created_at.desc()).all()
        return [c.to_dict(user_id) for c in calls]
    except Exception as e:
        logger.error(f"❌ Erreur get_incoming_calls: {e}")
        return []


def get_active_call(user_id: int) -> Optional[Dict[str, Any]]:
    """Appel (sonnerie ou actif) actuellement associé à l'utilisateur, s'il y en a un."""
    try:
        _expire_calls_for_user(user_id)
        call = CallSession.query.filter(
            db.or_(CallSession.caller_id == user_id, CallSession.callee_id == user_id),
            CallSession.status.in_(['ringing', 'active'])
        ).order_by(CallSession.created_at.desc()).first()
        return call.to_dict(user_id) if call else None
    except Exception as e:
        logger.error(f"❌ Erreur get_active_call: {e}")
        return None


def get_call_history(user_id: int, limit: int = 50) -> List[Dict[str, Any]]:
    try:
        calls = CallSession.query.filter(
            db.or_(CallSession.caller_id == user_id, CallSession.callee_id == user_id),
            CallSession.status.in_(['ended', 'rejected', 'missed'])
        ).order_by(CallSession.created_at.desc()).limit(limit).all()
        return [c.to_dict(user_id) for c in calls]
    except Exception as e:
        logger.error(f"❌ Erreur get_call_history: {e}")
        return []


# ============================================================
# SIGNALISATION
# ============================================================
def post_signals(session_uuid: str, user_id: int, signals: List[Dict[str, Any]]) -> Tuple[Optional[int], Optional[str]]:
    """
    Dépose un ou plusieurs signaux destinés à l'autre participant.
    Retourne (nombre_déposés, None) ou (None, code_erreur).
    """
    try:
        call = _get_call(session_uuid)
        if not call or not call.is_participant(user_id):
            return None, 'not_found'
        if _expire_if_needed(call):
            return None, 'call_over'
        if call.status not in ('ringing', 'active'):
            return None, 'call_over'

        receiver_id = call.get_other_participant(user_id)

        existing = CallSignal.query.filter_by(call_uuid=call.session_uuid).count()
        if existing + len(signals) > MAX_SIGNALS_PER_CALL:
            return None, 'too_many'

        count = 0
        for sig in signals:
            kind = sig.get('kind')
            if kind not in ALLOWED_SIGNAL_KINDS:
                continue
            # Seul l'appelant émet l'offre, seul le destinataire émet la réponse
            if kind == 'offer' and user_id != call.caller_id:
                continue
            if kind == 'answer' and user_id != call.callee_id:
                continue

            raw = json.dumps(sig.get('payload'), separators=(',', ':'))
            if len(raw.encode('utf-8')) > MAX_SIGNAL_PAYLOAD_BYTES:
                continue

            db.session.add(CallSignal(
                call_uuid=call.session_uuid,
                sender_id=user_id,
                receiver_id=receiver_id,
                kind=kind,
                payload=raw,
                created_at=_now()
            ))
            count += 1

        db.session.commit()
        _touch(call)
        return count, None
    except Exception as e:
        db.session.rollback()
        logger.error(f"❌ Erreur post_signals: {e}")
        return None, 'error'


def fetch_signals(session_uuid: str, user_id: int, after_id: int = 0) -> Optional[Dict[str, Any]]:
    """
    Récupère les signaux destinés à l'utilisateur (id > after_id) + l'état de l'appel.
    Sert aussi de heartbeat. Retourne None si l'appel est introuvable / interdit.
    """
    try:
        call = _get_call(session_uuid)
        if not call or not call.is_participant(user_id):
            return None

        _expire_if_needed(call)

        signals = []
        if call.status in ('ringing', 'active'):
            rows = CallSignal.query.filter(
                CallSignal.call_uuid == call.session_uuid,
                CallSignal.receiver_id == user_id,
                CallSignal.id > after_id
            ).order_by(CallSignal.id.asc()).limit(200).all()
            signals = [r.to_dict() for r in rows]
            _touch(call)

        return {
            'status': call.status,
            'call_type': call.call_type,
            'started_at': call.started_at.isoformat() + 'Z' if call.started_at else None,
            'duration_seconds': call.duration_seconds or 0,
            'signals': signals,
        }
    except Exception as e:
        db.session.rollback()
        logger.error(f"❌ Erreur fetch_signals: {e}")
        return None


# ============================================================
# MAINTENANCE (appelée toutes les 60 s par le thread de app.py)
# ============================================================
def cleanup_stale_calls(minutes: int = 5) -> int:
    """
    Clôture les appels périmés (sonnerie sans réponse, appel actif abandonné)
    et purge les signaux orphelins. Le paramètre `minutes` est conservé pour
    compatibilité avec app.py.
    """
    try:
        cleaned = 0
        calls = CallSession.query.filter(CallSession.status.in_(['ringing', 'active'])).all()
        for call in calls:
            if _expire_if_needed(call):
                cleaned += 1

        cutoff = _now() - timedelta(seconds=SIGNAL_RETENTION_SECONDS)
        CallSignal.query.filter(CallSignal.created_at < cutoff).delete(synchronize_session=False)
        db.session.commit()

        if cleaned:
            logger.info(f"🧹 {cleaned} appels périmés clôturés")
        return cleaned
    except Exception as e:
        db.session.rollback()
        logger.error(f"❌ Erreur cleanup_stale_calls: {e}")
        return 0
