# Correctif suspensions de comptes

Copier les 4 fichiers à la racine du projet en respectant les dossiers, puis redéployer (aucune migration à lancer) :

- account_moderation.py
- handlers.py
- email_auth.py
- templates/admin_dashboard.html

## Ce qui est corrigé
1. **Onglet « Suspensions » incomplet** : les comptes désactivés par l'ancien bouton, la case « Active » du formulaire
   d'édition ou l'ancienne route /suspend n'avaient aucun enregistrement. Ils sont maintenant convertis en suspensions
   (au démarrage, à l'ouverture de l'onglet et à la première requête de l'utilisateur) et toutes les routes admin
   créent une vraie suspension.
2. **Lever la suspension** : le bouton du tableau des utilisateurs se base sur l'état réel (suspendu), plus seulement
   sur `is_active`. Le bouton ▶ apparaît donc toujours pour un compte suspendu et lève bien la suspension.
3. **Utilisateur suspendu** : il se connecte normalement puis arrive directement sur `/suspended`
   (connexion e-mail, connexion par code, et GitHub/GitLab/Bitbucket/Indpns). Le garde de modération passe maintenant
   avant l'onboarding et la 2FA, et une connexion OAuth ne réactive plus un compte suspendu.
4. Les comptes « restreints » (blocage complet) ne sont pas touchés.

Non testé en exécution (Flask/SQLAlchemy absents de mon environnement) : tester sur un compte de test après déploiement.
