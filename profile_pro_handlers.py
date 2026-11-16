"""
profile_pro_handlers.py - Logique métier du profil avancé (style Facebook / LinkedIn)

Contenu :
    - Images (avatar / couverture) : validation réelle avec Pillow, recadrage,
      compression, numéro de version (?v=...) pour un affichage IMMÉDIAT
    - Sections : certifications, langues, distinctions, projets, liens
    - Abonnés (« Suivre ») et vues de profil
    - Force du profil (barre de progression)
    - Enrichissement du dictionnaire de profil (enrich_profile)
    - Export des données : JSON, ZIP complet, vCard (.vcf), CV imprimable (HTML)

Aucun secret n'est jamais exporté (jetons OAuth, mots de passe admin, clés API...).
"""

import io
import json
import re
import base64
import logging
import zipfile
from datetime import datetime, date, timedelta
from html import escape
from typing import Any, Dict, List, Optional, Tuple

from PIL import Image, ImageOps, UnidentifiedImageError
from sqlalchemy import func, desc, or_, and_
from sqlalchemy.exc import IntegrityError

from models import (
    db, User, UserProfile, UserSkill, UserExperience, UserEducation,
    UserRecommendation, UserConnection, ForgeTask,
    UserCertification, UserLanguage, UserAward, UserProject, UserLink,
    UserFollow, UserProfileView,
)
from profile_pro_models import LANGUAGE_LEVELS, LINK_KINDS

logger = logging.getLogger(__name__)

# Protection contre les « bombes de décompression » (images gigantesques)
Image.MAX_IMAGE_PIXELS = 60_000_000

EPOCH = datetime(1970, 1, 1)


# ============================================================
# OUTILS GÉNÉRAUX
# ============================================================

def ts_ms(dt: Optional[datetime]) -> Optional[int]:
    """Datetime (UTC naïf) -> millisecondes depuis 1970. Sert de numéro de version d'image."""
    if not dt:
        return None
    return int((dt - EPOCH).total_seconds() * 1000)


def image_url(kind: str, user_id: int, updated_at: Optional[datetime]) -> str:
    """
    URL d'une image de profil. Le paramètre ?v= change à chaque nouvel envoi :
    le navigateur recharge donc l'image tout de suite (pas de cache périmé).
    kind : 'avatar' ou 'cover'
    """
    base = f"/api/profile/{kind}/{user_id}"
    version = ts_ms(updated_at)
    return f"{base}?v={version}" if version else base


def clean_text(value: Any, max_len: int, required: bool = False) -> Optional[str]:
    """Nettoie une chaîne : espaces, longueur max. Lève ValueError si obligatoire et vide."""
    if value is None:
        text = ''
    else:
        text = str(value).strip()
        text = re.sub(r'[\x00-\x08\x0b\x0c\x0e-\x1f]', '', text)  # caractères de contrôle
    if not text:
        if required:
            raise ValueError('Missing required field')
        return None
    return text[:max_len]


def parse_date(value: Any) -> Optional[date]:
    """Accepte 'YYYY-MM-DD' ou 'YYYY-MM' (premier jour du mois). Vide -> None."""
    if value in (None, ''):
        return None
    if isinstance(value, date):
        return value
    text = str(value).strip()
    if re.fullmatch(r'\d{4}-\d{2}', text):
        text += '-01'
    try:
        return datetime.strptime(text[:10], '%Y-%m-%d').date()
    except ValueError:
        raise ValueError('Invalid date format')


def safe_url(value: Any, max_len: int = 500) -> Optional[str]:
    """
    Ne garde que les liens http(s). Ajoute https:// si le schéma manque.
    Refuse javascript:, data:, etc.
    """
    text = clean_text(value, max_len)
    if not text:
        return None
    if re.match(r'^[a-zA-Z][a-zA-Z0-9+.-]*:(?!\d)', text) and not re.match(r'^https?://', text, re.I):
        raise ValueError('Invalid URL')
    if not re.match(r'^https?://', text, re.I):
        text = 'https://' + text
    if not re.match(r'^https?://[^\s/$.?#][^\s]*\.[^\s]{2,}', text, re.I) and 'localhost' not in text:
        raise ValueError('Invalid URL')
    return text


def get_or_create_profile(user_id: int) -> UserProfile:
    profile = UserProfile.query.filter_by(user_id=user_id).first()
    if not profile:
        profile = UserProfile(user_id=user_id)
        db.session.add(profile)
        db.session.flush()
    return profile


# ============================================================
# IMAGES : AVATAR ET COUVERTURE
# ============================================================

MAX_UPLOAD_BYTES = {'avatar': 8 * 1024 * 1024, 'cover': 12 * 1024 * 1024}
AVATAR_SIZE = 800          # côté max de l'avatar (carré)
COVER_MAX_WIDTH = 2400     # largeur max de la couverture


