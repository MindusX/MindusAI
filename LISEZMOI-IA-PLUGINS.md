# Mindus Forge — IA plus puissante + plugins « Install » en un clic (comme ChatGPT)

## 1. Ce que fait « Install » maintenant
Comme dans ChatGPT : l'utilisateur ouvre **Plugins**, appuie sur **Install** → une page de connexion dédiée s'ouvre
(`/plugins/connect/<plateforme>`) avec le logo, les permissions demandées et un bouton **Continuer vers <plateforme>**
→ il se connecte sur la page **officielle** de la plateforme, clique « Autoriser » → la fenêtre se ferme et le plugin
apparaît « connecté ». Plus aucune clé API à créer ni à copier. Le jeton est renouvelé automatiquement.
Menu ⋯ d'un plugin connecté : **Reconnect** / **Disconnect**. Mobile / appli installée : même parcours en page entière.

Techniquement : OAuth 2.0 « authorization code » + **PKCE S256** (norme utilisée par les apps ChatGPT et le protocole MCP),
`state` à usage unique lié à la session (10 min), `return_to` limité aux chemins internes, secret jamais envoyé au navigateur.

> **Une seule chose à faire de ton côté, une fois par plateforme** : créer une « OAuth app » chez elle et mettre son
> identifiant + secret dans Render → Environment. (Comme OpenAI, qui s'enregistre chez chaque service.)
> Tant que ce n'est pas fait, la plateforme garde le mode **clé guidé** (la page de connexion ouvre la bonne page de la
> plateforme avec les étapes) — rien ne casse.

### Réglage (par plateforme)
- Adresse de retour à déclarer chez la plateforme : `https://TON-DOMAINE/api/plugins/oauth/callback/<slug>`
  (ex. `.../callback/github`). Domaine forcé par `PLUGIN_OAUTH_BASE_URL` ou `PUBLIC_BASE_URL` sinon celui de la requête.
- Variables Render : `PLUGIN_OAUTH_<SLUG>_CLIENT_ID` et `PLUGIN_OAUTH_<SLUG>_CLIENT_SECRET` (ex. `PLUGIN_OAUTH_GITHUB_CLIENT_ID`).
  Familles : `GOOGLE_CLIENT_ID/SECRET` (gmail, google_drive, google_calendar, google_sheets, firebase, gcp),
  `MICROSOFT_CLIENT_ID/SECRET` (outlook), `ATLASSIAN_CLIENT_ID/SECRET` (jira).
- **GitHub et Bitbucket : application séparée obligatoire.** Le plugin ne réutilise plus l'application de
  connexion au site (`GITHUB_CLIENT_ID`, configurée pour `/auth/github/callback`). Sans `PLUGIN_OAUTH_GITHUB_CLIENT_ID`/`_SECRET`,
  le plugin reste en mode « clé » guidé.
- **Tableau de bord admin** : `GET /api/plugins/oauth/setup` (connecté en admin) liste chaque plateforme, si elle est prête,
  l'adresse de retour exacte et les variables attendues.

| Plateforme (slug) | Où créer l'app OAuth | Notes |
|---|---|---|
| GitHub (`github`) | github.com/settings/developers → New OAuth App | scopes demandés : repo, workflow, read:user |
| GitLab (`gitlab`) | gitlab.com/-/user_settings/applications | confidentielle, scopes api + read_user |
| Bitbucket (`bitbucket`) | Workspace settings → OAuth consumers | permissions choisies dans le consumer |
| Vercel (`vercel`) | Team Settings → Apps (Sign in with Vercel) | à vérifier : l'étendue du jeton pour déployer |
| Netlify (`netlify`) | app.netlify.com/applications | |
| Supabase (`supabase`) | Organization settings → OAuth Apps | scopes réglés à la création |
| Google (`gmail`, `google_*`, `firebase`, `gcp`) | console.cloud.google.com → API et services → Identifiants | activer les API ; Gmail/Drive = scopes « restreints » : vérification Google requise pour le public (mode Test : 100 utilisateurs) |
| Outlook (`outlook`) | entra.microsoft.com → App registrations | redirect URI de type Web |
| Slack (`slack`) | api.slack.com/apps → OAuth & Permissions | bot scopes : channels:read, channels:history, groups:read, chat:write, users:read |
| Discord (`discord`) | discord.com/developers/applications → OAuth2 | |
| Notion (`notion`) | notion.so/my-integrations → intégration **publique** | |
| Linear (`linear`) | linear.app/settings/api → OAuth applications | |
| Jira (`jira`) | developer.atlassian.com/console/myapps → OAuth 2.0 (3LO) | scopes read:jira-work, write:jira-work, read:me, offline_access |
| Asana (`asana`) | app.asana.com/0/my-apps | |
| HubSpot (`hubspot`) | developers.hubspot.com → Apps → Auth | |
| Airtable (`airtable`) | airtable.com/create/oauth | PKCE obligatoire (déjà fait) |
| DigitalOcean (`digitalocean`) | cloud.digitalocean.com/account/api/applications | |
| Heroku (`heroku`) | dashboard.heroku.com/account/applications | |

