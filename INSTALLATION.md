# Mindus Forge — mise à jour choix Stripe/Tranzak

## Fichiers à remplacer / ajouter
- Remplacer `payments_routes.py` à la racine du backend.
- Remplacer `tranzak_payments.py` à la racine du backend.
- Remplacer `templates/pricing.html`.
- Ajouter `templates/payment_choice.html`.

## Fonctionnement
- Le clic sur un forfait redirige vers une page dédiée, avec choix Stripe ou Tranzak.
- Stripe garde son flux Checkout existant.
- Tranzak permet de sélectionner la méthode activée (MonCash, NatCash, carte), puis redirige vers le checkout externe ou monte le composant carte Tranzak.
- Le blocage côté Stripe qui refusait les paiements lorsque Tranzak était déjà actif est retiré.
- Le blocage côté Tranzak qui refusait le checkout lorsqu'un abonnement Stripe existait est retiré.

## Avant déploiement
1. Faire une sauvegarde des fichiers existants.
2. Vérifier dans l'environnement de déploiement les variables Stripe et Tranzak et `TRANZAK_ENABLED_METHODS`.
3. Déployer les fichiers puis tester en environnement sandbox/test chaque passerelle.
4. Vérifier que les webhooks de Stripe et Tranzak sont configurés et que l'activation d'abonnement est idempotente.

## Important — bascule de fournisseur
Cette mise à jour autorise la souscription immédiate par un autre fournisseur et l'activation du plan choisi. Elle ne désactive ni n'annule automatiquement un contrat de renouvellement Stripe externe existant : une bascule Stripe↔Tranzak peut donc laisser un renouvellement externe actif et entraîner une double facturation future si le client ne l'annule pas. Pour un système de bascule totalement automatique, il faudra une logique explicite d'annulation Stripe / prorata et de réconciliation des périodes.
