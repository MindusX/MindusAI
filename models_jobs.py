"""
models_jobs.py - Modèles pour les offres d'emploi et candidatures
✅ CORRECTION MAJEURE : Ajout des colonnes admin_status, validation_notes,
                       validated_at, validated_by + relation validator avec foreign_keys
🆕 NOUVEAU : Ajout du modèle JobMedia pour les médias (images, vidéos, bannières)
🆕 NOUVEAU : Ajout des colonnes de branding/personnalisation pour le mini-site
🆕🆕🆕 NOUVEAU : JobSiteTemplate, JobSitePreset, JobApplicationFile
🆕🆕🆕 NOUVEAU : 11 champs pour le formulaire de candidature enrichi
🆕🆕🆕🆕 NOUVEAU : 4 colonnes de streaming pour la génération temps réel
                    (stream_buffer, stream_progress, chunk_count, stream_started_at)
"""

from datetime import datetime
from models_core import db


class JobOffer(db.Model):
    """
    Table représentant une offre d'emploi.
    ✅ CORRIGÉ : Ajout des colonnes admin + relation validator avec foreign_keys explicite.
    🆕 AJOUT : Colonnes de branding + sections riches pour mini-site.
    🆕🆕🆕 AJOUT : Champs pour AI Site Generator + formulaire de candidature enrichi.
    """
    __tablename__ = 'job_offers'
    __table_args__ = (
        db.Index('idx_job_title', 'title'),
        db.Index('idx_job_location', 'location'),
        db.Index('idx_job_company', 'company_name'),
        db.Index('idx_job_is_active', 'is_active'),
        db.Index('idx_job_created_at', 'created_at'),
        db.Index('idx_job_user', 'user_id'),
        db.Index('idx_job_admin_status', 'admin_status'),
        db.Index('idx_job_ai_site_enabled', 'ai_site_enabled'),
        {'extend_existing': True}
    )

    id = db.Column(db.Integer, primary_key=True)
    user_id = db.Column(db.Integer, db.ForeignKey('users.id', ondelete='CASCADE'), nullable=False)
    title = db.Column(db.String(255), nullable=False)
    company_name = db.Column(db.String(255), nullable=False)
    company_logo_url = db.Column(db.Text, nullable=True)
    location = db.Column(db.String(255), nullable=False)
    work_model = db.Column(db.String(50), nullable=False, default='On-site')
    job_type = db.Column(db.String(50), nullable=False, default='Full-time')
    description = db.Column(db.Text, nullable=False)
    responsibilities = db.Column(db.JSON, nullable=True)
    requirements = db.Column(db.JSON, nullable=True)
    benefits = db.Column(db.JSON, nullable=True)
    salary_min = db.Column(db.Numeric(10, 2), nullable=True)
    salary_max = db.Column(db.Numeric(10, 2), nullable=True)
    salary_currency = db.Column(db.String(10), default='USD')
    salary_visible = db.Column(db.Boolean, default=True)
    is_active = db.Column(db.Boolean, default=True)
    is_premium = db.Column(db.Boolean, default=False)
    views_count = db.Column(db.Integer, default=0)
    applications_count = db.Column(db.Integer, default=0)

    # ============================================================
    # 🆕 COLONNES DE VALIDATION ADMIN
    # ============================================================
    admin_status = db.Column(db.String(20), default='pending')
    validation_notes = db.Column(db.Text, nullable=True)
    validated_at = db.Column(db.DateTime, nullable=True)
    validated_by = db.Column(db.Integer, db.ForeignKey('users.id', ondelete='SET NULL'), nullable=True)

    # ============================================================
    # 🆕🆕🆕 NOUVELLES COLONNES : BRANDING & MINI-SITE
    # ============================================================
    brand_color = db.Column(db.String(20), default='#0a66c2')
    brand_secondary_color = db.Column(db.String(20), default='#f3f4f6')
    company_tagline = db.Column(db.String(255), nullable=True)
    company_website = db.Column(db.String(255), nullable=True)
    company_size = db.Column(db.String(50), nullable=True)
    company_founded = db.Column(db.Integer, nullable=True)
    company_industry = db.Column(db.String(100), nullable=True)

    about_company = db.Column(db.Text, nullable=True)
    team_members = db.Column(db.JSON, nullable=True)
    culture_values = db.Column(db.JSON, nullable=True)
    faq = db.Column(db.JSON, nullable=True)
    video_url = db.Column(db.Text, nullable=True)

    show_company_info = db.Column(db.Boolean, default=True)
    show_team = db.Column(db.Boolean, default=False)
    show_gallery = db.Column(db.Boolean, default=False)
    show_video = db.Column(db.Boolean, default=False)
    show_faq = db.Column(db.Boolean, default=False)

    custom_css = db.Column(db.Text, nullable=True)

    # ============================================================
    # 🆕🆕🆕 NOUVELLES COLONNES : AI SITE GENERATOR
    # ============================================================
    ai_site_template_id = db.Column(
        db.Integer,
        db.ForeignKey('job_site_templates.id', ondelete='SET NULL'),
        nullable=True
    )
    ai_site_enabled = db.Column(db.Boolean, nullable=False, default=False)
    ai_site_preset = db.Column(db.String(50), nullable=True)  # ex: 'modern-dark'

    # ============================================================
    # 🆕🆕🆕 NOUVELLES COLONNES : FORMULAIRE DE CANDIDATURE ENRICHI
    # ============================================================
    require_cv = db.Column(db.Boolean, nullable=False, default=False)
    require_cover_letter = db.Column(db.Boolean, nullable=False, default=False)
    require_portfolio = db.Column(db.Boolean, nullable=False, default=False)
    require_linkedin = db.Column(db.Boolean, nullable=False, default=False)
    require_github = db.Column(db.Boolean, nullable=False, default=False)
    custom_questions = db.Column(db.JSON, nullable=True)  # [{question, type, required}]
    accepted_file_types = db.Column(db.JSON, nullable=True)  # ['pdf', 'docx', ...]
    max_file_size_mb = db.Column(db.Integer, nullable=False, default=5)

    created_at = db.Column(db.DateTime, default=datetime.utcnow)
    updated_at = db.Column(db.DateTime, default=datetime.utcnow, onupdate=datetime.utcnow)
    expiry_date = db.Column(db.DateTime, nullable=True)

    # Relations
    applications = db.relationship(
        'JobApplication',
        backref='job_offer',
        lazy='dynamic',
        cascade='all, delete-orphan'
    )
    media = db.relationship(
        'JobMedia',
        backref='job_offer',
        lazy='dynamic',
        cascade='all, delete-orphan',
        order_by='JobMedia.display_order'
    )
    # ⚠️ CRUCIAL : foreign_keys explicite pour éviter le conflit avec 'creator' (User.job_offers)
    validator = db.relationship('User', foreign_keys=[validated_by])
    # 🆕 Relation vers le template AI Site
    ai_site_template = db.relationship('JobSiteTemplate', foreign_keys=[ai_site_template_id])

    def to_dict(self, current_user_id=None):
        from models_core import User
        creator = User.query.get(self.user_id)
        applications_count = self.applications.count()
        has_applied = False
        if current_user_id:
            has_applied = self.applications.filter_by(user_id=current_user_id).first() is not None
        return {
            'id': self.id, 'user_id': self.user_id,
            'title': self.title, 'company_name': self.company_name,
            'company_logo_url': self.company_logo_url, 'location': self.location,
            'work_model': self.work_model, 'job_type': self.job_type,
            'description': self.description,
            'responsibilities': self.responsibilities or [],
            'requirements': self.requirements or [],
            'benefits': self.benefits or [],
            'salary_min': str(self.salary_min) if self.salary_min is not None else None,
            'salary_max': str(self.salary_max) if self.salary_max is not None else None,
            'salary_currency': self.salary_currency, 'salary_visible': self.salary_visible,
            'is_active': self.is_active, 'is_premium': self.is_premium,
            'views_count': self.views_count, 'applications_count': applications_count,
            'admin_status': self.admin_status or 'pending',
            'validation_notes': self.validation_notes,
            'validated_at': self.validated_at.isoformat() if self.validated_at else None,
            'validated_by': self.validated_by,
            # Branding
            'brand_color': self.brand_color or '#0a66c2',
            'brand_secondary_color': self.brand_secondary_color or '#f3f4f6',
            'company_tagline': self.company_tagline,
            'company_website': self.company_website,
            'company_size': self.company_size,
            'company_founded': self.company_founded,
            'company_industry': self.company_industry,
            'about_company': self.about_company,
            'team_members': self.team_members or [],
            'culture_values': self.culture_values or [],
            'faq': self.faq or [],
            'video_url': self.video_url,
            'show_company_info': self.show_company_info if self.show_company_info is not None else True,
            'show_team': self.show_team or False,
            'show_gallery': self.show_gallery or False,
            'show_video': self.show_video or False,
            'show_faq': self.show_faq or False,
            'custom_css': self.custom_css,
            # 🆕 AI Site Generator
            'ai_site_template_id': self.ai_site_template_id,
            'ai_site_enabled': self.ai_site_enabled or False,
            'ai_site_preset': self.ai_site_preset,
            # 🆕 Formulaire de candidature enrichi
            'require_cv': self.require_cv or False,
            'require_cover_letter': self.require_cover_letter or False,
            'require_portfolio': self.require_portfolio or False,
            'require_linkedin': self.require_linkedin or False,
            'require_github': self.require_github or False,
            'custom_questions': self.custom_questions or [],
            'accepted_file_types': self.accepted_file_types or ['pdf', 'docx'],
            'max_file_size_mb': self.max_file_size_mb or 5,
            # Meta
            'created_at': self.created_at.isoformat() if self.created_at else None,
            'updated_at': self.updated_at.isoformat() if self.updated_at else None,
            'expiry_date': self.expiry_date.isoformat() if self.expiry_date else None,
            'is_expired': self.expiry_date and datetime.utcnow() > self.expiry_date,
            'is_owner': current_user_id == self.user_id if current_user_id else False,
            'has_applied': has_applied,
            'creator': {'id': creator.id, 'name': creator.name,
                       'username': creator.username,
                       'avatar_url': creator.avatar_url} if creator else None
        }

    def to_full_dict(self, current_user_id=None):
        """🆕 Retourne TOUTES les données du job + médias + template AI (pour le mini-site)."""
        data = self.to_dict(current_user_id)
        data['media'] = [m.to_dict() for m in self.media.all()]
        # 🆕 Ajouter le template AI s'il existe
        if self.ai_site_template:
            data['ai_site_template'] = self.ai_site_template.to_dict(include_code=True)
        else:
            data['ai_site_template'] = None
        return data

    def increment_views(self):
        self.views_count += 1
        db.session.commit()

    def increment_applications(self):
        self.applications_count += 1
        db.session.commit()

    def __repr__(self):
        return f'<JobOffer {self.id}: {self.title} at {self.company_name} (admin_status={self.admin_status})>'


