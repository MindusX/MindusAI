# Intégration Tranzak — Mindus Forge

## Architecture
- Stripe reste servi par `payments_routes.py` et `payments_handlers.py`.
- Tranzak est isolé dans `tranzak_payments.py` et son blueprint est enregistré dans `app.py`.
- Les paiements et événements sont stockés dans `tranzak_payments` et `tranzak_webhook_events`.
- `models.py` importe ces modèles avant `db.create_all()` ; les deux tables sont créées de façon additive au démarrage.
- Les abonnements payés sont activés via les quotas/crédits existants (`_apply_plan_quotas`) et la notification d'abonnement existante.

## Variables Render
- `TRANZAK_API_KEY`: clé `tk_test_...` créée dans Tranzak > Developer > Website > API keys.
- `TRANZAK_WEBHOOK_SECRET`: secret webhook `whsec_...` de ce Website, visible dans Developer/Webhook settings.
- `TRANZAK_ENABLED_METHODS`: liste séparée par virgules des méthodes effectivement activées sur le Website (`moncash`, `natcash`, `card`). La documentation ne fournit pas d'endpoint de lecture des méthodes activées; cette allowlist doit refléter le tableau de bord.
- `TRANZAK_EUR_USD_RATE` (facultatif): taux appliqué aux prix EUR pour obtenir le montant USD envoyé à Tranzak (ex. `1.08`). Défaut `1`.
- `TRANZAK_BASE_URL`: `https://tranzak.co/api/gateway/v1` (valeur du champ `servers` du contrat OpenAPI consulté).
  La page de création de paiement présente aussi des exemples utilisant `api.tranzak.co`; le contrat OpenAPI et le guide AI indiquent `tranzak.co`. En cas de réponse réseau/404 en sandbox, confirmer l'hôte actif auprès du support Tranzak avant de changer cette valeur.

Ne pas ajouter de clé privée Tranzak au navigateur. `publishable_key` et `client_secret` du paiement carte sont retournés par Tranzak pour cette intention seulement. Aucune variable merchant publishable key distincte n'est nécessaire dans l'intégration décrite.

## Configuration du Website Tranzak
Dans Tranzak > Developer, configurer le Website avec :
- Callback URL: `https://VOTRE-DOMAINE/api/webhooks/tranzak`
- Return URL: `https://VOTRE-DOMAINE/payment/pending`

Le retour utilisateur ne confirme jamais le paiement : la page appelle `/api/tranzak/status/<reference>` qui vérifie l'état côté serveur. La route `/payment/cancel` est disponible pour un lien d'annulation côté site ; le guide Tranzak consulté documente un `return_url` de Website et non un paramètre `cancel_url` dans `POST /payments`.

## Parcours
- Souscription ou pack: l'utilisateur clique sur un forfait ou un pack dans la page Pricing, une carte lui propose Stripe ou Tranzak (`/payments/choose/<plan>` ou `/payments/choose/pack/<pack>`). Stripe garde son Checkout habituel ; Tranzak ouvre la page de paiement dédiée `/tranzak/pay/plan/<plan>` ou `/tranzak/pay/pack/<pack>` (style Stripe).
- Tranzak: le serveur calcule le prix à partir de `PLAN_AMOUNTS`; le navigateur ne fournit jamais le montant.
- MonCash/NatCash: le serveur enregistre transaction_id, montant et devise réellement renvoyés, puis le navigateur est redirigé vers `payment_url`.
- Carte: le navigateur monte `TranzakCard` avec le `client_secret` et la `publishable_key` retournés par Tranzak.
- Webhook: HMAC-SHA256 sur les octets bruts, comparaison `hmac.compare_digest`, recherche serveur de la transaction, puis vérification API Tranzak avant activation.
- Idempotence: index unique sur transaction_id et event_key, verrouillage SQL de la transaction, et statut `paid` terminal.
- Une période d'abonnement Tranzak est mensuelle. Les paiements anticipés du même forfait prolongent la date d'échéance. Aucun blocage entre fournisseurs : un nouveau paiement Stripe ou Tranzak est accepté immédiatement, même juste après un paiement réussi. Un abonnement Stripe récurrent existant n'est pas annulé automatiquement (voir INSTALLATION.md).

