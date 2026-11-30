"""Transactional confirmation emails for successful Mindus Forge payments."""
from datetime import datetime
from html import escape
from models import User
import mailer
from payments_handlers import PLAN_NAMES, PACKS_CATALOG


def send_payment_confirmation(user_id, *, kind, plan_type=None, pack_type=None,
                             amount_cents=None, currency=None, reference=None,
                             period_end=None, provider='Stripe'):
    user = User.query.get(user_id)
    if not user:
        return False
    recipient = getattr(user, 'custom_email', None) or getattr(user, 'email', None)
    if not recipient or not mailer.is_configured():
        return False
    name = getattr(user, 'name', None) or 'Client'
    if kind == 'credit_pack':
        pack = PACKS_CATALOG.get(pack_type, {})
        title = pack.get('name') or pack_type or 'Pack de crédits'
        credits = pack.get('credits', '')
        detail = f"Pack de crédits : {title} ({credits} crédits)" if credits else f"Pack de crédits : {title}"
        subject = 'Paiement confirmé — Pack de crédits Mindus Forge'
    else:
        title = PLAN_NAMES.get(plan_type, plan_type or 'Abonnement')
        detail = f"Abonnement : {title}"
        if kind == 'renewal':
            subject = 'Renouvellement confirmé — Mindus Forge'
        else:
            subject = 'Paiement confirmé — Mindus Forge'
    amount = ''
    if amount_cents is not None:
        try:
            amount = f"{int(amount_cents)/100:.2f} {str(currency or '').upper()}".strip()
        except (ValueError, TypeError):
            amount = str(amount_cents)
    date_text = period_end.strftime('%d/%m/%Y') if isinstance(period_end, datetime) else ''
    rows = [detail, f"Montant payé : {amount}" if amount else '', f"Référence : {reference}" if reference else '',
            f"Votre période se termine le : {date_text}" if date_text and kind != 'credit_pack' else '',
            f"Prestataire : {provider}"]
    rows = [x for x in rows if x]
    text_body = (f"Bonjour {name},\n\nNous confirmons la réussite de votre paiement sur Mindus Forge.\n\n"
                 + '\n'.join(rows) + "\n\nMerci pour votre confiance.\nL'équipe Mindus Forge")
    html_rows = ''.join(f'<li style="margin:8px 0">{escape(x)}</li>' for x in rows)
    html_body = (f'<div style="font-family:Arial,sans-serif;max-width:600px;margin:auto;padding:24px;color:#222">'
                 f'<h2 style="color:#16a34a">Paiement confirmé</h2><p>Bonjour {escape(str(name))},</p>'
                 '<p>Votre paiement a été reçu avec succès. Voici le récapitulatif :</p>'
                 f'<ul style="padding-left:20px">{html_rows}</ul>'
                 '<p>Merci pour votre confiance et bienvenue sur Mindus Forge.</p>'
                 '<p style="color:#777">L’équipe Mindus Forge</p></div>')
    return mailer.send_mail(recipient, subject, text_body, html_body)
