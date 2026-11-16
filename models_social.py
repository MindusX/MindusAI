"""
models_social.py - Modèles pour les profils, compétences, expériences,
formations, recommandations, connexions, messagerie directe et appels
"""

from datetime import datetime
import uuid
from sqlalchemy.orm import deferred
from models_core import db

# Préfixe des messages « évènement d'appel » insérés dans une conversation
CALL_EVENT_PREFIX = '::call::'

# Préfixe des messages « média » (photo / vidéo / message vocal) : le contenu du
# message est ::media::{json} ; le fichier lui-même est dans direct_attachments.
MEDIA_EVENT_PREFIX = '::media::'


class UserProfile(db.Model):
    """Extension du profil utilisateur avec champs publics."""
    __tablename__ = 'user_profiles'
    __table_args__ = {'extend_existing': True}
    
    id = db.Column(db.Integer, primary_key=True)
    user_id = db.Column(db.Integer, db.ForeignKey('users.id', ondelete='CASCADE'), nullable=False, unique=True)
    # Binaire différé : n'est chargé que si on y accède (évite de lire plusieurs Mo à chaque requête)
    cover_data = deferred(db.Column(db.LargeBinary, nullable=True))
    cover_mime_type = db.Column(db.String(50), nullable=True)
    cover_image_url = db.Column(db.Text, nullable=True)
    headline = db.Column(db.String(255), nullable=True)
    is_public = db.Column(db.Boolean, default=True)
    show_email = db.Column(db.Boolean, default=False)
    show_phone = db.Column(db.Boolean, default=False)
    show_status = db.Column(db.Boolean, default=True)
    notify_profile_views = db.Column(db.Boolean, default=False)
    notify_connections = db.Column(db.Boolean, default=True)
    notify_messages = db.Column(db.Boolean, default=True)
    notify_recommendations = db.Column(db.Boolean, default=False)
    connection_privacy = db.Column(db.String(50), default='everyone')
    allow_suggestions = db.Column(db.Boolean, default=True)
    connections_count = db.Column(db.Integer, default=0)
    last_active_at = db.Column(db.DateTime, default=datetime.utcnow)
    created_at = db.Column(db.DateTime, default=datetime.utcnow)
    updated_at = db.Column(db.DateTime, default=datetime.utcnow, onupdate=datetime.utcnow)

    # ---- Profil avancé (style Facebook / LinkedIn) ----
    pronouns = db.Column(db.String(50), nullable=True)
    category = db.Column(db.String(120), nullable=True)          # profession / type de service
    industry = db.Column(db.String(120), nullable=True)          # secteur d'activité
    address = db.Column(db.String(255), nullable=True)
    contact_email = db.Column(db.String(255), nullable=True)     # e-mail affiché sur le profil
    whatsapp = db.Column(db.String(50), nullable=True)
    birthday = db.Column(db.Date, nullable=True)
    show_birthday = db.Column(db.Boolean, default=False)
    open_to_work = db.Column(db.Boolean, default=False)
    open_to_work_titles = db.Column(db.String(255), nullable=True)
    open_to_work_details = db.Column(db.String(255), nullable=True)
    hiring = db.Column(db.Boolean, default=False)
    cover_position_y = db.Column(db.Integer, default=50)         # recadrage vertical (0-100 %)
    # Horodatages des images : servent de numéro de version dans les URLs (?v=...)
    avatar_updated_at = db.Column(db.DateTime, nullable=True)
    cover_updated_at = db.Column(db.DateTime, nullable=True)
    
    user = db.relationship('User', backref='profile', uselist=False)
    
    def to_dict(self):
        return {
            'id': self.id, 'user_id': self.user_id,
            'cover_image_url': self.cover_image_url,
            'cover_data': bool(self.cover_data),
            'headline': self.headline, 'is_public': self.is_public,
            'show_email': self.show_email, 'show_phone': self.show_phone,
            'show_status': self.show_status,
            'notify_profile_views': self.notify_profile_views,
            'notify_connections': self.notify_connections,
            'notify_messages': self.notify_messages,
            'notify_recommendations': self.notify_recommendations,
            'connection_privacy': self.connection_privacy,
            'allow_suggestions': self.allow_suggestions,
            'connections_count': self.connections_count,
            'last_active_at': self.last_active_at.isoformat() if self.last_active_at else None,
            'created_at': self.created_at.isoformat() if self.created_at else None,
            'updated_at': self.updated_at.isoformat() if self.updated_at else None
        }
    
    def __repr__(self):
        return f'<UserProfile user_id={self.user_id}>'


