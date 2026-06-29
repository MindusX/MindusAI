"""
Handlers pour la gestion des appels (audio, vidéo) - Mindus Forge.
Gère la logique métier des appels : création, acceptation, rejet, terminaison.
AVEC NETTOYAGE AUTOMATIQUE DES APPELS STALE.
"""

import logging
import uuid
from datetime import datetime, timedelta
from typing import Dict, Optional, Any, List

from models import db, User, CallSession, Notification
from notification_handlers import create_notification

logger = logging.getLogger(__name__)


def generate_room_name() -> str:
    """Génère un nom de room unique pour WebRTC."""
    return f"call_{uuid.uuid4().hex[:12]}"


def cleanup_stale_calls_before_start(caller_id: int, callee_id: int) -> int:
    """
    Nettoie les appels stale avant de démarrer un nouvel appel.
    Marque comme 'missed' les appels en 'ringing' de plus de 30 secondes.
    """
    try:
        cutoff = datetime.utcnow() - timedelta(seconds=30)
        
        # Récupérer tous les appels ringing ou actifs entre ces deux utilisateurs
        stale_calls = CallSession.query.filter(
            db.or_(
                db.and_(CallSession.caller_id == caller_id, CallSession.callee_id == callee_id),
                db.and_(CallSession.caller_id == callee_id, CallSession.callee_id == caller_id)
            ),
            CallSession.status.in_(['ringing', 'active']),
            CallSession.created_at < cutoff
        ).all()
        
        count = 0
        for call in stale_calls:
            call.status = 'missed'
            call.ended_at = datetime.utcnow()
            count += 1
        
        db.session.commit()
        
        if count > 0:
            logger.info(f"🧹 {count} appels stale nettoyés entre {caller_id} et {callee_id}")
        
        return count
        
    except Exception as e:
        db.session.rollback()
        logger.error(f"❌ Erreur cleanup_stale_calls_before_start: {e}")
        return 0


def start_call(
    caller_id: int,
    callee_id: int,
    call_type: str = 'video'
) -> Optional[Dict[str, Any]]:
    """
    Initie un nouvel appel.
    Nettoie d'abord les appels stale.
    """
    try:
        # Vérifier que les utilisateurs existent
        caller = User.query.get(caller_id)
        callee = User.query.get(callee_id)
        
        if not caller or not callee:
            logger.error(f"Utilisateur non trouvé: caller={caller_id}, callee={callee_id}")
            return None
        
        # Empêcher l'auto-appel
        if caller_id == callee_id:
            logger.warning(f"Tentative d'auto-appel par user {caller_id}")
            return None
        
        # ============================================================
        # 🔥 NETTOYER LES APPELS STALE AVANT DE CRÉER UN NOUVEL APPEL
        # ============================================================
        cleanup_stale_calls_before_start(caller_id, callee_id)
        
        # Vérifier si un appel est déjà en cours (après nettoyage)
        existing_call = CallSession.query.filter(
            db.or_(
                db.and_(CallSession.caller_id == caller_id, CallSession.callee_id == callee_id),
                db.and_(CallSession.caller_id == callee_id, CallSession.callee_id == caller_id)
            ),
            CallSession.status.in_(['ringing', 'active'])
        ).first()
        
        if existing_call:
            logger.info(f"Appel déjà en cours entre {caller_id} et {callee_id}")
            return existing_call.to_dict()
        
        # Créer la session d'appel
        room_name = generate_room_name()
        
        call_session = CallSession(
            session_uuid=str(uuid.uuid4()),
            caller_id=caller_id,
            callee_id=callee_id,
            status='ringing',
            call_type=call_type,
            room_name=room_name,
            created_at=datetime.utcnow()
        )
        
        db.session.add(call_session)
        db.session.commit()
        
        logger.info(f"📞 Appel initié: {caller_id} -> {callee_id} ({call_type})")
        
        # ============================================================
        # CRÉER UNE NOTIFICATION POUR LE DESTINATAIRE
        # ============================================================
        caller_name = caller.name or caller.username or 'Un utilisateur'
        
        notification = create_notification(
            user_id=callee_id,
            notification_type='incoming_call',
            title=f'📞 Appel entrant de {caller_name}',
            message=f'Appel {call_type} de {caller_name}',
            link=f'/calls/{call_session.session_uuid}',
            extra_data={
                'call_uuid': call_session.session_uuid,
                'caller_id': caller_id,
                'caller_name': caller_name,
                'call_type': call_type,
                'room_name': room_name,
                'status': 'ringing'
            }
        )
        
        logger.info(f"🔔 Notification d'appel envoyée à user {callee_id}")
        
        return call_session.to_dict()
        
    except Exception as e:
        db.session.rollback()
        logger.error(f"❌ Erreur start_call: {e}")
        return None


