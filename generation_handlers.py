"""
Handlers pour la gestion des générations par chunks (fonctionnalité "Continuer").
Gère la création, la mise à jour et la récupération des tâches de génération.
"""

import logging
from datetime import datetime
from typing import Optional, Dict, Any, Tuple
import json

from models import db, GenerationTask, ChatMessage, User
from chat_engine import ChatEngine

logger = logging.getLogger(__name__)


# ============================================================
# CRÉATION ET GESTION DES TÂCHES
# ============================================================

def create_generation_task(
    user_id: int,
    conversation_id: str,
    prompt: str,
    generation_level: str = 'fast',
    chunk_size_tokens: int = 300,
    max_tokens_total: Optional[int] = None,
    model_used: Optional[str] = None,
    temperature: float = 0.7
) -> Optional[GenerationTask]:
    """
    Crée une nouvelle tâche de génération dans la base de données.
    
    Args:
        user_id: ID de l'utilisateur
        conversation_id: ID de la conversation
        prompt: Prompt original de l'utilisateur
        generation_level: Niveau de génération ('fast', 'pro', 'advanced')
        chunk_size_tokens: Taille de chaque chunk en tokens
        max_tokens_total: Nombre total maximum de tokens à générer
        model_used: Modèle utilisé
        temperature: Température pour la génération
    
    Returns:
        L'objet GenerationTask créé ou None en cas d'erreur
    """
    try:
        task = GenerationTask(
            user_id=user_id,
            conversation_id=conversation_id,
            prompt=prompt,
            generated_text='',
            chunk_index=0,
            total_chunks=None,
            chunk_size_tokens=chunk_size_tokens,
            model_used=model_used,
            generation_level=generation_level,
            temperature=temperature,
            max_tokens_total=max_tokens_total,
            status='pending',
            created_at=datetime.utcnow(),
            updated_at=datetime.utcnow()
        )
        db.session.add(task)
        db.session.commit()
        
        logger.info(f"✅ Tâche de génération créée: {task.task_uuid} (user: {user_id})")
        return task
        
    except Exception as e:
        db.session.rollback()
        logger.error(f"❌ Erreur création tâche: {e}")
        return None


def get_generation_task(task_uuid: str, user_id: Optional[int] = None) -> Optional[GenerationTask]:
    """
    Récupère une tâche de génération par son UUID.
    Si user_id est fourni, vérifie que la tâche appartient à l'utilisateur.
    """
    try:
        query = GenerationTask.query.filter_by(task_uuid=task_uuid)
        if user_id:
            query = query.filter_by(user_id=user_id)
        return query.first()
    except Exception as e:
        logger.error(f"❌ Erreur récupération tâche: {e}")
        return None


def get_generation_task_by_id(task_id: int, user_id: Optional[int] = None) -> Optional[GenerationTask]:
    """Récupère une tâche par son ID."""
    try:
        query = GenerationTask.query.filter_by(id=task_id)
        if user_id:
            query = query.filter_by(user_id=user_id)
        return query.first()
    except Exception as e:
        logger.error(f"❌ Erreur récupération tâche: {e}")
        return None


# ============================================================
# GÉNÉRATION DE CHUNKS
# ============================================================

def generate_next_chunk(task: GenerationTask, chat_engine: ChatEngine) -> Tuple[bool, Optional[str]]:
    """
    Génère le prochain chunk de texte pour une tâche donnée.
    
    Args:
        task: La tâche de génération
        chat_engine: Instance du moteur de chat
    
    Returns:
        Tuple (success, new_chunk_text)
        - success: True si le chunk a été généré, False en cas d'erreur
        - new_chunk_text: Le texte du nouveau chunk ou None
    """
    try:
        if task.status in ['completed', 'failed', 'cancelled']:
            logger.warning(f"⚠️ Tâche {task.task_uuid} déjà terminée (status: {task.status})")
            return False, None
        
        # Mettre à jour le statut
        task.status = 'processing'
        task.started_at = datetime.utcnow()
        db.session.commit()
        
        # Récupérer l'historique de la conversation
        from handlers import get_conversation_messages_for_ai
        conversation_history = get_conversation_messages_for_ai(None, task.user_id, task.conversation_id, limit=50)
        
        # Construction du prompt pour la continuation
        if task.generated_text:
            # Reprendre là où on s'était arrêté
            continuation_prompt = f"Continue exactement là où tu t'es arrêté. Voici le texte déjà généré :\n\n{task.generated_text}\n\nContinue en partant de la fin de ce texte."
        else:
            # Premier chunk
            continuation_prompt = task.prompt
        
        # Appeler le moteur de chat pour générer le chunk
        # Note: Il faudra adapter chat_engine pour supporter la génération par chunks
        result = chat_engine.generate_chunk(
            prompt=continuation_prompt,
            conversation_history=conversation_history,
            chunk_size=task.chunk_size_tokens,
            generation_level=task.generation_level,
            temperature=task.temperature,
            model=task.model_used
        )
        
        if result.get('success'):
            new_chunk = result.get('chunk', '')
            is_finished = result.get('is_finished', False)
            
            # Mettre à jour la tâche
            task.generated_text += new_chunk
            task.chunk_index += 1
            
            if is_finished:
                task.status = 'completed'
                task.completed_at = datetime.utcnow()
            else:
                task.status = 'paused'
                task.paused_at = datetime.utcnow()
            
            task.updated_at = datetime.utcnow()
            db.session.commit()
            
            logger.info(f"✅ Chunk {task.chunk_index} généré pour tâche {task.task_uuid} (status: {task.status})")
            return True, new_chunk
        else:
            error = result.get('error', 'Unknown error')
            task.status = 'failed'
            task.error_message = error
            db.session.commit()
            logger.error(f"❌ Échec génération chunk: {error}")
            return False, None
            
    except Exception as e:
        db.session.rollback()
        logger.error(f"❌ Erreur generate_next_chunk: {e}")
        task.status = 'failed'
        task.error_message = str(e)
        db.session.commit()
        return False, None


