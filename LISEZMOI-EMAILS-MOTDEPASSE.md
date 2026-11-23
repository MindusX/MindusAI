# Correctif e-mails + mot de passe

Copier ces fichiers à la racine du projet (en gardant les dossiers) puis redéployer :
mailer.py, account_deletion.py, handlers.py, email_auth.py, routes.py, templates/parametre.html

⚠ handlers.py et email_auth.py contiennent AUSSI les correctifs de suspension précédents : utilisez ces versions.

1. E-mail à la suppression d'un compte (par l'utilisateur ou par le super admin) : « Your account has been deleted ».
   Envoyé après la suppression réussie ; un échec d'envoi n'annule jamais la suppression. Pas d'envoi si l'e-mail est
   absent/noreply ou si l'envoi d'e-mails n'est pas configuré (RESEND/BREVO/SMTP + MAIL_FROM).
   La suppression par l'admin passe maintenant par la suppression complète (account_deletion), plus par un simple db.delete.
2. Connexion par e-mail manuel : plus aucun e-mail (le code de confirmation n'est plus demandé). L'e-mail n'est envoyé qu'à la
   création du compte. Pour réactiver l'ancien comportement : variable EMAIL_LOGIN_CODE_ON_SIGNIN=1.
3. Paramètres > mot de passe : la route /api/user/change-password ne faisait RIEN (elle répondait « succès » sans rien changer).
   Elle vérifie maintenant le mot de passe actuel, applique les règles (10 caractères min.), limite les tentatives et enregistre
   le nouveau mot de passe. Les comptes GitHub/GitLab/etc. (sans mot de passe) reçoivent un message clair.
Non exécuté ici (Flask/SQLAlchemy absents) : à tester sur un compte de test.
