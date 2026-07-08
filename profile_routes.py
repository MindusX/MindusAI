"""
Profile Routes - API de gestion des profils publics pour Mindus Forge
Endpoints pour la gestion des profils, compétences, expériences, éducation,
recommandations, connexions et recherche avancée.
🆕 AJOUT: Routes d'upload d'avatar et de photo de couverture
🆕🆕 STOCKAGE DES IMAGES EN BASE DE DONNÉES (BYTEA)
🆕🆕 ROUTES POUR SERVIR LES IMAGES DEPUIS LA BASE
✅ CORRECTION: Gestion des relations profile (uselist=False)
✅ CORRECTION: URLs des images dans api_get_public_profile (BYTEA)
"""

from flask import Blueprint, request, jsonify, session, send_file, Response
import logging
import os
from datetime import datetime
import uuid
from io import BytesIO

from handlers import login_required
from profile_handlers import (
    get_public_profile,
    update_profile,
    add_skill,
    remove_skill,
    endorse_skill,
    add_experience,
    update_experience,
    delete_experience,
    add_education,
    update_education,
    delete_education,
    add_recommendation,
    delete_recommendation,
    send_connection_request,
    accept_connection_request,
    reject_connection_request,
    remove_connection,
    get_connections,
    search_profiles,
    get_profile_stats,
    get_suggested_profiles
)
from models import db, User, UserProfile, UserSkill, UserExperience, UserEducation, UserRecommendation, UserConnection

logger = logging.getLogger(__name__)

# Création du Blueprint
profile_bp = Blueprint('profile', __name__, url_prefix='/api/profile')


# ============================================================
# FONCTION UTILITAIRE POUR RÉCUPÉRER LE PROFIL
# ============================================================

def get_user_profile_safe(user):
    """
    Récupère le profil d'un utilisateur de manière sécurisée.
    Gère le cas où user.profile est une liste ou None.
    """
    if not user:
        return None
    
    if hasattr(user, 'profile'):
        profile = user.profile
        # Si c'est une liste (cas de relation one-to-many), prendre le premier élément
        if isinstance(profile, list):
            return profile[0] if profile else None
        return profile
    
    # Fallback: requête directe
    return UserProfile.query.filter_by(user_id=user.id).first()


# ============================================================
# ROUTES DE GESTION DU PROFIL
# ============================================================

@profile_bp.route('/<int:user_id>', methods=['GET'])
@login_required
def api_get_public_profile(user_id):
    """
    Récupère le profil public d'un utilisateur.
    
    Args:
        user_id: ID de l'utilisateur dont on veut le profil
    
    Returns:
        Profil complet avec toutes les sections
    """
    try:
        current_user_id = session.get('user_id')
        
        # Vérifier que l'utilisateur existe
        user = User.query.get(user_id)
        if not user:
            return jsonify({'success': False, 'error': 'User not found'}), 404
        
        profile = get_public_profile(user_id, current_user_id)
        
        if not profile:
            return jsonify({'success': False, 'error': 'Profile not found or private'}), 404
        
        # Ajouter les suggestions de profils
        suggestions = get_suggested_profiles(current_user_id, limit=5)
        profile['people_also_viewed'] = suggestions
        
        # ✅ CORRECTION: Utiliser la fonction sécurisée pour récupérer le profil
        user_profile = get_user_profile_safe(user)
        
        # ============================================================
        # ✅ CORRECTION MAJEURE: AJOUT DES URLs DES IMAGES BYTEA
        # Ces URLs permettent à profile_view.html d'afficher les images
        # stockées en base de données (BYTEA)
        # ============================================================
        
        # 🆕 Ajouter l'URL de l'avatar depuis la base (BYTEA)
        # La route /api/profile/avatar/{user_id} sert l'image depuis user.avatar_data
        if user.avatar_data:
            profile['avatar_url'] = f"/api/profile/avatar/{user_id}"
        else:
            profile['avatar_url'] = None
        
        # 🆕 Ajouter l'URL de la couverture depuis la base (BYTEA)
        # La route /api/profile/cover/{user_id} sert l'image depuis user_profile.cover_data
        if user_profile and user_profile.cover_data:
            profile['cover_image_url'] = f"/api/profile/cover/{user_id}"
        else:
            profile['cover_image_url'] = None
        
        # ============================================================
        # FIN DE LA CORRECTION
        # ============================================================
        
        return jsonify({
            'success': True,
            'profile': profile,
            'is_own_profile': current_user_id == user_id
        })
        
    except Exception as e:
        logger.error(f"❌ Erreur api_get_public_profile: {e}")
        import traceback
        traceback.print_exc()
        return jsonify({'success': False, 'error': str(e)}), 500


