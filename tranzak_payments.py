"""Paiements Tranzak pour Mindus Forge : abonnements ET packs de crédits.

Routes (toutes dans ce blueprint, sans préfixe) :
  GET  /tranzak/pay/plan/<plan_type>     page de paiement (style Stripe) pour un abonnement
  GET  /tranzak/pay/pack/<pack_type>     page de paiement (style Stripe) pour un pack de crédits
  GET  /api/tranzak/methods              méthodes activées
  POST /api/tranzak/checkout             crée (ou réutilise) le paiement Tranzak
  POST /api/tranzak/cancel               annulation réelle d'un paiement encore ouvert
  GET  /api/tranzak/status/<reference>   état du paiement (vérifié côté serveur)
  POST /api/webhooks/tranzak             webhook signé
  GET  /payment/pending | /payment/success   page de suivi après paiement
  GET  /payment/cancel                   retour boutique

Un pack est stocké dans TranzakPayment.plan_type sous la forme "pack:<pack_type>"
(aucune migration de base de données nécessaire).
"""
import os, uuid, logging, requests, hmac, hashlib, json
from datetime import datetime, timedelta
from dateutil.relativedelta import relativedelta
from decimal import Decimal, ROUND_HALF_UP, InvalidOperation
from flask import Blueprint, request, jsonify, redirect, session, render_template
from sqlalchemy.exc import IntegrityError
from models import db, User, Subscription, TranzakPayment, TranzakWebhookEvent
from handlers import login_required
from payments_handlers import PLAN_AMOUNTS, PLAN_NAMES, PACKS_CATALOG, _apply_plan_quotas
import credits_wallet

logger = logging.getLogger(__name__)
tranzak_bp = Blueprint("tranzak", __name__)

METHODS = {"moncash", "natcash", "card"}
METHOD_LABELS = {"card": "Carte bancaire", "moncash": "MonCash", "natcash": "NatCash"}
PACK_PREFIX = "pack:"
# Paiement encore « ouvert » : l'argent n'a pas (encore) été confirmé.
OPEN_STATUSES = ("creating", "processing", "pending", "requires_payment_method")
# Seule devise acceptée côté serveur : les prix sont calculés par le serveur en USD.
# (Tranzak convertit lui-même en HTG pour MonCash / NatCash.)
CHECKOUT_CURRENCY = "USD"


# ---------------------------------------------------------------------------
# Catalogue : abonnement ou pack -> montant calculé UNIQUEMENT côté serveur
# ---------------------------------------------------------------------------
def enabled_methods():
    configured = {m.strip().lower() for m in os.getenv("TRANZAK_ENABLED_METHODS", "").split(",") if m.strip()}
    ordered = [m for m in ("card", "moncash", "natcash") if m in configured & METHODS]
    return ordered


def _eur_to_usd_rate():
    """Taux appliqué aux prix du catalogue (en EUR) pour obtenir le montant USD envoyé à Tranzak.
    Variable Render TRANZAK_EUR_USD_RATE (ex. 1.08). Par défaut 1 = même nombre qu'avant."""
    try:
        rate = Decimal(str(os.getenv("TRANZAK_EUR_USD_RATE", "1")).replace(",", ".").strip() or "1")
        return rate if rate > 0 else Decimal("1")
    except (InvalidOperation, ValueError):
        return Decimal("1")


def quote_item(plan_type=None, pack_type=None):
    """Retourne les infos de l'article (abonnement ou pack) ou None s'il est invalide / gratuit."""
    if plan_type and pack_type:
        return None
    if pack_type:
        pack = PACKS_CATALOG.get(pack_type)
        if not pack or int(pack.get("price_cents", 0)) <= 0:
            return None
        cents, kind, key = int(pack["price_cents"]), "pack", pack_type
        stored_type = PACK_PREFIX + pack_type
        name = "Mindus Forge - " + str(pack["name"])
        description = str(pack.get("description") or "")
        credits = int(pack.get("credits") or 0)
    elif plan_type:
        if plan_type not in PLAN_AMOUNTS or int(PLAN_AMOUNTS[plan_type]) <= 0:
            return None
        cents, kind, key = int(PLAN_AMOUNTS[plan_type]), "plan", plan_type
        stored_type = plan_type
        name = "Mindus Forge - " + PLAN_NAMES.get(plan_type, plan_type)
        credits = int(credits_wallet.PLAN_CREDITS.get(plan_type, 0) or 0)
        description = ("Abonnement d'un mois · %d credits" % credits) if credits else "Abonnement d'un mois"
    else:
        return None
    amount = (Decimal(cents) / 100 * _eur_to_usd_rate()).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)
    return {"kind": kind, "id": key, "stored_type": stored_type, "name": name,
            "description": description, "credits": credits, "amount": amount,
            "currency": CHECKOUT_CURRENCY}


