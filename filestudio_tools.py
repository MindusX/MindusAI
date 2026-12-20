"""
FileStudio bridge for Mindus Forge.

Uses the FileStudio MCP endpoint over HTTP from the server only.
The FileStudio bearer token must never be exposed to the browser or model.
"""
from __future__ import annotations

import json
import logging
import os
import re
from typing import Any, Dict, Optional

import httpx

logger = logging.getLogger(__name__)

DEFAULT_MCP_URL = "https://ernestmindres-filestudio.hf.space/mcp"
TOOL_NAME = "filestudio_execute"
DISCOVER_TOOL_NAME = "filestudio_discover"
TOOL_NAMES = {TOOL_NAME, DISCOVER_TOOL_NAME}

_ALLOWED_ACTIONS = {
    "create_document", "create_spreadsheet", "create_presentation",
    "create_chart", "read_file", "list_files", "get_file_link", "delete_file",
}
_ACTION_HELP = {
    "create_document": "Créer un document PDF, DOCX, HTML ou Markdown à partir de contenu Markdown.",
    "create_spreadsheet": "Créer un classeur Excel XLSX ou un fichier CSV à partir de feuilles, en-têtes et lignes.",
    "create_presentation": "Créer une présentation PowerPoint PPTX à partir de diapositives, titres, puces et notes.",
    "create_chart": "Créer un graphique PNG (bar, hbar, line, pie ou scatter) à partir de données.",
    "read_file": "Extraire le texte d'un fichier PDF, Word, Excel, PowerPoint, CSV ou texte créé/importé.",
    "list_files": "Lister les fichiers générés qui sont encore disponibles.",
    "get_file_link": "Obtenir un lien de téléchargement frais pour un fichier créé, à partir de son file_id.",
    "delete_file": "Supprimer un fichier créé, à partir de son file_id.",
}


def _config() -> tuple[str, str]:
    url = (os.getenv("FILESTUDIO_MCP_URL") or DEFAULT_MCP_URL).strip()
    token = (os.getenv("FILESTUDIO_API_TOKEN") or "").strip()
    if not url:
        raise RuntimeError("FILESTUDIO_MCP_URL n'est pas configurée.")
    if not token:
        raise RuntimeError("FILESTUDIO_API_TOKEN n'est pas configurée dans l'environnement serveur de Mindus Forge.")
    if not url.startswith("https://"):
        raise RuntimeError("FILESTUDIO_MCP_URL doit utiliser HTTPS.")
    return url, token


def tools_definition() -> list:
    actions = "\n".join(f"- {name}: {desc}" for name, desc in _ACTION_HELP.items())
    return [{
        "type": "function",
        "function": {
            "name": DISCOVER_TOOL_NAME,
            "description": (
                "Découvre les outils FileStudio et leurs schémas d'arguments réels via le serveur MCP. "
                "À appeler avant une action FileStudio si les paramètres exacts ne sont pas déjà connus."
            ),
            "parameters": {
                "type": "object",
                "properties": {},
                "additionalProperties": False
            }
        }
    }, {
        "type": "function",
        "function": {
            "name": TOOL_NAME,
            "description": (
                "Utilise FileStudio en arrière-plan lorsque l'utilisateur demande de créer, convertir, lire ou gérer "
                "un document ou un fichier bureautique. FileStudio est le service de fichiers de Mindus Forge. "
                "Actions MCP disponibles:\n" + actions +
                "\nPasse le nom exact de l'action dans action et les paramètres natifs FileStudio dans arguments. "
                "Pour lire ou télécharger un fichier, réutilise son file_id retourné par FileStudio. "
                "N'invente jamais un file_id, un lien ou un résultat."
            ),
            "parameters": {
                "type": "object",
                "properties": {
                    "action": {
                        "type": "string",
                        "enum": sorted(_ALLOWED_ACTIONS),
                        "description": "Nom exact de l'outil FileStudio à appeler."
                    },
                    "arguments": {
                        "type": "object",
                        "description": (
                            "Arguments natifs attendus par l'action FileStudio. "
                            "Exemples indicatifs: create_document peut recevoir title, content et format; "
                            "read_file/get_file_link/delete_file utilisent file_id. "
                            "Respecte le schéma réel renvoyé par FileStudio tools/list."
                        ),
                        "additionalProperties": True
                    }
                },
                "required": ["action", "arguments"],
                "additionalProperties": False
            }
        }
    }]


