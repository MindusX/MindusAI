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
