"""Persisted Tranzak checkout records and webhook idempotency."""
from encrypted_types import EncryptedText
from datetime import datetime
from models_core import db


class TranzakPayment(db.Model):
    __tablename__ = "tranzak_payments"
    id = db.Column(db.Integer, primary_key=True)
    user_id = db.Column(db.Integer, db.ForeignKey("users.id", ondelete="CASCADE"), nullable=False, index=True)
    provider = db.Column(db.String(20), nullable=False, default="tranzak")
    subscription_id = db.Column(db.Integer, db.ForeignKey("subscriptions.id", ondelete="SET NULL"), nullable=True)
    reference = db.Column(db.String(120), nullable=False, unique=True, index=True)
    transaction_id = db.Column(db.String(80), nullable=True, unique=True, index=True)
    plan_type = db.Column(db.String(50), nullable=False)
    payment_method = db.Column(db.String(20), nullable=False)
    requested_amount = db.Column(db.Numeric(12, 2), nullable=False)
    requested_currency = db.Column(db.String(3), nullable=False)
    amount = db.Column(db.Numeric(12, 2), nullable=True)
    currency = db.Column(db.String(3), nullable=True)
    status = db.Column(db.String(24), nullable=False, default="created", index=True)
    payment_url = db.Column(db.Text, nullable=True)
    client_secret = db.Column(EncryptedText, nullable=True)
    publishable_key = db.Column(db.String(255), nullable=True)
    payment_intent_id = db.Column(db.String(100), nullable=True)
    paid_at = db.Column(db.DateTime, nullable=True)
    created_at = db.Column(db.DateTime, nullable=False, default=datetime.utcnow)
    updated_at = db.Column(db.DateTime, nullable=False, default=datetime.utcnow, onupdate=datetime.utcnow)


class TranzakWebhookEvent(db.Model):
    __tablename__ = "tranzak_webhook_events"
    id = db.Column(db.Integer, primary_key=True)
    event_key = db.Column(db.String(180), nullable=False, unique=True)
    event_type = db.Column(db.String(40), nullable=False)
    transaction_id = db.Column(db.String(80), nullable=True, index=True)
    processed_at = db.Column(db.DateTime, nullable=False, default=datetime.utcnow)
