import os, uuid, logging, requests, hmac, hashlib, json
from datetime import datetime
from dateutil.relativedelta import relativedelta
from decimal import Decimal
from flask import Blueprint, request, jsonify, current_app, redirect, session
from sqlalchemy.exc import IntegrityError
from models import db, User, Subscription, TranzakPayment, TranzakWebhookEvent
from payments_handlers import PLAN_AMOUNTS, PLAN_NAMES, _apply_plan_quotas
logger = logging.getLogger(__name__)
tranzak_bp = Blueprint("tranzak", __name__)
METHODS = {"moncash", "natcash", "card"}

def enabled_methods():
    configured = {m.strip().lower() for m in os.getenv("TRANZAK_ENABLED_METHODS", "").split(",") if m.strip()}
    return sorted(configured & METHODS)

@tranzak_bp.route("/api/tranzak/methods", methods=["GET"])
def methods():
    return jsonify(success=True, methods=enabled_methods(), configured=bool(enabled_methods()))

def api(method, path, **kwargs):
    key = os.getenv("TRANZAK_API_KEY", "").strip()
    if not key: raise RuntimeError("TRANZAK_API_KEY non configurée")
    base = os.getenv("TRANZAK_BASE_URL", "https://tranzak.co/api/gateway/v1").rstrip("/")
    r = requests.request(method, base + path, headers={"X-Api-Key": key, "Content-Type": "application/json"}, timeout=25, **kwargs)
    try: data = r.json()
    except ValueError: data = {}
    if not r.ok: raise ValueError((data.get("message") or data.get("error") or "Erreur Tranzak")[:250])
    return data

def fulfill(payment, remote):
    txid = str(remote.get("transaction_id") or "")
    if txid != payment.transaction_id or str(remote.get("reference") or "") != payment.reference:
        raise ValueError("Référence ou transaction incohérente")
    if Decimal(str(remote.get("amount", "0"))) != Decimal(str(payment.amount)) or str(remote.get("currency", "")).upper() != payment.currency:
        raise ValueError("Montant ou devise incohérent")
    metadata = remote.get("metadata") or {}
    if (metadata.get("platform") != "mindus_forge"
            or str(metadata.get("user_id")) != str(payment.user_id)
            or metadata.get("plan_type") != payment.plan_type):
        raise ValueError("Métadonnées de propriété de la transaction incohérentes")
    if remote.get("status") != "completed": return False
    # Serialize fulfillment per account. Locking the stable users row also
    # protects the first-subscription creation case (where no subscription row
    # exists yet) and prevents two concurrent success webhooks from racing.
    locked_user = User.query.filter_by(id=payment.user_id).with_for_update().first()
    if not locked_user:
        raise ValueError("Utilisateur de la transaction introuvable")
    p = TranzakPayment.query.filter_by(id=payment.id).with_for_update().first()
    if not p:
        raise ValueError("Paiement introuvable")
    if p.status == "paid": return True
    sub = Subscription.query.filter_by(user_id=p.user_id).with_for_update().first()
    if not sub:
        sub = Subscription(user_id=p.user_id); db.session.add(sub); db.session.flush()
    now = datetime.utcnow()
    # A renewal paid before expiry extends the same plan instead of shortening it.
    period_start = sub.current_period_end if (
        sub.plan_status == "active" and sub.plan_type == p.plan_type
        and sub.current_period_end and sub.current_period_end > now
    ) else now
    sub.plan_type, sub.plan_status = p.plan_type, "active"
    sub.current_period_start, sub.current_period_end = period_start, period_start + relativedelta(months=1)
    sub.canceled_at, sub.api_calls_count = None, 0
    _apply_plan_quotas(sub, p.plan_type, period_key=p.reference, reason="plan_activation")
    p.subscription_id, p.status, p.paid_at = sub.id, "paid", now
    db.session.commit()
    try:
        from payments_email import send_payment_confirmation
        send_payment_confirmation(p.user_id, kind='subscription', plan_type=p.plan_type,
            amount_cents=int(Decimal(str(p.amount)) * 100), currency=p.currency,
            reference=p.reference, period_end=sub.current_period_end, provider='Tranzak')
    except Exception as email_error:
        logger.warning("Confirmation email Tranzak non envoyée: %s", str(email_error)[:180])
    try:
        from notification_handlers import create_subscription_notification
        create_subscription_notification(p.user_id, p.plan_type, "activated",
            details={"provider": "tranzak", "reference": p.reference})
    except Exception as notify_error:
        logger.info("Tranzak subscription notification deferred: %s", str(notify_error)[:160])
    return True

