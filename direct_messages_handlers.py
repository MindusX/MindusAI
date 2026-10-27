"""
Handlers pour la messagerie directe (Direct Messages) - Mindus Forge
Gère la logique métier des conversations et messages entre utilisateurs.
Fonctionnalités: Création de conversations, envoi de messages, lecture, suppression.
🆕 AMÉLIORÉ: Recherche avancée avec filtres (skills, location, company, etc.)
🆕 AMÉLIORÉ: Statistiques de présence des utilisateurs
🆕 AMÉLIORÉ: Intégration avec les profils publics
"""

import io
import json
import logging
import os
import re
from datetime import datetime
from typing import List, Dict, Optional, Any, Tuple
from sqlalchemy import or_, and_, func, desc, asc, text
from flask import current_app

from models import db, User, DirectConversation, DirectMessage, Notification
from models import UserProfile, UserSkill, UserExperience
from models_social import CALL_EVENT_PREFIX, MEDIA_EVENT_PREFIX, DirectAttachment

logger = logging.getLogger(__name__)


# ============================================================
# FONCTIONS DE RECHERCHE D'UTILISATEURS (AMÉLIORÉE)
# ============================================================

def search_users(
    query: str,
    current_user_id: int,
    limit: int = 20,
    filters: Optional[Dict[str, Any]] = None
) -> List[Dict[str, Any]]:
    """
    Recherche des utilisateurs par nom, username ou email.
    AMÉLIORÉ: Supporte des filtres supplémentaires pour la recherche avancée.
    
    Args:
        query: Terme de recherche (minimum 2 caractères)
        current_user_id: ID de l'utilisateur connecté
        limit: Nombre maximum de résultats
        filters: Filtres supplémentaires (skills, location, company, etc.)
    
    Returns:
        Liste des utilisateurs trouvés formatée avec informations enrichies
    """
    try:
        if not query or len(query.strip()) < 2:
            return []
        
        filters = filters or {}
        search_term = f"%{query.strip().lower()}%"
        
        # Construire la requête de base
        users_query = User.query.filter(
            User.id != current_user_id,
            User.is_active == True
        )
        
        # Recherche textuelle
        users_query = users_query.filter(
            or_(
                func.lower(User.name).like(search_term),
                func.lower(User.username).like(search_term),
                func.lower(User.email).like(search_term),
                func.lower(User.custom_email).like(search_term),
                func.lower(User.bio).like(search_term),
                func.lower(User.location).like(search_term),
                func.lower(User.company).like(search_term)
            )
        )
        
        # ============================================================
        # FILTRES AVANCÉS
        # ============================================================
        
        # Filtre par localisation
        if filters.get('location'):
            users_query = users_query.filter(
                User.location.ilike(f"%{filters['location'].strip()}%")
            )
        
        # Filtre par entreprise
        if filters.get('company'):
            users_query = users_query.filter(
                User.company.ilike(f"%{filters['company'].strip()}%")
            )
        
        # Filtre par compétences (jointure avec UserSkill)
        if filters.get('skills'):
            skills_list = [s.strip().title() for s in filters['skills'].split(',') if s.strip()]
            if skills_list:
                # Sous-requête pour les compétences
                skill_subquery = db.session.query(
                    UserSkill.user_id,
                    func.count(UserSkill.id).label('skill_count')
                ).filter(
                    UserSkill.skill_name.in_(skills_list)
                ).group_by(UserSkill.user_id).subquery()
                
                users_query = users_query.join(
                    skill_subquery,
                    User.id == skill_subquery.c.user_id,
                    isouter=True
                ).filter(skill_subquery.c.skill_count >= 1)
        
        # Filtre par plan VIP
        if filters.get('vip_only'):
            from models import Subscription
            users_query = users_query.join(
                Subscription,
                User.id == Subscription.user_id,
                isouter=True
            ).filter(Subscription.plan_type.like('vip_%'))
        
        # Filtre par utilisateurs en ligne
        if filters.get('online_only'):
            users_query = users_query.filter(
                User.last_login > datetime.utcnow() - timedelta(minutes=5)
            )
        
        # Exécuter la requête
        users = users_query.limit(limit).all()
        
        # ============================================================
        # FORMATER LES RÉSULTATS AVEC INFOS ENRICHIES
        # ============================================================
        results = []
        for user in users:
            # Déterminer l'email principal
            email = user.custom_email or user.email
            if email and '@users.noreply.github.com' in email:
                email = None
            
            # Récupérer le profil public
            profile = UserProfile.query.filter_by(user_id=user.id).first()
            
            # Récupérer les compétences
            skills = UserSkill.query.filter_by(user_id=user.id).all()
            
            # Récupérer le statut de présence
            from handlers import get_user_presence_status
            presence_status = get_user_presence_status(user.id)
            
            # Vérifier si déjà en conversation
            existing_conversation = DirectConversation.query.filter(
                or_(
                    and_(
                        DirectConversation.participant1_id == current_user_id,
                        DirectConversation.participant2_id == user.id
                    ),
                    and_(
                        DirectConversation.participant1_id == user.id,
                        DirectConversation.participant2_id == current_user_id
                    )
                ),
                DirectConversation.participant1_deleted == False,
                DirectConversation.participant2_deleted == False
            ).first()
            
            results.append({
                'id': user.id,
                'name': user.name or user.username or 'User',
                'username': user.username,
                'email': email,
                'avatar_url': user.avatar_url,
                'platform': user.platform,
                'bio': user.bio,
                'location': user.location,
                'company': user.company,
                'headline': profile.headline if profile else None,
                'connections_count': profile.connections_count if profile else 0,
                'is_public': profile.is_public if profile else True,
                'skills': [s.skill_name for s in skills],
                'presence_status': presence_status,
                'is_online': presence_status == 'online',
                'has_conversation': existing_conversation is not None,
                'conversation_uuid': existing_conversation.conversation_uuid if existing_conversation else None,
                'last_active': user.last_login.isoformat() if user.last_login else None
            })
        
        logger.info(f"🔍 Recherche utilisateurs: '{query}' -> {len(results)} résultats avec filtres")
        return results
        
    except Exception as e:
        logger.error(f"❌ Erreur search_users: {e}")
        import traceback
        traceback.print_exc()
        return []


# ============================================================
# FONCTIONS DE RECHERCHE AVANCÉE AVEC PAGINATION
# ============================================================

