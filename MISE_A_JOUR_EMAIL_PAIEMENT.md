# Confirmation email après paiement réussi — Mindus Forge

## Fichiers de cette mise à jour
- `payments_email.py` : compose et envoie le reçu de confirmation (HTML et texte).
- `payments_handlers.py` : déclenche l'email après activation d'abonnement Stripe, renouvellement Stripe et paiement d'un pack via Checkout.
- `tranzak_payments.py` : déclenche l'email après fulfillment confirmé par le webhook Tranzak.

## Configuration d'envoi
Cette mise à jour réutilise le module `mailer.py` existant. Configurez dans les variables d'environnement de votre serveur :

- `MAIL_FROM` : expéditeur (ex. `Mindus Forge <notifications@votre-domaine.com>`)
- et **un** fournisseur :
  - Resend : `RESEND_API_KEY`
  - Brevo : `BREVO_API_KEY`
  - SMTP : `SMTP_HOST`, `SMTP_PORT`, `SMTP_USER`, `SMTP_PASSWORD`, et éventuellement `SMTP_SECURITY`
- Facultatif : `MAIL_LOGO_URL` avec une URL HTTPS publique du logo.

Le domaine ou l'adresse expéditeur doit être autorisé/vérifié par votre fournisseur. Les emails ne font pas échouer le traitement du paiement si l'envoi échoue.

## Déploiement
1. Faites une sauvegarde de vos fichiers.
2. Remplacez les deux fichiers existants `payments_handlers.py` et `tranzak_payments.py` par ceux du ZIP (dans le même dossier que `app.py`).
3. Ajoutez `payments_email.py` dans ce même dossier.
4. Vérifiez les variables d'environnement d'email et redémarrez/redéployez le backend.
5. Faites un achat de test et vérifiez la boîte du client ainsi que les logs du serveur.

Le module `mailer.py` et le reste de l'application ne sont pas inclus : ils sont déjà utilisés par le projet.
