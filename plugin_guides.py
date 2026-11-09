"""
plugin_guides.py
================
Guides « Créer ma clé » : pour CHAQUE plugin, ce qu'il faut faire chez le service pour obtenir sa clé,
expliqué pas à pas, avec le lien direct vers la bonne page.

  get_guide(slug, cfg, lang)   -> guide complet (traduit dans la langue de l'utilisateur si possible)
  build_token(slug, fields)    -> assemble la clé finale à partir des champs séparés (ex. email + jeton -> « email:jeton »)
  friendly_error(slug, error)  -> explication simple quand le service refuse la clé

Un guide :
  key_label    nom de la clé (« API key », « Personal access token »...)
  url          page où CRÉER la clé (s'ouvre dans un nouvel onglet ; pré-remplie quand le service le permet)
  steps        2 à 5 actions courtes
  perms        permissions / portées à cocher (affichées en pastilles)
  fields       champs à remplir : [{id, label, placeholder, secret, strip_spaces}] ; plusieurs champs = clé composée
  looks        expression régulière du début d'une clé de ce service (simple AVERTISSEMENT, jamais bloquant)
  looks_hint   exemple lisible du format (« commence par rnd_ »)
  note         remarque importante (sécurité, limite...)
  minutes      durée estimée

Les textes sont rédigés en anglais ; ils sont traduits à la volée (translation_service, avec cache) selon la langue de l'utilisateur.
Les liens viennent du catalogue (plugins_config.docs_url) ou de la documentation officielle du service ; si un service change
sa page, corrigez uniquement `url` ici.
"""

import logging
import re
from typing import Dict, List, Optional

logger = logging.getLogger(__name__)

_PASTE = {'id': 'key', 'secret': True}


def _g(label, url, steps, perms=None, looks=None, looks_hint=None, note=None, minutes=1, fields=None, button=None):
    return {'key_label': label, 'url': url, 'steps': steps, 'perms': perms or [], 'looks': looks, 'looks_hint': looks_hint,
            'note': note, 'minutes': minutes, 'fields': fields, 'button': button}


def _f(id_, label, placeholder='', secret=True, strip_spaces=False):
    return {'id': id_, 'label': label, 'placeholder': placeholder, 'secret': secret, 'strip_spaces': strip_spaces}