def search_users_advanced(
    current_user_id: int,
    query: Optional[str] = None,
    location: Optional[str] = None,
    company: Optional[str] = None,
    skills: Optional[List[str]] = None,
    min_connections: Optional[int] = None,
    max_connections: Optional[int] = None,
    plan_type: Optional[str] = None,
    only_online: bool = False,
    page: int = 1,
    per_page: int = 20
) -> Dict[str, Any]:
    """
    Recherche avancée d'utilisateurs avec pagination et multiples filtres.
    Utilisé pour la page /search_profile.
    
    Args:
        current_user_id: ID de l'utilisateur connecté
        query: Terme de recherche textuelle
        location: Filtre par localisation
        company: Filtre par entreprise
        skills: Liste de compétences
        min_connections: Nombre minimum de connexions
        max_connections: Nombre maximum de connexions
        plan_type: Filtre par type de plan
        only_online: Filtrer uniquement les utilisateurs en ligne
        page: Numéro de page
        per_page: Nombre de résultats par page
    
    Returns:
        Dictionnaire avec les résultats et métadonnées de pagination
    """
    try:
        # Construire la requête de base
        users_query = User.query.filter(
            User.id != current_user_id,
            User.is_active == True
        )
        
        # Joindre le profil public
        users_query = users_query.join(
            UserProfile,
            User.id == UserProfile.user_id,
            isouter=True
        )
        
        # ============================================================
        # FILTRES
        # ============================================================
        
        # Recherche textuelle
        if query:
            search_term = f"%{query.strip().lower()}%"
            users_query = users_query.filter(
                or_(
                    func.lower(User.name).like(search_term),
                    func.lower(User.username).like(search_term),
                    func.lower(User.bio).like(search_term),
                    func.lower(User.location).like(search_term),
                    func.lower(User.company).like(search_term),
                    func.lower(UserProfile.headline).like(search_term)
                )
            )
        
        # Filtre par localisation
        if location:
            users_query = users_query.filter(
                User.location.ilike(f"%{location.strip()}%")
            )
        
        # Filtre par entreprise
        if company:
            users_query = users_query.filter(
                User.company.ilike(f"%{company.strip()}%")
            )
        
        # Filtre par compétences
        if skills and len(skills) > 0:
            skill_subquery = db.session.query(
                UserSkill.user_id,
                func.count(UserSkill.id).label('skill_count')
            ).filter(
                UserSkill.skill_name.in_([s.strip().title() for s in skills])
            ).group_by(UserSkill.user_id).subquery()
            
            users_query = users_query.join(
                skill_subquery,
                User.id == skill_subquery.c.user_id,
                isouter=True
            ).filter(skill_subquery.c.skill_count >= 1)
        
        # Filtre par nombre de connexions
        if min_connections is not None:
            users_query = users_query.filter(UserProfile.connections_count >= min_connections)
        if max_connections is not None:
            users_query = users_query.filter(UserProfile.connections_count <= max_connections)
        
        # Filtre par type de plan
        if plan_type:
            from models import Subscription
            users_query = users_query.join(
                Subscription,
                User.id == Subscription.user_id,
                isouter=True
            )
            if plan_type == 'free':
                users_query = users_query.filter(Subscription.id.is_(None))
            elif plan_type == 'vip':
                users_query = users_query.filter(Subscription.plan_type.like('vip_%'))
            else:
                users_query = users_query.filter(Subscription.plan_type == plan_type)
        
        # Filtre par utilisateurs en ligne
        if only_online:
            users_query = users_query.filter(
                User.last_login > datetime.utcnow() - timedelta(minutes=5)
            )
        
        # Filtre par profils publics uniquement
        users_query = users_query.filter(UserProfile.is_public == True)
        
        # ============================================================
        # PAGINATION
        # ============================================================
        total = users_query.count()
        offset = (page - 1) * per_page
        
        users = users_query.order_by(
            desc(UserProfile.connections_count),
            desc(User.last_login)
        ).offset(offset).limit(per_page).all()
        
        # ============================================================
        # FORMATER LES RÉSULTATS
        # ============================================================
        results = []
        from handlers import get_user_presence_status
        
        for user in users:
            profile = UserProfile.query.filter_by(user_id=user.id).first()
            skills_list = UserSkill.query.filter_by(user_id=user.id).all()
            
            # Vérifier le statut de connexion
            connection = UserConnection.query.filter(
                or_(
                    and_(
                        UserConnection.user_id == current_user_id,
                        UserConnection.connected_user_id == user.id,
                        UserConnection.status == 'accepted'
                    ),
                    and_(
                        UserConnection.user_id == user.id,
                        UserConnection.connected_user_id == current_user_id,
                        UserConnection.status == 'accepted'
                    )
                )
            ).first()
            
            presence = get_user_presence_status(user.id)
            
            results.append({
                'id': user.id,
                'name': user.name or user.username,
                'username': user.username,
                'avatar_url': user.avatar_url,
                'bio': user.bio,
                'location': user.location,
                'company': user.company,
                'headline': profile.headline if profile else None,
                'connections_count': profile.connections_count if profile else 0,
                'skills': [s.skill_name for s in skills_list],
                'presence_status': presence,
                'is_online': presence == 'online',
                'is_connected': connection is not None,
                'platform': user.platform,
                'last_active': user.last_login.isoformat() if user.last_login else None
            })
        
        total_pages = (total + per_page - 1) // per_page if total > 0 else 1
        
        return {
            'success': True,
            'results': results,
            'pagination': {
                'current_page': page,
                'per_page': per_page,
                'total': total,
                'total_pages': total_pages,
                'has_next': page < total_pages,
                'has_prev': page > 1
            }
        }
        
    except Exception as e:
        logger.error(f"❌ Erreur search_users_advanced: {e}")
        import traceback
        traceback.print_exc()
        return {'success': False, 'error': str(e), 'results': []}


# ============================================================
# FONCTIONS POUR LES CONVERSATIONS (CONSERVÉES)
# ============================================================

def _iso(dt) -> Optional[str]:
    return dt.isoformat() if dt else None


def _other_last_read(conv, user_id):
    """Date à laquelle l'AUTRE participant a lu la conversation (accusé de lecture)."""
    return conv.participant2_last_read_at if conv.participant1_id == user_id else conv.participant1_last_read_at


def _visible_conversations_filter(user_id: int):
    return or_(
        and_(DirectConversation.participant1_id == user_id, DirectConversation.participant1_deleted == False),  # noqa: E712
        and_(DirectConversation.participant2_id == user_id, DirectConversation.participant2_deleted == False)   # noqa: E712
    )


