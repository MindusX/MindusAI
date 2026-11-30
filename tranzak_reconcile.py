"""Render Cron command: python tranzak_reconcile.py (run every minute)."""
import logging
from datetime import datetime, timedelta
from app import app
from models import db, TranzakPayment
from tranzak_payments import api, fulfill

logging.basicConfig(level=logging.INFO)
with app.app_context():
    now = datetime.utcnow()
    # Paiements encore ouverts + paiements « annulés » depuis moins de 24 h : si le client a quand même
    # payé (autre onglet, MonCash tardif), l'argent encaissé est honoré au lieu d'être perdu.
    pending = TranzakPayment.query.filter(
        TranzakPayment.transaction_id.isnot(None),
        db.or_(
            TranzakPayment.status.in_(["processing", "pending", "requires_payment_method"]),
            db.and_(TranzakPayment.status == "canceled", TranzakPayment.created_at >= now - timedelta(hours=24)),
        ),
    ).limit(100).all()
    for payment in pending:
        try:
            result = api("POST", "/payments/" + payment.transaction_id + "/verify").get("data", {})
            status = result.get("status")
            if status in {"completed", "failed"}:
                canonical = api("GET", "/payments/" + payment.transaction_id).get("data", {})
                if status == "completed":
                    fulfill(payment, canonical)
                elif payment.status not in ("paid", "canceled"):
                    payment.status = "failed"
                    db.session.commit()
        except Exception as exc:
            db.session.rollback()
            logging.warning("Reconciliation deferred for %s: %s", payment.reference, str(exc)[:180])