@profile_bp.route('/me', methods=['GET'])
@login_required
def api_get_own_profile():
    """
    Récupère son propre profil complet (y compris les champs privés).
    """
    try:
        user_id = session.get('user_id')
        
        if not user_id:
            return jsonify({'success': False, 'error': 'User not authenticated'}), 401
        
        profile = get_public_profile(user_id, user_id)
        
        if not profile:
            return jsonify({'success': False, 'error': 'Profile not found'}), 404
        
        # Ajouter les suggestions de profils
        suggestions = get_suggested_profiles(user_id, limit=5)
        profile['people_also_viewed'] = suggestions
        
        # ✅ CORRECTION: Utiliser la fonction sécurisée pour récupérer le profil
        user = User.query.get(user_id)
        user_profile = get_user_profile_safe(user) if user else None
        
        if user:
            # 🆕 Ajouter l'URL de l'avatar depuis la base
            profile['avatar_url'] = f"/api/profile/avatar/{user_id}" if user.avatar_data else None
            
            # 🆕 Ajouter l'URL de la couverture depuis la base
            if user_profile and user_profile.cover_data:
                profile['cover_image_url'] = f"/api/profile/cover/{user_id}"
            else:
                profile['cover_image_url'] = None
        
        return jsonify({
            'success': True,
            'profile': profile
        })
        
    except Exception as e:
        logger.error(f"❌ Erreur api_get_own_profile: {e}")
        import traceback
        traceback.print_exc()
        return jsonify({'success': False, 'error': str(e)}), 500


@profile_bp.route('/me', methods=['PUT'])
@login_required
def api_update_own_profile():
    """
    Met à jour son propre profil.
    
    Body:
        name: str (optionnel)
        bio: str (optionnel)
        location: str (optionnel)
        company: str (optionnel)
        website: str (optionnel)
        phone: str (optionnel)
        cover_image_url: str (optionnel)
        headline: str (optionnel)
        is_public: bool (optionnel)
        show_email: bool (optionnel)
        show_phone: bool (optionnel)
        show_status: bool (optionnel)
        notify_profile_views: bool (optionnel)
        notify_connections: bool (optionnel)
        notify_messages: bool (optionnel)
        notify_recommendations: bool (optionnel)
        connection_privacy: str (optionnel)
        allow_suggestions: bool (optionnel)
    """
    try:
        user_id = session.get('user_id')
        
        if not user_id:
            return jsonify({'success': False, 'error': 'User not authenticated'}), 401
        
        data = request.get_json()
        
        if not data:
            return jsonify({'success': False, 'error': 'No data provided'}), 400
        
        result = update_profile(user_id, data)
        
        if result.get('success'):
            return jsonify(result), 200
        else:
            return jsonify(result), 400
        
    except Exception as e:
        logger.error(f"❌ Erreur api_update_own_profile: {e}")
        return jsonify({'success': False, 'error': str(e)}), 500


# ============================================================
# 🆕 ROUTES POUR SERVIR LES IMAGES DEPUIS LA BASE DE DONNÉES
# ============================================================

@profile_bp.route('/avatar/<int:user_id>')
def get_avatar(user_id):
    """
    Sert l'avatar d'un utilisateur depuis la base de données.
    Si l'avatar n'existe pas, retourne une image par défaut.
    """
    try:
        user = User.query.get(user_id)
        if not user or not user.avatar_data:
            # Retourner une image par défaut si aucun avatar n'est stocké
            return send_file('static/default-avatar.png', mimetype='image/png')
        
        return Response(
            user.avatar_data,
            mimetype=user.avatar_mime_type or 'image/png'
        )
        
    except Exception as e:
        logger.error(f"❌ Erreur get_avatar: {e}")
        return send_file('static/default-avatar.png', mimetype='image/png')


