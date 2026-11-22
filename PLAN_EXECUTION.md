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
| 2 | Chat : 40 messages/jour (gratuit) ou 400 (payant) ; modèle payant = 1 crédit minimum ; coût IA réel débité en crédits après chaque réponse (modèle gratuit = 0) | `credits_wallet.py` (`chat_guard`), `chat_stream_routes.py` |
| 3 | Pages alignées sur les nouveaux prix : plus de « 500 crédits/mois », d'« illimité » ni de « 10 000+ développeurs » | `templates/credits.html`, `templates/vip.html`, `templates/pricing.html`, `templates/conect.html` |
| — | Page de connexion en style plat identique au dashboard (carte `#111`, bordure 1 px, rayon 4 px, pas de verre dépoli ni de dégradé de texte ni d'animation de fond) ; fausses statistiques retirées | `templates/conect.html` |
| — | `/api/v1/credits` lit le portefeuille unique | `api_public_routes.py` |
| — | Envoi de fichiers à l'IA avec ou sans texte : fichiers lisibles sans texte → l'IA les analyse ; rien de lisible (image seule, fichier vide, binaire, PDF scanné) → message clair, aucun appel IA, aucun crédit débité ; l'IA reçoit la consigne de ne jamais inventer le contenu d'un fichier illisible | `agent_engine.py`, `chat_stream_routes.py`, `templates/mindus_forge.html` |
| — | **Suppression de compte réelle** : avant, la route vidait seulement la session et le compte restait dans la base. Maintenant : annulation de l'abonnement Stripe, puis suppression de toutes les données dans une transaction (rollback si erreur) ; `credit_ledger` et `ai_cost_log` conservés anonymisés ; le Super Admin ne peut pas se supprimer | `account_deletion.py`, `routes.py`, `templates/parametre.html` |
| — | **Téléchargement du ZIP créé par l'IA** : téléchargement natif du navigateur (fonctionne aussi sur mobile et dans l'application installée), vérification du lien avant le clic, messages d'erreur clairs, lien de secours visible ; jeton d'archive corrigé (2 % des archives étaient introuvables) ; la route répond 401 JSON au lieu de rediriger vers la page de connexion | `templates/mindus_forge.html`, `static/css/forge_chat_ui.css`, `zip_builder.py`, `chat_stream_routes.py` |
| — | **Inscription et connexion par e-mail + mot de passe** (prénom, nom, e-mail, mot de passe, confirmation, acceptation des conditions) en plus des 4 fournisseurs ; page de connexion : formulaire en haut, 4 boutons logo seul alignés en bas ; mot de passe oublié ; vérification d'adresse | `email_auth.py`, `mailer.py`, `models_core.py`, `migrations.py`, `payments_handlers.py`, `routes.py`, `app.py`, `templates/conect.html`, `templates/reset_password.html` |
| — | **Un e-mail = un compte** (toutes méthodes de connexion) : refus serveur à l'inscription, à la connexion OAuth et au changement d'adresse ; index unique PostgreSQL ; rapport admin des doublons existants | `email_registry.py`, `handlers.py`, `email_handlers.py`, `email_routes.py`, `email_auth.py`, `routes.py`, `migrations.py`, `admin_api_routes.py` |
| — | **Connexion à UNE plateforme Git** (GitHub, GitLab ou Bitbucket) pour tous les comptes, quelle que soit la façon de se connecter : page `/integrations`, bouton **Install** et bandeau dans le dashboard, déconnexion obligatoire avant de changer de plateforme, jetons chiffrés, renouvellement automatique des jetons courts, session synchronisée | `models_git.py`, `git_connection.py`, `git_integration_routes.py`, `templates/integrations.html`, `templates/dashboard.html`, `templates/mindus_forge.html`, `routes.py`, `app.py`, `models.py`, `migrations.py`, `account_deletion.py` |
| — | Page de connexion sans carte (champs et boutons directement sur la page) | `templates/conect.html` |
| — | Tests (123) | `tests/test_wallet_logic.py`, `tests/test_account_deletion.py`, `tests/test_zip_builder.py`, `tests/test_email_auth.py`, `tests/test_git_connection.py`, `tests/test_email_uniqueness.py` |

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
| `CHAT_DAILY_LIMIT_FREE` / `CHAT_DAILY_LIMIT_PAID` | 40 / 400 | messages de chat par jour |
| `FORGE_MAX_CREDITS_PER_JOB` | 100 | plafond de crédits débités pour un seul travail |
| `VIP_MONTHS_OF_CREDITS` / `LICENSE_MONTHS_OF_CREDITS` | 1 / 6 | taille du cadeau VIP / licence, en mois de plan |

## 4. Ordre de mise en ligne

