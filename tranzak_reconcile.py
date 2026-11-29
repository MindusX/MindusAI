"""Render Cron command: python tranzak_reconcile.py (run every minute)."""
import logging
from app import app
from models import db, TranzakPayment
from tranzak_payments import api, fulfill

logging.basicConfig(level=logging.INFO)
with app.app_context():
    pending = TranzakPayment.query.filter(
        TranzakPayment.status.in_(["processing", "pending", "requires_payment_method"]),
        TranzakPayment.transaction_id.isnot(None)
    ).limit(100).all()
    for payment in pending:
        try:
            result = api("POST", "/payments/" + payment.transaction_id + "/verify").get("data", {})
            status = result.get("status")
            if status in {"completed", "failed"}:
                canonical = api("GET", "/payments/" + payment.transaction_id).get("data", {})
                if status == "completed":
                    fulfill(payment, canonical)
                elif payment.status != "paid":
                    payment.status = "failed"
                    db.session.commit()
        except Exception as exc:
            db.session.rollback()
            logging.warning("Reconciliation deferred for %s: %s", payment.reference, str(exc)[:180])
