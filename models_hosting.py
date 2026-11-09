"""
models_hosting.py
=================
Hébergement des sites générés par Mindus Forge.

Principe (règles du plan) :
  1. Les fichiers restent chez nous : chaque version du site est stockée dans
     `site_versions` (JSON). Render n'est qu'une vitrine : on peut redéployer
     ailleurs ou revenir en arrière à tout moment.
  2. Le NOM est à nous (contrainte UNIQUE sur hosted_sites.name), l'ADRESSE
     vient du fournisseur (public_url = URL réelle renvoyée par l'API).
  3. Un adaptateur par fournisseur (voir hosting_providers.py).

Tables :
  - hosted_sites   : un site = un nom réservé + l'état chez le fournisseur
  - site_versions  : snapshots complets des fichiers (rollback possible)
"""

import json
import logging
import os
from datetime import datetime

from models import db

logger = logging.getLogger(__name__)


class HostedSite(db.Model):
    __tablename__ = 'hosted_sites'
    __table_args__ = (
        db.Index('idx_hosted_site_user', 'user_id'),
        db.Index('idx_hosted_site_status', 'status'),
        {'extend_existing': True},
    )

    id = db.Column(db.Integer, primary_key=True)
    user_id = db.Column(
        db.Integer, db.ForeignKey('users.id', ondelete='CASCADE'), nullable=False
    )

    # Nom réservé chez nous. UNIQUE : c'est lui qui "attend" monsite.tondomaine.
    name = db.Column(db.String(63), unique=True, nullable=False)

    # Fournisseur actuel + identifiants chez lui
    provider = db.Column(db.String(32), nullable=True)
    provider_project_name = db.Column(db.String(128), nullable=True)
    provider_service_id = db.Column(db.String(128), nullable=True)
    repo_full_name = db.Column(db.String(255), nullable=True)

    # URL réelle renvoyée par le fournisseur (ex: monsite.onrender.com)
    public_url = db.Column(db.Text, nullable=True)

    # reserved | deploying | live | failed
    status = db.Column(db.String(32), default='reserved', nullable=False)
    error_message = db.Column(db.Text, nullable=True)

    current_version = db.Column(db.Integer, default=0, nullable=False)
    forge_task_id = db.Column(db.Integer, nullable=True, index=True)   # tâche Forge d'origine
    consecutive_failures = db.Column(db.Integer, default=0, nullable=False)  # tests de santé ratés d'affilée
    health_ok = db.Column(db.Boolean, default=False, nullable=False)
    last_health_at = db.Column(db.DateTime, nullable=True)

    created_at = db.Column(db.DateTime, default=datetime.utcnow)
    updated_at = db.Column(
        db.DateTime, default=datetime.utcnow, onupdate=datetime.utcnow
    )

    versions = db.relationship(
        'SiteVersion', backref='site', lazy='dynamic',
        cascade='all, delete-orphan', order_by='SiteVersion.version',
    )
    edit_jobs = db.relationship(
        'SiteEditJob', backref='site', lazy='dynamic',
        cascade='all, delete-orphan', order_by='SiteEditJob.id',
    )

    def reserved_address(self):
        """Adresse future (monsite.tondomaine) si HOSTING_BASE_DOMAIN est défini."""
        base = (os.environ.get('HOSTING_BASE_DOMAIN') or '').strip().strip('.')
        return f'https://{self.name}.{base}' if base else None

    def to_dict(self):
        return {
            'id': self.id,
            'name': self.name,
            'provider': self.provider,
            'public_url': self.public_url,
            'reserved_address': self.reserved_address(),
            'status': self.status,
            'error_message': self.error_message,
            'current_version': self.current_version,
            'forge_task_id': self.forge_task_id,
            'health_ok': self.health_ok,
            'last_health_at': self.last_health_at.isoformat() if self.last_health_at else None,
            'created_at': self.created_at.isoformat() if self.created_at else None,
            'updated_at': self.updated_at.isoformat() if self.updated_at else None,
        }


class SiteVersion(db.Model):
    __tablename__ = 'site_versions'
    __table_args__ = (
        db.UniqueConstraint('site_id', 'version', name='uq_site_version'),
        {'extend_existing': True},
    )

    id = db.Column(db.Integer, primary_key=True)
    site_id = db.Column(
        db.Integer, db.ForeignKey('hosted_sites.id', ondelete='CASCADE'),
        nullable=False, index=True,
    )
    version = db.Column(db.Integer, nullable=False)
    files_json = db.Column(db.Text, nullable=False)  # [{"path":..., "content":...}]
    note = db.Column(db.String(255), nullable=True)
    created_at = db.Column(db.DateTime, default=datetime.utcnow)

    def files(self):
        return json.loads(self.files_json)