def _unread_total_fast(user_id: int) -> int:
    """Nombre total de messages non lus en UNE requête SQL (les évènements d'appel
    ne comptent que s'il s'agit d'un appel manqué)."""
    m, c = DirectMessage, DirectConversation
    unread_p1 = and_(
        c.participant1_id == user_id, c.participant1_deleted == False,  # noqa: E712
        or_(c.participant1_last_read_at.is_(None), m.created_at > c.participant1_last_read_at)
    )
    unread_p2 = and_(
        c.participant2_id == user_id, c.participant2_deleted == False,  # noqa: E712
        or_(c.participant2_last_read_at.is_(None), m.created_at > c.participant2_last_read_at)
    )
    call_ok = or_(~m.content.startswith(CALL_EVENT_PREFIX), m.content.contains('"o": "missed"'))
    return db.session.query(func.count(m.id)).join(c, m.conversation_id == c.id).filter(
        m.sender_id != user_id, or_(unread_p1, unread_p2), call_ok
    ).scalar() or 0


def get_sync_state(user_id: int, conversation_uuid: Optional[str] = None, after_id: int = 0) -> Dict[str, Any]:
    """
    Synchronisation légère appelée toutes les quelques secondes par la page
    messagerie (remplace le rechargement complet de la liste toutes les 30 s) :
      - total de non lus
      - "list_version" : change dès qu'il faut recharger la liste des conversations
      - nouveaux messages de la conversation ouverte + accusé de lecture + présence
    """
    try:
        from handlers import get_user_presence_status

        last_ts, count = db.session.query(
            func.max(func.coalesce(DirectConversation.last_message_at, DirectConversation.created_at)),
            func.count(DirectConversation.id)
        ).filter(_visible_conversations_filter(user_id)).one()

        unread_total = _unread_total_fast(user_id)

        result: Dict[str, Any] = {
            'success': True,
            'unread_total': unread_total,
            'list_version': f"{_iso(last_ts)}|{count}|{unread_total}",
            'messages': [],
        }

        if conversation_uuid:
            conv = DirectConversation.query.filter_by(conversation_uuid=conversation_uuid).first()
            if conv and conv.is_participant(user_id):
                new_msgs = DirectMessage.query.filter(
                    DirectMessage.conversation_id == conv.id,
                    DirectMessage.id > (after_id or 0)
                ).order_by(DirectMessage.id.asc()).limit(100).all()
                other_id = conv.get_other_participant(user_id)
                result['messages'] = [mm.to_dict(user_id) for mm in new_msgs]
                result['other_last_read_at'] = _iso(_other_last_read(conv, user_id))
                result['other_presence'] = get_user_presence_status(other_id)

        return result
    except Exception as e:
        logger.error(f"❌ Erreur get_sync_state: {e}")
        return {'success': False, 'error': str(e)}


def touch_user_presence(user_id: int, min_interval_seconds: int = 30) -> bool:
    """Heartbeat de présence (utilisé par /presence/ping). N'écrit en base que si nécessaire."""
    try:
        user = User.query.get(user_id)
        if not user:
            return False
        if user.last_login and (datetime.utcnow() - user.last_login).total_seconds() < min_interval_seconds:
            return True
        user.last_login = datetime.utcnow()
        db.session.commit()
        return True
    except Exception as e:
        db.session.rollback()
        logger.error(f"❌ Erreur touch_user_presence: {e}")
        return False


def get_or_create_direct_conversation(user1_id: int, user2_id: int) -> Optional[Dict[str, Any]]:
    """
    Récupère une conversation existante entre deux utilisateurs ou en crée une nouvelle.
    Normalise l'ordre des participants pour éviter les duplications.
    
    Args:
        user1_id: ID du premier utilisateur
        user2_id: ID du second utilisateur
    
    Returns:
        Dictionnaire de la conversation ou None en cas d'erreur
    """
    try:
        # Empêcher une conversation avec soi-même
        if user1_id == user2_id:
            logger.warning(f"⚠️ Tentative de conversation avec soi-même: user {user1_id}")
            return None
        
        # Normaliser l'ordre des participants
        if user1_id > user2_id:
            participant1_id, participant2_id = user2_id, user1_id
        else:
            participant1_id, participant2_id = user1_id, user2_id
        
        # Vérifier que les deux utilisateurs existent
        user1 = User.query.get(participant1_id)
        user2 = User.query.get(participant2_id)
        
        if not user1 or not user2:
            logger.error(f"❌ Utilisateur non trouvé: {participant1_id} ou {participant2_id}")
            return None
        
        # Chercher une conversation existante
        conversation = DirectConversation.query.filter_by(
            participant1_id=participant1_id,
            participant2_id=participant2_id
        ).first()
        
        if conversation:
            logger.info(f"📨 Conversation existante trouvée: {conversation.conversation_uuid}")
            return conversation.to_dict()
        
        # Créer une nouvelle conversation
        new_conversation = DirectConversation(
            participant1_id=participant1_id,
            participant2_id=participant2_id,
            created_at=datetime.utcnow(),
            updated_at=datetime.utcnow()
        )
        
        db.session.add(new_conversation)
        db.session.commit()
        
        logger.info(f"✅ Nouvelle conversation créée: {new_conversation.conversation_uuid}")
        return new_conversation.to_dict()
        
    except Exception as e:
        db.session.rollback()
        logger.error(f"❌ Erreur get_or_create_direct_conversation: {e}")
        return None


def get_user_direct_conversations(user_id: int) -> List[Dict[str, Any]]:
    """
    Récupère toutes les conversations d'un utilisateur, triées par le dernier message.
    N'inclut pas les conversations marquées comme supprimées pour cet utilisateur.
    AMÉLIORÉ: Ajoute les statuts de présence des participants.
    
    Args:
        user_id: ID de l'utilisateur
    
    Returns:
        Liste des conversations formatées avec statuts de présence
    """
    try:
        from handlers import get_user_presence_status
        
        # Récupérer les conversations où l'utilisateur est participant
        conversations = DirectConversation.query.filter(
            or_(
                and_(
                    DirectConversation.participant1_id == user_id,
                    DirectConversation.participant1_deleted == False
                ),
                and_(
                    DirectConversation.participant2_id == user_id,
                    DirectConversation.participant2_deleted == False
                )
            )
        ).order_by(
            # Tri par dernier message (et non par updated_at, qui bouge à chaque lecture)
            func.coalesce(DirectConversation.last_message_at, DirectConversation.created_at).desc()
        ).all()
        
        results = []
        for conv in conversations:
            # Vérifier que l'autre participant existe encore
            other_id = conv.get_other_participant(user_id)
            other_user = User.query.get(other_id)
            
            if not other_user:
                # Si l'autre utilisateur n'existe plus, marquer comme supprimé
                if conv.participant1_id == user_id:
                    conv.participant1_deleted = True
                else:
                    conv.participant2_deleted = True
                db.session.commit()
                continue
            
            # Ajouter le statut de présence
            presence_status = get_user_presence_status(other_id)
            
            # Récupérer le profil de l'autre utilisateur
            profile = UserProfile.query.filter_by(user_id=other_id).first()
            
            conv_dict = conv.to_dict(user_id)
            conv_dict['other_user']['presence_status'] = presence_status
            conv_dict['other_user']['is_online'] = presence_status == 'online'
            conv_dict['other_user']['headline'] = profile.headline if profile else None
            
            # Accusé de lecture de l'autre participant + auteur du dernier message
            conv_dict['other_last_read_at'] = _iso(_other_last_read(conv, user_id))
            last_msg = DirectMessage.query.filter_by(conversation_id=conv.id).order_by(
                DirectMessage.id.desc()
            ).first()
            conv_dict['last_message_is_self'] = bool(last_msg and last_msg.sender_id == user_id)
            conv_dict['last_message_id'] = last_msg.id if last_msg else None
            
            # Ajouter le nombre de messages non lus
            conv_dict['unread_count'] = conv.get_unread_count(user_id)
            
            results.append(conv_dict)
        
        logger.info(f"📋 {len(results)} conversations récupérées pour user {user_id}")
        return results
        
    except Exception as e:
        logger.error(f"❌ Erreur get_user_direct_conversations: {e}")
        return []


