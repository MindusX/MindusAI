================================================================
CAHIER DES CHARGES
MINDUS FORGE — AI JOB SITE GENERATOR
Version 1.0 — 18 Septembre 2026
================================================================

----------------------------------------------------------------
1. VISION PRODUIT
----------------------------------------------------------------

Transformer chaque offre d'emploi Mindus Forge en un mini-site web
unique et personnalisé, généré par IA selon la vision du recruteur.

Concept : "No-Code Job Site Builder" assisté par IA.

OBJECTIF : Dépasser LinkedIn en offrant une expérience web immersive
et personnalisée pour chaque job, avec un système de monétisation
clair basé sur des quotas mensuels et des crédits ponctuels.

----------------------------------------------------------------
2. PROBLÈME RÉSOLU
----------------------------------------------------------------

PROBLÈME ACTUEL :
- Les offres d'emploi sur LinkedIn/Indeed sont standardisées
- Aucune personnalisation possible pour le recruteur
- Expérience candidat fade et impersonnelle
- Pas de différenciation entre les entreprises

SOLUTION MINDUS FORGE :
- Chaque job devient un mini-site web unique
- Le recruteur décrit son style en langage naturel
- L'IA génère un site HTML/CSS sur mesure
- Le candidat postule avec CV upload + questions custom
- L'IA analyse automatiquement les CVs et score les candidats

----------------------------------------------------------------
3. SYSTÈME DE MONÉTISATION
----------------------------------------------------------------

3.1 TROIS CANAUX DE PAIEMENT (déjà existants)

A) STRIPE (abonnement récurrent mensuel)
   - Plans : Indie (29€), Startup (79€), Scale (199€), Enterprise (Custom)
   - Paiement par carte bancaire
   - Renouvellement automatique mensuel
   - Portail client pour gérer l'abonnement

B) CODES VIP (prépayés)
   - Générés par l'admin
   - Utilisables sur la page /vip
   - Peuvent être assignés à un email spécifique
   - Plans : VIP Solo, VIP Pro, VIP Enterprise

C) LICENCES APPSUMO (à vie)
   - Lots de 500+ codes générés par l'admin
   - Export CSV pour AppSumo
   - Activation unique par utilisateur
   - Plan à vie attribué selon la licence

3.2 DEUX NOUVEAUX COMPTEURS DE QUOTAS

Pour monétiser l'AI Site Generator, on ajoute DEUX compteurs dédiés
SÉPARÉS des crédits Forge existants :

COMPTEUR 1 : ai_site_generations
   - Nombre de mini-sites IA pouvant être générés
   - Reset mensuel selon le plan
   - Cumulable avec des packs achetés en one-shot

COMPTEUR 2 : cv_analysis_credits
   - Nombre de CVs pouvant être analysés par IA
   - Reset mensuel selon le plan
   - Cumulable avec des packs achetés en one-shot

IMPORTANT : On NE TOUCHE PAS aux forge_credits existants.
Les deux systèmes sont INDÉPENDANTS pour éviter les régressions.

----------------------------------------------------------------
4. GRILLE TARIFAIRE COMPLÈTE
----------------------------------------------------------------

4.1 MAPPING PLAN → QUOTAS

+-------------------+--------+-------------+--------------+----------------+
| Plan              | Prix   | Forge       | Générations  | Analyses CV    |
|                   |        | Credits     | AI Site/mois | /mois          |
+-------------------+--------+-------------+--------------+----------------+
| Free              | 0€     | 10          | 1 (one-shot) | 0              |
| Indie (solo_web)  | 29€    | 100         | 5/mois       | 5/mois         |
| Startup (pro_web) | 79€    | 500         | 20/mois      | 50/mois        |
| Scale (api_dev)   | 199€   | 2000        | 50/mois      | 200/mois       |
| Enterprise        | Custom | 10000       | Illimité     | Illimité       |
| VIP Solo          | 0€     | 500         | 10/mois      | 10/mois        |
| VIP Pro           | 0€     | 2000        | 50/mois      | Illimité       |
| VIP Enterprise    | 0€     | 10000       | Illimité     | Illimité       |
+-------------------+--------+-------------+--------------+----------------+

4.2 OPTIONS DÉBLOQUÉES PAR PLAN

