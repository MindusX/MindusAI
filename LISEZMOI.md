# Code de confirmation par e-mail à la connexion

Fichiers (à copier à la racine du projet, mêmes chemins) :
- mailer.py              -> e-mail du code + mot de passe d'application Gmail sans espaces
- email_auth.py          -> connexion en 2 étapes + routes /auth/email/login/{verify,resend,cancel}
- templates/conect.html  -> étape « saisir le code » dans la page de connexion

Aucune migration, aucune nouvelle dépendance, app.py inchangé.

## Variables d'environnement Render (Environment)
SMTP_HOST       = smtp.gmail.com
SMTP_PORT       = 587
SMTP_SECURITY   = starttls
SMTP_USER       = indpnsai@gmail.com
SMTP_PASSWORD   = <mot de passe d'application Google à 16 caractères>
MAIL_FROM       = Mindus Forge <indpnsai@gmail.com>

Optionnel : EMAIL_LOGIN_CODE=0 désactive le code (connexion directe, utile si l'envoi tombe en panne).
Ne PAS définir RESEND_API_KEY (il est prioritaire sur SMTP).

## IMPORTANT : Render gratuit bloque le SMTP
Les services web gratuits Render bloquent les ports 25, 465 et 587 depuis le 26/09/2025.
Il faut une instance payante, sinon l'envoi échoue (connexion impossible avec un message d'erreur).
Alternative gratuite : Resend (HTTPS, déjà géré par mailer.py) :
RESEND_API_KEY=re_xxx et MAIL_FROM="Mindus Forge <no-reply@ton-domaine.com>" (domaine vérifié chez Resend).

## Si le SMTP Gmail échoue sur Render gratuit : Brevo (HTTPS, gratuit)
1. Compte sur brevo.com -> Senders -> ajouter indpnsai@gmail.com -> cliquer le lien de validation reçu.
2. SMTP & API -> API Keys -> créer une clé (xkeysib-...).
3. Render : BREVO_API_KEY=<la clé> et MAIL_FROM=Mindus Forge <indpnsai@gmail.com>
   Supprimer (ou laisser, ignorées) SMTP_*. Ne pas définir RESEND_API_KEY.
Les logs Render affichent maintenant la vraie cause : ligne « mailer: envoi impossible (...) ».