def get_direct_conversation_details(user_id: int, conversation_uuid: str) -> Optional[Dict[str, Any]]:
    """
    Récupère les détails d'une conversation spécifique.
    Vérifie que l'utilisateur est un participant.
    AMÉLIORÉ: Ajoute les statuts de présence.
    
    Args:
        user_id: ID de l'utilisateur
        conversation_uuid: UUID de la conversation
    
    Returns:
        Dictionnaire de la conversation ou None
    """
    try:
        from handlers import get_user_presence_status
        
        conversation = DirectConversation.query.filter_by(
            conversation_uuid=conversation_uuid
        ).first()
        
        if not conversation:
            logger.warning(f"⚠️ Conversation non trouvée: {conversation_uuid}")
            return None
        
        if not conversation.is_participant(user_id):
            logger.warning(f"⚠️ User {user_id} n'est pas participant de {conversation_uuid}")
            return None
        
        # Vérifier si l'utilisateur a supprimé la conversation
        if (conversation.participant1_id == user_id and conversation.participant1_deleted) or \
           (conversation.participant2_id == user_id and conversation.participant2_deleted):
            logger.info(f"ℹ️ Conversation {conversation_uuid} supprimée par user {user_id}")
            return None
        
        conv_dict = conversation.to_dict(user_id)
        
        # Ajouter les statuts de présence
        other_id = conversation.get_other_participant(user_id)
        conv_dict['other_user']['presence_status'] = get_user_presence_status(other_id)
        conv_dict['other_user']['is_online'] = get_user_presence_status(other_id) == 'online'
        
        return conv_dict
        
    except Exception as e:
        logger.error(f"❌ Erreur get_direct_conversation_details: {e}")
        return None


def delete_direct_conversation_for_user(user_id: int, conversation_uuid: str) -> bool:
    """
    Marque une conversation comme supprimée pour un utilisateur (soft delete).
    
    Args:
        user_id: ID de l'utilisateur
        conversation_uuid: UUID de la conversation
    
    Returns:
        True si succès, False sinon
    """
    try:
        conversation = DirectConversation.query.filter_by(
            conversation_uuid=conversation_uuid
        ).first()
        
        if not conversation:
            logger.warning(f"⚠️ Conversation non trouvée: {conversation_uuid}")
            return False
        
        if not conversation.is_participant(user_id):
            logger.warning(f"⚠️ User {user_id} n'est pas participant de {conversation_uuid}")
            return False
        
        # Marquer comme supprimé pour cet utilisateur
        if conversation.participant1_id == user_id:
            conversation.participant1_deleted = True
        else:
            conversation.participant2_deleted = True
        
        db.session.commit()
        
        logger.info(f"🗑️ Conversation {conversation_uuid} supprimée pour user {user_id}")
        return True
        
    except Exception as e:
        db.session.rollback()
        logger.error(f"❌ Erreur delete_direct_conversation_for_user: {e}")
        return False


# ============================================================
# FONCTIONS POUR LES MESSAGES (CONSERVÉES AVEC AMÉLIORATIONS)
# ============================================================

def send_direct_message(
    sender_id: int,
    receiver_id: int,
    content: str
) -> Optional[Dict[str, Any]]:
    """
    Envoie un message direct entre deux utilisateurs.
    1. Récupère ou crée la conversation.
    2. Crée le nouveau message.
    3. Met à jour les métadonnées de la conversation.
    4. Crée une notification pour le destinataire.
    
    Args:
        sender_id: ID de l'expéditeur
        receiver_id: ID du destinataire
        content: Contenu du message
    
    Returns:
        Dictionnaire du message créé ou None en cas d'erreur
    """
    try:
        if not content or len(content.strip()) == 0:
            logger.warning("⚠️ Tentative d'envoi de message vide")
            return None
        
        if sender_id == receiver_id:
            logger.warning(f"⚠️ Tentative d'auto-envoi de message par user {sender_id}")
            return None
        
        # Vérifier que le destinataire existe
        receiver = User.query.get(receiver_id)
        if not receiver:
            logger.error(f"❌ Destinataire non trouvé: {receiver_id}")
            return None
        
        # Normaliser l'ordre des participants
        if sender_id > receiver_id:
            participant1_id, participant2_id = receiver_id, sender_id
        else:
            participant1_id, participant2_id = sender_id, receiver_id
        
        # Récupérer ou créer la conversation
        conversation = DirectConversation.query.filter_by(
            participant1_id=participant1_id,
            participant2_id=participant2_id
        ).first()
        
        if not conversation:
            conversation = DirectConversation(
                participant1_id=participant1_id,
                participant2_id=participant2_id,
                created_at=datetime.utcnow(),
                updated_at=datetime.utcnow()
            )
            db.session.add(conversation)
            db.session.flush()  # Pour obtenir l'ID
        
        # Si la conversation était supprimée par l'expéditeur, la restaurer
        if conversation.participant1_id == sender_id and conversation.participant1_deleted:
            conversation.participant1_deleted = False
        elif conversation.participant2_id == sender_id and conversation.participant2_deleted:
            conversation.participant2_deleted = False
        
        # Créer le message
        new_message = DirectMessage(
            conversation_id=conversation.id,
            sender_id=sender_id,
            content=content.strip(),
            created_at=datetime.utcnow()
        )
        
        db.session.add(new_message)
        
        # Mettre à jour les métadonnées de la conversation
        conversation.last_message_preview = content[:255]
        conversation.last_message_at = datetime.utcnow()
        conversation.updated_at = datetime.utcnow()
        
        # Si le destinataire a lu tous les messages, on réinitialise son last_read
        # pour indiquer qu'il y a de nouveaux messages
        if conversation.participant1_id == receiver_id:
            # Le destinataire est participant1
            conversation.participant1_last_read_at = None
        else:
            # Le destinataire est participant2
            conversation.participant2_last_read_at = None
        
        db.session.commit()
        
        logger.info(f"💬 Message envoyé: {sender_id} -> {receiver_id} (conv: {conversation.conversation_uuid})")
        
        _notify_new_message(conversation, sender_id, receiver_id, content)
        
        return new_message.to_dict(sender_id)
        
    except Exception as e:
        db.session.rollback()
        logger.error(f"❌ Erreur send_direct_message: {e}")
        import traceback
        traceback.print_exc()
        return None