@profile_bp.route('/cover/<int:user_id>')
def get_cover(user_id):
    """
    Sert la couverture d'un utilisateur depuis la base de données.
    Si la couverture n'existe pas, retourne une image par défaut.
    """
    try:
        user = User.query.get(user_id)
        if not user:
            return send_file('static/default-cover.jpg', mimetype='image/jpeg')
        
        # ✅ CORRECTION: Utiliser la fonction sécurisée pour récupérer le profil
        user_profile = get_user_profile_safe(user)
        
        if user_profile and user_profile.cover_data:
            return Response(
                user_profile.cover_data,
                mimetype=user_profile.cover_mime_type or 'image/jpeg'
            )
        
        return send_file('static/default-cover.jpg', mimetype='image/jpeg')
        
    except Exception as e:
        logger.error(f"❌ Erreur get_cover: {e}")
        import traceback
        traceback.print_exc()
        return send_file('static/default-cover.jpg', mimetype='image/jpeg')


# ============================================================
# 🆕 ROUTES D'UPLOAD D'IMAGES (STOCKAGE EN BASE DE DONNÉES)
# ============================================================

@profile_bp.route('/upload-avatar', methods=['POST'])
@login_required
def upload_avatar():
    """
    Upload une photo de profil directement en base de données.
    Accepte les formats: JPEG, PNG, GIF, WEBP
    Taille max: 5MB
    """
    try:
        user_id = session.get('user_id')
        
        if not user_id:
            return jsonify({'success': False, 'error': 'User not authenticated'}), 401
        
        if 'file' not in request.files:
            return jsonify({'success': False, 'error': 'No file provided'}), 400
        
        file = request.files['file']
        
        if file.filename == '':
            return jsonify({'success': False, 'error': 'No file selected'}), 400
        
        # Vérifier le type de fichier
        allowed_types = ['image/jpeg', 'image/png', 'image/gif', 'image/webp']
        if file.content_type not in allowed_types:
            return jsonify({
                'success': False, 
                'error': 'Invalid file type. Use JPG, PNG, GIF, or WEBP'
            }), 400
        
        # Limiter la taille (5MB)
        file.seek(0, 2)
        file_size = file.tell()
        file.seek(0)
        if file_size > 5 * 1024 * 1024:
            return jsonify({'success': False, 'error': 'File too large. Max 5MB'}), 400
        
        # Lire les données binaires
        file_data = file.read()
        
        # Mettre à jour l'utilisateur
        user = User.query.get(user_id)
        if not user:
            return jsonify({'success': False, 'error': 'User not found'}), 404
        
        # 🆕 Stocker en base de données (BYTEA)
        user.avatar_data = file_data
        user.avatar_mime_type = file.content_type
        
        # Mettre à jour la session
        session['user_avatar'] = f"/api/profile/avatar/{user_id}"
        
        db.session.commit()
        
        logger.info(f"✅ Avatar stocké en base pour user {user_id} ({len(file_data)} bytes)")
        
        return jsonify({
            'success': True,
            'avatar_url': f"/api/profile/avatar/{user_id}",
            'message': 'Avatar updated successfully'
        })
        
    except Exception as e:
        db.session.rollback()
        logger.error(f"❌ Erreur upload_avatar: {e}")
        import traceback
        traceback.print_exc()
        return jsonify({'success': False, 'error': str(e)}), 500


@profile_bp.route('/upload-cover', methods=['POST'])
@login_required
def upload_cover():
    """
    Upload une photo de couverture directement en base de données.
    Accepte les formats: JPEG, PNG, GIF, WEBP
    Taille max: 10MB
    """
    try:
        user_id = session.get('user_id')
        
        if not user_id:
            return jsonify({'success': False, 'error': 'User not authenticated'}), 401
        
        if 'file' not in request.files:
            return jsonify({'success': False, 'error': 'No file provided'}), 400
        
        file = request.files['file']
        
        if file.filename == '':
            return jsonify({'success': False, 'error': 'No file selected'}), 400
        
        # Vérifier le type de fichier
        allowed_types = ['image/jpeg', 'image/png', 'image/gif', 'image/webp']
        if file.content_type not in allowed_types:
            return jsonify({
                'success': False, 
                'error': 'Invalid file type. Use JPG, PNG, GIF, or WEBP'
            }), 400
        
        # Limiter la taille (10MB)
        file.seek(0, 2)
        file_size = file.tell()
        file.seek(0)
        if file_size > 10 * 1024 * 1024:
            return jsonify({'success': False, 'error': 'File too large. Max 10MB'}), 400
        
        # Lire les données binaires
        file_data = file.read()
        
        # Mettre à jour le profil
        user = User.query.get(user_id)
        if not user:
            return jsonify({'success': False, 'error': 'User not found'}), 404
        
        profile = UserProfile.query.filter_by(user_id=user_id).first()
        if not profile:
            profile = UserProfile(user_id=user_id)
            db.session.add(profile)
        
        # 🆕 Stocker en base de données (BYTEA)
        profile.cover_data = file_data
        profile.cover_mime_type = file.content_type
        
        db.session.commit()
        
        logger.info(f"✅ Cover stockée en base pour user {user_id} ({len(file_data)} bytes)")
        
        return jsonify({
            'success': True,
            'cover_url': f"/api/profile/cover/{user_id}",
            'message': 'Cover image updated successfully'
        })
        
    except Exception as e:
        db.session.rollback()
        logger.error(f"❌ Erreur upload_cover: {e}")
        import traceback
        traceback.print_exc()
        return jsonify({'success': False, 'error': str(e)}), 500