def accept_call(session_uuid: str, user_id: int) -> Optional[Dict[str, Any]]:
    """
    Accepte un appel entrant.
    """
    try:
        call_session = CallSession.query.filter_by(
            session_uuid=session_uuid,
            status='ringing'
        ).first()
        
        if not call_session:
            logger.warning(f"Appel {session_uuid} non trouvé ou déjà terminé")
            return None
        
        # Vérifier que c'est bien le destinataire qui accepte
        if call_session.callee_id != user_id:
            logger.warning(f"User {user_id} n'est pas le destinataire de l'appel {session_uuid}")
            return None
        
        call_session.status = 'active'
        call_session.started_at = datetime.utcnow()
        db.session.commit()
        
        logger.info(f"✅ Appel {session_uuid} accepté par user {user_id}")
        
        # ============================================================
        # NOTIFIER L'APPELANT QUE L'APPEL EST ACCEPTÉ
        # ============================================================
        callee = User.query.get(user_id)
        callee_name = callee.name or callee.username if callee else 'Le destinataire'
        
        create_notification(
            user_id=call_session.caller_id,
            notification_type='call_accepted',
            title='✅ Appel accepté',
            message=f'{callee_name} a accepté votre appel.',
            link=f'/calls/{call_session.session_uuid}',
            extra_data={
                'call_uuid': call_session.session_uuid,
                'callee_id': user_id,
                'callee_name': callee_name,
                'status': 'active'
            }
        )
        
        return call_session.to_dict()
        
    except Exception as e:
        db.session.rollback()
        logger.error(f"❌ Erreur accept_call: {e}")
        return None


def reject_call(session_uuid: str, user_id: int) -> bool:
    """
    Rejette un appel entrant.
    """
    try:
        call_session = CallSession.query.filter_by(
            session_uuid=session_uuid,
            status='ringing'
        ).first()
        
        if not call_session:
            logger.warning(f"Appel {session_uuid} non trouvé")
            return False
        
        # Vérifier que c'est bien le destinataire qui rejette
        if call_session.callee_id != user_id:
            logger.warning(f"User {user_id} n'est pas le destinataire de l'appel {session_uuid}")
            return False
        
        call_session.status = 'rejected'
        call_session.ended_at = datetime.utcnow()
        db.session.commit()
        
        logger.info(f"❌ Appel {session_uuid} rejeté par user {user_id}")
        
        # Notifier l'appelant
        create_notification(
            user_id=call_session.caller_id,
            notification_type='call_rejected',
            title='❌ Appel rejeté',
            message=f'Le destinataire a rejeté votre appel.',
            link='/calls',
            extra_data={
                'call_uuid': call_session.session_uuid,
                'status': 'rejected'
            }
        )
        
        return True
        
    except Exception as e:
        db.session.rollback()
        logger.error(f"❌ Erreur reject_call: {e}")
        return False