class DeployLog(db.Model):
    """Un « tour » du docteur de déploiement (deploy_doctor.py) : ce que Render a répondu, le diagnostic, l'action.
    Relisible par l'interface (GET /api/hosting/sites/<id>/doctor) et par l'IA du chat. Table créée par db.create_all()."""
    __tablename__ = 'deploy_logs'
    __table_args__ = {'extend_existing': True}

    id = db.Column(db.Integer, primary_key=True)
    site_id = db.Column(db.Integer, db.ForeignKey('hosted_sites.id', ondelete='CASCADE'), nullable=False, index=True)
    version = db.Column(db.Integer, nullable=True)
    round_no = db.Column(db.Integer, default=1)
    deploy_id = db.Column(db.String(64), nullable=True)
    status = db.Column(db.String(32), nullable=True)       # live | failed | timeout | retry | pushed | build_failed...
    kind = db.Column(db.String(24), nullable=True)         # pip | import | runtime | boot | platform ...
    summary = db.Column(db.Text, nullable=True)            # diagnostic en une phrase
    action = db.Column(db.Text, nullable=True)             # ce que le système a fait ensuite
    log_text = db.Column(db.Text, nullable=True)           # fin des logs Render (secrets masqués)
    created_at = db.Column(db.DateTime, default=datetime.utcnow)

    def to_dict(self, with_logs: bool = False):
        d = {'id': self.id, 'site_id': self.site_id, 'version': self.version, 'round': self.round_no,
             'deploy_id': self.deploy_id, 'status': self.status, 'kind': self.kind, 'summary': self.summary,
             'action': self.action, 'created_at': self.created_at.isoformat() if self.created_at else None}
        if with_logs:
            d['logs'] = (self.log_text or '')[-20000:]
        return d


class SiteEditJob(db.Model):
    """Une mise à jour d'un site par l'IA. La progression est en base (et non en mémoire)
    car l'application tourne sur plusieurs workers : n'importe lequel peut répondre au suivi."""
    __tablename__ = 'site_edit_jobs'
    __table_args__ = {'extend_existing': True}

    id = db.Column(db.Integer, primary_key=True)
    site_id = db.Column(
        db.Integer, db.ForeignKey('hosted_sites.id', ondelete='CASCADE'),
        nullable=False, index=True,
    )
    user_id = db.Column(db.Integer, nullable=False, index=True)
    instructions = db.Column(db.Text, nullable=False)

    # running | done | failed
    status = db.Column(db.String(16), default='running', nullable=False)
    steps_json = db.Column(db.Text, default='[]', nullable=False)   # [{key,label,state,detail}]
    summary = db.Column(db.Text, nullable=True)       # ce que l'IA a fait (langage clair)
    error = db.Column(db.Text, nullable=True)
    base_version = db.Column(db.Integer, nullable=True)
    new_version = db.Column(db.Integer, nullable=True)
    changed_json = db.Column(db.Text, nullable=True)  # {changed, created, deleted, kept}

    # Reprise après redémarrage du serveur / affichage au retour de l'utilisateur
    model_id = db.Column(db.String(100), nullable=True)
    attempts = db.Column(db.Integer, default=0)       # nombre de reprises automatiques
    seen = db.Column(db.Boolean, default=False)       # résultat déjà montré à l'utilisateur

    created_at = db.Column(db.DateTime, default=datetime.utcnow)
    updated_at = db.Column(db.DateTime, default=datetime.utcnow, onupdate=datetime.utcnow)

    def to_dict(self):
        def load(raw, default):
            try:
                return json.loads(raw) if raw else default
            except ValueError:
                return default
        return {
            'id': self.id,
            'site_id': self.site_id,
            'status': self.status,
            'steps': load(self.steps_json, []),
            'summary': self.summary,
            'error': self.error,
            'base_version': self.base_version,
            'new_version': self.new_version,
            'result': load(self.changed_json, None),
            'created_at': self.created_at.isoformat() if self.created_at else None,
            'updated_at': self.updated_at.isoformat() if self.updated_at else None,
        }