class JobApplication(db.Model):
    """Table représentant une candidature à une offre d'emploi."""
    __tablename__ = 'job_applications'
    __table_args__ = (
        db.Index('idx_application_job', 'job_offer_id'),
        db.Index('idx_application_user', 'user_id'),
        db.Index('idx_application_status', 'status'),
        db.Index('idx_application_applied_at', 'applied_at'),
        db.UniqueConstraint('user_id', 'job_offer_id', name='unique_user_job_application'),
        {'extend_existing': True}
    )

    id = db.Column(db.Integer, primary_key=True)
    job_offer_id = db.Column(db.Integer, db.ForeignKey('job_offers.id', ondelete='CASCADE'), nullable=False)
    user_id = db.Column(db.Integer, db.ForeignKey('users.id', ondelete='CASCADE'), nullable=False)
    cover_letter = db.Column(db.Text, nullable=True)
    status = db.Column(db.String(50), default='pending')
    recruiter_notes = db.Column(db.Text, nullable=True)
    applied_at = db.Column(db.DateTime, default=datetime.utcnow)
    updated_at = db.Column(db.DateTime, default=datetime.utcnow, onupdate=datetime.utcnow)

    # 🆕🆕🆕 NOUVELLES COLONNES : RÉPONSES AUX QUESTIONS CUSTOM
    custom_answers = db.Column(db.JSON, nullable=True)  # [{question_id, answer}]
    ai_global_score = db.Column(db.Integer, nullable=True)  # Score global IA (0-100)
    ai_global_summary = db.Column(db.Text, nullable=True)   # Résumé IA global

    # 🆕 Relation vers les fichiers uploadés (CV, portfolio, etc.)
    files = db.relationship(
        'JobApplicationFile',
        backref='application',
        lazy='dynamic',
        cascade='all, delete-orphan'
    )

    def to_dict(self, current_user_id=None):
        from models_core import User
        candidate = User.query.get(self.user_id)
        job_offer = JobOffer.query.get(self.job_offer_id)
        is_recruiter = current_user_id and job_offer and job_offer.user_id == current_user_id
        return {
            'id': self.id, 'job_offer_id': self.job_offer_id,
            'user_id': self.user_id, 'cover_letter': self.cover_letter,
            'status': self.status,
            'recruiter_notes': self.recruiter_notes if is_recruiter else None,
            'applied_at': self.applied_at.isoformat() if self.applied_at else None,
            'updated_at': self.updated_at.isoformat() if self.updated_at else None,
            'is_recruiter': is_recruiter,
            'is_owner': current_user_id == self.user_id if current_user_id else False,
            # 🆕 Données AI
            'custom_answers': self.custom_answers or [],
            'ai_global_score': self.ai_global_score,
            'ai_global_summary': self.ai_global_summary,
            'files_count': self.files.count(),
            'candidate': {'id': candidate.id, 'name': candidate.name,
                         'username': candidate.username,
                         'avatar_url': candidate.avatar_url,
                         'email': candidate.custom_email or candidate.email} if candidate else None,
            'job_offer': {'id': job_offer.id, 'title': job_offer.title,
                         'company_name': job_offer.company_name} if job_offer else None
        }

    def update_status(self, new_status, recruiter_notes=None):
        allowed = ['pending', 'reviewed', 'shortlisted', 'rejected', 'hired']
        if new_status not in allowed:
            return False
        self.status = new_status
        if recruiter_notes is not None:
            self.recruiter_notes = recruiter_notes
        self.updated_at = datetime.utcnow()
        db.session.commit()
        return True

    def __repr__(self):
        return f'<JobApplication {self.id}: user {self.user_id} -> job {self.job_offer_id} ({self.status})>'