@tranzak_bp.route("/api/tranzak/checkout", methods=["POST"])
def checkout():
    uid = session.get("user_id")
    if not uid: return jsonify(success=False, error="Authentification requise"), 401
    d = request.get_json(silent=True) or {}
    plan, method, currency = str(d.get("plan_type") or ""), str(d.get("payment_method") or "").lower(), str(d.get("currency") or "USD").upper()
    if plan not in PLAN_AMOUNTS or PLAN_AMOUNTS[plan] <= 0: return jsonify(success=False, error="Forfait payant invalide"), 400
    if method not in enabled_methods(): return jsonify(success=False, error="Cette méthode n'est pas configurée comme activée pour le compte Tranzak Mindus Forge."), 400
    if currency not in {"USD", "HTG"}: return jsonify(success=False, error="Devise invalide"), 400
    if method in {"moncash", "natcash"} and currency != "USD": return jsonify(success=False, error="Les forfaits sont tarifés en USD; sélectionnez USD pour conversion Tranzak."), 400
    # Lock the account row while checking/creating checkout. On PostgreSQL this
    # serializes simultaneous requests from the SAME account, while requests
    # from different users remain fully concurrent. It also closes the race
    # where two requests both see no pending checkout and create two charges.
    user = User.query.filter_by(id=int(uid)).with_for_update().first()
    if not user: return jsonify(success=False, error="Utilisateur introuvable"), 404
    current_sub = Subscription.query.filter_by(user_id=user.id).first()
    # A live Stripe recurring contract must not be silently duplicated by
    # Tranzak. Users may change any Mindus Forge plan once no Stripe renewal is
    # attached; the currently active Mindus plan itself is NOT a blocker.
    if current_sub and current_sub.stripe_subscription_id:
        db.session.rollback()
        return jsonify(success=False, error="Un abonnement récurrent Stripe est encore associé à ce compte. Gérez ou annulez son renouvellement Stripe avant de basculer vers Tranzak."), 409
    amount = (Decimal(PLAN_AMOUNTS[plan]) / 100).quantize(Decimal("0.01"))
    # Permit one open checkout per account, regardless of its current plan.
    # This prevents duplicate simultaneous charges for one account without
    # limiting concurrency between different Mindus Forge users.
    from datetime import timedelta
    existing = TranzakPayment.query.filter(
        TranzakPayment.user_id == user.id,
        TranzakPayment.status.in_(["creating", "processing", "pending", "requires_payment_method"]),
        TranzakPayment.created_at >= datetime.utcnow() - timedelta(minutes=20)
    ).order_by(TranzakPayment.created_at.desc()).first()
    if existing:
        db.session.rollback()
        if existing.plan_type == plan and existing.payment_method == method and (existing.payment_url or (method == "card" and existing.client_secret)):
            return jsonify(success=True, reference=existing.reference, transaction_id=existing.transaction_id,
                amount=str(existing.amount or existing.requested_amount),
                currency=existing.currency or existing.requested_currency, payment_url=existing.payment_url,
                client_secret=existing.client_secret, publishable_key=existing.publishable_key,
                payment_intent_id=existing.payment_intent_id, reused=True)
        return jsonify(success=False, error="Un paiement est déjà en cours pour ce compte. Terminez-le ou attendez son expiration avant de choisir un autre forfait ou moyen de paiement."), 409
    ref = "MF-" + uuid.uuid4().hex
    p = TranzakPayment(user_id=user.id, reference=ref, plan_type=plan, payment_method=method, requested_amount=amount, requested_currency=currency, status="creating")
    db.session.add(p); db.session.commit()
    try:
        body = {"amount": float(amount), "currency": currency, "payment_method": method,
          "customer_name": user.name or user.email or "Mindus Forge customer",
          "reference": ref, "description": "Mindus Forge - " + PLAN_NAMES.get(plan, plan),
          "metadata": {"platform":"mindus_forge","user_id":user.id,"plan_type":plan}}
        if user.custom_email or user.email:
            body["customer_email"] = user.custom_email or user.email
        if user.phone:
            body["customer_phone"] = user.phone
        result = api("POST", "/payments", json=body)
        if not result.get("transaction_id"): raise ValueError("transaction_id absent")
        p.transaction_id = str(result["transaction_id"])
        p.amount, p.currency = Decimal(str(result.get("amount", amount))), str(result.get("currency", currency)).upper()
        p.status = str(result.get("status") or "processing")
        p.payment_url, p.client_secret = result.get("payment_url"), result.get("client_secret")
        p.publishable_key, p.payment_intent_id = result.get("publishable_key"), result.get("payment_intent_id")
        db.session.commit()
        if method != "card" and not p.payment_url: raise ValueError("payment_url absent")
        return jsonify(success=True, reference=ref, transaction_id=p.transaction_id, amount=str(p.amount), currency=p.currency,
          payment_url=p.payment_url, client_secret=p.client_secret, publishable_key=p.publishable_key, payment_intent_id=p.payment_intent_id)
    except Exception as e:
        db.session.rollback()
        p = TranzakPayment.query.filter_by(reference=ref).first()
        if p: p.status = "failed_to_create"; db.session.commit()
        logger.warning("Tranzak create error: %s", str(e)[:250])
        return jsonify(success=False, error=str(e)[:250]), 502

