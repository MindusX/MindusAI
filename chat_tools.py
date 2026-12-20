"""
chat_tools.py
=============
Définitions des tools (function calling) pour le chat IA.

Ce fichier :
  - Déclare les schémas JSON des tools que l'IA peut appeler
  - Fournit un dispatcher execute_tool() qui route vers les handlers
  - NE CONTIENT AUCUN PROMPT (les prompts sont dans prompts_deploy.py)

Utilisation par le moteur IA :
    from chat_tools import get_tools_definition, execute_tool
    
    tools = get_tools_definition()
    # → envoyer `tools` à l'API OpenAI/Claude/OpenRouter dans le payload
    
    # Quand l'IA renvoie un tool_call :
    result = execute_tool(tool_name, tool_args, user_id)
"""

import json
import logging
import threading
from typing import Optional, Any

from chat_tools_handlers import (
    handle_deploy_website,
    handle_list_connected_platforms,
    handle_list_available_platforms,
    handle_suggest_connection,
    handle_get_platform_status,
    handle_prepare_deploy,
    handle_get_deploy_logs,
    handle_fix_deployment,
)

logger = logging.getLogger(__name__)


# ============================================================
# DÉFINITION DES TOOLS (SCHÉMAS JSON)
# ============================================================
# Ces schémas sont envoyés à l'API IA (OpenAI/Claude/OpenRouter).
# Ils décrivent les fonctions que l'IA peut appeler.
# 
# ⚠️ IMPORTANT : pas de prompt en dur ici, uniquement les schémas.
# Les descriptions sont courtes et fonctionnelles.
# ------------------------------------------------------------------

