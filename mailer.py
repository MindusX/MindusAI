"""
mailer.py
=========
Envoi d'e-mails transactionnels (vérification d'adresse, mot de passe oublié). Facultatif : sans configuration,
`is_configured()` est faux et le site fonctionne sans e-mails (l'inscription marche, mais ni vérification ni
réinitialisation du mot de passe par e-mail).

Deux fournisseurs possibles (variables d'environnement) :

  1) API Resend (recommandé, un simple appel HTTPS) :
       RESEND_API_KEY=re_xxx            MAIL_FROM="Mindus Forge <no-reply@ton-domaine.com>"
     (le domaine d'envoi doit être vérifié chez Resend)

  1bis) API Brevo (gratuit, HTTPS, sans domaine : il suffit de valider UNE adresse expéditeur dans Brevo) :
       BREVO_API_KEY=xkeysib-xxx        MAIL_FROM="Mindus Forge <adresse-validée@gmail.com>"

  2) SMTP classique (Gmail, Brevo, Mailgun, OVH...) :
       SMTP_HOST=smtp.exemple.com   SMTP_PORT=587   SMTP_USER=...   SMTP_PASSWORD=...
       MAIL_FROM="Mindus Forge <no-reply@ton-domaine.com>"    SMTP_SECURITY=starttls|ssl (défaut starttls)

  Exemple Gmail (mot de passe d'application) :
       SMTP_HOST=smtp.gmail.com  SMTP_PORT=587  SMTP_SECURITY=starttls  SMTP_USER=adresse@gmail.com
       SMTP_PASSWORD=<mot de passe d'application à 16 caractères>  MAIL_FROM="Mindus Forge <adresse@gmail.com>"
  ⚠ Render bloque les ports SMTP (25/465/587) sur les services web GRATUITS : il faut une instance payante,
    ou utiliser Resend (HTTPS, aucun port SMTP).

`send_mail()` ne lève jamais d'exception : il retourne True/False.
"""
import html
import json
import logging
import os
import smtplib
import ssl
import urllib.request
from email.message import EmailMessage
from email.utils import parseaddr

logger = logging.getLogger(__name__)


def _from_addr() -> str:
    return os.environ.get('MAIL_FROM', '').strip()


def provider() -> str:
    """'resend', 'smtp' ou '' (non configuré)."""
    if not _from_addr():
        return ''
    if os.environ.get('RESEND_API_KEY', '').strip():
        return 'resend'
    if os.environ.get('BREVO_API_KEY', '').strip():
        return 'brevo'
    if os.environ.get('SMTP_HOST', '').strip():
        return 'smtp'
    return ''


def is_configured() -> bool:
    return bool(provider())


def _clean_header(value: str) -> str:
    """Empêche l'injection d'en-têtes (retours à la ligne)."""
    return ' '.join(str(value or '').replace('\r', ' ').replace('\n', ' ').split())


def send_mail(to: str, subject: str, text_body: str, html_body: str = '', reply_to: str = '') -> bool:
    try:
        to_addr = parseaddr(_clean_header(to))[1]
        if not to_addr or '@' not in to_addr:
            return False
        subject = _clean_header(subject)[:200]
        reply_addr = parseaddr(_clean_header(reply_to))[1] if reply_to else ''
        if reply_addr and '@' not in reply_addr:
            reply_addr = ''
        kind = provider()
        if kind == 'resend':
            return _send_resend(to_addr, subject, text_body, html_body, reply_addr)
        if kind == 'brevo':
            return _send_brevo(to_addr, subject, text_body, html_body, reply_addr)
        if kind == 'smtp':
            return _send_smtp(to_addr, subject, text_body, html_body, reply_addr)
        logger.warning("mailer: aucun fournisseur d'e-mail configuré (RESEND_API_KEY ou SMTP_HOST + MAIL_FROM)")
        return False
    except Exception as e:
        # Le message d'erreur ne contient jamais le mot de passe / la clé : il sert à diagnostiquer (port bloqué, clé refusée...)
        detail = str(e)[:300]
        if hasattr(e, 'read'):
            try:
                detail += ' | ' + e.read().decode('utf-8', 'replace')[:300]
            except Exception:
                pass
        logger.error(f"mailer: envoi impossible ({provider() or 'aucun'}): {type(e).__name__}: {detail}")
        return False


