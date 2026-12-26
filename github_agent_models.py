"""Table des exécutions de Mindus Forge GitHub Agent. Créée par db.create_all() au démarrage."""
from datetime import datetime

from models_core import db


class GitHubAgentRun(db.Model):
    __tablename__ = 'github_agent_runs'
    __table_args__ = (
        db.UniqueConstraint('user_id', 'run_uid', name='uq_github_agent_run'),
        db.Index('idx_github_agent_user_created', 'user_id', 'created_at'),
        {'extend_existing': True},
    )

    id = db.Column(db.Integer, primary_key=True)
    user_id = db.Column(db.Integer, db.ForeignKey('users.id', ondelete='CASCADE'), nullable=False)
    run_uid = db.Column(db.String(80), nullable=False)
    repository = db.Column(db.String(140), nullable=False)
    task = db.Column(db.String(30), nullable=False)
    status = db.Column(db.String(20), nullable=False)
    run_url = db.Column(db.String(320), nullable=True)
    pr_url = db.Column(db.String(320), nullable=True)
    model = db.Column(db.String(100), nullable=True)
    summary = db.Column(db.Text, nullable=True)
    report_json = db.Column(db.Text, nullable=True)
    # Valeurs DÉCLARÉES par l'Action (information). La facturation reste celle de credit_ledger.
    requests = db.Column(db.Integer, default=0, nullable=False)
    credits_charged = db.Column(db.Integer, default=0, nullable=False)
    tokens = db.Column(db.Integer, default=0, nullable=False)
    created_at = db.Column(db.DateTime, default=datetime.utcnow, nullable=False)
    updated_at = db.Column(db.DateTime, default=datetime.utcnow, nullable=False)
