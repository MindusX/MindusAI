"""
prompts_deploy.py
=================
Fichier de prompts pour le système de déploiement IA.

⚠️ TOUS LES PROMPTS SONT VIDES PAR DÉFAUT.
   Tu dois les remplir toi-même quand tu seras prêt.
   
Utilisation :
  - Les fonctions build_*_prompt() retournent une chaîne vide si le prompt
    n'est pas configuré, ce qui permet au système de fonctionner sans.
  - Quand tu veux activer une instruction, remplis simplement la constante
    correspondante ci-dessous.
"""

import logging

logger = logging.getLogger(__name__)


# ============================================================
# 🎯 PROMPT SYSTÈME DE DÉPLOIEMENT (À REMPLIR PAR TOI)
# ============================================================
# Ce texte sera injecté dans le prompt système de l'IA.
# Il explique à l'IA comment utiliser les tools de déploiement.
#
# Exemple (à décommenter et adapter quand tu seras prêt) :
# ------------------------------------------------------------------
# DEPLOY_SYSTEM_INSTRUCTIONS = """
# Tu peux déployer des sites web sur les plateformes suivantes :
# - Vercel, Netlify, Cloudflare Pages (hébergement front-end)
# - Render (nécessite GitHub d'abord)
# - GitHub Pages (nécessite GitHub)
#
# Si l'utilisateur te demande de déployer :
# 1. Vérifie qu'il a bien connecté la plateforme (utilise list_connected_platforms)
# 2. Génère les fichiers du site
# 3. Appelle deploy_website(platform="...", project_name="...", files=[...])
# 4. Affiche l'URL publique à l'utilisateur
#
# Si la plateforme n'est pas connectée, dis à l'utilisateur d'aller sur /plugins
# pour la connecter, avec un lien cliquable.
#
# Toujours afficher le nom de la plateforme dans les messages d'erreur.
# Ne jamais exposer les tokens ou clés API dans le chat.
# """
# ------------------------------------------------------------------

DEPLOY_SYSTEM_INSTRUCTIONS = ""  # ← À REMPLIR PAR TOI


# ============================================================
# 🎯 PROMPT DE FALLBACK MULTI-PROVIDER (À REMPLIR PAR TOI)
# ============================================================
# Utilisé quand un provider échoue (quota, timeout, erreur réseau).
# Ce texte peut informer l'IA qu'elle doit réessayer avec un autre modèle.
# ------------------------------------------------------------------

PROVIDER_FALLBACK_INSTRUCTIONS = ""  # ← À REMPLIR PAR TOI


# ============================================================
# 🎯 PROMPT DE GESTION D'ERREUR (À REMPLIR PAR TOI)
# ============================================================
# Utilisé quand une opération de déploiement échoue.
# Il explique comment formater les erreurs pour l'utilisateur.
# ------------------------------------------------------------------

ERROR_HANDLING_INSTRUCTIONS = ""  # ← À REMPLIR PAR TOI


# ============================================================
# 🎯 PROMPT DE DÉPLOIEMENT PAR PLATEFORME (À REMPLIR PAR TOI)
# ============================================================
# Un prompt spécifique par plateforme.
# Clé = slug du plugin (vercel, render, netlify, etc.)
# ------------------------------------------------------------------

PLATFORM_SPECIFIC_PROMPTS = {
    # "vercel": "Pour Vercel, l'utilisateur doit avoir un token sur ...",
    # "render": "Pour Render, il faut d'abord un repo GitHub ...",
    # "netlify": "Pour Netlify, ...",
    # "cloudflare": "Pour Cloudflare Pages, ...",
    # ...
}


# ============================================================
# 🎯 MAPPING DES NOMS D'AFFICHAGE DES PLATEFORMES
# ============================================================
# Utilisé dans les messages d'erreur (Option B — nom spécifique).
# Ajoute d'autres plateformes ici au besoin.
# ------------------------------------------------------------------

PLATFORM_DISPLAY_NAMES = {
    'github': 'GitHub',
    'gitlab': 'GitLab',
    'bitbucket': 'Bitbucket',
    'vercel': 'Vercel',
    'render': 'Render',
    'netlify': 'Netlify',
    'cloudflare': 'Cloudflare Pages',
    'railway': 'Railway',
    'flyio': 'Fly.io',
    'firebase': 'Firebase Hosting',
    'digitalocean': 'DigitalOcean',
    'heroku': 'Heroku',
    'surge': 'Surge',
    'ghpages': 'GitHub Pages',
    'aws': 'AWS Amplify',
    'docker': 'Docker Hub',
    'mongodb': 'MongoDB Atlas',
    'postgres': 'PostgreSQL',
    'supabase': 'Supabase',
    'openai': 'OpenAI',
    'anthropic': 'Anthropic',
    'slack': 'Slack',
    'discord': 'Discord',
    'notion': 'Notion',
    'linear': 'Linear',
    'stripe': 'Stripe',
}


# ============================================================
# HELPERS
# ============================================================

def get_platform_display_name(slug: str) -> str:
    """Retourne le nom d'affichage d'une plateforme."""
    return PLATFORM_DISPLAY_NAMES.get(slug, slug.capitalize())


def get_platform_specific_prompt(slug: str) -> str:
    """Retourne le prompt spécifique à une plateforme (ou '')."""
    return PLATFORM_SPECIFIC_PROMPTS.get(slug, '')


def get_deploy_system_instructions() -> str:
    """Retourne les instructions de déploiement (ou '')."""
    return DEPLOY_SYSTEM_INSTRUCTIONS.strip()


def get_provider_fallback_instructions() -> str:
    """Retourne les instructions de fallback (ou '')."""
    return PROVIDER_FALLBACK_INSTRUCTIONS.strip()


def get_error_handling_instructions() -> str:
    """Retourne les instructions de gestion d'erreur (ou '')."""
    return ERROR_HANDLING_INSTRUCTIONS.strip()


def is_deploy_prompt_configured() -> bool:
    """True si le prompt de déploiement a été rempli."""
    return bool(DEPLOY_SYSTEM_INSTRUCTIONS.strip())


def build_full_deploy_context(connected_platforms: list = None) -> str:
    """
    Construit le contexte de déploiement à injecter dans le prompt système.
    
    Args:
        connected_platforms: Liste de slugs connectés (ex: ['vercel', 'github'])
    
    Returns:
        Chaîne formatée (peut être vide si rien n'est configuré)
    """
    parts = []

    # 1. Instructions générales
    base_instructions = get_deploy_system_instructions()
    if base_instructions:
        parts.append(base_instructions)

    # 2. Liste des plateformes connectées
    if connected_platforms:
        connected_names = [
            get_platform_display_name(slug) for slug in connected_platforms
        ]
        if connected_names:
            parts.append(
                "\n## Plateformes actuellement connectées par l'utilisateur\n"
                + ", ".join(connected_names)
            )
    elif connected_platforms is not None:
        # Liste vide (pas None) = aucun connecté
        parts.append(
            "\n## Plateformes connectées\nAucune plateforme n'est connectée. "
            "L'utilisateur doit se rendre sur /plugins pour en connecter une."
        )

    return "\n".join(parts).strip()


# ============================================================
# LOG AU DÉMARRAGE (optionnel)
# ============================================================

if is_deploy_prompt_configured():
    logger.info("✅ Prompt de déploiement configuré")
else:
    logger.info("ℹ️ Prompt de déploiement vide (à remplir plus tard)")
