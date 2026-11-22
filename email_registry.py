"""
email_registry.py
=================
UNE adresse e-mail = UN compte Mindus, quelle que soit la façon de se connecter (e-mail + mot de passe, GitHub, GitLab,
Bitbucket, Indpns). Le serveur REFUSE qu'un second compte reçoive une adresse déjà utilisée.

Trois niveaux de protection :
  1. contrôle applicatif (ce module) à chaque création de compte, connexion OAuth et changement d'adresse ;
  2. index unique PostgreSQL `uq_users_email_lower` (voir migrations.py) : protège aussi contre deux requêtes simultanées ;
  3. rapport admin /admin/api/duplicate-emails pour les doublons déjà présents avant cette règle.

Les adresses vides (certains comptes OAuth n'ont pas d'e-mail public) ne comptent pas comme doublons.
"""
import logging
from typing import List, Optional

logger = logging.getLogger(__name__)


class EmailAlreadyUsed(Exception):
    """Une autre personne utilise déjà cette adresse e-mail."""

    def __init__(self, email: str = ''):
        super().__init__('email_in_use')
        self.email = email


def normalize(email: Optional[str]) -> str:
    return (email or '').strip().lower()


def find_owner_id(email: Optional[str], exclude_user_id: Optional[int] = None) -> Optional[int]:
    """
    Identifiant du compte qui utilise déjà cette adresse (colonne `email` OU `custom_email`), ou None.
    `exclude_user_id` : ignore ce compte (pour qu'un utilisateur puisse garder SA propre adresse).
    """
    e = normalize(email)
    if not e:
        return None
    from models import User
    from sqlalchemy import func, or_
    q = User.query.filter(or_(func.lower(User.email) == e, func.lower(User.custom_email) == e))
    if exclude_user_id is not None:
        q = q.filter(User.id != int(exclude_user_id))
    row = q.with_entities(User.id).first()
    return int(row[0]) if row else None


def is_taken(email: Optional[str], exclude_user_id: Optional[int] = None) -> bool:
    return find_owner_id(email, exclude_user_id) is not None


def ensure_available(email: Optional[str], exclude_user_id: Optional[int] = None) -> None:
    """Lève EmailAlreadyUsed si l'adresse appartient à un autre compte."""
    if is_taken(email, exclude_user_id):
        raise EmailAlreadyUsed(normalize(email))


def duplicate_groups(limit: int = 200) -> List[dict]:
    """Adresses partagées par plusieurs comptes déjà existants (pour l'admin : fusion ou désactivation à la main)."""
    from models import db
    from sqlalchemy import text
    rows = db.session.execute(text("""
        SELECT lower(email) AS e, array_agg(id ORDER BY id) AS ids, array_agg(platform ORDER BY id) AS platforms, COUNT(*) AS n
        FROM users WHERE email IS NOT NULL AND email <> ''
        GROUP BY lower(email) HAVING COUNT(*) > 1 ORDER BY n DESC, e LIMIT :lim
    """), {'lim': int(limit)}).fetchall()
    return [{'email': r[0], 'user_ids': list(r[1]), 'platforms': list(r[2]), 'count': int(r[3])} for r in rows]