+-------------------+--------+------------+---------------+---------------+
| Plan              | Sans   | Templates  | Domaine       | API Site      |
|                   | Water. | Premium    | Custom        | Publique      |
+-------------------+--------+------------+---------------+---------------+
| Free              | NON    | NON        | NON           | NON           |
| Indie             | OUI    | NON        | NON           | NON           |
| Startup           | OUI    | OUI        | NON           | OUI           |
| Scale             | OUI    | OUI        | OUI           | OUI           |
| Enterprise        | OUI    | OUI        | OUI           | OUI           |
| VIP Solo          | OUI    | NON        | NON           | NON           |
| VIP Pro           | OUI    | OUI        | NON           | OUI           |
| VIP Enterprise    | OUI    | OUI        | OUI           | OUI           |
+-------------------+--------+------------+---------------+---------------+

4.3 PACKS DE CRÉDITS (one-shot, cumulables)

PACKS AI SITE GENERATOR :
   - Pack Découverte  : 5 générations  =  9€
   - Pack Pro         : 20 générations = 29€
   - Pack Business    : 50 générations = 59€

PACKS CV ANALYSIS :
   - Pack Recruteur   : 20 analyses    = 19€
   - Pack Équipe      : 100 analyses   = 79€
   - Pack Entreprise  : 500 analyses   = 299€

Les packs sont CUMULABLES et s'ajoutent au quota mensuel.
Ordre de consommation :
   1. D'abord le quota mensuel
   2. Ensuite le bonus (crédits pack)
   3. Si tout épuisé → proposer pack ou upgrade

----------------------------------------------------------------
5. ARCHITECTURE TECHNIQUE
----------------------------------------------------------------

5.1 NOUVEAUX CHAMPS DANS LA TABLE subscriptions

- ai_site_generations_monthly    INTEGER  (quota mensuel)
- ai_site_generations_used       INTEGER  (utilisé ce mois)
- ai_site_generations_reset_at   DATETIME (prochain reset)
- ai_site_generations_lifetime   INTEGER  (total historique)
- ai_site_generations_bonus      INTEGER  (crédits pack)

- cv_analysis_monthly            INTEGER
- cv_analysis_used               INTEGER
- cv_analysis_reset_at           DATETIME
- cv_analysis_lifetime           INTEGER
- cv_analysis_bonus              INTEGER

- remove_watermark               BOOLEAN
- custom_domain_allowed          BOOLEAN
- premium_templates_access       BOOLEAN

5.2 NOUVELLE TABLE credit_packs

- id                             INTEGER PK
- user_id                        FK users
- pack_type                      VARCHAR (ex: 'ai_site_5')
- pack_category                  VARCHAR ('ai_site' ou 'cv_analysis')
- credits_added                  INTEGER
- stripe_payment_intent_id       VARCHAR
- amount_paid_cents              INTEGER
- currency                       VARCHAR (EUR)
- is_used                        BOOLEAN
- used_at                        DATETIME
- created_at                     DATETIME

5.3 NOUVELLES TABLES AI SITE GENERATOR

Table job_site_templates :
   - id, job_offer_id
   - user_prompt (texte original)
   - generated_html, generated_css, generated_config (JSON)
   - generation_status (pending/generating/completed/failed)
   - generation_level (fast/pro/advanced)
   - ai_model_used, tokens_consumed, generation_time_ms
   - is_customized, customization_count
   - version, parent_template_id
   - created_at, updated_at

Table job_site_presets :
   - id, name, slug, description
   - preview_image_url, preview_url
   - html_template, css_template, config_default
   - is_free, is_official, usage_count
   - created_at

5.4 NOUVELLES TABLES CV UPLOAD

Table job_application_files :
   - id, job_application_id
   - file_type (cv/portfolio/linkedin/github)
   - file_name, file_data (BYTEA), file_mime_type, file_size
   - extracted_text (pour analyse IA)
   - ai_score (0-100), ai_matched_skills, ai_missing_skills
   - ai_summary, ai_analyzed_at
   - uploaded_at

5.5 NOUVEAUX CHAMPS DANS job_offers

- ai_site_template_id            FK job_site_templates
- ai_site_enabled                BOOLEAN
- ai_site_preset                 VARCHAR ('modern-dark', etc.)

- require_cv                     BOOLEAN
- require_cover_letter           BOOLEAN
- require_portfolio              BOOLEAN
- require_linkedin               BOOLEAN
- require_github                 BOOLEAN
- custom_questions               JSON
- accepted_file_types            JSON
- max_file_size_mb               INTEGER

----------------------------------------------------------------
6. SECTIONS OBLIGATOIRES DES MINI-SITES
----------------------------------------------------------------

L'IA ne peut PAS supprimer ces sections. Validation serveur obligatoire.

