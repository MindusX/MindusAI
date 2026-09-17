"""
models_jobs.py - Modèles pour les offres d'emploi et candidatures
✅ CORRECTION MAJEURE : Ajout des colonnes admin_status, validation_notes,
                       validated_at, validated_by + relation validator avec foreign_keys
"""

from datetime import datetime
from models_core import db


class JobOffer(db.Model):
    """
    Table représentant une offre d'emploi.
    ✅ CORRIGÉ : Ajout des colonnes admin + relation validator avec foreign_keys explicite.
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
    # ⚠️ CRUCIAL : foreign_keys explicite pour éviter le conflit avec 'creator' (User.job_offers)
    validator = db.relationship('User', foreign_keys=[validated_by])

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
