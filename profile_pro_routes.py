"""
profile_pro_routes.py - Routes API du profil avancé (préfixe /api/profile)

Ces routes sont attachées au blueprint existant `profile_bp` par
register_pro_routes(profile_bp), appelé à la fin de profile_routes.py.

Images (affichage IMMÉDIAT après un envoi) :
    GET    /avatar/<user_id>            sert l'avatar (ETag + versionnage ?v=)
    GET    /cover/<user_id>             sert la couverture
    POST   /upload-avatar               envoie un avatar (validé, recadré, compressé)
    POST   /upload-cover                envoie une couverture
    DELETE /avatar  /cover              supprime l'image
    PUT    /cover/position              recadrage vertical de la couverture

Sections : certifications, languages, awards, projects, links
    POST   /section/<section>
    PUT    /section/<section>/<id>
    DELETE /section/<section>/<id>

Abonnés / vues :
    POST   /follow/<user_id>      DELETE /follow/<user_id>
    GET    /follows?kind=followers|following&user_id=
    GET    /views

Export des données :
    GET    /export?format=zip|json|html|vcf   (ses propres données)
    GET    /<user_id>/vcard                   (fiche contact d'un profil visible)
"""

import hashlib
import logging
import re
import time
from datetime import datetime
from functools import wraps

from flask import jsonify, request, session, send_file, Response, redirect

from models import db, User, UserProfile
from profile_pro_handlers import (
    save_avatar, save_cover, remove_image, set_cover_position,
    add_section_item, update_section_item, delete_section_item, SECTIONS,
    follow_user, unfollow_user, list_follows, views_stats,
    build_export_dict, build_export_zip, build_cv_html, build_vcard, _image_bytes,
    MAX_UPLOAD_BYTES,
)

logger = logging.getLogger(__name__)

ALLOWED_IMAGE_MIMES = {'image/jpeg', 'image/png', 'image/gif', 'image/webp'}
_export_last_call = {}          # user_id -> timestamp (anti-abus : 1 export / 10 s)
EXPORT_COOLDOWN_SECONDS = 10


def api_login_required(f):
    """Comme login_required, mais répond en JSON 401 (au lieu d'une redirection HTML)."""
    @wraps(f)
    def wrapper(*args, **kwargs):
        if not session.get('user_id'):
            return jsonify({'success': False, 'error': 'Authentication required'}), 401
        return f(*args, **kwargs)
    return wrapper


def _no_store(response: Response) -> Response:
    response.headers['Cache-Control'] = 'no-store'
    return response


def _safe_filename_part(value: str) -> str:
    return re.sub(r'[^a-zA-Z0-9_-]+', '-', value or 'profile').strip('-')[:40] or 'profile'


def _image_response(data: bytes, mime: str, versioned: bool):
    """
    Réponse image avec ETag (contenu) :
      - URL avec ?v=<version> : cache d'un an (la version change à chaque nouvel envoi)
      - URL sans version      : revalidation à chaque affichage (304 si inchangée)
    Dans les deux cas, une nouvelle image devient visible immédiatement.
    """
    etag = '"' + hashlib.md5(data).hexdigest() + '"'
    candidates = [c.strip().removeprefix('W/') for c in request.headers.get('If-None-Match', '').split(',')]
    if etag in candidates:
        response = Response(status=304)
    else:
        response = Response(data, mimetype=mime if mime in ALLOWED_IMAGE_MIMES else 'application/octet-stream')
    response.headers['ETag'] = etag
    response.headers['X-Content-Type-Options'] = 'nosniff'
    response.headers['Cache-Control'] = (
        'private, max-age=31536000, immutable' if versioned else 'private, no-cache')
    return response


def _default_image(path: str, mimetype: str):
    response = send_file(path, mimetype=mimetype)
    response.headers['Cache-Control'] = 'no-cache'
    return response