def _extract_json_response(response: httpx.Response) -> Dict[str, Any]:
    """Accepte une réponse MCP JSON ou SSE (data: {...})."""
    body = response.text or ""
    content_type = (response.headers.get("content-type") or "").lower()
    candidates = []
    if "text/event-stream" in content_type or "data:" in body:
        for line in body.splitlines():
            line = line.strip()
            if line.startswith("data:"):
                payload = line[5:].strip()
                if payload and payload != "[DONE]":
                    candidates.append(payload)
    else:
        candidates.append(body)
    for candidate in reversed(candidates):
        try:
            parsed = json.loads(candidate)
            if isinstance(parsed, dict):
                return parsed
        except Exception:
            continue
    raise RuntimeError("Réponse MCP FileStudio illisible ou vide.")


def _post(client: httpx.Client, url: str, token: str, payload: Dict[str, Any],
          session_id: Optional[str] = None) -> tuple[httpx.Response, Optional[str]]:
    headers = {
        "Authorization": f"Bearer {token}",
        "Content-Type": "application/json",
        "Accept": "application/json, text/event-stream",
        "MCP-Protocol-Version": "2024-11-05",
    }
    if session_id:
        headers["Mcp-Session-Id"] = session_id
    response = client.post(url, headers=headers, json=payload)
    response.raise_for_status()
    return response, response.headers.get("Mcp-Session-Id") or session_id


def _mcp_tools_list() -> list:
    url, token = _config()
    timeout = httpx.Timeout(connect=8.0, read=30.0, write=20.0, pool=8.0)
    with httpx.Client(timeout=timeout, follow_redirects=False) as client:
        init_response, session_id = _post(client, url, token, {
            "jsonrpc": "2.0", "id": 1, "method": "initialize",
            "params": {
                "protocolVersion": "2024-11-05",
                "capabilities": {},
                "clientInfo": {"name": "Mindus Forge", "version": "1.0.0"},
            },
        })
        init_result = _extract_json_response(init_response)
        if init_result.get("error"):
            raise RuntimeError(str(init_result["error"].get("message") or init_result["error"]))
        try:
            _post(client, url, token, {
                "jsonrpc": "2.0", "method": "notifications/initialized", "params": {},
            }, session_id)
        except httpx.HTTPStatusError as exc:
            if exc.response.status_code not in (200, 202, 204, 405):
                raise
        response, _ = _post(client, url, token, {
            "jsonrpc": "2.0", "id": 2, "method": "tools/list", "params": {},
        }, session_id)
        payload = _extract_json_response(response)
    if payload.get("error"):
        raise RuntimeError(str(payload["error"].get("message") or payload["error"]))
    result = payload.get("result") or {}
    tools = result.get("tools") or []
    return [item for item in tools if isinstance(item, dict) and item.get("name")]


