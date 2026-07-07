"""
License Handlers - Gestion des licences AppSumo / Trial pour Mindus Forge
Contient toute la logique métier pour la génération, validation et gestion des licences.

Fonctionnalités :
- Génération de codes de licence uniques
- Création massive de licences
- Validation de licence pour un utilisateur (avec exception Super Admin)
- Récupération des licences avec pagination
- Statistiques des licences
- Export CSV pour AppSumo
- Notification de licence activée

🆕 MODIFICATION : Les Super Admins peuvent utiliser n'importe quelle licence
   SANS changer son statut. La licence reste "unused" dans l'interface Admin.
   Cela permet de tester les licences sans les consommer.
"""

import logging
import secrets
import csv
import io
from datetime import datetime
from typing import List, Dict, Optional, Any

from models import db, License, User
from handlers import is_super_admin

logger = logging.getLogger(__name__)


# ============================================================
# GÉNÉRATION DE CODES
# ============================================================

def generate_license_code() -> str:
    """
    Génère un code de licence unique au format LIC-XXXX-XXXX-XXXX.
    
    Returns:
        str: Code de licence formaté
    """
    return f"LIC-{secrets.token_hex(4).upper()}-{secrets.token_hex(4).upper()}"


def generate_license_codes(count: int = 500) -> List[str]:
    """
    Génère une liste de codes uniques.
    
    Args:
        count: Nombre de codes à générer (défaut: 500)
    
    Returns:
        List[str]: Liste des codes uniques
    """
    if count <= 0:
        return []
    
    codes = set()
    max_attempts = count * 10  # Sécurité pour éviter une boucle infinie
    attempts = 0
    
    while len(codes) < count and attempts < max_attempts:
        codes.add(generate_license_code())
        attempts += 1
    
    if len(codes) < count:
        logger.warning(f"⚠️ Seulement {len(codes)} codes générés sur {count} demandés (trop de collisions)")
    
    return list(codes)


# ============================================================
# CRÉATION DE LICENCES
# ============================================================

def create_licenses(codes: List[str], assigned_plan: str = None) -> int:
    """
    Insère les codes de licence en base de données.
    
    Args:
        codes: Liste des codes à insérer
        assigned_plan: Plan assigné à ces licences (optionnel)
    
    Returns:
        int: Nombre de licences créées
    """
    if not codes:
        return 0
    
    try:
        licenses = []
        for code in codes:
            license_record = License(
                code=code,
                status='unused',
                assigned_plan=assigned_plan,
                created_at=datetime.utcnow()
            )
            licenses.append(license_record)
        
        db.session.add_all(licenses)
        db.session.commit()
        
        logger.info(f"✅ {len(licenses)} licences créées avec succès")
        return len(licenses)
        
    except Exception as e:
        db.session.rollback()
        logger.error(f"❌ Erreur lors de la création des licences: {e}")
        return 0


def create_licenses_batch(count: int = 500, assigned_plan: str = None) -> Dict[str, Any]:
    """
    Fonction pratique pour générer ET créer des licences en une seule opération.
    
    Args:
        count: Nombre de licences à générer
        assigned_plan: Plan assigné (optionnel)
    
    Returns:
        Dict: Résultat de l'opération
    """
    try:
        # Générer les codes
        codes = generate_license_codes(count)
        
        # Créer les licences
        created = create_licenses(codes, assigned_plan)
        
        return {
            'success': True,
            'generated': len(codes),
            'created': created,
            'message': f'{created} licences créées avec succès'
        }
        
    except Exception as e:
        logger.error(f"❌ Erreur dans create_licenses_batch: {e}")
        return {
            'success': False,
            'error': str(e),
            'generated': 0,
            'created': 0
        }


# ============================================================
# RÉCUPÉRATION DES LICENCES
# ============================================================

