"""
models_forms.py — Messages reçus par les formulaires de contact des sites INDPNS (Studio, puis d'autres).

Table `form_submissions` : chaque message est gardé en base AVANT l'envoi de l'e-mail. Si l'e-mail échoue
(Brevo indisponible, quota atteint...), le message n'est donc jamais perdu et peut être relu / renvoyé.
La table est créée automatiquement au premier message (voir studio_contact_routes.ensure_table).
"""
from datetime import datetime

from models_core import db


class FormSubmission(db.Model):
    __tablename__ = 'form_submissions'
    __table_args__ = {'extend_existing': True}

    id = db.Column(db.Integer, primary_key=True)
    site = db.Column(db.String(40), nullable=False, index=True)          # 'studio', plus tard d'autres sites
    name = db.Column(db.String(160), default='')
    email = db.Column(db.String(255), default='', index=True)
    payload = db.Column(db.Text, default='')                              # JSON complet du formulaire
    lang = db.Column(db.String(8), default='')
    ip_hash = db.Column(db.String(64), default='')                        # IP hachée (jamais l'IP en clair)
    user_agent = db.Column(db.String(300), default='')
    status = db.Column(db.String(20), default='received', index=True)    # received | sent | failed
    error = db.Column(db.String(300), default='')
    created_at = db.Column(db.DateTime, default=datetime.utcnow, index=True)