GUIDES: Dict[str, dict] = {
    # ------------------------------------------------------------ HÉBERGEMENT
    'vercel': _g('Access token', 'https://vercel.com/account/tokens',
                 ['Sign in to Vercel.', 'Click "Create Token".', 'Name it "Mindus" and choose your account as the scope.',
                  'Set the expiration you prefer, then click "Create".', 'Copy the token now: Vercel shows it only once.'],
                 perms=['Full access to your account (to create projects and deploy)']),
    'render': _g('API key', 'https://dashboard.render.com/u/settings#api-keys',
                 ['Sign in to Render.', 'Open Account Settings > API Keys.', 'Click "Create API Key" and name it "Mindus".',
                  'Copy the key (it starts with rnd_).'],
                 looks=r'^rnd_', looks_hint='starts with rnd_',
                 note='A Render key can reach all your workspaces. Keep it private; you can delete it at any time on the same page.'),
    'netlify': _g('Personal access token', 'https://app.netlify.com/user/applications#personal-access-tokens',
                  ['Sign in to Netlify.', 'Under "Personal access tokens", click "New access token".',
                   'Describe it "Mindus", choose an expiration, then click "Generate token".', 'Copy the token now.'],
                  looks=r'^nf[pcu]_|^[A-Za-z0-9_\-]{30,}$'),
    'cloudflare': _g('API token', 'https://dash.cloudflare.com/profile/api-tokens',
                     ['Sign in to Cloudflare.', 'Click "Create Token", then "Create Custom Token".',
                      'Add the permissions listed below.', 'Under "Account Resources", choose your account.',
                      'Click "Continue to summary", then "Create Token", and copy it.'],
                     perms=['Account > Cloudflare Pages > Edit', 'Account > Account Settings > Read'],
                     note='"Account Settings: Read" lets Mindus find your account automatically.', minutes=2),
    'tiiny': _g('API key', 'https://tiiny.host/dashboard',
                ['Sign in to Tiiny Host (TinyPages) with an account on a plan that includes API access.',
                 'Open your dashboard and find the API / Developers section.', 'Create an API key and copy it.'],
                note='Optional: if the platform already provides a TinyPages key, you do not need to add yours.'),
    'railway': _g('Account token', 'https://railway.com/account/tokens',
                  ['Sign in to Railway.', 'Open Account Settings > Tokens.', 'Click "Create Token" and name it "Mindus".',
                   'Choose "No workspace" so the token works on all your projects, then copy it.']),
    'flyio': _g('Access token', 'https://fly.io/user/personal_access_tokens',
                ['Sign in to Fly.io.', 'Click "Create token" and name it "Mindus".', 'Copy the token.']),
    'surge': _g('Surge token', 'https://surge.sh/help/getting-started-with-surge',
                ['Surge gives its token only in a terminal.', 'Run "npx surge login", then "npx surge token".', 'Copy the token it prints.'],
                note='This one needs a terminal. If you prefer, use Vercel or Netlify instead: no terminal needed.', minutes=3),
    # ------------------------------------------------------------ CODE
    'github': _g('Personal access token (classic)',
                 'https://github.com/settings/tokens/new?scopes=repo,workflow&description=Mindus%20Forge',
                 ['Sign in to GitHub: the page opens with the right permissions already ticked.',
                  'Scroll down and click "Generate token".', 'Copy the token (it starts with ghp_).'],
                 perms=['repo', 'workflow'], looks=r'^(ghp_|github_pat_|gho_)', looks_hint='starts with ghp_ or github_pat_',
                 note='Choose a long expiration, or "No expiration", so your deployments keep working.'),
    'ghpages': _g('Personal access token (classic)',
                  'https://github.com/settings/tokens/new?scopes=repo,workflow&description=Mindus%20Forge',
                  ['Sign in to GitHub: the page opens with the right permissions already ticked.',
                   'Scroll down and click "Generate token".', 'Copy the token (it starts with ghp_).'],
                  perms=['repo', 'workflow'], looks=r'^(ghp_|github_pat_|gho_)', looks_hint='starts with ghp_ or github_pat_'),
    'gitlab': _g('Personal access token',
                 'https://gitlab.com/-/user_settings/personal_access_tokens?name=Mindus&scopes=api',
                 ['Sign in to GitLab: the form opens pre-filled with the name and the "api" permission.',
                  'Choose an expiration date (GitLab requires one).', 'Click "Create personal access token" and copy it.'],
                 perms=['api'], looks=r'^glpat-', looks_hint='starts with glpat-'),
    'bitbucket': _g('Atlassian API token', 'https://id.atlassian.com/manage-profile/security/api-tokens',
                    ['Sign in to Atlassian.', 'Click "Create API token", name it "Mindus" and create it.', 'Copy the token.',
                     'Type the email of your Atlassian account in the first field.'],
                    fields=[_f('email', 'Atlassian email', 'you@example.com', secret=False), _f('token', 'API token', 'Paste the token')],
                    minutes=2),
    'git': _g('Access token', 'https://git-scm.com/',
              ['Open the settings of your Git host (Gitea, Forgejo, self-hosted...).',
               'Create a personal access token with read and write access to repositories.', 'Copy it.'], minutes=2),
    'npm': _g('Access token', 'https://www.npmjs.com/settings/tokens',
              ['Sign in to npm.', 'Click your avatar > Access Tokens > "Generate New Token".',
               'Choose "Automation" (classic) or a granular token with read and write on your packages.', 'Copy the token (it starts with npm_).'],
              looks=r'^npm_', looks_hint='starts with npm_'),
    'pypi': _g('API token', 'https://pypi.org/manage/account/token/',
               ['Sign in to PyPI.', 'Click "Add API token" and name it "Mindus".', 'Scope: "Entire account" (or one project).', 'Copy the token (starts with pypi-).'],
               looks=r'^pypi-', looks_hint='starts with pypi-'),
    'nuget': _g('API key', 'https://www.nuget.org/account/apikeys',
                ['Sign in to NuGet.', 'Click "Create".', 'Name it "Mindus", select Push permissions and glob pattern "*".', 'Create and copy the key.']),
    # ------------------------------------------------------------ DÉPLOIEMENT
    'docker': _g('Access token', 'https://hub.docker.com/settings/security',
                 ['Sign in to Docker Hub.', 'Click "New Access Token".', 'Name it "Mindus" and choose "Read & Write".', 'Generate and copy it.'],
                 perms=['Read & Write'], looks=r'^dckr_pat_', looks_hint='starts with dckr_pat_'),
    'kubernetes': _g('Service account token', 'https://kubernetes.io/docs/reference/access-authn-authz/authentication/',
                     ['This is an advanced setup (cluster administrators).', 'Create a service account with deploy rights.',
                      'Generate its token (kubectl create token <name>) and paste it.'], minutes=5),
    'aws': _g('Access key', 'https://console.aws.amazon.com/iam/home#/security_credentials',
              ['Sign in to the AWS console.', 'Open IAM > Your security credentials > "Create access key".', 'Copy the access key.'],
              note='Prefer an IAM user limited to the services you need, never your root account.', minutes=3),
    # ------------------------------------------------------------ BASES DE DONNÉES
    'mongodb': _g('Atlas API key', 'https://www.mongodb.com/docs/atlas/configure-api-access/',
                  ['Sign in to MongoDB Atlas.', 'Open Organization Access > API Keys > "Create API Key".', 'Give it the "Project Owner" role.', 'Copy the key.'], minutes=3),
    'postgres': _g('Connection string', 'https://www.postgresql.org/docs/',
                   ['Your database provider shows a "connection string" (Neon, Supabase, Render, etc.).',
                    'It looks like postgresql://user:password@host/database.', 'Copy it and paste it here.'],
                   looks=r'^postgres(ql)?://', looks_hint='starts with postgresql://'),
    'supabase': _g('Access token', 'https://supabase.com/dashboard/account/tokens',
                   ['Sign in to Supabase.', 'Click "Generate new token".', 'Name it "Mindus" and generate.', 'Copy the token (starts with sbp_).'],
                   looks=r'^sbp_', looks_hint='starts with sbp_'),
    'neon': _g('API key', 'https://console.neon.tech/app/settings/api-keys',
               ['Sign in to Neon.', 'Click "Create new API key" and name it "Mindus".', 'Copy the key (starts with napi_).'],
               looks=r'^napi_', looks_hint='starts with napi_'),
    'turso': _g('Platform token', 'https://turso.tech/app',
                ['Sign in to Turso.', 'Run "turso auth api-tokens mint mindus" in a terminal (or create an API token in the dashboard).', 'Copy the token.'], minutes=3),
    'upstash': _g('API key', 'https://console.upstash.com/account/api',
                  ['Sign in to Upstash.', 'Open Account > Management API > "Create API Key".', 'Copy the key and type your account email in the first field.'],
                  fields=[_f('email', 'Upstash email', 'you@example.com', secret=False), _f('key', 'API key', 'Paste the key')]),
    'airtable': _g('Personal access token', 'https://airtable.com/create/tokens',
                   ['Sign in to Airtable.', 'Click "Create new token" and name it "Mindus".', 'Add the scopes below.',
                    'Under "Access", add the bases you want to use.', 'Click "Create token" and copy it.'],
                   perms=['data.records:read', 'data.records:write', 'schema.bases:read'], looks=r'^pat', looks_hint='starts with pat', minutes=2),
    'cloudinary': _g('API credentials', 'https://console.cloudinary.com/settings/api-keys',
                     ['Sign in to Cloudinary.', 'Open Settings > API Keys.', 'Copy the three values: cloud name, API key and API secret.'],
                     fields=[_f('cloud', 'Cloud name', 'my-cloud', secret=False), _f('key', 'API key', '123456789012345', secret=False),
                             _f('secret', 'API secret', 'Paste the secret')]),
    'r2': _g('R2 API token', 'https://dash.cloudflare.com/?to=/:account/r2/api-tokens',
             ['Sign in to Cloudflare.', 'Open R2 > "Manage R2 API Tokens" > "Create API token".', 'Choose "Object Read & Write".', 'Create and copy the token.'], minutes=2),
    # ------------------------------------------------------------ IA
    'openai': _g('API key', 'https://platform.openai.com/api-keys',
                 ['Sign in to the OpenAI platform.', 'Click "Create new secret key" and name it "Mindus".', 'Copy the key now: it is shown only once.'],
                 looks=r'^sk-', looks_hint='starts with sk-', note='OpenAI API usage is billed to your OpenAI account. Add a payment method and a spending limit there.'),
    'anthropic': _g('API key', 'https://console.anthropic.com/settings/keys',
                    ['Sign in to the Anthropic Console.', 'Click "Create Key" and name it "Mindus".', 'Copy the key now: it is shown only once.'],
                    looks=r'^sk-ant-', looks_hint='starts with sk-ant-', note='API usage is billed to your Anthropic account.'),
    'groq': _g('API key', 'https://console.groq.com/keys',
               ['Sign in to Groq.', 'Click "Create API Key" and name it "Mindus".', 'Copy the key (starts with gsk_).'],
               looks=r'^gsk_', looks_hint='starts with gsk_'),
    'gemini': _g('API key', 'https://aistudio.google.com/app/apikey',
                 ['Sign in with your Google account.', 'Click "Create API key".', 'Copy the key (starts with AIza).'],
                 looks=r'^AIza', looks_hint='starts with AIza'),
    # ------------------------------------------------------------ PAIEMENT / AUTH
    'stripe': _g('Secret key', 'https://dashboard.stripe.com/apikeys',
                 ['Sign in to Stripe.', 'Stay in "Test mode" while you build (switch in the top bar).',
                  'Under "Secret key", click "Reveal", or "Create restricted key" for tighter access.', 'Copy the key (starts with sk_test_ or sk_live_).'],
                 looks=r'^(sk|rk)_(test|live)_', looks_hint='starts with sk_test_ or sk_live_',
                 note='Never share a live secret key. Start with the test key: no real money moves.'),
    'paypal': _g('REST API credentials', 'https://developer.paypal.com/dashboard/applications',
                 ['Sign in to PayPal Developer.', 'Open Apps & Credentials and click "Create App".', 'Copy the Client ID and the Secret.'],
                 fields=[_f('id', 'Client ID', 'Paste the Client ID', secret=False), _f('secret', 'Secret', 'Paste the Secret')],
                 note='Use "Sandbox" first to test without real money.', minutes=2),
    'clerk': _g('Secret key', 'https://dashboard.clerk.com/last-active?path=api-keys',
                ['Sign in to Clerk and open your application.', 'Go to API keys.', 'Copy the "Secret key" (starts with sk_).'],
                looks=r'^sk_(test|live)_', looks_hint='starts with sk_test_ or sk_live_'),
    'auth0': _g('Management API token', 'https://manage.auth0.com/#/applications',
                ['Sign in to Auth0.', 'Open Applications > APIs > "Auth0 Management API" > API Explorer.', 'Copy the access token shown there.'],
                note='This test token expires quickly. For long-term use, create a Machine-to-Machine application.', minutes=3),
    # ------------------------------------------------------------ COMMUNICATION
    'gmail': _g('Gmail app password', 'https://myaccount.google.com/apppasswords',
                ['Sign in to your Google account (2-step verification must be on).', 'Create an app password named "Mindus".',
                 'Copy the 16 characters (spaces do not matter).', 'Type your Gmail address in the first field.'],
                fields=[_f('email', 'Gmail address', 'you@gmail.com', secret=False),
                        _f('password', 'App password (16 characters)', 'abcd efgh ijkl mnop', strip_spaces=True)],
                note='This is NOT your normal Gmail password. An app password can be revoked at any time.', minutes=2),
    'outlook': _g('Outlook app password', 'https://account.live.com/proofs/AppPassword',
                  ['Sign in to your Microsoft account (2-step verification must be on).', 'Create a new app password.',
                   'Copy it and type your Outlook address in the first field.'],
                  fields=[_f('email', 'Outlook address', 'you@outlook.com', secret=False),
                          _f('password', 'App password', 'Paste the app password', strip_spaces=True)],
                  note='This is NOT your normal password.', minutes=2),
    'sendgrid': _g('API key', 'https://app.sendgrid.com/settings/api_keys',
                   ['Sign in to SendGrid.', 'Click "Create API Key" and name it "Mindus".', 'Choose "Restricted Access" and turn on "Mail Send".', 'Copy the key now.'],
                   perms=['Mail Send'], looks=r'^SG\.', looks_hint='starts with SG.'),
    'resend': _g('API key', 'https://resend.com/api-keys',
                 ['Sign in to Resend.', 'Click "Create API Key" and name it "Mindus".', 'Permission: "Sending access".', 'Copy the key (starts with re_).'],
                 perms=['Sending access'], looks=r'^re_', looks_hint='starts with re_'),
    'mailgun': _g('Private API key', 'https://app.mailgun.com/settings/api_security',
                  ['Sign in to Mailgun.', 'Open Settings > API Security.', 'Click "Add new API key" and copy it.']),
    'twilio': _g('Account SID and Auth Token', 'https://console.twilio.com/',
                 ['Sign in to Twilio.', 'On the home page, find "Account Info".', 'Copy the Account SID, then click the eye to show and copy the Auth Token.'],
                 fields=[_f('sid', 'Account SID', 'AC...', secret=False), _f('token', 'Auth Token', 'Paste the Auth Token')],
                 looks=None),
    'telegram': _g('Bot token', 'https://t.me/BotFather',
                   ['Open the chat with @BotFather in Telegram.', 'Send /newbot and follow the questions (name, then username).', 'Copy the token BotFather sends you.'],
                   looks=r'^\d{6,}:[\w\-]{30,}$', looks_hint='looks like 123456789:ABC...'),
    # ------------------------------------------------------------ GOOGLE
    'google_calendar': _g('Google API key', 'https://console.cloud.google.com/apis/credentials',
                          ['Open Google Cloud Console and select (or create) a project.', 'Library: enable "Google Calendar API".',
                           'Credentials > "Create credentials" > "API key".', 'Copy the key (starts with AIza).'],
                          looks=r'^(AIza|ya29\.)', looks_hint='starts with AIza',
                          note='An API key reaches public data only. Access to private calendars needs Google sign-in (coming later).', minutes=4),
    'google_drive': _g('Google API key', 'https://console.cloud.google.com/apis/credentials',
                       ['Open Google Cloud Console and select (or create) a project.', 'Library: enable "Google Drive API".',
                        'Credentials > "Create credentials" > "API key".', 'Copy the key (starts with AIza).'],
                       looks=r'^(AIza|ya29\.)', looks_hint='starts with AIza',
                       note='An API key reaches public files only. Access to private files needs Google sign-in (coming later).', minutes=4),
    'google_sheets': _g('Google API key', 'https://console.cloud.google.com/apis/credentials',
                        ['Open Google Cloud Console and select (or create) a project.', 'Library: enable "Google Sheets API".',
                         'Credentials > "Create credentials" > "API key".', 'Copy the key (starts with AIza).'],
                        looks=r'^(AIza|ya29\.)', looks_hint='starts with AIza',
                        note='An API key reaches public sheets only. Access to private sheets needs Google sign-in (coming later).', minutes=4),
    # ------------------------------------------------------------ PRODUIT / BUSINESS
    'trello': _g('API key and token', 'https://trello.com/power-ups/admin',
                 ['Sign in to Trello and open Power-Ups admin.', 'Create a new Power-Up (any name) and generate an API key.',
                  'On the same page, click "Token" to authorize and copy the token.'],
                 fields=[_f('key', 'API key', 'Paste the API key', secret=False), _f('token', 'Token', 'Paste the token')], minutes=3),
    'asana': _g('Personal access token', 'https://app.asana.com/0/my-apps',
                ['Sign in to Asana.', 'Open My apps > "Create new token".', 'Name it "Mindus", accept the terms, and copy the token.']),
    'jira': _g('Atlassian API token', 'https://id.atlassian.com/manage-profile/security/api-tokens',
               ['Sign in to Atlassian.', 'Click "Create API token", name it "Mindus".', 'Copy the token and type your Atlassian email in the first field.'],
               fields=[_f('email', 'Atlassian email', 'you@example.com', secret=False), _f('token', 'API token', 'Paste the token')]),
    'hubspot': _g('Private app token', 'https://app.hubspot.com/l/private-apps',
                  ['Sign in to HubSpot.', 'Settings > Integrations > Private Apps > "Create private app".', 'Choose the scopes you need (for example CRM contacts).',
                   'Click "Create app" and copy the access token.'], looks=r'^pat-', looks_hint='starts with pat-', minutes=3),
    'shopify': _g('Admin API access token', 'https://help.shopify.com/en/manual/apps/app-types/custom-apps',
                  ['In your Shopify admin: Settings > Apps and sales channels > "Develop apps".', 'Create an app, then "Configure Admin API scopes" and tick what you need.',
                   'Click "Install app", then "Reveal token once" and copy it.', 'Type your shop address (my-shop.myshopify.com) in the first field.'],
                  fields=[_f('shop', 'Shop address', 'my-shop.myshopify.com', secret=False), _f('token', 'Admin API access token', 'shpat_...')],
                  minutes=4),
    'zapier': _g('Webhook URL', 'https://zapier.com/app/zaps',
                 ['Sign in to Zapier and create a Zap.', 'Trigger: "Webhooks by Zapier" > "Catch Hook".', 'Copy the Webhook URL it gives you.'],
                 looks=r'^https://hooks\.zapier\.com/', looks_hint='starts with https://hooks.zapier.com/', minutes=2),
    # ------------------------------------------------------------ OUTILS
    'sentry': _g('Auth token', 'https://sentry.io/settings/account/api/auth-tokens/',
                 ['Sign in to Sentry.', 'Click "Create New Token".', 'Tick the permissions you need (for example project read), create and copy.'], minutes=2),
    'posthog': _g('Personal API key', 'https://app.posthog.com/settings/user-api-keys',
                  ['Sign in to PostHog.', 'Click "Create personal API key".', 'Name it "Mindus", choose the scopes and copy the key (starts with phx_).'],
                  looks=r'^phx_', looks_hint='starts with phx_', minutes=2),
    'algolia': _g('Application ID and Admin API key', 'https://dashboard.algolia.com/account/api-keys',
                  ['Sign in to Algolia.', 'Open Settings > API Keys.', 'Copy the Application ID and the Admin API Key.'],
                  fields=[_f('app', 'Application ID', 'ABCDEFGH12', secret=False), _f('key', 'Admin API key', 'Paste the key')]),
    # ------------------------------------------------------------ CONNEXION PAR JETON POUR LES SERVICES « OAUTH » (en attendant la connexion en un clic)
    'slack': _g('Bot token', 'https://api.slack.com/apps',
                ['Create a Slack app "From scratch" and pick your workspace.', 'OAuth & Permissions: add the bot scopes you need (for example chat:write).',
                 'Click "Install to Workspace" and copy the "Bot User OAuth Token" (starts with xoxb-).'],
                looks=r'^xox[bp]-', looks_hint='starts with xoxb-', minutes=4),
    'discord': _g('Bot token', 'https://discord.com/developers/applications',
                  ['Create a new application.', 'Open the "Bot" tab and click "Reset Token".', 'Copy the token.'], minutes=3),
    'notion': _g('Internal integration token', 'https://www.notion.so/profile/integrations',
                 ['Sign in to Notion and open Integrations.', 'Create a new "Internal" integration named "Mindus".',
                  'Copy the "Internal Integration Secret".', 'In Notion, share your pages with the integration (… menu > Connections).'],
                 looks=r'^(secret_|ntn_)', looks_hint='starts with ntn_ or secret_', minutes=3),
    'linear': _g('Personal API key', 'https://linear.app/settings/account/security',
                 ['Sign in to Linear.', 'Settings > Security & access > "New API key".', 'Name it "Mindus" and copy the key (starts with lin_api_).'],
                 looks=r'^lin_api_', looks_hint='starts with lin_api_'),
    'heroku': _g('API key', 'https://dashboard.heroku.com/account',
                 ['Sign in to Heroku.', 'Open Account settings > "API Key" > "Reveal".', 'Copy the key.']),
    'digitalocean': _g('Personal access token', 'https://cloud.digitalocean.com/account/api/tokens',
                       ['Sign in to DigitalOcean.', 'Click "Generate New Token" and name it "Mindus".', 'Give it read and write scopes, then copy it (starts with dop_v1_).'],
                       perms=['Read', 'Write'], looks=r'^dop_v1_', looks_hint='starts with dop_v1_'),
    'firebase': _g('CI token', 'https://firebase.google.com/docs/cli#cli-ci-systems',
                   ['Install the Firebase CLI, then run "firebase login:ci".', 'Sign in in the browser window.', 'Copy the token printed in the terminal.'], minutes=4),
    'amplify': _g('Access key', 'https://console.aws.amazon.com/iam/home#/security_credentials',
                  ['Sign in to the AWS console.', 'IAM > Your security credentials > "Create access key".', 'Copy it.'], minutes=3),
    'azure': _g('Access token', 'https://portal.azure.com/',
                ['Advanced setup: create a service principal with deploy rights.', 'Copy its secret.'], minutes=6),
    'gcp': _g('Access token', 'https://console.cloud.google.com/iam-admin/serviceaccounts',
              ['Advanced setup: create a service account with deploy rights.', 'Create a key and copy it.'], minutes=6),
}