def get_tools_definition() -> list:
    """
    Retourne la liste des tools disponibles pour l'IA.
    
    Format compatible avec :
      - OpenAI (chat completions API)
      - Claude (tool use)
      - OpenRouter (passe-plat vers les providers)
    """
    return [
        # --------------------------------------------------------
        # TOOL 1 : Déployer un site web
        # --------------------------------------------------------
        {
            "type": "function",
            "function": {
                "name": "deploy_website",
                "description": (
                    "Déploie un site web (HTML/CSS/JS) sur une plateforme connectée. "
                    "L'utilisateur doit avoir connecté la plateforme au préalable dans /plugins."
                ),
                "parameters": {
                    "type": "object",
                    "properties": {
                        "platform": {
                            "type": "string",
                            "description": "Slug de la plateforme (vercel, netlify, cloudflare, render, etc.)",
                            "enum": [
                                "vercel", "netlify", "cloudflare",
                                "render", "railway", "flyio",
                                "firebase", "heroku", "surge",
                                "digitalocean", "aws",
                            ]
                        },
                        "project_name": {
                            "type": "string",
                            "description": "Nom du projet (slug URL, sans espaces, ex: 'mon-portfolio')"
                        },
                        "files": {
                            "type": "array",
                            "description": "Liste des fichiers du site",
                            "items": {
                                "type": "object",
                                "properties": {
                                    "path": {
                                        "type": "string",
                                        "description": "Chemin relatif du fichier (ex: 'index.html')"
                                    },
                                    "content": {
                                        "type": "string",
                                        "description": "Contenu texte du fichier"
                                    }
                                },
                                "required": ["path", "content"]
                            }
                        },
                        "framework": {
                            "type": "string",
                            "description": "Framework utilisé (static, next, react, vue, etc.)",
                            "default": "static"
                        }
                    },
                    "required": ["platform", "project_name", "files"]
                }
            }
        },

        # --------------------------------------------------------
        # TOOL 2 : Lister les plateformes connectées
        # --------------------------------------------------------
        {
            "type": "function",
            "function": {
                "name": "list_connected_platforms",
                "description": (
                    "Liste toutes les plateformes que l'utilisateur a connectées. "
                    "Retourne aussi la liste des plateformes disponibles mais non connectées."
                ),
                "parameters": {
                    "type": "object",
                    "properties": {},
                    "required": []
                }
            }
        },

        # --------------------------------------------------------
        # TOOL 3 : Lister toutes les plateformes disponibles
        # --------------------------------------------------------
        {
            "type": "function",
            "function": {
                "name": "list_available_platforms",
                "description": (
                    "Liste toutes les plateformes supportées par Mindus Forge "
                    "(connectées ou non), avec leur catégorie."
                ),
                "parameters": {
                    "type": "object",
                    "properties": {
                        "category": {
                            "type": "string",
                            "description": "Filtrer par catégorie (host, code, deploy, db, ci). Optionnel.",
                            "enum": ["host", "code", "deploy", "db", "ci"]
                        }
                    },
                    "required": []
                }
            }
        },

        # --------------------------------------------------------
        # TOOL 4 : Suggérer la connexion d'une plateforme
        # --------------------------------------------------------
        {
            "type": "function",
            "function": {
                "name": "suggest_platform_connection",
                "description": (
                    "Retourne le lien pour connecter une plateforme spécifique. "
                    "Utilise ce tool quand l'utilisateur veut déployer mais "
                    "n'a pas encore connecté la plateforme."
                ),
                "parameters": {
                    "type": "object",
                    "properties": {
                        "platform": {
                            "type": "string",
                            "description": "Slug de la plateforme à connecter"
                        }
                    },
                    "required": ["platform"]
                }
            }
        },

        # --------------------------------------------------------
        # TOOL 5 : Vérifier le statut d'une plateforme
        # --------------------------------------------------------
        {
            "type": "function",
            "function": {
                "name": "get_platform_status",
                "description": (
                    "Vérifie si une plateforme est connectée, et retourne "
                    "les infos du compte (username, email, etc.)."
                ),
                "parameters": {
                    "type": "object",
                    "properties": {
                        "platform": {
                            "type": "string",
                            "description": "Slug de la plateforme"
                        }
                    },
                    "required": ["platform"]
                }
            }
        },

        # --------------------------------------------------------
        # TOOL 6 : Préparer un déploiement (validation)
        # --------------------------------------------------------
        {
            "type": "function",
            "function": {
                "name": "prepare_deployment",
                "description": (
                    "Vérifie qu'un déploiement est possible AVANT de générer les fichiers. "
                    "Retourne les infos nécessaires (token présent, plateforme connectée, "
                    "quota disponible, format supporté)."
                ),
                "parameters": {
                    "type": "object",
                    "properties": {
                        "platform": {
                            "type": "string",
                            "description": "Slug de la plateforme cible"
                        },
                        "framework": {
                            "type": "string",
                            "description": "Framework prévu (static, next, python-flask, etc.)",
                            "default": "static"
                        }
                    },
                    "required": ["platform"]
                }
            }
        },

        # --------------------------------------------------------
        # TOOL 7 : Lire les LOGS d'un déploiement Render
        # --------------------------------------------------------
        {
            "type": "function",
            "function": {
                "name": "get_deploy_logs",
                "description": (
                    "Lit les LOGS RÉELS (build + application) d'un site hébergé sur Render, avec un diagnostic de l'erreur. "
                    "À utiliser quand un déploiement échoue, reste bloqué, ou quand le site affiche une erreur (500, page blanche, "
                    "502). Ne devine jamais la cause d'une erreur de déploiement : lis d'abord les logs."
                ),
                "parameters": {
                    "type": "object",
                    "properties": {
                        "project_name": {
                            "type": "string",
                            "description": "Nom du site hébergé (vide = le plus récent)"
                        },
                        "kind": {
                            "type": "string",
                            "enum": ["all", "build", "app"],
                            "description": "build = installation des dépendances, app = démarrage et exécution",
                            "default": "all"
                        },
                        "lines": {"type": "integer", "description": "Nombre de lignes (20 à 300)", "default": 100}
                    }
                }
            }
        },

        # --------------------------------------------------------
        # TOOL 8 : Réparer automatiquement un déploiement Render
        # --------------------------------------------------------
        {
            "type": "function",
            "function": {
                "name": "fix_deployment",
                "description": (
                    "Répare automatiquement un backend hébergé sur Render : le système lit les logs, l'IA corrige le code, "
                    "le correctif est testé en local puis redéployé, en boucle jusqu'à ce que le site soit réellement en ligne. "
                    "Lance-le après get_deploy_logs quand l'erreur vient du code ou des dépendances."
                ),
                "parameters": {
                    "type": "object",
                    "properties": {
                        "project_name": {"type": "string", "description": "Nom du site hébergé (vide = le plus récent)"}
                    }
                }
            }
        },
    ] + _repo_tools() + _platform_tools() + _web_tools() + _app_tools() + _filestudio_tools()



def _filestudio_tools() -> list:
    """Outils FileStudio (documents, feuilles de calcul, présentations et lecture de fichiers)."""
    try:
        import filestudio_tools
        return filestudio_tools.tools_definition()
    except Exception as e:
        logger.warning(f"Outils FileStudio indisponibles: {e}")
        return []