def process_image(raw: bytes, kind: str) -> Tuple[bytes, str]:
    """
    Valide l'image (contenu réel, pas seulement l'en-tête), corrige l'orientation EXIF,
    aplatit la transparence sur fond blanc, recadre / réduit, puis recompresse en JPEG.
    Résultat : ~50-300 Ko au lieu de plusieurs Mo -> affichage et chargement très rapides.
    """
    if not raw:
        raise ValueError('Empty file')
    if len(raw) > MAX_UPLOAD_BYTES[kind]:
        raise ValueError('File too large')

    try:
        probe = Image.open(io.BytesIO(raw))
        probe.verify()
        img = Image.open(io.BytesIO(raw))
        fmt = (img.format or '').upper()
        if fmt not in ('JPEG', 'PNG', 'GIF', 'WEBP'):
            raise ValueError('Invalid file type. Use JPG, PNG, GIF, or WEBP')
        img.load()
    except ValueError:
        raise
    except (UnidentifiedImageError, Image.DecompressionBombError, OSError, SyntaxError):
        raise ValueError('Invalid image file')

    img = ImageOps.exif_transpose(img)

    if img.mode != 'RGB':
        if 'A' in img.getbands() or img.mode in ('P', 'PA'):
            rgba = img.convert('RGBA')
            background = Image.new('RGB', rgba.size, (255, 255, 255))
            background.paste(rgba, mask=rgba.getchannel('A'))
            img = background
        else:
            img = img.convert('RGB')

    if kind == 'avatar':
        # carré centré
        width, height = img.size
        side = min(width, height)
        left, top = (width - side) // 2, (height - side) // 2
        img = img.crop((left, top, left + side, top + side))
        if side > AVATAR_SIZE:
            img = img.resize((AVATAR_SIZE, AVATAR_SIZE), Image.LANCZOS)
    else:
        if img.width > COVER_MAX_WIDTH:
            ratio = COVER_MAX_WIDTH / float(img.width)
            img = img.resize((COVER_MAX_WIDTH, max(1, int(img.height * ratio))), Image.LANCZOS)

    buffer = io.BytesIO()
    img.save(buffer, 'JPEG', quality=88, optimize=True, progressive=True)
    return buffer.getvalue(), 'image/jpeg'


def save_avatar(user_id: int, raw: bytes) -> Dict[str, Any]:
    try:
        data, mime = process_image(raw, 'avatar')
    except ValueError as err:
        return {'success': False, 'error': str(err)}
    try:
        now = datetime.utcnow()
        # UPDATE direct : on ne recharge pas l'ancienne image en mémoire
        db.session.query(User).filter(User.id == user_id).update(
            {'avatar_data': data, 'avatar_mime_type': mime}, synchronize_session=False)
        profile = get_or_create_profile(user_id)
        profile.avatar_updated_at = now
        db.session.commit()
        return {
            'success': True,
            'avatar_url': image_url('avatar', user_id, now),
            'version': ts_ms(now),
            'size': len(data),
        }
    except Exception as err:
        db.session.rollback()
        logger.error(f"❌ save_avatar: {err}")
        return {'success': False, 'error': 'Could not save the image'}


def save_cover(user_id: int, raw: bytes) -> Dict[str, Any]:
    try:
        data, mime = process_image(raw, 'cover')
    except ValueError as err:
        return {'success': False, 'error': str(err)}
    try:
        now = datetime.utcnow()
        profile = get_or_create_profile(user_id)
        db.session.flush()
        db.session.query(UserProfile).filter(UserProfile.user_id == user_id).update(
            {'cover_data': data, 'cover_mime_type': mime,
             'cover_updated_at': now, 'cover_position_y': 50},
            synchronize_session=False)
        db.session.commit()
        return {
            'success': True,
            'cover_url': image_url('cover', user_id, now),
            'version': ts_ms(now),
            'position_y': 50,
            'size': len(data),
        }
    except Exception as err:
        db.session.rollback()
        logger.error(f"❌ save_cover: {err}")
        return {'success': False, 'error': 'Could not save the image'}


def remove_image(user_id: int, kind: str) -> Dict[str, Any]:
    """Supprime l'avatar ou la couverture (retour à l'image par défaut)."""
    try:
        now = datetime.utcnow()
        profile = get_or_create_profile(user_id)
        db.session.flush()
        if kind == 'avatar':
            db.session.query(User).filter(User.id == user_id).update(
                {'avatar_data': None, 'avatar_mime_type': None}, synchronize_session=False)
            profile.avatar_updated_at = now
        else:
            db.session.query(UserProfile).filter(UserProfile.user_id == user_id).update(
                {'cover_data': None, 'cover_mime_type': None, 'cover_image_url': None,
                 'cover_position_y': 50}, synchronize_session=False)
            profile.cover_updated_at = now
        db.session.commit()
        return {'success': True, 'url': image_url(kind, user_id, now), 'version': ts_ms(now)}
    except Exception as err:
        db.session.rollback()
        logger.error(f"❌ remove_image: {err}")
        return {'success': False, 'error': 'Could not remove the image'}


def set_cover_position(user_id: int, position_y: Any) -> Dict[str, Any]:
    try:
        value = max(0, min(100, int(float(position_y))))
    except (TypeError, ValueError):
        return {'success': False, 'error': 'Invalid position'}
    profile = get_or_create_profile(user_id)
    profile.cover_position_y = value
    db.session.commit()
    return {'success': True, 'position_y': value}


def has_avatar(user_id: int) -> bool:
    size = db.session.query(func.length(User.avatar_data)).filter(User.id == user_id).scalar()
    return bool(size)


def has_cover(user_id: int) -> bool:
    size = db.session.query(func.length(UserProfile.cover_data)).filter(
        UserProfile.user_id == user_id).scalar()
    return bool(size)


# ============================================================
# SECTIONS (certifications, langues, distinctions, projets, liens)
# ============================================================
# Chaque champ : (type, longueur max, obligatoire)