def get_conversation_messages(
    conversation_uuid: str,
    user_id: int,
    limit: int = 50,
    before_id: Optional[int] = None
) -> Dict[str, Any]:
    """
    Récupère les messages d'une conversation avec pagination.
    Marque les messages non lus comme lus pour l'utilisateur.
    AMÉLIORÉ: Ajoute le statut de présence de l'autre participant.
    
    Args:
        conversation_uuid: UUID de la conversation
        user_id: ID de l'utilisateur (pour vérification et marquage)
        limit: Nombre de messages à récupérer
        before_id: ID du message avant lequel récupérer (pour le chargement infini)
    
    Returns:
        Dictionnaire avec les messages et métadonnées de pagination
    """
    try:
        from handlers import get_user_presence_status
        
        conversation = DirectConversation.query.filter_by(
            conversation_uuid=conversation_uuid
        ).first()
        
        if not conversation:
            logger.warning(f"⚠️ Conversation non trouvée: {conversation_uuid}")
            return {'success': False, 'error': 'Conversation not found', 'messages': []}
        
        if not conversation.is_participant(user_id):
            logger.warning(f"⚠️ User {user_id} n'est pas participant de {conversation_uuid}")
            return {'success': False, 'error': 'Not authorized', 'messages': []}
        
        # Construire la requête
        query = DirectMessage.query.filter_by(
            conversation_id=conversation.id
        )
        
        # Pagination (chargement infini vers le haut)
        if before_id:
            query = query.filter(DirectMessage.id < before_id)
        
        # Récupérer les messages (du plus récent au plus ancien pour la pagination)
        messages = query.order_by(DirectMessage.created_at.desc()).limit(limit).all()
        messages.reverse()  # Remettre dans l'ordre chronologique pour l'affichage
        
        # Vérifier s'il y a plus de messages
        has_more = False
        if messages:
            first_msg_id = messages[0].id
            older_count = DirectMessage.query.filter(
                DirectMessage.conversation_id == conversation.id,
                DirectMessage.id < first_msg_id
            ).count()
            has_more = older_count > 0
        
        # ============================================================
        # MARQUER LES MESSAGES NON LUS COMME LUS
        # ============================================================
        if user_id == conversation.participant1_id:
            last_read = conversation.participant1_last_read_at
        else:
            last_read = conversation.participant2_last_read_at
        
        # Récupérer les messages non lus (envoyés par l'autre)
        unread_query = DirectMessage.query.filter(
            DirectMessage.conversation_id == conversation.id,
            DirectMessage.sender_id != user_id
        )
        
        if last_read:
            unread_query = unread_query.filter(DirectMessage.created_at > last_read)
        
        unread_messages = unread_query.all()
        
        if unread_messages:
            # Marquer la conversation comme lue pour cet utilisateur
            now = datetime.utcnow()
            if user_id == conversation.participant1_id:
                conversation.participant1_last_read_at = now
            else:
                conversation.participant2_last_read_at = now
            db.session.commit()
            logger.info(f"📖 {len(unread_messages)} messages marqués comme lus pour user {user_id}")
        
        # Formater les messages
        formatted_messages = [m.to_dict(user_id) for m in messages]
        
        # Récupérer le nom de l'autre participant pour l'affichage
        other_id = conversation.get_other_participant(user_id)
        other_user = User.query.get(other_id)
        
        # Ajouter le statut de présence
        presence_status = get_user_presence_status(other_id) if other_user else 'offline'
        is_online = presence_status == 'online'
        
        return {
            'success': True,
            'messages': formatted_messages,
            'conversation': conversation.to_dict(user_id),
            'other_user': {
                'id': other_user.id if other_user else None,
                'name': other_user.name if other_user else 'Unknown User',
                'username': other_user.username if other_user else 'unknown',
                'avatar_url': other_user.avatar_url if other_user else None,
                'presence_status': presence_status,
                'is_online': is_online
            } if other_user else None,
            'pagination': {
                'limit': limit,
                'has_more': has_more,
                'before_id': messages[0].id if messages else None
            },
            'unread_marked_count': len(unread_messages),
            'other_last_read_at': _iso(_other_last_read(conversation, user_id))
        }
        
    except Exception as e:
        logger.error(f"❌ Erreur get_conversation_messages: {e}")
        import traceback
        traceback.print_exc()
        return {'success': False, 'error': str(e), 'messages': []}


def mark_conversation_as_read(user_id: int, conversation_uuid: str) -> int:
    """
    Marque tous les messages d'une conversation comme lus pour un utilisateur.
    
    Args:
        user_id: ID de l'utilisateur
        conversation_uuid: UUID de la conversation
    
    Returns:
        Nombre de messages marqués comme lus
    """
    try:
        conversation = DirectConversation.query.filter_by(
            conversation_uuid=conversation_uuid
        ).first()
        
        if not conversation:
            logger.warning(f"⚠️ Conversation non trouvée: {conversation_uuid}")
            return 0
        
        if not conversation.is_participant(user_id):
            logger.warning(f"⚠️ User {user_id} n'est pas participant de {conversation_uuid}")
            return 0
        
        # Mettre à jour le last_read_at
        now = datetime.utcnow()
        if user_id == conversation.participant1_id:
            conversation.participant1_last_read_at = now
        else:
            conversation.participant2_last_read_at = now
        
        db.session.commit()
        
        # Compter les messages marqués comme lus (pour l'info)
        if user_id == conversation.participant1_id:
            count = DirectMessage.query.filter(
                DirectMessage.conversation_id == conversation.id,
                DirectMessage.sender_id == conversation.participant2_id,
                DirectMessage.created_at <= now
            ).count()
        else:
            count = DirectMessage.query.filter(
                DirectMessage.conversation_id == conversation.id,
                DirectMessage.sender_id == conversation.participant1_id,
                DirectMessage.created_at <= now
            ).count()
        
        logger.info(f"📖 Conversation {conversation_uuid} marquée comme lue pour user {user_id}")
        return count
        
    except Exception as e:
        db.session.rollback()
        logger.error(f"❌ Erreur mark_conversation_as_read: {e}")
        return 0