def end_call(session_uuid: str, user_id: int) -> bool:
    """
    Termine un appel actif.
    """
    try:
        call_session = CallSession.query.filter_by(
            session_uuid=session_uuid,
            status='active'
        ).first()
        
        if not call_session:
            logger.warning(f"Appel actif {session_uuid} non trouvé")
            return False
        
        # Vérifier que l'utilisateur est participant
        if call_session.caller_id != user_id and call_session.callee_id != user_id:
            logger.warning(f"User {user_id} n'est pas participant de l'appel {session_uuid}")
            return False
        
        call_session.status = 'ended'
        call_session.ended_at = datetime.utcnow()
        
        # Calculer la durée
        if call_session.started_at:
            duration = (call_session.ended_at - call_session.started_at).total_seconds()
            call_session.duration_seconds = int(duration)
        
        db.session.commit()
        
        logger.info(f"📴 Appel {session_uuid} terminé par user {user_id} (durée: {call_session.duration_seconds}s)")
        
        # Notifier l'autre participant
        other_id = call_session.callee_id if user_id == call_session.caller_id else call_session.caller_id
        other_user = User.query.get(other_id)
        other_name = other_user.name or other_user.username if other_user else "L'autre participant"
        
        create_notification(
            user_id=other_id,
            notification_type='call_ended',
            title='📴 Appel terminé',
            message=f'{other_name} a terminé l\'appel. Durée: {call_session.duration_seconds}s',
            link='/calls',
            extra_data={
                'call_uuid': call_session.session_uuid,
                'duration': call_session.duration_seconds,
                'status': 'ended'
            }
        )
        
        return True
        
    except Exception as e:
        db.session.rollback()
        logger.error(f"❌ Erreur end_call: {e}")
        return False


def get_call_status(session_uuid: str, user_id: int) -> Optional[Dict[str, Any]]:
    """
    Récupère l'état d'un appel.
    """
    try:
        call_session = CallSession.query.filter_by(
            session_uuid=session_uuid
        ).first()
        
        if not call_session:
            return None
        
        # Vérifier que l'utilisateur est participant
        if call_session.caller_id != user_id and call_session.callee_id != user_id:
            return None
        
        return call_session.to_dict()
        
    except Exception as e:
        logger.error(f"❌ Erreur get_call_status: {e}")
        return None


def get_incoming_calls(user_id: int) -> List[Dict[str, Any]]:
    """
    Récupère les appels entrants (ringing) pour un utilisateur.
    """
    try:
        calls = CallSession.query.filter_by(
            callee_id=user_id,
            status='ringing'
        ).order_by(CallSession.created_at.desc()).all()
        
        return [c.to_dict() for c in calls]
        
    except Exception as e:
        logger.error(f"❌ Erreur get_incoming_calls: {e}")
        return []


def get_call_history(user_id: int, limit: int = 50) -> List[Dict[str, Any]]:
    """
    Récupère l'historique des appels d'un utilisateur.
    Inclut les appels manqués (missed).
    """
    try:
        calls = CallSession.query.filter(
            db.or_(
                CallSession.caller_id == user_id,
                CallSession.callee_id == user_id
            ),
            CallSession.status.in_(['ended', 'rejected', 'missed'])
        ).order_by(CallSession.created_at.desc()).limit(limit).all()
        
        return [c.to_dict(user_id) for c in calls]
        
    except Exception as e:
        logger.error(f"❌ Erreur get_call_history: {e}")
        return []


def cleanup_stale_calls(minutes: int = 5) -> int:
    """
    Nettoie les appels qui sont restés en 'ringing' trop longtemps.
    
    Args:
        minutes: Nombre de minutes avant expiration
    
    Returns:
        Nombre d'appels nettoyés
    """
    try:
        cutoff = datetime.utcnow() - timedelta(minutes=minutes)
        stale_calls = CallSession.query.filter(
            CallSession.status == 'ringing',
            CallSession.created_at < cutoff
        ).all()
        
        count = 0
        for call in stale_calls:
            call.status = 'missed'
            call.ended_at = datetime.utcnow()
            count += 1
        
        db.session.commit()
        
        if count > 0:
            logger.info(f"🧹 {count} appels expirés nettoyés")
        
        return count
        
    except Exception as e:
        db.session.rollback()
        logger.error(f"❌ Erreur cleanup_stale_calls: {e}")
        return 0
