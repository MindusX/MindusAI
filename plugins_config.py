"""
plugins_config.py
=================
Configuration centralisée des plateformes supportées.

Ce fichier définit :
  - PLUGINS_CATALOG : dict de toutes les plateformes disponibles
  - Helpers : get_plugin_config(), list_plugin_configs()

Chaque entrée contient :
  - Informations d'affichage (nom, description, couleurs, logo)
  - Type d'authentification (oauth / api_key / pat)
  - URLs OAuth / API
  - Scopes requis
  - Variables d'env nécessaires (si OAuth)
  - Doc officielle pour créer un token

⚠️ Pour ajouter une plateforme :
  1. Ajouter une entrée dans PLUGINS_CATALOG
  2. Ajouter son logo dans LOGOS (côté frontend plugins.html)
  3. Redémarrer le backend → le catalogue sera re-seedé automatiquement
"""

import logging

logger = logging.getLogger(__name__)


# ============================================================
# CATALOGUE DES PLATEFORMES
# ============================================================
PLUGINS_CATALOG = {

    # ============================================================
    # HOSTING (hébergement de sites / apps)
    # ============================================================
    'vercel': {
        'name': 'Vercel',
        'description': 'Deploy front-end sites and apps',
        'category': 'host',
        'icon_bg': '#111113',
        'icon_fg': '#ffffff',
        'logo_key': 'vercel',
        'is_popular': True,
        'auth_type': 'api_key',
        'auth_url': None,
        'token_url': None,
        'api_base': 'https://api.vercel.com',
        'docs_url': 'https://vercel.com/account/tokens',
        'scopes': None,
        'requires_env': [],
        'supported_frameworks': [
            'static', 'next', 'react', 'vue', 'svelte', 'angular',
            'vite', 'nuxt', 'astro',
        ],
    },
    'render': {
        'name': 'Render',
        'description': 'Host static websites (HTML/CSS/JS)',
        'category': 'host',
        'icon_bg': '#0f766e',
        'icon_fg': '#ffffff',
        'logo_key': 'render',
        'is_popular': True,
        'auth_type': 'api_key',
        'auth_url': None,
        'token_url': None,
        'api_base': 'https://api.render.com/v1',
        'docs_url': 'https://dashboard.render.com/u/settings#api-keys',
        'scopes': None,
        'requires_env': [],
        'supported_frameworks': ['static'],
    },
    'netlify': {
        'name': 'Netlify',
        'description': 'Host static sites in one click',
        'category': 'host',
        'icon_bg': '#0e9aa7',
        'icon_fg': '#ffffff',
        'logo_key': 'netlify',
        'is_popular': True,
        'auth_type': 'api_key',          # jeton personnel (aucune application OAuth à créer)
        'auth_url': None,
        'token_url': None,
        'api_base': 'https://api.netlify.com/api/v1',
        'docs_url': 'https://app.netlify.com/user/applications#personal-access-tokens',
        'scopes': None,
        'requires_env': [],
        'supported_frameworks': ['static'],
    },
    'cloudflare': {
        'name': 'Cloudflare Pages',
        'description': 'Fast static sites on the Cloudflare network',
        'category': 'host',
        'icon_bg': '#f38020',
        'icon_fg': '#ffffff',
        'logo_key': 'cloudflare',
        'is_popular': True,
        'auth_type': 'api_key',
        'auth_url': None,
        'token_url': None,
        'api_base': 'https://api.cloudflare.com/client/v4',
        'docs_url': 'https://dash.cloudflare.com/profile/api-tokens',   # permissions : « Cloudflare Pages: Edit » + « Account Settings: Read »
        'scopes': None,
        'requires_env': [],
        'supported_frameworks': ['static'],
    },
    'railway': {
        'name': 'Railway',
        'description': 'Deploy APIs and databases in seconds',
        'category': 'host',
        'icon_bg': '#6d28d9',
        'icon_fg': '#ffffff',
        'logo_key': 'railway',
        'is_popular': True,
        'auth_type': 'api_key',
        'auth_url': None,
        'token_url': None,
        'api_base': 'https://backboard.railway.app/graphql/v2',
        'docs_url': 'https://railway.app/account/tokens',
        'scopes': None,
        'requires_env': [],
        'supported_frameworks': ['static', 'node', 'python-flask'],
    },
    'flyio': {
        'name': 'Fly.io',
        'description': 'Run apps close to your users',
        'category': 'host',
        'icon_bg': '#7c3aed',
        'icon_fg': '#ffffff',
        'logo_key': 'flyio',
        'is_popular': False,
        'auth_type': 'api_key',
        'auth_url': None,
        'token_url': None,
        'api_base': 'https://api.machines.dev/v1',
        'docs_url': 'https://fly.io/user/personal_access_tokens',
        'scopes': None,
        'requires_env': [],
        'supported_frameworks': ['static', 'node', 'python-flask'],
    },
    'firebase': {
        'name': 'Firebase Hosting',
        'description': 'Google hosting for sites and apps',
        'category': 'host',
        'icon_bg': '#ffa000',
        'icon_fg': '#1a1a1a',
        'logo_key': 'firebase',
        'is_popular': False,
        'auth_type': 'oauth',
        'auth_url': 'https://accounts.google.com/o/oauth2/v2/auth',
        'token_url': 'https://oauth2.googleapis.com/token',
        'api_base': 'https://firebase.googleapis.com/v1beta1',
        'docs_url': 'https://firebase.google.com/docs/hosting/api-deploy',
        'scopes': ['https://www.googleapis.com/auth/cloud-platform'],
        'requires_env': ['GOOGLE_CLIENT_ID', 'GOOGLE_CLIENT_SECRET'],
        'supported_frameworks': ['static', 'react', 'vue'],
    },
    'digitalocean': {
        'name': 'DigitalOcean',
        'description': 'Servers and App Platform',
        'category': 'host',
        'icon_bg': '#0069ff',
        'icon_fg': '#ffffff',
        'logo_key': 'digitalocean',
        'is_popular': False,
        'auth_type': 'oauth',
        'auth_url': 'https://cloud.digitalocean.com/v1/oauth/authorize',
        'token_url': 'https://cloud.digitalocean.com/v1/oauth/token',
        'api_base': 'https://api.digitalocean.com/v2',
        'docs_url': 'https://docs.digitalocean.com/reference/api/',
        'scopes': ['read', 'write'],
        'requires_env': ['DIGITALOCEAN_CLIENT_ID', 'DIGITALOCEAN_CLIENT_SECRET'],
        'supported_frameworks': ['static', 'node', 'python-flask'],
    },
    'amplify': {
        'name': 'AWS Amplify',
        'description': 'Hosting and continuous deployment on AWS',
        'category': 'host',
        'icon_bg': '#232f3e',
        'icon_fg': '#ff9900',
        'logo_key': 'amplify',
        'is_popular': False,
        'auth_type': 'oauth',
        'auth_url': 'https://aws.amazon.com/amplify/',
        'token_url': None,
        'api_base': 'https://amplify.{region}.amazonaws.com',
        'docs_url': 'https://docs.amplify.aws/',
        'scopes': [],
        'requires_env': ['AWS_ACCESS_KEY_ID', 'AWS_SECRET_ACCESS_KEY', 'AWS_REGION'],
        'supported_frameworks': ['static', 'react', 'vue'],
    },
    'heroku': {
        'name': 'Heroku',
        'description': 'Deploy Python, Node and more',
        'category': 'host',
        'icon_bg': '#430098',
        'icon_fg': '#ffffff',
        'logo_key': 'heroku',
        'is_popular': False,
        'auth_type': 'oauth',
        'auth_url': 'https://id.heroku.com/oauth/authorize',
        'token_url': 'https://id.heroku.com/oauth/token',
        'api_base': 'https://api.heroku.com',
        'docs_url': 'https://devcenter.heroku.com/articles/platform-api-reference',
        'scopes': ['global', 'read', 'write'],
        'requires_env': ['HEROKU_CLIENT_ID', 'HEROKU_CLIENT_SECRET'],
        'supported_frameworks': ['static', 'node', 'python-flask', 'python-django'],
    },
    'surge': {
        'name': 'Surge',
        'description': 'Publish a static site from CLI',
        'category': 'host',
        'icon_bg': '#1f2937',
        'icon_fg': '#ffffff',
        'logo_key': 'surge',
        'is_popular': False,
        'auth_type': 'api_key',
        'auth_url': None,
        'token_url': None,
        'api_base': 'https://surge.surge.sh',
        'docs_url': 'https://surge.sh/help/getting-started-with-surge',
        'scopes': None,
        'requires_env': [],
        'supported_frameworks': ['static'],
    },
    'ghpages': {
        'name': 'GitHub Pages',
        'description': 'Free static site from a repository',
        'category': 'host',
        'icon_bg': '#24292f',
        'icon_fg': '#ffffff',
        'logo_key': 'ghpages',
        'is_popular': False,
        'auth_type': 'pat',
        'auth_url': None,
        'token_url': None,
        'api_base': 'https://api.github.com',
        'docs_url': 'https://github.com/settings/tokens',
        'scopes': ['repo'],
        'requires_env': [],
        'supported_frameworks': ['static'],
    },

    # ============================================================
    # CODE (repos Git)
    # ============================================================
    'github': {
        'name': 'GitHub',
        'description': 'Create repo and push generated code',
        'category': 'code',
        'icon_bg': '#ffffff',
        'icon_fg': '#0d1117',
        'logo_key': 'github',
        'is_popular': True,
        'auth_type': 'pat',
        'auth_url': None,
        'token_url': None,
        'api_base': 'https://api.github.com',
        'docs_url': 'https://github.com/settings/tokens',
        'scopes': ['repo', 'workflow'],
        'requires_env': [],
        'supported_frameworks': ['all'],
    },
    'gitlab': {
        'name': 'GitLab',
        'description': 'Git repo, CI/CD and more',
        'category': 'code',
        'icon_bg': '#fc6d26',
        'icon_fg': '#ffffff',
        'logo_key': 'gitlab',
        'is_popular': False,
        'auth_type': 'pat',
        'auth_url': None,
        'token_url': None,
        'api_base': 'https://gitlab.com/api/v4',
        'docs_url': 'https://gitlab.com/-/profile/personal_access_tokens',
        'scopes': ['api', 'write_repository'],
        'requires_env': [],
        'supported_frameworks': ['all'],
    },
    'bitbucket': {
        'name': 'Bitbucket',
        'description': 'Git repository by Atlassian (token: email:API-token, or a repository access token)',
        'category': 'code',
        'icon_bg': '#0052cc',
        'icon_fg': '#ffffff',
        'logo_key': 'bitbucket',
        'is_popular': False,
        'auth_type': 'api_key',
        'auth_url': None,
        'token_url': None,
        'api_base': 'https://api.bitbucket.org/2.0',
        'docs_url': 'https://id.atlassian.com/manage-profile/security/api-tokens',
        'scopes': None,
        'requires_env': [],
        'supported_frameworks': ['all'],
    },
    'git': {
        'name': 'Git',
        'description': 'Local git operations',
        'category': 'code',
        'icon_bg': '#f14e32',
        'icon_fg': '#ffffff',
        'logo_key': 'git',
        'is_popular': False,
        'auth_type': 'api_key',
        'auth_url': None,
        'token_url': None,
        'api_base': None,
        'docs_url': 'https://git-scm.com/',
        'scopes': None,
        'requires_env': [],
        'supported_frameworks': ['all'],
    },
    'npm': {
        'name': 'npm',
        'description': 'Publish packages to npm registry',
        'category': 'code',
        'icon_bg': '#cb3837',
        'icon_fg': '#ffffff',
        'logo_key': 'npm',
        'is_popular': False,
        'auth_type': 'api_key',
        'auth_url': None,
        'token_url': None,
        'api_base': 'https://registry.npmjs.org',
        'docs_url': 'https://www.npmjs.com/settings/tokens',
        'scopes': None,
        'requires_env': [],
        'supported_frameworks': ['all'],
    },
    'pypi': {
        'name': 'PyPI',
        'description': 'Publish Python packages',
        'category': 'code',
        'icon_bg': '#3775a9',
        'icon_fg': '#ffffff',
        'logo_key': 'pypi',
        'is_popular': False,
        'auth_type': 'api_key',
        'auth_url': None,
        'token_url': None,
        'api_base': 'https://upload.pypi.org/legacy/',
        'docs_url': 'https://pypi.org/manage/account/token/',
        'scopes': None,
        'requires_env': [],
        'supported_frameworks': ['all'],
    },
    'nuget': {
        'name': 'NuGet',
        'description': 'Publish .NET packages',
        'category': 'code',
        'icon_bg': '#004880',
        'icon_fg': '#ffffff',
        'logo_key': 'nuget',
        'is_popular': False,
        'auth_type': 'api_key',
        'auth_url': None,
        'token_url': None,
        'api_base': 'https://api.nuget.org/v3/index.json',
        'docs_url': 'https://www.nuget.org/account/apikeys',
        'scopes': None,
        'requires_env': [],
        'supported_frameworks': ['all'],
    },

    # ============================================================
    # DEPLOY (conteneurs, cloud)
    # ============================================================
    'docker': {
        'name': 'Docker Hub',
        'description': 'Push and pull container images',
        'category': 'deploy',
        'icon_bg': '#2496ed',
        'icon_fg': '#ffffff',
        'logo_key': 'docker',
        'is_popular': True,
        'auth_type': 'api_key',
        'auth_url': None,
        'token_url': None,
        'api_base': 'https://hub.docker.com/v2',
        'docs_url': 'https://hub.docker.com/settings/security',
        'scopes': None,
        'requires_env': [],
        'supported_frameworks': ['all'],
    },
    'kubernetes': {
        'name': 'Kubernetes',
        'description': 'Orchestrate containers at scale',
        'category': 'deploy',
        'icon_bg': '#326ce5',
        'icon_fg': '#ffffff',
        'logo_key': 'kubernetes',
        'is_popular': False,
        'auth_type': 'api_key',
        'auth_url': None,
        'token_url': None,
        'api_base': None,
        'docs_url': 'https://kubernetes.io/docs/reference/access-authn-authz/authentication/',
        'scopes': None,
        'requires_env': [],
        'supported_frameworks': ['all'],
    },
    'aws': {
        'name': 'AWS',
        'description': 'Amazon Web Services',
        'category': 'deploy',
        'icon_bg': '#232f3e',
        'icon_fg': '#ff9900',
        'logo_key': 'aws',
        'is_popular': False,
        'auth_type': 'api_key',
        'auth_url': None,
        'token_url': None,
        'api_base': 'https://aws.amazon.com',
        'docs_url': 'https://docs.aws.amazon.com/',
        'scopes': None,
        'requires_env': ['AWS_ACCESS_KEY_ID', 'AWS_SECRET_ACCESS_KEY', 'AWS_REGION'],
        'supported_frameworks': ['all'],
    },
    'azure': {
        'name': 'Azure',
        'description': 'Microsoft Azure cloud',
        'category': 'deploy',
        'icon_bg': '#0078d4',
        'icon_fg': '#ffffff',
        'logo_key': 'azure',
        'is_popular': False,
        'auth_type': 'oauth',
        'auth_url': 'https://login.microsoftonline.com/common/oauth2/v2.0/authorize',
        'token_url': 'https://login.microsoftonline.com/common/oauth2/v2.0/token',
        'api_base': 'https://management.azure.com',
        'docs_url': 'https://docs.microsoft.com/en-us/rest/api/azure/',
        'scopes': ['https://management.azure.com/.default'],
        'requires_env': ['AZURE_CLIENT_ID', 'AZURE_CLIENT_SECRET', 'AZURE_TENANT_ID'],
        'supported_frameworks': ['all'],
    },
    'gcp': {
        'name': 'Google Cloud',
        'description': 'Google Cloud Platform',
        'category': 'deploy',
        'icon_bg': '#4285f4',
        'icon_fg': '#ffffff',
        'logo_key': 'gcp',
        'is_popular': False,
        'auth_type': 'oauth',
        'auth_url': 'https://accounts.google.com/o/oauth2/v2/auth',
        'token_url': 'https://oauth2.googleapis.com/token',
        'api_base': 'https://cloudresourcemanager.googleapis.com/v1',
        'docs_url': 'https://cloud.google.com/docs',
        'scopes': ['https://www.googleapis.com/auth/cloud-platform'],
        'requires_env': ['GOOGLE_CLIENT_ID', 'GOOGLE_CLIENT_SECRET'],
        'supported_frameworks': ['all'],
    },

    # ============================================================
    # DATABASE
    # ============================================================
    'mongodb': {
        'name': 'MongoDB Atlas',
        'description': 'Managed MongoDB database',
        'category': 'db',
        'icon_bg': '#13aa52',
        'icon_fg': '#ffffff',
        'logo_key': 'mongodb',
        'is_popular': True,
        'auth_type': 'api_key',
        'auth_url': None,
        'token_url': None,
        'api_base': 'https://cloud.mongodb.com/api/atlas/v2',
        'docs_url': 'https://www.mongodb.com/docs/atlas/configure-api-access/',
        'scopes': None,
        'requires_env': [],
        'supported_frameworks': ['all'],
    },
    'postgres': {
        'name': 'PostgreSQL',
        'description': 'Relational database',
        'category': 'db',
        'icon_bg': '#336791',
        'icon_fg': '#ffffff',
        'logo_key': 'postgres',
        'is_popular': False,
        'auth_type': 'api_key',
        'auth_url': None,
        'token_url': None,
        'api_base': None,
        'docs_url': 'https://www.postgresql.org/docs/',
        'scopes': None,
        'requires_env': [],
        'supported_frameworks': ['all'],
    },
    'supabase': {
        'name': 'Supabase',
        'description': 'Open-source Firebase alternative',
        'category': 'db',
        'icon_bg': '#3ecf8e',
        'icon_fg': '#1a1a1a',
        'logo_key': 'supabase',
        'is_popular': False,
        'auth_type': 'api_key',
        'auth_url': None,
        'token_url': None,
        'api_base': 'https://api.supabase.com/v1',
        'docs_url': 'https://supabase.com/dashboard/account/tokens',
        'scopes': None,
        'requires_env': [],
        'supported_frameworks': ['all'],
    },

    # ============================================================
    # CI/CD & TOOLS
    # ============================================================
    'openai': {
        'name': 'OpenAI',
        'description': 'GPT models and API',
        'category': 'ci',
        'icon_bg': '#10a37f',
        'icon_fg': '#ffffff',
        'logo_key': 'openai',
        'is_popular': False,
        'auth_type': 'api_key',
        'auth_url': None,
        'token_url': None,
        'api_base': 'https://api.openai.com/v1',
        'docs_url': 'https://platform.openai.com/api-keys',
        'scopes': None,
        'requires_env': [],
        'supported_frameworks': ['all'],
    },
    'anthropic': {
        'name': 'Anthropic',
        'description': 'Claude models',
        'category': 'ci',
        'icon_bg': '#d97706',
        'icon_fg': '#ffffff',
        'logo_key': 'anthropic',
        'is_popular': False,
        'auth_type': 'api_key',
        'auth_url': None,
        'token_url': None,
        'api_base': 'https://api.anthropic.com/v1',
        'docs_url': 'https://console.anthropic.com/account/keys',
        'scopes': None,
        'requires_env': [],
        'supported_frameworks': ['all'],
    },
    'slack': {
        'name': 'Slack',
        'description': 'Send notifications to Slack',
        'category': 'ci',
        'icon_bg': '#4a154b',
        'icon_fg': '#ffffff',
        'logo_key': 'slack',
        'is_popular': False,
        'auth_type': 'oauth',
        'auth_url': 'https://slack.com/oauth/v2/authorize',
        'token_url': 'https://slack.com/api/oauth.v2.access',
        'api_base': 'https://slack.com/api',
        'docs_url': 'https://api.slack.com/apps',
        'scopes': ['chat:write', 'channels:read'],
        'requires_env': ['SLACK_CLIENT_ID', 'SLACK_CLIENT_SECRET'],
        'supported_frameworks': ['all'],
    },
    'discord': {
        'name': 'Discord',
        'description': 'Send notifications to Discord',
        'category': 'ci',
        'icon_bg': '#5865f2',
        'icon_fg': '#ffffff',
        'logo_key': 'discord',
        'is_popular': False,
        'auth_type': 'oauth',
        'auth_url': 'https://discord.com/oauth2/authorize',
        'token_url': 'https://discord.com/api/oauth2/token',
        'api_base': 'https://discord.com/api/v10',
        'docs_url': 'https://discord.com/developers/applications',
        'scopes': ['webhook.incoming'],
        'requires_env': ['DISCORD_CLIENT_ID', 'DISCORD_CLIENT_SECRET'],
        'supported_frameworks': ['all'],
    },
    'notion': {
        'name': 'Notion',
        'description': 'Sync docs to Notion',
        'category': 'ci',
        'icon_bg': '#000000',
        'icon_fg': '#ffffff',
        'logo_key': 'notion',
        'is_popular': False,
        'auth_type': 'oauth',
        'auth_url': 'https://api.notion.com/v1/oauth/authorize',
        'token_url': 'https://api.notion.com/v1/oauth/token',
        'api_base': 'https://api.notion.com/v1',
        'docs_url': 'https://developers.notion.com/docs/authorization',
        'scopes': [],
        'requires_env': ['NOTION_CLIENT_ID', 'NOTION_CLIENT_SECRET'],
        'supported_frameworks': ['all'],
    },
    'linear': {
        'name': 'Linear',
        'description': 'Create issues in Linear',
        'category': 'ci',
        'icon_bg': '#5e6ad2',
        'icon_fg': '#ffffff',
        'logo_key': 'linear',
        'is_popular': False,
        'auth_type': 'oauth',
        'auth_url': 'https://linear.app/oauth/authorize',
        'token_url': 'https://api.linear.app/oauth/token',
        'api_base': 'https://api.linear.app',
        'docs_url': 'https://developers.linear.app/docs',
        'scopes': ['read', 'write'],
        'requires_env': ['LINEAR_CLIENT_ID', 'LINEAR_CLIENT_SECRET'],
        'supported_frameworks': ['all'],
    },
    'stripe': {
        'name': 'Stripe',
        'description': 'Accept payments',
        'category': 'ci',
        'icon_bg': '#635bff',
        'icon_fg': '#ffffff',
        'logo_key': 'stripe',
        'is_popular': False,
        'auth_type': 'api_key',
        'auth_url': None,
        'token_url': None,
        'api_base': 'https://api.stripe.com/v1',
        'docs_url': 'https://dashboard.stripe.com/apikeys',
        'scopes': None,
        'requires_env': [],
        'supported_frameworks': ['all'],
    },
}