def get_unread_direct_message_count(user_id: int) -> int:
    """
    Nombre total de messages non lus pour un utilisateur (toutes conversations).
    Utilisé pour la bulle de notification de la barre de navigation.
    """
    try:
        return _unread_total_fast(user_id)
    except Exception as e:
        logger.error(f"❌ Erreur get_unread_direct_message_count: {e}")
        return 0


def get_unread_conversations_count(user_id: int) -> Dict[int, int]:
    """
    Récupère le nombre de messages non lus par conversation pour un utilisateur.
    Utile pour afficher les badges sur la liste des conversations.
    
    Args:
        user_id: ID de l'utilisateur
    
    Returns:
        Dictionnaire {conversation_id: unread_count}
    """
    try:
        conversations = DirectConversation.query.filter(
            or_(
                and_(
                    DirectConversation.participant1_id == user_id,
                    DirectConversation.participant1_deleted == False
                ),
                and_(
                    DirectConversation.participant2_id == user_id,
                    DirectConversation.participant2_deleted == False
                )
            )
        ).all()
        
        result = {}
        for conv in conversations:
            count = conv.get_unread_count(user_id)
            if count > 0:
                result[conv.conversation_uuid] = count
        
        return result
        
    except Exception as e:
        logger.error(f"❌ Erreur get_unread_conversations_count: {e}")
        return {}


# ============================================================
# FONCTIONS POUR LES STATISTIQUES DE CONVERSATION
# ============================================================

def get_conversation_stats(user_id: int) -> Dict[str, Any]:
    """
    Récupère les statistiques de messagerie d'un utilisateur.
    
    Args:
        user_id: ID de l'utilisateur
    
    Returns:
        Dictionnaire avec les statistiques
    """
    try:
        total_conversations = DirectConversation.query.filter(
            or_(
                and_(
                    DirectConversation.participant1_id == user_id,
                    DirectConversation.participant1_deleted == False
                ),
                and_(
                    DirectConversation.participant2_id == user_id,
                    DirectConversation.participant2_deleted == False
                )
            )
        ).count()
        
        total_messages = DirectMessage.query.filter(
            DirectMessage.sender_id == user_id
        ).count()
        
        total_unread = get_unread_direct_message_count(user_id)
        
        # Messages reçus
        received_messages = DirectMessage.query.filter(
            DirectMessage.conversation_id.in_(
                db.session.query(DirectConversation.id).filter(
                    or_(
                        DirectConversation.participant1_id == user_id,
                        DirectConversation.participant2_id == user_id
                    )
                )
            ),
            DirectMessage.sender_id != user_id
        ).count()
        
        return {
            'success': True,
            'stats': {
                'total_conversations': total_conversations,
                'total_messages_sent': total_messages,
                'total_messages_received': received_messages,
                'total_unread': total_unread,
                'has_conversations': total_conversations > 0
            }
        }
        
    except Exception as e:
        logger.error(f"❌ Erreur get_conversation_stats: {e}")
        return {'success': False, 'error': str(e)}


# ============================================================
# FONCTIONS POUR LA RECHERCHE DE CONVERSATIONS
# ============================================================

def search_conversations(user_id: int, query: str, limit: int = 20) -> List[Dict[str, Any]]:
    """
    Recherche dans les conversations d'un utilisateur par contenu de message.
    
    Args:
        user_id: ID de l'utilisateur
        query: Terme de recherche
        limit: Nombre maximum de résultats
    
    Returns:
        Liste des conversations correspondantes
    """
    try:
        if not query or len(query.strip()) < 2:
            return []
        
        search_term = f"%{query.strip().lower()}%"
        
        # Récupérer les conversations où l'utilisateur est participant
        conversations = DirectConversation.query.filter(
            or_(
                and_(
                    DirectConversation.participant1_id == user_id,
                    DirectConversation.participant1_deleted == False
                ),
                and_(
                    DirectConversation.participant2_id == user_id,
                    DirectConversation.participant2_deleted == False
                )
            )
        ).all()
        
        # Filtrer les conversations qui contiennent le terme de recherche dans les messages
        results = []
        for conv in conversations:
            # Compter les messages correspondants
            matching_messages = DirectMessage.query.filter(
                DirectMessage.conversation_id == conv.id,
                func.lower(DirectMessage.content).like(search_term)
            ).count()
            
            if matching_messages > 0:
                conv_dict = conv.to_dict(user_id)
                conv_dict['matching_messages_count'] = matching_messages
                results.append(conv_dict)
        
        # Trier par nombre de correspondances
        results.sort(key=lambda x: x.get('matching_messages_count', 0), reverse=True)
        
        return results[:limit]
        
    except Exception as e:
        logger.error(f"❌ Erreur search_conversations: {e}")
        return []



# ============================================================
# NOTIFICATION D'UN NOUVEAU MESSAGE (texte ou média)
# ============================================================

_MEDIA_NOTIF_LABELS = {
    'image': '📷 Photo',
    'video': '🎥 Vidéo',
    'voice': '🎤 Message vocal',
}


def _notification_preview(content: str) -> str:
    """Texte court affiché dans la notification (les médias ne montrent pas leur JSON)."""
    if content and content.startswith(MEDIA_EVENT_PREFIX):
        try:
            info = json.loads(content[len(MEDIA_EVENT_PREFIX):])
            label = _MEDIA_NOTIF_LABELS.get(info.get('k'), '📎 Fichier')
            caption = (info.get('c') or '').strip()
            return f"{label} · {caption[:40]}" if caption else label
        except Exception:
            return '📎 Fichier'
    preview = content[:50] if len(content) > 50 else content
    if len(content) > 50:
        preview += '...'
    return preview


def _notify_new_message(conversation, sender_id: int, receiver_id: int, content: str) -> None:
    """Crée la notification (cloche) du destinataire. N'échoue jamais."""
    try:
        from notification_handlers import create_notification
        sender = User.query.get(sender_id)
        sender_name = (sender.name or sender.username) if sender else None
        sender_name = sender_name or 'Un utilisateur'
        preview = _notification_preview(content)

        create_notification(
            user_id=receiver_id,
            notification_type='new_direct_message',
            title=f'💬 Nouveau message de {sender_name}',
            message=preview,
            link=f'/messages/{conversation.conversation_uuid}',
            extra_data={
                'sender_id': sender_id,
                'sender_name': sender_name,
                'conversation_uuid': conversation.conversation_uuid,
                'message_preview': preview
            }
        )
        logger.info(f"🔔 Notification de message envoyée à user {receiver_id}")
    except Exception as notif_error:
        logger.warning(f"⚠️ Erreur création notification: {notif_error}")