@tranzak_bp.route("/api/webhooks/tranzak", methods=["POST"])
def webhook():
    raw = request.get_data(cache=False, as_text=False)
    sig, secret = request.headers.get("X-Tranzak-Signature", ""), os.getenv("TRANZAK_WEBHOOK_SECRET", "")
    expected = hmac.new(secret.encode(), raw, hashlib.sha256).hexdigest() if secret else ""
    if not secret or len(sig) != len(expected) or not hmac.compare_digest(sig, expected): return jsonify(error="Signature invalide"), 403
    try:
        ev = json.loads(raw.decode("utf-8")); typ, data = ev.get("event") or request.headers.get("X-Tranzak-Event"), ev.get("data") or {}
        if typ not in {"payment.success","payment.failed"}: return jsonify(status="ignored"), 200
        txid = str(data.get("transaction_id") or "")
        db.session.add(TranzakWebhookEvent(event_key=typ+":"+txid, event_type=typ, transaction_id=txid)); db.session.flush()
        p = TranzakPayment.query.filter_by(transaction_id=txid).first()
        if not p: raise ValueError("Transaction inconnue")
        remote = api("GET", "/payments/"+txid).get("data", {})
        if typ == "payment.success": fulfill(p, remote)
        elif remote.get("status") == "failed" and p.status != "paid": p.status = "failed"; db.session.commit()
        db.session.commit()
        return jsonify(status="processed"), 200
    except IntegrityError:
        db.session.rollback(); return jsonify(status="duplicate"), 200
    except Exception as e:
        db.session.rollback(); logger.warning("Tranzak webhook rejected: %s", str(e)[:200])
        return jsonify(error="Webhook non traité"), 500

@tranzak_bp.route("/api/tranzak/status/<reference>")
def status(reference):
    uid = session.get("user_id")
    if not uid: return jsonify(success=False,error="Authentification requise"),401
    p = TranzakPayment.query.filter_by(reference=reference,user_id=uid).first()
    if not p: return jsonify(success=False,error="Paiement introuvable"),404
    if p.status not in {"paid","failed"} and p.transaction_id:
        try:
            v = api("POST","/payments/"+p.transaction_id+"/verify").get("data",{})
            if v.get("status") in {"completed","failed"}:
                remote = api("GET","/payments/"+p.transaction_id).get("data",{})
                if v["status"] == "completed": fulfill(p,remote)
                else: p.status="failed"; db.session.commit()
        except Exception as e: logger.info("Tranzak reconcile deferred: %s",str(e)[:150])
    p = db.session.get(TranzakPayment,p.id)
    return jsonify(success=True,status=p.status,plan_type=p.plan_type,amount=str(p.amount or p.requested_amount),currency=p.currency or p.requested_currency)

@tranzak_bp.route("/payment/success")
@tranzak_bp.route("/payment/pending")
def return_pending():
    ref = json.dumps(request.args.get("reference",""))
    return """<!doctype html><meta name="viewport" content="width=device-width,initial-scale=1"><title>Vérification</title><main style="font:16px system-ui;max-width:620px;margin:12vh auto;padding:24px"><h1>Vérification du paiement</h1><p id="s">Vérification en cours…</p></main><script>(async()=>{const ref=%s;const el=document.getElementById('s');for(let i=0;i<24;i++){try{const r=await fetch('/api/tranzak/status/'+encodeURIComponent(ref));const d=await r.json();if(d.status==='paid'){el.textContent='Paiement confirmé, abonnement activé.';return}if(d.status==='failed'){el.textContent='Paiement échoué. Vous pouvez réessayer.';return}el.textContent='Paiement en attente de confirmation…';}catch(e){el.textContent='Vérification temporairement indisponible…'}await new Promise(resolve=>setTimeout(resolve,5000));}el.textContent='Le paiement est toujours en attente. Vous pouvez actualiser cette page ultérieurement.';})();</script>""" % ref

@tranzak_bp.route("/payment/cancel")
def cancel(): return redirect("/pricing?payment_canceled=true")