# ============================================================
# ROUTES DE GESTION DES COMPÉTENCES
# ============================================================

@profile_bp.route('/skills', methods=['POST'])
@login_required
def api_add_skill():
    """
    Ajoute une compétence à son profil.
    
    Body:
        skill_name: str (nom de la compétence)
    """
    try:
        user_id = session.get('user_id')
        
        if not user_id:
            return jsonify({'success': False, 'error': 'User not authenticated'}), 401
        
        data = request.get_json()
        
        if not data or 'skill_name' not in data:
            return jsonify({'success': False, 'error': 'skill_name is required'}), 400
        
        result = add_skill(user_id, data['skill_name'])
        
        if result.get('success'):
            return jsonify(result), 201
        else:
            return jsonify(result), 400
        
    except Exception as e:
        logger.error(f"❌ Erreur api_add_skill: {e}")
        return jsonify({'success': False, 'error': str(e)}), 500


@profile_bp.route('/skills/<int:skill_id>', methods=['DELETE'])
@login_required
def api_remove_skill(skill_id):
    """
    Supprime une compétence de son profil.
    """
    try:
        user_id = session.get('user_id')
        
        if not user_id:
            return jsonify({'success': False, 'error': 'User not authenticated'}), 401
        
        result = remove_skill(user_id, skill_id)
        
        if result.get('success'):
            return jsonify(result), 200
        else:
            return jsonify(result), 404
        
    except Exception as e:
        logger.error(f"❌ Erreur api_remove_skill: {e}")
        return jsonify({'success': False, 'error': str(e)}), 500


@profile_bp.route('/skills/<int:skill_id>/endorse', methods=['POST'])
@login_required
def api_endorse_skill(skill_id):
    """
    Endosse une compétence d'un autre utilisateur.
    """
    try:
        user_id = session.get('user_id')
        
        if not user_id:
            return jsonify({'success': False, 'error': 'User not authenticated'}), 401
        
        result = endorse_skill(user_id, skill_id)
        
        if result.get('success'):
            return jsonify(result), 200
        else:
            return jsonify(result), 400
        
    except Exception as e:
        logger.error(f"❌ Erreur api_endorse_skill: {e}")
        return jsonify({'success': False, 'error': str(e)}), 500


# ============================================================
# ROUTES DE GESTION DES EXPÉRIENCES
# ============================================================

@profile_bp.route('/experiences', methods=['POST'])
@login_required
def api_add_experience():
    """
    Ajoute une expérience professionnelle.
    
    Body:
        company: str (obligatoire)
        title: str (obligatoire)
        start_date: date (obligatoire, format ISO)
        end_date: date (optionnel)
        description: text (optionnel)
        company_logo_url: str (optionnel)
        is_current: bool (optionnel, par défaut False)
    """
    try:
        user_id = session.get('user_id')
        
        if not user_id:
            return jsonify({'success': False, 'error': 'User not authenticated'}), 401
        
        data = request.get_json()
        result = add_experience(user_id, data)
        
        if result.get('success'):
            return jsonify(result), 201
        else:
            return jsonify(result), 400
        
    except Exception as e:
        logger.error(f"❌ Erreur api_add_experience: {e}")
        return jsonify({'success': False, 'error': str(e)}), 500


