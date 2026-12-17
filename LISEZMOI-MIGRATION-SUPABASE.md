# Migration Neon → Supabase (automatique, une seule fois)

## Fichiers de ce zip (à copier à la racine du projet, mêmes noms)
| Fichier | Action |
|---|---|
| `neon_to_supabase.py` | **ajouter** (toute la migration) |
| `app.py` | **remplacer** (4 petites modifications, voir plus bas) |
| `Dockerfile` | **remplacer** (lance la migration avant gunicorn) |
| `tests/test_neon_to_supabase.py` | **ajouter** (facultatif, tests de logique) |

Aucune nouvelle dépendance : `psycopg2-binary` est déjà dans `requirements.txt`.

## Comment ça marche
- `DATABASE_URL` = Neon (la **source**, jamais modifiée : lecture seule).
- `SUPABASE_DATABASE_URL` = Supabase (la **destination**).
- Au démarrage, le programme regarde dans Supabase s'il existe un marqueur « migration terminée » (table `_mindus_migration`).
  - **Pas de marqueur** → copie complète de toutes les tables et données, vérification, puis Mindus Forge utilise Supabase.
  - **Marqueur présent** (tous les redémarrages suivants) → ne copie rien, utilise Supabase.
  - **Échec** → rien n'est enregistré dans Supabase et Mindus Forge continue sur Neon. Nouvelle tentative au démarrage suivant.
- La copie est **atomique** : une seule transaction. Le marqueur est écrit dans la même transaction que les données, donc il n'existe jamais de migration à moitié faite.
- Lecture de Neon dans un instantané cohérent (REPEATABLE READ, lecture seule).
- Après la copie : nombre de lignes comparé table par table (une différence annule tout), compteurs d'identifiants (`id`) recalés sur ceux de Neon, sécurité RLS activée sur toutes les tables.
- Un verrou empêche les 2 workers gunicorn de migrer en même temps.
- `SECRET_KEY` n'est pas touchée : personne n'est déconnecté, la 2FA et les jetons Git restent lisibles.

## Variables Render
**Service web Mindus Forge**
| Variable | Valeur |
|---|---|
| `DATABASE_URL` | **ne pas toucher** (Neon) |
| `SUPABASE_DATABASE_URL` | `postgresql://postgres.<ref>:<MOT_DE_PASSE>@aws-1-us-east-2.pooler.supabase.com:5432/postgres` |

- Port **5432** (session pooler), pas 6543. Sans `?pgbouncer=true`.
- Mot de passe : les caractères spéciaux doivent être encodés (`/` → `%2F`, `@` → `%40`, `#` → `%23`). Un mot de passe en lettres et chiffres évite tout problème. Le programme tolère aussi un mot de passe brut contenant `/`.

**Service Cron `tranzak_reconcile.py` (très important)** : ajoutez-y **aussi** `SUPABASE_DATABASE_URL` (même valeur). Sinon, après la migration, le cron continuerait à lire l'ancienne base Neon et ne verrait pas les nouveaux paiements. Le cron ne lance jamais la migration lui-même : il suit simplement le marqueur.

**Variables facultatives**
| Variable | Effet |
|---|---|
| `NEON_TO_SUPABASE_DRY_RUN=1` | Simulation : fait toute la copie et les vérifications, puis **annule** ; le site reste sur Neon |
| `NEON_TO_SUPABASE_OVERWRITE=1` | Autorise à écraser des tables Supabase qui contiennent déjà des lignes (refusé par défaut) |
| `NEON_TO_SUPABASE_DISABLED=1` | Ignore tout et utilise `DATABASE_URL` (retour d'urgence, voir plus bas) |

## Marche à suivre conseillée
1. Remplacez les fichiers, ajoutez `SUPABASE_DATABASE_URL` (web **et** cron).
2. **Essai à blanc (recommandé)** : ajoutez aussi `NEON_TO_SUPABASE_DRY_RUN=1`, déployez, ouvrez les logs. Vous devez voir :
   `Neon : N tables à copier.` … `Vérification OK : N tables, X lignes identiques des deux côtés.` … `SIMULATION terminée`.
   Le site reste sur Neon ; Supabase reste vide.
3. **Migration réelle** : supprimez `NEON_TO_SUPABASE_DRY_RUN`, déployez à un moment calme. Logs attendus :
   `MIGRATION TERMINÉE : N tables, X lignes en Y s. Mindus Forge utilise maintenant Supabase.` puis
   `📍 Base utilisée : postgres.…@…supabase.com:5432/postgres (supabase)`.
4. Aux redémarrages suivants, vous ne verrez plus de copie, seulement la ligne « Base utilisée … (supabase) ».
5. Vérifiez dans Supabase (*Table Editor*) : tables présentes, utilisateurs présents, table `_mindus_migration` avec `status: done`. Testez une connexion, une inscription et un paiement test.

Si vous n'utilisez pas le Dockerfile fourni (commande de démarrage personnalisée dans Render), rien ne change : `app.py` lance la même migration au démarrage.

## Ce qu'il faut savoir
- **Fenêtre d'écriture** : la copie est un instantané de Neon. Ce que des utilisateurs écrivent sur Neon *après* ce moment et avant l'arrêt de l'ancienne instance (déploiement Render sans coupure) n'est pas repris. Déployez quand il y a peu d'activité.
- **Tables non copiées** : vues et déclencheurs (Mindus Forge n'en crée pas ; un avertissement s'affiche s'il y en a).
- **Neon n'est pas supprimée** : gardez-la 1 à 2 semaines. Après la migration, elle porte le petit marqueur `_mindus_migrated` : si Supabase est un jour injoignable au démarrage, Mindus Forge n'ira pas retomber sur les données périmées de Neon.
- **Retour d'urgence** : `NEON_TO_SUPABASE_DISABLED=1` remet Mindus Forge sur Neon, mais avec les données *d'avant* la migration (tout ce qui a été écrit dans Supabase depuis serait absent).
- **RLS** : Supabase expose les tables publiques via une API REST. Les tables ont la sécurité RLS activée (sans règle publique), donc cette API ne peut rien lire. Mindus Forge n'est pas affectée (rôle `postgres`). Les nouvelles tables créées plus tard par l'application sont aussi sécurisées à chaque démarrage.
- **Connexions** : 2 workers × (2 + 3) connexions maximum, adapté au session pooler gratuit.
- **Plan gratuit Supabase** : 500 Mo. Un projet gratuit inactif une semaine est mis en pause (l'application interroge la base en continu, donc ce n'est pas le cas ici).

## Modifications de `app.py`
1. Choix de la base : `neon_to_supabase.resolve_database_url()` remplace la lecture directe de `DATABASE_URL`. Sans `SUPABASE_DATABASE_URL`, rien ne change.
2. Pool de connexions un peu plus petit sur Supabase.
3. **Les logs n'affichent plus le début de l'URL de la base** (l'ancien code écrivait les 50 premiers caractères, donc une partie du mot de passe) : seuls l'utilisateur, l'hôte et la base sont affichés.
4. Après `run_migrations()`, activation de RLS sur les nouvelles tables (Supabase uniquement).

## Tests
`python tests/test_neon_to_supabase.py` (ou `python -m unittest tests.test_neon_to_supabase -v`) : 39 tests de logique avec de fausses bases (URL, décisions, migration unique, repli, ordre des instructions SQL, refus d'écraser, annulation si les lignes diffèrent). Ils ne remplacent pas l'essai à blanc sur Render, qui est le vrai test contre PostgreSQL.