def is_pack(plan_type):
    return str(plan_type or "").startswith(PACK_PREFIX)


def _user_email(user):
    email = getattr(user, "custom_email", None) or getattr(user, "email", None) or ""
    return "" if "@users.noreply.github.com" in email else email


def api(method, path, **kwargs):
    key = os.getenv("TRANZAK_API_KEY", "").strip()
    if not key: raise RuntimeError("TRANZAK_API_KEY non configurée")
    base = os.getenv("TRANZAK_BASE_URL", "https://tranzak.co/api/gateway/v1").rstrip("/")
    r = requests.request(method, base + path, headers={"X-Api-Key": key, "Content-Type": "application/json"}, timeout=25, **kwargs)
    try: data = r.json()
    except ValueError: data = {}
    if not r.ok: raise ValueError((data.get("message") or data.get("error") or "Erreur Tranzak")[:250])
    return data


# ---------------------------------------------------------------------------
# Pages
# ---------------------------------------------------------------------------
@tranzak_bp.route("/tranzak/pay/plan/<plan_type>")
@login_required
def pay_plan_page(plan_type):
    return _render_pay_page(quote_item(plan_type=plan_type))


@tranzak_bp.route("/tranzak/pay/pack/<pack_type>")
@login_required
def pay_pack_page(pack_type):
    return _render_pay_page(quote_item(pack_type=pack_type))


def _render_pay_page(item):
    if not item:
        return redirect("/pricing")
    user = db.session.get(User, int(session.get("user_id")))
    if not user:
        return redirect("/connect")
    return render_template(
        "tranzak_checkout.html",
        item=item,
        methods=enabled_methods(),
        method_labels=METHOD_LABELS,
        email=_user_email(user),
        test_mode=os.getenv("TRANZAK_API_KEY", "").strip().startswith("tk_test"),
    )


@tranzak_bp.route("/api/tranzak/methods", methods=["GET"])
def methods():
    return jsonify(success=True, methods=enabled_methods(), configured=bool(enabled_methods()))


# ---------------------------------------------------------------------------
# Activation (idempotente)
# ---------------------------------------------------------------------------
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
    # Un paiement confirmé par Tranzak est TOUJOURS honoré, même si l'utilisateur
    # l'avait marqué « annulé » entre-temps (l'argent a été encaissé).
    locked_user = User.query.filter_by(id=payment.user_id).with_for_update().first()
    if not locked_user:
        raise ValueError("Utilisateur de la transaction introuvable")
    p = TranzakPayment.query.filter_by(id=payment.id).with_for_update().first()
    if not p:
        raise ValueError("Paiement introuvable")
    if p.status == "paid": return True
    if is_pack(p.plan_type):
        return _fulfill_pack(p)
    return _fulfill_plan(p)