# ============================================================
# 🆕 MÉDIAS : PHOTOS, VIDÉOS, MESSAGES VOCAUX
# ============================================================
#
# Le message contient  ::media::{"k":"image","a":<id pièce jointe>,"m":mime,"s":taille,...}
# et le fichier est stocké dans la table direct_attachments.
# Limites configurables par variables d'environnement (en Mo) :
#   DM_MAX_IMAGE_MB (10), DM_MAX_VIDEO_MB (30), DM_MAX_VOICE_MB (8),
#   DM_USER_QUOTA_MB (500), DM_UPLOADS_PER_MINUTE (20)

def _env_int(name: str, default: int) -> int:
    try:
        return int(os.environ.get(name, default))
    except (TypeError, ValueError):
        return default


MB = 1024 * 1024
MEDIA_KINDS = ('image', 'video', 'voice')


def media_limits() -> Dict[str, int]:
    """Limites (en octets) par type de média."""
    return {
        'image': _env_int('DM_MAX_IMAGE_MB', 10) * MB,
        'video': _env_int('DM_MAX_VIDEO_MB', 30) * MB,
        'voice': _env_int('DM_MAX_VOICE_MB', 8) * MB,
    }


MAX_IMAGE_DIMENSION = 2560          # px : les photos plus grandes sont réduites
MAX_IMAGE_PIXELS = 60_000_000       # protection contre les « bombes de décompression »
THUMB_SIZE = 640
MAX_VOICE_MS = 10 * 60 * 1000
MAX_VIDEO_MS = 30 * 60 * 1000
MAX_CAPTION_LEN = 500


def _sniff_container(data: bytes) -> Optional[str]:
    """Identifie le conteneur d'après les premiers octets (on ne fait jamais confiance au type MIME du client)."""
    head = data[:16]
    if len(head) < 12:
        return None
    if head[4:8] == b'ftyp':
        return 'qt' if head[8:12] == b'qt  ' else 'mp4'
    if head[:4] == b'\x1a\x45\xdf\xa3':
        return 'webm'
    if head[:4] == b'OggS':
        return 'ogg'
    if head[:3] == b'ID3' or (head[0] == 0xFF and (head[1] & 0xE0) == 0xE0):
        return 'mp3'
    if head[:4] == b'RIFF' and head[8:12] == b'WAVE':
        return 'wav'
    return None


_VOICE_MIMES = {'webm': 'audio/webm', 'ogg': 'audio/ogg', 'mp4': 'audio/mp4', 'mp3': 'audio/mpeg', 'wav': 'audio/wav'}
# Les .mov (iPhone) sont servis en video/mp4 : plus compatible avec les navigateurs
_VIDEO_MIMES = {'mp4': 'video/mp4', 'qt': 'video/mp4', 'webm': 'video/webm'}


def _process_image(data: bytes) -> Optional[Dict[str, Any]]:
    """
    Valide et nettoie une image avec Pillow :
      - refuse tout ce qui n'est pas JPEG / PNG / GIF / WebP réel (SVG, HTML déguisé…)
      - supprime les métadonnées EXIF (position GPS…) en ré-encodant
      - réduit les très grandes photos, génère une miniature
    """
    try:
        from PIL import Image, ImageOps
    except Exception:
        logger.error("❌ Pillow est requis pour l'envoi de photos")
        return None
    try:
        img = Image.open(io.BytesIO(data))
        fmt = (img.format or '').upper()
        if fmt not in ('JPEG', 'PNG', 'GIF', 'WEBP'):
            return None
        width, height = img.size
        if width < 1 or height < 1 or width * height > MAX_IMAGE_PIXELS:
            return None
        animated = bool(getattr(img, 'is_animated', False))
        img.load()
    except Exception:
        return None

    mime = {'JPEG': 'image/jpeg', 'PNG': 'image/png', 'GIF': 'image/gif', 'WEBP': 'image/webp'}[fmt]
    try:
        if fmt == 'GIF' or animated:
            out_bytes, out_w, out_h = data, width, height
            first = img.copy()
        else:
            im = ImageOps.exif_transpose(img)
            if max(im.size) > MAX_IMAGE_DIMENSION:
                im.thumbnail((MAX_IMAGE_DIMENSION, MAX_IMAGE_DIMENSION), Image.LANCZOS)
            buf = io.BytesIO()
            if fmt == 'JPEG':
                if im.mode not in ('RGB', 'L'):
                    im = im.convert('RGB')
                im.save(buf, 'JPEG', quality=86, optimize=True, progressive=True)
            elif fmt == 'PNG':
                im.save(buf, 'PNG', optimize=True)
            else:
                im.save(buf, 'WEBP', quality=86, method=4)
            out_bytes, (out_w, out_h) = buf.getvalue(), im.size
            first = im

        thumb = ImageOps.exif_transpose(first) if fmt != 'GIF' else first
        if thumb.mode in ('RGBA', 'LA', 'P'):
            thumb = thumb.convert('RGBA')
            background = Image.new('RGB', thumb.size, (24, 24, 24))
            background.paste(thumb, mask=thumb.split()[-1])
            thumb = background
        else:
            thumb = thumb.convert('RGB')
        thumb.thumbnail((THUMB_SIZE, THUMB_SIZE), Image.LANCZOS)
        tbuf = io.BytesIO()
        thumb.save(tbuf, 'JPEG', quality=78, optimize=True)

        return {'data': out_bytes, 'mime': mime, 'width': out_w, 'height': out_h,
                'thumb': tbuf.getvalue(), 'thumb_mime': 'image/jpeg'}
    except Exception as e:
        logger.warning(f"⚠️ Traitement image impossible: {e}")
        return None


def _clean_filename(name: Optional[str]) -> Optional[str]:
    if not name:
        return None
    name = os.path.basename(str(name).replace('\\', '/'))
    name = re.sub(r'[\x00-\x1f\x7f<>:"|?*]', '', name).strip()
    return name[:120] or None


def _get_or_create_conversation_obj(sender_id: int, receiver_id: int) -> DirectConversation:
    """Conversation entre deux utilisateurs (créée si besoin) ; la restaure si l'expéditeur l'avait supprimée."""
    p1, p2 = (receiver_id, sender_id) if sender_id > receiver_id else (sender_id, receiver_id)
    conversation = DirectConversation.query.filter_by(participant1_id=p1, participant2_id=p2).first()
    if not conversation:
        conversation = DirectConversation(
            participant1_id=p1, participant2_id=p2,
            created_at=datetime.utcnow(), updated_at=datetime.utcnow()
        )
        db.session.add(conversation)
        db.session.flush()
    if conversation.participant1_id == sender_id and conversation.participant1_deleted:
        conversation.participant1_deleted = False
    elif conversation.participant2_id == sender_id and conversation.participant2_deleted:
        conversation.participant2_deleted = False
    return conversation


