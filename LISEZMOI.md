# Suspension de comptes + e-mails admin

Copier ces 7 fichiers dans le projet (mêmes chemins). Aucune migration : les tables
`user_suspensions` et `admin_broadcasts` se créent au démarrage.

Nouveaux : account_moderation.py · templates/suspended.html
Modifiés : app.py (enregistre le module ; contient aussi le bloc onboarding précédent, onboarding.py doit être présent)
           email_auth.py (2 petits ajouts dans login) · templates/conect.html (redirige vers /suspended)
           templates/admin_dashboard.html (cumule les changements précédents : crédits + style pro)
           static/css/mf-pro.css

## Admin
- Onglet « Send Email » : tous les utilisateurs ou une sélection (recherche), e-mail et/ou notification
  dans la plateforme, {name} = prénom, test sur sa propre adresse, confirmation, progression, historique.
  Nécessite un fournisseur d'e-mail (RESEND_API_KEY, BREVO_API_KEY ou SMTP_HOST + MAIL_FROM).
- Bouton « suspendre » (liste des utilisateurs) : motif, durée (jusqu'à levée manuelle, 24 h, 3/7/30 jours
  ou date et heure choisies), e-mail à l'utilisateur.
- Onglet « Suspensions » : comptes suspendus, modifier le motif / la date de levée, réactiver, historique.

## Utilisateur suspendu
Après connexion (mot de passe correct, ou GitHub/GitLab) il arrive sur /suspended : motif, date de fin avec
compte à rebours, formulaire pour contacter l'équipe (le message arrive dans « User Messages »).
Levée automatique à l'heure choisie (vérifiée toutes les 60 s et à chaque connexion).