def _fulfill_plan(p):
    sub = Subscription.query.filter_by(user_id=p.user_id).with_for_update().first()
    if not sub:
        sub = Subscription(user_id=p.user_id); db.session.add(sub); db.session.flush()
    now = datetime.utcnow()
    # Un renouvellement payé avant l'échéance prolonge le même forfait au lieu de le raccourcir.
    period_start = sub.current_period_end if (
        sub.plan_status == "active" and sub.plan_type == p.plan_type
        and sub.current_period_end and sub.current_period_end > now
    ) else now
    sub.plan_type, sub.plan_status = p.plan_type, "active"
    sub.current_period_start, sub.current_period_end = period_start, period_start + relativedelta(months=1)
    sub.canceled_at, sub.api_calls_count = None, 0
    _apply_plan_quotas(sub, p.plan_type, period_key=p.reference, reason="plan_activation")
    p.subscription_id, p.status, p.paid_at = sub.id, "paid", now
    period_end = sub.current_period_end
    db.session.commit()
    try:
        from notification_handlers import create_subscription_notification
        create_subscription_notification(p.user_id, p.plan_type, "activated",
            details={"provider": "tranzak", "reference": p.reference})
    except Exception as notify_error:
        logger.info("Tranzak subscription notification deferred: %s", str(notify_error)[:160])
    _send_receipt(p, period_end=period_end)
    return True


def _fulfill_pack(p):
    pack_type = p.plan_type[len(PACK_PREFIX):]
    pack = PACKS_CATALOG.get(pack_type)
    if not pack:
        raise ValueError("Pack introuvable : " + pack_type)
    from payments_handlers import _ensure_subscription_exists
    if not _ensure_subscription_exists(p.user_id):
        raise ValueError("Portefeuille de crédits introuvable")
    # Crédits d'abord (clé anti-doublon), statut « paid » ensuite : jamais « payé sans crédits ».
    res = credits_wallet.grant_credits(
        p.user_id, int(pack["credits"]), "tranzak_pack", ref=p.reference,
        idem_key="tranzak_pack:" + p.reference,
        meta={"pack_type": pack_type, "provider": "tranzak", "amount": str(p.amount), "currency": p.currency})
    if not res.get("ok"):
        raise ValueError("Ajout des crédits impossible")
    p = TranzakPayment.query.filter_by(id=p.id).with_for_update().first()
    if p.status == "paid":        # un autre traitement simultané a déjà terminé : pas de second reçu
        db.session.commit()
        return True
    p.status, p.paid_at = "paid", datetime.utcnow()
    db.session.commit()
    _send_receipt(p)
    return True


def _send_receipt(p, period_end=None):
    try:
        from payments_email import send_payment_confirmation
        cents = int((Decimal(str(p.amount)) * 100).to_integral_value())
        if is_pack(p.plan_type):
            send_payment_confirmation(p.user_id, kind="credit_pack", pack_type=p.plan_type[len(PACK_PREFIX):],
                amount_cents=cents, currency=p.currency, reference=p.reference, provider="Tranzak")
        else:
            send_payment_confirmation(p.user_id, kind="subscription", plan_type=p.plan_type,
                amount_cents=cents, currency=p.currency, reference=p.reference,
                period_end=period_end, provider="Tranzak")
    except Exception as email_error:
        logger.info("Tranzak receipt email deferred: %s", str(email_error)[:160])


# ---------------------------------------------------------------------------
# Création du paiement
# ---------------------------------------------------------------------------
def _payment_json(p, reused=False):
    return jsonify(success=True, reference=p.reference, transaction_id=p.transaction_id,
        amount=str(p.amount or p.requested_amount), currency=p.currency or p.requested_currency,
        payment_url=p.payment_url, client_secret=p.client_secret, publishable_key=p.publishable_key,
        payment_intent_id=p.payment_intent_id, reused=reused)