def send_media_message(
    sender_id: int,
    receiver_id: int,
    kind: str,
    data: bytes,
    filename: Optional[str] = None,
    caption: Optional[str] = None,
    duration_ms: Optional[int] = None,
    width: Optional[int] = None,
    height: Optional[int] = None,
) -> Tuple[Optional[Dict[str, Any]], Optional[str]]:
    """
    Envoie une photo, une vidéo ou un message vocal.

    Retourne (message_dict, None) ou (None, code_erreur) avec code_erreur dans :
    'invalid_kind', 'empty', 'too_large', 'unsupported', 'self', 'not_found',
    'rate_limited', 'quota', 'error'.
    """
    try:
        if kind not in MEDIA_KINDS:
            return None, 'invalid_kind'
        if sender_id == receiver_id:
            return None, 'self'
        if not data:
            return None, 'empty'
        if len(data) > media_limits()[kind]:
            return None, 'too_large'
        if not User.query.get(receiver_id):
            return None, 'not_found'

        # --- validation / nettoyage du contenu réel du fichier ---
        thumb = thumb_mime = None
        if kind == 'voice':
            width = height = None
        if kind == 'image':
            processed = _process_image(data)
            if not processed:
                return None, 'unsupported'
            data, mime = processed['data'], processed['mime']
            width, height = processed['width'], processed['height']
            thumb, thumb_mime = processed['thumb'], processed['thumb_mime']
        elif kind == 'video':
            mime = _VIDEO_MIMES.get(_sniff_container(data) or '')
            if not mime:
                return None, 'unsupported'
            # dimensions indiquées par le navigateur (sert uniquement à réserver la place dans la bulle)
            try:
                w_, h_ = int(width), int(height)
                if 1 <= w_ <= 8192 and 1 <= h_ <= 8192:
                    width, height = w_, h_
            except (TypeError, ValueError):
                pass
        else:  # voice
            mime = _VOICE_MIMES.get(_sniff_container(data) or '')
            if not mime:
                return None, 'unsupported'

        # --- anti-abus : cadence et quota de stockage ---
        per_minute = _env_int('DM_UPLOADS_PER_MINUTE', 20)
        recent = DirectAttachment.query.filter(
            DirectAttachment.uploader_id == sender_id,
            DirectAttachment.created_at > datetime.utcnow() - timedelta(minutes=1)
        ).count()
        if recent >= per_minute:
            return None, 'rate_limited'
        used = db.session.query(func.coalesce(func.sum(DirectAttachment.size_bytes), 0)).filter(
            DirectAttachment.uploader_id == sender_id
        ).scalar() or 0
        if used + len(data) > _env_int('DM_USER_QUOTA_MB', 500) * MB:
            return None, 'quota'

        # --- durée (fournie par le navigateur, simplement bornée) ---
        try:
            duration_ms = int(duration_ms) if duration_ms is not None else None
        except (TypeError, ValueError):
            duration_ms = None
        if duration_ms is not None:
            duration_ms = max(0, min(duration_ms, MAX_VOICE_MS if kind == 'voice' else MAX_VIDEO_MS))

        caption = (caption or '').strip()[:MAX_CAPTION_LEN] if kind != 'voice' else ''
        filename = _clean_filename(filename) if kind != 'voice' else None

        conversation = _get_or_create_conversation_obj(sender_id, receiver_id)
        now = datetime.utcnow()

        message = DirectMessage(
            conversation_id=conversation.id, sender_id=sender_id,
            content=MEDIA_EVENT_PREFIX + '{}', created_at=now
        )
        db.session.add(message)
        db.session.flush()

        attachment = DirectAttachment(
            message_id=message.id, conversation_id=conversation.id, uploader_id=sender_id,
            kind=kind, mime_type=mime, size_bytes=len(data), filename=filename,
            width=width, height=height, duration_ms=duration_ms,
            data=data, thumb_data=thumb, thumb_mime=thumb_mime, created_at=now
        )
        db.session.add(attachment)
        db.session.flush()

        info = {'k': kind, 'a': attachment.id, 'm': mime, 's': len(data)}
        if width and height:
            info.update({'w': width, 'h': height})
        if duration_ms is not None:
            info['d'] = duration_ms
        if caption:
            info['c'] = caption
        if filename:
            info['n'] = filename
        message.content = MEDIA_EVENT_PREFIX + json.dumps(info, ensure_ascii=False)

        conversation.last_message_preview = MEDIA_EVENT_PREFIX + json.dumps({'k': kind})
        conversation.last_message_at = now
        conversation.updated_at = now
        if conversation.participant1_id == receiver_id:
            conversation.participant1_last_read_at = None
        else:
            conversation.participant2_last_read_at = None

        db.session.commit()
        logger.info(f"📎 Média envoyé ({kind}, {len(data)} o): {sender_id} -> {receiver_id}")

        _notify_new_message(conversation, sender_id, receiver_id, message.content)
        return message.to_dict(sender_id), None

    except Exception as e:
        db.session.rollback()
        logger.error(f"❌ Erreur send_media_message: {e}")
        import traceback
        traceback.print_exc()
        return None, 'error'


def get_attachment_for_user(attachment_id: int, user_id: int) -> Optional[DirectAttachment]:
    """Métadonnées d'une pièce jointe (sans le binaire) — uniquement pour les deux participants."""
    try:
        att = DirectAttachment.query.get(attachment_id)
        if not att:
            return None
        conv = DirectConversation.query.get(att.conversation_id)
        if not conv or not conv.is_participant(user_id):
            return None
        return att
    except Exception as e:
        logger.error(f"❌ Erreur get_attachment_for_user: {e}")
        return None


def read_attachment_bytes(attachment_id: int, thumb: bool = False,
                          start: Optional[int] = None, length: Optional[int] = None) -> bytes:
    """
    Lit tout le fichier, ou seulement une plage d'octets (requêtes HTTP Range des
    lecteurs vidéo/audio) sans charger le fichier entier en mémoire.
    """
    col = DirectAttachment.thumb_data if thumb else DirectAttachment.data
    if start is None:
        value = db.session.query(col).filter(DirectAttachment.id == attachment_id).scalar()
    else:
        value = db.session.query(func.substr(col, start + 1, length)).filter(
            DirectAttachment.id == attachment_id
        ).scalar()
    return bytes(value) if value is not None else b''


# ============================================================
# IMPORTS NÉCESSAIRES POUR LES MODÈLES DE PROFIL
# ============================================================

from models import UserProfile, UserSkill, UserExperience, UserConnection
from datetime import timedelta