SECTIONS: Dict[str, Dict[str, Any]] = {
    'certifications': {
        'model': UserCertification, 'max_items': 50,
        'fields': {
            'name': ('str', 255, True), 'issuer': ('str', 255, False),
            'issue_date': ('date', 0, False), 'expiry_date': ('date', 0, False),
            'credential_id': ('str', 255, False), 'credential_url': ('url', 500, False),
        },
    },
    'languages': {
        'model': UserLanguage, 'max_items': 30,
        'fields': {'language': ('str', 80, True), 'proficiency': ('level', 30, False)},
    },
    'awards': {
        'model': UserAward, 'max_items': 50,
        'fields': {
            'title': ('str', 255, True), 'issuer': ('str', 255, False),
            'issue_date': ('date', 0, False), 'description': ('str', 2000, False),
        },
    },
    'projects': {
        'model': UserProject, 'max_items': 50,
        'fields': {
            'title': ('str', 255, True), 'description': ('str', 2000, False),
            'url': ('url', 500, False),
            'start_date': ('date', 0, False), 'end_date': ('date', 0, False),
        },
    },
    'links': {
        'model': UserLink, 'max_items': 12,
        'fields': {
            'label': ('str', 100, False), 'url': ('url', 500, True),
            'kind': ('kind', 30, False),
        },
    },
}


def _apply_fields(obj: Any, spec: Dict[str, Tuple], data: Dict[str, Any], partial: bool) -> None:
    for field, (ftype, max_len, required) in spec.items():
        if partial and field not in data:
            continue
        raw = data.get(field)
        if ftype == 'str':
            value = clean_text(raw, max_len, required)
        elif ftype == 'date':
            value = parse_date(raw)
        elif ftype == 'url':
            value = safe_url(raw, max_len)
            if required and not value:
                raise ValueError('Missing required field')
        elif ftype == 'level':
            value = clean_text(raw, max_len) or 'professional_working'
            if value not in LANGUAGE_LEVELS:
                raise ValueError('Invalid proficiency level')
        elif ftype == 'kind':
            value = (clean_text(raw, max_len) or 'website').lower()
            if value not in LINK_KINDS:
                value = 'other'
        else:
            continue
        setattr(obj, field, value)


def list_section(user_id: int, section: str) -> List[Dict[str, Any]]:
    model = SECTIONS[section]['model']
    query = model.query.filter_by(user_id=user_id)
    if section in ('certifications', 'awards'):
        query = query.order_by(desc(model.issue_date), desc(model.id))
    elif section == 'projects':
        query = query.order_by(desc(model.start_date), desc(model.id))
    elif section == 'links':
        query = query.order_by(model.position, model.id)
    else:
        query = query.order_by(model.id)
    return [item.to_dict() for item in query.all()]


def add_section_item(user_id: int, section: str, data: Dict[str, Any]) -> Dict[str, Any]:
    config = SECTIONS.get(section)
    if not config:
        return {'success': False, 'error': 'Unknown section'}
    model = config['model']
    try:
        if model.query.filter_by(user_id=user_id).count() >= config['max_items']:
            return {'success': False, 'error': 'Limit reached for this section'}
        item = model(user_id=user_id)
        _apply_fields(item, config['fields'], data or {}, partial=False)
        if section == 'languages':
            exists = UserLanguage.query.filter(
                UserLanguage.user_id == user_id,
                func.lower(UserLanguage.language) == item.language.lower()).first()
            if exists:
                return {'success': False, 'error': 'Language already added'}
        if section == 'links':
            item.position = model.query.filter_by(user_id=user_id).count()
        db.session.add(item)
        db.session.commit()
        return {'success': True, 'item': item.to_dict()}
    except ValueError as err:
        db.session.rollback()
        return {'success': False, 'error': str(err)}
    except IntegrityError:
        db.session.rollback()
        return {'success': False, 'error': 'Item already exists'}
    except Exception as err:
        db.session.rollback()
        logger.error(f"❌ add_section_item({section}): {err}")
        return {'success': False, 'error': 'Could not save'}


def update_section_item(user_id: int, section: str, item_id: int, data: Dict[str, Any]) -> Dict[str, Any]:
    config = SECTIONS.get(section)
    if not config:
        return {'success': False, 'error': 'Unknown section'}
    try:
        item = config['model'].query.filter_by(id=item_id, user_id=user_id).first()
        if not item:
            return {'success': False, 'error': 'Item not found'}
        _apply_fields(item, config['fields'], data or {}, partial=True)
        db.session.commit()
        return {'success': True, 'item': item.to_dict()}
    except ValueError as err:
        db.session.rollback()
        return {'success': False, 'error': str(err)}
    except IntegrityError:
        db.session.rollback()
        return {'success': False, 'error': 'Item already exists'}
    except Exception as err:
        db.session.rollback()
        logger.error(f"❌ update_section_item({section}): {err}")
        return {'success': False, 'error': 'Could not save'}


def delete_section_item(user_id: int, section: str, item_id: int) -> Dict[str, Any]:
    config = SECTIONS.get(section)
    if not config:
        return {'success': False, 'error': 'Unknown section'}
    try:
        item = config['model'].query.filter_by(id=item_id, user_id=user_id).first()
        if not item:
            return {'success': False, 'error': 'Item not found'}
        db.session.delete(item)
        db.session.commit()
        return {'success': True}
    except Exception as err:
        db.session.rollback()
        logger.error(f"❌ delete_section_item({section}): {err}")
        return {'success': False, 'error': 'Could not delete'}


# ============================================================
# CHAMPS DU PROFIL AVANCÉ (édition du bloc d'en-tête)
# ============================================================

ADVANCED_PROFILE_FIELDS: Dict[str, Tuple] = {
    'pronouns': ('str', 50), 'category': ('str', 120), 'industry': ('str', 120),
    'address': ('str', 255), 'contact_email': ('email', 255), 'whatsapp': ('phone', 50),
    'birthday': ('date', 0), 'show_birthday': ('bool', 0),
    'open_to_work': ('bool', 0), 'open_to_work_titles': ('str', 255),
    'open_to_work_details': ('str', 255), 'hiring': ('bool', 0),
}