def _send_resend(to_addr, subject, text_body, html_body, reply_to='') -> bool:
    payload = {'from': _from_addr(), 'to': [to_addr], 'subject': subject, 'text': text_body}
    if reply_to:
        payload['reply_to'] = reply_to
    if html_body:
        payload['html'] = html_body
    req = urllib.request.Request(
        'https://api.resend.com/emails', data=json.dumps(payload).encode('utf-8'), method='POST',
        headers={'Authorization': f"Bearer {os.environ['RESEND_API_KEY'].strip()}",
                 'Content-Type': 'application/json', 'User-Agent': 'mindus-forge/1.0'})
    with urllib.request.urlopen(req, timeout=15) as resp:
        ok = 200 <= resp.status < 300
    if not ok:
        logger.error("mailer: Resend a refusé l'envoi")
    return ok


def _send_brevo(to_addr, subject, text_body, html_body, reply_to='') -> bool:
    """API HTTPS de Brevo (port 443 : fonctionne sur Render gratuit). L'expéditeur MAIL_FROM doit être validé dans Brevo."""
    name, addr = parseaddr(_from_addr())
    sender = {'email': addr}
    if name:
        sender['name'] = name
    payload = {'sender': sender, 'to': [{'email': to_addr}], 'subject': subject, 'textContent': text_body}
    if reply_to:
        payload['replyTo'] = {'email': reply_to}
    if html_body:
        payload['htmlContent'] = html_body
    req = urllib.request.Request(
        'https://api.brevo.com/v3/smtp/email', data=json.dumps(payload).encode('utf-8'), method='POST',
        headers={'api-key': os.environ['BREVO_API_KEY'].strip(), 'Content-Type': 'application/json',
                 'Accept': 'application/json', 'User-Agent': 'mindus-forge/1.0'})
    with urllib.request.urlopen(req, timeout=15) as resp:
        ok = 200 <= resp.status < 300
    if not ok:
        logger.error("mailer: Brevo a refusé l'envoi")
    return ok


def _send_smtp(to_addr, subject, text_body, html_body, reply_to='') -> bool:
    msg = EmailMessage()
    msg['From'] = _from_addr()
    if reply_to:
        msg['Reply-To'] = reply_to
    msg['To'] = to_addr
    msg['Subject'] = subject
    msg.set_content(text_body)
    if html_body:
        msg.add_alternative(html_body, subtype='html')
    host = os.environ['SMTP_HOST'].strip()
    port = int(os.environ.get('SMTP_PORT', '587'))
    user = os.environ.get('SMTP_USER', '').strip()
    password = os.environ.get('SMTP_PASSWORD', '').replace(' ', '').strip()   # Gmail affiche le code par blocs de 4
    security = os.environ.get('SMTP_SECURITY', 'starttls').strip().lower()
    ctx = ssl.create_default_context()
    if security == 'ssl':
        server = smtplib.SMTP_SSL(host, port, timeout=15, context=ctx)
    else:
        server = smtplib.SMTP(host, port, timeout=15)
        if security == 'starttls':
            server.starttls(context=ctx)
    try:
        if user:
            server.login(user, password)
        server.send_message(msg)
    finally:
        try:
            server.quit()
        except Exception:
            pass
    return True


# ------------------------------------------------------------------
# Modèles d'e-mails (texte + HTML sobre)
# ------------------------------------------------------------------
def _logo_html(logo_url: str = '') -> str:
    """Logo en tête d'e-mail. L'URL doit être publique et en https (les clients mail ne lisent pas les fichiers locaux).
    Par défaut : MAIL_LOGO_URL ; sans URL, aucun logo."""
    url = (logo_url or os.environ.get('MAIL_LOGO_URL', '')).strip()
    if not url.lower().startswith('https://'):
        return ''
    return (f'<p style="margin:0 0 18px"><img src="{html.escape(url)}" alt="Mindus Forge" width="44" '
            f'style="display:block;width:44px;height:auto;border:0"></p>')


def _layout(title: str, intro: str, button_label: str, url: str, outro: str) -> str:
    t, i, b, u, o = (html.escape(x) for x in (title, intro, button_label, url, outro))
    return (f'<div style="font-family:Inter,Arial,sans-serif;max-width:480px;margin:0 auto;padding:24px;color:#111">'
            f'{_logo_html()}<h2 style="margin:0 0 12px;font-size:20px">{t}</h2>'
            f'<p style="line-height:1.55;margin:0 0 20px">{i}</p>'
            f'<p style="margin:0 0 20px"><a href="{u}" style="background:#111;color:#fff;text-decoration:none;'
            f'padding:12px 20px;border-radius:4px;font-weight:700;display:inline-block">{b}</a></p>'
            f'<p style="line-height:1.55;color:#555;font-size:13px;margin:0">{o}</p></div>')