def get_all_licenses(page: int = 1, per_page: int = 20, status_filter: str = None) -> Dict[str, Any]:
    """
    Récupère les licences avec pagination et filtrage.
    
    Args:
        page: Numéro de page (1-indexé)
        per_page: Nombre d'éléments par page
        status_filter: Filtre par statut ('unused', 'used', ou None pour tout)
    
    Returns:
        Dict: Résultat avec licences et métadonnées de pagination
    """
    try:
        query = License.query
        
        if status_filter:
            query = query.filter_by(status=status_filter)
        
        pagination = query.order_by(License.created_at.desc()).paginate(
            page=page, 
            per_page=per_page,
            error_out=False
        )
        
        # Enrichir les licences avec les informations utilisateur
        licenses_data = []
        for license_record in pagination.items:
            license_dict = license_record.to_dict()
            if license_record.user_id:
                user = User.query.get(license_record.user_id)
                if user:
                    license_dict['user_name'] = user.name or user.username
                    license_dict['user_email'] = user.custom_email or user.email
            licenses_data.append(license_dict)
        
        return {
            'success': True,
            'licenses': licenses_data,
            'pagination': {
                'page': pagination.page,
                'total': pagination.total,
                'pages': pagination.pages,
                'per_page': pagination.per_page,
                'has_prev': pagination.has_prev,
                'has_next': pagination.has_next
            }
        }
        
    except Exception as e:
        logger.error(f"❌ Erreur get_all_licenses: {e}")
        return {
            'success': False,
            'error': str(e),
            'licenses': [],
            'pagination': {'page': 1, 'total': 0, 'pages': 0, 'per_page': 20, 'has_prev': False, 'has_next': False}
        }


def get_license_by_code(code: str) -> Optional[License]:
    """
    Récupère une licence par son code.
    
    Args:
        code: Code de la licence
    
    Returns:
        License: Objet License ou None
    """
    try:
        return License.query.filter_by(code=code).first()
    except Exception as e:
        logger.error(f"❌ Erreur get_license_by_code: {e}")
        return None


def get_licenses_by_user(user_id: int) -> List[Dict]:
    """
    Récupère toutes les licences d'un utilisateur.
    
    Args:
        user_id: ID de l'utilisateur
    
    Returns:
        List[Dict]: Liste des licences de l'utilisateur
    """
    try:
        licenses = License.query.filter_by(user_id=user_id).all()
        return [l.to_dict() for l in licenses]
    except Exception as e:
        logger.error(f"❌ Erreur get_licenses_by_user: {e}")
        return []


# ============================================================
# STATISTIQUES
# ============================================================

def get_license_stats() -> Dict[str, int]:
    """
    Récupère les statistiques des licences.
    
    Returns:
        Dict: Statistiques (total, used, unused)
    """
    try:
        total = License.query.count()
        used = License.query.filter_by(status='used').count()
        unused = License.query.filter_by(status='unused').count()
        
        return {
            'total': total,
            'used': used,
            'unused': unused,
            'usage_rate': (used / total * 100) if total > 0 else 0
        }
        
    except Exception as e:
        logger.error(f"❌ Erreur get_license_stats: {e}")
        return {'total': 0, 'used': 0, 'unused': 0, 'usage_rate': 0}


# ============================================================
# VALIDATION ET UTILISATION
# ============================================================