_EMAIL_RE = re.compile(r'^[^@\s]+@[^@\s]+\.[^@\s]{2,}$')


def apply_advanced_fields(profile: UserProfile, data: Dict[str, Any]) -> None:
    """Applique les champs avancés envoyés par l'éditeur. Lève ValueError si invalide."""
    for field, spec in ADVANCED_PROFILE_FIELDS.items():
        if field not in data:
            continue
        ftype, max_len = spec
        raw = data[field]
        if ftype == 'str':
            value = clean_text(raw, max_len)
        elif ftype == 'email':
            value = clean_text(raw, max_len)
            if value and not _EMAIL_RE.match(value):
                raise ValueError('Invalid email address')
        elif ftype == 'phone':
            value = clean_text(raw, max_len)
            if value and not re.fullmatch(r'[+\d][\d\s().-]{5,}', value):
                raise ValueError('Invalid phone number')
        elif ftype == 'date':
            value = parse_date(raw)
        elif ftype == 'bool':
            value = bool(raw)
        else:
            continue
        setattr(profile, field, value)


# ============================================================
# ABONNÉS (« SUIVRE »)
# ============================================================

def follow_counts(user_id: int) -> Dict[str, int]:
    return {
        'followers': UserFollow.query.filter_by(followed_id=user_id).count(),
        'following': UserFollow.query.filter_by(follower_id=user_id).count(),
    }


def follow_user(follower_id: int, target_id: int) -> Dict[str, Any]:
    if follower_id == target_id:
        return {'success': False, 'error': 'You cannot follow yourself'}
    target = User.query.get(target_id)
    if not target or not target.is_active:
        return {'success': False, 'error': 'User not found'}
    try:
        if UserFollow.query.filter_by(follower_id=follower_id, followed_id=target_id).first():
            return {'success': True, 'is_following': True,
                    'followers_count': follow_counts(target_id)['followers']}
        db.session.add(UserFollow(follower_id=follower_id, followed_id=target_id))
        db.session.commit()
        try:
            from notification_handlers import create_notification
            who = User.query.get(follower_id)
            who_name = (who.name or who.username) if who else 'Quelqu\'un'
            create_notification(
                user_id=target_id, notification_type='new_follower',
                title='👤 Nouvel abonné',
                message=who_name + ' s\'est abonné à votre profil.',
                link=f'/profile/{follower_id}',
                extra_data={'from_user_id': follower_id})
        except Exception as notif_err:
            logger.warning(f"⚠️ Notification abonné: {notif_err}")
        return {'success': True, 'is_following': True, 'followers_count': follow_counts(target_id)['followers']}
    except IntegrityError:
        db.session.rollback()
        return {'success': True, 'is_following': True, 'followers_count': follow_counts(target_id)['followers']}
    except Exception as err:
        db.session.rollback()
        logger.error(f"❌ follow_user: {err}")
        return {'success': False, 'error': 'Could not follow'}


def unfollow_user(follower_id: int, target_id: int) -> Dict[str, Any]:
    try:
        UserFollow.query.filter_by(follower_id=follower_id, followed_id=target_id).delete()
        db.session.commit()
        return {'success': True, 'is_following': False, 'followers_count': follow_counts(target_id)['followers']}
    except Exception as err:
        db.session.rollback()
        logger.error(f"❌ unfollow_user: {err}")
        return {'success': False, 'error': 'Could not unfollow'}


def list_follows(user_id: int, kind: str = 'followers', limit: int = 50, page: int = 1) -> Dict[str, Any]:
    limit = max(1, min(100, limit))
    page = max(1, page)
    if kind == 'following':
        base = UserFollow.query.filter_by(follower_id=user_id)
        other = UserFollow.followed_id
    else:
        base = UserFollow.query.filter_by(followed_id=user_id)
        other = UserFollow.follower_id
    total = base.count()
    rows = base.order_by(desc(UserFollow.created_at)).offset((page - 1) * limit).limit(limit).all()
    ids = [(r.followed_id if kind == 'following' else r.follower_id) for r in rows]
    users = {u.id: u for u in User.query.filter(User.id.in_(ids)).all()} if ids else {}
    items = []
    for uid in ids:
        u = users.get(uid)
        if u:
            items.append({'id': u.id, 'name': u.name or u.username, 'username': u.username,
                          'avatar_url': f'/api/profile/avatar/{u.id}'})
    return {'success': True, 'items': items, 'total': total, 'page': page}


# ============================================================
# VUES DE PROFIL
# ============================================================

def record_profile_view(viewer_id: Optional[int], viewed_user_id: int) -> None:
    """Enregistre une vue (une seule par visiteur et par jour). Ne casse jamais la page."""
    if not viewer_id or viewer_id == viewed_user_id:
        return
    try:
        today = datetime.utcnow().date()
        if UserProfileView.query.filter_by(
                viewer_id=viewer_id, viewed_user_id=viewed_user_id, viewed_on=today).first():
            return                    # déjà compté aujourd'hui
        db.session.add(UserProfileView(viewer_id=viewer_id, viewed_user_id=viewed_user_id, viewed_on=today))
        db.session.commit()
    except IntegrityError:
        db.session.rollback()        # déjà vu aujourd'hui
        return
    except Exception as err:
        db.session.rollback()
        logger.warning(f"⚠️ record_profile_view: {err}")
        return
    try:
        owner = UserProfile.query.filter_by(user_id=viewed_user_id).first()
        if owner and owner.notify_profile_views:
            from notification_handlers import create_notification
            who = User.query.get(viewer_id)
            who_name = (who.name or who.username) if who else 'Quelqu\'un'
            create_notification(
                user_id=viewed_user_id, notification_type='profile_view',
                title='👀 Vue de profil',
                message=who_name + ' a consulté votre profil.',
                link=f'/profile/{viewer_id}', extra_data={'from_user_id': viewer_id})
    except Exception as err:
        logger.warning(f"⚠️ Notification vue de profil: {err}")


