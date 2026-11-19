"""
models_wallet.py
================
Deux tables pour le portefeuille de crédits unique et le suivi du coût IA :

  - credit_ledger : journal de CHAQUE mouvement de crédits (achat, abonnement, code VIP, licence,
                    dépense). Le solde reste dans subscriptions.forge_credits (une seule source de vérité) ;
                    le journal sert d'audit, de preuve et d'anti-doublon (idem_key unique).
  - ai_cost_log   : coût estimé en euros de chaque appel IA (tokens entrée/sortie, modèle, action).
"""
from datetime import datetime

from models_core import db


class CreditLedger(db.Model):
    __tablename__ = 'credit_ledger'
    __table_args__ = (
        db.Index('idx_credit_ledger_user', 'user_id'),
        db.Index('idx_credit_ledger_created', 'created_at'),
        {'extend_existing': True},
    )

    id = db.Column(db.Integer, primary_key=True)
    user_id = db.Column(db.Integer, db.ForeignKey('users.id', ondelete='SET NULL'), nullable=True)
    delta = db.Column(db.Integer, nullable=False)                 # + gain, - dépense
    balance_after = db.Column(db.Integer, nullable=False, default=0)
    kind = db.Column(db.String(20), nullable=False)               # grant | spend | adjust
    reason = db.Column(db.String(60), nullable=False)             # stripe_pack, plan_renewal, vip_code, license, forge_generate...
    ref = db.Column(db.String(120), nullable=True)                # id de tâche, de paiement, de code...
    idem_key = db.Column(db.String(160), nullable=True, unique=True)   # empêche d'accorder deux fois la même chose
    meta = db.Column(db.Text, nullable=True)                      # JSON libre
    created_at = db.Column(db.DateTime, default=datetime.utcnow)


class AiCostLog(db.Model):
    __tablename__ = 'ai_cost_log'
    __table_args__ = (
        db.Index('idx_ai_cost_user_created', 'user_id', 'created_at'),
        db.Index('idx_ai_cost_action', 'action'),
        db.Index('idx_ai_cost_created', 'created_at'),
        {'extend_existing': True},
    )

    id = db.Column(db.Integer, primary_key=True)
    user_id = db.Column(db.Integer, nullable=True)                # pas de FK : on garde l'historique de coûts
    action = db.Column(db.String(40), nullable=False, default='unknown')
    ref = db.Column(db.String(120), nullable=True)
    provider = db.Column(db.String(40), nullable=True)
    model = db.Column(db.String(120), nullable=True)
    prompt_tokens = db.Column(db.Integer, nullable=False, default=0)
    completion_tokens = db.Column(db.Integer, nullable=False, default=0)
    cost_eur = db.Column(db.Float, nullable=False, default=0.0)
    is_free_model = db.Column(db.Boolean, nullable=False, default=False)
    estimated = db.Column(db.Boolean, nullable=False, default=True)   # True = tokens estimés (caractères / 3,5)
    created_at = db.Column(db.DateTime, default=datetime.utcnow)