1. **Sauvegarde** de la base PostgreSQL.
2. Définir les variables ci-dessus (au minimum `SECRET_KEY`).
3. Déployer. Les tables `credit_ledger` et `ai_cost_log` se créent seules au démarrage (migration idempotente).
4. **Sur une base de test d'abord** : un achat Stripe en mode test pour chaque pack et chaque plan, puis rejouer le webhook (Stripe CLI : `stripe events resend`). Le solde ne doit augmenter qu'une fois.
5. Générer 30 vrais sites avec tes modèles de production, puis ouvrir `/admin/api/ai-cost-report?days=1` et lire `margin_multiple`.
6. Si `margin_multiple` < 4 : monter `ACTION_MIN_CREDITS`, ou changer de modèle, ou limiter les boucles de réparation.

## 5. Ce que je n'ai PAS pu vérifier (soyons clairs)

- Aucun test contre PostgreSQL ni Stripe : l'environnement n'avait ni SQLAlchemy ni réseau. Les tests utilisent une fausse base en mémoire et couvrent la logique (doublons, plafonds, solde jamais négatif, règle des 4×, cohérence des prix). Étape 4 ci-dessus obligatoire.
- Les tarifs des modèles dans `ai_cost.py` sont des ESTIMATIONS de prix publics. Compare-les avec tes factures réelles.
- Les tokens sont estimés (caractères ÷ 3,5) car le code ne lit pas la réponse « usage » des fournisseurs en streaming. Précision correcte pour un ordre de grandeur, pas pour la comptabilité.

## 6. Points restants avant et après le lancement

**À vérifier avant de communiquer publiquement**
- **Prix Stripe ≠ prix affiché.** Ta capture de paiement montre 5 498,32 DOP à 68,7375 DOP/EUR, soit environ 80 €, alors que la page affiche 79 €. Ouvre le Dashboard Stripe, compare chaque prix (Indie, Startup, Scale) avec la page, et corrige l'un des deux. Un client qui paie un prix différent de celui affiché te cause un litige.
- **Passage en mode live** : clés `sk_live`/`pk_live`, nouveau webhook live avec son propre secret, et les 3 prix créés en mode live. Les ids de prix du mode test ne marchent pas en live.
- **Promesses de disponibilité** : `pricing.html` promet « 99,9 % SLA » (Scale) et « 99,5 % » (plans payants). Tu ne peux pas le garantir seul sur Render. Remplace par « best effort » tant que tu n'as pas de supervision et un contrat d'infrastructure adapté.
- **Mentions légales, CGV, politique de confidentialité, droit de rétractation** (vente à des consommateurs européens) : à faire valider avant de vendre en Europe.

**Risques connus, non traités par ce lot**
- **Score IA des CV** : classé « haut risque » par l'AI Act européen ; RGPD art. 22. Ne le mets pas en avant avant validation juridique.
- **Analyse CV** : facturée au tarif minimum (1 crédit) car elle tourne en threads parallèles. À surveiller dans le rapport de coût.
- **Les images ne sont pas vues par l'IA.** Le chat envoie du texte seulement : une capture d'écran jointe est reçue mais son contenu visuel n'est pas lu (l'IA le dit au lieu d'inventer). Lire les images demande d'envoyer l'image aux modèles compatibles (gpt-4o, Gemini, Claude) et de tester chaque fournisseur : à faire en connaissance de cause, pas à l'aveugle.
- `settings_routes.py` est tronqué dans ton zip (ligne 279) : fichier non importé, donc sans effet, mais à réparer ou supprimer.
- Pas d'e-mail vérifié : l'anti-abus du gratuit repose sur la connexion OAuth (GitHub, etc.) et les plafonds de dépense.
- `contact.html` affiche un « 99.9% » : à retirer ou à justifier.

