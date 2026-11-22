# Correctif : un utilisateur suspendu se connecte, puis est redirigé vers la page de suspension

Remplacer 3 fichiers (mêmes chemins) :
- account_moderation.py
- email_auth.py
- templates/suspended.html

Comportement : connexion normale (e-mail + code, GitHub, GitLab...) -> redirection vers /suspended. Tant que la suspension
est active, TOUTES les autres pages et API répondent par une redirection vers /suspended (ou 403 en JSON). Seuls /suspended,
la déconnexion et l'envoi d'un message à l'équipe restent accessibles. À la fin de la suspension, la page renvoie vers le dashboard.
(Le petit ajout fait avant dans templates/conect.html n'est plus utilisé ; il est inoffensif, inutile de le modifier.)
