# INDPNS Universal MCP Hub

## Adresses (domaine forge.indpns.com)
| Rôle | Adresse |
|---|---|
| Marketplace publique (GET dans un navigateur) | `/mcp` |
| Serveur MCP de Mindus Forge (POST JSON-RPC) | `/mcp` |
| Mes intégrations | `/my-integrations` |
| Administration | Dashboard admin `/admin/` → onglet « Universal MCP Hub » |

## Déploiement (Render)
1. Copiez les fichiers du zip à la racine du dépôt (ils remplacent `app.py`, `agent_engine.py`, etc.). Vérifiez avec `git diff`.
2. Poussez, puis Render reconstruit. Aucune dépendance nouvelle.
3. Au démarrage : les tables `mcp_*` sont créées (`CREATE TABLE IF NOT EXISTS`, rien n'est supprimé), la RLS Supabase est appliquée,
   puis le catalogue (500 fiches) est inséré en arrière-plan.
4. Cherchez dans les logs : `MCP Hub : /mcp, /my-integrations et /admin/mcp enregistrés`. Un échec affiche `Erreur MCP Hub` sans bloquer l'application.
5. Testez : `/mcp`, puis `/my-integrations` avec l'adresse d'un serveur MCP public, puis `/admin/` → onglet « Universal MCP Hub » → « Test this page ».

## Variables d'environnement (toutes facultatives)
| Variable | Effet |
|---|---|
| `TOKEN_ENCRYPTION_KEY` | Clé de chiffrement des identifiants MCP (sinon `SECRET_KEY`). La changer rend les identifiants enregistrés illisibles. |
| `MCP_PUBLIC_URL` | Adresse publique, recommandé : `https://forge.indpns.com` |
| `MCP_ALLOWED_ORIGINS` | Origines web supplémentaires autorisées à appeler `/mcp` |
| `MCP_CHAT_ROUTING` | `mention` : le chat n'utilise les outils que si le serveur ou l'outil est nommé |
| `MCP_MONITOR` | `0` désactive la surveillance des connexions |
| `MCP_ALLOW_INSECURE_TARGETS` | Tests locaux uniquement. **Ne jamais définir en production.** |

## Nouvelles routes
- Public : `GET /api/mcp/plugins`, `GET /api/mcp/categories`
- Utilisateur (session, JSON, même origine) : `/api/mcp/connections` (GET, POST), `/api/mcp/connections/<id>` (GET, DELETE),
  `…/refresh`, `…/enabled`, `…/permissions`, `…/execute`, `…/oauth/start`, `/api/mcp/test`, `/api/mcp/activity`,
  `/api/mcp/confirmations[/<id>]`, `/api/mcp/grants[/<id>]`, `GET /mcp/oauth/callback`
- Admin : `/admin/mcp/api/stats`, `/admin/mcp/api/plugins` (GET, POST), `…/<id>` (PATCH, DELETE), `…/<id>/test`
- OAuth des IA externes : `/.well-known/oauth-protected-resource`, `/.well-known/oauth-authorization-server`,
  `/oauth/mcp/register`, `/oauth/mcp/authorize`, `/oauth/mcp/token`, `/oauth/mcp/revoke`

## Sécurité
Adresses privées/locales/métadonnées refusées (IP résolue puis épinglée, redirections revérifiées), HTTPS obligatoire,
délais et tailles limités, 40 exécutions par minute et par utilisateur, identifiants chiffrés, données isolées par
utilisateur, permission par outil (Autorisé / Demander / Bloqué), approbation humaine, journal d'exécution et d'audit,
OAuth avec PKCE S256, jetons stockés sous forme d'empreinte, rotation des jetons de renouvellement.
`deploy_project` et `update_repository` demandent toujours votre accord dans Mindus Forge ; `update_repository`
n'écrit jamais sur la branche par défaut.

## Limites connues
- **Aucune des 500 fiches n'est vérifiée.** 153 ont une adresse distante, reprise de listes publiques, jamais contactée.
  Seul un test admin réussi affiche « Verified ». Voir `INTEGRATIONS-MCP.csv`.
- Les fiches « needs_adapter » et « api_only » ne sont pas connectables.
- Pas d'outil `run_tests` : la plateforme ne sait pas exécuter des tests à la demande.
- Après approbation d'une action demandée dans le chat, l'IA ne reprend pas toute seule.
- Un serveur connecté peut se déclarer « lecture seule » : ses outils s'exécutent alors sans demander. Ne connectez que des
  serveurs de confiance, ou passez leurs outils sur « Ask first ».
- Le chat fait un appel de modèle supplémentaire pour les utilisateurs ayant des serveurs connectés.
- Les serveurs n'acceptant que la révision MCP 2026-07-28 ne sont pas pris en charge (révisions 2024-11-05 à 2025-11-25).
- Les serveurs locaux (stdio, ou sur votre ordinateur) ne sont pas pris en charge.

## Tests
`python -m unittest tests.test_mcp_hub tests.test_mcp_interop` (le second exige le paquet `mcp`, sinon il est ignoré).