def views_stats(user_id: int) -> Dict[str, int]:
    today = datetime.utcnow().date()
    base = UserProfileView.query.filter_by(viewed_user_id=user_id)
    return {
        'profile_views': base.count(),
        'profile_views_7d': base.filter(UserProfileView.viewed_on >= today - timedelta(days=7)).count(),
        'profile_views_30d': base.filter(UserProfileView.viewed_on >= today - timedelta(days=30)).count(),
    }


# ============================================================
# FORCE DU PROFIL
# ============================================================

STRENGTH_LEVELS = (
    (90, 'all_star'), (70, 'advanced'), (40, 'intermediate'), (0, 'beginner'),
)


def compute_profile_strength(user_id: int, user: User, profile: Optional[UserProfile]) -> Dict[str, Any]:
    """Score sur 100 + liste des éléments manquants (clés traduites côté interface)."""
    checks = []

    def add(key: str, points: int, ok: bool):
        checks.append((key, points, bool(ok)))

    add('photo', 10, has_avatar(user_id) or bool(user.avatar_url))
    add('cover', 5, bool(profile and (has_cover(user_id) or profile.cover_image_url)))
    add('headline', 10, bool(profile and profile.headline))
    add('about', 10, bool(user.bio and len(user.bio.strip()) >= 40))
    add('location', 5, bool(user.location))
    add('category', 5, bool(profile and (profile.category or profile.industry)))
    add('experience', 15, UserExperience.query.filter_by(user_id=user_id).count() > 0)
    add('education', 10, UserEducation.query.filter_by(user_id=user_id).count() > 0)
    add('skills', 10, UserSkill.query.filter_by(user_id=user_id).count() >= 3)
    add('contact', 5, bool(user.website or UserLink.query.filter_by(user_id=user_id).count() > 0))
    add('extras', 10, (UserCertification.query.filter_by(user_id=user_id).count()
                       + UserLanguage.query.filter_by(user_id=user_id).count()
                       + UserProject.query.filter_by(user_id=user_id).count()) > 0)
    add('recommendation', 5, UserRecommendation.query.filter_by(to_user_id=user_id).count() > 0)

    score = sum(points for _, points, ok in checks if ok)
    level = next(name for threshold, name in STRENGTH_LEVELS if score >= threshold)
    return {
        'score': score,
        'level': level,
        'missing': [{'key': key, 'points': points} for key, points, ok in checks if not ok],
    }


# ============================================================
# ENRICHISSEMENT DU PROFIL (appelé par get_public_profile)
# ============================================================

def _md(value: Optional[date]) -> Optional[str]:
    return value.strftime('%m-%d') if value else None


def enrich_profile(result: Dict[str, Any], user: User, profile: Optional[UserProfile],
                   viewer_id: Optional[int]) -> Dict[str, Any]:
    """Ajoute au profil public tout ce qui concerne le profil avancé, en respectant la vie privée."""
    user_id = user.id
    is_self = viewer_id == user_id

    avatar_ts = profile.avatar_updated_at if profile else None
    cover_ts = profile.cover_updated_at if profile else None
    result['avatar_url'] = image_url('avatar', user_id, avatar_ts)
    result['cover_image_url'] = image_url('cover', user_id, cover_ts)
    result['has_custom_avatar'] = has_avatar(user_id)
    result['has_custom_cover'] = has_cover(user_id)
    result['avatar_version'] = ts_ms(avatar_ts)
    result['cover_version'] = ts_ms(cover_ts)
    result['cover_position_y'] = (profile.cover_position_y if profile and profile.cover_position_y is not None else 50)

    show_email = bool(profile and profile.show_email)
    show_phone = bool(profile and profile.show_phone)

    # Coordonnées : visibles par le propriétaire, ou si le profil l'autorise
    account_email = user.custom_email or user.email
    contact_email = (profile.contact_email if profile and profile.contact_email else account_email)
    result['email'] = account_email if is_self else None
    result['contact_email'] = contact_email if (is_self or show_email) else None
    result['phone'] = user.phone if (is_self or show_phone) else None
    result['whatsapp'] = (profile.whatsapp if profile else None) if (is_self or show_phone) else None
    result['has_contact_info'] = bool(result['contact_email'] or result['phone'] or result['whatsapp'])

    # Infos avancées
    result['pronouns'] = profile.pronouns if profile else None
    result['category'] = profile.category if profile else None
    result['industry'] = profile.industry if profile else None
    result['address'] = profile.address if profile else None
    result['open_to_work'] = bool(profile and profile.open_to_work)
    result['open_to_work_titles'] = profile.open_to_work_titles if profile else None
    result['open_to_work_details'] = profile.open_to_work_details if profile else None
    result['hiring'] = bool(profile and profile.hiring)
    result['show_birthday'] = bool(profile and profile.show_birthday)
    if profile and profile.birthday:
        if is_self:
            result['birthday'] = profile.birthday.isoformat()
            result['birthday_md'] = _md(profile.birthday)
        elif profile.show_birthday:
            result['birthday'] = None                 # l'année n'est jamais exposée aux autres
            result['birthday_md'] = _md(profile.birthday)
    else:
        result['birthday'] = None
        result['birthday_md'] = None

    # Sections
    for section, key in (('certifications', 'certifications'), ('languages', 'languages'),
                         ('awards', 'awards'), ('projects', 'portfolio_projects'),
                         ('links', 'links')):
        result[key] = list_section(user_id, section)

    # Abonnés
    counts = follow_counts(user_id)
    result['followers_count'] = counts['followers']
    result['following_count'] = counts['following']
    if viewer_id and not is_self:
        result['is_following'] = UserFollow.query.filter_by(
            follower_id=viewer_id, followed_id=user_id).first() is not None
        result['follows_you'] = UserFollow.query.filter_by(
            follower_id=user_id, followed_id=viewer_id).first() is not None
    else:
        result['is_following'] = False
        result['follows_you'] = False

    # Statistiques privées (propriétaire seulement)
    if is_self:
        result.update(views_stats(user_id))
        result['profile_strength'] = compute_profile_strength(user_id, user, profile)

    result['is_own_profile'] = is_self
    return result