@profile_bp.route('/experiences/<int:exp_id>', methods=['PUT'])
@login_required
def api_update_experience(exp_id):
    """
    Met à jour une expérience professionnelle.
    """
    try:
        user_id = session.get('user_id')
        
        if not user_id:
            return jsonify({'success': False, 'error': 'User not authenticated'}), 401
        
        data = request.get_json()
        result = update_experience(user_id, exp_id, data)
        
        if result.get('success'):
            return jsonify(result), 200
        else:
            return jsonify(result), 404
        
    except Exception as e:
        logger.error(f"❌ Erreur api_update_experience: {e}")
        return jsonify({'success': False, 'error': str(e)}), 500


@profile_bp.route('/experiences/<int:exp_id>', methods=['DELETE'])
@login_required
def api_delete_experience(exp_id):
    """
    Supprime une expérience professionnelle.
    """
    try:
        user_id = session.get('user_id')
        
        if not user_id:
            return jsonify({'success': False, 'error': 'User not authenticated'}), 401
        
        result = delete_experience(user_id, exp_id)
        
        if result.get('success'):
            return jsonify(result), 200
        else:
            return jsonify(result), 404
        
    except Exception as e:
        logger.error(f"❌ Erreur api_delete_experience: {e}")
        return jsonify({'success': False, 'error': str(e)}), 500


# ============================================================
# ROUTES DE GESTION DES FORMATIONS
# ============================================================

@profile_bp.route('/educations', methods=['POST'])
@login_required
def api_add_education():
    """
    Ajoute une formation.
    
    Body:
        school: str (obligatoire)
        start_date: date (obligatoire, format ISO)
        degree: str (optionnel)
        field_of_study: str (optionnel)
        end_date: date (optionnel)
        description: text (optionnel)
        is_current: bool (optionnel, par défaut False)
    """
    try:
        user_id = session.get('user_id')
        
        if not user_id:
            return jsonify({'success': False, 'error': 'User not authenticated'}), 401
        
        data = request.get_json()
        result = add_education(user_id, data)
        
        if result.get('success'):
            return jsonify(result), 201
        else:
            return jsonify(result), 400
        
    except Exception as e:
        logger.error(f"❌ Erreur api_add_education: {e}")
        return jsonify({'success': False, 'error': str(e)}), 500


@profile_bp.route('/educations/<int:edu_id>', methods=['PUT'])
@login_required
def api_update_education(edu_id):
    """
    Met à jour une formation.
    """
    try:
        user_id = session.get('user_id')
        
        if not user_id:
            return jsonify({'success': False, 'error': 'User not authenticated'}), 401
        
        data = request.get_json()
        result = update_education(user_id, edu_id, data)
        
        if result.get('success'):
            return jsonify(result), 200
        else:
            return jsonify(result), 404
        
    except Exception as e:
        logger.error(f"❌ Erreur api_update_education: {e}")
        return jsonify({'success': False, 'error': str(e)}), 500


@profile_bp.route('/educations/<int:edu_id>', methods=['DELETE'])
@login_required
def api_delete_education(edu_id):
    """
    Supprime une formation.
    """
    try:
        user_id = session.get('user_id')
        
        if not user_id:
            return jsonify({'success': False, 'error': 'User not authenticated'}), 401
        
        result = delete_education(user_id, edu_id)
        
        if result.get('success'):
            return jsonify(result), 200
        else:
            return jsonify(result), 404
        
    except Exception as e:
        logger.error(f"❌ Erreur api_delete_education: {e}")
        return jsonify({'success': False, 'error': str(e)}), 500


# ============================================================
# ROUTES DE GESTION DES RECOMMANDATIONS
# ============================================================

@profile_bp.route('/recommendations', methods=['POST'])
@login_required
def api_add_recommendation():
    """
    Ajoute une recommandation pour un autre utilisateur.
    
    Body:
        to_user_id: int (ID du bénéficiaire)
        content: str (texte de la recommandation)
    """
    try:
        user_id = session.get('user_id')
        
        if not user_id:
            return jsonify({'success': False, 'error': 'User not authenticated'}), 401
        
        data = request.get_json()
        
        if not data or 'to_user_id' not in data or 'content' not in data:
            return jsonify({'success': False, 'error': 'to_user_id and content are required'}), 400
        
        result = add_recommendation(user_id, data['to_user_id'], data['content'])
        
        if result.get('success'):
            return jsonify(result), 201
        else:
            return jsonify(result), 400
        
    except Exception as e:
        logger.error(f"❌ Erreur api_add_recommendation: {e}")
        return jsonify({'success': False, 'error': str(e)}), 500


