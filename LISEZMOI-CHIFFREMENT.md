# Chiffrement des jetons des utilisateurs

## Avant de déployer
1. Sauvegarder la base Supabase. L'ancien code ne sait pas lire les jetons chiffrés : pour revenir en arrière,
   il faut aussi restaurer la sauvegarde.
2. Dans Render > Environment, ajouter `TOKEN_ENCRYPTION_KEY`. Pour la générer :
   `python -c "import secrets; print(secrets.token_urlsafe(48))"`
3. Vérifier que `SECRET_KEY` est bien définie, et ne pas la changer en même temps.
4. Garder une copie de `TOKEN_ENCRYPTION_KEY` en lieu sûr. Si elle est perdue ou changée, les utilisateurs
   devront reconnecter leurs comptes.

## Après le déploiement
Chercher dans les journaux : `🔐 Jetons chiffrés à ce démarrage : {...}` (puis « aucun » aux démarrages suivants).
Contrôle dans Supabase (doit renvoyer 0) :

    SELECT count(*) FROM user_plugin_connections
    WHERE access_token <> '' AND access_token NOT LIKE 'enc:v1:%';

## Ce qui est chiffré
- users.access_token, users.refresh_token
- user_personal_tokens.token
- user_plugin_connections.access_token, refresh_token, api_key
- tranzak_payments.client_secret
- le jeton Git placé dans le cookie de session
- déjà chiffrés avant : git_connections, secrets MCP, secret 2FA, clés des fournisseurs IA

## Autres corrections
- Les jetons ne sont plus inclus dans les dictionnaires utilisateur (`Access_Token`, `Refresh_Token`).
- La route de débogage n'affiche plus le début du jeton.

## Limite
Le chiffrement protège contre une fuite de la base. Une personne qui a accès au serveur ET à ses variables
d'environnement peut toujours déchiffrer.