def validate_license_for_user(user_id: int, code: str, plan: str = None) -> Dict[str, Any]:
    """
    Valide une licence pour un utilisateur.
    
    Règles :
    - Super Admin : toujours autorisé (même si déjà utilisé)
      ⭐ Le statut de la licence reste "unused" pour permettre les tests
      ⭐ La licence est simplement associée à l'Admin sans être consommée
    - Utilisateur standard : vérifie que la licence est disponible
    
    Args:
        user_id: ID de l'utilisateur
        code: Code de la licence
        plan: Plan à assigner (optionnel)
    
    Returns:
        Dict: Résultat de la validation
    """
    try:
        # Vérifier que l'utilisateur existe
        user = User.query.get(user_id)
        if not user:
            return {'success': False, 'error': 'Utilisateur non trouvé'}
        
        # Récupérer la licence
        license_record = get_license_by_code(code)
        if not license_record:
            return {'success': False, 'error': 'Code invalide'}
        
        # ============================================================
        # 👑 SUPER ADMIN - LOGIQUE SPÉCIALE
        # ============================================================
        # Le Super Admin peut utiliser n'importe quelle licence
        # SANS consommer la licence (le statut reste "unused")
        # Cela permet de tester l'activation sans impacter les statistiques
        # ============================================================
        if is_super_admin(user_id):
            logger.info(f"👑 Super Admin {user_id} utilise la licence {code}")
            
            # Associer la licence à l'Admin mais garder le statut "unused"
            # pour ne pas la consommer (permet de continuer à la télécharger)
            license_record.user_id = user_id
            license_record.used_at = datetime.utcnow()
            # ⭐ NE PAS changer le statut - reste "unused"
            # ⭐ NE PAS appeler use_license() qui mettrait le statut à "used"
            db.session.commit()
            
            logger.info(f"👑 Licence {code} assignée au Super Admin {user_id} (statut conservé: {license_record.status})")
            
            return {
                'success': True,
                'message': 'Licence activée avec succès (Super Admin - mode test)',
                'license': license_record.to_dict(),
                'is_super_admin': True,
                'status_preserved': True  # Indique que le statut a été conservé
            }
        
        # ============================================================
        # UTILISATEUR STANDARD
        # ============================================================
        
        # Vérifier si la licence est déjà utilisée
        if license_record.is_used():
            # Vérifier si c'est le même utilisateur (réutilisation)
            if license_record.user_id == user_id:
                return {
                    'success': True,
                    'message': 'Code déjà utilisé par votre compte',
                    'license': license_record.to_dict(),
                    'is_super_admin': False
                }
            else:
                return {
                    'success': False,
                    'error': 'Ce code est déjà utilisé par un autre compte'
                }
        
        # Code disponible - l'utiliser normalement
        license_record.use_license(user_id, plan)
        db.session.commit()
        
        # Créer une notification de succès
        try:
            from notification_handlers import create_notification
            create_notification(
                user_id=user_id,
                notification_type='license_activated',
                title='🎟️ Licence activée',
                message=f'Votre licence {code} a été activée avec succès.',
                link='/vip',
                extra_data={'code': code, 'plan': plan}
            )
        except Exception as notif_error:
            logger.warning(f"⚠️ Erreur création notification licence: {notif_error}")
        
        logger.info(f"✅ Licence {code} activée pour l'utilisateur {user_id}")
        
        return {
            'success': True,
            'message': 'Licence activée avec succès',
            'license': license_record.to_dict(),
            'is_super_admin': False
        }
        
    except Exception as e:
        db.session.rollback()
        logger.error(f"❌ Erreur validate_license_for_user: {e}")
        return {'success': False, 'error': str(e)}


def validate_license_code(code: str) -> Dict[str, Any]:
    """
    Valide simplement un code sans l'assigner (vérification de disponibilité).
    Utilisé pour la vérification préliminaire sur la page VIP.
    
    Args:
        code: Code de la licence
    
    Returns:
        Dict: Résultat de la vérification
    """
    try:
        license_record = get_license_by_code(code)
        if not license_record:
            return {'success': False, 'error': 'Code invalide'}
        
        if license_record.is_used():
            return {
                'success': True,
                'available': False,
                'message': 'Ce code est déjà utilisé',
                'license': license_record.to_dict()
            }
        
        return {
            'success': True,
            'available': True,
            'message': 'Code disponible',
            'license': license_record.to_dict()
        }
        
    except Exception as e:
        logger.error(f"❌ Erreur validate_license_code: {e}")
        return {'success': False, 'error': str(e)}