## Annulation
- `POST /api/tranzak/cancel {reference}` : annule un paiement encore ouvert du compte connecté. Le serveur interroge d'abord Tranzak : si le paiement est déjà encaissé, il est activé et l'annulation est refusée (409).
- Changer de forfait, de pack ou de méthode annule automatiquement le paiement ouvert précédent au lieu de renvoyer « un paiement est déjà en cours ».
- Un paiement marqué « canceled » mais finalement encaissé reste honoré (webhook ou rapprochement, pendant 24 h).
- Tranzak ne documente pas d'API d'annulation : l'annulation est faite côté Mindus Forge.

## Rapprochement
Configurer un Render Cron Job sur le même dépôt avec la commande `python tranzak_reconcile.py` (idéalement chaque minute). Le script vérifie jusqu'à 100 transactions en attente (ou annulées depuis moins de 24 h) et réconcilie via `POST /payments/{id}/verify` puis `GET /payments/{id}`. Cela couvre notamment MonCash Sandbox, qui ne déclenche pas de webhook.

## Limites explicites
- Seules les méthodes inscrites dans `TRANZAK_ENABLED_METHODS` sont affichées et acceptées. La documentation ne fournit pas d'endpoint listant les méthodes activées; renseignez cette allowlist à partir du tableau de bord. Tranzak peut encore rejeter une méthode non activée ou une carte non approuvée.
- Les forfaits Mindus Forge utilisent le catalogue de prix USD; MonCash/NatCash demandent USD et Tranzak renvoie le montant HTG réellement converti. L'interface demande confirmation sur la base de la réponse réelle de Tranzak.
- Les packs de crédits sont tarifés en EUR dans `credits_wallet.py`. Tranzak ne documente que USD et HTG : le serveur envoie le montant en USD, après application de `TRANZAK_EUR_USD_RATE` (défaut 1 = même nombre que le prix EUR). Les packs sont enregistrés avec `plan_type = "pack:<pack_type>"` et créditent le portefeuille via `credits_wallet.grant_credits` (clé anti-doublon `tranzak_pack:<référence>`).
- Tranzak ne fournit pas ici d'abonnement récurrent automatique. Un nouveau paiement doit être effectué à chaque renouvellement.
- L'API Tranzak ne documente pas de clé d'idempotence. Le serveur réutilise un checkout encore ouvert pour le même utilisateur/forfait/méthode pendant 20 minutes, mais les timeouts pendant une création doivent être surveillés.

## Sandbox — scénarios officiels
- MonCash: la création sandbox renvoie une URL simulée qui ne réalise pas le paiement; appeler `POST /payments/{id}/verify` pour confirmer. Aucun webhook sandbox MonCash.
- NatCash: ouvrir `payment_url` (ou appeler verify); le parcours via URL peut produire un webhook. Minimum documenté: 20 HTG.
- Carte: tester avec widget officiel et cartes de test, dont `4242 4242 4242 4242`; carte refusée de test `4000 0000 0000 0002`.
- Signature: POSTer un corps JSON signé avec le secret test; corps altéré doit obtenir 403; événement répété ne doit activer qu'une fois.
- Tester aussi retour client sans preuve, montant/devise/référence incohérents et méthodes non activées.

## Statut des vérifications locales
Les fichiers Python modifiés ont passé `py_compile`, le template Pricing a passé le parseur Jinja2 et le nouveau JavaScript a passé `node --check`. Les tests Flask/SQLAlchemy et les transactions sandbox n'ont pas pu être exécutés dans cet environnement de travail : les dépendances Flask/Flask-SQLAlchemy ne sont pas installées ici et aucune clé `TRANZAK_API_KEY` n'est disponible dans le processus. Aucune transaction réelle ou sandbox n'est déclarée comme testée.