# ============================================================
# RÉCUPÉRATION DE L'ÉTAT D'UNE TÂCHE
# ============================================================

def get_task_status(task_uuid: str, user_id: int) -> Dict[str, Any]:
    """
    Récupère l'état complet d'une tâche pour le frontend.
    
    Returns:
        Dictionnaire avec:
        - task_id: ID de la tâche
        - status: Statut actuel
        - generated_text: Texte déjà généré
        - chunk_index: Index du dernier chunk généré
        - total_chunks: Nombre total de chunks estimé
        - is_finished: True si la tâche est terminée
        - error: Message d'erreur si présent
    """
    try:
        task = get_generation_task(task_uuid, user_id)
        if not task:
            return {'error': 'Task not found', 'status': 'not_found'}
        
        return {
            'task_id': task.id,
            'task_uuid': task.task_uuid,
            'status': task.status,
            'generated_text': task.generated_text,
            'chunk_index': task.chunk_index,
            'total_chunks': task.total_chunks,
            'is_finished': task.status in ['completed', 'failed', 'cancelled'],
            'error': task.error_message,
            'created_at': task.created_at.isoformat(),
            'updated_at': task.updated_at.isoformat()
        }
        
    except Exception as e:
        logger.error(f"❌ Erreur get_task_status: {e}")
        return {'error': str(e), 'status': 'error'}


# ============================================================
# ANNULATION ET NETTOYAGE
# ============================================================

def cancel_generation_task(task_uuid: str, user_id: int) -> bool:
    """Annule une tâche de génération en cours."""
    try:
        task = get_generation_task(task_uuid, user_id)
        if not task:
            return False
        
        if task.status in ['completed', 'failed', 'cancelled']:
            return True
        
        task.status = 'cancelled'
        task.updated_at = datetime.utcnow()
        db.session.commit()
        
        logger.info(f"🛑 Tâche {task_uuid} annulée")
        return True
        
    except Exception as e:
        db.session.rollback()
        logger.error(f"❌ Erreur cancel_generation_task: {e}")
        return False


def delete_generation_task(task_uuid: str, user_id: int) -> bool:
    """Supprime une tâche de génération."""
    try:
        task = get_generation_task(task_uuid, user_id)
        if not task:
            return False
        
        db.session.delete(task)
        db.session.commit()
        
        logger.info(f"🗑️ Tâche {task_uuid} supprimée")
        return True
        
    except Exception as e:
        db.session.rollback()
        logger.error(f"❌ Erreur delete_generation_task: {e}")
        return False


# ============================================================
# NETTOYAGE DES TÂCHES ANCIENNES
# ============================================================

def cleanup_old_tasks(days: int = 7):
    """Supprime les tâches de génération terminées depuis plus de X jours."""
    try:
        cutoff = datetime.utcnow() - timedelta(days=days)
        tasks = GenerationTask.query.filter(
            GenerationTask.status.in_(['completed', 'failed', 'cancelled']),
            GenerationTask.updated_at < cutoff
        ).all()
        
        for task in tasks:
            db.session.delete(task)
        
        db.session.commit()
        logger.info(f"🧹 {len(tasks)} tâches anciennes supprimées")
        
    except Exception as e:
        db.session.rollback()
        logger.error(f"❌ Erreur cleanup_old_tasks: {e}")