# ============================================================
# EXPORT DES DONNÉES (JSON / ZIP / vCard / CV imprimable)
# ============================================================

def build_export_dict(user_id: int) -> Dict[str, Any]:
    """Toutes les données personnelles du profil. Aucun jeton, mot de passe ni clé API."""
    user = User.query.get(user_id)
    if not user:
        raise ValueError('User not found')
    profile = UserProfile.query.filter_by(user_id=user_id).first()

    def iso(value):
        return value.isoformat() if value else None

    recs_received = UserRecommendation.query.filter_by(to_user_id=user_id).order_by(
        desc(UserRecommendation.created_at)).all()
    recs_given = UserRecommendation.query.filter_by(from_user_id=user_id).order_by(
        desc(UserRecommendation.created_at)).all()

    names_needed = {r.from_user_id for r in recs_received} | {r.to_user_id for r in recs_given}
    connections = UserConnection.query.filter(
        or_(UserConnection.user_id == user_id, UserConnection.connected_user_id == user_id)).all()
    for conn in connections:
        names_needed.add(conn.connected_user_id if conn.user_id == user_id else conn.user_id)
    follows_out = UserFollow.query.filter_by(follower_id=user_id).all()
    follows_in = UserFollow.query.filter_by(followed_id=user_id).all()
    names_needed |= {f.followed_id for f in follows_out} | {f.follower_id for f in follows_in}
    people = {u.id: u for u in User.query.filter(User.id.in_(names_needed)).all()} if names_needed else {}

    def person(pid):
        u = people.get(pid)
        return {'id': pid, 'name': (u.name or u.username) if u else None,
                'username': u.username if u else None}

    forge_projects = ForgeTask.query.filter_by(user_id=user_id, status='completed').order_by(
        desc(ForgeTask.created_at)).all()

    data = {
        'export': {
            'generated_at': datetime.utcnow().isoformat() + 'Z',
            'format_version': 1,
            'source': 'Mindus Forge',
            'note': 'Personal data export. Access tokens, passwords and API keys are never included.',
        },
        'account': {
            'id': user.id, 'name': user.name, 'username': user.username,
            'email': user.email, 'custom_email': user.custom_email,
            'login_platform': user.platform, 'language': user.language, 'theme': user.theme,
            'created_at': iso(user.created_at), 'last_login': iso(user.last_login),
        },
        'profile': {
            'headline': profile.headline if profile else None,
            'about': user.bio, 'location': user.location, 'company': user.company,
            'website': user.website, 'phone': user.phone,
            'pronouns': profile.pronouns if profile else None,
            'category': profile.category if profile else None,
            'industry': profile.industry if profile else None,
            'address': profile.address if profile else None,
            'contact_email': profile.contact_email if profile else None,
            'whatsapp': profile.whatsapp if profile else None,
            'birthday': iso(profile.birthday) if profile else None,
            'open_to_work': bool(profile and profile.open_to_work),
            'open_to_work_titles': profile.open_to_work_titles if profile else None,
            'open_to_work_details': profile.open_to_work_details if profile else None,
            'hiring': bool(profile and profile.hiring),
            'has_profile_photo': has_avatar(user_id),
            'has_cover_photo': has_cover(user_id),
        },
        'privacy_settings': {
            'is_public': profile.is_public if profile else True,
            'show_email': profile.show_email if profile else False,
            'show_phone': profile.show_phone if profile else False,
            'show_birthday': profile.show_birthday if profile else False,
            'show_status': profile.show_status if profile else True,
            'connection_privacy': profile.connection_privacy if profile else 'everyone',
            'allow_suggestions': profile.allow_suggestions if profile else True,
        },
        'skills': [{'name': s.skill_name, 'endorsements': s.endorsements_count}
                   for s in UserSkill.query.filter_by(user_id=user_id).order_by(UserSkill.skill_name).all()],
        'experiences': [{
            'title': e.title, 'company': e.company, 'location': e.location,
            'employment_type': e.employment_type, 'start_date': iso(e.start_date),
            'end_date': iso(e.end_date), 'is_current': e.is_current, 'description': e.description,
        } for e in UserExperience.query.filter_by(user_id=user_id).order_by(desc(UserExperience.start_date)).all()],
        'educations': [{
            'school': e.school, 'degree': e.degree, 'field_of_study': e.field_of_study,
            'start_date': iso(e.start_date), 'end_date': iso(e.end_date),
            'is_current': e.is_current, 'description': e.description,
        } for e in UserEducation.query.filter_by(user_id=user_id).order_by(desc(UserEducation.start_date)).all()],
        'certifications': list_section(user_id, 'certifications'),
        'languages': list_section(user_id, 'languages'),
        'awards': list_section(user_id, 'awards'),
        'portfolio_projects': list_section(user_id, 'projects'),
        'links': list_section(user_id, 'links'),
        'forge_projects': [{
            'name': p.project_name or p.repository_name, 'repository_name': p.repository_name,
            'repository_url': p.repository_url, 'platform': p.platform,
            'files_count': p.files_count, 'created_at': iso(p.created_at),
        } for p in forge_projects],
        'recommendations_received': [{
            'from': person(r.from_user_id), 'content': r.content, 'created_at': iso(r.created_at),
        } for r in recs_received],
        'recommendations_given': [{
            'to': person(r.to_user_id), 'content': r.content, 'created_at': iso(r.created_at),
        } for r in recs_given],
        'connections': [{
            'person': person(c.connected_user_id if c.user_id == user_id else c.user_id),
            'status': c.status, 'direction': 'sent' if c.user_id == user_id else 'received',
            'created_at': iso(getattr(c, 'created_at', None)),
        } for c in connections],
        'following': [{'person': person(f.followed_id), 'since': iso(f.created_at)} for f in follows_out],
        'followers': [{'person': person(f.follower_id), 'since': iso(f.created_at)} for f in follows_in],
        'statistics': views_stats(user_id),
    }
    return data