def send_verification_email(to: str, first_name: str, url: str) -> bool:
    name = _clean_header(first_name) or 'there'
    subject = 'Confirm your email address · Mindus Forge'
    text = (f"Hi {name},\n\nConfirm your email address to activate your Mindus Forge account:\n{url}\n\n"
            "This link is valid for 7 days. If you did not create an account, you can ignore this message.")
    body = _layout('Confirm your email address', f'Hi {name}, confirm your email address to activate your account.',
                   'Confirm my email', url, 'This link is valid for 7 days. If you did not create an account, ignore this message.')
    return send_mail(to, subject, text, body)


def send_reset_email(to: str, first_name: str, url: str) -> bool:
    name = _clean_header(first_name) or 'there'
    subject = 'Reset your password · Mindus Forge'
    text = (f"Hi {name},\n\nUse this link to choose a new password:\n{url}\n\n"
            "It is valid for 1 hour and works once. If you did not ask for this, ignore this message: your password has not changed.")
    body = _layout('Reset your password', f'Hi {name}, use the button below to choose a new password.',
                   'Choose a new password', url, 'Valid for 1 hour, works once. If you did not ask for this, ignore this message.')
    return send_mail(to, subject, text, body)


def send_login_code_email(to: str, first_name: str, code: str, minutes: int = 10, logo_url: str = '') -> bool:
    """Code de confirmation de connexion (à recopier sur la plateforme, pas de lien)."""
    name = _clean_header(first_name) or 'there'
    code = ''.join(ch for ch in str(code) if ch.isdigit())[:8]
    subject = f'{code} is your sign-in code · Mindus Forge'
    text = (f"Hi {name},\n\nYour Mindus Forge sign-in code is: {code}\n\n"
            f"Copy it and enter it on the sign-in page. It is valid for {minutes} minutes and works once.\n"
            "If you did not try to sign in, ignore this message and consider changing your password. "
            "Never share this code with anyone.")
    n, c = html.escape(name), html.escape(code)
    body = (f'<div style="font-family:Inter,Arial,sans-serif;max-width:480px;margin:0 auto;padding:24px;color:#111">'
            f'{_logo_html(logo_url)}<h2 style="margin:0 0 12px;font-size:20px">Your sign-in code</h2>'
            f'<p style="line-height:1.55;margin:0 0 20px">Hi {n}, copy this code and enter it on the Mindus Forge sign-in page.</p>'
            f'<p style="margin:0 0 20px;text-align:center"><span style="display:inline-block;background:#f3f4f6;border:1px solid #e5e7eb;'
            f'border-radius:6px;padding:14px 22px;font-family:Consolas,Menlo,monospace;font-size:32px;font-weight:700;'
            f'letter-spacing:8px;color:#111;user-select:all">{c}</span></p>'
            f'<p style="line-height:1.55;color:#555;font-size:13px;margin:0">Valid for {int(minutes)} minutes, works once. '
            f'If you did not try to sign in, ignore this message and consider changing your password. Never share this code.</p></div>')
    return send_mail(to, subject, text, body)


def send_account_deleted_email(to: str, first_name: str, by_admin: bool = False) -> bool:
    """Confirmation envoyée à l'utilisateur quand son compte vient d'être supprimé (par lui ou par un administrateur)."""
    name = _clean_header(first_name) or 'there'
    subject = 'Your account has been deleted · Mindus Forge'
    who = 'by an administrator' if by_admin else 'at your request'
    text = (f"Hi {name},\n\nYour Mindus Forge account has been permanently deleted {who}, along with its data. "
            "Any active subscription has been cancelled.\n\n"
            "If you did not expect this, please contact the Mindus Forge team. You are welcome to create a new account at any time.")
    n, w = html.escape(name), html.escape(who)
    body = (f'<div style="font-family:Inter,Arial,sans-serif;max-width:480px;margin:0 auto;padding:24px;color:#111">'
            f'{_logo_html()}<h2 style="margin:0 0 12px;font-size:20px">Your account has been deleted</h2>'
            f'<p style="line-height:1.55;margin:0 0 16px">Hi {n}, your Mindus Forge account has been permanently deleted {w}, '
            f'along with its data. Any active subscription has been cancelled.</p>'
            f'<p style="line-height:1.55;color:#555;font-size:13px;margin:0">If you did not expect this, please contact the '
            f'Mindus Forge team. You are welcome to create a new account at any time.</p></div>')
    return send_mail(to, subject, text, body)