class UserSkill(db.Model):
    """Compétences d'un utilisateur."""
    __tablename__ = 'user_skills'
    __table_args__ = (
        db.UniqueConstraint('user_id', 'skill_name', name='unique_user_skill'),
        db.Index('idx_skills_name', 'skill_name'),
        db.Index('idx_skills_user', 'user_id'),
        {'extend_existing': True}
    )
    
    id = db.Column(db.Integer, primary_key=True)
    user_id = db.Column(db.Integer, db.ForeignKey('users.id', ondelete='CASCADE'), nullable=False)
    skill_name = db.Column(db.String(100), nullable=False)
    endorsements_count = db.Column(db.Integer, default=0)
    created_at = db.Column(db.DateTime, default=datetime.utcnow)
    updated_at = db.Column(db.DateTime, default=datetime.utcnow, onupdate=datetime.utcnow)
    
    def to_dict(self):
        return {
            'id': self.id, 'user_id': self.user_id, 'skill_name': self.skill_name,
            'endorsements_count': self.endorsements_count,
            'created_at': self.created_at.isoformat() if self.created_at else None
        }
    
    def __repr__(self):
        return f'<UserSkill {self.skill_name} (user {self.user_id})>'


class UserExperience(db.Model):
    """Expériences professionnelles d'un utilisateur."""
    __tablename__ = 'user_experiences'
    __table_args__ = (
        db.Index('idx_experiences_user', 'user_id'),
        db.Index('idx_experiences_company', 'company'),
        db.Index('idx_experiences_start_date', 'start_date'),
        {'extend_existing': True}
    )
    
    id = db.Column(db.Integer, primary_key=True)
    user_id = db.Column(db.Integer, db.ForeignKey('users.id', ondelete='CASCADE'), nullable=False)
    company = db.Column(db.String(255), nullable=False)
    title = db.Column(db.String(255), nullable=False)
    company_logo_url = db.Column(db.Text, nullable=True)
    start_date = db.Column(db.Date, nullable=False)
    end_date = db.Column(db.Date, nullable=True)
    description = db.Column(db.Text, nullable=True)
    is_current = db.Column(db.Boolean, default=False)
    location = db.Column(db.String(255), nullable=True)
    employment_type = db.Column(db.String(50), nullable=True)   # full_time, part_time, freelance...
    created_at = db.Column(db.DateTime, default=datetime.utcnow)
    updated_at = db.Column(db.DateTime, default=datetime.utcnow, onupdate=datetime.utcnow)
    
    def to_dict(self):
        return {
            'id': self.id, 'user_id': self.user_id, 'company': self.company,
            'title': self.title, 'company_logo_url': self.company_logo_url,
            'start_date': self.start_date.isoformat() if self.start_date else None,
            'end_date': self.end_date.isoformat() if self.end_date else None,
            'description': self.description, 'is_current': self.is_current,
            'location': self.location, 'employment_type': self.employment_type,
            'created_at': self.created_at.isoformat() if self.created_at else None,
            'updated_at': self.updated_at.isoformat() if self.updated_at else None
        }
    
    def __repr__(self):
        return f'<UserExperience {self.title} at {self.company} (user {self.user_id})>'