_GENERIC = _g('Access token', None, ['Open the page below and look for "API keys", "Tokens" or "Developers" in your account settings.',
                                       'Create a new key named "Mindus".', 'Copy it and paste it here.'], minutes=3)


# ============================================================
# TEXTES : traduction à la volée (avec cache) et accès
# ============================================================
def _tr(text: str, lang: str) -> str:
    if not text or not lang or lang == 'en':
        return text
    try:
        from translation_service import translate_text
        return translate_text(text, lang) or text
    except Exception:
        return text


def get_guide(slug: str, cfg: Optional[dict] = None, lang: str = 'en') -> dict:
    """Guide complet d'un plugin, prêt pour l'interface (clés `fields` toujours présentes)."""
    cfg = cfg or {}
    g = dict(GUIDES.get(slug) or _GENERIC)
    if not g.get('url'):
        g['url'] = cfg.get('docs_url')
    if not g.get('fields'):
        g['fields'] = [_f('key', g['key_label'], 'Paste your key here')]
    g['fields'] = [dict(f) for f in g['fields']]
    g['slug'] = slug
    g['name'] = cfg.get('name') or slug
    g['composite'] = len(g['fields']) > 1
    g['known'] = slug in GUIDES
    if lang and lang != 'en':
        g['steps'] = [_tr(s, lang) for s in g['steps']]
        g['note'] = _tr(g['note'], lang) if g.get('note') else None
        g['key_label'] = _tr(g['key_label'], lang)
        g['looks_hint'] = _tr(g['looks_hint'], lang) if g.get('looks_hint') else None
        g['perms'] = [_tr(p, lang) for p in g['perms']]
        for f in g['fields']:
            f['label'] = _tr(f['label'], lang)
    return g