# ============================================================
# HELPERS
# ============================================================

def get_plugin_config(slug: str) -> dict:
    """
    Retourne la config d'un plugin (ou None si inexistant).

    Args:
        slug: identifiant du plugin (ex: 'vercel', 'github')
    """
    return PLUGINS_CATALOG.get(slug)


def list_plugin_configs() -> list:
    """
    Retourne tous les plugins configurés sous forme de liste.
    Chaque élément inclut le slug.
    """
    return [
        {'slug': slug, **cfg}
        for slug, cfg in PLUGINS_CATALOG.items()
    ]


def get_plugins_by_category(category: str) -> list:
    """Retourne les plugins d'une catégorie ('host', 'code', etc.)."""
    return [
        {'slug': slug, **cfg}
        for slug, cfg in PLUGINS_CATALOG.items()
        if cfg.get('category') == category
    ]


def get_popular_plugins() -> list:
    """Retourne les plugins marqués 'is_popular'."""
    return [
        {'slug': slug, **cfg}
        for slug, cfg in PLUGINS_CATALOG.items()
        if cfg.get('is_popular')
    ]


def get_missing_env_vars() -> dict:
    """
    Retourne un dict {slug: [missing_env_vars]} pour les plateformes OAuth
    dont les variables d'environnement sont manquantes.
    Utile pour logger au démarrage.
    """
    import os
    missing = {}
    for slug, cfg in PLUGINS_CATALOG.items():
        required = cfg.get('requires_env', [])
        if not required:
            continue
        missing_vars = [var for var in required if not os.environ.get(var)]
        if missing_vars:
            missing[slug] = missing_vars
    return missing
