# Correctif : « Ce compte a été désactivé » à la connexion

Remplacer 2 fichiers à la racine du projet : account_moderation.py et email_auth.py.
(Les correctifs précédents - suspension + redirection vers /suspended - doivent être déjà en place.)

Cause : un compte désactivé avec l'ancien bouton « suspendre » n'avait pas d'enregistrement de suspension, donc la
connexion le refusait comme « désactivé ». Maintenant :
- au premier démarrage, les comptes déjà désactivés (non restreints) deviennent des suspensions sans motif ;
- à la connexion, un compte désactivé non restreint est converti de la même façon -> page /suspended.
Un compte « restreint » (blocage complet) reste refusé à la connexion.