class UserEducation(db.Model):
    """Formations d'un utilisateur."""
    __tablename__ = 'user_educations'
    __table_args__ = (
        db.Index('idx_educations_user', 'user_id'),
        db.Index('idx_educations_school', 'school'),
        {'extend_existing': True}
    )
    
    id = db.Column(db.Integer, primary_key=True)
    user_id = db.Column(db.Integer, db.ForeignKey('users.id', ondelete='CASCADE'), nullable=False)
    school = db.Column(db.String(255), nullable=False)
    degree = db.Column(db.String(255), nullable=True)
    field_of_study = db.Column(db.String(255), nullable=True)
    start_date = db.Column(db.Date, nullable=False)
    end_date = db.Column(db.Date, nullable=True)
    description = db.Column(db.Text, nullable=True)
    is_current = db.Column(db.Boolean, default=False)
    created_at = db.Column(db.DateTime, default=datetime.utcnow)
    updated_at = db.Column(db.DateTime, default=datetime.utcnow, onupdate=datetime.utcnow)
    
    def to_dict(self):
        return {
            'id': self.id, 'user_id': self.user_id, 'school': self.school,
            'degree': self.degree, 'field_of_study': self.field_of_study,
            'start_date': self.start_date.isoformat() if self.start_date else None,
            'end_date': self.end_date.isoformat() if self.end_date else None,
            'description': self.description, 'is_current': self.is_current,
            'created_at': self.created_at.isoformat() if self.created_at else None,
            'updated_at': self.updated_at.isoformat() if self.updated_at else None
        }
    
    def __repr__(self):
        return f'<UserEducation {self.degree} at {self.school} (user {self.user_id})>'


class UserRecommendation(db.Model):
    """Recommandations entre utilisateurs."""
    __tablename__ = 'user_recommendations'
    __table_args__ = (
        db.Index('idx_recommendations_from_user', 'from_user_id'),
        db.Index('idx_recommendations_to_user', 'to_user_id'),
        db.Index('idx_recommendations_created', 'created_at'),
        {'extend_existing': True}
    )
    
    id = db.Column(db.Integer, primary_key=True)
    from_user_id = db.Column(db.Integer, db.ForeignKey('users.id', ondelete='CASCADE'), nullable=False)
    to_user_id = db.Column(db.Integer, db.ForeignKey('users.id', ondelete='CASCADE'), nullable=False)
    content = db.Column(db.Text, nullable=False)
    created_at = db.Column(db.DateTime, default=datetime.utcnow)
    updated_at = db.Column(db.DateTime, default=datetime.utcnow, onupdate=datetime.utcnow)
    
    def to_dict(self, current_user_id=None):
        from models_core import User
        from_user = User.query.get(self.from_user_id)
        to_user = User.query.get(self.to_user_id)
        return {
            'id': self.id,
            'from_user': {'id': from_user.id, 'name': from_user.name,
                         'username': from_user.username,
                         'avatar_url': from_user.avatar_url} if from_user else None,
            'to_user': {'id': to_user.id, 'name': to_user.name,
                       'username': to_user.username,
                       'avatar_url': to_user.avatar_url} if to_user else None,
            'content': self.content,
            'created_at': self.created_at.isoformat() if self.created_at else None,
            'updated_at': self.updated_at.isoformat() if self.updated_at else None,
            'is_from_current_user': self.from_user_id == current_user_id if current_user_id else False
        }
    
    def __repr__(self):
        return f'<UserRecommendation {self.from_user_id} -> {self.to_user_id}>'


class UserConnection(db.Model):
    """Connexions (réseau) entre utilisateurs."""
    __tablename__ = 'user_connections'
    __table_args__ = (
        db.UniqueConstraint('user_id', 'connected_user_id', name='unique_connection'),
        db.Index('idx_connections_user', 'user_id'),
        db.Index('idx_connections_connected', 'connected_user_id'),
        db.Index('idx_connections_status', 'status'),
        {'extend_existing': True}
    )
    
    id = db.Column(db.Integer, primary_key=True)
    user_id = db.Column(db.Integer, db.ForeignKey('users.id', ondelete='CASCADE'), nullable=False)
    connected_user_id = db.Column(db.Integer, db.ForeignKey('users.id', ondelete='CASCADE'), nullable=False)
    status = db.Column(db.String(50), default='pending')
    created_at = db.Column(db.DateTime, default=datetime.utcnow)
    accepted_at = db.Column(db.DateTime, nullable=True)
    updated_at = db.Column(db.DateTime, default=datetime.utcnow, onupdate=datetime.utcnow)
    
    def to_dict(self, current_user_id=None):
        from models_core import User
        other_user = User.query.get(self.connected_user_id) if current_user_id == self.user_id else User.query.get(self.user_id)
        return {
            'id': self.id, 'user_id': self.user_id,
            'connected_user_id': self.connected_user_id, 'status': self.status,
            'other_user': {'id': other_user.id, 'name': other_user.name,
                          'username': other_user.username,
                          'avatar_url': other_user.avatar_url} if other_user else None,
            'created_at': self.created_at.isoformat() if self.created_at else None,
            'accepted_at': self.accepted_at.isoformat() if self.accepted_at else None,
            'updated_at': self.updated_at.isoformat() if self.updated_at else None,
            'is_connected_to_current': self.connected_user_id == current_user_id if current_user_id else False
        }
    
    def __repr__(self):
        return f'<UserConnection {self.user_id} <-> {self.connected_user_id} ({self.status})>'