def send_action_code_email(to: str, first_name: str, code: str, action: str, minutes: int = 10, logo_url: str = '') -> bool:
    """Code de confirmation pour une action sensible (ex. « create an API key »)."""
    name = _clean_header(first_name) or 'there'
    action = _clean_header(action)[:80] or 'confirm this action'
    code = ''.join(ch for ch in str(code) if ch.isdigit())[:8]
    subject = f'{code} is your confirmation code · Mindus Forge'
    text = (f"Hi {name},\n\nYour Mindus Forge confirmation code to {action} is: {code}\n\n"
            f"Enter it on the page where you started. It is valid for {minutes} minutes and works once.\n"
            "If this was not you, ignore this message and change your password: someone may have access to your session. "
            "Never share this code.")
    n, c, a = html.escape(name), html.escape(code), html.escape(action)
    body = (f'<div style="font-family:Inter,Arial,sans-serif;max-width:480px;margin:0 auto;padding:24px;color:#111">'
            f'{_logo_html(logo_url)}<h2 style="margin:0 0 12px;font-size:20px">Confirmation code</h2>'
            f'<p style="line-height:1.55;margin:0 0 20px">Hi {n}, enter this code to {a}.</p>'
            f'<p style="margin:0 0 20px;text-align:center"><span style="display:inline-block;background:#f3f4f6;border:1px solid #e5e7eb;'
            f'border-radius:6px;padding:14px 22px;font-family:Consolas,Menlo,monospace;font-size:32px;font-weight:700;'
            f'letter-spacing:8px;color:#111;user-select:all">{c}</span></p>'
            f'<p style="line-height:1.55;color:#555;font-size:13px;margin:0">Valid for {int(minutes)} minutes, works once. '
            f'If this was not you, ignore this message and change your password. Never share this code.</p></div>')
    return send_mail(to, subject, text, body)


def send_vip_code_email(to: str, first_name: str, code: str, plan_label: str, credits: int, url: str,
                        expires_at=None, remaining_uses: int = 1, personal: bool = False,
                        message: str = '') -> bool:
    """Code VIP envoyé par un administrateur à un utilisateur.
    expires_at : datetime UTC ou None. personal : le code est réservé à l'adresse destinataire."""
    name = _clean_header(first_name) or 'there'
    code = _clean_header(code)[:50]
    plan_label = _clean_header(plan_label)[:40]
    message = str(message or '').replace('\r', '').strip()[:500]
    expiry = f"Valid until {expires_at.strftime('%B %d, %Y at %H:%M')} UTC." if expires_at else 'This code has no expiration date.'
    uses = 'It can be used once.' if remaining_uses <= 1 else f'It can be used {int(remaining_uses)} more times.'
    reserved = ' It is reserved for this email address: sign in with it to activate.' if personal else ''
    credit_line = f' with {int(credits):,} credits' if credits else ''
    steps = f'Sign in, open the VIP page, enter your code, then select the {plan_label} plan and activate it.'
    subject = f'Your {plan_label} code · Mindus Forge'
    text = (f"Hi {name},\n\nHere is your Mindus Forge {plan_label} code{credit_line}:\n\n{code}\n\n"
            + (f"{message}\n\n" if message else '')
            + f"{steps}\n{url}\n\n{expiry} {uses}{reserved}")
    n, c, p, u = (html.escape(x) for x in (name, code, plan_label, url))
    note = (f'<p style="line-height:1.55;margin:0 0 20px;padding:10px 14px;border-left:3px solid #111;background:#f9fafb">'
            f'{html.escape(message).replace(chr(10), "<br>")}</p>') if message else ''
    body = (f'<div style="font-family:Inter,Arial,sans-serif;max-width:480px;margin:0 auto;padding:24px;color:#111">'
            f'{_logo_html()}<h2 style="margin:0 0 12px;font-size:20px">Your {p} code</h2>'
            f'<p style="line-height:1.55;margin:0 0 20px">Hi {n}, here is your Mindus Forge {p} code{credit_line}.</p>'
            f'<p style="margin:0 0 20px;text-align:center"><span style="display:inline-block;background:#f3f4f6;border:1px solid #e5e7eb;'
            f'border-radius:6px;padding:14px 18px;font-family:Consolas,Menlo,monospace;font-size:20px;font-weight:700;'
            f'letter-spacing:1px;color:#111;user-select:all">{c}</span></p>'
            f'{note}<p style="line-height:1.55;margin:0 0 20px">{html.escape(steps)}</p>'
            f'<p style="margin:0 0 20px"><a href="{u}" style="background:#111;color:#fff;text-decoration:none;'
            f'padding:12px 20px;border-radius:4px;font-weight:700;display:inline-block">Activate my VIP code</a></p>'
            f'<p style="line-height:1.55;color:#555;font-size:13px;margin:0">{html.escape(expiry + " " + uses + reserved)}</p></div>')
    return send_mail(to, subject, text, body)