# ============================================================
# 🆕🆕🆕 NOUVEAU MODÈLE : JobMedia
# ============================================================
class JobMedia(db.Model):
    """
    🆕 Table pour les médias attachés à une offre d'emploi.
    Permet d'uploader des images (logo, cover, galerie) et des vidéos.
    
    Types supportés:
        - 'logo'    : Logo de l'entreprise (1 seul)
        - 'cover'   : Image de bannière hero (1 seul)
        - 'gallery' : Images de galerie (plusieurs)
        - 'team'    : Photos des membres d'équipe (plusieurs)
        - 'video'   : Vidéo de présentation (1 seul)
    """
    __tablename__ = 'job_media'
    __table_args__ = (
        db.Index('idx_job_media_job', 'job_offer_id'),
        db.Index('idx_job_media_type', 'media_type'),
        db.Index('idx_job_media_order', 'display_order'),
        {'extend_existing': True}
    )

    id = db.Column(db.Integer, primary_key=True)
    job_offer_id = db.Column(
        db.Integer,
        db.ForeignKey('job_offers.id', ondelete='CASCADE'),
        nullable=False
    )

    media_type = db.Column(db.String(50), nullable=False)

    image_data = db.Column(db.LargeBinary, nullable=True)
    image_mime_type = db.Column(db.String(50), nullable=True)
    external_url = db.Column(db.Text, nullable=True)

    caption = db.Column(db.String(255), nullable=True)
    alt_text = db.Column(db.String(255), nullable=True)
    display_order = db.Column(db.Integer, default=0)

    video_url = db.Column(db.Text, nullable=True)
    video_thumbnail_url = db.Column(db.Text, nullable=True)

    file_size = db.Column(db.Integer, nullable=True)

    created_at = db.Column(db.DateTime, default=datetime.utcnow)

    def to_dict(self, include_data=False):
        result = {
            'id': self.id,
            'job_offer_id': self.job_offer_id,
            'media_type': self.media_type,
            'external_url': self.external_url,
            'caption': self.caption,
            'alt_text': self.alt_text,
            'display_order': self.display_order,
            'video_url': self.video_url,
            'video_thumbnail_url': self.video_thumbnail_url,
            'file_size': self.file_size,
            'has_image_data': bool(self.image_data),
            'image_url': f'/api/jobs/media/{self.id}' if self.image_data else self.external_url,
            'created_at': self.created_at.isoformat() if self.created_at else None
        }
        if include_data and self.image_data:
            import base64
            result['image_data_base64'] = base64.b64encode(self.image_data).decode('utf-8')
            result['image_mime_type'] = self.image_mime_type
        return result

    def __repr__(self):
        return f'<JobMedia {self.id}: {self.media_type} for job {self.job_offer_id}>'