class DirectConversation(db.Model):
    """Table représentant une conversation de messagerie directe."""
    __tablename__ = 'direct_conversations'
    __table_args__ = (
        db.Index('idx_dm_conversation_participants', 'participant1_id', 'participant2_id', unique=True),
        db.Index('idx_dm_conversation_updated', 'updated_at'),
        {'extend_existing': True}
    )

    id = db.Column(db.Integer, primary_key=True)
    conversation_uuid = db.Column(db.String(36), unique=True, nullable=False, default=lambda: str(uuid.uuid4()))
    participant1_id = db.Column(db.Integer, db.ForeignKey('users.id', ondelete='CASCADE'), nullable=False)
    participant2_id = db.Column(db.Integer, db.ForeignKey('users.id', ondelete='CASCADE'), nullable=False)
    last_message_preview = db.Column(db.String(255), nullable=True)
    last_message_at = db.Column(db.DateTime, nullable=True)
    created_at = db.Column(db.DateTime, nullable=False, default=datetime.utcnow)
    updated_at = db.Column(db.DateTime, nullable=False, default=datetime.utcnow, onupdate=datetime.utcnow)
    participant1_last_read_at = db.Column(db.DateTime, nullable=True)
    participant2_last_read_at = db.Column(db.DateTime, nullable=True)
    participant1_deleted = db.Column(db.Boolean, default=False)
    participant2_deleted = db.Column(db.Boolean, default=False)

    messages = db.relationship('DirectMessage', backref='conversation', lazy='dynamic',
                              cascade='all, delete-orphan', order_by='DirectMessage.created_at')

    def get_other_participant(self, user_id):
        return self.participant2_id if self.participant1_id == user_id else self.participant1_id

    def is_participant(self, user_id):
        return self.participant1_id == user_id or self.participant2_id == user_id

    def get_participant_ids(self):
        return [self.participant1_id, self.participant2_id]

    def to_dict(self, current_user_id=None):
        from models_core import User
        other_id = self.get_other_participant(current_user_id) if current_user_id else self.participant2_id
        other_user = User.query.get(other_id)
        if current_user_id == self.participant1_id:
            last_read_at = self.participant1_last_read_at
            deleted = self.participant1_deleted
        else:
            last_read_at = self.participant2_last_read_at
            deleted = self.participant2_deleted
        return {
            'id': self.id, 'uuid': self.conversation_uuid,
            'other_user': {'id': other_user.id, 'name': other_user.name,
                          'username': other_user.username,
                          'avatar_url': other_user.avatar_url} if other_user else None,
            'last_message_preview': self.last_message_preview,
            'last_message_at': self.last_message_at.isoformat() if self.last_message_at else None,
            'updated_at': self.updated_at.isoformat() if self.updated_at else None,
            'created_at': self.created_at.isoformat() if self.created_at else None,
            'last_read_at': last_read_at.isoformat() if last_read_at else None,
            'deleted': deleted,
            'unread_count': self.get_unread_count(current_user_id) if current_user_id else 0
        }

    def get_unread_count(self, user_id):
        last_read = self.participant1_last_read_at if user_id == self.participant1_id else self.participant2_last_read_at
        query = self.messages.filter(DirectMessage.sender_id != user_id)
        # Les évènements d'appel (préfixe ::call::) ne comptent comme "non lus"
        # que s'il s'agit d'un appel manqué.
        query = query.filter(db.or_(
            ~DirectMessage.content.startswith(CALL_EVENT_PREFIX),
            DirectMessage.content.contains('"o": "missed"')
        ))
        if last_read:
            query = query.filter(DirectMessage.created_at > last_read)
        return query.count()

    def mark_as_read(self, user_id):
        now = datetime.utcnow()
        if user_id == self.participant1_id:
            self.participant1_last_read_at = now
        else:
            self.participant2_last_read_at = now
        db.session.commit()

    def __repr__(self):
        return f'<DirectConversation {self.id}: {self.participant1_id} <-> {self.participant2_id}>'