**Corrigés dans ce lot** : chat sans limite ni facturation ; fausses statistiques sur la page de connexion ; anciens chiffres sur `credits.html` et `vip.html`. (L'API publique ne contient aucun endpoint qui lance de l'IA : il n'y avait rien à facturer, seul `/credits` a été corrigé.)

## 6quater. Plateforme Git connectée et unicité des e-mails

**Comment ça marche**
- Chaque compte (e-mail, Indpns, GitHub, GitLab ou Bitbucket) peut connecter UNE plateforme Git depuis `/integrations` (bouton **Install** du dashboard). Pour en utiliser une autre : déconnecter la première, puis connecter la nouvelle. Le serveur refuse sinon (`disconnect_first`).
- Se connecter avec GitHub/GitLab/Bitbucket connecte automatiquement cette plateforme si aucune autre n'est déjà connectée. Si une autre l'est, elle reste la plateforme des dépôts.
- Un compte GitHub/GitLab/Bitbucket ne peut être lié qu'à UN seul compte Mindus (`identity_in_use`).
- Le flux réutilise l'URL de retour OAuth DÉJÀ déclarée chez chaque fournisseur (`/auth/<plateforme>/callback`) : **aucune application OAuth à reconfigurer**. Il est lié au paramètre `state` et à usage unique.
- Les jetons de ces connexions sont stockés **chiffrés** (clé : `TOKEN_ENCRYPTION_KEY`, sinon dérivée de `SECRET_KEY`). Si tu changes `SECRET_KEY`, les jetons deviennent illisibles : les utilisateurs devront reconnecter leur plateforme. Définis `TOKEN_ENCRYPTION_KEY` (clé Fernet : `python -c "from cryptography.fernet import Fernet; print(Fernet.generate_key().decode())"`) pour ne pas dépendre de `SECRET_KEY`.
- Les anciennes sessions et les anciens comptes OAuth sont repris automatiquement : le jeton déjà enregistré devient leur connexion au premier chargement de page, sans reconnexion.
- Dans la session, `user_platform` et `access_token` désignent maintenant la plateforme Git **connectée** (c'est ce que lit tout le code des dépôts). L'identité du compte est dans `session['account_platform']` et dans `users.platform`. Pour un futur développement : ne retrouve jamais un compte avec `session['user_platform']`, utilise `session['user_id']`.

**Un e-mail = un compte**
- Refus à l'inscription par e-mail, à la création d'un compte OAuth dont l'adresse est déjà prise (message « adresse déjà utilisée, connecte-toi avec la méthode d'origine »), et au changement d'adresse (réponse 409).
- Un compte OAuth déjà existant dont le fournisseur renvoie une adresse déjà prise garde son ancienne adresse (il peut quand même se connecter). Une adresse vide ne remplace plus l'adresse enregistrée.
- Un compte créé par e-mail ne peut pas changer son adresse depuis les paramètres (c'est son identifiant de connexion) : il faudrait revérifier la nouvelle adresse.
- **Migration** : au démarrage l'index unique `uq_users_email_lower` est créé SEULEMENT s'il n'y a aucun doublon. Si des doublons existent déjà (probable : une même personne connectée avec GitHub puis GitLab), l'index n'est pas créé, un avertissement est écrit dans les logs et `GET /admin/api/duplicate-emails` (admin) liste les comptes concernés. Le contrôle applicatif protège quand même tous les nouveaux comptes. Fusionne ou désactive les doublons, puis redémarre pour créer l'index.

**À savoir / limites**
- Les jetons personnels et ceux des Plugins (`git_tokens.py`, stockés en clair) restent indépendants de cette règle : ils continuent à permettre d'autres plateformes. La règle « une seule plateforme » s'applique à la connexion OAuth. Dis-moi si tu veux aussi restreindre les jetons personnels.
- Le jeton OAuth d'origine des anciens comptes reste en clair dans `users.access_token` tant qu'ils ne se déconnectent pas ; il est effacé à la déconnexion. À chiffrer ou supprimer dans un second temps.
- Bitbucket n'apparaît « non configuré » que si `BITBUCKET_CLIENT_ID` est absent chez toi.
- Non testé contre de vrais GitHub / GitLab / Bitbucket ni contre PostgreSQL : seuls la logique, les routes, la page et le comportement dans le navigateur le sont.

**À tester sur une copie de ta base**
1. Compte e-mail : dashboard → **Install** → GitHub → autoriser → retour sur `/integrations` « connecté » → ouvrir le forge : les dépôts se chargent.
2. Même compte : GitLab est grisé (« Disconnect the current platform first »). Déconnecter GitHub, connecter GitLab.
3. Un autre compte Mindus essaie de connecter le même compte GitLab : refusé.
4. Compte créé avec GitHub : ouvrir le dashboard sans se reconnecter : la pastille « GitHub · @ton-nom » apparaît.
5. Inscription par e-mail avec l'adresse d'un compte GitHub existant : refusée.
6. Vérifier dans les logs au démarrage : table `git_connections` et index `uq_users_email_lower` (ou l'avertissement sur les doublons).

## 6ter. Inscription par e-mail : configuration et limites

**Variables d'environnement (toutes facultatives)**

| Variable | Rôle |
|---|---|
| `RESEND_API_KEY` + `MAIL_FROM` | envoi des e-mails via Resend (domaine d'envoi à vérifier chez eux) |
| `SMTP_HOST`, `SMTP_PORT`, `SMTP_USER`, `SMTP_PASSWORD`, `MAIL_FROM` | alternative : n'importe quel SMTP (`SMTP_SECURITY=starttls` ou `ssl`) |
| `EMAIL_SIGNUP_REQUIRE_VERIFICATION` | `0` pour ne pas exiger la vérification d'adresse même si les e-mails sont configurés |
| `TRUSTED_PROXY_HOPS` | nombre de proxys devant ton application (1 sur Render ; 2 si tu ajoutes Cloudflare). Sert aux limites par IP |
| `ALLOWED_ORIGINS` | autres noms de domaine autorisés à appeler l'inscription (séparés par des virgules) |
| `TOKEN_ENCRYPTION_KEY` | clé Fernet pour chiffrer les jetons des plateformes Git connectées (sinon dérivée de `SECRET_KEY`) |

**Comportement selon la configuration**
- **E-mails configurés** : un lien de confirmation est envoyé ; les 12 crédits gratuits ne sont donnés qu'après le clic (sinon des comptes jetables les multiplieraient) ; « Forgot password? » apparaît.
- **E-mails NON configurés** : l'inscription marche, les 12 crédits sont donnés tout de suite, mais il n'y a ni vérification ni réinitialisation de mot de passe. Un utilisateur qui oublie son mot de passe est bloqué : configure l'envoi d'e-mails avant de promouvoir cette inscription.

**Sécurité en place** : mot de passe stocké sous forme d'empreinte salée (jamais en clair) ; verrouillage 15 min après 5 échecs ; limites par IP (4 inscriptions/h, 10/jour, 15 connexions/15 min) ; message d'erreur unique à la connexion ; liens de vérification (7 j) et de réinitialisation (1 h, usage unique) signés ; contrôle de l'en-tête Origin ; champ piège anti-robots ; pas de fusion avec un compte GitHub/GitLab/… de même adresse.

**Limites connues**
- Les limites par IP sont en mémoire, par processus (tu as plusieurs workers) : elles freinent, elles n'arrêtent pas une attaque déterminée. Le verrouillage par compte, lui, est en base et vaut pour tous les workers.
- Pas encore d'écran « changer mon mot de passe » dans les paramètres, ni de bandeau « confirme ton e-mail » dans le dashboard.
- Une session ouverte n'est pas coupée quand le mot de passe est changé (sessions par cookie).
- Les 4 icônes de la page de connexion sont chargées depuis des CDN externes (jsdelivr, postimg). Si l'un tombe, la case reste vide. Héberge-les dans `static/img/` quand tu pourras.
- Ta politique de confidentialité doit mentionner le traitement de l'e-mail et du mot de passe (empreinte) : à faire valider.

**À tester sur une copie de ta base**
1. Au démarrage, les 6 colonnes et l'index `uq_users_email_platform` doivent apparaître dans la table `users`.
2. Inscris-toi avec une vraie adresse : le compte apparaît avec `platform = 'email'`, une empreinte dans `password_hash`, et (e-mails configurés) 0 crédit jusqu'au clic sur le lien.
3. Reconnecte-toi, essaie un mauvais mot de passe 5 fois (verrouillage), puis « Forgot password? ».
4. Supprime ce compte depuis la page paramètres.

## 6bis. À tester sur une COPIE de ta base avant de lancer

**Suppression de compte** (non testée contre PostgreSQL : SQLAlchemy et la base n'étaient pas disponibles ici ; seul le plan de suppression est testé) :
1. Crée un compte de test, avec un projet, un message, un abonnement Stripe de test.
2. Page paramètres → « Delete my account » → tape DELETE.
3. Vérifie dans la base : `SELECT * FROM users WHERE id = <id>` ne renvoie rien ; aucune autre table ne contient encore `user_id = <id>` ; l'abonnement est annulé dans le Dashboard Stripe.
4. Si la suppression échoue, rien n'est effacé et l'erreur exacte est dans les logs (`Suppression du compte ... annulée`). Envoie-la-moi.

**Téléchargement ZIP** : demande à l'IA « donne-moi tout ça dans un zip », clique sur le bouton. Si rien ne se télécharge, ouvre la console du navigateur (onglet Network, ligne `/api/chat/zip/...`) et envoie-moi le code de statut.

## 7. Phases 4 et 5 — ce qui ne se code pas

**Semaines 2 à 4 : 10 clients payants à la main.**
- Cible : freelances et agences web qui livrent des sites à des clients.
- Démo en direct : tu génères et tu déploies un site pendant l'appel, sur leur propre cas.
- Offre pilote : un pack Pro à 39 €, paiement Stripe tout de suite. Pas de « je vous envoie un lien plus tard ».
- Objectif chiffré : 30 démos → au moins 3 payeurs.

**Décision à 30 jours.**
- 3 payeurs ou plus : tu continues et tu optimises les marges avec le rapport de coût.
- Moins de 3 payeurs : le problème est l'offre ou la cible, pas le code. Change de cible (ou d'angle) avant d'ajouter la moindre fonction.
