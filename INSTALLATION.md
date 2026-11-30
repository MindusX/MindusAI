# Mindus Forge — Paiements Stripe + Tranzak (forfaits ET packs)

## Fichiers à remplacer / ajouter (à la racine du projet, mêmes dossiers que dans ce zip)
| Fichier | Action |
|---|---|
| `payments_routes.py` | remplacer |
| `tranzak_payments.py` | remplacer |
| `tranzak_reconcile.py` | remplacer (Cron Render) |
| `templates/pricing.html` | remplacer |
| `templates/payment_choice.html` | remplacer (plus d'emoji, vraies icônes) |
| `templates/tranzak_checkout.html` | **ajouter** (nouvelle page de paiement style Stripe) |
| `templates/tranzak_status.html` | **ajouter** (page de suivi après paiement) |
| `TRANZAK-INTEGRATION.md` | remplacer (documentation à jour) |

Aucune migration de base de données. Aucune nouvelle dépendance.

## Ce qui change
1. **Paiement immédiat, sans blocage.** Après un paiement, l'utilisateur peut en lancer un autre tout de suite, par Stripe ou par Tranzak. Le message « Un abonnement Tranzak est déjà actif. Attendez son échéance… » n'existe plus : si vous le voyez encore, votre serveur exécute un ancien `payments_routes.py` — redéployez celui de ce zip.
2. **Packs de crédits via Tranzak.** Clic sur un pack → carte « Stripe ou Tranzak ». Les crédits sont ajoutés une seule fois (clé anti-doublon), un email de confirmation est envoyé.
3. **Carte de choix** pour forfaits et packs. Stripe fonctionne exactement comme avant. Tranzak ouvre la nouvelle page `/tranzak/pay/plan/<forfait>` ou `/tranzak/pay/pack/<pack>`.
4. **Nouvelle page Tranzak style Stripe** : barre du haut (retour, logo, badge « Environnement de test » si la clé est `tk_test_…`, Détails), récapitulatif, e-mail, moyens de paiement (Carte bancaire, MonCash, NatCash selon `TRANZAK_ENABLED_METHODS`), bouton Payer, pied « Propulsé par Tranzak ». Mobile et ordinateur.
5. **Vraie annulation** : bouton « Annuler le paiement », flèche retour, et annulation depuis la fenêtre de confirmation du montant HTG. L'annulation est enregistrée côté serveur ; si l'argent a déjà été encaissé, le paiement est activé au lieu d'être annulé.
6. **Changer de forfait/pack/méthode** annule automatiquement le paiement ouvert précédent (fini le « un paiement est déjà en cours »).
7. **Sécurité** : le serveur n'accepte plus que la devise USD pour Tranzak (avant, un appel direct à l'API avec `currency=HTG` aurait facturé le prix en gourdes, soit presque rien).
8. Après un achat de pack par Stripe, le client revient sur `/pricing` avec le message de succès au lieu d'une page JSON brute.

## Variables Render
- Déjà utilisées : `TRANZAK_API_KEY`, `TRANZAK_WEBHOOK_SECRET`, `TRANZAK_ENABLED_METHODS` (ex. `card,moncash,natcash`).
- **Nouvelle, facultative** : `TRANZAK_EUR_USD_RATE` (ex. `1.08`). Les prix du catalogue sont en EUR, Tranzak facture en USD. Par défaut `1` : le même nombre est envoyé en USD (comportement actuel pour les forfaits). Réglez-la si vous voulez que 9 € corresponde à 9,72 $ par exemple.

## Cron Render
`python tranzak_reconcile.py` — inchangé, mais il surveille maintenant aussi les paiements « annulés » depuis moins de 24 h (un client qui paie quand même est honoré).

## À savoir
- **Double facturation Stripe ↔ Tranzak** : payer par Tranzak n'annule pas un abonnement Stripe récurrent existant (et inversement). Un client qui change de fournisseur doit annuler l'ancien contrat Stripe, sinon il sera encore prélevé à l'échéance.
- **Formulaire de carte Tranzak** : les champs numéro / date / code sont affichés par le composant officiel Tranzak (`tranzak-card.js`) dans un cadre stylé comme Stripe ; leur apparence interne dépend de Tranzak.
- Les champs « pays de facturation » et « enregistrer mes informations » de Stripe ne sont pas repris : Tranzak ne les utilise pas.
- L'ancienne fenêtre de confirmation des packs (`packModal`) reste dans `pricing.html` mais n'est plus ouverte : le clic sur un pack mène directement à la carte de choix.

## Tests conseillés (sandbox)
1. Pack → Stripe : le paiement fonctionne comme avant, retour sur `/pricing` avec le message de succès.
2. Pack → Tranzak → carte `4242 4242 4242 4242` : crédits ajoutés une seule fois, email reçu.
3. Forfait payé par Tranzak, puis tout de suite un autre paiement Stripe : accepté.
4. Pack → Tranzak → MonCash → « Annuler ce paiement » : annulé, puis nouveau paiement possible.
5. Fermer l'onglet en plein paiement puis rouvrir : un nouveau paiement démarre sans erreur 409.