SECTION 1 — HERO
   - Logo entreprise (ou initiale)
   - Nom entreprise + tagline
   - Titre du poste
   - CTA "Postuler maintenant" (ancre vers #apply)

SECTION 2 — JOB DESCRIPTION
   - Description du poste
   - Localisation, type de contrat
   - Salaire (si visible)

SECTION 3 — APPLICATION FORM
   - Nom + Email (auto-remplis)
   - CV Upload (si require_cv)
   - Cover Letter (si require_cover_letter)
   - Portfolio/LinkedIn/GitHub (si requis)
   - Questions custom dynamiques
   - Bouton Submit

SECTION 4 — FOOTER
   - Mention "Publié via Mindus Forge" (plans gratuits)
   - Sans mention (plans payants)

SECTIONS OPTIONNELLES (activable/désactivable) :
   - About Company
   - Responsibilities
   - Requirements
   - Benefits
   - Team
   - Gallery
   - Culture Values
   - FAQ
   - Video
   - Custom Sections (VIP Pro+)

----------------------------------------------------------------
7. WORKFLOW UTILISATEUR
----------------------------------------------------------------

ÉTAPE 1 : Le recruteur remplit les infos de base
   → /jobs/create

ÉTAPE 2 : Il clique sur "Générer avec l'IA"
   → /jobs/{id}/ai-builder

ÉTAPE 3 : Il choisit le mode
   ○ AI Génératif (écrit un prompt)
   ○ Preset (template prêt)
   ○ Custom (éditeur manuel)

ÉTAPE 4 : L'IA génère le mini-site (5-15 secondes)
   → Preview dans un iframe
   → Consomme 1 génération

ÉTAPE 5 : Il peut
   ✅ Utiliser ce design
   🔄 Regénérer (consomme 1 génération)
   ✏️ Modifier manuellement (gratuit)
   📦 Appliquer un preset (gratuit si preset free)

ÉTAPE 6 : Il publie le job
   → Visible sur /jobs/{id}

ÉTAPE 7 : Les candidats postulent
   → Upload CV + réponses questions custom

ÉTAPE 8 : L'IA analyse les CVs
   → Score automatique 0-100
   → Extraction compétences matchées/manquantes
   → Résumé IA pour le recruteur

ÉTAPE 9 : Le recruteur voit les candidats
   → Triés par score IA
   → Badge "Top match ⭐" si score > 80

----------------------------------------------------------------
8. FICHIERS À MODIFIER / CRÉER
----------------------------------------------------------------

8.1 BACKEND — MODIFICATION

models_core.py
   → Ajouter 13 champs à Subscription
   → Créer la classe CreditPack

models_jobs.py
   → Ajouter JobSiteTemplate
   → Ajouter JobSitePreset
   → Ajouter JobApplicationFile
   → Ajouter 11 champs à JobOffer

migrations.py
   → Créer les 4 nouvelles tables
   → Ajouter colonnes Subscription
   → Ajouter colonnes JobOffer
   → Seeder 5 presets officiels

payments_handlers.py
   → Ajouter PLAN_AI_GENERATIONS
   → Ajouter PLAN_CV_ANALYSIS
   → Fonction can_generate_ai_site()
   → Fonction consume_ai_generation()
   → Fonction reset_monthly_quotas()
   → Fonction create_credit_pack_checkout()
   → Modifier activate_subscription()

payments_routes.py
   → Route /payments/buy-pack
   → Route /payments/quota-status

vip_routes.py
   → Modifier activate_vip_plan() pour attribuer quotas AI

license_handlers.py
   → Modifier validate_license_for_user() pour quotas

handlers.py
   → Helper get_ai_site_quota()
   → Helper get_cv_analysis_quota()

job_handlers.py
   → Fonction generate_ai_site()
   → Fonction regenerate_ai_site()
   → Fonction apply_preset()
   → Fonction validate_generated_html()
   → Fonction upload_application_files()
   → Fonction extract_cv_text()
   → Fonction analyze_cv_with_ai()

chat_engine.py
   → Méthode generate_job_site() avec prompt spécial

jobs_routes.py
   → 8 routes AI Site Generator
   → 4 routes CV Upload & Analysis

routes.py
   → Page /jobs/{id}/ai-builder
   → Page /job-site-presets

8.2 FRONTEND — MODIFICATION

pricing.html
   → Section "AI Site Quotas"
   → Section "Credit Packs"

job_create_update.html
   → Bouton "Générer avec l'IA"
   → Section "Formulaire de candidature" (toggles)
   → Affichage du quota restant

job_detail.html
   → Affichage HTML custom si ai_site_enabled
   → Watermark si plan gratuit
   → Formulaire enrichi avec CV upload

job_applicants.html
   → Affichage score IA
   → Bouton "Voir le CV"
   → Tri par score
   → Badge "Top match ⭐"

my_jobs.html
   → Badge "AI Site" sur jobs générés
   → Affichage quota

dashboard.html
   → Widget "Mes quotas AI"

8.3 FRONTEND — NOUVEAUX FICHIERS

job_ai_builder.html
   → Interface de génération AI
   → Choix de mode (AI/Preset/Custom)
   → Textarea prompt
   → Preview iframe
   → Bouton "Regénérer"

job_site_presets.html
   → Galerie de templates
   → Filtre free/premium
   → Preview de chaque preset

quota_widget.html
   → Widget réutilisable pour afficher les quotas

----------------------------------------------------------------
9. ROADMAP DE DÉVELOPPEMENT
----------------------------------------------------------------

PHASE 1 — MIGRATION DB (1 jour)
   → Ajouter les champs à Subscription
   → Créer la table CreditPack
   → Migration idempotente
   → Initialiser les quotas pour utilisateurs existants

PHASE 2 — HANDLERS + ROUTES (2 jours)
   → PLAN_AI_GENERATIONS et PLAN_CV_ANALYSIS
   → Fonctions can_generate, consume, reset
   → Modifier activate_subscription
   → Route /payments/quota-status

PHASE 3 — INTÉGRATION 3 CANAUX (1 jour)
   → Stripe → activate_subscription() → quotas ✅
   → VIP → activate_vip_plan() → quotas ✅
   → Licences → validate_license_for_user() → quotas ✅

PHASE 4 — AI SITE GENERATOR MVP (3 semaines)
   → Table JobSiteTemplate + JobSitePreset
   → Méthode generate_job_site() dans chat_engine
   → Route /api/jobs/{id}/ai-site/generate
   → Validation sections obligatoires
   → Page job_ai_builder.html basique
   → 5 presets officiels
   → Consommation quota

PHASE 5 — CV UPLOAD & ANALYSIS (2 semaines)
   → Table JobApplicationFile
   → Champs require_* dans JobOffer
   → Route upload avec validation
   → Extraction texte (PyPDF2, python-docx)
   → Analyse IA avec score
   → Affichage dans job_applicants.html

PHASE 6 — CREDIT PACKS (2 jours)
   → Section packs dans pricing.html
   → Route /payments/buy-pack
   → Webhook pour ajouter les bonus
   → Logique d'utilisation (mensuel puis bonus)

PHASE 7 — RESET AUTOMATIQUE (1 jour)
   → Check au login ou avant action
   → Vérifier ai_site_generations_reset_at
   → Reset si nouveau mois

PHASE 8 — ÉDITEUR VISUEL (2-3 semaines)
   → Modification CSS/HTML post-génération
   → Drag & drop des sections
   → Preview live
   → Historique des versions

----------------------------------------------------------------
10. POINTS D'ATTENTION
----------------------------------------------------------------

SÉCURITÉ
   → Sanitizer le HTML généré (bleach)
   → Whitelist balises/attributs
   → Sandbox iframe pour la preview
   → CSP strict sur les mini-sites

COÛT IA
   → Quotas stricts par plan
   → Cache des générations identiques (hash prompt)
   → Limite de tokens par génération
   → Alertes admin si pic d'utilisation

QUALITÉ
   → Validation post-génération
   → Régénération automatique (max 2x)
   → Fallback sur preset si échec
   → Feedback utilisateur (👍/👎)

STRUCTURE OBLIGATOIRE
   → Parser HTML
   → Vérifier présence des 4 sections clés
   → Régénérer si manquant
   → Fallback : injecter section depuis template

STOCKAGE FICHIERS
   → Redimensionner images (max 1920px)
   → Compresser avant stockage
   → Limite 5MB par fichier
   → Nettoyer vieux fichiers (> 1 an)

CONFORMITÉ RGPD
   → Consentement explicite du candidat
   → Droit à l'effacement (DELETE)
   → Chiffrement des fichiers
   → Durée de conservation (6 mois)

MONÉTISATION
   → Ne PAS casser forge_credits
   → Systèmes de compteurs SÉPARÉS
   → Fallback si quota épuisé (pack/upgrade)
   → Analytics des refus de quota

----------------------------------------------------------------
11. MÉTRIQUES DE SUCCÈS
----------------------------------------------------------------

TECHNIQUE
   → 95%+ de générations réussies
   → Temps de génération < 15s
   → Taux de validation HTML > 98%
   → Taux de scoring CV réussi > 90%

BUSINESS
   → Taux de conversion Free → Indie > 5%
   → Taux d'utilisation des quotas > 60%
   → Panier moyen > 40€
   → Taux de rétention mensuel > 80%

UX
   → NPS > 40
   → Taux de satisfaction génération > 4/5
   → Temps passé sur l'éditeur > 5 min
   → Taux d'utilisation presets > 30%

----------------------------------------------------------------
12. QUESTIONS À TRANCHER
----------------------------------------------------------------

1. Reset mensuel : Thread background ou check au login ?
   → Recommandation : Check au login (simple, suffisant)

2. Credit packs disponibles pour Free ?
   → Recommandation : Oui (permet de tester sans s'abonner)

3. Free tier : 1 génération unique ou 1 par mois ?
   → Recommandation : 1 unique (vraie limite "essai gratuit")

4. Watermark : Retirable dès le plan Indie ?
   → Recommandation : Oui (valeur immédiate)

5. Coût CV Analysis : 1 crédit par CV ou forfait ?
   → Recommandation : 1 crédit par CV (simple)

6. Priorité : Tout faire d'un coup ou phase par phase ?
   → Recommandation : Phase par phase (migration d'abord)

7. Analytics : Tracker chaque refus de quota ?
   → Recommandation : Oui (permet d'optimiser les prix)

----------------------------------------------------------------
13. VISION FINALE
----------------------------------------------------------------

Imagine : un recruteur crée un compte, écrit 3 lignes de prompt
("Je veux un site sombre et moderne pour un dev React senior"),
clique sur "Générer", et en 20 secondes il a un mini-site
professionnel avec son logo, ses couleurs, toutes les sections
obligatoires pré-remplies, et un formulaire de candidature avec
CV upload obligatoire.

Il clique sur "Publier", partage le lien, et reçoit des candidatures
avec CV + portfolio + réponses aux questions.

Pendant ce temps, l'IA analyse chaque CV, extrait les compétences,
et score automatiquement les candidats. Le recruteur voit :

   Candidat A — Score 92% — Top match ⭐
   Candidat B — Score 78% — Bon match
   Candidat C — Score 45% — Manque 3 compétences clés

Ça, LinkedIn ne le fait pas. Mindus Forge le fera.

----------------------------------------------------------------
FIN DU CAHIER DES CHARGES
----------------------------------------------------------------

Prochaine étape : Démarrage Phase 1 (Migration DB)
Contact : https://forge.indpns.com/contact
Version : 1.0
Date : 18 Septembre 2026
================================================================


---

## Test local du backend + suivi des logs Render (auto-correction)

Un projet avec backend généré par l'IA est maintenant **exécuté avant l'envoi**, puis **suivi pendant le déploiement** :

1. `backend_sandbox.py` : environnement Python neuf, `pip install`, import de l'application, démarrage gunicorn, appel de la page d'accueil et de toutes les routes GET, lecture des logs.
2. `backend_repair.py` : l'IA reçoit la trace exacte + des conseils (ex. `before_first_request` supprimé en Flask 2.3+), corrige, on reteste.
3. `deploy_doctor.py` + `render_logs.py` : après l'envoi chez Render, lecture en direct du statut et des logs (build + app), diagnostic (`log_analyzer.py`), correction par l'IA, test local du correctif, nouvelle version, redéploiement, jusqu'à la mise en ligne réelle.
4. Consultation : `GET /api/hosting/sites/<id>/logs`, `GET|POST /api/hosting/sites/<id>/doctor`, outils du chat `get_deploy_logs` et `fix_deployment`.

Variables : `FORGE_BACKEND_TEST` (1), `FORGE_BACKEND_TEST_REQUIRE_ISOLATION` (0), `FORGE_BACKEND_TEST_STRICT` (0), `FORGE_BACKEND_FIX_ROUNDS` (4),
`FORGE_DEPLOY_DOCTOR` (1), `FORGE_DEPLOY_FIX_ROUNDS` (5), `FORGE_DEPLOY_FIX_BUDGET_S` (2400). Le token Render doit pouvoir lire les logs.
**Sécurité** : ce test exécute du code généré. Voir l'en-tête de `backend_sandbox.py` (isolation `strong` via `unshare`, sinon `basic`).
