# routes_translation.py
"""
Routes API pour la gestion de la traduction.
Blueprint Flask pour le changement de langue et la gestion du cache.
"""

from flask import Blueprint, request, jsonify, session
from datetime import datetime
import logging

from models_core import db, User
from models_translation import TranslationCache
from handlers import login_required, is_authorized_admin

logger = logging.getLogger(__name__)

# Création du Blueprint
translation_bp = Blueprint('translation', __name__, url_prefix='/api/translate')


@translation_bp.route('/set-language', methods=['POST'])
def set_language():
    """
    Change la langue de l'utilisateur.
    Sauvegarde en session Flask (et en DB si connecté).
    C'est la route appelée par le sélecteur de langue dans index.html.
    """
    try:
        data = request.get_json()
        
        if not data or 'language' not in data:
            return jsonify({'success': False, 'error': 'Language is required'}), 400
            
        lang = data.get('language', '').strip().lower()
        
        # Validation basique (2 à 5 caractères)
        if not lang or len(lang) > 5:
            return jsonify({'success': False, 'error': 'Invalid language code'}), 400

        # 1. Sauvegarder en session Flask
        session['language'] = lang
        session.modified = True
        
        logger.info(f"🌐 [SET_LANGUAGE] Langue changée en '{lang}' (Session)")

        # 2. Sauvegarder en base de données si l'utilisateur est connecté
        user_id = session.get('user_id')
        if user_id:
            try:
                user = User.query.get(user_id)
                if user:
                    user.language = lang
                    db.session.commit()
                    logger.info(f"🌐 [SET_LANGUAGE] Langue sauvegardée en DB pour user {user_id}")
            except Exception as db_error:
                db.session.rollback()
                logger.warning(f"⚠️ Impossible de sauvegarder la langue en DB: {db_error}")

        return jsonify({
            'success': True, 
            'language': lang,
            'message': f'Language changed to {lang}'
        }), 200

    except Exception as e:
        logger.error(f"❌ [SET_LANGUAGE] Exception: {str(e)}")
        return jsonify({'success': False, 'error': str(e)}), 500


@translation_bp.route('/stats', methods=['GET'])
@login_required
@is_authorized_admin
def get_cache_stats():
    """
    Route admin pour voir les statistiques du cache de traduction.
    Utile pour savoir combien d'argent tu as économisé sur DeepL.
    """
    try:
        total_translations = TranslationCache.query.count()
        
        # Compter par langue
        from sqlalchemy import func
        lang_counts = db.session.query(
            TranslationCache.target_lang, 
            func.count(TranslationCache.id)
        ).group_by(TranslationCache.target_lang).all()
        
        stats_by_lang = {lang: count for lang, count in lang_counts}
        
        # Dernière traduction
        latest = TranslationCache.query.order_by(TranslationCache.created_at.desc()).first()
        
        return jsonify({
            'success': True,
            'total_translations': total_translations,
            'by_language': stats_by_lang,
            'latest_translation': latest.to_dict() if latest else None
        }), 200
        
    except Exception as e:
        logger.error(f"❌ [CACHE_STATS] Exception: {str(e)}")
        return jsonify({'success': False, 'error': str(e)}), 500


@translation_bp.route('/clear-cache', methods=['POST'])
@login_required
@is_authorized_admin
def clear_cache():
    """
    Route admin pour vider le cache de traduction.
    Utile si tu as changé un texte en anglais et que tu veux forcer la re-traduction.
    """
    try:
        data = request.get_json() or {}
        target_lang = data.get('language') # Optionnel : vider seulement une langue
        
        query = TranslationCache.query
        
        if target_lang:
            query = query.filter_by(target_lang=target_lang)
            
        deleted_count = query.delete()
        db.session.commit()
        
        logger.info(f"🧹 [CLEAR_CACHE] {deleted_count} traductions supprimées (langue: {target_lang or 'toutes'})")
        
        return jsonify({
            'success': True,
            'deleted_count': deleted_count,
            'message': f'{deleted_count} translations cleared'
        }), 200
        
    except Exception as e:
        db.session.rollback()
        logger.error(f"❌ [CLEAR_CACHE] Exception: {str(e)}")
        return jsonify({'success': False, 'error': str(e)}), 500