@profile_bp.route('/recommendations/<int:rec_id>', methods=['DELETE'])
@login_required
def api_delete_recommendation(rec_id):
    """
    Supprime une recommandation (seul l'auteur peut supprimer).
    """
    try:
        user_id = session.get('user_id')
        
        if not user_id:
            return jsonify({'success': False, 'error': 'User not authenticated'}), 401
        
        result = delete_recommendation(user_id, rec_id)
        
        if result.get('success'):
            return jsonify(result), 200
        else:
            return jsonify(result), 404
        
    except Exception as e:
        logger.error(f"❌ Erreur api_delete_recommendation: {e}")
        return jsonify({'success': False, 'error': str(e)}), 500


# ============================================================
# ROUTES DE GESTION DES CONNEXIONS
# ============================================================

@profile_bp.route('/connections/request', methods=['POST'])
@login_required
def api_send_connection_request():
    """
    Envoie une demande de connexion à un autre utilisateur.
    
    Body:
        to_user_id: int (ID du destinataire)
    """
    try:
        user_id = session.get('user_id')
        
        if not user_id:
            return jsonify({'success': False, 'error': 'User not authenticated'}), 401
        
        data = request.get_json()
        
        if not data or 'to_user_id' not in data:
            return jsonify({'success': False, 'error': 'to_user_id is required'}), 400
        
        result = send_connection_request(user_id, data['to_user_id'])
        
        if result.get('success'):
            return jsonify(result), 201
        else:
            return jsonify(result), 400
        
    except Exception as e:
        logger.error(f"❌ Erreur api_send_connection_request: {e}")
        return jsonify({'success': False, 'error': str(e)}), 500


@profile_bp.route('/connections/accept/<int:connection_id>', methods=['PUT'])
@login_required
def api_accept_connection_request(connection_id):
    """
    Accepte une demande de connexion.
    """
    try:
        user_id = session.get('user_id')
        
        if not user_id:
            return jsonify({'success': False, 'error': 'User not authenticated'}), 401
        
        result = accept_connection_request(user_id, connection_id)
        
        if result.get('success'):
            return jsonify(result), 200
        else:
            return jsonify(result), 400
        
    except Exception as e:
        logger.error(f"❌ Erreur api_accept_connection_request: {e}")
        return jsonify({'success': False, 'error': str(e)}), 500


@profile_bp.route('/connections/reject/<int:connection_id>', methods=['PUT'])
@login_required
def api_reject_connection_request(connection_id):
    """
    Rejette une demande de connexion.
    """
    try:
        user_id = session.get('user_id')
        
        if not user_id:
            return jsonify({'success': False, 'error': 'User not authenticated'}), 401
        
        result = reject_connection_request(user_id, connection_id)
        
        if result.get('success'):
            return jsonify(result), 200
        else:
            return jsonify(result), 400
        
    except Exception as e:
        logger.error(f"❌ Erreur api_reject_connection_request: {e}")
        return jsonify({'success': False, 'error': str(e)}), 500


@profile_bp.route('/connections/remove/<int:user_id>', methods=['DELETE'])
@login_required
def api_remove_connection(user_id):
    """
    Supprime une connexion existante.
    """
    try:
        current_user_id = session.get('user_id')
        
        if not current_user_id:
            return jsonify({'success': False, 'error': 'User not authenticated'}), 401
        
        result = remove_connection(current_user_id, user_id)
        
        if result.get('success'):
            return jsonify(result), 200
        else:
            return jsonify(result), 404
        
    except Exception as e:
        logger.error(f"❌ Erreur api_remove_connection: {e}")
        return jsonify({'success': False, 'error': str(e)}), 500


@profile_bp.route('/connections', methods=['GET'])
@login_required
def api_get_connections():
    """
    Récupère la liste des connexions de l'utilisateur.
    
    Query params:
        limit: int (défaut: 50)
        page: int (défaut: 1)
    """
    try:
        user_id = session.get('user_id')
        
        if not user_id:
            return jsonify({'success': False, 'error': 'User not authenticated'}), 401
        
        limit = request.args.get('limit', 50, type=int)
        page = request.args.get('page', 1, type=int)
        
        result = get_connections(user_id, limit, page)
        
        if result.get('success'):
            return jsonify(result), 200
        else:
            return jsonify(result), 500
        
    except Exception as e:
        logger.error(f"❌ Erreur api_get_connections: {e}")
        return jsonify({'success': False, 'error': str(e)}), 500