# ============================================================
# 🆕🆕🆕 NOUVEAU MODÈLE : JobSiteTemplate
# ============================================================
class JobSiteTemplate(db.Model):
    """
    🆕 Table pour les mini-sites générés par IA.
    Chaque génération crée une nouvelle version (parent_template_id pour l'historique).
    
    Format généré :
        - generated_html  : HTML complet (doit contenir les sections obligatoires)
        - generated_css   : CSS custom
        - generated_config: JSON avec métadonnées (couleurs, fonts, layout)
    
    🆕🆕🆕🆕 NOUVEAU : 4 colonnes de streaming pour la génération temps réel :
        - stream_buffer        : HTML/CSS partiel accumulé en cours de génération
        - stream_progress      : Progression 0-100
        - chunk_count          : Nombre de chunks reçus
        - stream_started_at    : Timestamp de début de génération
    """
    __tablename__ = 'job_site_templates'
    __table_args__ = (
        db.Index('idx_site_template_job', 'job_offer_id'),
        db.Index('idx_site_template_user', 'user_id'),
        db.Index('idx_site_template_status', 'generation_status'),
        db.Index('idx_site_template_created', 'created_at'),
        db.Index('idx_site_template_parent', 'parent_template_id'),
        {'extend_existing': True}
    )

    id = db.Column(db.Integer, primary_key=True)
    job_offer_id = db.Column(
        db.Integer,
        db.ForeignKey('job_offers.id', ondelete='CASCADE'),
        nullable=False
    )
    user_id = db.Column(
        db.Integer,
        db.ForeignKey('users.id', ondelete='CASCADE'),
        nullable=False
    )

    # Prompt original du recruteur
    user_prompt = db.Column(db.Text, nullable=True)

    # Code généré
    generated_html = db.Column(db.Text, nullable=True)
    generated_css = db.Column(db.Text, nullable=True)
    generated_config = db.Column(db.JSON, nullable=True)  # JSON avec couleurs, fonts, layout

    # Statut de génération
    generation_status = db.Column(db.String(50), nullable=False, default='pending')
    # 'pending' | 'generating' | 'completed' | 'failed'

    generation_level = db.Column(db.String(20), nullable=False, default='fast')
    # 'fast' | 'pro' | 'advanced'

    # Métadonnées IA
    ai_model_used = db.Column(db.String(100), nullable=True)
    tokens_consumed = db.Column(db.Integer, nullable=True)
    generation_time_ms = db.Column(db.Integer, nullable=True)
    error_message = db.Column(db.Text, nullable=True)

    # Historique et personnalisation
    is_customized = db.Column(db.Boolean, nullable=False, default=False)
    customization_count = db.Column(db.Integer, nullable=False, default=0)
    version = db.Column(db.Integer, nullable=False, default=1)
    parent_template_id = db.Column(
        db.Integer,
        db.ForeignKey('job_site_templates.id', ondelete='SET NULL'),
        nullable=True
    )

    # Feedback utilisateur (👍/👎)
    user_rating = db.Column(db.Integer, nullable=True)  # 1 (👍) ou -1 (👎)

    # ============================================================
    # 🆕🆕🆕🆕 NOUVELLES COLONNES : STREAMING TEMPS RÉEL
    # ============================================================
    stream_buffer = db.Column(db.Text, nullable=True, default='')
    # Contient le HTML/CSS partiel accumulé pendant la génération.
    # Mis à jour par le worker thread toutes les ~500ms pour le polling SSE.
    
    stream_progress = db.Column(db.Integer, nullable=False, default=0)
    # Progression 0-100. Estimée en fonction des chunks reçus.
    
    chunk_count = db.Column(db.Integer, nullable=False, default=0)
    # Nombre total de chunks reçus du LLM (tokens ou morceaux).
    
    stream_started_at = db.Column(db.DateTime, nullable=True)
    # Timestamp de début de génération. Utilisé pour détecter les timeouts
    # (si started_at > 120s et status toujours 'generating' → marquer 'failed').

    created_at = db.Column(db.DateTime, default=datetime.utcnow)
    updated_at = db.Column(db.DateTime, default=datetime.utcnow, onupdate=datetime.utcnow)

    # Relations
    parent_template = db.relationship(
        'JobSiteTemplate',
        remote_side=[id],
        foreign_keys=[parent_template_id],
        backref='child_templates'
    )

    def to_dict(self, include_code=False, include_stream=False):
        """
        Sérialise le template.
        
        Args:
            include_code: si True, inclut generated_html et generated_css
            include_stream: si True, inclut les champs de streaming
                            (stream_buffer tronqué à 20 000 chars pour éviter
                            des réponses JSON énormes)
        """
        data = {
            'id': self.id,
            'job_offer_id': self.job_offer_id,
            'user_id': self.user_id,
            'user_prompt': self.user_prompt,
            'generation_status': self.generation_status,
            'generation_level': self.generation_level,
            'ai_model_used': self.ai_model_used,
            'tokens_consumed': self.tokens_consumed,
            'generation_time_ms': self.generation_time_ms,
            'error_message': self.error_message,
            'is_customized': self.is_customized,
            'customization_count': self.customization_count,
            'version': self.version,
            'parent_template_id': self.parent_template_id,
            'user_rating': self.user_rating,
            'created_at': self.created_at.isoformat() if self.created_at else None,
            'updated_at': self.updated_at.isoformat() if self.updated_at else None
        }
        if include_code:
            data['generated_html'] = self.generated_html
            data['generated_css'] = self.generated_css
            data['generated_config'] = self.generated_config or {}
        if include_stream:
            # Tronquer le buffer pour éviter des payloads énormes
            buffer = self.stream_buffer or ''
            if len(buffer) > 20000:
                buffer = buffer[-20000:]  # garder les 20 derniers Ko
            data['stream_buffer'] = buffer
            data['stream_progress'] = self.stream_progress or 0
            data['chunk_count'] = self.chunk_count or 0
            data['stream_started_at'] = (
                self.stream_started_at.isoformat()
                if self.stream_started_at else None
            )
        return data

    def append_to_stream(self, chunk: str, max_buffer_size: int = 50000):
        """
        🆕 Ajoute un morceau au buffer de streaming et met à jour les compteurs.
        
        Appelé par le worker thread à chaque chunk reçu du LLM.
        Ne commit PAS en DB — c'est à l'appelant de le faire (batch commit).
        
        Args:
            chunk: le morceau de texte à ajouter
            max_buffer_size: taille maximale du buffer (on tronque par la fin)
        """
        if not chunk:
            return
        
        current = self.stream_buffer or ''
        current += chunk
        
        # Tronquer si trop gros (on garde la fin, c'est ce que le user voit)
        if len(current) > max_buffer_size:
            current = current[-max_buffer_size:]
        
        self.stream_buffer = current
        self.chunk_count = (self.chunk_count or 0) + 1
    
    def update_progress(self, new_progress: int):
        """
        🆕 Met à jour la progression (0-100), clampée.
        """
        try:
            p = int(new_progress)
        except (TypeError, ValueError):
            p = 0
        self.stream_progress = max(0, min(100, p))
    
    def mark_started(self):
        """
        🆕 Marque le début de la génération. Appelé par le worker thread
        juste avant de commencer l'appel LLM.
        """
        self.generation_status = 'generating'
        self.stream_started_at = datetime.utcnow()
        self.stream_buffer = ''
        self.stream_progress = 0
        self.chunk_count = 0
    
    def mark_completed(self, html: str, css: str, config: dict = None,
                       tokens_consumed: int = 0, generation_time_ms: int = 0):
        """
        🆕 Marque la génération comme terminée et stocke le résultat final.
        """
        self.generated_html = html
        self.generated_css = css
        self.generated_config = config or {}
        self.generation_status = 'completed'
        self.tokens_consumed = tokens_consumed
        self.generation_time_ms = generation_time_ms
        self.stream_progress = 100
        self.error_message = None
    
    def mark_failed(self, error_message: str):
        """
        🆕 Marque la génération comme échouée.
        """
        self.generation_status = 'failed'
        self.error_message = error_message[:2000] if error_message else 'Unknown error'
    
    def is_stale(self, timeout_seconds: int = 180) -> bool:
        """
        🆕 Détecte si la génération est bloquée (timeout).
        
        Args:
            timeout_seconds: délai maximum autorisé pour une génération
        
        Returns:
            True si la génération est en cours mais dépasse le timeout
        """
        if self.generation_status != 'generating':
            return False
        if not self.stream_started_at:
            return True
        elapsed = (datetime.utcnow() - self.stream_started_at).total_seconds()
        return elapsed > timeout_seconds

    def __repr__(self):
        return (
            f'<JobSiteTemplate {self.id}: job={self.job_offer_id} '
            f'v{self.version} ({self.generation_status})>'
        )