def _filestudio_tool_names() -> set:
    try:
        import filestudio_tools
        return set(filestudio_tools.TOOL_NAMES)
    except Exception:
        return set()


def _repo_tools() -> list:
    """Outils « dépôts » (trouver / détailler / mettre à jour) : repo_assistant.py."""
    try:
        import repo_assistant
        return repo_assistant.tools_definition()
    except Exception as e:
        logger.warning(f"Outils dépôts indisponibles: {e}")
        return []


def _web_tools() -> list:
    """Outils web (recherche, lecture, navigation, API, recherche approfondie, calcul) : web_search_tools.py + internet_tools.py."""
    try:
        import web_search_tools
        return web_search_tools.tools_definition()
    except Exception as e:
        logger.warning(f"Outils web indisponibles: {e}")
        return []


def _web_tool_names() -> set:
    try:
        import web_search_tools
        return set(web_search_tools.TOOL_NAMES) | set(getattr(web_search_tools, 'SAFE_TOOL_NAMES', set()))
    except Exception:
        return set()


def _app_tool_names() -> set:
    try:
        import app_tools
        return set(app_tools.TOOL_NAMES)
    except Exception:
        return set()


def _app_tools() -> list:
    """Outils « applications connectées » (Slack, Notion, Gmail, Agenda...) : app_tools.py."""
    try:
        import app_tools
        return app_tools.tools_definition()
    except Exception as e:
        logger.warning(f"Outils applications indisponibles: {e}")
        return []


def _platform_tool_names() -> set:
    try:
        import platform_tools
        return set(platform_tools.TOOL_NAMES)
    except Exception:
        return set()


def _platform_tools() -> list:
    """Outils pour manipuler les plateformes Git et d'hébergement (platform_tools.py)."""
    try:
        import platform_tools
        return platform_tools.tools_definition()
    except Exception as e:
        logger.warning(f"Outils plateformes indisponibles: {e}")
        return []


# ============================================================
# DISPATCHER
# ============================================================

_CTX = threading.local()


def set_user_message(text: str) -> None:
    """Mémorise (pour CE fil d'exécution) le vrai message de l'utilisateur : une action déclenchée par une simple question est refusée."""
    _CTX.msg = text or ''