# ============================================================
# ADMINISTRATION
# ============================================================

def reset_license(license_id: int) -> Dict[str, Any]:
    """
    Réinitialise une licence (admin seulement).
    La rend disponible à nouveau.
    
    Args:
        license_id: ID de la licence
    
    Returns:
        Dict: Résultat de l'opération
    """
    try:
        license_record = License.query.get(license_id)
        if not license_record:
            return {'success': False, 'error': 'Licence non trouvée'}
        
        license_record.reset_license()
        db.session.commit()
        
        logger.info(f"🔄 Licence {license_record.code} réinitialisée")
        
        return {
            'success': True,
            'message': 'Licence réinitialisée avec succès',
            'license': license_record.to_dict()
        }
        
    except Exception as e:
        db.session.rollback()
        logger.error(f"❌ Erreur reset_license: {e}")
        return {'success': False, 'error': str(e)}


def delete_license(license_id: int) -> Dict[str, Any]:
    """
    Supprime une licence (admin seulement).
    
    Args:
        license_id: ID de la licence
    
    Returns:
        Dict: Résultat de l'opération
    """
    try:
        license_record = License.query.get(license_id)
        if not license_record:
            return {'success': False, 'error': 'Licence non trouvée'}
        
        db.session.delete(license_record)
        db.session.commit()
        
        logger.info(f"🗑️ Licence {license_record.code} supprimée")
        
        return {'success': True, 'message': 'Licence supprimée avec succès'}
        
    except Exception as e:
        db.session.rollback()
        logger.error(f"❌ Erreur delete_license: {e}")
        return {'success': False, 'error': str(e)}


def get_license_usage_report() -> Dict[str, Any]:
    """
    Génère un rapport d'utilisation des licences.
    
    Returns:
        Dict: Rapport détaillé
    """
    try:
        stats = get_license_stats()
        
        # Licences récemment utilisées (7 derniers jours)
        from datetime import timedelta
        week_ago = datetime.utcnow() - timedelta(days=7)
        recent_used = License.query.filter(
            License.used_at >= week_ago,
            License.status == 'used'
        ).count()
        
        # Licences par plan
        plans_usage = {}
        used_licenses = License.query.filter_by(status='used').all()
        for lic in used_licenses:
            plan = lic.assigned_plan or 'non_spécifié'
            plans_usage[plan] = plans_usage.get(plan, 0) + 1
        
        return {
            'success': True,
            'stats': stats,
            'recent_usage_7days': recent_used,
            'plans_distribution': plans_usage,
            'generated_at': datetime.utcnow().isoformat()
        }
        
    except Exception as e:
        logger.error(f"❌ Erreur get_license_usage_report: {e}")
        return {'success': False, 'error': str(e)}


# ============================================================
# EXPORT CSV
# ============================================================

def generate_licenses_csv(licenses: List[License]) -> str:
    """
    Génère un fichier CSV contenant les codes de licence.
    Format : une colonne 'code' (format AppSumo compatible).
    
    Args:
        licenses: Liste des objets License
    
    Returns:
        str: Contenu CSV
    """
    output = io.StringIO()
    writer = csv.writer(output)
    
    # En-tête
    writer.writerow(['code'])
    
    # Données
    for lic in licenses:
        writer.writerow([lic.code])
    
    return output.getvalue()


def export_licenses_to_csv(status_filter: str = 'all') -> Dict[str, Any]:
    """
    Exporte les licences au format CSV.
    
    Args:
        status_filter: Filtre ('all', 'unused', 'used')
    
    Returns:
        Dict: Contenu CSV ou erreur
    """
    try:
        query = License.query
        if status_filter == 'unused':
            query = query.filter_by(status='unused')
        elif status_filter == 'used':
            query = query.filter_by(status='used')
        
        licenses = query.order_by(License.created_at.desc()).all()
        
        if not licenses:
            return {
                'success': True,
                'csv_content': 'code\n',
                'count': 0,
                'message': 'Aucune licence à exporter'
            }
        
        csv_content = generate_licenses_csv(licenses)
        
        return {
            'success': True,
            'csv_content': csv_content,
            'count': len(licenses),
            'message': f'{len(licenses)} licences exportées'
        }
        
    except Exception as e:
        logger.error(f"❌ Erreur export_licenses_to_csv: {e}")
        return {'success': False, 'error': str(e)}