def _mcp_call(action: str, arguments: Dict[str, Any]) -> Dict[str, Any]:
    url, token = _config()
    timeout = httpx.Timeout(
        connect=float(os.getenv("FILESTUDIO_CONNECT_TIMEOUT", "8")),
        read=float(os.getenv("FILESTUDIO_READ_TIMEOUT", "90")),
        write=20.0,
        pool=8.0,
    )
    with httpx.Client(timeout=timeout, follow_redirects=False) as client:
        init_payload = {
            "jsonrpc": "2.0",
            "id": 1,
            "method": "initialize",
            "params": {
                "protocolVersion": "2024-11-05",
                "capabilities": {},
                "clientInfo": {"name": "Mindus Forge", "version": "1.0.0"},
            },
        }
        init_response, session_id = _post(client, url, token, init_payload)
        init_result = _extract_json_response(init_response)
        if init_result.get("error"):
            raise RuntimeError(str(init_result["error"].get("message") or init_result["error"]))
        # A sessionless MCP endpoint may accept this notification with HTTP 202.
        try:
            _post(client, url, token, {
                "jsonrpc": "2.0",
                "method": "notifications/initialized",
                "params": {},
            }, session_id)
        except httpx.HTTPStatusError as exc:
            if exc.response.status_code not in (200, 202, 204, 405):
                raise
        list_response, _ = _post(client, url, token, {
            "jsonrpc": "2.0", "id": 2, "method": "tools/list", "params": {},
        }, session_id)
        list_payload = _extract_json_response(list_response)
        if list_payload.get("error"):
            raise RuntimeError(str(list_payload["error"].get("message") or list_payload["error"]))
        live_tools = (list_payload.get("result") or {}).get("tools") or []
        live_tool = next((item for item in live_tools if isinstance(item, dict) and item.get("name") == action), None)
        if not live_tool:
            raise RuntimeError(f"L'outil {action} n'est pas exposé par le serveur FileStudio.")
        call_response, _ = _post(client, url, token, {
            "jsonrpc": "2.0",
            "id": 3,
            "method": "tools/call",
            "params": {"name": action, "arguments": arguments},
        }, session_id)
        payload = _extract_json_response(call_response)

    if payload.get("error"):
        err = payload["error"]
        raise RuntimeError(str(err.get("message") or err))
    result = payload.get("result") or {}
    if result.get("isError"):
        parts = result.get("content") or []
        message = " ".join(str(p.get("text") or "") for p in parts if isinstance(p, dict))
        raise RuntimeError(message or "FileStudio a signalé une erreur.")
    return result


def execute(tool_name: str, tool_args: dict, user_id: int,
            user_message: Optional[str] = None) -> dict:
    if tool_name == DISCOVER_TOOL_NAME:
        try:
            return {"success": True, "data": {"tools": _mcp_tools_list()}}
        except Exception as exc:
            return {"success": False, "error": str(exc)[:500], "code": "FILESTUDIO_DISCOVERY_ERROR"}
    if tool_name != TOOL_NAME:
        return {"success": False, "error": "Outil FileStudio inconnu."}
    args = tool_args or {}
    action = str(args.get("action") or "").strip()
    if action not in _ALLOWED_ACTIONS:
        return {"success": False, "error": "Action FileStudio non autorisée."}
    action_args = args.get("arguments")
    if not isinstance(action_args, dict):
        return {"success": False, "error": "Les arguments FileStudio doivent être un objet JSON."}
    try:
        result = _mcp_call(action, action_args)
        content = result.get("content") or []
        texts = [str(item.get("text") or "") for item in content if isinstance(item, dict) and item.get("type") == "text"]
        structured = result.get("structuredContent")
        data = structured if structured is not None else ({"content": texts} if texts else result)
        return {"success": True, "data": data, "action": action}
    except httpx.TimeoutException:
        logger.warning("[FileStudio] timeout pendant %s", action)
        return {"success": False, "error": "FileStudio ne répond pas dans le délai prévu. Réessaie dans quelques instants.", "code": "TIMEOUT"}
    except httpx.HTTPStatusError as exc:
        status = exc.response.status_code
        logger.warning("[FileStudio] HTTP %s pendant %s", status, action)
        if status in (401, 403):
            message = "Authentification FileStudio refusée. Vérifie FILESTUDIO_API_TOKEN dans Render."
        elif status == 404:
            message = "Endpoint FileStudio introuvable. Vérifie FILESTUDIO_MCP_URL."
        else:
            message = f"FileStudio a répondu avec HTTP {status}."
        return {"success": False, "error": message, "code": f"HTTP_{status}"}
    except Exception as exc:
        logger.exception("[FileStudio] échec de l'action %s", action)
        return {"success": False, "error": str(exc)[:500], "code": "FILESTUDIO_ERROR"}