class ForgeTaskState(db.Model):
    """État DURABLE d'une génération Forge (la table forge_tasks reste inchangée).

    Pourquoi : la génération tourne dans un thread. Si le serveur redémarre (déploiement,
    recyclage d'un worker...), le thread disparaît. Avec cet état, un superviseur
    (forge_supervisor.py) détecte l'absence de battement de cœur et REPREND la tâche
    là où elle en était : texte déjà écrit par l'IA, puis fichiers générés (checkpoint).
    """
    __tablename__ = 'forge_task_state'
    __table_args__ = {'extend_existing': True}

    task_id = db.Column(db.Integer, primary_key=True)          # = forge_tasks.id
    user_id = db.Column(db.Integer, nullable=False, index=True)
    params_json = db.Column(db.Text, nullable=False, default='{}')   # demande + options (jamais de token)
    hosting = db.Column(db.Boolean, default=False)             # génération + mise en ligne
    phase = db.Column(db.String(24), default='queued')         # queued|generating|saving|hosting|done|failed
    detail = db.Column(db.String(300), nullable=True)          # phrase affichée à l'utilisateur
    chars = db.Column(db.Integer, default=0)                   # volume de code écrit par l'IA
    partial_text = db.Column(db.Text, nullable=True)           # réponse de l'IA en cours (reprise)
    files_json = db.Column(db.Text, nullable=True)             # fichiers générés (checkpoint)
    project_name = db.Column(db.String(255), nullable=True)
    charged = db.Column(db.Boolean, default=False)             # crédits déjà débités (jamais deux fois)
    attempts = db.Column(db.Integer, default=0)                # reprises automatiques
    seen = db.Column(db.Boolean, default=False)                # résultat déjà montré à l'utilisateur

    # Étapes VISIBLES par l'utilisateur (ce que l'IA et le système sont en train de faire) :
    # [{key, label, state: todo|now|done|failed|skipped, detail}]
    steps_json = db.Column(db.Text, nullable=True)
    # generate = nouveau projet ; edit_repo = modification d'un dépôt existant
    kind = db.Column(db.String(16), default='generate', nullable=False)
    result_json = db.Column(db.Text, nullable=True)            # résultat final (résumé, fichiers touchés, commit)

    started_at = db.Column(db.DateTime, default=datetime.utcnow)
    heartbeat_at = db.Column(db.DateTime, default=datetime.utcnow, index=True)
    updated_at = db.Column(db.DateTime, default=datetime.utcnow, onupdate=datetime.utcnow)


def ensure_hosting_tables():
    """Crée les tables si besoin (à appeler dans un app_context)."""
    try:
        HostedSite.__table__.create(db.engine, checkfirst=True)
        SiteVersion.__table__.create(db.engine, checkfirst=True)
        SiteEditJob.__table__.create(db.engine, checkfirst=True)
        ForgeTaskState.__table__.create(db.engine, checkfirst=True)
        # Bases déjà créées avant ces colonnes : ajout sans casse (PostgreSQL).
        from sqlalchemy import text
        for ddl in (
            "ALTER TABLE hosted_sites ADD COLUMN IF NOT EXISTS forge_task_id INTEGER",
            "ALTER TABLE hosted_sites ADD COLUMN IF NOT EXISTS consecutive_failures INTEGER NOT NULL DEFAULT 0",
            "CREATE INDEX IF NOT EXISTS idx_hosted_site_forge_task ON hosted_sites(forge_task_id)",
            "ALTER TABLE site_edit_jobs ADD COLUMN IF NOT EXISTS model_id VARCHAR(100)",
            "ALTER TABLE site_edit_jobs ADD COLUMN IF NOT EXISTS attempts INTEGER NOT NULL DEFAULT 0",
            "ALTER TABLE site_edit_jobs ADD COLUMN IF NOT EXISTS seen BOOLEAN NOT NULL DEFAULT FALSE",
            "ALTER TABLE forge_task_state ADD COLUMN IF NOT EXISTS steps_json TEXT",
            "ALTER TABLE forge_task_state ADD COLUMN IF NOT EXISTS kind VARCHAR(16) NOT NULL DEFAULT 'generate'",
            "ALTER TABLE forge_task_state ADD COLUMN IF NOT EXISTS result_json TEXT",
        ):
            try:
                db.session.execute(text(ddl))
                db.session.commit()
            except Exception as e:
                db.session.rollback()
                logger.warning(f"hosting migration ignorée: {e}")
        logger.info("✅ Tables hosted_sites / site_versions / site_edit_jobs / forge_task_state prêtes")
        return True
    except Exception as e:
        logger.error(f"❌ ensure_hosting_tables: {e}")
        return False