# ============================================================
# NOTIFICATIONS
# ============================================================

def create_license_notification(user_id: int, code: str, plan: str = None) -> bool:
    """
    Crée une notification pour l'activation d'une licence.
    
    Args:
        user_id: ID de l'utilisateur
        code: Code de la licence
        plan: Plan activé (optionnel)
    
    Returns:
        bool: True si la notification a été créée
    """
    try:
        from notification_handlers import create_notification
        
        plan_text = f" pour le plan {plan.upper()}" if plan else ""
        
        create_notification(
            user_id=user_id,
            notification_type='license_activated',
            title='🎟️ Licence activée',
            message=f'Votre licence {code} a été activée avec succès{plan_text}.',
            link='/vip',
            extra_data={'code': code, 'plan': plan}
        )
        
        return True
        
    except Exception as e:
        logger.warning(f"⚠️ Erreur création notification licence: {e}")
        return False


def create_license_admin_notification(admin_user_ids: List[int], batch_count: int) -> bool:
    """
    Crée une notification pour les administrateurs lors de la génération d'un lot.
    
    Args:
        admin_user_ids: Liste des IDs des administrateurs
        batch_count: Nombre de licences générées
    
    Returns:
        bool: True si les notifications ont été créées
    """
    try:
        from notification_handlers import create_notification
        
        for admin_id in admin_user_ids:
            create_notification(
                user_id=admin_id,
                notification_type='system',
                title='📦 Lot de licences généré',
                message=f'{batch_count} nouvelles licences ont été générées.',
                link='/admin#licenses',
                extra_data={'batch_count': batch_count}
            )
        
        return True
        
    except Exception as e:
        logger.warning(f"⚠️ Erreur création notification admin: {e}")
        return False


# ============================================================
# CHECK DE DISPONIBILITÉ (pour l'UI)
# ============================================================

def is_license_available_for_user(user_id: int, code: str) -> Dict[str, Any]:
    """
    Vérifie si une licence est disponible pour un utilisateur donné.
    Prend en compte le statut Super Admin.
    
    Args:
        user_id: ID de l'utilisateur
        code: Code de la licence
    
    Returns:
        Dict: Résultat de la vérification
    """
    try:
        user = User.query.get(user_id)
        if not user:
            return {'success': False, 'error': 'Utilisateur non trouvé'}
        
        license_record = get_license_by_code(code)
        if not license_record:
            return {'success': False, 'error': 'Code invalide'}
        
        # Super Admin : toujours disponible (statut ignoré)
        if is_super_admin(user_id):
            return {
                'success': True,
                'available': True,
                'message': 'Super Admin - accès garanti',
                'is_super_admin': True,
                'status_ignored': True  # Indique que le statut est ignoré pour les Admins
            }
        
        # Utilisateur standard
        if license_record.is_used():
            if license_record.user_id == user_id:
                return {
                    'success': True,
                    'available': True,
                    'message': 'Code déjà utilisé par votre compte',
                    'is_super_admin': False
                }
            else:
                return {
                    'success': True,
                    'available': False,
                    'message': 'Ce code est déjà utilisé par un autre compte',
                    'is_super_admin': False
                }
        
        return {
            'success': True,
            'available': True,
            'message': 'Code disponible',
            'is_super_admin': False
        }
        
    except Exception as e:
        logger.error(f"❌ Erreur is_license_available_for_user: {e}")
        return {'success': False, 'error': str(e)}
