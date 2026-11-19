"""
forge_credits.py
================
Crédits Forge selon le NOMBRE DE FICHIERS écrits par l'IA (génération ou modification).

  - de 1 à 30 fichiers ........................ 1 crédit
  - de 31 à 60 fichiers ....................... 2 crédits
  - de 61 à 90 fichiers ....................... 3 crédits  (et ainsi de suite : 1 crédit par tranche de 30 fichiers)
  - plafond de sécurité par travail : 100 crédits

Réglages possibles (variables d'environnement) :
  FORGE_FILES_PER_CREDIT (30) · FORGE_MAX_CREDITS_PER_JOB (100)

Règle d'or : le travail est déjà fait quand on débite. On ne débite donc jamais plus que le
solde de l'utilisateur (jamais de solde négatif) et jamais si le travail a échoué.
"""

import logging
import math
import os

logger = logging.getLogger(__name__)


def _env_int(name: str, default: int) -> int:
    try:
        return max(1, int(os.environ.get(name, default)))
    except (TypeError, ValueError):
        return default


def estimate_credits(files_count: int, total_chars: int = 0) -> int:
    """Nombre de crédits à débiter pour un travail qui a écrit `files_count` fichiers :
    1 crédit par tranche de 30 fichiers (minimum 1). `total_chars` est conservé pour que les anciens
    appels fonctionnent toujours, mais il ne change plus le prix."""
    files_per_credit = _env_int('FORGE_FILES_PER_CREDIT', 30)
    max_credits = _env_int('FORGE_MAX_CREDITS_PER_JOB', 100)
    by_files = math.ceil(max(0, int(files_count or 0)) / files_per_credit)
    return max(1, min(max_credits, by_files))


def estimate_credits_for_files(files: list) -> int:
    """Même calcul à partir d'une liste [{'path':..., 'content':...}, ...]."""
    files = [f for f in (files or []) if isinstance(f, dict)]
    return estimate_credits(len(files))


def charge_credits(user_id: int, amount: int, action: str = None) -> dict:
    """
    Débite les crédits d'un travail TERMINÉ, depuis le portefeuille unique.
    Montant final = le plus élevé entre :
      - `amount` (barème au nombre de fichiers),
      - le tarif minimum de l'action (credits_wallet.ACTION_MIN_CREDITS),
      - les crédits qui couvrent AI_TARGET_MARGIN_MULT × le coût IA réel mesuré pendant ce travail (ai_cost).
    Plafonné à FORGE_MAX_CREDITS_PER_JOB et au solde (jamais de solde négatif, jamais si le travail a échoué).
    Retourne {'requested', 'charged', 'remaining', 'skipped'} ; n'échoue jamais.
    """
    result = {'requested': int(amount or 0), 'charged': 0, 'remaining': None, 'skipped': False}
    if not user_id or int(amount or 0) <= 0:
        return result
    try:
        import credits_wallet
        job = None
        try:
            import ai_cost
            job = ai_cost.current()
        except Exception:
            ai_cost = None
        action = action or (job or {}).get('action') or 'forge_generate'

        final = max(int(amount), credits_wallet.action_cost(action))
        cost_eur = 0.0
        if job and ai_cost:
            cost_eur = float(job.get('cost_eur') or 0.0)
            final = max(final, ai_cost.credits_for_cost(cost_eur))
        final = min(final, _env_int('FORGE_MAX_CREDITS_PER_JOB', 100))

        res = credits_wallet.spend_credits(user_id, final, action, ref=(job or {}).get('ref'), allow_partial=True)
        result.update(requested=final, charged=res.get('charged', 0), remaining=res.get('balance'),
                      skipped=bool(res.get('skipped')))
        logger.info(f"💳 {result['charged']}/{final} crédit(s) débité(s) [{action}] user {user_id} "
                    f"(coût IA mesuré {cost_eur:.4f} €), restant: {result['remaining']}")
    except Exception as e:
        logger.error(f"forge_credits: débit impossible pour user {user_id}: {e}")
    return result
