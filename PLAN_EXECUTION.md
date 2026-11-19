# Plan d'exécution Mindus — ce qui est fait dans le code, ce qui reste à faire

## 1. Ce que ce lot de fichiers change

| Phase | Changement | Fichiers |
|---|---|---|
| 0 | `SECRET_KEY` : plus de clé par défaut connue ; clé stable dérivée si la variable manque | `app.py` |
| 0 | Plus de morceaux de secrets (code admin, JWT, VIP…) dans les logs | `app.py` |
| 0 | Code VIP d'environnement : plus de valeur par défaut publique (`MINDUS-VIP-2026-SECRET`), comparaison à temps constant | `vip_routes.py` |
| 0 | Plafonds de dépense IA : global/jour, par utilisateur/jour, plus strict pour les comptes gratuits | `ai_cost.py`, `forge_engine.py`, `credits_wallet.py` |
| 0 | Essai gratuit : 12 crédits UNE fois, jamais remis à l'annulation | `payments_handlers.py` |
| 0 | Stripe : le même paiement ne crédite plus deux fois (webhooks rejoués, 2 événements par achat) | `credits_wallet.py`, `payments_handlers.py` |
| 1 | Coût IA réel enregistré par appel (modèle, tokens, €) + rapport `/admin/api/ai-cost-report` | `ai_cost.py`, `models_wallet.py`, `migrations.py`, `forge_engine.py`, `chat_engine.py`, `admin_api_routes.py` |
| 2 | UN seul portefeuille de crédits pour toute la plateforme, avec journal (`credit_ledger`) | `credits_wallet.py`, `payments_handlers.py`, `forge_credits.py`, `repo_editor.py`, `site_editor.py`, `job_handlers.py` |
| 3 | Nouveaux prix, packs universels, plus d'« illimité », VIP et licences = cadeau fini de crédits | `credits_wallet.py`, `vip_routes.py`, `templates/pricing.html` |
| 3 | Règle des 4× codée : crédits facturés ≥ 4 × coût IA mesuré (au prix plancher du crédit) | `ai_cost.py`, `forge_credits.py` |
| — | Tests de logique (20) | `tests/test_wallet_logic.py` |

## 2. Prix de départ (à recalibrer avec le rapport de coût réel)

- Plans : Indie 29 € = 200 crédits · Startup 79 € = 700 · Scale 199 € = 1 900 · (api_scale 499 € = 4 800, non affiché)
- Packs : 40 crédits = 9 € · 200 = 39 € · 600 = 99 €
- Essai gratuit : 12 crédits, une fois. Cumul de plan plafonné à 2 × le crédit mensuel.
- Cadeau VIP = 1 mois de plan ; licence = 6 mois de plan (réglables : `VIP_MONTHS_OF_CREDITS`, `LICENSE_MONTHS_OF_CREDITS`)
- Minimum par action : génération Forge 2, site IA 2, repo 2, retouche 1, analyse CV 1.
  Si le coût IA mesuré est plus élevé, le débit monte automatiquement (règle des 4×).

## 3. Variables d'environnement à définir sur Render

| Variable | Valeur conseillée | Rôle |
|---|---|---|
| `SECRET_KEY` | 64 caractères aléatoires | signature des sessions (OBLIGATOIRE) |
| `VIP_ACCESS_CODE` | un code long, ou rien | sans valeur, le code d'accès VIP d'environnement est désactivé |
| `AI_DAILY_BUDGET_EUR` | 25 | plafond global de dépense IA par jour |
| `AI_USER_DAILY_BUDGET_EUR` | 5 | plafond par utilisateur payant et par jour |
| `AI_FREE_DAILY_BUDGET_EUR` | 0.5 | plafond par compte gratuit et par jour |
| `AI_TARGET_MARGIN_MULT` | 4 | multiple du coût que chaque crédit doit rapporter |
| `AI_CREDIT_FLOOR_PRICE_EUR` | 0.10 | prix du crédit le moins cher vendu |
| `AI_PRICE_TABLE_JSON` | voir `ai_cost.py` | corrige les tarifs des modèles sans toucher au code |

## 4. Ordre de mise en ligne

1. **Sauvegarde** de la base PostgreSQL.
2. Définir les variables ci-dessus (au minimum `SECRET_KEY`).
3. Déployer. Les tables `credit_ledger` et `ai_cost_log` se créent seules au démarrage (migration idempotente).
4. **Sur une base de test d'abord** : un achat Stripe en mode test pour chaque pack et chaque plan, puis rejouer le webhook (Stripe CLI : `stripe events resend`). Le solde ne doit augmenter qu'une fois.
5. Générer 30 vrais sites avec tes modèles de production, puis ouvrir `/admin/api/ai-cost-report?days=1` et lire `margin_multiple`.
6. Si `margin_multiple` < 4 : monter `ACTION_MIN_CREDITS`, ou changer de modèle, ou limiter les boucles de réparation.

## 5. Ce que je n'ai PAS pu vérifier (soyons clairs)

- Aucun test contre PostgreSQL ni Stripe : l'environnement n'avait ni SQLAlchemy ni réseau. Les 20 tests utilisent une fausse base en mémoire et couvrent la logique (doublons, plafonds, solde jamais négatif, règle des 4×, cohérence des prix). Étape 4 ci-dessus obligatoire.
- Les tarifs des modèles dans `ai_cost.py` sont des ESTIMATIONS de prix publics. Compare-les avec tes factures réelles.
- Les tokens sont estimés (caractères ÷ 3,5) car le code ne lit pas la réponse « usage » des fournisseurs en streaming. Précision correcte pour un ordre de grandeur, pas pour la comptabilité.

## 6. Failles connues restantes (non traitées ici)

- **Le chat « gratuit » coûte de l'argent sans débiter de crédits** (l'IA répond, personne ne paie). Le coût est compté dans le plafond global mais pas attribué à un utilisateur. À traiter en priorité si tu gardes un chat illimité.
- **L'API publique** (`api_public_routes.py`) n'utilise pas le portefeuille. À brancher sur `credits_wallet.spend_credits` avant de la vendre.
- **Analyse CV** : coût facturé au tarif minimum (1 crédit) car elle tourne en threads parallèles.
- **Score IA des CV** : à faire valider juridiquement (AI Act, RGPD art. 22) avant de le mettre en avant.
- `settings_routes.py` est tronqué dans ton zip (ligne 279) : fichier non importé, donc sans effet, mais à réparer ou supprimer.
- Pas d'e-mail vérifié : l'anti-abus du gratuit repose sur la connexion OAuth (GitHub, etc.) et les plafonds de dépense.

## 7. Phases 4 et 5 — ce qui ne se code pas

**Semaines 2 à 4 : 10 clients payants à la main.**
- Cible : freelances et agences web qui livrent des sites à des clients.
- Démo en direct : tu génères et tu déploies un site pendant l'appel, sur leur propre cas.
- Offre pilote : un pack Pro à 39 €, paiement Stripe tout de suite. Pas de « je vous envoie un lien plus tard ».
- Objectif chiffré : 30 démos → au moins 3 payeurs.

**Décision à 30 jours.**
- 3 payeurs ou plus : tu continues et tu optimises les marges avec le rapport de coût.
- Moins de 3 payeurs : le problème est l'offre ou la cible, pas le code. Change de cible (ou d'angle) avant d'ajouter la moindre fonction.