# ============================================================
# ASSEMBLAGE DE LA CLÉ
# ============================================================
def build_token(slug: str, fields: Dict[str, str]) -> str:
    """
    Assemble les champs séparés en la clé attendue par le plugin (« a:b », « a:b:c »...). Nettoie les espaces,
    les guillemets collés par erreur et normalise l'adresse d'une boutique Shopify.
    """
    g = GUIDES.get(slug) or {}
    spec = g.get('fields') or [_f('key', 'key')]
    parts: List[str] = []
    for f in spec:
        v = str((fields or {}).get(f['id'], '') or '').strip().strip('"\'')
        if f.get('strip_spaces'):
            v = re.sub(r'\s+', '', v)
        if slug == 'shopify' and f['id'] == 'shop':
            v = re.sub(r'^https?://', '', v).split('/')[0].lower()
            if v and '.' not in v:
                v += '.myshopify.com'
        parts.append(v)
    if any(not p for p in parts):
        return ''
    return ':'.join(parts) if len(parts) > 1 else parts[0]


def missing_fields(slug: str, fields: Dict[str, str]) -> List[str]:
    g = GUIDES.get(slug) or {}
    spec = g.get('fields') or [_f('key', 'key')]
    return [f['label'] for f in spec if not str((fields or {}).get(f['id'], '') or '').strip()]