# ---------- vCard ----------

def _vc_escape(value: Any) -> str:
    text = '' if value is None else str(value)
    return (text.replace('\\', '\\\\').replace('\n', '\\n')
                .replace(',', '\\,').replace(';', '\\;'))


def _vc_fold(line: str) -> str:
    """Pliage des lignes à 75 caractères (RFC 6350 / 2425)."""
    if len(line) <= 75:
        return line
    parts = [line[:75]]
    rest = line[75:]
    while rest:
        parts.append(' ' + rest[:74])
        rest = rest[74:]
    return '\r\n'.join(parts)


def build_vcard(profile: Dict[str, Any], avatar_bytes: Optional[bytes] = None) -> str:
    """
    vCard 3.0 à partir d'un profil DÉJÀ filtré selon la vie privée
    (get_public_profile ne renvoie phone/e-mail que s'ils sont visibles).
    """
    name = profile.get('name') or profile.get('username') or 'Contact'
    parts = name.split(' ', 1)
    family, given = (parts[1], parts[0]) if len(parts) == 2 else ('', parts[0])
    lines = ['BEGIN:VCARD', 'VERSION:3.0',
             f'N:{_vc_escape(family)};{_vc_escape(given)};;;',
             f'FN:{_vc_escape(name)}']
    if profile.get('company'):
        lines.append(f"ORG:{_vc_escape(profile['company'])}")
    title = profile.get('headline') or profile.get('category')
    if title:
        lines.append(f'TITLE:{_vc_escape(title)}')
    if profile.get('phone'):
        lines.append(f"TEL;TYPE=CELL:{_vc_escape(profile['phone'])}")
    if profile.get('whatsapp') and profile.get('whatsapp') != profile.get('phone'):
        lines.append(f"TEL;TYPE=VOICE:{_vc_escape(profile['whatsapp'])}")
    email = profile.get('contact_email') or profile.get('email')
    if email:
        lines.append(f'EMAIL;TYPE=INTERNET:{_vc_escape(email)}')
    if profile.get('website'):
        lines.append(f"URL:{_vc_escape(profile['website'])}")
    for link in (profile.get('links') or [])[:6]:
        lines.append(f"URL:{_vc_escape(link.get('url'))}")
    address = profile.get('address') or profile.get('location')
    if address:
        lines.append(f'ADR;TYPE=WORK:;;{_vc_escape(address)};;;;')
    if profile.get('bio'):
        lines.append(f"NOTE:{_vc_escape(profile['bio'][:500])}")
    if profile.get('birthday_md') and profile.get('birthday'):
        lines.append(f"BDAY:{profile['birthday']}")
    if avatar_bytes and len(avatar_bytes) <= 200_000:
        encoded = base64.b64encode(avatar_bytes).decode('ascii')
        lines.append(f'PHOTO;ENCODING=b;TYPE=JPEG:{encoded}')
    lines.append('END:VCARD')
    return '\r\n'.join(_vc_fold(line) for line in lines) + '\r\n'


# ---------- CV imprimable (noir et blanc) ----------

def _h(value: Any) -> str:
    return escape('' if value is None else str(value), quote=True)


def _period(start: Optional[str], end: Optional[str], current: bool) -> str:
    def fmt(value):
        if not value:
            return ''
        try:
            return datetime.strptime(value[:10], '%Y-%m-%d').strftime('%b %Y')
        except ValueError:
            return value
    left, right = fmt(start), ('Present' if current else fmt(end))
    return f'{left} – {right}'.strip(' –') if (left or right) else ''