def execute_tool(
    tool_name: str,
    tool_args: dict,
    user_id: int,
    user_message: Optional[str] = None,
) -> dict:
    """
    Exécute un tool IA et retourne le résultat sous forme de dict.
    
    Toutes les réponses sont standardisées :
    {
        'success': bool,
        'data': Any,          # Données de succès
        'error': str | None,  # Message d'erreur si échec
        'platform': str | None,  # Nom affichable de la plateforme (si applicable)
        'action_url': str | None, # URL d'action (ex: /plugins#vercel)
        'action_label': str | None, # Label du bouton
    }
    
    Args:
        tool_name: Nom du tool (défini dans get_tools_definition)
        tool_args: Arguments (dict)
        user_id: ID de l'utilisateur courant
    
    Returns:
        Dict standardisé.
    """
    logger.info(f"[Tool] {tool_name}({tool_args}) pour user {user_id}")
    if user_message is None:
        user_message = getattr(_CTX, 'msg', None)

    try:
        tool_args = tool_args or {}

        if tool_args.get('__parse_error__'):
            return {
                'success': False,
                'error': (
                    "Les arguments de l'outil sont un JSON invalide ou tronqué "
                    "(probablement trop de contenu). Réessaie en envoyant moins "
                    "de fichiers / des fichiers plus courts, avec un JSON valide."
                ),
                'code': 'INVALID_ARGUMENTS',
                'platform': None,
                'action_url': None,
                'action_label': None,
                'data': None,
            }

        if tool_name == 'deploy_website':
            # On ne passe que les paramètres connus : un argument inattendu
            # envoyé par le modèle ne doit pas faire planter l'appel.
            return handle_deploy_website(
                user_id,
                platform=tool_args.get('platform', ''),
                project_name=tool_args.get('project_name', ''),
                files=tool_args.get('files'),
                framework=tool_args.get('framework') or 'static',
            )

        elif tool_name == 'list_connected_platforms':
            return handle_list_connected_platforms(user_id)

        elif tool_name == 'list_available_platforms':
            return handle_list_available_platforms(
                user_id,
                category=tool_args.get('category'),
            )

        elif tool_name == 'suggest_platform_connection':
            return handle_suggest_connection(
                user_id,
                platform=tool_args.get('platform', ''),
            )

        elif tool_name == 'get_platform_status':
            return handle_get_platform_status(
                user_id,
                platform=tool_args.get('platform', ''),
            )

        elif tool_name == 'get_deploy_logs':
            return handle_get_deploy_logs(
                user_id,
                project_name=tool_args.get('project_name', ''),
                kind=tool_args.get('kind') or 'all',
                lines=tool_args.get('lines') or 100,
            )

        elif tool_name == 'fix_deployment':
            return handle_fix_deployment(user_id, project_name=tool_args.get('project_name', ''))

        elif tool_name == 'prepare_deployment':
            return handle_prepare_deploy(
                user_id,
                platform=tool_args.get('platform', ''),
                framework=tool_args.get('framework', 'static'),
            )

        elif tool_name in ('find_repositories', 'describe_repository', 'search_in_repository', 'update_repositories',
                           'repo_update_status'):
            import repo_assistant
            if tool_name == 'update_repositories':        # jamais de modification déclenchée par une simple question
                import platform_tools
                refusal = platform_tools.action_allowed(tool_name, user_message)
                if refusal:
                    return platform_tools._err(refusal, 'NOT_REQUESTED')
            return repo_assistant.execute(tool_name, tool_args, user_id)

        elif tool_name in _web_tool_names():
            import web_search_tools
            return web_search_tools.execute(tool_name, tool_args, user_id, user_message)

        elif tool_name in _app_tool_names():
            import app_tools
            return app_tools.execute(tool_name, tool_args, user_id, user_message)

        elif tool_name in _platform_tool_names():
            import platform_tools
            return platform_tools.execute(tool_name, tool_args, user_id, user_message)

        elif tool_name in _filestudio_tool_names():
            import filestudio_tools
            return filestudio_tools.execute(tool_name, tool_args, user_id, user_message)

        else:
            logger.warning(f"[Tool] Tool inconnu: {tool_name}")
            return {
                'success': False,
                'error': f'Unknown tool: {tool_name}',
                'platform': None,
                'action_url': None,
                'action_label': None,
            }

    except Exception as e:
        logger.error(f"[Tool] Exception dans {tool_name}: {e}")
        import traceback
        traceback.print_exc()
        return {
            'success': False,
            'error': f'Tool execution failed: {str(e)}',
            'platform': None,
            'action_url': None,
            'action_label': None,
        }


# ============================================================
# HELPERS POUR LE MOTEUR IA
# ============================================================

def has_tool_calls(ai_message: dict) -> bool:
    """True si le message IA contient des tool_calls."""
    return bool(ai_message.get('tool_calls'))


def extract_tool_calls(ai_message: dict) -> list:
    """
    Extrait les tool_calls d'un message IA et parse les arguments JSON.
    
    Returns:
        [
            {'id': 'call_xxx', 'name': 'deploy_website', 'args': {...}},
            ...
        ]
    """
    tool_calls = ai_message.get('tool_calls', [])
    extracted = []

    for tc in tool_calls:
        try:
            fn = tc.get('function', {})
            args_str = fn.get('arguments', '{}')

            # Les arguments peuvent être un string JSON ou déjà un dict
            if isinstance(args_str, str):
                try:
                    args = json.loads(args_str)
                except json.JSONDecodeError:
                    logger.warning(f"Impossible de parser les arguments: {args_str[:100]}")
                    # JSON tronqué / invalide (souvent: fichiers trop gros) :
                    # on le signale pour que l'IA puisse corriger.
                    args = {'__parse_error__': True}
            else:
                args = args_str or {}

            extracted.append({
                'id': tc.get('id', ''),
                'name': fn.get('name', ''),
                'args': args,
            })

        except Exception as e:
            logger.error(f"Erreur extraction tool_call: {e}")

    return extracted


def format_tool_result_for_api(tool_call_id: str, result: dict) -> dict:
    """
    Formate un résultat de tool pour l'envoyer à l'API IA.
    
    Format standard OpenAI/Claude :
    {
        'role': 'tool',
        'tool_call_id': 'call_xxx',
        'content': '{"success": true, ...}'
    }
    """
    return {
        'role': 'tool',
        'tool_call_id': tool_call_id,
        'content': json.dumps(result, ensure_ascii=False),
    }
