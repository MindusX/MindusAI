"""
forge_credits.py
================
Crédits Forge selon la COMPLEXITÉ du travail de l'IA (génération ou modification).

  - petit travail (1 à 6 fichiers, ~30 000 caractères d'écriture) ......... 1 crédit
  - +1 crédit par tranche de ~30 000 caractères écrits (≈ 8 000 tokens)
  - ou +1 crédit par tranche de 6 fichiers créés/modifiés (le plus élevé des deux)
  - plafond par travail : 10 crédits

Réglages possibles (variables d'environnement) :
  FORGE_CHARS_PER_CREDIT (30000) · FORGE_FILES_PER_CREDIT (6) · FORGE_MAX_CREDITS_PER_JOB (10)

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


def estimate_credits(files_count: int, total_chars: int) -> int:
    """Nombre de crédits à débiter pour un travail qui a écrit `files_count` fichiers
    totalisant `total_chars` caractères. Toujours entre 1 et le plafond."""
    chars_per_credit = _env_int('FORGE_CHARS_PER_CREDIT', 30000)
    files_per_credit = _env_int('FORGE_FILES_PER_CREDIT', 6)
    max_credits = _env_int('FORGE_MAX_CREDITS_PER_JOB', 10)

    by_size = math.ceil(max(0, total_chars) / chars_per_credit)
    by_files = math.ceil(max(0, files_count) / files_per_credit)
    return max(1, min(max_credits, max(by_size, by_files)))


def estimate_credits_for_files(files: list) -> int:
    """Même calcul à partir d'une liste [{'path':..., 'content':...}, ...]."""
    files = [f for f in (files or []) if isinstance(f, dict)]
    chars = sum(len(str(f.get('content') or '')) for f in files)
    return estimate_credits(len(files), chars)


def charge_credits(user_id: int, amount: int) -> dict:
    """
    Débite `amount` crédits (au maximum le solde disponible).
    Retourne {'requested', 'charged', 'remaining', 'skipped'}.
    N'échoue jamais : en cas d'erreur, rien n'est débité.
    """
    result = {'requested': int(amount), 'charged': 0, 'remaining': None, 'skipped': False}
    if not user_id or amount <= 0:
        return result
    try:
        from datetime import datetime
        from models import db, Subscription
        from payments_handlers import should_skip_quota_consumption

        if should_skip_quota_consumption(user_id, 'forge'):
            result['skipped'] = True
            return result

        subscription = Subscription.query.filter_by(user_id=user_id).first()
        if not subscription:
            return result

        balance = int(subscription.forge_credits or 0)
        to_charge = max(0, min(int(amount), balance))
        if to_charge:
            subscription.forge_credits = balance - to_charge
            subscription.updated_at = datetime.utcnow()
            db.session.commit()
        result['charged'] = to_charge
        result['remaining'] = balance - to_charge
        logger.info(f"💳 {to_charge}/{amount} crédit(s) débité(s) pour user {user_id}, restant: {result['remaining']}")
    except Exception as e:
        try:
            from models import db
            db.session.rollback()
        except Exception:
            pass
        logger.error(f"forge_credits: débit impossible pour user {user_id}: {e}")
    return result