def register_pro_routes(bp):
    """Attache toutes les routes du profil avancé au blueprint donné."""

    # ============================================================
    # IMAGES
    # ============================================================

    @bp.route('/avatar/<int:user_id>')
    def get_avatar(user_id):
        """Sert l'avatar depuis la base. Sans avatar : photo OAuth (GitHub...) sinon image par défaut."""
        try:
            row = db.session.query(User.avatar_data, User.avatar_mime_type, User.avatar_url) \
                .filter(User.id == user_id).first()
            if row and row[0]:
                return _image_response(bytes(row[0]), row[1] or 'image/jpeg', bool(request.args.get('v')))
            if row and row[2] and re.match(r'^https?://', row[2]):
                redirect_response = redirect(row[2], code=302)
                redirect_response.headers['Cache-Control'] = 'no-cache'
                return redirect_response
        except Exception as err:
            logger.error(f"❌ get_avatar: {err}")
        return _default_image('static/default-avatar.png', 'image/png')

    @bp.route('/cover/<int:user_id>')
    def get_cover(user_id):
        """Sert la couverture depuis la base, sinon l'image par défaut."""
        try:
            row = db.session.query(UserProfile.cover_data, UserProfile.cover_mime_type) \
                .filter(UserProfile.user_id == user_id).first()
            if row and row[0]:
                return _image_response(bytes(row[0]), row[1] or 'image/jpeg', bool(request.args.get('v')))
        except Exception as err:
            logger.error(f"❌ get_cover: {err}")
        return _default_image('static/default-cover.jpg', 'image/jpeg')

    def _read_upload(kind):
        file = request.files.get('file')
        if not file or not file.filename:
            return None, (jsonify({'success': False, 'error': 'No file provided'}), 400)
        limit = MAX_UPLOAD_BYTES[kind]
        raw = file.read(limit + 1)
        if len(raw) > limit:
            return None, (jsonify({'success': False,
                                   'error': f'File too large. Max {limit // (1024 * 1024)}MB'}), 400)
        return raw, None

    @bp.route('/upload-avatar', methods=['POST'])
    @api_login_required
    def upload_avatar():
        user_id = session.get('user_id')
        raw, error = _read_upload('avatar')
        if error:
            return error
        result = save_avatar(user_id, raw)
        if not result.get('success'):
            return jsonify(result), 400
        session['user_avatar'] = result['avatar_url']
        result['message'] = 'Avatar updated successfully'
        return _no_store(jsonify(result))

    @bp.route('/upload-cover', methods=['POST'])
    @api_login_required
    def upload_cover():
        user_id = session.get('user_id')
        raw, error = _read_upload('cover')
        if error:
            return error
        result = save_cover(user_id, raw)
        if not result.get('success'):
            return jsonify(result), 400
        result['message'] = 'Cover image updated successfully'
        return _no_store(jsonify(result))

    @bp.route('/avatar', methods=['DELETE'])
    @api_login_required
    def delete_avatar():
        result = remove_image(session.get('user_id'), 'avatar')
        if result.get('success'):
            session['user_avatar'] = result['url']
        return _no_store(jsonify(result)), (200 if result.get('success') else 500)

    @bp.route('/cover', methods=['DELETE'])
    @api_login_required
    def delete_cover():
        result = remove_image(session.get('user_id'), 'cover')
        return _no_store(jsonify(result)), (200 if result.get('success') else 500)

    @bp.route('/cover/position', methods=['PUT'])
    @api_login_required
    def update_cover_position():
        data = request.get_json(silent=True) or {}
        result = set_cover_position(session.get('user_id'), data.get('position_y'))
        return jsonify(result), (200 if result.get('success') else 400)

    # ============================================================
    # SECTIONS : certifications, langues, distinctions, projets, liens
    # ============================================================

    @bp.route('/section/<section>', methods=['POST'])
    @api_login_required
    def api_add_section_item(section):
        if section not in SECTIONS:
            return jsonify({'success': False, 'error': 'Unknown section'}), 404
        result = add_section_item(session.get('user_id'), section, request.get_json(silent=True) or {})
        return jsonify(result), (201 if result.get('success') else 400)

    @bp.route('/section/<section>/<int:item_id>', methods=['PUT'])
    @api_login_required
    def api_update_section_item(section, item_id):
        if section not in SECTIONS:
            return jsonify({'success': False, 'error': 'Unknown section'}), 404
        result = update_section_item(session.get('user_id'), section, item_id,
                                     request.get_json(silent=True) or {})
        return jsonify(result), (200 if result.get('success') else 400)

    @bp.route('/section/<section>/<int:item_id>', methods=['DELETE'])
    @api_login_required
    def api_delete_section_item(section, item_id):
        if section not in SECTIONS:
            return jsonify({'success': False, 'error': 'Unknown section'}), 404
        result = delete_section_item(session.get('user_id'), section, item_id)
        return jsonify(result), (200 if result.get('success') else 404)

    # ============================================================
    # ABONNÉS ET VUES
    # ============================================================

    @bp.route('/follow/<int:target_id>', methods=['POST'])
    @api_login_required
    def api_follow(target_id):
        result = follow_user(session.get('user_id'), target_id)
        return jsonify(result), (200 if result.get('success') else 400)

    @bp.route('/follow/<int:target_id>', methods=['DELETE'])
    @api_login_required
    def api_unfollow(target_id):
        result = unfollow_user(session.get('user_id'), target_id)
        return jsonify(result), (200 if result.get('success') else 400)

    @bp.route('/follows', methods=['GET'])
    @api_login_required
    def api_list_follows():
        kind = 'following' if request.args.get('kind') == 'following' else 'followers'
        user_id = request.args.get('user_id', type=int) or session.get('user_id')
        page = request.args.get('page', default=1, type=int)
        return jsonify(list_follows(user_id, kind, limit=50, page=page))

    @bp.route('/views', methods=['GET'])
    @api_login_required
    def api_profile_views():
        return jsonify({'success': True, 'stats': views_stats(session.get('user_id'))})

    # ============================================================
    # EXPORT DES DONNÉES
    # ============================================================

    @bp.route('/export', methods=['GET'])
    @api_login_required
    def api_export_my_data():
        """Télécharge ses propres données de profil (ZIP complet, JSON, CV HTML ou vCard)."""
        user_id = session.get('user_id')
        fmt = (request.args.get('format') or 'zip').lower()
        if fmt not in ('zip', 'json', 'html', 'vcf'):
            return jsonify({'success': False, 'error': 'Invalid format'}), 400

        now = time.time()
        last = _export_last_call.get(user_id, 0)
        if now - last < EXPORT_COOLDOWN_SECONDS:
            return jsonify({'success': False,
                            'error': 'Please wait a few seconds before exporting again'}), 429
        _export_last_call[user_id] = now
        if len(_export_last_call) > 5000:
            _export_last_call.clear()

        try:
            user = User.query.get(user_id)
            stamp = datetime.utcnow().strftime('%Y%m%d')
            base_name = f"mindus-profile-{_safe_filename_part(user.username or user.name)}-{stamp}"

            if fmt == 'zip':
                payload, mime, ext = build_export_zip(user_id), 'application/zip', 'zip'
            elif fmt == 'json':
                import json
                payload = json.dumps(build_export_dict(user_id), ensure_ascii=False, indent=2).encode('utf-8')
                mime, ext = 'application/json; charset=utf-8', 'json'
            elif fmt == 'html':
                payload = build_cv_html(build_export_dict(user_id), _image_bytes(user_id, 'avatar')).encode('utf-8')
                mime, ext = 'text/html; charset=utf-8', 'html'
            else:
                from profile_handlers import get_public_profile
                own = get_public_profile(user_id, user_id) or {}
                payload = build_vcard(own, _image_bytes(user_id, 'avatar')).encode('utf-8')
                mime, ext = 'text/vcard; charset=utf-8', 'vcf'

            response = Response(payload, mimetype=mime.split(';')[0])
            response.headers['Content-Type'] = mime
            response.headers['Content-Disposition'] = f'attachment; filename="{base_name}.{ext}"'
            response.headers['X-Content-Type-Options'] = 'nosniff'
            return _no_store(response)
        except Exception as err:
            logger.error(f"❌ api_export_my_data: {err}")
            import traceback
            traceback.print_exc()
            return jsonify({'success': False, 'error': 'Export failed'}), 500

    @bp.route('/<int:user_id>/vcard', methods=['GET'])
    @api_login_required
    def api_profile_vcard(user_id):
        """Fiche contact d'un profil : uniquement les coordonnées que son propriétaire rend visibles."""
        try:
            from profile_handlers import get_public_profile
            profile = get_public_profile(user_id, session.get('user_id'))
            if not profile:
                return jsonify({'success': False, 'error': 'Profile not found or private'}), 404
            avatar = _image_bytes(user_id, 'avatar')
            payload = build_vcard(profile, avatar).encode('utf-8')
            filename = _safe_filename_part(profile.get('username') or profile.get('name'))
            response = Response(payload, mimetype='text/vcard')
            response.headers['Content-Type'] = 'text/vcard; charset=utf-8'
            response.headers['Content-Disposition'] = f'attachment; filename="{filename}.vcf"'
            response.headers['X-Content-Type-Options'] = 'nosniff'
            return _no_store(response)
        except Exception as err:
            logger.error(f"❌ api_profile_vcard: {err}")
            return jsonify({'success': False, 'error': 'Could not create the contact card'}), 500