class DirectMessage(db.Model):
    """Table représentant un message individuel dans une conversation directe."""
    __tablename__ = 'direct_messages'
    __table_args__ = (
        db.Index('idx_dm_conversation', 'conversation_id'),
        db.Index('idx_dm_sender', 'sender_id'),
        db.Index('idx_dm_created', 'created_at'),
        {'extend_existing': True}
    )

    id = db.Column(db.Integer, primary_key=True)
    conversation_id = db.Column(db.Integer, db.ForeignKey('direct_conversations.id', ondelete='CASCADE'), nullable=False)
    sender_id = db.Column(db.Integer, db.ForeignKey('users.id', ondelete='CASCADE'), nullable=False)
    content = db.Column(db.Text, nullable=False)
    created_at = db.Column(db.DateTime, nullable=False, default=datetime.utcnow)

    def to_dict(self, current_user_id=None):
        return {
            'id': self.id, 'sender_id': self.sender_id,
            'conversation_id': self.conversation_id, 'content': self.content,
            'created_at': self.created_at.isoformat() if self.created_at else None,
            'is_self': self.sender_id == current_user_id if current_user_id else False
        }

    def __repr__(self):
        return f'<DirectMessage {self.id}: {self.sender_id} -> conv {self.conversation_id}>'


class DirectAttachment(db.Model):
    """
    Fichier joint à un message direct : photo, vidéo ou message vocal.

    Le fichier est stocké en base (comme les images de couverture de profil) :
    cela fonctionne sur les hébergeurs à disque éphémère (Render, Railway, Heroku…)
    et la base Neon/PostgreSQL. Les colonnes binaires sont « deferred » : elles ne
    sont jamais chargées lors d'une simple lecture de la liste des messages.
    """
    __tablename__ = 'direct_attachments'
    __table_args__ = (
        db.Index('idx_dattach_conversation', 'conversation_id'),
        db.Index('idx_dattach_uploader', 'uploader_id', 'created_at'),
        {'extend_existing': True}
    )

    id = db.Column(db.Integer, primary_key=True)
    message_id = db.Column(db.Integer, db.ForeignKey('direct_messages.id', ondelete='CASCADE'), nullable=True, unique=True)
    conversation_id = db.Column(db.Integer, db.ForeignKey('direct_conversations.id', ondelete='CASCADE'), nullable=False)
    uploader_id = db.Column(db.Integer, db.ForeignKey('users.id', ondelete='CASCADE'), nullable=False)
    kind = db.Column(db.String(10), nullable=False)          # image | video | voice
    mime_type = db.Column(db.String(100), nullable=False)
    size_bytes = db.Column(db.Integer, nullable=False, default=0)
    filename = db.Column(db.String(255), nullable=True)
    width = db.Column(db.Integer, nullable=True)
    height = db.Column(db.Integer, nullable=True)
    duration_ms = db.Column(db.Integer, nullable=True)
    data = deferred(db.Column(db.LargeBinary, nullable=False))
    thumb_data = deferred(db.Column(db.LargeBinary, nullable=True))
    thumb_mime = db.Column(db.String(50), nullable=True)
    created_at = db.Column(db.DateTime, nullable=False, default=datetime.utcnow)

    def __repr__(self):
        return f'<DirectAttachment {self.id}: {self.kind} {self.size_bytes}B conv {self.conversation_id}>'