def build_cv_html(data: Dict[str, Any], avatar_bytes: Optional[bytes] = None) -> str:
    """Page HTML autonome, noir et blanc, prête à imprimer / enregistrer en PDF."""
    acc, prof = data['account'], data['profile']
    name = acc.get('name') or acc.get('username') or 'Profile'
    photo = ''
    if avatar_bytes:
        photo = ('<img class="photo" alt="" src="data:image/jpeg;base64,'
                 + base64.b64encode(avatar_bytes).decode('ascii') + '">')

    def section(title: str, body: str) -> str:
        return f'<section><h2>{_h(title)}</h2>{body}</section>' if body else ''

    exp_html = ''.join(
        f'<div class="item"><div class="row"><strong>{_h(e["title"])}</strong>'
        f'<span class="muted">{_h(_period(e["start_date"], e["end_date"], e["is_current"]))}</span></div>'
        f'<div>{_h(e["company"])}{(" · " + _h(e["location"])) if e.get("location") else ""}</div>'
        f'<p>{_h(e.get("description") or "")}</p></div>' for e in data['experiences'])
    edu_html = ''.join(
        f'<div class="item"><div class="row"><strong>{_h(e["school"])}</strong>'
        f'<span class="muted">{_h(_period(e["start_date"], e["end_date"], e["is_current"]))}</span></div>'
        f'<div>{_h(" · ".join(x for x in (e.get("degree"), e.get("field_of_study")) if x))}</div>'
        f'<p>{_h(e.get("description") or "")}</p></div>' for e in data['educations'])
    skills_html = ''.join(f'<span class="tag">{_h(s["name"])}</span>' for s in data['skills'])
    cert_html = ''.join(
        f'<div class="item"><strong>{_h(c["name"])}</strong> <span class="muted">{_h(c.get("issuer") or "")}</span></div>'
        for c in data['certifications'])
    lang_html = ''.join(
        f'<span class="tag">{_h(l["language"])} · {_h((l.get("proficiency") or "").replace("_", " "))}</span>'
        for l in data['languages'])
    proj_html = ''.join(
        f'<div class="item"><strong>{_h(p["title"])}</strong>'
        f'{(" · <span class=muted>" + _h(p["url"]) + "</span>") if p.get("url") else ""}'
        f'<p>{_h(p.get("description") or "")}</p></div>' for p in data['portfolio_projects'])
    award_html = ''.join(
        f'<div class="item"><strong>{_h(a["title"])}</strong> <span class="muted">{_h(a.get("issuer") or "")}</span></div>'
        for a in data['awards'])
    links_html = ''.join(
        f'<div>{_h(l.get("label") or l["kind"])}: {_h(l["url"])}</div>' for l in data['links'])

    contact_bits = [x for x in (prof.get('contact_email') or acc.get('email'), prof.get('phone'),
                                prof.get('whatsapp'), prof.get('website'), prof.get('location')) if x]
    return f"""<!DOCTYPE html>
<html lang="en"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>{_h(name)} — Profile</title>
<style>
  body {{ font-family: -apple-system, 'Segoe UI', Inter, Arial, sans-serif; color:#111; background:#fff;
         max-width: 820px; margin: 32px auto; padding: 0 24px; line-height: 1.5; }}
  header {{ display:flex; gap:20px; align-items:center; border-bottom:2px solid #111; padding-bottom:18px; }}
  .photo {{ width:96px; height:96px; border-radius:50%; object-fit:cover; border:2px solid #111; }}
  h1 {{ margin:0; font-size:28px; }} .headline {{ color:#444; margin:2px 0 6px; }}
  h2 {{ font-size:13px; letter-spacing:.12em; text-transform:uppercase; border-bottom:1px solid #111;
        padding-bottom:4px; margin:26px 0 10px; }}
  .muted {{ color:#666; font-size:13px; }} .row {{ display:flex; justify-content:space-between; gap:12px; }}
  .item {{ margin-bottom:12px; }} .item p {{ margin:4px 0 0; white-space:pre-wrap; color:#333; }}
  .tag {{ display:inline-block; border:1px solid #111; padding:2px 10px; margin:0 6px 6px 0; font-size:13px; }}
  @media print {{ body {{ margin: 0; max-width: none; }} }}
</style></head><body>
<header>{photo}<div><h1>{_h(name)}</h1>
<div class="headline">{_h(prof.get('headline') or prof.get('category') or '')}</div>
<div class="muted">{_h(' · '.join(contact_bits))}</div></div></header>
{section('About', f'<p>{_h(prof.get("about") or "")}</p>' if prof.get('about') else '')}
{section('Experience', exp_html)}{section('Education', edu_html)}
{section('Skills', skills_html)}{section('Certifications', cert_html)}
{section('Languages', lang_html)}{section('Projects', proj_html)}
{section('Honors & awards', award_html)}{section('Links', links_html)}
<p class="muted" style="margin-top:36px">Generated by Mindus Forge · {_h(data['export']['generated_at'][:10])}</p>
</body></html>"""


def _image_bytes(user_id: int, kind: str) -> Optional[bytes]:
    if kind == 'avatar':
        return db.session.query(User.avatar_data).filter(User.id == user_id).scalar() or None
    return db.session.query(UserProfile.cover_data).filter(UserProfile.user_id == user_id).scalar() or None


def build_export_zip(user_id: int) -> bytes:
    """Archive ZIP : profile.json + profile.html (CV) + contact.vcf + images + LISEZMOI."""
    data = build_export_dict(user_id)
    avatar = _image_bytes(user_id, 'avatar')
    cover = _image_bytes(user_id, 'cover')

    from profile_handlers import get_public_profile
    own_view = get_public_profile(user_id, user_id) or {}

    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, 'w', zipfile.ZIP_DEFLATED) as archive:
        archive.writestr('profile.json', json.dumps(data, ensure_ascii=False, indent=2))
        archive.writestr('profile.html', build_cv_html(data, avatar))
        archive.writestr('contact.vcf', build_vcard(own_view, avatar))
        if avatar:
            archive.writestr('images/profile-photo.jpg', avatar)
        if cover:
            archive.writestr('images/cover-photo.jpg', cover)
        archive.writestr('README.txt', (
            'Mindus Forge - profile data export\n'
            '==================================\n\n'
            'profile.json  : all your profile data in a machine-readable format\n'
            'profile.html  : printable profile (open it, then Print > Save as PDF)\n'
            'contact.vcf   : your contact card (import it into any address book)\n'
            'images/       : your profile and cover photos\n\n'
            'For your security, access tokens, passwords and API keys are never included.\n'))
    return buffer.getvalue()
