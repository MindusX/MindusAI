# Mise à niveau : sécurité Git, adresses, mode invité

## Dépôts Git
- Supprimer un site retire l'hébergement et le site ; le dépôt Git est TOUJOURS conservé.
- `delete_repo` n'est plus demandé à GitHub. Les connexions existantes ne sont ni modifiées ni révoquées : un ancien
  jeton garde cette permission jusqu'à ce que l'utilisateur reconnecte ou retire l'autorisation chez GitHub,
  mais le code ne peut plus supprimer de dépôt (`git_safety.py`).

## Mode invité (`/demo`)
Aucune configuration obligatoire. Variables facultatives :
`GUEST_DEMO_ENABLED` (1), `GUEST_MESSAGES_PER_DAY` (8), `GUEST_GLOBAL_PER_DAY` (300), `GUEST_MAX_CHARS` (800),
`GUEST_MAX_TOKENS` (700), `GUEST_SESSION_MINUTES` (30), `GUEST_MIN_INTERVAL` (4 secondes).
La table `guest_demo_usage` est créée au premier message. La démo utilise le modèle choisi par l'administrateur :
elle consomme vos crédits fournisseur, dans la limite de `GUEST_GLOBAL_PER_DAY`.

## Après le déploiement, à vérifier
1. `/demo` en navigation privée : un message, puis « Connecte mon GitHub ».
2. Dans Supabase, activer RLS sur `guest_demo_usage` si l'API REST de Supabase est exposée.
3. Connexion GitHub, push d'un projet, suppression d'un site de test (le dépôt doit rester).