Les autres plateformes (Render, Tiiny, Cloudflare, Stripe, Telegram, npm…) n'ont pas d'OAuth public : elles gardent le
mode clé guidé, désormais dans la même page de connexion.

## 2. L'IA : ce qui a été ajouté
Nouveaux outils (function calling, chaînés par la boucle de `chat_engine.py`) :

| Outil | Rôle |
|---|---|
| `deep_research` | recherche approfondie : plusieurs requêtes en parallèle, lecture des meilleures sources (≤2 par site), dossier de preuves numérotées, signaux de convergence |
| `browse_page` / `browse_click` / `browse_submit_form` | navigation à session (cookies conservés) : texte, liens et formulaires numérotés ; `render_js=true` exécute le JavaScript (Chromium déjà installé) |
| `extract_page_data` | tableaux, métadonnées, JSON-LD, titres, liens, flux RSS, e-mails |
| `http_request` | appel d'API (GET libre ; POST/PUT/PATCH/DELETE seulement sur ordre explicite **qui nomme le site**) |
| `calculate`, `current_datetime` | calcul exact (évaluateur sûr, sans eval) ; date/heure par fuseau |
| `list_connected_apps`, `app_read`, `app_write` | l'IA agit dans les apps connectées : Slack, Notion, Linear, Gmail, Agenda, Drive, Sheets, Outlook, Jira, Asana, Airtable, HubSpot, Stripe (lecture seule), Sentry, Telegram |

Aussi : la recherche web **fonctionne sans clé** (repli DuckDuckGo puis Wikipédia ; Brave si `BRAVE_API_KEY`), alors qu'avant
`web_search` disparaissait sans clé Tavily/Serper.

**Sécurité** : contenu web = donnée non fiable ; chaque adresse et chaque redirection est validée (anti-SSRF) ; écrire sur
Internet ou dans une app exige un ordre clair de l'utilisateur ; dès que l'IA a lu du web, le moteur retire les outils d'app
du tour (une page piégée ne peut pas faire envoyer un e-mail) ; formulaires de mot de passe / carte refusés ; cadence limitée.

Variables facultatives : `BROWSER_JS_ENABLED` (1/0), `INTERNET_TOOLS_PER_MINUTE` (30), `WEB_SEARCH_KEYLESS` (1/0), `BRAVE_API_KEY`.

## 3. Fichiers
Nouveaux : `plugin_oauth.py`, `plugin_connect_routes.py`, `internet_tools.py`, `app_tools.py`, `templates/plugin_connect.html`,
`templates/plugin_oauth_done.html`, `static/js/plugin-logos.js`, `tests/test_plugin_oauth.py`, `tests/test_internet_tools.py`.
Modifiés : `app.py` (enregistre le blueprint), `plugins_routes.py` (`oauth_ready`), `plugins_handlers.py` (jeton renouvelé),
`templates/plugins.html` (bouton Install, fenêtre de connexion, Reconnect), `web_search_tools.py`, `chat_tools.py`, `chat_engine.py`.
Tests : `python -m unittest tests.test_plugin_oauth tests.test_internet_tools -v` (40 tests, sans réseau ni base).

## 4. Limites honnêtes
- Je n'ai pas pu tester contre les **vrais** fournisseurs (pas de réseau ni de comptes) : le flux est testé avec un faux
  fournisseur. Les adresses d'autorisation de Vercel, Supabase et Netlify ont été vérifiées dans leur documentation ; les
  autres suivent les standards connus. Si une plateforme refuse, `/api/plugins/oauth/setup` + les logs `[PluginOAuth]` disent pourquoi.
- Les jetons sont stockés comme avant dans `user_plugin_connections` (non chiffrés) : à chiffrer si tu ouvres le site au public.
- DuckDuckGo sans clé peut être bloqué depuis certains hébergeurs (Wikipédia prend alors le relais) : pour une recherche fiable, garde Tavily ou ajoute Brave.
- `render_js` lance Chromium (≈ 300 Mo de RAM, une page à la fois) : à couper avec `BROWSER_JS_ENABLED=0` si le plan Render est trop petit.
