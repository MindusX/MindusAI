# Mise à jour : dashboard admin + page VIP/Licence

Copier ces 4 fichiers dans le projet (même chemins) :
- vip_routes.py                    (modifié : expose les quantités de crédits du backend aux templates)
- templates/vip.html               (modifié)
- templates/admin_dashboard.html   (modifié)
- static/css/mf-pro.css            (nouveau : style plat commun, comme API Keys / Crédits)

## Crédits : une seule source de vérité = credits_wallet.py
- Code VIP    = crédits mensuels du plan x VIP_MONTHS_OF_CREDITS     (200 / 700 / 1 900 par défaut)
- Licence     = crédits mensuels du plan x LICENSE_MONTHS_OF_CREDITS (1 200 / 4 200 / 11 400 par défaut)
Avant : vip.html affichait 200/700/1 900 aussi pour les licences, et l'admin affichait 500/2000/10000 (faux).
Si vous changez credits_wallet.py ou ces variables d'environnement, les pages suivent toutes seules.

## Admin
- Style plat (onglets soulignés, tableaux à lignes fines, badges doux, modales propres).
- Colonne « Credits » dans les tableaux des codes VIP et des licences.
- Génération de licences : vraie fenêtre (nombre + plan + crédits) à la place des prompt().
- Paramètres : le faux champ « crédits par défaut » est remplacé par la configuration réelle en lecture seule.