# ============================================================
# 🆕🆕🆕 NOUVEAU MODÈLE : JobSitePreset
# ============================================================
class JobSitePreset(db.Model):
    """
    🆕 Table pour les templates prêts à l'emploi (presets).
    L'utilisateur peut appliquer un preset gratuitement (sans consommer de quota).
    
    Types :
        - is_free=True, is_official=True : Presets gratuits fournis par Mindus
        - is_free=False                  : Presets premium (plans Startup+)
    """
    __tablename__ = 'job_site_presets'
    __table_args__ = (
        db.Index('idx_preset_slug', 'slug', unique=True),
        db.Index('idx_preset_free', 'is_free'),
        db.Index('idx_preset_official', 'is_official'),
        db.Index('idx_preset_usage', 'usage_count'),
        {'extend_existing': True}
    )

    id = db.Column(db.Integer, primary_key=True)
    name = db.Column(db.String(100), nullable=False)
    slug = db.Column(db.String(50), nullable=False, unique=True)  # ex: 'modern-dark'
    description = db.Column(db.Text, nullable=True)

    # Preview
    preview_image_url = db.Column(db.Text, nullable=True)
    preview_url = db.Column(db.Text, nullable=True)

    # Templates
    html_template = db.Column(db.Text, nullable=False)
    css_template = db.Column(db.Text, nullable=False)
    config_default = db.Column(db.JSON, nullable=True)

    # Métadonnées
    is_free = db.Column(db.Boolean, nullable=False, default=True)
    is_official = db.Column(db.Boolean, nullable=False, default=True)
    usage_count = db.Column(db.Integer, nullable=False, default=0)

    created_at = db.Column(db.DateTime, default=datetime.utcnow)

    def to_dict(self, include_code=False):
        data = {
            'id': self.id,
            'name': self.name,
            'slug': self.slug,
            'description': self.description,
            'preview_image_url': self.preview_image_url,
            'preview_url': self.preview_url,
            'is_free': self.is_free,
            'is_official': self.is_official,
            'usage_count': self.usage_count,
            'created_at': self.created_at.isoformat() if self.created_at else None
        }
        if include_code:
            data['html_template'] = self.html_template
            data['css_template'] = self.css_template
            data['config_default'] = self.config_default or {}
        return data

    def __repr__(self):
        return f'<JobSitePreset {self.slug} ({"free" if self.is_free else "premium"})>'