@tranzak_bp.route("/api/tranzak/checkout", methods=["POST"])
def checkout():
    uid = session.get("user_id")
    if not uid: return jsonify(success=False, error="Authentification requise"), 401
    d = request.get_json(silent=True) or {}
    plan, pack = str(d.get("plan_type") or ""), str(d.get("pack_type") or "")
    method = str(d.get("payment_method") or "").lower()
    currency = str(d.get("currency") or CHECKOUT_CURRENCY).upper()
    item = quote_item(plan or None, pack or None)
    if not item: return jsonify(success=False, error="Article de paiement invalide"), 400
    if method not in enabled_methods(): return jsonify(success=False, error="Cette méthode n'est pas configurée comme activée pour le compte Tranzak Mindus Forge."), 400
    # Le prix est calculé en USD par le serveur : toute autre devise (ex. HTG) fausserait le montant.
    if currency != CHECKOUT_CURRENCY: return jsonify(success=False, error="Devise invalide : les prix sont en USD, Tranzak effectue la conversion."), 400
    # Verrou sur la ligne du compte : deux requêtes simultanées du même compte sont sérialisées.
    user = User.query.filter_by(id=int(uid)).with_for_update().first()
    if not user: return jsonify(success=False, error="Utilisateur introuvable"), 404
    amount, stored_type = item["amount"], item["stored_type"]
    open_payments = TranzakPayment.query.filter(
        TranzakPayment.user_id == user.id,
        TranzakPayment.status.in_(OPEN_STATUSES),
        TranzakPayment.created_at >= datetime.utcnow() - timedelta(minutes=20)
    ).order_by(TranzakPayment.created_at.desc()).all()
    # 1) Un paiement ouvert identique (même article, même méthode) est réutilisé : pas de double débit.
    for existing in open_payments:
        if (existing.plan_type == stored_type and existing.payment_method == method
                and existing.status != "creating"
                and (existing.payment_url or (method == "card" and existing.client_secret))):
            db.session.rollback()
            return _payment_json(existing, reused=True)
    # 2) Tout autre paiement ouvert est annulé (changement de forfait / de méthode / de pack) :
    #    l'utilisateur n'est plus bloqué. Si l'ancien est quand même payé, il sera honoré (voir fulfill).
    for existing in open_payments:
        existing.status = "canceled"
    ref = "MF-" + uuid.uuid4().hex
    p = TranzakPayment(user_id=user.id, reference=ref, plan_type=stored_type, payment_method=method,
                       requested_amount=amount, requested_currency=CHECKOUT_CURRENCY, status="creating")
    db.session.add(p); db.session.commit()
    try:
        body = {"amount": float(amount), "currency": CHECKOUT_CURRENCY, "payment_method": method,
          "customer_name": user.name or user.email or "Mindus Forge customer",
          "reference": ref, "description": item["name"],
          "metadata": {"platform": "mindus_forge", "user_id": user.id, "plan_type": stored_type}}
        if user.custom_email or user.email:
            body["customer_email"] = user.custom_email or user.email
        if user.phone:
            body["customer_phone"] = user.phone
        result = api("POST", "/payments", json=body)
        if not result.get("transaction_id"): raise ValueError("transaction_id absent")
        p.transaction_id = str(result["transaction_id"])
        p.amount, p.currency = Decimal(str(result.get("amount", amount))), str(result.get("currency", CHECKOUT_CURRENCY)).upper()
        p.status = str(result.get("status") or "processing")
        p.payment_url, p.client_secret = result.get("payment_url"), result.get("client_secret")
        p.publishable_key, p.payment_intent_id = result.get("publishable_key"), result.get("payment_intent_id")
        db.session.commit()
        if method != "card" and not p.payment_url: raise ValueError("payment_url absent")
        return _payment_json(p)
    except Exception as e:
        db.session.rollback()
        p = TranzakPayment.query.filter_by(reference=ref).first()
        if p: p.status = "failed_to_create"; db.session.commit()
        logger.warning("Tranzak create error: %s", str(e)[:250])
        return jsonify(success=False, error=str(e)[:250]), 502