# ============================================================
# ROUTES DE RECHERCHE AVANCÉE
# ============================================================

@profile_bp.route('/search', methods=['GET'])
@login_required
def api_search_profiles():
    """
    Recherche avancée de profils avec multiples filtres.
    
    Query params:
        q: str (recherche textuelle)
        location: str (filtre par localisation)
        company: str (filtre par entreprise)
        skills: str (compétences séparées par des virgules)
        min_connections: int (nombre minimum de connexions)
        max_connections: int (nombre maximum de connexions)
        plan_type: str (free_tier, vip_solo, vip_pro, vip_enterprise)
        online_only: bool (true/false)
        page: int (défaut: 1)
        per_page: int (défaut: 20)
    """
    try:
        user_id = session.get('user_id')
        
        if not user_id:
            return jsonify({'success': False, 'error': 'User not authenticated'}), 401
        
        # Récupérer les paramètres de la requête
        query = request.args.get('q', '').strip()
        location = request.args.get('location', '').strip()
        company = request.args.get('company', '').strip()
        skills_param = request.args.get('skills', '').strip()
        min_connections = request.args.get('min_connections', type=int)
        max_connections = request.args.get('max_connections', type=int)
        plan_type = request.args.get('plan_type', '').strip()
        online_only = request.args.get('online_only', 'false').lower() == 'true'
        page = request.args.get('page', 1, type=int)
        per_page = request.args.get('per_page', 20, type=int)
        
        # Parser les compétences
        skills = [s.strip().title() for s in skills_param.split(',') if s.strip()] if skills_param else None
        
        # Effectuer la recherche
        result = search_profiles(
            query=query if query else None,
            location=location if location else None,
            company=company if company else None,
            skills=skills,
            min_connections=min_connections,
            max_connections=max_connections,
            plan_type=plan_type if plan_type else None,
            online_only=online_only,
            current_user_id=user_id,
            page=page,
            per_page=per_page
        )
        
        if result.get('success'):
            return jsonify(result), 200
        else:
            return jsonify(result), 500
        
    except Exception as e:
        logger.error(f"❌ Erreur api_search_profiles: {e}")
        return jsonify({'success': False, 'error': str(e)}), 500


# ============================================================
# ROUTES DE STATISTIQUES
# ============================================================

@profile_bp.route('/stats', methods=['GET'])
@login_required
def api_get_profile_stats():
    """
    Récupère les statistiques du profil de l'utilisateur.
    """
    try:
        user_id = session.get('user_id')
        
        if not user_id:
            return jsonify({'success': False, 'error': 'User not authenticated'}), 401
        
        result = get_profile_stats(user_id)
        
        if result.get('success'):
            return jsonify(result), 200
        else:
            return jsonify(result), 404
        
    except Exception as e:
        logger.error(f"❌ Erreur api_get_profile_stats: {e}")
        return jsonify({'success': False, 'error': str(e)}), 500


# ============================================================
# ROUTES DE SUGGESTIONS
# ============================================================

@profile_bp.route('/suggestions', methods=['GET'])
@login_required
def api_get_suggestions():
    """
    Récupère des suggestions de profils pour l'utilisateur.
    
    Query params:
        limit: int (défaut: 5)
    """
    try:
        user_id = session.get('user_id')
        
        if not user_id:
            return jsonify({'success': False, 'error': 'User not authenticated'}), 401
        
        limit = request.args.get('limit', 5, type=int)
        limit = min(limit, 20)
        
        suggestions = get_suggested_profiles(user_id, limit)
        
        return jsonify({
            'success': True,
            'suggestions': suggestions
        })
        
    except Exception as e:
        logger.error(f"❌ Erreur api_get_suggestions: {e}")
        return jsonify({'success': False, 'error': str(e)}), 500


# ============================================================
# ROUTE DE TEST
# ============================================================

@profile_bp.route('/test', methods=['GET'])
@login_required
def api_test_profile():
    """
    Route de test pour vérifier que le blueprint est bien enregistré.
    """
    return jsonify({
        'success': True,
        'message': 'Profile API is working!',
        'user_id': session.get('user_id')
    })
