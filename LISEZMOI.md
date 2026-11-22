# Mise à jour : appareil de confiance, code pour les clés API, bannière Git

Copier chaque fichier au même chemin dans le projet (action_codes.py est NOUVEAU, à la racine).
Aucune migration, aucune nouvelle dépendance, app.py inchangé.

1. Connexion e-mail : le code n'est demandé que sur un nouvel appareil (case « ne plus demander sur cet appareil » cochée par défaut,
   cookie signé 60 jours ; TRUSTED_DEVICE_DAYS pour changer). Changer de mot de passe invalide tous les appareils de confiance.
2. Création d'une clé API : code envoyé par e-mail à TOUS les comptes ayant une adresse réelle (custom_email, ou e-mail non factice).
   Les adresses factices OAuth (…@users.noreply.github.com, @indpns.local, @gitlab.com, @bitbucket.org, @mindusforge.dev) sont ignorées :
   sans adresse réelle, la clé se crée sans code. EMAIL_ACTION_CODE=0 désactive ce code.
3. Dashboard : la bannière « No Git platform connected » défile avec la page.

Variables Render inchangées (BREVO_API_KEY, MAIL_FROM ; MAIL_LOGO_URL optionnelle).