# ---------------------------------------------------------------------------
# Annulation réelle
# ---------------------------------------------------------------------------
@tranzak_bp.route("/api/tranzak/cancel", methods=["POST"])
def cancel_payment():
    """Annule un paiement encore ouvert du compte connecté.
    Sécurité : on interroge d'abord Tranzak ; si l'argent est déjà encaissé, le paiement est
    honoré (activation) et l'annulation est refusée au lieu de laisser un client « payé sans service »."""
    uid = session.get("user_id")
    if not uid: return jsonify(success=False, error="Authentification requise"), 401
    ref = str((request.get_json(silent=True) or {}).get("reference") or "").strip()[:120]
    if not ref: return jsonify(success=True, canceled=False)
    p = TranzakPayment.query.filter_by(reference=ref, user_id=uid).first()
    if not p: return jsonify(success=False, error="Paiement introuvable"), 404
    if p.status == "paid":
        return jsonify(success=False, paid=True, error="Ce paiement est déjà confirmé : il ne peut plus être annulé."), 409
    if p.transaction_id and p.status in OPEN_STATUSES:
        try:
            v = api("POST", "/payments/" + p.transaction_id + "/verify").get("data", {})
            if v.get("status") == "completed":
                remote = api("GET", "/payments/" + p.transaction_id).get("data", {})
                fulfill(p, remote)
                return jsonify(success=False, paid=True, error="Ce paiement vient d'être confirmé : votre achat est activé."), 409
        except Exception as e:
            logger.info("Tranzak cancel pre-check deferred: %s", str(e)[:150])
            db.session.rollback()
    changed = TranzakPayment.query.filter(
        TranzakPayment.id == p.id, TranzakPayment.status.in_(OPEN_STATUSES)
    ).update({"status": "canceled"}, synchronize_session=False)
    db.session.commit()
    logger.info("Tranzak paiement %s annulé par l'utilisateur %s (%s)", ref, uid, "ok" if changed else "déjà clos")
    return jsonify(success=True, canceled=bool(changed))


# ---------------------------------------------------------------------------
# Webhook / statut / pages de retour
# ---------------------------------------------------------------------------
@tranzak_bp.route("/api/webhooks/tranzak", methods=["POST"])
def webhook():
    raw = request.get_data(cache=False, as_text=False)
    sig, secret = request.headers.get("X-Tranzak-Signature", ""), os.getenv("TRANZAK_WEBHOOK_SECRET", "")
    expected = hmac.new(secret.encode(), raw, hashlib.sha256).hexdigest() if secret else ""
    if not secret or len(sig) != len(expected) or not hmac.compare_digest(sig, expected): return jsonify(error="Signature invalide"), 403
    try:
        ev = json.loads(raw.decode("utf-8")); typ, data = ev.get("event") or request.headers.get("X-Tranzak-Event"), ev.get("data") or {}
        if typ not in {"payment.success", "payment.failed"}: return jsonify(status="ignored"), 200
        txid = str(data.get("transaction_id") or "")
        db.session.add(TranzakWebhookEvent(event_key=typ + ":" + txid, event_type=typ, transaction_id=txid)); db.session.flush()
        p = TranzakPayment.query.filter_by(transaction_id=txid).first()
        if not p: raise ValueError("Transaction inconnue")
        remote = api("GET", "/payments/" + txid).get("data", {})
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
    if not uid: return jsonify(success=False, error="Authentification requise"), 401
    p = TranzakPayment.query.filter_by(reference=reference, user_id=uid).first()
    if not p: return jsonify(success=False, error="Paiement introuvable"), 404
    if p.status not in {"paid", "failed"} and p.transaction_id:
        try:
            v = api("POST", "/payments/" + p.transaction_id + "/verify").get("data", {})
            if v.get("status") in {"completed", "failed"}:
                remote = api("GET", "/payments/" + p.transaction_id).get("data", {})
                if v["status"] == "completed": fulfill(p, remote)
                else: p.status = "failed"; db.session.commit()
        except Exception as e:
            db.session.rollback()
            logger.info("Tranzak reconcile deferred: %s", str(e)[:150])
    p = db.session.get(TranzakPayment, p.id)
    return jsonify(success=True, status=p.status, plan_type=p.plan_type, is_pack=is_pack(p.plan_type),
                   amount=str(p.amount or p.requested_amount), currency=p.currency or p.requested_currency)


@tranzak_bp.route("/payment/success")
@tranzak_bp.route("/payment/pending")
@login_required
def return_pending():
    ref = (request.args.get("reference") or "").strip()[:120]
    if not ref:
        # Tranzak ne renvoie pas toujours la référence : on reprend le dernier paiement du compte.
        last = TranzakPayment.query.filter_by(user_id=session.get("user_id")).order_by(TranzakPayment.created_at.desc()).first()
        ref = last.reference if last else ""
    return render_template("tranzak_status.html", reference=ref)


@tranzak_bp.route("/payment/cancel")
def cancel(): return redirect("/pricing?payment_canceled=true")
