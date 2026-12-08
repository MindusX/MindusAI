# Envoi des codes VIP par e-mail + suppression de comptes (admin)

## Nouveautés
1. Onglet VIP
   - Après « Generate Code » : champ e-mail, message facultatif, bouton « Send by email ».
   - Tableau des codes : icône « avion » pour envoyer ou renvoyer un code encore utilisable.
   - Un code assigné ne peut être envoyé qu'à son adresse.
2. Onglet Users
   - Bouton « Delete » à côté de « Suspend ». Confirmation : taper l'e-mail du compte.
   - Réservé au Super Admin. Le Super Admin et son propre compte ne peuvent pas être supprimés.
   - Suppression définitive (account_deletion.py, déjà présent) : données effacées, abonnement Stripe annulé.

## Corrections liées
- L'autocomplétion VIP n'injecte plus l'e-mail dans un `onclick` (faille d'injection de code).
- Un code assigné vise l'adresse principale du compte (celle vérifiée à l'activation).
- La suppression affiche maintenant les erreurs au lieu d'annoncer toujours un succès.

## Variables d'environnement
- `ADMIN_EMAIL` : ton adresse (Super Admin).
- `MAIL_FROM` + `RESEND_API_KEY` ou `BREVO_API_KEY` ou `SMTP_HOST` (+ `SMTP_USER`, `SMTP_PASSWORD`).
- `BASE_URL` : adresse publique du site, utilisée pour le lien `/vip` dans l'e-mail.

## Fichiers modifiés
- `admin_routes.py`
- `mailer.py`
- `payments_handlers.py`
- `templates/admin_dashboard.html`

Aucune migration de base de données.

## À vérifier après déploiement
1. Envoyer un code VIP à ta propre adresse, puis l'activer sur `/vip`.
2. Créer un compte de test, puis le supprimer depuis l'onglet Users.