# ============================================================
# 🆕🆕🆕 NOUVEAU MODÈLE : JobApplicationFile
# ============================================================
class JobApplicationFile(db.Model):
    """
    🆕 Table pour les fichiers uploadés avec une candidature.
    Stocke le fichier binaire (BYTEA) + le texte extrait pour analyse IA.
    
    Types :
        - 'cv'         : CV (PDF/DOCX)
        - 'portfolio'  : Portfolio PDF ou image
        - 'linkedin'   : Capture ou lien LinkedIn
        - 'github'     : Capture ou lien GitHub
    """
    __tablename__ = 'job_application_files'
    __table_args__ = (
        db.Index('idx_app_file_application', 'job_application_id'),
        db.Index('idx_app_file_type', 'file_type'),
        db.Index('idx_app_file_uploaded', 'uploaded_at'),
        {'extend_existing': True}
    )

    id = db.Column(db.Integer, primary_key=True)
    job_application_id = db.Column(
        db.Integer,
        db.ForeignKey('job_applications.id', ondelete='CASCADE'),
        nullable=False
    )

    # Type de fichier
    file_type = db.Column(db.String(50), nullable=False)  # 'cv' | 'portfolio' | 'linkedin' | 'github'

    # Fichier
    file_name = db.Column(db.String(255), nullable=False)
    file_data = db.Column(db.LargeBinary, nullable=True)  # BYTEA
    file_mime_type = db.Column(db.String(100), nullable=True)
    file_size = db.Column(db.Integer, nullable=True)

    # Analyse IA
    extracted_text = db.Column(db.Text, nullable=True)  # Texte extrait du CV (PDF/DOCX)
    ai_score = db.Column(db.Integer, nullable=True)  # 0-100
    ai_matched_skills = db.Column(db.JSON, nullable=True)  # ['React', 'Python', ...]
    ai_missing_skills = db.Column(db.JSON, nullable=True)  # ['Docker', 'Kubernetes', ...]
    ai_summary = db.Column(db.Text, nullable=True)  # Résumé IA pour le recruteur
    ai_analyzed_at = db.Column(db.DateTime, nullable=True)

    uploaded_at = db.Column(db.DateTime, default=datetime.utcnow)

    def to_dict(self, include_data=False):
        data = {
            'id': self.id,
            'job_application_id': self.job_application_id,
            'file_type': self.file_type,
            'file_name': self.file_name,
            'file_mime_type': self.file_mime_type,
            'file_size': self.file_size,
            'has_file_data': bool(self.file_data),
            'file_url': f'/api/jobs/application-files/{self.id}' if self.file_data else None,
            'extracted_text': self.extracted_text[:500] + '...' if self.extracted_text and len(self.extracted_text) > 500 else self.extracted_text,
            'ai_score': self.ai_score,
            'ai_matched_skills': self.ai_matched_skills or [],
            'ai_missing_skills': self.ai_missing_skills or [],
            'ai_summary': self.ai_summary,
            'ai_analyzed_at': self.ai_analyzed_at.isoformat() if self.ai_analyzed_at else None,
            'uploaded_at': self.uploaded_at.isoformat() if self.uploaded_at else None
        }
        if include_data and self.file_data:
            import base64
            data['file_data_base64'] = base64.b64encode(self.file_data).decode('utf-8')
        return data

    def __repr__(self):
        return f'<JobApplicationFile {self.id}: {self.file_type} - {self.file_name}>'