class CallSession(db.Model):
    """Table représentant une session d'appel audio/vidéo."""
    __tablename__ = 'call_sessions'
    __table_args__ = (
        db.Index('idx_call_session_uuid', 'session_uuid'),
        db.Index('idx_call_caller', 'caller_id'),
        db.Index('idx_call_callee', 'callee_id'),
        db.Index('idx_call_status', 'status'),
        db.Index('idx_call_created', 'created_at'),
        {'extend_existing': True}
    )

    id = db.Column(db.Integer, primary_key=True)
    session_uuid = db.Column(db.String(36), unique=True, nullable=False, default=lambda: str(uuid.uuid4()))
    caller_id = db.Column(db.Integer, db.ForeignKey('users.id', ondelete='CASCADE'), nullable=False)
    callee_id = db.Column(db.Integer, db.ForeignKey('users.id', ondelete='CASCADE'), nullable=False)
    status = db.Column(db.String(20), default='ringing')
    call_type = db.Column(db.String(20), default='video')
    room_name = db.Column(db.String(255), nullable=True)
    started_at = db.Column(db.DateTime, nullable=True)
    ended_at = db.Column(db.DateTime, nullable=True)
    duration_seconds = db.Column(db.Integer, default=0)
    created_at = db.Column(db.DateTime, default=datetime.utcnow)
    updated_at = db.Column(db.DateTime, default=datetime.utcnow, onupdate=datetime.utcnow)

    def to_dict(self, current_user_id=None):
        from models_core import User
        other_id = self.callee_id if current_user_id == self.caller_id else self.caller_id
        other_user = User.query.get(other_id)
        duration = self.duration_seconds
        if self.status == 'active' and self.started_at:
            duration = int((datetime.utcnow() - self.started_at).total_seconds())
        return {
            'id': self.id, 'uuid': self.session_uuid,
            'caller_id': self.caller_id, 'callee_id': self.callee_id,
            'status': self.status, 'call_type': self.call_type,
            'room_name': self.room_name,
            'started_at': self.started_at.isoformat() if self.started_at else None,
            'ended_at': self.ended_at.isoformat() if self.ended_at else None,
            'duration_seconds': duration,
            'created_at': self.created_at.isoformat() if self.created_at else None,
            'updated_at': self.updated_at.isoformat() if self.updated_at else None,
            'other_user': {'id': other_user.id, 'name': other_user.name,
                          'username': other_user.username,
                          'avatar_url': other_user.avatar_url} if other_user else None,
            'is_caller': current_user_id == self.caller_id if current_user_id else False
        }

    def is_participant(self, user_id):
        return self.caller_id == user_id or self.callee_id == user_id

    def get_other_participant(self, user_id):
        return self.callee_id if self.caller_id == user_id else self.caller_id

    def __repr__(self):
        return f'<CallSession {self.id}: {self.caller_id} -> {self.callee_id} ({self.status})>'


class CallSignal(db.Model):
    """
    Message de signalisation WebRTC (offre SDP, réponse SDP, candidats ICE,
    état des médias) échangé entre les deux participants d'un appel.

    La signalisation passe par la plateforme elle-même (API Flask + base de
    données) : aucun serveur WebSocket externe n'est nécessaire, et cela
    fonctionne avec plusieurs workers Gunicorn.
    """
    __tablename__ = 'call_signals'
    __table_args__ = (
        db.Index('idx_call_signal_lookup', 'call_uuid', 'receiver_id', 'id'),
        db.Index('idx_call_signal_created', 'created_at'),
        {'extend_existing': True}
    )

    id = db.Column(db.Integer, primary_key=True)
    call_uuid = db.Column(db.String(36), nullable=False)
    sender_id = db.Column(db.Integer, db.ForeignKey('users.id', ondelete='CASCADE'), nullable=False)
    receiver_id = db.Column(db.Integer, db.ForeignKey('users.id', ondelete='CASCADE'), nullable=False)
    kind = db.Column(db.String(20), nullable=False)  # offer | answer | candidate | media
    payload = db.Column(db.Text, nullable=False)     # JSON sérialisé
    created_at = db.Column(db.DateTime, default=datetime.utcnow)

    def to_dict(self):
        import json
        try:
            payload = json.loads(self.payload)
        except Exception:
            payload = None
        return {
            'id': self.id,
            'kind': self.kind,
            'sender_id': self.sender_id,
            'payload': payload,
        }

    def __repr__(self):
        return f'<CallSignal {self.id}: {self.kind} {self.sender_id}->{self.receiver_id} ({self.call_uuid})>'