# ============================================================
# ERREURS EXPLIQUÉES SIMPLEMENT
# ============================================================
def friendly_error(slug: str, error: str, name: str = '') -> dict:
    """{'message', 'tips'} : la raison en mots simples + quoi vérifier. `error` = message brut de la validation."""
    e = (error or '').lower()
    g = GUIDES.get(slug) or {}
    tips: List[str] = []
    if 'format attendu' in e or 'format' in e and 'attendu' in e:
        msg = 'The key is incomplete or in the wrong format.'
        tips.append('Fill in every field, without extra spaces.')
    elif '401' in e or 'refused' in e or 'unauthorized' in e or 'invalid' in e:
        msg = f'{name or "The service"} did not accept this key.'
        tips += ['Copy the key again, completely (no missing characters).', 'Check it was not deleted or expired.']
    elif '403' in e or 'forbidden' in e or 'permission' in e:
        msg = 'The key works but it does not have enough permissions.'
        tips.append('Create it again and tick the required permissions.')
    elif '429' in e:
        msg = f'{name or "The service"} is limiting requests right now.'
        tips.append('Wait a minute and try again.')
    elif 'timeout' in e or 'réseau' in e or 'network' in e:
        msg = f'Could not reach {name or "the service"} for now.'
        tips.append('Check your connection, then try again.')
    else:
        msg = 'The key could not be checked.'
    if g.get('perms') and ('permission' in msg or '401' in e or '403' in e):
        tips.append('Required permissions: ' + ', '.join(g['perms']) + '.')
    if g.get('looks_hint'):
        tips.append(f'A {name or slug} key {g["looks_hint"]}.')
    return {'message': msg, 'tips': tips}
