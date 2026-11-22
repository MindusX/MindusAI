# Onboarding du profil après inscription

Parcours : inscription -> vérification e-mail -> **/onboarding** (7 étapes) -> /dashboard

## Installation
Copier les 3 fichiers à la racine du projet (en gardant `templates/`) :
- `onboarding.py`            (nouveau)
- `templates/onboarding.html` (nouveau)
- `app.py`                  (remplace l'ancien : seul un bloc « Onboarding » a été ajouté dans `register_blueprints()`)

Aucune migration à lancer : la table `user_onboarding` se crée toute seule au démarrage.
Les comptes DÉJÀ inscrits sont marqués « legacy » à ce premier démarrage : ils ne verront pas l'onboarding.
Seuls les nouveaux comptes (e-mail, GitHub, GitLab, Bitbucket...) y passent.

## Étapes
1. Nom + lieu (nom obligatoire, pré-rempli)   2. Photo de profil   3. Titre, profession, secteur, à propos
4. Expérience   5. Formation   6. Compétences   7. Open to work, recrutement, qui peut vous contacter
Toutes les étapes sauf la 1 ont un bouton « Skip this step ». « Skip setup for now » (en haut) ignore tout.

## Fonctionnement
- Garde sur GET /dashboard : tant que l'onboarding n'est pas terminé/ignoré, redirection vers /onboarding.
- Compte e-mail non vérifié : pas d'onboarding tant que l'adresse n'est pas vérifiée.
- Les données sont enregistrées avec les API de profil existantes (/api/profile/...).
- En cas d'erreur de base de données, le garde laisse passer (le site n'est jamais bloqué).
